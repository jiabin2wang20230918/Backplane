"""实时报价：只采用写回的页面价格，没有写回或写回失败时没有金额，适配服务不启动浏览器。不联网。"""
import contextlib
import io
import json
import subprocess
import sys
import time
import unittest
import webbrowser
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from jlc_adapter import live, preflight, price

from . import helpers as h

ROOT = Path(__file__).resolve().parent.parent
CST = timezone(timedelta(hours=8))


def reading(**change):
    """一次页面读数。金额是测试里随手写的，只用来确认原样采用。"""
    v = {"source": "web", "site": "cn", "currency": "CNY", "total": 1234.56, "covers": ["pcb", "smt", "components"], "read_at": datetime.now(CST).isoformat(), "url": "https://www.jlc.com/order?session=SECRET",
         "items": [{"name": "工程费", "amount": 1000}, {"name": "贴装|费", "amount": 250.06}, {"name": "优惠", "amount": -15.5}], "lead_days": 4,
         "components": [{"lcsc": "C1525", "unit_price": 0.0043, "stock": 98765, "qty": 10}]}
    v.update(change)
    return {k: x for k, x in v.items() if x is not ...}


class LiveCase(h.LiveCase):
    def cli(self, *args, stdin=""):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), mock.patch("sys.stdin", io.StringIO(stdin)):
            code = price.main([args[0], "--data-dir", self.tmp.name, *args[1:]])
        return code, json.loads(out.getvalue()) if code == 0 else err.getvalue()

    def write(self, q, **change):
        return self.cli("set", q["id"], "--from", "-", stdin=json.dumps(reading(**change)))

    def page(self, q):
        r = self.call("GET", f"/q/{q['id']}?t={q['token']}")
        self.assertEqual(r.code, 200)
        return r.text

    def assertNoAmount(self, q, reason=live.NOT_READ):
        v = self.get(q).json
        self.assertEqual((v["status"], v["quote"]["total"], v["quote"]["pay_label"], v["quote"]["live"], v["quote"]["lead_days"]), ("quoted", None, "", None, 0))
        self.assertIn(reason, v["quote"]["unavailable"][0])
        self.assertIn(reason, v["quote"]["markdown"])
        self.assertNotRegex(json.dumps(v, ensure_ascii=False), r"[¥$]\s*\d")
        self.assertNotRegex(self.page(q), r"[¥$]\s*\d")


class WriteBack(LiveCase):
    def test_nothing_written_means_no_amount_and_says_how(self):
        q, v = self.quoted()
        self.assertNoAmount(q)
        how = v["quote"]["unavailable"][1]
        for word in (str(live.GUIDE), "browser-use", f"price.py show {q['id']}", "不需要重新报价"):
            self.assertIn(word, how)
        self.assertTrue(live.GUIDE.is_file())

    def test_the_page_price_is_used_as_it_is(self):
        q, _ = self.quoted()
        code, said = self.write(q)
        self.assertEqual((code, said["ok"], said["total"]), (0, True, "¥1234.56"), said)
        v = self.get(q).json
        d = v["quote"]
        self.assertEqual((v["status"], d["total"], d["currency"], d["lead_days"], d["pay_label"], d["unavailable"], d["problems"]), ("ready", 1234.56, "CNY", 4, "Buy now · ¥1234.56", [], []))
        self.assertEqual((d["live"]["source"], d["live"]["site"], d["live"]["items"][2]["amount"], d["live"]["components"][0]["stock"]), ("web", "cn", -15.5, 98765))
        self.assertIn("**¥1234.56**", d["markdown"])
        self.assertIn("贴装\\|费", d["markdown"])
        self.assertTrue(any("总价不含运费" in w for w in d["warnings"]), d["warnings"])
        self.assertTrue(any("嘉立创官网（国内站）" in w for w in d["warnings"]))
        text = self.page(q)
        for word in ("¥1234.56", "-¥15.50", "¥0.0043", "98765", "嘉立创官网（国内站）", "https://www.jlc.com/order", "读取时间", "页面交期 4 天"):
            self.assertIn(word, text)
        self.assertNotIn("SECRET", text + json.dumps(v) + (self.service.store.dir(q["id"]) / live.FILE).read_text(encoding="utf-8"), "网址的查询串不保存")
        self.halt()
        self.boot()
        self.assertEqual(self.get(q).json["quote"]["total"], 1234.56, "重启后还在")

    def test_a_later_reading_replaces_the_earlier_one(self):
        q, _ = self.quoted()
        self.write(q)
        self.assertEqual(self.write(q, total=88.8, items=[{"name": "合计", "amount": 88.8}])[0], 0)
        self.assertEqual(self.get(q).json["quote"]["pay_label"], "Buy now · ¥88.80")

    def test_details_that_do_not_add_up_keep_the_page_total(self):
        q, _ = self.quoted()
        self.write(q, total=99, covers=["pcb"], components=...)
        d = self.get(q).json["quote"]
        self.assertEqual(d["total"], 99)
        self.assertTrue(any("明细相加是 ¥1234.56" in w for w in d["warnings"]), d["warnings"])
        self.assertTrue(any("总价不含贴装、元件费、运费" in w for w in d["warnings"]), d["warnings"])

    def test_a_refused_write_leaves_no_amount(self):
        q, _ = self.quoted()
        old = (datetime.now(CST) - timedelta(days=1)).isoformat()
        cases = {"缺 total": ({"total": ...}, "total"), "total 为空": ({"total": None}, "total"), "文字金额": ({"total": "¥12"}, "JSON 数"), "布尔": ({"total": True}, "JSON 数"), "NaN": ({"total": float("nan")}, "JSON 数"),
                 "负数": ({"total": -1}, "负数"), "没有明细的 0 元": ({"total": 0, "items": [{"name": "x", "amount": 0}]}, "0 元"), "三位小数": ({"total": 1.234}, "2 位小数"), "没有明细": ({"items": []}, "items"),
                 "币种不对": ({"currency": "USD"}, "CNY"), "站点不对": ({"site": "intl", "currency": "USD", "url": "https://cart.jlcpcb.com/quote"}, "JLCPCB"), "来源不对": ({"source": "estimate"}, "source"),
                 "别的网站": ({"url": "https://jlc.com.evil.example/"}, "https 页面"), "没有网址": ({"url": ...}, "url"), "没有时区": ({"read_at": "2026-12-25T10:00:00"}, "时区"), "不是时间": ({"read_at": "刚才"}, "ISO 8601"),
                 "早于报价": ({"read_at": old}, "早于"), "在未来": ({"read_at": "2999-01-01T00:00:00Z"}, "未来"), "认不得的字段": ({"estimated": 1}, "estimated"), "范围不对": ({"covers": ["smt"]}, "covers"),
                 "料号不对": ({"components": [{"lcsc": "X1", "stock": 1}]}, "lcsc"), "元件没有数字": ({"components": [{"lcsc": "C1"}]}, "unit_price")}
        for name, (change, word) in cases.items():
            with self.subTest(name):
                code, said = self.write(q, **change)
                self.assertEqual(code, 1, said)
                self.assertIn(word, said)
        for text in ("", "{", "[]", "null"):
            self.assertEqual(self.cli("set", q["id"], "--from", "-", stdin=text)[0], 1)
        self.assertEqual(self.cli("set", q["id"], "--from", str(Path(self.tmp.name) / "none.json"))[0], 1)
        self.assertEqual(self.cli("set", "q_none", "--from", "-", stdin=json.dumps(reading()))[0], 1)
        self.assertNoAmount(q)
        self.write(q)
        self.write(q, total=-5)
        self.assertEqual(self.get(q).json["quote"]["total"], 1234.56, "写回被拒绝时，原来的页面价不变")

    def test_a_failed_reading_says_why_and_takes_the_old_price_away(self):
        q, _ = self.quoted()
        self.write(q)
        self.assertEqual(self.cli("fail", q["id"], "--reason", "需要登录\n验证码")[0], 0)
        self.assertNoAmount(q, "没有读到实时价：需要登录 验证码")
        self.assertEqual(self.cli("fail", q["id"], "--reason", " ")[0], 1)

    def test_a_broken_file_is_no_price(self):
        q, _ = self.quoted()
        for text in ("{", "[]", "{}", '{"price": {"total": 5}}', '{"reason": 5}'):
            (self.service.store.dir(q["id"]) / live.FILE).write_text(text, encoding="utf-8")
            self.assertNoAmount(q, "读不出来")

    def test_show_gives_the_files_and_a_template_that_cannot_be_sent_as_is(self):
        q, _ = self.quoted()
        code, v = self.cli("show", q["id"])
        self.assertEqual((code, v["can_write"], v["site"], v["currency"], v["current"], v["boards"][0]["qty"], v["boards"][0]["assemble"]), (0, True, "cn", "CNY", None, 5, 5))
        self.assertEqual([f["name"] for f in v["boards"][0]["files"]], ["Main-board-gerber.zip", "Main-board-bom.csv", "Main-board-cpl.csv"])
        self.assertTrue(all(Path(f["path"]).is_file() for f in v["boards"][0]["files"]))
        self.assertEqual(self.cli("set", q["id"], "--from", "-", stdin=json.dumps(v["template"]))[0], 1)
        self.assertEqual([(r["quote"], r["priced"]) for r in self.cli("list")[1]], [(q["id"], False)])
        self.write(q)
        self.assertEqual([r["priced"] for r in self.cli("list")[1]], [True])
        Path(v["boards"][0]["files"][0]["path"]).write_bytes(b"changed")
        for r in (self.cli("show", q["id"]), self.write(q)):
            self.assertEqual(r[0], 1)
            self.assertIn("可能被改过", r[1])

    def test_a_price_is_not_taken_when_it_cannot_apply(self):
        q, _ = self.quoted()
        self.press(q, "confirm")
        self.assertIn("撤销确认", self.write(q)[1])
        self.press(q, "placed")
        self.assertIn("已经标记为下单", self.write(q)[1])
        m, files = h.order()
        m["parts"][0]["options"]["layers"] = 4
        bad = self.upload(m, files).json
        v = self.settle(bad)
        self.assertEqual((v["status"], v["quote"]["unavailable"], v["quote"]["total"]), ("ready", [], None), "有 problems 时由 hub 说问题，不说稍后再试")
        self.assertIn("4 层", self.write(bad)[1])
        bare, _ = self.quoted(assemble=0)
        self.assertIn("不贴装", self.write(bare)[1])
        self.assertEqual(self.write(bare, covers=["pcb", "shipping"], components=...)[0], 0)
        self.assertIs(self.get(bare).json["quote"]["shipping"]["included"], True)

    def test_an_expired_quote_drops_its_price(self):
        q, _ = self.quoted()
        self.write(q)
        self.halt()
        self.boot(clock=lambda: time.time() + 8 * 86400)
        v = self.get(q).json
        self.assertEqual((v["status"], v["quote"]["total"], v["quote"]["pay_label"]), ("expired", None, ""))
        self.assertNotIn("¥", self.page(q))

    def test_a_quote_kept_by_the_old_version_loses_its_rule_price(self):
        q, _ = self.quoted()
        rec = self.service.store.read(q["id"])
        rec["quote"].update(total=81.25, lead_days=6, pay_label="Buy now · ¥81.25", markdown="| **合计（参考）** | **¥81.25** |", unavailable=[], currency="CNY",
                            warnings=["参考估价，以嘉立创页面最终核价为准；未含元件费、运费和税费", "Main board：最少 5 块起订，按 5 块估价"] + rec["quote"]["warnings"])
        rec["view"].update(lines=[["Main board · FR-4", 81.25]], disclaimer="参考估价")
        self.service._update(q["id"], quote=rec["quote"], view=rec["view"])
        self.assertNoAmount(q)
        self.assertNotIn("81.25", self.page(q) + self.get(q).text)
        self.assertNotIn("参考", " ".join(self.get(q).json["quote"]["warnings"]))


class IntlWriteBack(LiveCase):
    site = "intl"

    def test_dollars_from_the_desktop_assistant(self):
        q, _ = self.quoted(ship_to="US")
        self.assertNoAmount(q)
        self.assertEqual(self.write(q, source="jlc-assistant", site="intl", currency="USD", total=20.1, url=...)[0], 0)
        d = self.get(q).json["quote"]
        self.assertEqual((d["pay_label"], d["currency"]), ("Buy now · $20.10", "USD"))
        self.assertIn("JLCPCB jlc-assistant（国际站）", d["markdown"])


class NoRulesNoBrowser(LiveCase):
    def test_the_rule_table_is_gone(self):
        self.assertFalse((ROOT / "jlc_adapter" / "pricing.json").exists())
        self.assertFalse((ROOT / "jlc_adapter" / "pricing.py").exists())
        kinds = self.call("GET", "/v1/catalog").json["kinds"]
        self.assertFalse(any(k["priced"] for k in kinds.values()))

    def test_health_stays_usable_for_the_hub(self):
        v = self.call("GET", "/v1/health").json
        self.assertEqual((v["pricing"], v["price_source"]), (True, "jlc-page"))

    def test_a_whole_quote_starts_nothing_but_the_offline_check(self):
        started, real = [], subprocess.Popen

        class Spy(real):
            def __init__(self, args, *a, **kw):
                started.append([str(x) for x in args] if isinstance(args, (list, tuple)) else [str(args)])
                super().__init__(args, *a, **kw)
        with mock.patch.object(subprocess, "Popen", Spy), mock.patch.object(webbrowser, "open", side_effect=AssertionError("打开了浏览器")):
            q, _ = self.quoted()
            self.call("POST", "/v1/estimate", {"parts": [{"name": "a", "kind": "pcb", "qty": 5}]})
            self.write(q)
            self.cli("show", q["id"])
            self.page(q)
        self.assertEqual([[Path(x).name for x in a if x.endswith(".py")] for a in started], [[preflight.SCRIPT.name]])

    def test_the_service_and_the_write_back_never_load_browser_code(self):
        for module in ("jlc_adapter.__main__", "jlc_adapter.price"):
            code = f"import sys, {module}; print([m for m in ('jlc_adapter.cdp', 'jlc_adapter.fill', 'webbrowser') if m in sys.modules])"
            r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, encoding="utf-8", check=True)
            self.assertEqual(r.stdout.strip(), "[]", module)

    def test_the_command_line_entry(self):
        q, _ = self.quoted()
        r = subprocess.run([sys.executable, str(ROOT / "price.py"), "set", q["id"], "--data-dir", self.tmp.name, "--from", "-"], input=json.dumps(reading()).encode(), capture_output=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.get(q).json["quote"]["total"], 1234.56)


if __name__ == "__main__":
    unittest.main()
