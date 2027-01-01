use super::accounts::button;
use super::settings::Secret;
use crate::{hub::Command, i18n::t, string, theme, Backplane};
use gpui::{prelude::*, *};
use serde_json::{json, Value};

#[derive(Default)]
pub struct Enterprise {
    view: Value,
    error: String,
    busy: bool,
    remote: bool,
    #[cfg(feature = "cef")]
    browser: Option<Entity<crate::viewers::cef_page::CefPage>>,
}

fn sync_error(view: &Value) -> Option<&'static str> {
    match view["syncError"].as_str()? {
        "" => None,
        "disabled" => Some("tokenlink.disabled"),
        "missing" => Some("tokenlink.missing"),
        _ => Some("tokenlink.sync"),
    }
}

fn ask(this: &mut Backplane, params: Value) {
    let state = &mut this.screens.acct.enterprise;
    state.error.clear();
    state.busy = true;
    if this.tx.try_send(Command::Rpc("enterprise".into(), Secret(params), "enterprise")).is_err() {
        state.busy = false;
        state.error = t("enterprise.err.hub.unreachable");
    }
}

pub fn refresh_status(this: &mut Backplane) {
    ask(this, json!({"op":"tokenlink_status"}));
}

pub fn open_page(this: &mut Backplane, _cx: &mut Context<Backplane>) {
    if !this.screens.acct.enterprise.busy {
        ask(this, json!({"op":"tokenlink_refresh"}));
    }
}

pub fn changed(this: &mut Backplane) {
    if !this.screens.acct.enterprise.busy { refresh_status(this); }
}

pub fn got(this: &mut Backplane, view: Value, cx: &mut Context<Backplane>) {
    let state = &mut this.screens.acct.enterprise;
    state.busy = false;
    if view["provider"] == "tokenlink" {
        state.remote = false;
        state.view = view;
        state.error.clear();
    } else {
        state.error = t("tokenlink.failed");
    }
    cx.notify();
}

pub fn done(this: &mut Backplane, ok: bool, why: &str) {
    if !ok {
        let state = &mut this.screens.acct.enterprise;
        state.busy = false;
        state.remote = why == "tokenlink.local";
        if state.remote {
            state.view = Value::Null;
            #[cfg(feature = "cef")]
            { state.browser = None; }
        }
        state.error = if state.remote { t("tokenlink.local") } else { t("tokenlink.failed") };
    }
}

#[cfg(feature = "cef")]
fn start(this: &mut Backplane, cx: &mut Context<Backplane>) {
    use crate::viewers::cef_page::{CefPage, engine_port};
    let state = &mut this.screens.acct.enterprise;
    state.error.clear();
    if engine_port().is_err() {
        state.error = t("tokenlink.unavailable");
        cx.notify();
        return;
    }
    let browser = cx.new(|cx| CefPage::login(cx, this.tx.clone()));
    let attempt = browser.entity_id();
    state.browser = Some(browser);
    cx.notify();
    cx.spawn(async move |weak, cx| {
        let (sender, receiver) = async_channel::bounded(1);
        let deadline = std::time::Instant::now() + std::time::Duration::from_secs(900);
        loop {
            cx.background_executor().timer(std::time::Duration::from_millis(500)).await;
            if weak.update(cx, |this, cx| {
                let state = &mut this.screens.acct.enterprise;
                let Some(page) = &state.browser else { return false };
                if page.entity_id() != attempt { return false; }
                if let Ok(refresh) = receiver.try_recv() {
                    state.browser = None;
                    ask(this, json!({"op":"tokenlink_login", "refresh":refresh}));
                } else if std::time::Instant::now() >= deadline || !page.read(cx).poll_login(sender.clone()) {
                    state.browser = None;
                    state.error = t("tokenlink.failed");
                } else {
                    return true;
                }
                cx.notify();
                false
            }).ok() != Some(true) { break; }
        }
    }).detach();
}

pub fn section(cx: &mut Context<Backplane>, light: bool, state: &Enterprise) -> Vec<AnyElement> {
    let color = |name: &str| theme::color(light, name);
    let mut card = div().id("enterprise-card").mb_2().p_4().bg(color("panel"))
        .border_1().border_color(color("line")).flex().flex_col().gap_3()
        .child(div().text_color(color("text")).child(t("tokenlink.title")));
    if !state.error.is_empty() {
        card = card.child(div().text_color(color("bad")).child(state.error.clone()));
    }
    #[cfg(feature = "cef")]
    if let Some(page) = &state.browser {
        return vec![card.child(div().flex().items_center().gap_2().child(t("tokenlink.verify"))
            .child(button(cx, light, "ent-cancel".into(), &t("enterprise.cancel"), false, false, |this, cx| {
                this.screens.acct.enterprise.browser = None;
                cx.notify();
            }))).child(div().w_full().h(px(620.)).flex_none().child(page.clone())).into_any_element()];
    }
    if state.view["cleanupPending"] == true {
        card = card.child(t("tokenlink.cleanup"));
    }
    if state.busy {
        card = card.child(t("tokenlink.working"));
    } else if is_connected(&state.view) {
        card = card.child(t("tokenlink.priority"));
        for (provider, label) in [("claude", "Claude Code"), ("codex", "Codex")] {
            if let Some(n) = state.view["models"][provider].as_u64() {
                card = card.child(format!("{label} · {} {n}", t("tokenlink.models")));
            }
        }
        if let Some(quota) = state.view["quota"].as_i64() {
            card = card.child(format!("{} {quota}", t("tokenlink.quota")));
        }
        if let Some(key) = sync_error(&state.view) {
            card = card.child(div().text_color(color("bad")).child(t(key)));
        }
        card = card.child(div().flex().items_center().gap_2()
            .child(div().flex_1().min_w_0().truncate().child(string(&state.view, "name")))
            .child(button(cx, light, "ent-refresh".into(), &t("enterprise.refresh"), false, false, open_page))
            .child(button(cx, light, "ent-signout".into(), &t("enterprise.signout"), false, true, |this, cx| {
                ask(this, json!({"op":"tokenlink_logout"}));
                cx.notify();
            })));
    } else {
        #[cfg(feature = "cef")]
        if !state.remote {
            card = card.child(div().flex().child(button(cx, light, "ent-signin-browser".into(), &t("tokenlink.signin"), true, false, start)));
        }
    }
    #[cfg(not(feature = "cef"))]
    { card = card.child(t("tokenlink.unavailable")); }
    vec![card.into_any_element()]
}

/// Strict client-side guard for Enterprise OAuth / sign-in URLs before handing to the OS browser.
/// Allows `https://` with a non-empty host (no userinfo `@`), or `http://` only for loopback hosts.
pub fn is_safe_auth_url(url: &str) -> bool {
    if url.is_empty() || url.len() > 8000 || url.chars().any(|c| c.is_whitespace() || c.is_control()) {
        return false;
    }
    let (is_https, rest) = if let Some(r) = url.strip_prefix("https://") {
        (true, r)
    } else if let Some(r) = url.strip_prefix("http://") {
        (false, r)
    } else {
        return false;
    };
    let authority = rest.split(['/', '?', '#']).next().unwrap_or("");
    if authority.is_empty() || authority.contains('@') {
        return false;
    }
    if is_https {
        return true;
    }
    let host = if let Some(bracketed) = authority.strip_prefix('[') {
        bracketed.split(']').next().unwrap_or("")
    } else {
        authority.split(':').next().unwrap_or("")
    };
    matches!(host, "127.0.0.1" | "localhost" | "::1")
}

pub fn is_connected(v: &Value) -> bool { v["connected"] == true }
/// Seat tier pill `(i18n_key, color_token)` when connected and seat tier is known.
pub fn seat_tier_badge(v: &Value) -> Option<(&'static str, &'static str)> {
    if !is_connected(v) { return None }
    let tier = v["seat_tier"]
        .as_str()
        .filter(|s| !s.is_empty())
        .or_else(|| v["policy"]["seatTier"].as_str());
    match tier {
        Some("bot_only") => Some(("enterprise.seat.botonly", "warn")),
        Some("enterprise_full" | "full") => Some(("enterprise.seat.full", "accent")),
        _ => None,
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PolicyBanner {
    pub headline: String,
    pub detail: String,
    pub tone: &'static str,
    pub restrictions: Vec<String>,
}

fn clean_no_boat(s: &str) -> String {
    if s.to_ascii_lowercase().contains("boat") {
        String::new()
    } else {
        s.trim().to_string()
    }
}

/// Pure client check against the hub's sanitized `enterprise` view: `Ok(())` when
/// unenrolled or capability is allowed, `Err(reason)` when restricted, revoked, or invalid.
pub fn check_capability(v: &Value, cap_id: &str) -> Result<(), String> {
    if !is_connected(v) { return Ok(()) }
    let pol = &v["policy"];
    if !pol.is_object() || pol["enforced"] != true { return Ok(()) }
    match pol["status"].as_str().unwrap_or("") {
        "revoked" => return Err(t("enterprise.policy.revoked")),
        "invalid" => return Err(t("enterprise.policy.invalid")),
        "unverified" => return Err(t("enterprise.policy.unverified")),
        "active" => {}
        _ => return Err(t("enterprise.policy.invalid")),
    }
    if let Some(denied) = pol["deniedCapabilities"].as_array() {
        if let Some(entry) = denied.iter().find(|d| d["id"].as_str() == Some(cap_id)) {
            let expl = clean_no_boat(entry["explanation"].as_str().unwrap_or(""));
            let label = clean_no_boat(entry["label"].as_str().unwrap_or(cap_id));
            if !expl.is_empty() {
                return Err(format!("{label}: {expl}")); // i18n-ok: combines server capability label and explanation
            }
            return Err(format!("{label}: {}", t("enterprise.policy.restricted"))); // i18n-ok: combines capability label with catalog text
        }
    }
    if let Some(allowed) = pol["allowedCapabilities"].as_array() {
        if !allowed.iter().any(|c| c.as_str() == Some(cap_id)) {
            return Err(t("enterprise.policy.restricted"));
        }
    }
    Ok(())
}

/// Pure summary banner for the active Enterprise governance policy in Settings → Accounts.
/// Returns `None` when signed out or when no restrictions/notices need attention.
pub fn policy_banner(v: &Value) -> Option<PolicyBanner> {
    if !is_connected(v) { return None }
    let pol = &v["policy"];
    if !pol.is_object() || pol["enforced"] != true { return None }

    match pol["status"].as_str().unwrap_or("") {
        "revoked" => {
            return Some(PolicyBanner {
                headline: t("enterprise.policy.label"),
                detail: t("enterprise.policy.revoked"),
                tone: "bad",
                restrictions: Vec::new(),
            });
        }
        "invalid" => {
            return Some(PolicyBanner {
                headline: t("enterprise.policy.label"),
                detail: t("enterprise.policy.invalid"),
                tone: "bad",
                restrictions: Vec::new(),
            });
        }
        "unverified" => {
            return Some(PolicyBanner {
                headline: t("enterprise.policy.label"),
                detail: t("enterprise.policy.unverified"),
                tone: "warn",
                restrictions: Vec::new(),
            });
        }
        "active" => {}
        _ => return None,
    }

    let mut restrictions: Vec<String> = Vec::new();
    if let Some(cap) = pol["constraints"]["maxEffort"].as_str().filter(|s| !s.is_empty()) {
        restrictions.push(format!("{}: {}", t("enterprise.policy.effortcap"), cap)); // i18n-ok: joins catalog label with effort tier
    }
    if pol["zdrRequired"] == true {
        restrictions.push(t("enterprise.policy.zdr"));
    }
    let ext_denied = pol["deniedCapabilities"]
        .as_array()
        .is_some_and(|a| a.iter().any(|c| c["id"].as_str() == Some("ai.models.external_providers")));
    if ext_denied {
        restrictions.push(t("enterprise.policy.noexternal"));
    }
    if let Some(denied) = pol["deniedCapabilities"].as_array() {
        let mut names: Vec<String> = denied
            .iter()
            .filter(|d| d["orgHardDenied"] == true || d["seatTierBlocked"] == true || d["source"].as_str() == Some("user_override_deny"))
            .filter_map(|d| d["label"].as_str())
            .map(clean_no_boat)
            .filter(|s| !s.is_empty())
            .collect();
        if !names.is_empty() {
            let total = names.len();
            names.truncate(3);
            let list = if total > 3 {
                format!("{} (+{})", names.join(", "), total - 3) // i18n-ok: compact capability list count
            } else {
                names.join(", ")
            };
            restrictions.push(format!("{}: {list}", t("enterprise.policy.restricted"))); // i18n-ok: joins catalog label with capability names
        }
    }

    let is_bot_only = pol["seatTier"].as_str() == Some("bot_only");
    let dropped = pol["privilegeDropped"] == true;

    if !is_bot_only && !dropped && restrictions.is_empty() {
        return None;
    }

    let (detail, tone) = if is_bot_only {
        (t("enterprise.policy.botonly.note"), "warn")
    } else if dropped {
        let note = clean_no_boat(pol["privilegeDropNote"].as_str().unwrap_or(""));
        (if note.is_empty() { t("enterprise.policy.dropped") } else { note }, "warn")
    } else {
        (String::new(), "dim")
    };

    Some(PolicyBanner {
        headline: t("enterprise.policy.label"),
        detail,
        tone,
        restrictions,
    })
}

/// Canonical 5-stage Cloud Hub 60s onboarding progress order (aligned with hub `cloudProgress` & mobile).
/// Second tuple element is the i18n catalog key (`i18n/*.msg`).
pub const CLOUD_PHASES: &[(&str, &str)] = &[
    ("signing_in", "cloud.onboard.phase.signing.in"),
    ("creating", "cloud.onboard.phase.creating"),
    ("booting", "cloud.onboard.phase.booting"),
    ("pairing", "cloud.onboard.phase.pairing"),
    ("ready", "cloud.onboard.phase.ready"),
];

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CloudProgressStep {
    pub id: &'static str,
    pub label_key: &'static str,
    /// `"done"`, `"active"`, `"todo"`, or `"failed"`.
    pub state: &'static str,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CloudProgressView {
    pub phase: String,
    pub steps: Vec<CloudProgressStep>,
    pub elapsed_label: String,
    pub error: String,
    pub can_retry: bool,
    pub retry_action: String,
    pub retry_value: String,
    pub is_ready: bool,
    pub is_failed: bool,
}

/// Format elapsed milliseconds into a concise human timer (`12s`, `1m 04s`).
pub fn format_elapsed_ms(elapsed_ms: u64) -> String {
    let secs = elapsed_ms / 1000;
    if secs < 60 {
        format!("{secs}s") // i18n-ok: compact duration
    } else {
        format!("{}m {:02}s", secs / 60, secs % 60) // i18n-ok: compact duration
    }
}

fn phase_index(phase: &str) -> Option<usize> {
    match phase {
        "signing_in" | "signing-in" | "waiting" => Some(0),
        "creating" | "provisioning" => Some(1),
        "booting" | "starting" | "waking" => Some(2),
        "pairing" | "connecting" => Some(3),
        "ready" | "online" | "paired" => Some(4),
        _ => None,
    }
}

/// Pure view-model for hub-reported Cloud Hub onboarding progress (`cloudProgress` / `cloud_progress`).
/// Accepts `{phase, step?, failedStep?, failed_phase?, vmId?, vmName?, startedMs?, phaseMs?, elapsedMs?, error?, action?, actionValue?, retry?, retry_action?, retry_value?}`.
pub fn cloud_progress_view(cp: &Value) -> Option<CloudProgressView> {
    if !cp.is_object() { return None }
    let raw_phase = cp["phase"].as_str().unwrap_or("").trim();
    if raw_phase.is_empty() { return None }

    let is_failed = raw_phase == "failed" || raw_phase == "error";
    let is_ready = matches!(raw_phase, "ready" | "online" | "paired");
    let active_idx = if is_failed {
        if let Some(fs) = cp["failedStep"].as_u64().or_else(|| cp["failed_step"].as_u64()) {
            (fs as usize).min(CLOUD_PHASES.len() - 1)
        } else {
            let fp = cp["failed_phase"].as_str().or_else(|| cp["failedPhase"].as_str()).unwrap_or("");
            phase_index(fp).unwrap_or(1)
        }
    } else if let Some(s) = cp["step"].as_u64() {
        (s as usize).min(CLOUD_PHASES.len() - 1)
    } else {
        phase_index(raw_phase)?
    };

    let steps = CLOUD_PHASES
        .iter()
        .enumerate()
        .map(|(idx, (id, label_key))| {
            let state = if is_ready {
                "done"
            } else if is_failed {
                if idx < active_idx { "done" } else if idx == active_idx { "failed" } else { "todo" }
            } else if idx < active_idx {
                "done"
            } else if idx == active_idx {
                "active"
            } else {
                "todo"
            };
            CloudProgressStep { id, label_key, state }
        })
        .collect();

    let elapsed_ms = cp["elapsedMs"].as_u64().or_else(|| cp["elapsed_ms"].as_u64()).or_else(|| {
        let started = cp["startedMs"].as_u64().or_else(|| cp["started_ms"].as_u64()).unwrap_or(0);
        let phase_ms = cp["phaseMs"].as_u64().or_else(|| cp["phase_ms"].as_u64()).unwrap_or(0);
        (started > 0 && phase_ms >= started).then_some(phase_ms - started)
    });
    let elapsed_label = elapsed_ms.map(format_elapsed_ms).unwrap_or_default();

    let error = clean_no_boat(cp["error"].as_str().unwrap_or(""));
    let explicit_action = cp.get("action").and_then(Value::as_str);
    let (can_retry, retry_action, retry_value) = match explicit_action {
        Some("") => (false, String::new(), String::new()),
        Some(act) => (
            is_failed || !is_ready,
            act.to_string(),
            cp["actionValue"]
                .as_str()
                .or_else(|| cp["action_value"].as_str())
                .unwrap_or("")
                .to_string(),
        ),
        None => (
            is_failed && cp["retry"].as_bool().unwrap_or(true),
            cp["retry_action"]
                .as_str()
                .or_else(|| cp["retryAction"].as_str())
                .filter(|s| !s.is_empty())
                .unwrap_or("enterprise-vm-create")
                .to_string(),
            cp["retry_value"]
                .as_str()
                .or_else(|| cp["retryValue"].as_str())
                .unwrap_or("")
                .to_string(),
        ),
    };

    Some(CloudProgressView {
        phase: raw_phase.to_string(),
        steps,
        elapsed_label,
        error,
        can_retry,
        retry_action,
        retry_value,
        is_ready,
        is_failed,
    })
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct AutolinkDisplay {
    pub line: String,
    pub tone: &'static str,
    pub can_reconnect: bool,
    pub is_unlinked: bool,
    pub can_unlink: bool,
}

/// Sanitized desktop-hub auto-link state for Settings -> Accounts.
/// `None` when signed out, when the hub does not link itself (`autolink` absent: a copy hub), and when the server does not
/// offer it (`disabled_on_server`): there is nothing to show and nothing for the person to do.
pub fn autolink_display(v: &Value) -> Option<AutolinkDisplay> {
    if !is_connected(v) { return None }
    let al = v.get("autolink")?;
    if !al.is_object() || al["enabled"] != true { return None }
    let raw_name = string(al, "machineName");
    let name = if raw_name.trim().is_empty() || raw_name.to_ascii_lowercase().contains("boat") {
        t("enterprise.autolink.this.desktop")
    } else {
        raw_name.trim().to_string()
    };
    let state = string(al, "state");
    if state == "disabled_on_server" { return None }
    let raw_reason = string(al, "reason");
    let reason = if raw_reason.to_ascii_lowercase().contains("boat") {
        String::new()
    } else {
        raw_reason.trim().to_string()
    };
    let with_reason = |base: String| -> String {
        if reason.is_empty() { base } else { format!("{base} — {reason}") } // i18n-ok: joins catalog text with hub reason
    };
    let join_state = |key: &str| format!("{name} · {}", t(key)); // i18n-ok: joins machine name with catalog state
    let pair_allowed = check_capability(v, "machines.pair").is_ok();
    let (line, tone, can_reconnect, is_unlinked, can_unlink) = match state.as_str() {
        "connected" => (join_state("enterprise.autolink.connected"), "ok", false, false, true),
        "linking" => (join_state("enterprise.autolink.linking"), "accent", false, false, false),
        "reconnecting" => (with_reason(join_state("enterprise.autolink.reconnecting")), "warn", pair_allowed, false, true),
        "idle" | "" => (join_state("enterprise.autolink.starting"), "dim", pair_allowed, false, false),
        "unlinked" => (join_state("enterprise.autolink.unlinked"), "faint", pair_allowed, true, false),
        "unlinked_by_admin" => (with_reason(join_state("enterprise.autolink.unlinked")), "bad", false, true, false),
        "auth_expired" => (t("enterprise.autolink.auth.expired"), "bad", false, false, false),
        "conflict" | "no_relay_url" | "error" | _ => (with_reason(t("enterprise.autolink.error")), "bad", pair_allowed, false, false),
    };
    Some(AutolinkDisplay { line, tone, can_reconnect, is_unlinked, can_unlink })
}

#[cfg(test)]
mod tests {
    use super::sync_error;
    #[test]
    fn tokenlink_errors_use_local_messages() {
        assert_eq!(sync_error(&json!({"syncError":"disabled"})), Some("tokenlink.disabled"));
        assert_eq!(sync_error(&json!({"syncError":"unexpected"})), Some("tokenlink.sync"));
        assert_eq!(sync_error(&json!({})), None);
    }

    use super::*;
    use core::prelude::v1::test;

    #[test]
    fn safe_auth_url_enforces_https_or_loopback_and_blocks_userinfo_and_control_chars() {
        assert!(is_safe_auth_url("https://enterprise.backplaneworks.com/oauth/authorize?client_id=bp"));
        assert!(is_safe_auth_url("http://127.0.0.1:8787/oauth/authorize?state=1"));
        assert!(is_safe_auth_url("http://localhost:8787/oauth/authorize?state=1"));
        assert!(is_safe_auth_url("http://[::1]:8787/oauth/authorize?state=1"));

        assert!(!is_safe_auth_url(""));
        assert!(!is_safe_auth_url("http://enterprise.backplaneworks.com/oauth"));
        assert!(!is_safe_auth_url("https://enterprise.backplaneworks.com@evil.example/oauth"));
        assert!(!is_safe_auth_url("http://[::1]@evil.example/oauth"));
        assert!(!is_safe_auth_url("javascript:alert(1)"));
        assert!(!is_safe_auth_url("file:///etc/passwd"));
        assert!(!is_safe_auth_url("https://enterprise.backplaneworks.com/a\nb"));
    }

    #[test]
    fn seat_tier_badge_policy_banner_and_capability_checks_are_fail_closed_with_zero_boat_branding() {
        // Disconnected: no badge, no banner, capability check passes.
        assert_eq!(seat_tier_badge(&json!({"connected": false})), None);
        assert_eq!(policy_banner(&json!({"connected": false})), None);
        assert!(check_capability(&json!({"connected": false}), "tools.shell.exec").is_ok());

        // Bot-Only seat tier with effort cap, ZDR, and hard-denies.
        let bot_view = json!({
            "connected": true,
            "seat_tier": "bot_only",
            "policy": {
                "enforced": true,
                "status": "active",
                "seatTier": "bot_only",
                "zdrRequired": true,
                "privilegeDropped": false,
                "allowedCapabilities": ["ai.llm.use", "compute.bots.operate", "boards.read"],
                "deniedCapabilities": [
                    {"id": "tools.shell.exec", "label": "Shell & Command Execution", "source": "seat_tier", "orgHardDenied": false, "seatTierBlocked": true, "explanation": "Requires Enterprise Full seat tier."},
                    {"id": "machines.pair", "label": "Machine Pairing", "source": "seat_tier", "orgHardDenied": false, "seatTierBlocked": true, "explanation": "Requires Enterprise Full seat tier."},
                    {"id": "ai.models.external_providers", "label": "External Hosted LLM Providers", "source": "org_hard_deny", "orgHardDenied": true, "seatTierBlocked": false, "explanation": "Denied by organization hard-deny policy."}
                ],
                "constraints": { "maxEffort": "medium" }
            },
            "autolink": { "enabled": true, "state": "unlinked", "machineName": "workstation", "reason": "" }
        });
        assert_eq!(seat_tier_badge(&bot_view), Some(("enterprise.seat.botonly", "warn")));
        let banner = policy_banner(&bot_view).unwrap();
        assert_eq!(banner.tone, "warn");
        assert!(!banner.detail.to_ascii_lowercase().contains("boat"));
        assert!(banner.restrictions.iter().any(|r| r.contains("medium")));
        assert!(check_capability(&bot_view, "ai.llm.use").is_ok());
        assert!(check_capability(&bot_view, "tools.shell.exec").is_err());
        // Autolink reconnect is blocked when machines.pair is denied.
        let al = autolink_display(&bot_view).unwrap();
        assert!(!al.can_reconnect);

        // Revoked session fails closed.
        let revoked_view = json!({
            "connected": true,
            "connection_status": "expired",
            "policy": { "enforced": true, "status": "revoked", "error": "HTTP 401" }
        });
        let rev_banner = policy_banner(&revoked_view).unwrap();
        assert_eq!(rev_banner.tone, "bad");
        assert!(check_capability(&revoked_view, "ai.llm.use").is_err());

        // Enterprise Full with privilege drop notice.
        let drop_view = json!({
            "connected": true,
            "seat_tier": "enterprise_full",
            "policy": {
                "enforced": true,
                "status": "active",
                "seatTier": "enterprise_full",
                "privilegeDropped": true,
                "privilegeDropNote": "Your organization permissions were tightened.",
                "allowedCapabilities": ["ai.llm.use"],
                "deniedCapabilities": [],
                "constraints": {}
            }
        });
        assert_eq!(seat_tier_badge(&drop_view), Some(("enterprise.seat.full", "accent")));
        let drop_banner = policy_banner(&drop_view).unwrap();
        assert_eq!(drop_banner.tone, "warn");
        assert!(drop_banner.detail.contains("tightened"));
    }
}
