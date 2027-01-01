use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::{
    fs,
    io::Write,
    path::{Path, PathBuf},
    process::Stdio,
};

const ORIGIN: &str = "https://tokenlink.one";
static SESSION_LOCK: std::sync::Mutex<()> = std::sync::Mutex::new(());

#[derive(Serialize, Deserialize)]
struct Session {
    refresh: String,
    name: String,
}

fn valid(value: &str) -> bool {
    !value.is_empty()
        && value.len() <= 4096
        && value
            .bytes()
            .all(|byte| byte.is_ascii_graphic() && !b"\";,\\".contains(&byte))
}

fn post(origin: &str, action: &str, refresh: &str) -> Result<(u16, String), ()> {
    if !valid(refresh) {
        return Err(());
    }
    let mut child = crate::proc::std_cmd(crate::proc::Kind::Net, "curl")
        .args([
            "-q",
            "-s",
            "--max-time",
            "12",
            "--max-filesize",
            "1048576",
            "-X",
            "POST",
            "-H",
            "@-",
            "-D",
            "-",
            "-w",
            "\n%{http_code}",
            "--url",
        ])
        .arg(format!("{origin}/api/user/auth/{action}"))
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .map_err(|_| ())?;
    let sent = writeln!(
        child.stdin.take().ok_or(())?,
        "Origin: {origin}\nAccept: application/json\nCookie: new_api_refresh={refresh}"
    );
    let output = child.wait_with_output().map_err(|_| ())?;
    if sent.is_err() || !output.status.success() {
        return Err(());
    }
    let raw = String::from_utf8(output.stdout).map_err(|_| ())?;
    let (response, code) = raw.rsplit_once('\n').ok_or(())?;
    Ok((code.parse().map_err(|_| ())?, response.to_owned()))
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
        .find(|name| !name.is_empty() && name.len() <= 256 && !name.chars().any(char::is_control))
        .ok_or(())?;
    Ok(Session {
        refresh: refresh.into(),
        name: name.into(),
    })
}

fn remove(path: &Path) -> Result<(), ()> {
    match fs::remove_file(path) {
        Ok(()) => Ok(()),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(()),
        Err(_) => Err(()),
    }
}

fn run(home: &Path, origin: &str, params: &Value) -> Result<Value, ()> {
    let _guard = SESSION_LOCK.lock().map_err(|_| ())?;
    let path = home.join("secrets/tokenlink.json");
    let saved = fs::read(&path)
        .ok()
        .and_then(|bytes| serde_json::from_slice::<Session>(&bytes).ok())
        .filter(|session| valid(&session.refresh));
    let signed_out = json!({"provider":"tokenlink", "connected":false});
    let session = match params["op"].as_str().ok_or(())? {
        "tokenlink_logout" => {
            remove(&path)?;
            if let Some(session) = saved {
                let _ = post(origin, "logout", &session.refresh);
            }
            return Ok(signed_out);
        }
        "tokenlink_status" => match saved {
            Some(session) => session,
            None => return Ok(signed_out),
        },
        action @ ("tokenlink_login" | "tokenlink_refresh") => {
            let login = action == "tokenlink_login";
            let refresh = if login {
                params["refresh"].as_str().ok_or(())?
            } else if let Some(session) = &saved {
                &session.refresh
            } else {
                return Ok(signed_out);
            };
            let (code, response) = post(origin, "refresh", refresh)?;
            if code == 401 && !login {
                remove(&path)?;
                return Ok(signed_out);
            }
            if code != 200 {
                return Err(());
            }
            let session = verified(&response, refresh)?;
            super::write_private(home, path, &session).map_err(|_| ())?;
            session
        }
        _ => return Err(()),
    };
    Ok(json!({"provider":"tokenlink", "connected":true, "name":session.name}))
}

pub(super) async fn handle(home: PathBuf, params: &Value) -> Result<Value, ()> {
    let params = params.clone();
    tokio::task::spawn_blocking(move || run(&home, ORIGIN, &params))
        .await
        .map_err(|_| ())?
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rejects_markers_and_legacy_credentials() {
        let home = crate::plat::tmp::dir("tokenlink-legacy");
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
            run(&home, ORIGIN, &json!({"op":"tokenlink_refresh"})).unwrap()["connected"],
            false
        );
        assert!(verified("\r\n\r\n{\"success\":true}", "marker").is_err());
        assert!(!valid("a\r\nb"));
    }

    #[test]
    fn rotates_private_session_and_logs_out() {
        use std::io::{BufRead, BufReader};
        let home = crate::plat::tmp::dir("tokenlink-login");
        let listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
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
                let body = r#"{"success":true,"data":{"access_token":"temporary","user":{"id":4,"username":"Alex"}}}"#;
                write!(socket,"HTTP/1.1 200 OK\r\nSet-Cookie: new_api_refresh=second; HttpOnly\r\nContent-Length: {}\r\n\r\n{body}",body.len()).unwrap();
            }
        });
        let view = run(
            &home,
            &origin,
            &json!({"op":"tokenlink_login","refresh":"first"}),
        )
        .unwrap();
        assert_eq!(view["name"], "Alex");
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
        run(&home, &origin, &json!({"op":"tokenlink_logout"})).unwrap();
        assert!(!path.exists());
        server.join().unwrap();
    }
}
