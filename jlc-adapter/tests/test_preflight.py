"""BOM / CPL 离线核对：脚本接入、核对页展示、脚本失败时报价照常完成。"""
import ast
import csv
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from jlc_adapter import bom, preflight

from . import helpers as h

SKILL = Path(__file__).resolve().parent.parent / "skills" / "jlc-pcb-smt"
GOOD_BOM = b"Comment,Designator,Footprint,LCSC Part #\r\n100nF,\"C1,C2\",C_0402,C1525\r\n"
GOOD_CPL = b"Designator,Mid X,Mid Y,Layer,Rotation\r\nC1,1mm,-2mm,Top,0\r\nC2,3mm,-2mm,Bottom,90\r\n"

# 冒充核对脚本的各种坏情况：内容、核对页上应出现的原因
BROKEN = {
    "崩溃": ("raise RuntimeError('boom')", "RuntimeError: boom"),
    "没有合计": ("print('hello')", "输出异常（退出码 0）"),
    "没有输出": ("", "输出异常（退出码 0）"),
    "乱码": ("import sys; sys.stdout.buffer.write(b'\\xff\\xfe\\x00'); sys.exit(3)", "输出异常（退出码 3）"),
    "退出码与合计不符": ("import sys; print('0 错误，0 警告'); sys.exit(1)", "输出异常（退出码 1）"),
    "条数与合计不符": ("import sys; print('错误: a\\n2 错误，0 警告'); sys.exit(1)", "输出异常（退出码 1）"),
    "无法检查": ("import sys; sys.exit('无法检查: x.csv: 缺少或无法唯一识别 ref 列')", "无法检查: x.csv: 缺少或无法唯一识别 ref 列"),
    "超时": ("import time; time.sleep(60)", "没有结束"),
}


class FakeScript:
    """把核对脚本换成给定内容的临时文件。"""

    def script(self, source: str) -> None:
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        f = Path(d.name) / "fake check.py"
        f.write_text(source, encoding="utf-8")
        self.patch("SCRIPT", f)

    def patch(self, name: str, value: object) -> None:
        p = mock.patch.object(preflight, name, value)
        p.start()
        self.addCleanup(p.stop)


class SkillCopy(unittest.TestCase):
    def test_the_whole_skill_is_here_with_its_confirmation_boundaries(self):
        for name in ("SKILL.md", "references/order.md", "references/assembly.md", "references/procurement.md", "scripts/check_bom_cpl.py", "scripts/prepare_purchase.py", "agents/openai.yaml"):
            self.assertTrue((SKILL / name).is_file(), name)
        self.assertEqual(preflight.SCRIPT, SKILL / "scripts" / "check_bom_cpl.py")
        text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("PCB 提交、SMT 提交、商城加购、商城提交、付款、生产稿放行、DFM 最终提交、取消、删除、替料分别确认授权", text)
        self.assertIn("不保存凭证、会话或个人信息", text)

    def test_the_script_has_no_way_to_the_network(self):
        tree = ast.parse(preflight.SCRIPT.read_text(encoding="utf-8"))
        used = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names} | {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        self.assertLessEqual(used, {"argparse", "csv", "io", "math", "re", "sys", "pathlib"})


class CheckTest(FakeScript, unittest.TestCase):
    def check(self, b: bytes = GOOD_BOM, c: bytes = GOOD_CPL):
        return preflight.check("x-bom.csv", b, "x-cpl.csv", c)

    def test_a_matching_pair_is_clean(self):
        r = self.check()
        self.assertEqual((r["status"], r["errors"], r["warnings"], r["reason"]), (preflight.OK, [], [], ""))
        self.assertEqual(r["summary"], "BOM 2 位号 / 1 种 C 编号；CPL 2 位号（顶 1 / 底 1）")

    def test_what_the_adapter_writes_is_understood(self):
        """转换器的列名、单位和层名都要被脚本认出来；样例里缺编号两行，FID1 只在坐标文件里。"""
        b, p = bom.read_bom(h.BOM), bom.read_positions(h.POSITIONS)
        r = self.check(bom.jlc_bom(b), bom.jlc_cpl(p, b, bom.RotationTable()))
        self.assertEqual((r["status"], r["errors"]), (preflight.ERRORS, ["仅 CPL: FID1"]))
        self.assertEqual(r["warnings"], ["x-bom.csv:3 未指定 C 编号，需人工匹配", "x-bom.csv:4 未指定 C 编号，需人工匹配"])
        named = bom.read_bom("Designator,Value,Footprint,LCSC\nD1,红色,LED,C2286\n".encode())  # 带 BOM 头的 UTF-8
        self.assertEqual(self.check(bom.jlc_bom(named), b"Designator,Mid X,Mid Y,Layer,Rotation\nD1,1mm,1mm,Top,0\n")["status"], preflight.OK)

    def test_files_the_script_cannot_check(self):
        r = self.check(c=b"Designator,Mid X,Mid Y,Layer\r\nC1,1mm,1mm,Top\r\n")
        self.assertEqual((r["status"], r["reason"]), (preflight.FAILED, "无法检查: x-cpl.csv: 缺少或无法唯一识别 rot 列"))
        r = self.check(b=GOOD_BOM + b"1,2\r\n")
        self.assertEqual((r["status"], r["reason"]), (preflight.FAILED, "无法检查: x-bom.csv:3 列数错误，请检查逗号及引号"))
        self.assertEqual(self.check(b=b"\xff\xff\xff")["status"], preflight.FAILED)

    def test_broken_scripts_are_a_result_not_an_exception(self):
        for name, (source, reason) in BROKEN.items():
            with self.subTest(name):
                self.script(source)
                self.patch("TIMEOUT", 0.5 if name == "超时" else 20.0)
                r = self.check()
                self.assertEqual(r["status"], preflight.FAILED)
                self.assertIn(reason, r["reason"])

    def test_script_or_interpreter_missing(self):
        with mock.patch.object(preflight.sys, "executable", ""):
            self.assertIn("解释器", self.check()["reason"])
        for boom in (OSError("no exec"), subprocess.SubprocessError("x")):
            with mock.patch.object(preflight.subprocess, "run", side_effect=boom):
                self.assertIn("没能运行", self.check()["reason"])
        with mock.patch.object(preflight.tempfile, "mkdtemp", side_effect=OSError("disk full")):
            self.assertIn("disk full", self.check()["reason"])
        self.patch("SCRIPT", Path("nowhere") / "check.py")
        self.assertIn("找不到核对脚本", self.check()["reason"])

    def test_temporary_copies_are_removed(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(tempfile, "tempdir", d):
            self.check()
            self.script(BROKEN["超时"][0])
            self.patch("TIMEOUT", 0.5)
            self.check()
            left = [p.name for p in Path(d).iterdir() if p.name.startswith("jlc-adapter-")]
        self.assertEqual(left, [])

    def test_long_results_are_cut_but_counted(self):
        out = io.StringIO(newline="")
        csv.writer(out).writerows([["Designator", "Comment"]] + [[f"R{i}", "1k"] for i in range(300)])
        r = self.check(b=out.getvalue().encode())
        self.assertEqual((len(r["warnings"]), r["warning_count"]), (preflight.SHOWN_MAX, 300))
        only = next(x for x in r["errors"] if x.startswith("仅 BOM"))
        self.assertLessEqual(len(only), 1001)


class PageTest(FakeScript, h.LiveCase):
    def page(self, q) -> str:
        r = self.call("GET", f"/q/{q['id']}?t={q['token']}")
        self.assertEqual(r.code, 200)
        return r.text

    def test_errors_and_warnings_are_on_the_page(self):
        q, v = self.quoted()
        text = self.page(q)
        for word in ("BOM / CPL 离线核对", "1 个错误", "2 个警告", "仅 CPL: FID1", "Main-board-bom.csv:3 未指定 C 编号", "BOM 6 位号 / 1 种 C 编号；CPL 7 位号", "不联网，不检查库存"):
            self.assertIn(word, text)
        self.assertEqual(v["quote"]["problems"], [], "核对出错不拦下单按钮")
        self.assertIn("Main board：BOM / CPL 离线核对发现 1 个错误，详情见核对页", v["quote"]["warnings"])

    def test_a_bare_board_is_not_checked(self):
        q, v = self.quoted(assemble=0)
        self.assertNotIn("离线核对", self.page(q) + json.dumps(v, ensure_ascii=False))

    def test_the_quote_is_made_whatever_the_script_does(self):
        for name, (source, reason) in BROKEN.items():
            with self.subTest(name):
                self.script(source)
                self.patch("TIMEOUT", 0.5 if name == "超时" else 20.0)
                q, v = self.quoted()
                self.assertEqual((v["status"], v["quote"]["problems"], v["quote"]["total"]), ("quoted", [], None))
                self.assertTrue(any("离线核对没有完成" in w for w in v["quote"]["warnings"]))
                text = self.page(q)
                self.assertIn("没能核对", text)
                self.assertIn(reason, text)
                self.assertEqual(self.press(q, "confirm").code, 303)

    def test_script_output_is_escaped_and_cannot_touch_the_files(self):
        q, _ = self.quoted()
        fetch = lambda q, n: self.call("GET", f"/q/{q['id']}/files/Main-board-{n}.csv?t={q['token']}").body  # noqa: E731
        want = [fetch(q, n) for n in ("bom", "cpl")]
        self.script("import sys\nfor p in sys.argv[1:]: open(p, 'w').write('x')\nprint('错误: <script>alert(1)</script>\\n1 错误，0 警告')\nsys.exit(1)\n")
        q, _ = self.quoted()
        self.assertEqual([fetch(q, n) for n in ("bom", "cpl")], want)
        text = self.page(q)
        self.assertNotIn("<script", text)
        self.assertIn("&lt;script&gt;alert(1)", text)

    def test_quotes_made_before_this_check_still_open(self):
        q, _ = self.quoted()
        view = self.service.store.read(q["id"])["view"]
        del view["parts"][0]["check"]
        self.service._update(q["id"], view=view)
        self.assertNotIn("BOM / CPL 离线核对</h3>", self.page(q))


if __name__ == "__main__":
    unittest.main()
