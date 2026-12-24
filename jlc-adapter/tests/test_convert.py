"""文件转换：Gerber 判层与打包、BOM、CPL、旋转修正。"""
import csv
import io
import json
import tempfile
import unittest
from pathlib import Path

from jlc_adapter import bom, gerber
from jlc_adapter.config import ConfigError

from . import helpers as h


def rows(data: bytes):
    return list(csv.reader(io.StringIO(data.decode("utf-8-sig"), newline="")))


class GerberTest(unittest.TestCase):
    def test_two_layer_board_gets_jlc_names_and_unchanged_bytes(self):
        files = h.board_files()
        pk = gerber.package(files, "Main-board")
        z = h.unzip(pk.zip)
        self.assertEqual(sorted(z), sorted(f"Main-board{x}" for x in (".GTL", ".GBL", ".GTS", ".GBS", ".GTO", ".GBO", ".GTP", ".GKO", "-PTH.DRL", "-NPTH.DRL")))
        self.assertEqual(z["Main-board.GTL"], files["Main board/gerbers/demo-F_Cu.gtl"])
        self.assertEqual(z["Main-board-PTH.DRL"], files["Main board/gerbers/demo-PTH.drl"])
        self.assertEqual((pk.problems, pk.warnings), ([], []))
        self.assertEqual((pk.copper, pk.size, pk.min_drill, pk.holes, pk.thickness), (2, (50.0, 40.0), 0.3, 4, 1.6))
        self.assertEqual({p for p, _ in pk.excluded}, {"Main board/gerbers/demo-F_Fab.gbr", "Main board/gerbers/demo-job.gbrjob"})
        self.assertEqual(pk.zip, gerber.package(files, "Main-board").zip, "同样的输入得到同样的 zip")

    def test_four_layers_and_missing_inner_layer(self):
        files = h.board_files(layers=4)
        pk = gerber.package(files, "b")
        self.assertEqual((pk.copper, pk.problems), (4, []))
        z = h.unzip(pk.zip)
        self.assertIn(b"L2,Inr", z["b.G1"])
        self.assertIn(b"L3,Inr", z["b.G2"])
        del files["Main board/gerbers/demo-In1_Cu.g1"]
        self.assertTrue(any("内层编号不连续" in p for p in gerber.package(files, "b").problems))

    def test_layer_is_told_by_x2_then_name_then_extension(self):
        plain = b"%FSLAX46Y46*%\n%MOMM*%\nM02*\n"
        for path, data, role in [
            ("x-B_Cu.gbr", h.gerber("Copper,L1,Top"), "F.Cu"), ("x-B_Cu.gbr", plain, "B.Cu"), ("x-In2_Cu.g3", plain, "In2.Cu"), ("Gerber_TopLayer.GTL", plain, "F.Cu"),
            ("x.gko", plain, "Outline"), ("x.GM1", plain, "Outline"), ("x-User_1.gbr", plain, "-"), ("x-drl_map.gbr", plain, "-"), ("x.gd1", plain, "-"), ("x.gbr", plain, "?"),
            ("readme.txt", b"hello", "-"), ("holes.TXT", b"M48\nMETRIC\n", "Drill"), ("Drill_NPTH_Through.DRL", b"M48\n", "NPTH"), ("d.gbr", h.gerber("Plated,1,2,PTH"), "PTH"),
            ("d.drl", b"M48\n; #@! TF.FileFunction,MixedPlating,1,2\n", "Drill"), ("c.gbr", b"G04 #@! TF.FileFunction,Soldermask,Bot*\n", "B.Mask")]:
            self.assertEqual(gerber.classify(path, data).role, role, path)

    def test_inner_layers_known_only_by_extension_are_renumbered_in_order(self):
        plain = b"%FSLAX46Y46*%\n%MOMM*%\nM02*\n"
        z = h.unzip(gerber.package({"a.gtl": plain, "a.g2": plain + b"one", "a.g3": plain + b"two", "a.gbl": plain, "a.gko": h.outline()}, "b").zip)
        self.assertTrue(z["b.G1"].endswith(b"one") and z["b.G2"].endswith(b"two"))

    def test_problems_are_said_not_guessed(self):
        self.assertTrue(any("板框" in p for p in gerber.package({"a-F_Cu.gtl": h.gerber("Copper,L1,Top")}, "b").problems))
        two = {"a-F_Cu.gtl": h.gerber("Copper,L1,Top"), "b-F_Cu.gtl": h.gerber("Copper,L1,Top"), "a.gm1": h.outline()}
        self.assertTrue(any("2 个文件" in p for p in gerber.package(two, "b").problems))
        both = gerber.package({"a.gtl": h.gerber("Copper,L1,Top"), "a.gko": h.outline(10, 10).replace(b"%TF.FileFunction,Profile,NP*%\n", b""), "a-Edge_Cuts.gm1": h.outline(20, 20)}, "b")
        self.assertEqual(both.size, (20.0, 20.0))
        self.assertTrue(any("多个板框候选" in w for w in both.warnings))
        odd = gerber.package({**h.board_files(), "Main board/gerbers/奇怪.gbr": b"%MOMM*%M02*"}, "b")
        self.assertTrue(any("认不出" in w for w in odd.warnings))
        self.assertIn("b-_.gbr", h.unzip(odd.zip), "认不出的文件不能悄悄丢掉")

    def test_outline_with_arcs(self):
        circle = h.gerber("Profile,NP", "D10*\nG75*\nX10000000Y0D02*\nG02*\nX10000000Y0I-10000000J0D01*\nG01*\n")
        self.assertEqual(gerber.outline_size(circle), (20.0, 20.0))
        # 左右两端是半圆的 30×10 跑道形
        slot = h.gerber("Profile,NP", "D10*\nG75*\nX0Y5000000D02*\nG01*\nX20000000Y5000000D01*\nG02*\nX20000000Y-5000000I0J-5000000D01*\nG01*\nX0Y-5000000D01*\nG02*\nX0Y5000000I0J5000000D01*\nG01*\n")
        self.assertEqual(gerber.outline_size(slot), (30.0, 10.0))
        self.assertIsNone(gerber.outline_size(b"junk"))
        self.assertEqual(gerber.outline_size(h.outline().replace(b"MOMM", b"MOIN")), (1270.0, 1016.0))

    def test_inch_drills_and_slots(self):
        self.assertEqual(gerber.drills(b"M48\nINCH,LZ\nT01C0.0400\n%\nT01\nX01Y005\nX01Y006G85X01Y007\nM30\n"), {1.016: 2})

    def test_zip_input_and_broken_zip(self):
        self.assertEqual(gerber.expand_zip(gerber.make_zip([("a/b.gtl", b"x")])), {"a/b.gtl": b"x"})
        for bad in (b"ZIPBYTES", gerber.make_zip([(f"{i}.gbr", b"") for i in range(301)])):
            with self.assertRaises(ValueError):
                gerber.expand_zip(bad)


class BomTest(unittest.TestCase):
    def test_columns_and_status(self):
        b = bom.read_bom(h.BOM)
        self.assertEqual([r.status for r in b.rows], [bom.MATCHED, bom.MISSING, bom.SUSPECT])
        self.assertIn("不是有效的 LCSC 编号", b.rows[2].reasons[0])
        self.assertEqual(rows(bom.jlc_bom(b)), [["Comment", "Designator", "Footprint", "LCSC Part #"], ["100nF", "C1,C2", "C_0402_1005Metric", "C1525"],
                                                ["10k", "R1,R2,R3", "R_0402_1005Metric", ""], ["AP2112K-3.3", "U1", "SOT-23-5", ""]])

    def test_kicad_raw_columns_semicolons_and_chinese(self):
        b = bom.read_bom("﻿\"Reference\";\"Qty\";\"Value\";\"Footprint\";\"LCSC Part #\";\"DNP\"\n\"D1 D2\";\"2\";\"红色\";\"LED_SMD:LED_0603\";\"c2286\";\"\"\nJ1;1;头;X;;yes\n".encode())
        self.assertEqual([(r.refs, r.lcsc, r.status) for r in b.rows], [(["D1", "D2"], "C2286", bom.MATCHED), (["J1"], "", bom.DNP)])
        out = bom.jlc_bom(b)
        self.assertTrue(out.startswith(b"\xef\xbb\xbf"), "有中文时带 BOM 头")
        self.assertEqual(len(rows(out)), 2, "DNP 不进 BOM")

    def test_suspicious_rows(self):
        b = bom.read_bom(b"Designator,Quantity,Value,Footprint,LCSC\nR1,1,10k,R0402,C1\nR2,1,22k,R0402,C1\nC1,2,1u,C0402,C2\nC1,1,2u,C0402,C3\nU1,1,x,y,C4/C5\nU2,1,DNP,y,C6\n")
        self.assertEqual({r.status for r in b.rows}, {bom.SUSPECT})
        text = " ".join(x for r in b.rows for x in r.reasons)
        for word in ("C1 被用在", "数量 2", "位号 C1 重复", "多个编号", "确认是否要贴"):
            self.assertIn(word, text)

    def test_unreadable_boms_are_problems(self):
        for bad in (b"", b"a,b\n1,2\n", b"Designator,DNP\nR1,yes\n"):
            self.assertTrue(bom.read_bom(bad).problems, bad)

    def test_formula_cells_are_disarmed(self):
        self.assertEqual(rows(bom.jlc_bom(bom.read_bom(b"Designator,Value,Footprint\nR1,=1+1,R0402\n")))[1][0], "'=1+1")

    def test_ref_ranges(self):
        self.assertEqual(bom.expand_refs("R1-R3, C7;U2 TP1-X4"), ["R1", "R2", "R3", "C7", "U2", "TP1-X4"])


class CplTest(unittest.TestCase):
    def test_columns_units_and_layers(self):
        b, p = bom.read_bom(h.BOM), bom.read_positions(h.POSITIONS)
        out = rows(bom.jlc_cpl(p, b, bom.RotationTable()))
        self.assertEqual(out[0], ["Designator", "Mid X", "Mid Y", "Layer", "Rotation"])
        self.assertEqual(out[1], ["C1", "101.5mm", "-102.25mm", "Top", "0"])
        self.assertEqual(out[5], ["R3", "107mm", "-104mm", "Bottom", "270"])
        self.assertEqual(out[6][1], "110.1235mm")
        self.assertEqual(p.corrections, [])
        self.assertEqual(len(bom.cross_check(b, p)), 1, "FID1 不在 BOM 中")

    def test_kicad_raw_columns_and_other_units(self):
        p = bom.read_positions(b"Ref,Val,Package,PosX,PosY,Rot,Side\n\"U1\",\"x\",\"SOT-23\",100mil,1in,45.5,bottom\n")
        self.assertEqual((p.problems, p.rows), ([], [bom.Placement("U1", 2.54, 25.4, "Bottom", 45.5, "SOT-23")]))

    def test_bad_rows_and_columns_are_problems(self):
        self.assertIn("Layer", bom.read_positions(b"Designator,Mid X,Mid Y,Rotation\nR1,1,1,0\n").problems[0])
        self.assertIn("R1", bom.read_positions(b"Designator,Mid X,Mid Y,Rotation,Layer\nR1,x,1,0,top\n").problems[0])
        self.assertIn("重复", bom.read_positions(b"Designator,Mid X,Mid Y,Rotation,Layer\nR1,1,1,0,top\nR1,2,1,0,top\n").problems[0])

    def test_rotation_table(self):
        t = bom.RotationTable([{"footprint": "^SOT-23", "rotate": 180}, {"footprint": "0402", "rotate": 90, "side": "bottom"}, {"lcsc": "c1525", "rotate": -90}])
        b, p = bom.read_bom(h.BOM), bom.read_positions(h.POSITIONS)
        rot = {r[0]: r[4] for r in rows(bom.jlc_cpl(p, b, t))[1:]}
        self.assertEqual(rot, {"C1": "270", "C2": "0", "R1": "180", "R2": "270", "R3": "0", "U1": "180", "FID1": "0"})
        self.assertEqual(len(p.corrections), 4)

    def test_rotation_table_file_is_checked(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "r.json"
            for bad in ("{", "[]", json.dumps({"rules": [{"rotate": 1}]}), json.dumps({"rules": [{"footprint": "(", "rotate": 1}]}), json.dumps({"rules": [{"lcsc": "C1", "rotate": "90"}]})):
                f.write_text(bad, encoding="utf-8")
                with self.assertRaises(ConfigError, msg=bad):
                    bom.RotationTable.load(f)
        example = Path(__file__).resolve().parent.parent / "rotations.example.json"
        self.assertEqual(len(bom.RotationTable.load(example).rules), 2)


if __name__ == "__main__":
    unittest.main()
