"""填单计划，以及执行器在本机样例页上的行为。不访问嘉立创：样例页由测试自己在回环地址上提供。"""
import contextlib
import hashlib
import http.server
import io
import json
import tempfile
import threading
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from jlc_adapter import cdp, fill, plan
from jlc_adapter.forms import FORBIDDEN, FORMS

from . import helpers as h


class PlanCase(h.LiveCase):
    def made(self, options=None, site="", drop=(), change=None, notes="", **part):
        """按给定的订单参数报价，返回 (计划, 报价记录, 目录)。`drop` 是从 manifest 里去掉的键。"""
        m, files = h.order()
        p = m["parts"][0]
        p.update(part)
        if options is not None:
            p["options"] = options
        for k in drop:
            p.pop(k)
        if change:
            change(files)
            m["files"] = {n: hashlib.sha256(b).hexdigest() for n, b in files.items()}
        r = self.upload(m, files)
        self.assertEqual(r.code, 202, r.text)
        self.settle(r.json)
        if notes:
            self.service.notes(r.json["id"], r.json["token"], {"notes": notes})
        self.q = r.json
        rec, folder = self.service.store.read(r.json["id"]), self.service.store.dir(r.json["id"])
        return plan.build(rec, folder, site), rec, folder

    @staticmethod
    def field(made, key):
        b = made["boards"][0]
        return next(f for f in b["fields"] + b["smt_fields"] if f["key"] == key)


class Plans(PlanCase):
    def test_what_a_plan_holds(self):
        made, rec, folder = self.made(notes="阻焊请塞孔")
        b = made["boards"][0]
        self.assertEqual((made["site"], made["site_name"], b["name"], b["qty"], b["assemble"], made["notes"], made["blockers"]), ("cn", "嘉立创", "Main board", 5, 5, "阻焊请塞孔", []))
        self.assertEqual([f["role"] for f in b["files"]], ["gerber", "bom", "cpl"])
        for f in b["files"]:
            self.assertTrue(Path(f["path"]).is_absolute())
            self.assertEqual(hashlib.sha256(Path(f["path"]).read_bytes()).hexdigest(), f["sha256"])
            self.assertEqual(rec["sha256"][f["name"]], f["sha256"])
        said = "\n".join(b["checks"])
        for word in ("仅 CPL: FID1", "缺 LCSC 编号：R1, R2, R3", "料号存疑：U1", "贴片预览"):
            self.assertIn(word, said)
        text = plan.text(made)
        for word in ("阻焊请塞孔", b["files"][0]["sha256"], "默认值，没有填", "停在这里", "从不自动做"):
            self.assertIn(word, text)
        json.dumps(made)

    def test_known_values_are_filled_and_defaults_are_not(self):
        made, _, _ = self.made({"layers": 2, "finish": "enig", "castellated": True}, "intl")
        got = {k: (self.field(made, k)["status"], self.field(made, k)["site_option"]) for k in ("layers", "finish", "castellated", "qty", "kind", "thickness_mm", "color", "copper_oz", "gold_fingers", "panelized")}
        self.assertEqual(got, {"layers": ("fill", "2"), "finish": ("fill", "ENIG"), "castellated": ("fill", "Yes"), "qty": ("fill", "5"), "kind": ("fill", "FR-4"),
                               "thickness_mm": ("default", ""), "color": ("default", ""), "copper_oz": ("default", ""), "gold_fingers": ("unknown", ""), "panelized": ("unknown", "")})
        chosen = {s["label"] for s in made["boards"][0]["runs"]["pcb"] if s["do"] == "choose"}
        self.assertEqual(chosen, {"Layers", "Surface Finish", "Castellated Holes", "PCB Qty", "Base Material", "PCBA Qty", "Assembly Side"})
        self.assertIn("仅供参考", self.field(made, "thickness_mm")["why"])

    def test_things_the_order_never_said_stay_undecided(self):
        made, _, _ = self.made({}, drop=("qty", "assemble"))
        self.assertEqual(self.field(made, "layers")["source"], "Gerber 实测")
        self.assertEqual([self.field(made, k)["status"] for k in ("layers", "qty", "assembled")], ["fill", "default", "default"])
        self.assertNotIn("板子数量", [s.get("label") for s in made["boards"][0]["runs"]["pcb"]])
        self.assertEqual(self.field(made, "site:阻焊覆盖")["status"], "unknown")

    def test_conflicts_are_not_filled(self):
        made, _, _ = self.made({"layers": 4, "thickness_mm": 0.8}, features={"width_mm": 70, "height_mm": 40})
        for k in ("layers", "thickness_mm", "size"):
            self.assertEqual(self.field(made, k)["status"], "conflict", k)
        self.assertFalse([s for s in made["boards"][0]["runs"]["pcb"] if s["do"] == "size" or s.get("key") in ("layers", "thickness_mm")])
        self.assertTrue(made["blockers"], "层数不符是报价里的问题，不能上传")
        with self.assertRaisesRegex(plan.PlanError, "还不能上传"):
            fill.pick(made, None, "pcb")

    def test_no_exact_option_is_left_to_the_person(self):
        made, _, _ = self.made({"layers": 2, "color": "black", "castellated": True, "gold_fingers": True})
        for k in ("color", "castellated", "gold_fingers"):
            self.assertEqual(self.field(made, k)["status"], "manual", k)

    def test_a_panel_does_not_guess_the_unit_of_quantity(self):
        made, _, _ = self.made({"layers": 2, "panelized": True}, "intl")
        self.assertEqual([self.field(made, k)["status"] for k in ("qty", "size", "panelized")], ["unknown", "unknown", "fill"])

    def test_assembly_side_comes_from_parts_that_are_in_the_bom(self):
        side = lambda change=None: self.field(self.made(change=change)[0], "side")  # noqa: E731
        self.assertEqual(side()["site_option"], "顶层、底层全贴")
        self.assertEqual(side(lambda f: f.update({"Main board/positions.csv": h.POSITIONS.replace(b"-90,bottom", b"-90,top").replace(b"FID1,120,-120,0,top", b"FID1,120,-120,0,bottom")}))["site_option"], "只贴顶层")

    def test_both_sites_have_a_plan_that_never_submits_or_pays(self):
        for site in ("cn", "intl"):
            made, _, _ = self.made({"layers": 2, "finish": "hasl", "color": "green", "thickness_mm": 1.6, "castellated": False, "panelized": False}, site, notes="x")
            runs = made["boards"][0]["runs"]
            self.assertEqual(set(runs), {"pcb", "smt"} if site == "cn" else {"pcb"})
            self.assertEqual([s["role"] for r in runs.values() for s in r if s["do"] == "upload"], ["gerber", "bom", "cpl"])
            for steps in runs.values():
                self.assertEqual(steps[-1]["do"], "stop")
                self.assertEqual(steps[1]["do"], "human", "上传之前先由人登录和查重")
                for s in steps:
                    self.assertIn(s["do"], plan.AUTOMATIC + ("human", "stop"))
                    if s["do"] == "choose":
                        self.assertIsNone(FORBIDDEN.search(s["label"] + " / " + s["option"]), s)
            self.assertTrue(any("付款" in n for n in made["never"]))

    def test_a_tampered_plan_is_refused(self):
        made, _, _ = self.made()
        steps = made["boards"][0]["runs"]["pcb"]
        for bad in ({"do": "choose", "key": "x", "label": "操作", "option": "提交订单"}, {"do": "choose", "key": "x", "label": "Go", "option": "SAVE TO CART"}, {"do": "click", "text": "NEXT"}):
            steps.insert(1, bad)
            with self.assertRaises(plan.PlanError):
                plan.validate(made)
            steps.pop(1)
        steps.pop()
        with self.assertRaisesRegex(plan.PlanError, "结尾"):
            plan.validate(made)
        for word in ("提交订单", "立即付款", "下一步", "SAVE TO CART", "NEXT", "Checkout", "Place Order", "确认生产稿", "取消订单", "Process BOM & CPL"):
            self.assertIsNotNone(FORBIDDEN.search(word), word)

    def test_missing_or_changed_files_say_which(self):
        made, rec, folder = self.made()
        path = Path(made["boards"][0]["files"][1]["path"])
        data = path.read_bytes()
        path.write_bytes(data + b"x")
        with self.assertRaisesRegex(plan.PlanError, "Main-board-bom.csv 与生成时不一样"):
            plan.build(rec, folder)
        path.unlink()
        with self.assertRaisesRegex(plan.PlanError, "不见了.*Main-board-bom.csv"):
            plan.build(rec, folder)
        page = self.call("GET", f"/q/{self.q['id']}?t={self.q['token']}")
        self.assertEqual(page.code, 200)
        self.assertIn("做不出填单计划", page.text)
        self.assertEqual(self.call("GET", f"/q/{self.q['id']}/plan.json?t={self.q['token']}").code, 409)
        path.write_bytes(data)
        (folder / "source.zip").unlink()
        with self.assertRaisesRegex(plan.PlanError, "缺少收到的原始文件"):
            plan.build(rec, folder)
        with self.assertRaisesRegex(plan.PlanError, "没有生成 Main-board-bom.csv.*缺少 bom.csv"):
            self.made(change=lambda f: f.pop("Main board/bom.csv"))
        with self.assertRaisesRegex(plan.PlanError, "analysing"):
            plan.build({**rec, "status": "analysing"}, folder)

    def test_placed_and_expired_quotes_cannot_be_uploaded(self):
        made, rec, folder = self.made()
        for change, word in (({"order": {"status": "placed"}}, "重复下单"), ({"status": "expired"}, "过期")):
            with self.assertRaisesRegex(plan.PlanError, word):
                fill.pick(plan.build({**rec, **change}, folder), None, "pcb")
        with self.assertRaisesRegex(plan.PlanError, "没有这块板"):
            fill.pick(made, "别的板", "pcb")

    def test_other_board_materials_get_a_plan_but_no_automation(self):
        made, _, _ = self.made({"layers": 2}, kind="flex", assemble=0)
        self.assertFalse(made["boards"][0]["automatic"])
        self.assertFalse([f for f in made["boards"][0]["fields"] if f["status"] == "fill"])
        with self.assertRaisesRegex(plan.PlanError, "不是普通 FR-4"):
            fill.pick(made, None, "pcb")

    def test_old_quotes_without_digests_still_work(self):
        _, rec, folder = self.made()
        rec.pop("sha256")
        self.assertEqual(plan.build(rec, folder)["blockers"], [])

    def test_the_page_shows_the_plan_and_only_a_command(self):
        self.made()
        page = self.call("GET", f"/q/{self.q['id']}?t={self.q['token']}").text
        for word in ("会替你填", "要你决定", "fill.py upload " + self.q["id"], "--stage smt", "plan.json"):
            self.assertIn(word, page)
        r = self.call("GET", f"/q/{self.q['id']}/plan.json?t={self.q['token']}")
        self.assertEqual((r.code, r.json["quote"]), (200, self.q["id"]))
        self.assertEqual(self.call("GET", f"/q/{self.q['id']}/plan.json?t=bad").code, 401)
        self.assertEqual(self.press(self.q, "upload").code, 400, "页面上没有触发上传的动作")


class CommandLine(PlanCase):
    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = fill.main([*argv, "--data-dir", self.tmp.name])
        return code, out.getvalue(), err.getvalue()

    def test_planning_never_opens_a_browser_and_upload_needs_a_person(self):
        self.made()
        with mock.patch.object(cdp, "Browser", side_effect=AssertionError("不该打开浏览器")), mock.patch.object(cdp, "find_browser", return_value="/x"):
            self.assertIn(self.q["id"], self.run_cli("list")[1])
            code, out, _ = self.run_cli("plan", "latest")
            self.assertEqual((code, "填单计划 · 嘉立创" in out), (0, True))
            self.assertEqual(json.loads(self.run_cli("plan", self.q["id"], "--json", "--site", "intl")[1])["site"], "intl")
            code, _, err = self.run_cli("upload", self.q["id"])
            self.assertEqual((code, "在终端里运行" in err), (1, True))
            with mock.patch("sys.stdin") as tty, mock.patch.object(fill.sys, "stdout", new=mock.Mock(wraps=io.StringIO(), isatty=lambda: True)), mock.patch("builtins.input", return_value="yes"):
                tty.isatty.return_value = True
                self.assertEqual(fill.upload(plan.build(*self.stored()), None, "pcb", ""), 1, "没有照样输入网址就不上传")
            self.assertIn("没有这份报价", self.run_cli("plan", "q_none")[2])

    def stored(self):
        return self.service.store.read(self.q["id"]), self.service.store.dir(self.q["id"])

    def test_no_browser_only_affects_upload(self):
        with self.assertRaisesRegex(cdp.BrowserError, "plan"):
            cdp.find_browser(platform="win32")
        with self.assertRaisesRegex(cdp.BrowserError, "打不开"):
            cdp.find_browser("/no/such/browser")
        with mock.patch("shutil.which", return_value=None), self.assertRaisesRegex(cdp.BrowserError, "没有找到"):
            cdp.find_browser(env={}, platform="linux")


FORM_PAGE = """<!doctype html><meta charset=utf-8><title>样例</title><style>.gone{display:none}.mask{position:fixed;inset:0;background:#0008}</style>
<div id=up><label class=add>Add gerber file <input type=file name=file style="display:none"></label></div>
<div class=row><label>板材类别</label><div><button>FPC软板</button><button class=checked>FR-4</button></div></div>
<div class=row><label> 板子层数 </label><div><button>1</button><button class=checked> 2 </button><button>4</button></div></div>
<div class=row><label>板子尺寸</label><div><input placeholder=长>CM<input placeholder=宽>CM</div></div>
<div class=row><label>板子数量</label><div class=pcbNumberLabel><input readonly placeholder=数量><ul id=pcbNumberModal class=gone><li><button>5</button><li><button>10</button><li><button>确定</button></ul></div></div>
<div class=row><label>成品板厚</label><div><button disabled>0.8</button><button class=checked>1.6</button></div></div>
<div class=row><label>焊盘喷镀</label><div><button>有铅喷锡（免费）</button><button>无铅喷锡（收费+30元/平方米）</button><button>沉金（收费）</button></div></div>
<div class=row><label>阻焊覆盖</label><div><button class=checked>过孔塞油</button><button>过孔开窗</button></div></div>
<div class=row><label>是否SMT贴片</label><div><button>不需要</button><button>需要</button></div></div>
<div class=row><label>PCB订单备注</label><div><textarea></textarea></div></div>
<button class=danger>检查订单</button><button class=danger>提交订单</button><button class=danger>SAVE TO CART</button><button class=danger>下一步</button>
<div id=smt class=gone><div class=x><div class="f_label__a">贴片数量</div><div><button>5</button></div></div>
<div class=x><div class="f_label__b">焊接层</div><div><label class=ant-radio-button-wrapper><input type=radio>顶层、底层全贴</label><label class=ant-radio-button-wrapper><input type=radio>只贴顶层</label></div></div>
<div class=x><div>PCB源文件</div><div><input type=file style="display:none"><p>仅支持AD格式</p></div></div>
<div class=x><div>上传BOM<input type=file accept=".csv,.xlsx" style="display:none"></div><p></p></div>
<div class=x><div>上传坐标文件<input type=file style="display:none"></div><p></p></div></div>
<div id=extra></div><table><tr><td class=sum_label>贴片数量<td>--<td class=sum_label>板子层数<td>--</table>
<script>window.log=[];const $=s=>[...document.querySelectorAll(s)];
$('.danger').forEach(b=>b.onclick=()=>log.push('DANGER '+b.innerText));
$('.row div:not(.pcbNumberLabel)>button').forEach(b=>b.onclick=()=>{log.push(b.innerText.trim());b.parentElement.querySelectorAll('button').forEach(x=>x.classList.remove('checked'));b.classList.add('checked')});
$('.ant-radio-button-wrapper').forEach(b=>b.onclick=()=>b.classList.add('ant-radio-button-wrapper-checked'));$('#smt button').forEach(b=>b.onclick=()=>b.classList.add('checked'));
const q=$('.pcbNumberLabel input')[0],m=$('#pcbNumberModal')[0];q.onclick=()=>m.classList.toggle('gone');m.querySelectorAll('button').forEach(b=>b.onclick=()=>{q.value=b.innerText;m.classList.add('gone');log.push('qty '+b.innerText)});
$('input[type=file]').forEach(i=>i.onchange=()=>{log.push('file '+i.files[0].name);const s=document.createElement('p');s.innerText='已上传 '+i.files[0].name;i.parentElement.after(s)});
</script>"""


def _browser():
    try:
        return cdp.find_browser()
    except cdp.BrowserError:
        return ""


@unittest.skipUnless(_browser(), "没有 Chrome 系浏览器")
class OnASamplePage(unittest.TestCase):
    """真的浏览器，假的下单页。"""

    @classmethod
    def setUpClass(cls):
        class Site(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                body = FORM_PAGE.encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass
        cls.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Site)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.addClassCleanup(cls.srv.server_close)
        cls.addClassCleanup(cls.srv.shutdown)
        cls.browser = cdp.Browser(_browser(), headless=True)
        cls.addClassCleanup(cls.browser.close)
        cls.url = f"http://127.0.0.1:{cls.srv.server_port}/"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.files = {}
        for role, name in (("gerber", "Main-gerber.zip"), ("bom", "Main-bom.csv"), ("cpl", "Main-cpl.csv")):
            p = Path(tmp.name) / name
            p.write_bytes(role.encode())
            self.files[role] = {"do": "upload", "role": role, "path": str(p), "name": name, "sha256": hashlib.sha256(role.encode()).hexdigest()}
        self.said, self.asked = [], []
        self.stop = {"do": "stop", "text": "交给你"}

    def filler(self, answers=(), hosts=("127.0.0.1",)):
        answers = list(answers)

        def ask(prompt):
            self.asked.append(prompt)
            a = answers.pop(0) if answers else "q"
            return a() or "" if callable(a) else a
        f = fill.Filler(self.browser, replace(FORMS["cn"], hosts=hosts), ask, self.said.append, pause=0.02, local=True)
        self.f = f
        return f

    def js(self, code):
        return self.f.page.eval(code)

    def pick(self, label, option):
        return {"do": "choose", "key": "x", "label": label, "option": option}

    def test_uploads_and_fills_then_stops_without_submitting(self):
        steps = [{"do": "open", "url": self.url}, {"do": "human", "text": "登录"}, self.files["gerber"], self.pick("板材类别", "FR-4"), self.pick("板子层数", "4"), {"do": "size", "label": "板子尺寸", "mm": [86, 60]},
                 self.pick("板子数量", "5"), self.pick("焊盘喷镀", "无铅喷锡"), self.pick("成品板厚", "0.8"), self.pick("外层铜厚", "1"), self.pick("是否SMT贴片", "需要"), {"do": "type", "label": "PCB订单备注", "text": "第一行\n第二行"}, self.stop]
        self.filler([""]).run(steps, [{"site_label": "阻焊覆盖", "name": "", "why": "过孔"}])
        self.assertEqual(self.js("log"), ["file Main-gerber.zip", "4", "qty 5", "无铅喷锡（收费+30元/平方米）", "需要"])
        self.assertEqual(self.js("$('input[placeholder=长],input[placeholder=宽],textarea').map(x=>x.value)"), ["8.6", "6", "第一行\n第二行"])
        said = "\n".join(self.said)
        for word in ("成品板厚 应为 0.8：页面不允许选", "外层铜厚 应为 1：页面上没有这一项", "阻焊覆盖（过孔塞油）", "停在这里：交给你"):
            self.assertIn(word, said)
        self.assertEqual(len(self.asked), 1)

    def test_bom_and_cpl_go_to_their_own_slots(self):
        f = self.filler([lambda: self.js("$('#smt')[0].classList.remove('gone')")])
        f.run([{"do": "open", "url": self.url}, {"do": "human", "text": "选订单"}, self.files["bom"], self.files["cpl"], self.pick("贴片数量", "5"), self.pick("焊接层", "顶层、底层全贴"), self.stop])
        self.assertEqual(self.js("$('#smt input[type=file]').map(i=>i.files.length?i.files[0].name:'')"), ["", "Main-bom.csv", "Main-cpl.csv"])
        self.assertEqual(self.js("$('.ant-radio-button-wrapper-checked').map(x=>x.innerText.trim())"), ["顶层、底层全贴"])

    def test_stops_and_says_where(self):
        def stopped(setup, step, word):
            self.said.clear()
            f = self.filler([lambda: self.js(setup), "q"])
            with self.assertRaises(fill.Quit):
                f.run([{"do": "open", "url": self.url}, {"do": "human", "text": "x"}, step, self.stop])
            self.assertRegex("\n".join(self.said), word)
            self.assertFalse([x for x in self.js("log")], "停下之前什么也没点")
        add = "document.querySelector('#extra').innerHTML="
        gerber, layers = self.files["gerber"], self.pick("板子层数", "4")
        stopped(add + "'<a>登录</a>'", gerber, "第 3/4 步 上传 GERBER：Main-gerber.zip\n  停在这一步：页面显示还没有登录")
        stopped(add + "'<div role=dialog aria-modal=true>请选择板材</div>'", layers, "有弹窗挡着：请选择板材")
        stopped(add + "'<div class=mask></div>'", layers, "挡住")
        stopped(add + "'<div id=geetest_box style=\"height:80px\">x</div>'", layers, "验证码")
        stopped(add + "'<p>旧文件 old-board.zip</p>'", gerber, "已经有文件：old-board.zip")
        stopped("history.pushState({},'','/new?orderNo=123')", gerber, "已有订单")
        stopped("history.pushState({},'','/checkout')", layers, "付款环节")
        stopped("document.querySelector('#up').remove()", gerber, "找到 0 个")

    def test_a_stop_can_be_retried_from_the_same_step(self):
        f = self.filler([lambda: self.js("document.querySelector('#extra').innerHTML='<div aria-modal=true>公告</div>'"), lambda: self.js("document.querySelector('#extra').innerHTML=''")])
        f.run([{"do": "open", "url": self.url}, {"do": "human", "text": "x"}, self.pick("板子层数", "4"), self.stop])
        self.assertEqual(self.js("log"), ["4"])

    def test_what_the_site_read_from_the_file_is_not_overwritten(self):
        f = self.filler([lambda: self.js("(()=>{const i=$('#up input')[0],o=i.onchange;i.onchange=()=>{o();$('.row button').filter(b=>b.innerText.trim()=='2')[0].classList.remove('checked');$('.row button').filter(b=>b.innerText=='1')[0].classList.add('checked')}})()")])
        f.run([{"do": "open", "url": self.url}, {"do": "human", "text": "x"}, self.files["gerber"], self.pick("板子层数", "4"), self.stop])
        self.assertEqual(self.js("log"), ["file Main-gerber.zip"])
        self.assertIn("页面已经变成 1，与计划不符", "\n".join(self.said))

    def test_the_person_can_upload_by_hand_and_go_on(self):
        f = self.filler([lambda: self.js("document.querySelector('#up').remove()"), "s"])
        f.run([{"do": "open", "url": self.url}, {"do": "human", "text": "x"}, self.files["gerber"], self.pick("板子层数", "4"), self.stop])
        self.assertEqual(self.js("log"), ["4"])
        self.assertIn("没有自动上传，由你自己上传", "\n".join(self.said))

    def test_the_browser_stays_until_the_person_closes_it_and_leaves_nothing(self):
        b = cdp.Browser(_browser(), headless=True)
        self.addCleanup(b.close)
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch("builtins.input", side_effect=lambda _: threading.Timer(0.5, lambda: [b.call("Target.closeTarget", {"targetId": t["targetId"]}) for t in b.pages()]).start() or "q"):
            code = fill.drive(b, replace(FORMS["cn"], hosts=("127.0.0.1",)), [{"do": "human", "text": "x"}, self.stop], [])
        self.assertEqual(code, 0)
        self.assertIn("页面留给你", out.getvalue())
        self.assertIsNotNone(b.proc.returncode)
        self.assertFalse(Path(b.profile).exists(), "登录状态随临时配置一起删除")

    def test_forbidden_changed_and_foreign_are_refused(self):
        run = lambda f, step: f.run([{"do": "open", "url": self.url}, step, self.stop])  # noqa: E731
        with self.assertRaisesRegex(plan.PlanError, "不允许自动操作"):
            run(self.filler(), self.pick("操作", "提交订单"))
        Path(self.files["gerber"]["path"]).write_bytes(b"other")
        with self.assertRaisesRegex(plan.PlanError, "之后变了"):
            run(self.filler(), self.files["gerber"])
        Path(self.files["gerber"]["path"]).unlink()
        with self.assertRaisesRegex(plan.PlanError, "不见了"):
            run(self.filler(), self.files["gerber"])
        self.assertEqual(self.js("log"), [])
        with self.assertRaisesRegex(plan.PlanError, "不在本站"):
            run(self.filler(hosts=("jlc.com",)), self.stop)


if __name__ == "__main__":
    unittest.main()
