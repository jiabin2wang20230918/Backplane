use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::{
    fs,
    io::Write,
    path::{Path, PathBuf},
    process::Stdio,
};

use super::tokenlink_models::Metadata;
use crate::settings::accounts_io::Accounts;
use std::sync::Arc;

pub(super) const ORIGIN: &str = "https://tokenlink.one";
pub(super) static SESSION_LOCK: tokio::sync::Mutex<()> = tokio::sync::Mutex::const_new(());

#[derive(Serialize, Deserialize)]
struct Session {
    refresh: String,
    name: String,
    #[serde(skip)]
    access: String,
    #[serde(default)]
    user_id: u64,
}

fn valid(value: &str) -> bool {
    !value.is_empty()
        && value.len() <= 4096
        && value
            .bytes()
            .all(|byte| byte.is_ascii_graphic() && !b"\";,\\".contains(&byte))
}

pub(super) fn http(
    origin: &str,
    method: &str,
    path: &str,
    auth: &str,
    body: Option<&str>,
) -> Result<(u16, String), ()> {
    #[cfg(test)]
    if origin.starts_with("mock:") {
        return tests::respond(origin, method, path, auth, body);
    }
    let mut cmd = crate::proc::std_cmd(crate::proc::Kind::Net, "curl");
    cmd.arg("-q");
    if let Some(data) = body {
        cmd.args(["--data-raw", data]);
    }
    let mut child = cmd
        .args([
            "-s",
            "--max-time",
            "12",
            "--max-filesize",
            "1048576",
            "-X",
            method,
            "-H",
            "@-",
            "-D",
            "-",
            "-w",
            "\n%{http_code}",
            "--url",
        ])
        .arg(format!("{origin}{path}"))
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .map_err(|_| ())?;
    let sent = writeln!(
        child.stdin.take().ok_or(())?,
        "Origin: {origin}\nAccept: application/json\nContent-Type: application/json\n{auth}"
    );
    let output = child.wait_with_output().map_err(|_| ())?;
    if sent.is_err() || !output.status.success() {
        return Err(());
    }
    let raw = String::from_utf8(output.stdout).map_err(|_| ())?;
    let (response, code) = raw.rsplit_once('\n').ok_or(())?;
    Ok((code.parse().map_err(|_| ())?, response.to_owned()))
}

async fn post(origin: &str, action: &'static str, refresh: &str) -> Result<(u16, String), ()> {
    if !valid(refresh) {
        return Err(());
    }
    let origin = origin.to_owned();
    let header = format!("Cookie: new_api_refresh={refresh}");
    tokio::task::spawn_blocking(move || {
        http(
            &origin,
            "POST",
            &format!("/api/user/auth/{action}"),
            &header,
            None,
        )
    })
    .await
    .map_err(|_| ())?
}

fn verified(response: &str, previous: &str) -> Result<Session, ()> {
    let (headers, body) = response.rsplit_once("\r\n\r\n").ok_or(())?;
    let mut refresh = previous;
    for line in headers
        .rsplit("\r\n\r\n")
        .next()
        .unwrap_or_default()
        .lines()
    {
        let Some((key, value)) = line.split_once(':') else {
            continue;
        };
        if !key.eq_ignore_ascii_case("set-cookie") {
            continue;
        }
        if let Some(cookie) = value.trim().strip_prefix("new_api_refresh=") {
            refresh = cookie.split(';').next().ok_or(())?;
        }
    }
    let reply: Value = serde_json::from_str(body).map_err(|_| ())?;
    let bundle = &reply["data"];
    let user = &bundle["user"];
    if !valid(refresh)
        || reply["success"] != true
        || !bundle["access_token"].as_str().is_some_and(valid)
        || user["id"].as_u64().unwrap_or_default() == 0
    {
        return Err(());
    }
    let name = ["display_name", "username"]
        .iter()
        .filter_map(|field| user[*field].as_str())
        .map(str::trim)
        .find(|name| {
            !name.is_empty()
                && name.len() <= 256
                && !name.chars().any(char::is_control)
                && !name.contains(refresh)
                && !name.contains(previous)
                && !name.contains(bundle["access_token"].as_str().unwrap_or_default())
        })
        .unwrap_or("TokenLink");
    Ok(Session {
        refresh: refresh.into(),
        name: name.into(),
        access: bundle["access_token"].as_str().ok_or(())?.into(),
        user_id: user["id"].as_u64().ok_or(())?,
    })
}

fn remove(path: &Path) -> Result<(), ()> {
    match fs::remove_file(path) {
        Ok(()) => Ok(()),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(()),
        Err(_) => Err(()),
    }
}

fn saved_session(home: &Path) -> Option<Session> {
    fs::read(home.join("secrets/tokenlink.json"))
        .ok()
        .and_then(|b| serde_json::from_slice::<Session>(&b).ok())
        .filter(|s| valid(&s.refresh))
}

pub(super) fn session_owner(home: &Path) -> Option<u64> {
    saved_session(home).map(|s| s.user_id)
}

pub(super) async fn status(home: &Path) -> Result<Value, ()> {
    let _guard = SESSION_LOCK.lock().await;
    let saved = saved_session(home);
    Ok(Metadata::read(home)?.view(saved.as_ref().map(|s| s.name.as_str())))
}

async fn run(
    home: &Path,
    origin: &str,
    accounts: &Arc<Accounts>,
    params: &Value,
) -> Result<Value, ()> {
    let _guard = SESSION_LOCK.lock().await;
    let path = home.join("secrets/tokenlink.json");
    let saved = saved_session(home);
    let op = params["op"].as_str().ok_or(())?;
    let mut meta = Metadata::read(home)?;
    if op == "tokenlink_logout" || (op == "tokenlink_refresh" && saved.is_none()) {
        remove(&path)?;
        meta.clear(home, accounts).await?;
        if let Some(s) = saved {
            let _ = post(origin, "logout", &s.refresh).await;
        }
        return Ok(meta.view(None));
    }
    let refresh = match op {
        "tokenlink_login" => params["refresh"].as_str().ok_or(())?,
        "tokenlink_refresh" => &saved.as_ref().ok_or(())?.refresh,
        _ => return Err(()),
    };
    let (code, response) = post(origin, "refresh", refresh).await?;
    if code == 401 && op == "tokenlink_refresh" {
        remove(&path)?;
        meta.clear(home, accounts).await?;
        return Ok(meta.view(None));
    }
    if code != 200 {
        return Err(());
    }
    let session = verified(&response, refresh)?;
    super::write_private(home, path, &session).map_err(|_| ())?;
    meta.sync(home, accounts, origin, session.user_id, &session.access)
        .await?;
    Ok(meta.view(Some(&session.name)))
}

pub(super) async fn handle(
    home: PathBuf,
    accounts: Arc<Accounts>,
    params: &Value,
) -> Result<Value, ()> {
    let params = params.clone();
    // Keep ownership of the lock through persistence even if the caller disconnects.
    tokio::spawn(async move { run(&home, ORIGIN, &accounts, &params).await })
        .await
        .map_err(|_| ())?
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn rejects_markers_and_legacy_credentials() {
        let home = crate::plat::tmp::dir("tokenlink-legacy");
        let mgr = Arc::new(Accounts::open(&home, Arc::new(|_| Err(String::new()))));
        super::super::write_secrets(
            &home,
            &super::super::Secrets {
                url: super::super::DEFAULT_URL.into(),
                token: "dummy".into(),
                ..Default::default()
            },
        )
        .unwrap();
        assert!(super::super::read_secrets(&home).is_none());
        assert!(crate::net::enterprise_hub::read_credentials_pub(&home)
            .unwrap()
            .is_none());
        assert_eq!(
            run(&home, ORIGIN, &mgr, &json!({"op":"tokenlink_refresh"}))
                .await
                .unwrap()["connected"],
            false
        );
        assert!(verified("\r\n\r\n{\"success\":true}", "marker").is_err());
        assert!(!valid("a\r\nb"));
    }

    #[tokio::test]
    async fn rotates_private_session_and_logs_out() {
        use std::io::{BufRead, BufReader};
        let home = crate::plat::tmp::dir("tokenlink-login");
        let mock = Mock::new(vec![
            login(4),
            reply("POST", "/api/user/auth/logout", Value::Null),
        ]);
        let (origin, server) = match std::net::TcpListener::bind("127.0.0.1:0") {
            Ok(listener) => {
                let origin = format!("http://{}", listener.local_addr().unwrap());
                let server = std::thread::spawn(move || {
                    for (action, expected) in [("refresh", "first"), ("logout", "second")] {
                        let (mut socket, _) = listener.accept().unwrap();
                        let lines: Vec<_> = BufReader::new(&socket)
                            .lines()
                            .map(Result::unwrap)
                            .take_while(|line| !line.is_empty())
                            .collect();
                        assert!(lines[0].starts_with(&format!("POST /api/user/auth/{action} ")));
                        assert!(lines
                            .iter()
                            .any(|line| line == &format!("Cookie: new_api_refresh={expected}")));
                        let body = json!({"success":true,"data":login(4).data}).to_string();
                        write!(socket,"HTTP/1.1 200 OK\r\nSet-Cookie: new_api_refresh=second; HttpOnly\r\nContent-Length: {}\r\n\r\n{body}",body.len()).unwrap();
                    }
                });
                (origin, Some(server))
            }
            Err(e) if e.kind() == std::io::ErrorKind::PermissionDenied => (mock.0.clone(), None),
            Err(e) => panic!("{e}"),
        };
        let mgr = Arc::new(Accounts::open(&home, Arc::new(|_| Err(String::new()))));
        let view = run(
            &home,
            &origin,
            &mgr,
            &json!({"op":"tokenlink_login","refresh":"first"}),
        )
        .await
        .unwrap();
        assert_eq!(view["name"], "Alex");
        assert_eq!(view["syncError"], "missing");
        assert!(!view.to_string().contains("second"));
        let path = home.join("secrets/tokenlink.json");
        assert!(!fs::read_to_string(&path).unwrap().contains("temporary"));
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            assert_eq!(
                fs::metadata(&path).unwrap().permissions().mode() & 0o777,
                0o600
            );
            assert_eq!(
                fs::metadata(path.parent().unwrap())
                    .unwrap()
                    .permissions()
                    .mode()
                    & 0o777,
                0o700
            );
        }
        run(&home, &origin, &mgr, &json!({"op":"tokenlink_logout"}))
            .await
            .unwrap();
        assert!(!path.exists());
        if let Some(server) = server {
            server.join().unwrap();
        } else {
            mock.done()
        }
    }

    // Scripted HTTP transport for machines where even loopback listeners are unavailable.
    use crate::settings::accounts_io::{MemTokens, Tokens};
    use std::{
        collections::{HashMap, VecDeque},
        sync::{LazyLock, Mutex},
    };
    struct Reply {
        method: &'static str,
        path: &'static str,
        code: u16,
        data: Value,
    }
    static SCRIPTS: LazyLock<Mutex<HashMap<String, VecDeque<Reply>>>> =
        LazyLock::new(Default::default);
    struct Mock(String);
    impl Mock {
        fn new(script: Vec<Reply>) -> Self {
            let id = format!("mock:{}", crate::settings::accounts_io::new_id());
            SCRIPTS.lock().unwrap().insert(id.clone(), script.into());
            Self(id)
        }
        fn done(&self) {
            assert!(SCRIPTS.lock().unwrap()[&self.0].is_empty())
        }
    }
    impl Drop for Mock {
        fn drop(&mut self) {
            SCRIPTS.lock().unwrap().remove(&self.0);
        }
    }
    pub(super) fn respond(
        origin: &str,
        method: &str,
        path: &str,
        auth: &str,
        body: Option<&str>,
    ) -> Result<(u16, String), ()> {
        let r = SCRIPTS.lock().unwrap().get_mut(origin).unwrap().pop_front();
        let r = r.expect("unexpected HTTP call");
        assert_eq!((method, path), (r.method, r.path));
        if path.starts_with("/api/user/auth/") {
            let marker = if path.ends_with("logout") || r.code == 401 {
                "second"
            } else {
                "first"
            };
            assert!(auth == format!("Cookie: new_api_refresh={marker}"));
        } else {
            assert!(auth == "Authorization: Bearer temporary")
        }
        if path == "/api/token/" {
            let v: Value = serde_json::from_str(body.unwrap()).unwrap();
            assert_eq!(
                v,
                json!({"name":"Backplane","remain_quota":0,"expired_time":-1,"unlimited_quota":true,"model_limits_enabled":false,"model_limits":"","allow_ips":"","allow_user_quota_query":true,"group":"","auto_groups":[],"cross_group_retry":false})
            );
        }
        let v = json!({"success":r.code==200,"data":r.data});
        Ok((
            r.code,
            format!(
                "HTTP/1.1 {}\r\nSet-Cookie: new_api_refresh=second; HttpOnly\r\n\r\n{v}",
                r.code
            ),
        ))
    }
    fn reply(method: &'static str, path: &'static str, data: Value) -> Reply {
        Reply {
            method,
            path,
            data,
            code: 200,
        }
    }
    fn login(id: u64) -> Reply {
        reply(
            "POST",
            "/api/user/auth/refresh",
            json!({"access_token":"temporary","user":{"id":id,"username":"Alex"}}),
        )
    }
    fn balance() -> Reply {
        reply("GET", "/api/user/self", json!({"quota":333}))
    }
    fn list(rows: Value) -> Reply {
        reply("GET", "/api/token/?p=1&size=100", json!({"items":rows}))
    }
    fn active() -> Reply {
        list(json!([{"id":7,"key":"***","name":"Backplane","status":1,"expired_time":-1}]))
    }
    fn key() -> Reply {
        reply("POST", "/api/token/7/key", json!({"key":"dummy-value"}))
    }
    fn manager(home: &Path) -> Arc<Accounts> {
        let mgr = Arc::new(Accounts::open(
            home,
            Arc::new(|p| {
                if p == "codex" {
                    Ok("standin".into())
                } else {
                    Err(String::new())
                }
            }),
        ));
        mgr.set_tokens(Arc::new(MemTokens::default()));
        mgr.set_gateway_get(Arc::new(|_, _| {
            Box::pin(async { Ok((200, json!({"data":[{"id":"gpt-test"}]}))) })
        }));
        mgr
    }
    async fn sign_in(home: &Path, mgr: &Arc<Accounts>, script: Vec<Reply>) -> Value {
        let mock = Mock::new(script);
        let view = run(
            home,
            &mock.0,
            mgr,
            &json!({"op":"tokenlink_login","refresh":"first"}),
        )
        .await
        .unwrap();
        mock.done();
        assert_eq!(view["connected"], true);
        view
    }

    #[tokio::test]
    async fn creates_once_reuses_id_and_keeps_only_vault_secret() {
        let home = crate::plat::tmp::dir("tokenlink-create");
        let mgr = manager(&home);
        let view = sign_in(
            &home,
            &mgr,
            vec![
                login(4),
                balance(),
                list(json!([{"id":9,"name":"Backplane","user_id":5}])),
                reply("POST", "/api/token/", Value::Null),
                active(),
                key(),
            ],
        )
        .await;
        assert_eq!(view["quota"], 333);
        assert_eq!(view["models"]["codex"], 1);
        assert!(view["models"]["claude"].is_null());
        let id = mgr.ids()[0].clone();
        assert!(mgr.token(&id).as_deref() == Some("sk-dummy-value"));
        let path = home.join("secrets/tokenlink-models.json");
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            assert_eq!(
                fs::metadata(&path).unwrap().permissions().mode() & 0o777,
                0o600
            );
        }
        for content in [
            view.to_string(),
            mgr.snapshot().to_string(),
            fs::read_to_string(path).unwrap(),
            fs::read_to_string(mgr.root().join("profiles.json")).unwrap(),
        ] {
            for marker in ["dummy-value", "temporary", "first", "second"] {
                assert!(!content.contains(marker))
            }
        }
        let mut full = key();
        full.data["key"] = json!("sk-dummy-value");
        let view = sign_in(
            &home,
            &mgr,
            vec![
                login(4),
                Reply {
                    code: 503,
                    ..balance()
                },
                list(json!([{"id":7,"name":"renamed","status":1,"expired_time":0}])),
                full,
            ],
        )
        .await;
        assert_eq!(view["syncError"], "");
        assert_eq!(mgr.ids(), [id]);
        assert_eq!(status(&home).await.unwrap(), view);
    }

    #[tokio::test]
    async fn disabled_or_expired_never_recreated() {
        for (status, end) in [(2, -1), (1, 3)] {
            let home = crate::plat::tmp::dir("tokenlink-disabled");
            let mgr = manager(&home);
            let v = sign_in(
                &home,
                &mgr,
                vec![
                    login(4),
                    balance(),
                    list(json!([{"id":7,"name":"Backplane","status":status,"expired_time":end}])),
                ],
            )
            .await;
            assert_eq!(v["syncError"], "disabled");
            assert!(mgr.ids().is_empty());
        }
    }

    struct Locked;
    impl Tokens for Locked {
        fn get(&self, _: &str) -> Option<String> {
            None
        }
        fn put(&self, _: &str, _: &str, _: &str) -> bool {
            false
        }
        fn del(&self, _: &str) {}
        fn open(&self) -> bool {
            false
        }
    }

    #[tokio::test]
    async fn switch_logout_unauthorized_and_locked_vault_retry_only_owned_ids() {
        let home = crate::plat::tmp::dir("tokenlink-cleanup");
        let mgr = manager(&home);
        let vault = Arc::new(MemTokens::default());
        mgr.set_tokens(vault.clone());
        let manual=mgr.request(&json!({"op":"add","kind":"gateway","label":"TokenLink","baseUrl":format!("{ORIGIN}/v1"),"provider":"codex","key":"manual-dummy"})).await["made"].as_str().unwrap().to_string();
        let named = mgr
            .request(&json!({"op":"add","label":"Local","provider":"codex"}))
            .await["made"]
            .as_str()
            .unwrap()
            .to_string();
        let script = |n| vec![login(n), balance(), active(), key()];
        sign_in(&home, &mgr, script(4)).await;
        let old = mgr.ids()[2].clone();
        sign_in(&home, &mgr, script(5)).await;
        assert!(
            !mgr.ids().contains(&old)
                && mgr.token(&old).is_none()
                && !mgr.root().join(old).exists()
        );
        let id = mgr.ids()[2].clone();
        mgr.set_tokens(Arc::new(Locked));
        let mock = Mock::new(vec![reply("POST", "/api/user/auth/logout", Value::Null)]);
        let view = run(&home, &mock.0, &mgr, &json!({"op":"tokenlink_logout"}))
            .await
            .unwrap();
        mock.done();
        assert_eq!(view["cleanupPending"], true);
        assert!(vault.get(&id).is_some());
        mgr.set_tokens(vault);
        sign_in(&home, &mgr, script(5)).await;
        assert!(mgr.token(&id).is_none());
        let mut expired = login(5);
        expired.code = 401;
        let mock = Mock::new(vec![expired]);
        let view = run(&home, &mock.0, &mgr, &json!({"op":"tokenlink_refresh"}))
            .await
            .unwrap();
        assert_eq!(view["connected"], false);
        assert_eq!(view["cleanupPending"], false);
        assert!(!home.join("secrets/tokenlink.json").exists());
        assert!(mgr.token(&manual).is_some());
        assert_eq!(mgr.ids(), [manual, named]);
    }

    #[tokio::test]
    async fn cleanup_waits_for_the_owned_child_and_blocks_stale_plans() {
        use crate::settings::accounts_hub::Busy;
        let home = crate::plat::tmp::dir("tokenlink-busy");
        let mgr = manager(&home);
        sign_in(&home, &mgr, vec![login(4), balance(), active(), key()]).await;
        let id = mgr.ids()[0].clone();
        let other = mgr
            .request(&json!({"op":"add","label":"Local","provider":"codex"}))
            .await["made"]
            .as_str()
            .unwrap()
            .to_string();
        let guard = Busy::for_thread(mgr.clone(), &id, "owned").unwrap();
        let _local = Busy::for_thread(mgr.clone(), &other, "local").unwrap();
        assert_eq!(mgr.threads_on(&id), ["owned"]);
        let mock = Mock::new(vec![reply("POST", "/api/user/auth/logout", Value::Null)]);
        let request = json!({"op":"tokenlink_logout"});
        let (v, ()) = tokio::join!(run(&home, &mock.0, &mgr, &request), async {
            while home.join("secrets/tokenlink.json").exists() {
                tokio::task::yield_now().await
            }
            assert!(mgr.ids().contains(&id));
            drop(guard);
        });
        assert_eq!(v.unwrap()["cleanupPending"], false);
        assert!(Busy::for_thread(mgr.clone(), &id, "late").is_err());
        assert_eq!(mgr.runs_on("local"), Some(other));
    }

    #[tokio::test]
    async fn old_session_refresh_adds_later_install_and_serializes_with_logout() {
        let home = crate::plat::tmp::dir("tokenlink-upgrade");
        super::super::write_private(
            &home,
            home.join("secrets/tokenlink.json"),
            &json!({"refresh":"first","name":"Alex"}),
        )
        .unwrap();
        let mgr = manager(&home);
        let mock = Mock::new(vec![login(4), balance(), active(), key()]);
        let refresh = json!({"op":"tokenlink_refresh"});
        let view = run(&home, &mock.0, &mgr, &refresh).await.unwrap();
        assert_eq!(view["models"]["codex"], 1);
        mock.done();
        let before = mgr.ids();
        let vault = Arc::new(MemTokens::default());
        vault.put(&before[0], "TokenLink", &mgr.token(&before[0]).unwrap());
        let absent = home.join("mock-cli");
        let mgr = Arc::new(Accounts::open(&home, Arc::new(move |_| Ok(absent.clone()))));
        mgr.set_tokens(vault);
        mgr.set_gateway_get(Arc::new(|_, _| {
            Box::pin(async {
                Ok((
                    200,
                    json!({"data":[{"id":"claude-test"},{"id":"gpt-test"}]}),
                ))
            })
        }));
        let script = || vec![login(4), balance(), active(), key()];
        let view = sign_in(&home, &mgr, script()).await;
        assert_eq!(view["models"], json!({"claude":2,"codex":2}));
        assert_eq!(mgr.ids()[0], before[0]);
        assert_eq!(mgr.ids().len(), 2);
        // Once the first future has queued on the lock, logout must finish last.
        let mut calls = script();
        calls.push(reply("POST", "/api/user/auth/logout", Value::Null));
        let mock = Mock::new(calls);
        let login = json!({"op":"tokenlink_login","refresh":"first"});
        let logout = json!({"op":"tokenlink_logout"});
        let (first, last) =
            tokio::join!(biased;run(&home,&mock.0,&mgr,&login),run(&home,&mock.0,&mgr,&logout));
        assert_eq!(first.unwrap()["connected"], true);
        assert_eq!(last.unwrap()["connected"], false);
        mock.done();
        assert!(mgr.ids().is_empty());
    }
}
