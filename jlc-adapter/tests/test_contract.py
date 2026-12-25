"""契约对照：直接读仓库里的 Rust 源码核对键集合与常量，并用真的 curl 按 hub 的写法走一遍真的进程。"""
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from jlc_adapter import catalog, config, service

from . import helpers as h

ROOT = Path(__file__).resolve().parent.parent
SETTINGS = ROOT.parent / "native" / "host" / "src" / "settings"


@unittest.skipUnless((SETTINGS / "order.rs").is_file(), "不在 Backplane 仓库里")
class RustSource(unittest.TestCase):
    def setUp(self):
        self.order = (SETTINGS / "order.rs").read_text(encoding="utf-8")
        self.view = (SETTINGS / "order_view.rs").read_text(encoding="utf-8")
        self.fab = (SETTINGS / "fab.rs").read_text(encoding="utf-8")

    def test_option_keys_are_the_hubs(self):
        body = self.order.split("pub fn allowed_fab_options", 1)[1].split("_ => return None", 1)[0]
        hub = {k: re.findall(r'"([^"]+)"', v) for k, v in re.findall(r'"(\w+)" => &\[([^\]]*)\]', body)}
        self.assertEqual({k: sorted(v) for k, v in hub.items()}, {k: sorted(v) for k, v in catalog.OPTIONS.items()})

    def test_accepted_files_are_the_hubs(self):
        t = self.order.split("name for name (its `is_gerber`", 1)[1]
        ok, bad = (re.findall(r'"([^"]*)"', t.split(f"for {w} in [", 1)[1].split("]", 1)[0]) for w in ("ok", "bad"))
        self.assertGreater(min(len(ok), len(bad)), 20)
        for f in ok:
            self.assertTrue(catalog.accepted_file(f"main/{f}"), f)
        for f in bad:
            self.assertFalse(catalog.accepted_file(f"main/{f}"), f)

    def test_constants_and_words_the_answers_rely_on(self):
        self.assertIn(f"NOTES_MAX: usize = {service.NOTES_MAX}", self.view)
        self.assertIn('strip_prefix("Buy now · ")', self.view)
        self.assertIn('starts_with("from ")', self.fab)
        self.assertIn("take(64)", self.fab)
        self.assertIn('"received" | "analysing"', self.view)
        for st in ("placed", "shipped", "delivered"):
            self.assertIn(f'"{st}" =>', self.view)

    def test_the_hub_moves_its_card_from_quoted_to_ready(self):
        """没有实时价时答 quoted，写回后答 ready：靠的是 hub 的这几处写法。"""
        self.assertIn('h["pricing"] == json!(false)', self.fab)
        self.assertIn('r["from"].is_number()', self.fab)
        self.assertIn('sv(q, "status") == "ready"', self.view.split("pub fn payable", 1)[1].split("\n", 1)[0])
        self.assertIn('unavail && matches!(st, "ready" | "quoted")', self.view)
        self.assertIn('watch(ag.clone(), r, "quoted".into())', self.order)
        self.assertRegex(self.order, r"if st != last \{ card_set\(")


class ConfigTest(unittest.TestCase):
    def test_flags_beat_environment_beat_defaults(self):
        self.assertEqual((config.load([], {}).host, config.load([], {}).port, config.load([], {}).site), ("127.0.0.1", 8787, "cn"))
        env = {"JLC_ADAPTER_PORT": "9000", "JLC_ADAPTER_SITE": "intl", "JLC_ADAPTER_ALLOW_HOSTS": "a.ts.net, B.ts.net"}
        s = config.load([], env)
        self.assertEqual((s.port, s.site, s.allow_hosts), (9000, "intl", ("a.ts.net", "b.ts.net")))
        self.assertEqual(config.load(["--port", "0", "--site", "cn"], env).port, 0)

    def test_bad_settings_are_refused(self):
        for argv in (["--host", "0.0.0.0"], ["--host", "192.168.1.2"], ["--port", "x"], ["--port", "70000"], ["--site", "eu"]):
            with self.assertRaises(config.ConfigError, msg=argv):
                config.load(argv, {})
        with tempfile.TemporaryDirectory() as d:
            for provider in ("openapi", "nope"):
                with self.assertRaises(config.ConfigError):
                    service.Service(config.Settings(provider=provider, data_dir=Path(d)))

    def test_data_dir_on_each_platform(self):
        self.assertEqual(config.default_data_dir({"HOME": "/h"}, "darwin"), Path("/h/Library/Application Support/jlc-adapter"))
        self.assertEqual(config.default_data_dir({"HOME": "/h"}, "linux"), Path("/h/.local/share/jlc-adapter"))
        self.assertEqual(config.default_data_dir({"LOCALAPPDATA": "/l"}, "win32"), Path("/l/jlc-adapter"))


@unittest.skipUnless(shutil.which("curl"), "没有 curl")
class RealProcessRealCurl(unittest.TestCase):
    """run.py 起一个真的进程；请求用 curl -K，配置文件的写法照抄 settings/order.rs 的 upload 与 fab.rs 的 curl。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.log = open(self.dir / "log.txt", "w+", encoding="utf-8")
        self.addCleanup(self.log.close)
        env = {**{k: v for k, v in os.environ.items() if not k.startswith("JLC_ADAPTER_")}, "PYTHONUTF8": "1", "PYTHONUNBUFFERED": "1"}
        self.p = subprocess.Popen([sys.executable, str(ROOT / "run.py"), "--port", "0", "--site", "intl", "--data-dir", str(self.dir / "data")], stdout=subprocess.PIPE, stderr=self.log, env=env, encoding="utf-8")
        self.addCleanup(self.p.stdout.close)
        self.addCleanup(self._kill)
        self.server = re.search(r"http://127\.0\.0\.1:\d+", self.p.stdout.readline()).group()

    def _kill(self):
        if self.p.poll() is None:
            self.p.kill()
            self.p.wait(10)

    def curl(self, url, headers=(), extra="", cwd=None):
        q = lambda s: '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'  # noqa: E731
        cfg, out = self.dir / "o.curl", self.dir / "o.out"
        cfg.write_text(f"url = {q(url)}\n" + "".join(f"header = {q(x)}\n" for x in headers) + extra + f"output = {q(str(out))}\nwrite-out = \"%{{http_code}}\"\n", encoding="utf-8")
        r = subprocess.run(["curl", "-sS", "--noproxy", "*", "--max-time", "30", "--proto", "=http,https", "--proto-redir", "=https", "--max-redirs", "0", "-K", str(cfg)], cwd=cwd, capture_output=True, encoding="utf-8")
        return r.stdout.strip()[-3:], json.loads(out.read_text(encoding="utf-8"))

    def test_the_hubs_requests(self):
        q = lambda s: '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'  # noqa: E731
        heads = ["X-Backplane-Install: 0123456789abcdef01234567", "X-Backplane-Version: 0.0.0"]
        self.assertEqual(self.curl(f"{self.server}/v1/health", ["Accept: application/json", heads[1]])[1]["pricing"], True)
        m, files = h.order(ship_to="US")
        files["Main board/gerbers/demo-B_Paste.gbp"] = h.gerber("Paste,Bot", "X1Y1D03*\n" * 200_000)  # 超过 1 MB：curl 会先发 Expect: 100-continue
        m["files"] = {p: __import__("hashlib").sha256(b).hexdigest() for p, b in files.items()}
        mfg = self.dir / "mfg"
        for p, b in files.items():
            (mfg / p).parent.mkdir(parents=True, exist_ok=True)
            (mfg / p).write_bytes(b)
        (mfg / "manifest.json").write_text(json.dumps(m), encoding="utf-8")
        form = f"form = {q('manifest=<manifest.json')}\n" + "".join(f"form = {q(f'file=@{chr(34)}{p}{chr(34)};filename={chr(34)}{p}{chr(34)}')}\n" for p in files)
        code, up = self.curl(f"{self.server}/v1/quotes", heads + ["Accept: application/json"], form, cwd=mfg)
        self.assertEqual((code, up["status"]), ("202", "received"), up)
        auth = [f"Authorization: Bearer {up['token']}"] + heads
        end = time.time() + 15
        while True:
            code, v = self.curl(f"{self.server}/v1/quotes/{up['id']}", auth)
            if v["status"] not in ("received", "analysing") or time.time() > end:
                break
            time.sleep(0.05)
        self.assertEqual((code, v["status"], v["quote"]["problems"], v["quote"]["total"]), ("200", "quoted", [], None))
        (self.dir / "n.json").write_text(json.dumps({"notes": "请保留"}), encoding="utf-8")
        code, r = self.curl(f"{self.server}/v1/quotes/{up['id']}/notes", auth + ["Content-Type: application/json"], f"data-binary = {q('@' + str(self.dir / 'n.json'))}\n")
        self.assertEqual((code, r), ("200", {"ok": True}))
        self.assertEqual(self.curl(f"{self.server}/v1/quotes/{up['id']}", ["Authorization: Bearer no"])[0], "401")
        subprocess.run(["curl", "-sS", "--noproxy", "*", "-o", os.devnull, f"{self.server}/q/{up['id']}?t={up['token']}"], check=True)
        if os.name != "nt":
            self.p.send_signal(signal.SIGTERM)
            self.assertEqual(self.p.wait(10), 0, "SIGTERM 干净退出")
        else:
            self._kill()
        self.log.seek(0)
        log = self.log.read()
        self.assertIn(f"/q/{up['id']}?…", log)
        self.assertNotIn(up["token"], log, "token 不进日志")


if __name__ == "__main__":
    unittest.main()
