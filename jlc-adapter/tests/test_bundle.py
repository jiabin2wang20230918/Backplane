"""一体安装：hub 与适配服务之间的约定、随 hub 退出、端口被占，以及打包脚本做出来的目录。不联网，发行包用现做的假归档代替。"""
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

from jlc_adapter import config, live

ROOT = Path(__file__).resolve().parent.parent
REPO = ROOT.parent
HUB = REPO / "native" / "host" / "src"
SCRIPT = REPO / "scripts" / "jlc-adapter.py"


def get(url):
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url, timeout=10) as r:
        return json.loads(r.read())


@unittest.skipUnless((HUB / "settings" / "jlc_adapter.rs").is_file(), "不在 Backplane 仓库里")
class HubSource(unittest.TestCase):
    def setUp(self):
        self.source = (HUB / "settings" / "jlc_adapter.rs").read_text(encoding="utf-8").split("#[cfg(test)]", 1)[0]
        self.fab = (HUB / "settings" / "fab.rs").read_text(encoding="utf-8")

    def test_the_hubs_default_server_is_the_adapters_default_address_on_the_domestic_site(self):
        s = config.load([], {})
        self.assertIn(f'pub const DEFAULT_SERVER: &str = "http://{s.host}:{s.port}";', self.fab)
        self.assertIn(f"const PORT: u16 = {s.port};", self.source)
        self.assertEqual(s.site, "cn")
        self.assertNotIn("--site", self.source, "站点用适配服务自己的默认值，hub 不指定")

    def test_the_hubs_arguments_are_understood(self):
        for word in ("--host", "127.0.0.1", "--port", "--exit-on-stdin-close"):
            self.assertIn(f'"{word}"', self.source)
        s = config.load(["--host", "127.0.0.1", "--port", "8787", "--exit-on-stdin-close"], {"JLC_ADAPTER_PORT": "9000"})
        self.assertEqual((s.port, s.exit_on_stdin_close), (8787, True))
        self.assertFalse(config.load([], {}).exit_on_stdin_close, "手动运行时不看标准输入")

    def test_the_hub_runs_only_the_bundled_python(self):
        self.assertIn("tokio_cmd(Kind::Local, &f.python)", self.source)
        self.assertNotIn('"python3")', self.source.replace('.join("python3")', ""), "不按名字从 PATH 里找")

    def test_it_is_started_before_orders_are_followed_and_stopped_at_the_hubs_end(self):
        main = (HUB / "main.rs").read_text(encoding="utf-8")
        self.assertLess(main.index("jlc_adapter::start("), main.index("order::resume("))
        self.assertIn("jlc_adapter::shutdown();", (HUB / "restarting.rs").read_text(encoding="utf-8").split("pub fn on_exit()", 1)[1].split("\n}", 1)[0])


class Process(unittest.TestCase):
    """照 hub 的写法起真的进程，端口换成随机的。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def start(self, port="0"):
        env = {k: v for k, v in os.environ.items() if not k.startswith("JLC_ADAPTER_")}
        p = subprocess.Popen([sys.executable, "-I", "-X", "utf8", "-X", f"pycache_prefix={self.tmp.name}/pyc", str(ROOT / "run.py"), "--host", "127.0.0.1", "--port", port,
                              "--data-dir", self.tmp.name + "/data", "--exit-on-stdin-close"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env, encoding="utf-8")
        self.addCleanup(p.stdout.close)
        self.addCleanup(self.end, p)
        return p, p.stdout.readline()

    @staticmethod
    def end(p):
        if p.poll() is None:
            p.kill()
            p.wait(10)
        p.stdin.close()

    def test_it_serves_while_its_stdin_is_open_and_ends_when_it_closes(self):
        p, line = self.start()
        url = re.search(r"http://127\.0\.0\.1:\d+", line).group()
        health = get(url + "/v1/health")
        self.assertEqual((health["service"], health["pricing"], health["site"]), ("jlc-adapter", True, "cn"))
        self.assertIsNone(p.poll())
        p.stdin.close()
        self.assertEqual(p.wait(15), 0)

    def test_a_second_one_on_the_same_port_gives_up_and_leaves_the_first(self):
        p, line = self.start()
        port = re.search(r":(\d+)", line).group(1)
        q, said = self.start(port)
        self.assertEqual(q.wait(15), 1)
        self.assertIn(f"监听 127.0.0.1:{port} 失败", said)
        self.assertIsNone(p.poll())
        self.assertEqual(get(f"http://127.0.0.1:{port}/v1/health")["service"], "jlc-adapter")


class Commands(unittest.TestCase):
    def test_a_bundled_python_is_named_by_its_full_path(self):
        self.assertEqual(config.python_command(), ["python3"])
        bundled = str(config.ROOT / "python" / "bin" / "python3")
        with mock.patch.object(config.sys, "executable", bundled):
            self.assertEqual(config.python_command(), [bundled, "-IB"])
            said = live.command("show", "q_1", Path("data"), 7)
        self.assertNotRegex(said, r"^python3 ")
        self.assertIn("price.py", said)


@unittest.skipUnless(SCRIPT.is_file(), "不在 Backplane 仓库里")
class Bundle(unittest.TestCase):
    UNIX = {"python/bin/python3.13": 0o755, "python/lib/libpython3.13.so.1.0": 0o755, "python/lib/python3.13/os.py": 0o644, "python/lib/python3.13/lib-dynload/_ssl.so": 0o755,
            "python/lib/python3.13/test/test_os.py": 0o644, "python/lib/python3.13/site-packages/pip/__init__.py": 0o644, "python/lib/python3.13/lib-dynload/_tkinter.so": 0o755,
            "python/lib/python3.13/config-3.13-x/Makefile": 0o644, "python/lib/tcl9.0/init.tcl": 0o644, "python/include/python3.13/Python.h": 0o644, "python/share/terminfo/a:b": 0o644}
    WINDOWS = {"python/python.exe": 0o644, "python/python313.dll": 0o644, "python/Lib/os.py": 0o644, "python/DLLs/_ssl.pyd": 0o644, "python/DLLs/_tkinter.pyd": 0o644,
               "python/Lib/test/test_os.py": 0o644, "python/tcl/tcl8.6/init.tcl": 0o644, "python/libs/python313.lib": 0o644}
    LINKS = {"python/bin/python3": "python3.13", "python/bin/python": "python3.13", "python/lib/libpython3.13.so": "libpython3.13.so.1.0"}

    def setUp(self):
        spec = importlib.util.spec_from_file_location("jlc_adapter_bundle", SCRIPT)
        self.m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.m)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.dest = self.dir / "pkg" / "jlc-adapter"

    def lock(self, target, files, links=()):
        """一份只含 `target` 的版本锁，和缓存里对得上它的假归档。"""
        lock = {"source": "https://nowhere.invalid", "release": "1", "python": "3.13.0", "targets": {target: {"triple": "t", "sha256": ""}}}
        path = self.dir / "cache" / self.m.file_name(lock, target)
        path.parent.mkdir(exist_ok=True)
        with tarfile.open(path, "w:gz") as tar:
            for name, mode in files.items():
                info = tarfile.TarInfo(name)
                info.mode, info.size = mode, 1
                tar.addfile(info, io.BytesIO(b"x"))
            for name, to in dict(links).items():
                info = tarfile.TarInfo(name)
                info.type, info.linkname = tarfile.SYMTYPE, to
                tar.addfile(info)
        lock["targets"][target]["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
        return lock

    def build(self, lock):
        target = next(iter(lock["targets"]))
        with contextlib.redirect_stderr(io.StringIO()):
            self.m.build(self.dest, target, lock, self.dir / "cache")
        return {p.relative_to(self.dest / "python").as_posix() for p in (self.dest / "python").rglob("*") if p.is_file()}

    def other(self, *targets):
        return next(t for t in targets if t != self.m.host())  # 假的 Python 跑不起来，所以挑一个不是本机的平台

    def test_macos_and_linux_get_one_real_program_and_no_links(self):
        got = self.build(self.lock(self.other("linux-x64", "darwin-arm64"), self.UNIX, self.LINKS))
        self.assertEqual(got, {"bin/python3", "lib/libpython3.13.so.1.0", "lib/python3.13/os.py", "lib/python3.13/lib-dynload/_ssl.so", "PINNED.json"})
        self.assertFalse([p for p in self.dest.rglob("*") if p.is_symlink()], "更新器拒收带链接的归档")
        if os.name != "nt":
            self.assertTrue((self.dest / "python/bin/python3").stat().st_mode & 0o100)

    def test_windows_gets_python_exe(self):
        if self.m.host() == "windows-x64":
            self.skipTest("本机就是 Windows，假的 python.exe 跑不起来")
        self.assertEqual(self.build(self.lock("windows-x64", self.WINDOWS)), {"python.exe", "python313.dll", "Lib/os.py", "DLLs/_ssl.pyd", "PINNED.json"})

    def test_the_adapter_goes_with_it_without_its_tests(self):
        self.build(self.lock(self.other("linux-x64", "darwin-arm64"), self.UNIX, self.LINKS))
        for name in ("run.py", "price.py", "fill.py", "README.md", "skills/jlc-live-quote/SKILL.md", "skills/jlc-pcb-smt/SKILL.md"):
            self.assertEqual((self.dest / name).read_bytes(), (ROOT / name).read_bytes(), name)
        self.assertFalse((self.dest / "tests").exists())
        self.assertFalse(list(self.dest.rglob("__pycache__")))

    def test_nothing_unpinned_or_altered_is_used(self):
        target = self.other("linux-x64", "darwin-arm64")
        lock = self.lock(target, self.UNIX, self.LINKS)
        lock["targets"][target]["sha256"] = ""
        with self.assertRaisesRegex(self.m.Refused, "no sha256 is pinned"):
            self.build(lock)
        lock["targets"][target]["sha256"] = "0" * 64
        with mock.patch.object(self.m, "download", lambda _lock, _name, to: to.write_bytes(b"other")), self.assertRaisesRegex(self.m.Refused, "does not match its pinned sha256"):
            self.build(lock)
        self.assertFalse(self.dest.exists())

    def test_a_link_or_a_path_outside_is_refused(self):
        target = self.other("linux-x64", "darwin-arm64")
        with self.assertRaisesRegex(self.m.Refused, "holds a link"):
            self.build(self.lock(target, self.UNIX, {**self.LINKS, "python/lib/python3.13/passwd": "/etc/passwd"}))
        with self.assertRaisesRegex(self.m.Refused, "cannot be shipped"):
            self.build(self.lock(target, {**self.UNIX, "python/lib/python3.13/../../../../evil": 0o644}, self.LINKS))
        self.assertFalse((self.dir / "evil").exists())

    def test_the_lock_names_every_release_target(self):
        lock = self.m.read_lock(self.m.LOCK)
        self.assertEqual(set(lock["targets"]), {"darwin-arm64", "linux-x64", "linux-arm64", "windows-x64"})
        for target, x in lock["targets"].items():
            self.assertRegex(x["sha256"], r"^([0-9a-f]{64})?$", target)
        release = (REPO / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
        self.assertEqual(release.count("python3 scripts/jlc-adapter.py build $d/jlc-adapter --target ${{ matrix.target }}"), 2, "macOS / Linux 一处，Windows 一处")


if __name__ == "__main__":
    unittest.main()
