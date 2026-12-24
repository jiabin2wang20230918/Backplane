"""测试数据与 HTTP 小工具。样例文件按 KiCad 的真实写法手工构造，不联网。"""
from __future__ import annotations

import hashlib
import http.client
import io
import json
import tempfile
import threading
import time
import unittest
import uuid
import zipfile
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from jlc_adapter.config import Settings
from jlc_adapter.server import serve
from jlc_adapter.service import Service


def gerber(function: str, body: str = "D10*\nX1000000Y-1000000D03*\n") -> bytes:
    return (f"%TF.GenerationSoftware,KiCad,Pcbnew,9.0.0*%\n%TF.FileFunction,{function}*%\n%TF.FilePolarity,Positive*%\n%FSLAX46Y46*%\n"
            f"G04 Gerber Fmt 4.6, Leading zero omitted, Abs format (unit mm)*\n%MOMM*%\n%LPD*%\nG01*\nG04 APERTURE LIST*\n%ADD10C,0.100000*%\nG04 APERTURE END LIST*\n{body}M02*\n").encode()


def outline(w: float = 50, h: float = 40) -> bytes:
    x0, y0, x1, y1 = 100_000_000, -100_000_000, int((100 + w) * 1e6), int((-100 - h) * 1e6)
    return gerber("Profile,NP", f"D10*\nX{x0}Y{y0}D02*\nX{x1}Y{y0}D01*\nX{x1}Y{y1}D01*\nX{x0}Y{y1}D01*\nX{x0}Y{y0}D01*\n")


def drill(plated: bool = True, layers: int = 2) -> bytes:
    kind, tools, hits = ("Plated", "PTH", "T1C0.300\nT2C1.000\n") if plated else ("NonPlated", "NPTH", "T1C3.200\n"), "", ""
    hits = "T1\nX101.5Y-101.25\nX102.0Y-101.25\nT2\nX110.0Y-110.0\n" if plated else "T1\nX103.0Y-103.0\n"
    return (f"M48\n; DRILL file {{KiCad 9.0.0}} date 2026-01-01\n; FORMAT={{-:-/ absolute / metric / decimal}}\n; #@! TF.FileFunction,{kind[0]},1,{layers},{kind[1]}\n"
            f"FMAT,2\nMETRIC\n{kind[2]}%\nG90\nG05\n{hits}M30\n").encode()


JOB = json.dumps({"GeneralSpecs": {"Size": {"X": 50.1, "Y": 40.1}, "LayerNumber": 2, "BoardThickness": 1.6, "Finish": "None"}}).encode()
BOM = ("Designator,Quantity,Value,Footprint,MPN,Manufacturer,LCSC\r\n"
       "\"C1,C2\",2,100nF,Capacitor_SMD:C_0402_1005Metric,CL05B104KO5NNNC,Samsung,C1525\r\n"
       "R1-R3,3,10k,Resistor_SMD:R_0402_1005Metric,0402WGF1002TCE,UNI-ROYAL,\r\n"
       "U1,1,AP2112K-3.3,Package_TO_SOT_SMD:SOT-23-5,AP2112K-3.3TRG1,Diodes,51118\r\n").encode()
POSITIONS = ("Designator,Mid X,Mid Y,Rotation,Layer\r\nC1,101.5,-102.25,0.0,top\r\nC2,103.0,-102.25,90.0,top\r\nR1,105,-104,180,top\r\nR2,106,-104,270.0,top\r\n"
             "R3,107,-104,-90,bottom\r\nU1,110.123456,-110,0,top\r\nFID1,120,-120,0,top\r\n").encode()


def board_files(folder: str = "Main board", layers: int = 2) -> Dict[str, bytes]:
    g = f"{folder}/gerbers/demo"
    f = {
        f"{g}-F_Cu.gtl": gerber("Copper,L1,Top"), f"{g}-B_Cu.gbl": gerber(f"Copper,L{layers},Bot"),
        f"{g}-F_Mask.gts": gerber("Soldermask,Top"), f"{g}-B_Mask.gbs": gerber("Soldermask,Bot"),
        f"{g}-F_Silkscreen.gto": gerber("Legend,Top"), f"{g}-B_Silkscreen.gbo": gerber("Legend,Bot"),
        f"{g}-F_Paste.gtp": gerber("Paste,Top"), f"{g}-Edge_Cuts.gm1": outline(),
        f"{g}-F_Fab.gbr": gerber("AssemblyDrawing,Top"), f"{g}-job.gbrjob": JOB,
        f"{g}-PTH.drl": drill(True, layers), f"{g}-NPTH.drl": drill(False, layers),
    }
    for i in range(1, layers - 1):
        f[f"{g}-In{i}_Cu.g{i}"] = gerber(f"Copper,L{i + 1},Inr")
    return f


def order(assemble: int = 5, **manifest: Any) -> Tuple[Dict[str, Any], Dict[str, bytes]]:
    """技能写出的那种目录：(manifest, 文件)。"""
    files = board_files()
    part: Dict[str, Any] = {"name": "Main board", "kind": "pcb", "qty": 5, "options": {"layers": 2, "finish": "hasl_lead_free"}, "assemble": assemble, "files": {"gerbers": "Main board/gerbers"}}
    if assemble:
        files.update({"Main board/bom.csv": BOM, "Main board/positions.csv": POSITIONS})
        part["files"].update({"bom": "Main board/bom.csv", "positions": "Main board/positions.csv"})
    m = {"spec": 1, "title": "Demo", "ship_to": "CN", "parts": [part], **manifest}
    m["files"] = {p: hashlib.sha256(b).hexdigest() for p, b in files.items()}
    return m, files


def multipart(manifest: Any, files: Dict[str, bytes], raw: Optional[bytes] = None) -> Tuple[bytes, str]:
    """与 curl 的 `form = manifest=<manifest.json`、`form = file=@"p";filename="p"` 同样的字节。"""
    b = "------------------------" + uuid.uuid4().hex[:16]
    out = io.BytesIO()
    out.write(f'--{b}\r\nContent-Disposition: form-data; name="manifest"\r\n\r\n'.encode() + (raw if raw is not None else json.dumps(manifest).encode()) + b"\r\n")
    for p, data in files.items():
        out.write(f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="{p}"\r\nContent-Type: application/octet-stream\r\n\r\n'.encode() + data + b"\r\n")
    out.write(f"--{b}--\r\n".encode())
    return out.getvalue(), f"multipart/form-data; boundary={b}"


def unzip(data: bytes) -> Dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return {n: z.read(n) for n in z.namelist()}


class Reply:
    def __init__(self, r: http.client.HTTPResponse):
        self.code, self.headers, self.body = r.status, r.headers, r.read()

    @property
    def json(self) -> Any:
        return json.loads(self.body)

    @property
    def text(self) -> str:
        return self.body.decode("utf-8")


class LiveCase(unittest.TestCase):
    """每个用例一个真的 HTTP 服务：随机端口、临时数据目录，用完关掉。"""

    site = "cn"

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.boot()

    def boot(self, **kw: Any) -> None:
        clock = kw.pop("clock", time.time)
        self.service = Service(Settings(**{"port": 0, "site": self.site, "data_dir": Path(self.tmp.name), **kw}), clock=clock)
        self.srv, self.url = serve(self.service)
        self.port = self.srv.server_port
        t = threading.Thread(target=self.srv.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        t.start()
        self.srv.RequestHandlerClass = type("Quiet", (self.srv.RequestHandlerClass,), {"log_message": lambda *a: None})
        done = []

        def halt() -> None:
            if not done:
                done.append(1)
                self.srv.shutdown()
                self.srv.server_close()
                self.service.stop()
                t.join(5)
        self.halt = halt
        self.addCleanup(halt)

    def call(self, method: str, path: str, body: Any = None, headers: Optional[Dict[str, str]] = None) -> Reply:
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        try:
            h = dict(headers or {})
            if isinstance(body, (dict, list)):
                body, h = json.dumps(body).encode(), {"Content-Type": "application/json", **h}
            c.request(method, path, body=body, headers=h)
            return Reply(c.getresponse())
        finally:
            c.close()

    def upload(self, m: Any, files: Dict[str, bytes], raw: Optional[bytes] = None) -> Reply:
        body, ctype = multipart(m, files, raw)
        return self.call("POST", "/v1/quotes", body, {"Content-Type": ctype, "X-Backplane-Install": "0123456789abcdef01234567", "X-Backplane-Version": "0.0.0", "Accept": "application/json"})

    def get(self, q: Dict[str, str], token: Optional[str] = None) -> Reply:
        return self.call("GET", f"/v1/quotes/{q['id']}", headers={"Authorization": f"Bearer {token if token is not None else q['token']}"})

    def settle(self, q: Dict[str, str]) -> Dict[str, Any]:
        """像 hub 一样轮询，直到不再是 received / analysing。"""
        end = time.time() + 10
        while time.time() < end:
            r = self.get(q)
            self.assertEqual(r.code, 200, r.text)
            if r.json["status"] not in ("received", "analysing"):
                return r.json
            time.sleep(0.02)
        self.fail("报价没有在 10 秒内完成")

    def quoted(self, **kw: Any) -> Tuple[Dict[str, str], Dict[str, Any]]:
        r = self.upload(*order(**kw))
        self.assertEqual(r.code, 202, r.text)
        return r.json, self.settle(r.json)

    def press(self, q: Dict[str, str], action: str, **fields: str) -> Reply:
        from urllib.parse import urlencode
        return self.call("POST", f"/q/{q['id']}", urlencode({"t": q["token"], "action": action, **fields}).encode(), {"Content-Type": "application/x-www-form-urlencoded", "Origin": self.url})
