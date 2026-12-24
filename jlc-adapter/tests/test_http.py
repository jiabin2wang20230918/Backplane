"""真实 HTTP 端到端：全部端点、两个站点、错误用例、核对页。"""
import hashlib
import json
import time
import unittest
from unittest import mock

from jlc_adapter import gerber

from . import helpers as h


class QuoteFlow(h.LiveCase):
    def test_health_catalog_and_unknown_paths(self):
        r = self.call("GET", "/v1/health")
        self.assertEqual((r.code, r.json["ok"], r.json["pricing"], r.json["site"]), (200, True, True, "cn"))
        self.assertIn("pcb", self.call("GET", "/v1/catalog").json["kinds"])
        self.assertEqual(self.call("GET", "/v1/nope").code, 404)
        self.assertEqual(self.call("GET", "/v1/estimate").code, 405)

    def test_whole_order(self):
        r = self.upload(*h.order())
        self.assertEqual(r.code, 202)
        q = r.json
        self.assertEqual((set(q), q["status"]), ({"id", "token", "status"}, "received"))
        self.assertRegex(q["id"], r"^q_[A-Za-z0-9_-]{1,78}$")
        v = self.settle(q)
        self.assertEqual((v["id"], v["status"], v["pilot"], v["order"]), (q["id"], "ready", False, None))
        d = v["quote"]
        self.assertEqual((d["problems"], d["unavailable"]), ([], []))
        self.assertIsInstance(d["lead_days"], int)
        self.assertEqual(d["pay_label"], f"Buy now · ¥{d['total']:.2f}")
        self.assertIn(f"**¥{d['total']:.2f}**", d["markdown"])
        self.assertIn("以嘉立创页面最终核价为准", d["markdown"])
        self.assertIs(d["shipping"]["ddp"], True)
        self.assertTrue(any("1 行缺 LCSC 编号、1 行存疑" in w for w in d["warnings"]), d["warnings"])

        # 核对页与下载
        p = self.call("GET", f"/q/{q['id']}?t={q['token']}")
        self.assertEqual(p.code, 200)
        for text in ("嘉立创", "jlc.com", "50 × 40 mm", "C1525", "缺失 1", "存疑 1", "https://www.jlc.com/", "以嘉立创页面最终核价为准", f"¥{d['total']:.2f}"):
            self.assertIn(text, p.text)
        self.assertIn("default-src 'none'", p.headers["Content-Security-Policy"])
        self.assertNotIn("<script", p.text)
        f = lambda name: self.call("GET", f"/q/{q['id']}/files/{name}?t={q['token']}")  # noqa: E731
        self.assertIn("Main-board.GTL", h.unzip(f("Main-board-gerber.zip").body))
        self.assertTrue(f("Main-board-bom.csv").body.startswith(b"Comment,Designator,Footprint,LCSC Part #\r\n"))
        self.assertTrue(f("Main-board-cpl.csv").body.startswith(b"Designator,Mid X,Mid Y,Layer,Rotation\r\n"))
        self.assertIn('filename="Main-board-cpl.csv"', f("Main-board-cpl.csv").headers["Content-Disposition"])
        self.assertEqual(h.unzip(f("source.zip").body)["Main board/bom.csv"], h.BOM)
        self.assertEqual(f("record.json").code, 404)
        self.assertEqual(f("..%2Frecord.json").code, 404)
        self.assertEqual(self.call("GET", f"/q/{q['id']}/files/source.zip?t=bad").code, 401)

    def test_token_is_required_and_never_stored_in_clear(self):
        q, _ = self.quoted()
        for token in ("", "wrong", q["token"] + "x", "é"):
            r = self.call("GET", f"/v1/quotes/{q['id']}", headers={"Authorization": f"Bearer {token}"})
            self.assertEqual(r.code, 401, token)
            self.assertTrue(r.json["error"])
        self.assertEqual(self.call("GET", f"/v1/quotes/{q['id']}").code, 401)
        self.assertEqual(self.call("GET", f"/q/{q['id']}?t=wrong").code, 401)
        self.assertEqual(self.call("GET", f"/q/{q['id']}").code, 401)
        self.assertEqual(self.get({"id": "q_none", "token": "x"}).code, 404)
        self.assertEqual(self.get({"id": "q_..%2F..", "token": "x"}).code, 404)
        self.assertNotIn(q["token"], (self.service.store.dir(q["id"]) / "record.json").read_text(encoding="utf-8"))

    def test_sha256_mismatch_and_other_bad_uploads_keep_nothing(self):
        m, files = h.order()
        bom = "Main board/bom.csv"

        def refused(word, m=m, files=files, raw=None):
            r = self.upload(m, files, raw)
            self.assertEqual(r.code, 400, word)
            self.assertIn(word, r.json["error"])
        refused("sha256 不匹配：" + bom, files={**files, bom: h.BOM + b"x"})
        refused("sha256 不匹配", m={**m, "files": {**m["files"], bom: "abc"}})
        refused("没有上传", files={k: v for k, v in files.items() if k != bom})
        refused("没有列出", files={**files, "extra.step": b"x"})
        refused("不是有效的 JSON", raw=b"{")
        refused("不接受的文件类型", m={**m, "files": {"a.xlsx": "0"}})
        refused("路径不安全", m={**m, "files": {"../a.gbr": "0"}})
        refused("parts 为空", m={**m, "parts": []})
        refused("unknown option for pcb: via_fill", m={**m, "parts": [{**m["parts"][0], "options": {"via_fill": "x"}}]})
        refused("kind", m={**m, "parts": [{"name": "Main", "qty": 5}]})
        refused("qty", m={**m, "parts": [{**m["parts"][0], "qty": 0}]})
        r = self.call("POST", "/v1/quotes", b"{}", {"Content-Type": "application/json"})
        self.assertEqual(r.code, 400)
        self.assertEqual(self.service.store.ids(), [])

    def test_a_manifest_written_with_dot_slash_paths_is_taken(self):
        m, files = h.order()
        dotted = {"./" + p: b for p, b in files.items()}
        m["files"] = {p: hashlib.sha256(b).hexdigest().upper() for p, b in dotted.items()}
        r = self.upload(m, dotted)
        self.assertEqual(r.code, 202, r.text)
        self.assertEqual(self.settle(r.json)["quote"]["problems"], [])

    def test_too_large_upload(self):
        self.halt()
        self.boot(max_upload_mb=1)
        r = self.call("POST", "/v1/quotes", b"x" * (1024 * 1024 + 1), {"Content-Type": "multipart/form-data; boundary=x"})
        self.assertEqual(r.code, 413)

    def test_notes(self):
        q, _ = self.quoted()
        post = lambda body, token=q["token"]: self.call("POST", f"/v1/quotes/{q['id']}/notes", body, {"Authorization": f"Bearer {token}"})  # noqa: E731
        self.assertEqual(post({"notes": "x"}, "bad").code, 401)
        self.assertEqual(post({"notes": "字" * 2001}).code, 400)
        self.assertEqual(post({"notes": 7}).code, 400)
        self.assertEqual(post({"notes": "字" * 2000}).code, 200)
        r = post({"notes": " 阻焊请塞孔\r\n第二行 "})
        self.assertEqual((r.code, r.json), (200, {"ok": True}))
        self.assertEqual(self.get(q).json["notes"], "阻焊请塞孔\n第二行")
        self.assertIn("阻焊请塞孔", self.call("GET", f"/q/{q['id']}?t={q['token']}").text)
        # 确认后 409，撤销确认后又能改，标记下单后再次 409
        self.assertEqual(self.press(q, "confirm").code, 303)
        r = post({"notes": "晚了"})
        self.assertEqual(r.code, 409)
        self.assertTrue(r.json["detail"])
        self.press(q, "unconfirm")
        self.assertEqual(post({"notes": "还来得及"}).code, 200)
        self.press(q, "confirm")
        self.assertEqual(self.press(q, "placed").code, 303)
        self.assertEqual(post({"notes": "晚了"}).code, 409)
        self.assertEqual(self.get(q).json["notes"], "还来得及")

    def test_order_state_only_moves_when_the_person_says_so(self):
        q, v = self.quoted()
        self.assertIsNone(v["order"])
        self.assertEqual(self.press(q, "placed").code, 409, "先确认才能标记下单")
        self.press(q, "confirm")
        self.assertIsNone(self.get(q).json["order"], "确认不是下单")
        self.press(q, "placed")
        self.assertEqual(self.get(q).json["order"]["status"], "placed")
        self.press(q, "cancelled")
        self.assertEqual(self.get(q).json["order"]["status"], "cancelled")
        self.press(q, "placed")
        self.press(q, "shipped", tracking="SF<b>123")
        self.assertEqual((self.get(q).json["order"]["status"], self.get(q).json["order"]["tracking"]), ("shipped", "SF<b>123"))
        page = self.call("GET", f"/q/{q['id']}?t={q['token']}").text
        self.assertIn("SF&lt;b&gt;123", page)
        self.press(q, "delivered")
        self.assertEqual(self.get(q).json["order"]["status"], "delivered")
        self.assertEqual(self.get(q).json["order"]["tracking"], "SF<b>123")
        self.assertEqual(self.press(q, "cancelled").code, 409)
        self.assertEqual(self.press(q, "pay").code, 400)

    def test_page_escapes_everything_from_the_upload(self):
        evil = '<script>alert(1)</script>"\'><img src=x onerror=alert(2)>'
        m, files = h.order(title=evil, ship_to=evil)
        m["parts"][0]["name"] = evil
        files["Main board/bom.csv"] = f'Designator,Value,Footprint,MPN,LCSC\nR1,"{evil.replace(chr(34), chr(34) * 2)}","{evil.replace(chr(34), chr(34) * 2)}",<b>,<i>\n'.encode()
        m["files"]["Main board/bom.csv"] = hashlib.sha256(files["Main board/bom.csv"]).hexdigest()
        q = self.upload(m, files).json
        self.settle(q)
        self.call("POST", f"/v1/quotes/{q['id']}/notes", {"notes": "</pre>" + evil}, {"Authorization": f"Bearer {q['token']}"})
        text = self.call("GET", f"/q/{q['id']}?t={q['token']}").text
        for raw in ("<script", "<img", "<b>", "<i>", "</pre><"):
            self.assertNotIn(raw, text.replace("</pre></div>", ""), raw)
        self.assertIn("&lt;script&gt;", text)

    def test_other_web_pages_and_hosts_are_refused(self):
        body, ctype = h.multipart(*h.order())
        for headers in ({"Origin": "https://evil.example"}, {"Origin": "null"}, {"Host": "evil.example"}, {"Host": "127.0.0.1.evil.example"}):
            self.assertEqual(self.call("POST", "/v1/quotes", body, {"Content-Type": ctype, **headers}).code, 403, headers)
        self.assertEqual(self.call("GET", "/v1/health", headers={"Host": f"localhost:{self.port}"}).code, 200)
        self.halt()
        self.boot(allow_hosts=("desk.tail.ts.net",))
        self.assertEqual(self.call("GET", "/v1/health", headers={"Host": "desk.tail.ts.net"}).code, 200)

    def test_problems_block_the_link_and_confirmation(self):
        def quote(change):
            m, files = h.order()
            change(m, files)
            m["files"] = {p: hashlib.sha256(b).hexdigest() for p, b in files.items()}
            q = self.upload(m, files).json
            return q, self.settle(q)["quote"]["problems"]
        q, p = quote(lambda m, f: f.pop("Main board/gerbers/demo-Edge_Cuts.gm1"))
        self.assertTrue(any("板框" in x for x in p), p)
        self.assertEqual(self.press(q, "confirm").code, 409)
        _, p = quote(lambda m, f: m["parts"][0]["options"].update(layers=4))
        self.assertTrue(any("4 层" in x for x in p), p)
        _, p = quote(lambda m, f: f.pop("Main board/positions.csv"))
        self.assertTrue(any("positions.csv" in x for x in p), p)
        _, p = quote(lambda m, f: m["parts"][0].update(assemble=6))
        self.assertTrue(any("大于板子数量" in x for x in p), p)
        _, p = quote(lambda m, f: [f.pop(k) for k in list(f) if "gerbers" in k])
        self.assertTrue(any("没有找到 Gerber" in x for x in p), p)
        _, p = quote(lambda m, f: m["parts"][0]["options"].update(finish="gold"))
        self.assertTrue(any("表面处理" in x for x in p), p)

    def test_zip_gerbers_and_mechanical_parts(self):
        files = {"gerbers.zip": gerber.make_zip([(k.rsplit("/", 1)[-1], v) for k, v in h.board_files().items()]), "Case/Case.step": b"ISO-10303-21;"}
        m = {"spec": 1, "ship_to": "CN", "parts": [{"name": "主板", "kind": "pcb", "qty": 5}, {"name": "Case", "kind": "3dp", "qty": 2, "files": {"step": "Case/Case.step"}}],
             "files": {p: hashlib.sha256(b).hexdigest() for p, b in files.items()}}
        q = self.upload(m, files).json
        v = self.settle(q)["quote"]
        self.assertEqual(v["problems"], [])
        self.assertTrue(any("Case" in w and "单独下单" in w for w in v["warnings"]))
        self.assertIn("board-gerber.zip", self.call("GET", f"/q/{q['id']}?t={q['token']}").text)
        only = {**m, "parts": m["parts"][1:], "files": {"Case/Case.step": m["files"]["Case/Case.step"]}}
        self.assertTrue(self.settle(self.upload(only, {"Case/Case.step": files["Case/Case.step"]}).json)["quote"]["problems"])

    def test_states_received_analysing_failed_and_resume_after_restart(self):
        import threading
        go, entered, real = threading.Event(), threading.Event(), self.service.provider.quote
        self.addCleanup(go.set)

        def slow(*a):
            entered.set()
            go.wait(10)
            return real(*a)
        with mock.patch.object(self.service.provider, "quote", slow):
            first, second = self.upload(*h.order()).json, self.upload(*h.order()).json
            self.assertTrue(entered.wait(5))
            self.assertEqual(self.get(first).json["status"], "analysing")
            self.assertNotIn("quote", self.get(first).json)
            self.assertEqual(self.get(second).json["status"], "received")
            self.assertIn("正在整理", self.call("GET", f"/q/{second['id']}?t={second['token']}").text)
            self.assertEqual(self.press(second, "confirm").code, 409)
            go.set()
            self.assertEqual(self.settle(second)["status"], "ready")
        with mock.patch.object(self.service.provider, "quote", side_effect=RuntimeError("boom")), mock.patch("traceback.print_exc"):
            bad = self.upload(*h.order()).json
            v = self.settle(bad)
        self.assertEqual(v["status"], "failed")
        self.assertTrue(v["error"])
        self.assertNotIn("quote", v)
        # 做到一半时服务停了：重启后接着做完
        self.service._update(bad["id"], status="analysing", error="")
        self.halt()
        self.boot()
        self.assertEqual(self.settle(bad)["status"], "ready")

    def test_an_unconfirmed_quote_expires_and_a_confirmed_one_does_not(self):
        a, _ = self.quoted()
        b, _ = self.quoted()
        self.press(b, "confirm")
        self.halt()
        self.boot(clock=lambda: time.time() + 8 * 86400)
        self.assertEqual(self.get(a).json["status"], "expired")
        self.assertIn("已过期", self.call("GET", f"/q/{a['id']}?t={a['token']}").text)
        self.assertEqual(self.press(a, "confirm").code, 409)
        self.assertEqual(self.get(b).json["status"], "ready")


class Estimates(h.LiveCase):
    PART = {"name": "Main board", "kind": "pcb", "qty": 5, "options": {"layers": 2, "finish": "hasl_lead_free"}, "features": {"width_mm": 50, "height_mm": 40, "min_drill_mm": 0.3}}

    def ask(self, *parts):
        r = self.call("POST", "/v1/estimate", {"parts": list(parts)})
        self.assertEqual(r.code, 200, r.text)
        self.assertEqual(len(r.json["parts"]), len(parts), "与请求一一对应")
        return r.json

    def test_one_row_per_part_as_the_hub_checks_it(self):
        long = "名" * 80
        v = self.ask(self.PART, {**self.PART, "name": long}, {"name": "Case", "kind": "3dp", "qty": 1, "options": None, "features": {"volume_cm3": 3}}, {**self.PART, "features": None})
        a, b, c, d = v["parts"]
        self.assertEqual((a["name"], a["kind"], a["problems"]), ("Main board", "pcb", []))
        self.assertIsInstance(a["from"], (int, float))
        self.assertIsInstance(a["lead_days"], int)
        self.assertEqual(b["name"], long[:64], "hub 只比前 64 个字符")
        for bad in (c, d):
            self.assertIsNone(bad["from"])
            self.assertTrue(bad["problems"])
        self.assertEqual(v["label"], f"from ¥{round(a['from'] + b['from'], 2):.2f}")

    def test_rules_move_the_price(self):
        base = self.ask(self.PART)["parts"][0]["from"]
        opt = lambda **o: {**self.PART, "options": {**self.PART["options"], **o}}  # noqa: E731
        for dearer in (opt(layers=4), opt(finish="enig"), opt(copper_oz=2), opt(castellated=True), {**self.PART, "qty": 200}, {**self.PART, "features": {**self.PART["features"], "min_drill_mm": 0.15}}):
            self.assertGreater(self.ask(dearer)["parts"][0]["from"], base, dearer)
        self.assertTrue(self.ask(opt(via_fill="x"))["parts"][0]["problems"])
        self.assertTrue(self.ask(opt(layers=3))["parts"][0]["problems"])

    def test_bad_requests(self):
        for body in (b"{", b"[]", b'{"parts":1}'):
            r = self.call("POST", "/v1/estimate", body)
            self.assertEqual(r.code, 400)
            self.assertTrue(r.json["error"])
        self.assertEqual(self.ask(None, "x", {"kind": []})["label"], "")


class IntlSite(h.LiveCase):
    site = "intl"

    def test_dollars_and_jlcpcb(self):
        self.assertEqual(self.call("GET", "/v1/health").json["currency"], "USD")
        self.assertTrue(self.call("POST", "/v1/estimate", {"parts": [Estimates.PART]}).json["label"].startswith("from $"))
        q, v = self.quoted(ship_to="US", ship_region="GA")
        self.assertRegex(v["quote"]["pay_label"], r"^Buy now · \$\d+\.\d\d$")
        self.assertEqual((v["currency"], v["quote"]["shipping"]["ddp"]), ("USD", False))
        page = self.call("GET", f"/q/{q['id']}?t={q['token']}").text
        for text in ("JLCPCB", "jlcpcb.com", "https://cart.jlcpcb.com/quote", "US (GA)"):
            self.assertIn(text, page)
        self.assertNotIn("¥", page)

    def test_an_old_quote_keeps_its_site_after_switching(self):
        q, _ = self.quoted(ship_to="US")
        self.halt()
        self.boot(site="cn")
        self.assertEqual(self.get(q).json["site"], "intl")
        self.assertIn("jlcpcb.com", self.call("GET", f"/q/{q['id']}?t={q['token']}").text)
        _, v = self.quoted()
        self.assertEqual(v["site"], "cn")

    def test_a_mismatched_destination_is_pointed_out(self):
        _, v = self.quoted(ship_to="CN")
        self.assertTrue(any("--site cn" in w for w in v["quote"]["warnings"]))


if __name__ == "__main__":
    unittest.main()
