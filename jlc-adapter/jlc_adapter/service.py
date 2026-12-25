"""报价的存储与状态机：received → analysing → ready | failed，未确认的过期后为 expired。对外还有 quoted：文件已就绪，还没有写回实时价。

每个报价一个目录 <data>/quotes/<id>/：record.json（状态、报价、备注；token 只存 sha256）、source.zip（收到的原始文件）、out/（转换结果）、live_price.json（price.py 写回的页面价格）。
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import queue
import re
import secrets
import shlex
import shutil
import sys
import threading
import time
import traceback
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import eda, gerber, live, plan
from .config import SITES, ConfigError, Settings
from .manifest import Rejected, parse_manifest, receive
from .providers import OrderProvider, make

NOTES_MAX = 2000  # hub 的 NOTES_MAX（order_view.rs）
LABEL_PARTS_MAX = 200
_ORDERED = ("placed", "shipped", "delivered")
# 使用者在核对页上能做的标记：动作 → (允许的当前订单状态, 新状态)
_MARKS = {"placed": (("",), "placed"), "shipped": (("placed", "shipped"), "shipped"), "delivered": (("placed", "shipped"), "delivered"), "cancelled": (("placed", "shipped"), "cancelled")}


def _write(path: Path, data: bytes) -> None:
    """仅本人可读写（0600，Windows 上由目录 ACL 决定），先写临时文件再替换。"""
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    os.replace(tmp, path)


class Store:
    def __init__(self, root: Path):
        self.root = root / "quotes"
        try:
            self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        except OSError as e:
            raise ConfigError(f"数据目录用不了（{root}）：{e}") from None

    def dir(self, qid: str) -> Path:
        return self.root / qid

    def read(self, qid: str) -> Optional[Dict[str, Any]]:
        if not re.fullmatch(r"q_[A-Za-z0-9]{1,64}", qid):
            return None
        try:
            return json.loads((self.dir(qid) / "record.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def save(self, rec: Dict[str, Any]) -> None:
        _write(self.dir(rec["id"]) / "record.json", json.dumps(rec, ensure_ascii=False).encode("utf-8"))

    def live_price(self, qid: str) -> Any:
        """price.py 写回的内容；没有时为 None，读不出来时为空对象。"""
        try:
            return json.loads((self.dir(qid) / live.FILE).read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError, RecursionError):
            return {}

    def save_live_price(self, qid: str, stored: Dict[str, Any]) -> None:
        """单独一个文件：写回发生在另一个进程里，不能和服务抢着改 record.json。"""
        _write(self.dir(qid) / live.FILE, json.dumps(stored, ensure_ascii=False).encode("utf-8"))

    def create(self, rec: Dict[str, Any], source: bytes) -> None:
        d = self.dir(rec["id"])
        d.mkdir(mode=0o700)
        try:
            (d / "out").mkdir(mode=0o700)
            _write(d / "source.zip", source)
            self.save(rec)
        except OSError:
            shutil.rmtree(d, ignore_errors=True)
            raise

    def ids(self) -> List[str]:
        return sorted(p.name for p in self.root.iterdir() if p.name.startswith("q_"))


class Service:
    def __init__(self, settings: Settings, provider: Optional[OrderProvider] = None, clock: Callable[[], float] = time.time):
        self.settings, self.clock = settings, clock
        self.site = SITES[settings.site]
        self.provider = provider or make(settings)
        self.store = Store(settings.data_dir)
        self.lock = threading.RLock()  # 护住每一次"读记录 → 改 → 写回"
        self.jobs: "queue.Queue[Optional[str]]" = queue.Queue()
        self.worker = threading.Thread(target=self._work, name="quotes", daemon=True)

    def start(self) -> None:
        for qid in self.store.ids():  # 上次没做完的接着做
            rec = self.store.read(qid)
            if rec and rec["status"] in ("received", "analysing"):
                self.jobs.put(qid)
        self.worker.start()

    def stop(self) -> None:
        self.jobs.put(None)
        self.worker.join(timeout=10)

    # ---- 估价 ----

    def estimate(self, body: Any) -> Dict[str, Any]:
        parts = body.get("parts") if isinstance(body, dict) else None
        if not isinstance(parts, list):
            raise Rejected("parts 必须是数组")
        if len(parts) > LABEL_PARTS_MAX:
            raise Rejected(f"零件太多（最多 {LABEL_PARTS_MAX} 个）")
        rows = [self.provider.estimate(p) for p in parts]
        return {"label": "", "currency": self.site.currency, "site": self.site.key, "parts": rows}

    # ---- 报价 ----

    def submit(self, body: bytes, content_type: str) -> Dict[str, Any]:
        manifest, raw, files = receive(body, content_type)
        key = manifest.get("eda", "kicad")
        if not isinstance(key, str) or key not in eda.SOURCES:
            raise Rejected(f"不支持的 EDA 导出源：{str(key)[:40]}")
        qid, token = "q_" + secrets.token_hex(12), secrets.token_urlsafe(32)
        rec = {"id": qid, "token_sha256": hashlib.sha256(token.encode()).hexdigest(), "status": "received", "created": int(self.clock()),
               "site": self.site.key, "notes": "", "confirmed_at": 0, "order": None, "quote": None, "view": None, "outputs": [], "error": ""}
        source = gerber.make_zip([("manifest.json", raw)] + sorted((p, b) for p, b in files.items() if p != "manifest.json"))
        self.store.create(rec, source)
        self.jobs.put(qid)
        return {"id": qid, "token": token, "status": "received"}

    def _work(self) -> None:
        while True:
            qid = self.jobs.get()
            if qid is None:
                return
            try:
                self._process(qid)
            except Exception:  # 一份报价出错不能停掉后台线程
                traceback.print_exc(file=sys.stderr)
                try:
                    self._update(qid, status="failed", error="打包时出错，详情见适配服务的日志")
                except Exception:
                    traceback.print_exc(file=sys.stderr)

    def _update(self, qid: str, **fields: Any) -> Dict[str, Any]:
        with self.lock:
            rec = self.store.read(qid)
            if rec is None:
                raise Rejected("没有这份报价", 404)
            rec.update(fields)
            self.store.save(rec)
            return rec

    def _process(self, qid: str) -> None:
        rec = self._update(qid, status="analysing")
        files = gerber.expand_zip((self.store.dir(qid) / "source.zip").read_bytes(), limited=False)
        manifest = parse_manifest(files.pop("manifest.json"))
        # 报价跟着收件时的站点；换站点重启后，没做完的旧报价仍按原站点做
        provider = self.provider if rec["site"] == self.site.key else make(_with_site(self.settings, rec["site"]))
        result = provider.quote(manifest, eda.SOURCES[manifest.get("eda", "kicad")].collect(manifest, files))
        out = self.store.dir(qid) / "out"
        for name, data in result.outputs.items():
            _write(out / name, data)
        digests = {name: hashlib.sha256(data).hexdigest() for name, data in result.outputs.items()}  # 上传前用它确认文件没被改过
        self._update(qid, status="ready", quote=result.quote, view=result.view, outputs=sorted(result.outputs), sha256=digests, error="")

    # ---- 读取与使用者的动作 ----

    def open(self, qid: str, token: str) -> Dict[str, Any]:
        """token 对得上才给记录；状态已按过期换算。"""
        with self.lock:  # Windows 上正被读的文件不能被替换，读写要错开
            rec = self.store.read(qid)
        if rec is None:
            raise Rejected("没有这份报价", 404)
        if not token or not hmac.compare_digest(hashlib.sha256(token.encode("utf-8", "replace")).hexdigest(), rec["token_sha256"]):
            raise Rejected("token 不对", 401)
        rec = with_expiry(rec, self.clock(), self.settings.quote_ttl_days)
        if rec["quote"]:  # 只给这次应答用，不写回 record.json
            rec["shown"] = live.compose(rec, live.restore(self.store.live_price(qid)), live.command("show", qid, self.settings.data_dir, self.settings.quote_ttl_days))
        return rec

    def public(self, rec: Dict[str, Any]) -> Dict[str, Any]:
        """GET /v1/quotes/<id>。`pilot` 恒为 false：为 true 时 hub 会说"测试付款"。

        还没有实时价时状态是 quoted 而不是 ready：hub 只在状态变化时更新订单卡（order.rs watch），写回后变成 ready，价格和 Buy now 才会自己出现。
        """
        waiting = rec["status"] == "ready" and bool(rec["shown"]["unavailable"])
        out = {"id": rec["id"], "status": "quoted" if waiting else rec["status"], "pilot": False, "site": rec["site"], "currency": SITES[rec["site"]].currency,
               "order": rec["order"], "confirmed": bool(rec["confirmed_at"]), "notes": rec["notes"]}
        if rec["quote"]:
            out["quote"] = rec["shown"]
        if rec["status"] == "failed":
            out["error"] = rec["error"]
        return out

    def notes(self, qid: str, token: str, body: Any) -> Dict[str, Any]:
        text = body.get("notes") if isinstance(body, dict) else None
        if not isinstance(text, str):
            raise Rejected("notes 必须是字符串")
        text = text.replace("\r\n", "\n").strip()
        if len(text) > NOTES_MAX:
            raise Rejected(f"备注最多 {NOTES_MAX} 个字符")
        with self.lock:
            rec = self.open(qid, token)
            if rec["confirmed_at"] or (rec["order"] or {}).get("status") in _ORDERED:
                raise Rejected("这份报价已经确认或已下单，不能再改备注；可在核对页撤销确认后重试", 409)
            self._update(qid, notes=text)
        return {"ok": True}

    def act(self, qid: str, token: str, action: str, tracking: str = "") -> None:
        """核对页上的按钮。只记录使用者说的话，从不联系嘉立创。"""
        with self.lock:
            rec = self.open(qid, token)
            now = (rec["order"] or {}).get("status", "")
            now = "" if now == "cancelled" else now
            if rec["status"] != "ready":
                raise Rejected("报价还没有就绪或已过期", 409)
            if action in ("confirm", "unconfirm"):
                if now:
                    raise Rejected("已经标记为下单，请先撤销", 409)
                if action == "confirm" and rec["quote"]["problems"]:
                    raise Rejected("还有需要解决的问题，不能确认", 409)
                self._update(qid, confirmed_at=int(self.clock()) if action == "confirm" else 0)
                return
            if action not in _MARKS:
                raise Rejected("未知的操作")
            allowed, new = _MARKS[action]
            if now not in allowed:
                raise Rejected("当前状态下不能这样标记", 409)
            if action == "placed" and not rec["confirmed_at"]:
                raise Rejected("请先核对并确认", 409)
            order = {"status": new, "tracking": (re.sub(r"[\x00-\x1f\x7f]", "", tracking).strip()[:100] or (rec["order"] or {}).get("tracking", "")) if new in ("shipped", "delivered") else "", "at": int(self.clock())}
            self._update(qid, order=order)

    def plan(self, rec: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], str]:
        """(填单计划, 做不出来的原因)。只读本地文件；真正上传只能由使用者在终端里运行 fill.py。"""
        try:
            return plan.build(rec, self.store.dir(rec["id"])), ""
        except plan.PlanError as e:
            return None, str(e)

    def fill_command(self, qid: str) -> str:
        script = Path(__file__).resolve().parent.parent / "fill.py"
        return " ".join(map(shlex.quote, ["python3", str(script), "upload", qid, "--data-dir", str(self.settings.data_dir.resolve())]))

    def download(self, rec: Dict[str, Any], name: str) -> Tuple[str, bytes]:
        if name == "source.zip":
            return f"{rec['id']}-source.zip", (self.store.dir(rec["id"]) / name).read_bytes()
        if name not in rec["outputs"]:  # 只给记录里登记过的名字，路径穿越到不了文件系统
            raise Rejected("没有这个文件", 404)
        return name, (self.store.dir(rec["id"]) / "out" / name).read_bytes()


def with_expiry(rec: Dict[str, Any], now: float, ttl_days: int) -> Dict[str, Any]:
    """没确认也没下单的报价，过了期限就换算成 expired。"""
    ordered = (rec["order"] or {}).get("status") in _ORDERED
    if rec["status"] == "ready" and not ordered and not rec["confirmed_at"] and now - rec["created"] > ttl_days * 86400:
        rec["status"] = "expired"
    return rec


def _with_site(s: Settings, site: str) -> Settings:
    return replace(s, site=site)
