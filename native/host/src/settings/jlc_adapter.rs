//! The JLC order adapter that ships beside the hub (`jlc-adapter/`, a folder of the build: scripts/jlc-adapter.py): the default order server,
//! `fab::DEFAULT_SERVER`, on this machine. The hub starts it and it ends with the hub, so an install needs no service started and no setting.
//!
//! One look at the port decides (`look`): nothing there, the hub starts its own; an adapter already there (started by hand, or another hub's) is
//! used as it is and never stopped from here; anything else is left alone, and the order service is down until the port is free. Down is said in
//! the hub's log, in the app (`guard::incident`) and as the reason on every estimate and quote (`refusal`), and nothing is sent to what holds the
//! port. It is no `guard::degraded` part: the guard rolls an update back for one of those, and a busy port is not the build's fault.
//!
//! Its Python is the build's own, by its full path. Never one from PATH: Windows has none, and macOS's /usr/bin/python3 opens an install window.
//! Its stdin is a pipe the hub holds and never writes to: it ends when that closes, however the hub ended (a crash or a kill too).
use super::fab;
use crate::proc::{self, Kind};
use serde_json::Value;
use std::{ffi::OsString, path::{Path, PathBuf}, process::Stdio, sync::{atomic::{AtomicBool, AtomicU32, Ordering::SeqCst}, Mutex}, time::{Duration, Instant}};

/// The one port: a quote's record keeps the address it was made at, so another port would lose the quotes there are.
const PORT: u16 = 8787;
/// A start answers within this, or it is ended and tried again.
const READY: Duration = Duration::from_secs(20);
/// How long a request waits for a start under way before it is tried anyway.
const START_WAIT: Duration = Duration::from_secs(15);
/// How often a port held by another program is looked at again.
const RECHECK: Duration = Duration::from_secs(30);
/// How often an adapter that is not ours is looked at, at most: once it is gone, the hub starts its own.
const SHARED: Duration = Duration::from_secs(15);
/// One that ran this long before it ended starts over with the short wait.
const HELD: Duration = Duration::from_secs(60);
const INCIDENT: &str = "Order service is not running";

#[derive(Clone, Debug, PartialEq, Eq)]
enum State {
    /// this hub does not look after it: a copy, safe mode, a test hub, another default address
    Unmanaged,
    Starting,
    Up,
    Down(String),
}
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Port { Free, Adapter, Taken }

static STATE: Mutex<State> = Mutex::new(State::Unmanaged);
/// The adapter this hub started, while it runs; 0 for none. The only process `shutdown` ever ends.
static CHILD: AtomicU32 = AtomicU32::new(0);
static STOPPING: AtomicBool = AtomicBool::new(false);

fn state() -> State { STATE.lock().unwrap_or_else(|e| e.into_inner()).clone() }
fn set(s: State) -> State { std::mem::replace(&mut *STATE.lock().unwrap_or_else(|e| e.into_inner()), s) }
fn up(how: &str) {
    if set(State::Up) != State::Up { eprintln!("backplane-hub: order service: {how}"); }
    crate::guard::incident_over(INCIDENT);
}
/// Down, said once per reason in the log; the app is told once until it is up again.
fn down(why: &str, tell: bool) {
    let was = set(State::Down(why.to_string()));
    if was == State::Down(why.to_string()) { return }
    if tell && !matches!(was, State::Down(_)) { crate::guard::incident(INCIDENT, "Buy it gets no quotes until it does", why) } else { eprintln!("backplane-hub: order service is not running: {why}"); }
}

/// Whether this hub runs the adapter: a real hub whose default order server is the adapter's address. The `order.server` setting does not count:
/// it can change while the hub runs, and quotes made here are still followed here. A test hub's default is a dead address (`fab::server_of`).
fn ours(copy: bool, safe: bool, default: &str) -> bool { !copy && !safe && default == fab::DEFAULT_SERVER }

/// At the hub's start, before the orders are followed again (`order::resume`). Returns at once.
pub fn start(home: &Path) {
    if !ours(crate::copy::on(), crate::guard::safe(), &fab::server_of("")) { return }
    set(State::Starting);
    let home = home.to_path_buf();
    tokio::spawn(async move { supervise(&home).await });
}
/// At the hub's end (`restarting::on_exit`): the adapter this hub started, and no other.
pub fn shutdown() {
    STOPPING.store(true, SeqCst);
    let pid = CHILD.swap(0, SeqCst);
    if pid > 0 { crate::plat::proc::kill_group(pid, crate::plat::proc::TERM); }
}
/// Why nothing may be sent to `url` now, or None. It blocks while a start is under way, so a card opened as the hub starts gets its answer.
pub(crate) fn refusal(url: &str) -> Option<String> {
    if !url.strip_prefix(fab::DEFAULT_SERVER).is_some_and(|rest| rest.is_empty() || rest.starts_with('/')) { return None }
    let end = Instant::now() + START_WAIT;
    loop {
        match state() {
            State::Down(why) => return Some(format!("the order service on this machine is not running: {why}")),
            State::Starting if Instant::now() < end => std::thread::sleep(Duration::from_millis(100)),
            _ => return None,
        }
    }
}

#[derive(Debug, PartialEq, Eq)]
struct Files { python: PathBuf, script: PathBuf }
/// The adapter and its Python in a build's folder.
fn files_in(build: &Path, windows: bool) -> Result<Files, String> {
    let d = build.join("jlc-adapter"); let py = d.join("python");
    let f = Files { python: if windows { py.join("python.exe") } else { py.join("bin").join("python3") }, script: d.join("run.py") };
    for p in [&f.script, &f.python] { if !p.is_file() { return Err(format!("this build has no {}", p.display())) } }
    Ok(f)
}
fn files() -> Result<Files, String> {
    let exe = std::env::current_exe().map_err(|e| format!("the hub's own folder is not known: {e}"))?;
    files_in(exe.parent().unwrap_or(Path::new("/")), cfg!(windows))
}
/// `-I`: none of the machine's Python settings (PYTHONHOME, a user site). The site is the adapter's own default, cn (`JLC_ADAPTER_SITE` changes it).
fn args(home: &Path, script: &Path) -> Vec<OsString> {
    let mut cache = OsString::from("pycache_prefix="); cache.push(home.join("cache").join("pycache"));
    let mut v: Vec<OsString> = ["-I", "-X", "utf8", "-X"].iter().map(OsString::from).collect();
    v.push(cache); v.push(script.as_os_str().to_os_string());
    v.extend(["--host", "127.0.0.1", "--port"].iter().map(OsString::from)); v.push(OsString::from(PORT.to_string())); v.push(OsString::from("--exit-on-stdin-close"));
    v
}

/// What curl said of `/v1/health`: 7 is a refused connection, so no one listens. Whatever else is no adapter's answer is another program.
fn port_of(code: Option<i32>, body: &[u8]) -> Port {
    match code {
        Some(7) => Port::Free,
        Some(0) if serde_json::from_slice::<Value>(body).is_ok_and(|v| v["service"] == "jlc-adapter") => Port::Adapter,
        _ => Port::Taken,
    }
}
async fn look_once() -> Result<Port, String> {
    let mut c = proc::tokio_cmd_probe(Kind::Net, "curl");
    c.args(["-q", "-sS", "--noproxy", fab::LOOPBACK_HOSTS, "--proto", "=http", "--max-redirs", "0", "--max-time", "5", "--max-filesize", "65536"]).arg(format!("{}/v1/health", fab::DEFAULT_SERVER));
    let o = proc::output(&mut c).await.map_err(|e| format!("curl, which reaches it, did not run: {e}"))?;
    Ok(port_of(o.status.code(), &o.stdout))
}
/// `look_once`, and once more before a port is called another program's: an adapter that is ending or very busy can miss one answer.
async fn look() -> Result<Port, String> {
    let first = look_once().await?;
    if first != Port::Taken { return Ok(first) }
    tokio::time::sleep(Duration::from_secs(1)).await;
    look_once().await
}

/// The wait before the next start after `fails` in a row.
fn backoff(fails: u32) -> Duration { Duration::from_secs(match fails { 0 | 1 => 1, 2 => 5, 3 => 30, _ => 60 }) }

async fn supervise(home: &Path) {
    let files = files(); let mut fails = 0u32;
    while !STOPPING.load(SeqCst) {
        match look().await {
            Err(why) => { down(&why, true); tokio::time::sleep(RECHECK).await }
            Ok(Port::Taken) => { down(&format!("port {PORT} is used by another program, which was left alone; it starts by itself once the port is free"), true); tokio::time::sleep(RECHECK).await }
            Ok(Port::Adapter) => {
                fails = 0; up(&format!("one already runs on port {PORT}: used as it is, and left running when this hub stops"));
                shared().await; set(State::Starting);
            }
            Ok(Port::Free) => {
                // a build made without it (a plain `cargo build`): said in the log only, and one started by hand is still found
                let f = match &files { Ok(f) => f, Err(why) => { down(why, false); tokio::time::sleep(RECHECK).await; continue } };
                let began = Instant::now(); let why = run(home, f).await;
                if STOPPING.load(SeqCst) { return }
                if began.elapsed() >= HELD { fails = 0 }
                fails += 1;
                // the first failure may be a race for the port with another hub: looked at again before anyone is told
                if fails == 1 { eprintln!("backplane-hub: order service: {why}; starting it again"); set(State::Starting); } else { down(&why, true) }
                tokio::time::sleep(backoff(fails)).await;
            }
        }
    }
}
/// Until an adapter that is not this hub's is gone. Looked at soon at first: after an update it may be the last hub's, about to end.
async fn shared() {
    let mut gap = Duration::from_secs(1);
    loop {
        tokio::time::sleep(gap).await;
        if STOPPING.load(SeqCst) || !matches!(look().await, Ok(Port::Adapter)) { return }
        gap = (gap * 2).min(SHARED);
    }
}
/// Starts it and stays until it has ended: why it did.
async fn run(home: &Path, f: &Files) -> String {
    let log = home.join("jlc-adapter.log");
    let mut c = proc::tokio_cmd(Kind::Local, &f.python);
    c.args(args(home, &f.script)).current_dir("/").stdin(Stdio::piped()).kill_on_drop(true);
    // this start's words only; the adapter leaves every quote's token out of them
    match std::fs::File::create(&log).and_then(|a| a.try_clone().map(|b| (a, b))) {
        Ok((a, b)) => { c.stdout(a).stderr(b); }
        Err(_) => { c.stdout(Stdio::null()).stderr(Stdio::null()); }
    }
    crate::plat::proc::own_group_tokio(&mut c);
    let mut child = match proc::spawn_off_worker(c).await { Ok(x) => x, Err(e) => return format!("{} did not start: {e}", f.python.display()) };
    let pid = child.id().unwrap_or(0);
    crate::plat::proc::adopt(pid, true); // Windows: its Job Object ends with the hub
    let stdin = child.stdin.take(); // held to the end of this: its close is the adapter's stop
    CHILD.store(pid, SeqCst);
    if STOPPING.load(SeqCst) { shutdown() } // the hub began to end while this one started
    let answers = async { while !matches!(look_once().await, Ok(Port::Adapter)) { tokio::time::sleep(Duration::from_millis(200)).await } };
    let ended_early = tokio::select! {
        s = proc::wait(&mut child) => Some(s),
        r = tokio::time::timeout(READY, answers) => if r.is_ok() { None } else { Some(Err(std::io::Error::other(format!("no answer in {} s", READY.as_secs())))) },
    };
    let why = match ended_early {
        Some(Ok(s)) => format!("it ended as it started ({s}): {}", last_line(&log)),
        Some(Err(e)) => format!("it did not start: {e}"),
        None => {
            up(&format!("the adapter answers on port {PORT} (pid {pid})"));
            match proc::wait(&mut child).await { Ok(s) => format!("it ended ({s})"), Err(e) => format!("it is gone: {e}") }
        }
    };
    CHILD.store(0, SeqCst); drop(stdin);
    proc::kill_and_reap(child); // nothing for one that has ended; one that never answered is ended here
    why
}
fn last_line(log: &Path) -> String {
    let t = String::from_utf8_lossy(&std::fs::read(log).unwrap_or_default()).into_owned();
    let last = t.lines().rev().map(str::trim).find(|l| !l.is_empty()).unwrap_or("it said nothing");
    last.chars().take(200).collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test] fn the_default_order_server_is_the_adapters_own_address() {
        assert_eq!(fab::DEFAULT_SERVER, format!("http://127.0.0.1:{PORT}"));
        assert!(ours(false, false, fab::DEFAULT_SERVER));
        assert!(!ours(true, false, fab::DEFAULT_SERVER), "a copy of a log"); assert!(!ours(false, true, fab::DEFAULT_SERVER), "safe mode");
        assert!(!ours(false, false, "http://127.0.0.1:9"), "a test hub, or a default changed by BACKPLANE_ORDER_SERVER");
    }
    #[test] fn only_an_adapters_own_answer_is_used_and_a_refused_connection_is_a_free_port() {
        assert_eq!(port_of(Some(7), b""), Port::Free);
        assert_eq!(port_of(Some(0), br#"{"ok":true,"pricing":true,"service":"jlc-adapter","site":"cn"}"#), Port::Adapter);
        for (code, body) in [(Some(0), &b"<html>hi</html>"[..]), (Some(0), &br#"{"ok":true,"service":"other"}"#[..]), (Some(0), &b""[..]), (Some(28), &b""[..]), (Some(52), &b""[..]), (None, &b""[..])] {
            assert_eq!(port_of(code, body), Port::Taken, "{code:?}");
        }
    }
    #[test] fn its_python_is_the_builds_own_by_full_path() {
        let d = crate::plat::tmp::dir("jlc-files");
        assert!(files_in(&d, false).unwrap_err().contains("run.py"), "a build without it says so");
        let put = |p: &str| { let p = d.join(p); std::fs::create_dir_all(p.parent().unwrap()).unwrap(); std::fs::write(p, "x").unwrap() };
        put("jlc-adapter/run.py"); assert!(files_in(&d, false).unwrap_err().contains("python3"), "never one from PATH");
        put("jlc-adapter/python/bin/python3"); let f = files_in(&d, false).unwrap(); assert!(f.python.starts_with(&*d) && f.script.starts_with(&*d));
        assert!(files_in(&d, true).unwrap_err().contains("python.exe")); put("jlc-adapter/python/python.exe"); assert!(files_in(&d, true).unwrap().python.ends_with("python.exe"));
    }
    #[test] fn it_is_started_apart_from_the_machines_python_on_loopback_and_ends_with_its_stdin() {
        let a: Vec<String> = args(Path::new("/h"), Path::new("/b/jlc-adapter/run.py")).iter().map(|x| x.to_string_lossy().into_owned()).collect();
        assert_eq!(a[0], "-I"); assert!(a[4].starts_with("pycache_prefix=")); assert_eq!(a[5], "/b/jlc-adapter/run.py");
        assert_eq!(a[6..], ["--host", "127.0.0.1", "--port", "8787", "--exit-on-stdin-close"]);
    }
    #[test] fn a_request_to_another_server_is_never_held_up() {
        assert_eq!(refusal("https://order.example.com/v1/quotes"), None); assert_eq!(refusal("http://127.0.0.1:87870/v1/health"), None);
        assert_eq!(refusal(fab::DEFAULT_SERVER), None, "a hub that does not run the adapter asks whatever is there");
        assert!(backoff(1) < backoff(2) && backoff(3) < backoff(9));
    }
}
