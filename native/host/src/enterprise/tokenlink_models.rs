//! TokenLink owns only the gateway ids in this private journal. Names are display only.
use super::tokenlink::{http, ORIGIN, SESSION_LOCK};
use crate::settings::{
    accounts_io::{self, Accounts, GATEWAY},
    models,
};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::{
    collections::BTreeMap,
    fs,
    path::{Path, PathBuf},
    sync::Arc,
    time::Duration,
};

const FILE: &str = "secrets/tokenlink-models.json";
const PROVIDERS: [&str; 2] = ["claude", "codex"];
const FAILED: &str = "sync";

#[derive(Default, Serialize, Deserialize)]
#[serde(default)]
pub(super) struct Metadata {
    user_id: u64,
    remote_token_id: Option<u64>,
    profiles: BTreeMap<String, String>,
    pending_cleanup: Vec<String>,
    models: BTreeMap<String, usize>,
    quota: Option<i64>,
    error: String,
}

fn base(provider: &str) -> String {
    if provider == "codex" {
        format!("{ORIGIN}/v1")
    } else {
        ORIGIN.into()
    }
}

fn managed(p: &Value, provider: &str, id: &str) -> bool {
    p["id"] == id
        && p["kind"] == GATEWAY
        && p["provider"] == provider
        && p["baseUrl"] == base(provider)
}

struct Api<'a> {
    origin: &'a str,
    access: &'a str,
    user: u64,
}
impl Api<'_> {
    fn call(&self, method: &str, path: &str, data: Option<Value>) -> Result<Value, &'static str> {
        let (code, raw) = http(
            self.origin,
            method,
            path,
            &format!("Authorization: Bearer {}", self.access),
            data.map(|d| d.to_string()).as_deref(),
        )
        .map_err(|_| FAILED)?;
        let (_, body) = raw.rsplit_once("\r\n\r\n").ok_or(FAILED)?;
        let v: Value = serde_json::from_str(body).map_err(|_| FAILED)?;
        if !(200..300).contains(&code) || v["success"] != true {
            return Err(FAILED);
        }
        Ok(v["data"].clone())
    }

    fn find(&self, previous: Option<u64>) -> Result<Option<u64>, &'static str> {
        let now = crate::hub::now_ms() / 1000;
        let mut found = None;
        let mut seen = std::collections::HashSet::new();
        // Never create after a partial or malformed listing, even if a server caps page size.
        for page in 1..=100 {
            let data = self.call("GET", &format!("/api/token/?p={page}&size=100"), None)?;
            let rows = data["items"]
                .as_array()
                .or_else(|| data.as_array())
                .ok_or(FAILED)?;
            for row in rows {
                let id = row["id"].as_u64().filter(|n| *n > 0).ok_or(FAILED)?;
                if !seen.insert(id) {
                    return Err(FAILED);
                }
                if row.get("user_id").is_some() && row["user_id"] != self.user {
                    continue;
                }
                if Some(id) != previous && row["name"].as_str().ok_or(FAILED)? != "Backplane" {
                    continue;
                }
                if row["status"] != 1
                    || !matches!(row["expired_time"].as_i64(),Some(t) if t== -1||t==0||t>now as i64)
                {
                    return Err("disabled");
                }
                if found.is_none() || Some(id) == previous {
                    found = Some(id)
                }
            }

            let size = data["page_size"].as_u64().unwrap_or(100);
            if data["total"]
                .as_u64()
                .map_or((rows.len() as u64) < size, |total| {
                    seen.len() as u64 >= total
                })
            {
                return Ok(found);
            }
            if rows.is_empty() {
                return Err(FAILED);
            }
        }
        Err(FAILED)
    }

    fn key(&self, previous: Option<u64>) -> Result<(u64, String), &'static str> {
        let id = match self.find(previous)? {
            Some(id) => id,
            None => {
                self.call("POST","/api/token/",Some(json!({"name":"Backplane","remain_quota":0,"expired_time":-1,"unlimited_quota":true,"model_limits_enabled":false,"model_limits":"","allow_ips":"","allow_user_quota_query":true,"group":"","auto_groups":[],"cross_group_retry":false})))?;
                self.find(None)?.ok_or(FAILED)?
            }
        };
        let data = self.call("POST", &format!("/api/token/{id}/key"), None)?;
        let raw = data["key"]
            .as_str()
            .filter(|s| !s.contains('*'))
            .ok_or(FAILED)?;
        let key = if raw.starts_with("sk-") {
            raw.to_owned()
        } else {
            format!("sk-{raw}")
        };
        if !accounts_io::gateway_key_ok(&key) {
            return Err(FAILED);
        }
        Ok((id, key))
    }
}

impl Metadata {
    pub(super) fn read(home: &Path) -> Result<Self, ()> {
        match fs::read(home.join(FILE)) {
            Ok(b) => serde_json::from_slice(&b).map_err(|_| ()),
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(Self::default()),
            Err(_) => Err(()),
        }
    }

    fn save(&self, home: &Path) -> Result<(), ()> {
        super::write_private(home, home.join(FILE), self).map_err(|_| ())
    }

    pub(super) fn view(&self, name: Option<&str>) -> Value {
        let mut v = json!({"provider":"tokenlink","connected":name.is_some(),"cleanupPending":!self.pending_cleanup.is_empty()});
        if let Some(name) = name {
            v["name"] = json!(name);
            v["models"] = json!(self.models);
            v["quota"] = json!(self.quota);
            v["syncError"] = json!(self.error);
        }
        v
    }

    async fn drain(&mut self, home: &Path, a: &Arc<Accounts>) -> Result<(), ()> {
        if self.pending_cleanup.is_empty() {
            return Ok(());
        }
        self.save(home)?;
        for id in self.pending_cleanup.clone() {
            if !accounts_io::valid_id(&id) {
                continue;
            }
            let snap = a.snapshot();
            if let Some(p) = snap["profiles"]
                .as_array()
                .and_then(|ps| ps.iter().find(|p| p["id"] == id))
            {
                if !PROVIDERS.iter().any(|k| managed(p, k, &id)) {
                    continue;
                }
                // Codex termination may complete after the actor acknowledges Stop.
                for _ in 0..50 {
                    if let Some(agents) = a.agents.get().and_then(|w| w.upgrade()) {
                        for th in a.threads_on(&id) {
                            let _ = agents.stop_profile(&th, &id).await;
                        }
                    }
                    let result = a.request(&json!({"op":"remove","profile":id})).await;
                    if result["error"] == "" || !a.ids().contains(&id) {
                        break;
                    }
                    tokio::time::sleep(Duration::from_millis(100)).await;
                }
            }
            if a.finish_removal(&id) {
                self.pending_cleanup.retain(|i| i != &id)
            }
        }
        self.save(home)
    }

    pub(super) async fn clear(&mut self, home: &Path, a: &Arc<Accounts>) -> Result<(), ()> {
        if self.user_id == 0 && self.pending_cleanup.is_empty() && self.profiles.is_empty() {
            return Ok(());
        }
        let mut pending = std::mem::take(&mut self.pending_cleanup);
        pending.extend(std::mem::take(&mut self.profiles).into_values());
        *self = Self {
            pending_cleanup: pending,
            ..Self::default()
        };
        if self.pending_cleanup.is_empty() {
            return self.save(home);
        }
        self.drain(home, a).await
    }

    pub(super) async fn sync(
        &mut self,
        home: &Path,
        a: &Arc<Accounts>,
        origin: &str,
        user: u64,
        access: &str,
    ) -> Result<(), ()> {
        if self.user_id != user {
            self.clear(home, a).await?
        } else {
            self.drain(home, a).await?
        }
        self.user_id = user;
        self.models.clear();
        self.quota = None;
        self.error = FAILED.into();
        self.save(home)?;
        if !self.pending_cleanup.is_empty() {
            return Ok(());
        }
        let installed: Vec<_> = PROVIDERS.into_iter().filter(|p| a.installed(p)).collect();
        if installed.is_empty() {
            self.error = "missing".into();
            return self.save(home);
        }
        let previous = self.remote_token_id;
        let (origin, access) = (origin.to_owned(), access.to_owned());
        let result = tokio::task::spawn_blocking(move || {
            let api = Api {
                origin: &origin,
                access: &access,
                user,
            };
            let info = api.call("GET", "/api/user/self", None).ok();
            if info
                .as_ref()
                .is_some_and(|v| v.get("id").is_some() && v["id"] != user)
            {
                return (None, Err(FAILED));
            }
            (info.and_then(|v| v["quota"].as_i64()), api.key(previous))
        })
        .await
        .unwrap_or((None, Err(FAILED)));
        self.quota = result.0;
        let (id, key) = match result.1 {
            Ok(pair) => pair,
            Err(e) => {
                self.error = e.into();
                return self.save(home);
            }
        };
        self.remote_token_id = Some(id);
        self.save(home)?;
        let expected = installed.len();
        for provider in installed {
            let snap = a.snapshot();
            let current = self.profiles.get(provider).cloned();
            if let Some(old) = current.as_ref() {
                let exists = snap["profiles"]
                    .as_array()
                    .is_some_and(|ps| ps.iter().any(|p| managed(p, provider, old)));
                let stored = a.token(old);
                if !exists || stored.as_deref() != Some(&key) {
                    if exists && stored.is_none() && !a.vault_open() {
                        continue;
                    }
                    self.profiles.remove(provider);
                    self.pending_cleanup.push(old.clone());
                    self.drain(home, a).await?;
                    if !self.pending_cleanup.is_empty() {
                        break;
                    }
                }
            }
            let response = if let Some(local) = self.profiles.get(provider) {
                a.request(&json!({"op":"status","asked":true,"profile":local}))
                    .await
            } else {
                let added = a
                    .request(&json!({
                        "op":"add", "kind":GATEWAY, "provider":provider, "label":"TokenLink",
                        "baseUrl":base(provider), "key":key
                    }))
                    .await;
                let Some(local) = added["made"].as_str() else {
                    continue;
                };
                self.profiles.insert(provider.into(), local.into());
                if self.save(home).is_err() {
                    let _ = a.request(&json!({"op":"remove","profile":local})).await;
                    return Err(());
                }
                added
            };
            if response["error"] != "" {
                continue;
            }
            let local = &self.profiles[provider];
            if let Some(p) = response["profiles"].as_array().and_then(|ps| {
                ps.iter()
                    .find(|p| managed(p, provider, local) && p["state"] == "connected")
            }) {
                if let Some(cat) = p["catalog"].as_array().filter(|c| !c.is_empty()) {
                    self.models.insert(provider.into(), cat.len());
                }
            }
        }
        if self.models.len() == expected {
            self.error.clear()
        }
        self.save(home)
    }
}

pub(crate) fn retry_cleanup(home: PathBuf, a: Arc<Accounts>) {
    if !home.join(FILE).exists() {
        return;
    }
    tokio::spawn(async move {
        let _guard = SESSION_LOCK.lock().await;
        if let Ok(mut meta) = Metadata::read(&home) {
            if super::tokenlink::session_owner(&home) != Some(meta.user_id) {
                let _ = meta.clear(&home, &a).await;
            } else {
                let _ = meta.drain(&home, &a).await;
            }
        }
    });
}

/// A decision for one creation only. Never persist as a provider or account default.
pub(crate) struct Choice {
    pub provider: String,
    pub id: String,
    pub epoch: u64,
    pub label: String,
    pub catalog: Vec<Value>,
    gateway: bool,
    switched: bool,
}
impl Choice {
    pub fn binding(&self) -> String {
        crate::settings::accounts::binding_show(&self.id, self.epoch)
    }
    pub fn model(&self, explicit: &str, default: &str) -> String {
        if !self.gateway {
            let raw = if !explicit.is_empty() {
                explicit
            } else if self.switched {
                ""
            } else {
                default
            };
            return models::sanitize_model_now(&self.provider, raw);
        }
        let ids = self
            .catalog
            .iter()
            .filter_map(|row| row["id"].as_str())
            .filter(|id| !id.is_empty() && *id != "default");
        let matches = |id: &&str| {
            let lower = id.to_ascii_lowercase();
            if self.provider == "claude" {
                lower.contains("claude")
            } else {
                lower.contains("gpt") || lower.contains("codex")
            }
        };
        ids.clone()
            .find(|id| *id == explicit)
            .or_else(|| ids.clone().find(matches))
            .or_else(|| ids.into_iter().next())
            .unwrap_or_default()
            .into()
    }
    pub fn event(&self, th: &str, at: u64) -> Value {
        json!({"$":"SettingSet","key":crate::settings::accounts::binding_key(th,&self.provider),"value":self.binding(),"at":at})
    }
}

pub(crate) fn choice(
    hub: &crate::hub::Hub,
    chosen: &str,
    params: &Value,
    get: impl Fn(&str) -> String,
) -> Option<Choice> {
    if params.get("account").is_some() || params.get("profile").is_some() || !models::probed_here()
    {
        return None;
    }
    let home = &hub.cfg.home;
    let meta = Metadata::read(home).ok()?;
    if meta.profiles.is_empty() || super::tokenlink::session_owner(home) != Some(meta.user_id) {
        return None;
    }
    // A previous hub's persisted signed-out state is not evidence about this login.
    let snap = hub.accounts.get()?.snapshot();
    select(
        &meta,
        &models::info_value(),
        &snap,
        chosen,
        params["provider"].as_str().unwrap_or(""),
        get,
    )
}

fn select(
    meta: &Metadata,
    info: &Value,
    snap: &Value,
    chosen: &str,
    explicit: &str,
    get: impl Fn(&str) -> String,
) -> Option<Choice> {
    let installed = models::installed(info)?;
    let chosen = if chosen.is_empty() { "claude" } else { chosen };
    let preferred = if explicit.is_empty() {
        chosen
    } else {
        explicit
    };
    if !PROVIDERS.contains(&preferred) && (!explicit.is_empty() || installed.contains(&preferred)) {
        return None;
    }
    let order = if preferred == "codex" {
        ["codex", "claude"]
    } else {
        PROVIDERS
    };
    let profiles = snap["profiles"].as_array()?;
    if !snap["error"].as_str().unwrap_or("").is_empty() {
        return None;
    }
    let make = |provider: &str, p: &Value| Choice {
        provider: provider.into(),
        id: p["id"].as_str().unwrap_or("").into(),
        epoch: p["epoch"].as_u64().unwrap_or(0),
        label: p["label"].as_str().unwrap_or("Default account").into(),
        catalog: p["catalog"].as_array().cloned().unwrap_or_default(),
        gateway: p["kind"] == GATEWAY,
        switched: provider != chosen,
    };
    for provider in order {
        if !installed.contains(&provider) {
            continue;
        }
        let login = &snap["default_login"][provider];
        let cli =
            login["state"] == "known" || (login["state"] == "unknown" && login["ready"] == true);
        let mut local = profiles
            .iter()
            .filter(|p| p["provider"] == provider && p["kind"] != GATEWAY);
        let mut ready = local.clone().filter(|p| p["state"] == "connected");
        let default: Value =
            serde_json::from_str(&get(&format!("account.default.{provider}"))).unwrap_or_default();
        let named = ready
            .clone()
            .find(|p| p["id"] == default["id"])
            .or_else(|| if cli { None } else { ready.next() });
        if cli || named.is_some() {
            if !explicit.is_empty() && provider != explicit {
                return None;
            }
            return Some(make(provider, named.unwrap_or(&Value::Null)));
        }
        if login["state"] != "signed-out" || local.any(|p| p["state"] == "unchecked") {
            return None;
        }
    }
    if !meta.pending_cleanup.is_empty() || matches!(meta.error.as_str(), "disabled" | "missing") {
        return None;
    }
    for provider in order {
        if !installed.contains(&provider) || (!explicit.is_empty() && provider != explicit) {
            continue;
        }
        let Some(id) = meta.profiles.get(provider) else {
            continue;
        };
        if let Some(p) = profiles
            .iter()
            .find(|p| managed(p, provider, id) && p["state"] == "connected")
        {
            let c = make(provider, p);
            if !c.model("", "").is_empty() {
                return Some(c);
            }
        }
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn local_first_matrix_and_gateway_catalog() {
        let mut meta = Metadata::default();
        let mut snap = json!({"profiles":[],"default_login":{}});
        let mut info = json!({"probed":true,"about":{"claude":{"cli":"claude"},"codex":{"cli":"codex"},"grok":{"cli":"grok"}}});
        for p in PROVIDERS {
            meta.profiles.insert(p.into(), p.into());
            snap["profiles"].as_array_mut().unwrap().push(json!({"provider":p,"id":p,"kind":"gateway","baseUrl":base(p),"state":"connected","epoch":3,"catalog":[{"id":"other"},{"id":"gpt-test"},{"id":"claude-test"}]}));
            snap["default_login"][p] = json!({"state":"signed-out"});
        }
        let pick = |v: &Value, m: &Value, chosen: &str, explicit: &str| {
            select(&meta, m, v, chosen, explicit, |_| String::new())
        };
        assert!(pick(&snap, &info, "grok", "").is_none());
        for (d, p, model) in [
            ("", "claude", "claude-test"),
            ("claude", "claude", "claude-test"),
            ("codex", "codex", "gpt-test"),
        ] {
            let c = pick(&snap, &info, d, "").unwrap();
            assert_eq!(c.provider, p);
            assert_eq!(c.id, p);
            assert_eq!(c.model("", "local-model"), model);
            assert_eq!(c.model("other", ""), "other");
            let binding = crate::settings::accounts::binding_show(p, 3);
            assert_eq!(c.binding(), binding);
            let mut f = crate::commands::fold::Fold::default();
            f.st.insert("agent.model".into(), "incompatible".into());
            f.new_choice = Some(c);
            let plan =
                crate::commands::plan::project_create(&f, 100, &json!(1), &json!({}), "/example");
            let thread = plan
                .events
                .iter()
                .find(|e| e["$"] == "ThreadCreated")
                .unwrap();
            assert_eq!(thread["provider"], p);
            assert_eq!(thread["model"], model);
            let setting = crate::settings::accounts::binding_key(thread["id"].as_str().unwrap(), p);
            assert!(plan
                .events
                .iter()
                .any(|e| e["key"] == setting && e["value"] == binding));
            assert!(!plan.events.iter().any(|e| e["key"] == "agent.provider"
                || e["key"]
                    .as_str()
                    .unwrap_or("")
                    .starts_with("account.default.")));
        }
        info["probed"] = json!(false);
        assert!(pick(&snap, &info, "", "").is_none());
        info["probed"] = json!(true);
        let mut one = info.clone();
        one["about"]["claude"] = Value::Null;
        assert_eq!(pick(&snap, &one, "", "").unwrap().provider, "codex");
        for (p, other) in [("claude", "codex"), ("codex", "claude")] {
            let mut s = snap.clone();
            s["default_login"][p] = json!({"state":"unknown"});
            assert!(pick(&s, &info, other, "").is_none());
            s["default_login"][p]["ready"] = json!(true);
            let c = pick(&s, &info, other, "").unwrap();
            assert!(c.id.is_empty() && c.provider == p);
            assert!(pick(&s, &info, other, other).is_none());
            s["default_login"][other] = json!({"state":"known"});
            assert_eq!(pick(&s, &info, other, "").unwrap().provider, other);
            s = snap.clone();
            s["profiles"]
                .as_array_mut()
                .unwrap()
                .push(json!({"provider":p,"id":"named","state":"connected","epoch":5}));
            let c = pick(&s, &info, other, "").unwrap();
            assert_eq!(c.id, "named");
            assert_eq!(c.provider, p);
            assert_eq!(c.epoch, 5);
        }
        snap["profiles"][0]["id"] = json!("manual");
        assert_eq!(pick(&snap, &info, "", "").unwrap().provider, "codex");
        snap["profiles"][1]["state"] = json!("disconnected");
        assert!(pick(&snap, &info, "", "").is_none());
    }
}
