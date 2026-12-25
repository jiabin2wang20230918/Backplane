"""price.py 的命令行：Codex / Claude Code 取要报价的文件，并把页面上读到的价格写回对应报价。

结果都是标准输出上的一个 JSON；失败时标准错误里有原因，退出码 1，原来的记录不变。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from . import config, live
from .config import SITES, ConfigError
from .manifest import Rejected
from .service import Store, with_expiry

_MAX_INPUT = 2 * 1024 * 1024


def main(argv: Optional[Sequence[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    p = argparse.ArgumentParser(prog="jlc-adapter price", description="把从嘉立创页面读到的实时价写回一份报价。不联网，不打开浏览器，也不估价。")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name, about in (("list", "列出本机的报价"), ("show", "一份报价要上传的文件、参数和写回模板"), ("set", "写回页面上读到的价格"), ("fail", "记录没能读到价格的原因，并去掉之前写回的价格")):
        c = sub.add_parser(name, help=about, description=about)
        c.add_argument("--data-dir", help="适配服务的数据目录，默认与服务相同")
        c.add_argument("--quote-ttl-days", help="与适配服务相同的过期天数")
        if name != "list":
            c.add_argument("quote", help="报价编号 q_…")
        if name == "set":
            c.add_argument("--from", dest="source", required=True, metavar="FILE", help="价格 JSON 文件，- 为标准输入；格式见 show 的 template")
        if name == "fail":
            c.add_argument("--reason", required=True, help="为什么没读到，例如“需要登录”")
    a = p.parse_args(argv)
    try:
        flags = (["--data-dir", a.data_dir] if a.data_dir else []) + (["--quote-ttl-days", a.quote_ttl_days] if a.quote_ttl_days else [])
        settings = config.load(flags)
        if not (settings.data_dir / "quotes").is_dir():
            raise Rejected(f"没有找到报价数据：{settings.data_dir / 'quotes'}（适配服务用了别的 --data-dir 时，这里也要加上）")
        store = Store(settings.data_dir)
        if a.cmd == "list":
            out: Any = _list(store, settings)
        else:
            rec = store.read(a.quote)
            if rec is None:
                raise Rejected(f"没有这份报价：{a.quote}", 404)
            rec = with_expiry(rec, time.time(), settings.quote_ttl_days)
            out = _show(store, rec) if a.cmd == "show" else _set(store, rec, a.source) if a.cmd == "set" else _fail(store, rec, a.reason)
    except (Rejected, ConfigError) as e:
        print(f"没有完成：{e}", file=sys.stderr)
        return 1
    except OSError as e:
        print(f"没有完成：读写文件失败：{e}", file=sys.stderr)
        return 1
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def _list(store: Store, settings: config.Settings) -> List[Dict[str, Any]]:
    recs = [with_expiry(r, time.time(), settings.quote_ttl_days) for r in map(store.read, store.ids()) if r]
    return [{"quote": r["id"], "title": (r["view"] or {}).get("title", ""), "site": r["site"], "created": time.strftime("%Y-%m-%d %H:%M", time.localtime(r["created"])), "status": r["status"],
             "priced": live.restore(store.live_price(r["id"]))["price"] is not None} for r in sorted(recs, key=lambda r: -r["created"])]


def _files(store: Store, rec: Dict[str, Any], names: Sequence[Any]) -> List[Dict[str, Any]]:
    """要上传的文件；和生成时不一样就停，否则读到的价格对不上这份报价。"""
    out = []
    for name, label in names:
        path = (store.dir(rec["id"]) / "out" / name).resolve()
        data = path.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        if rec.get("sha256", {}).get(name, digest) != digest:
            raise Rejected(f"文件与生成时不一样，可能被改过，请重新报价：{path}")
        out.append({"name": name, "label": label, "path": str(path), "size": len(data), "sha256": digest})
    return out


def _show(store: Store, rec: Dict[str, Any]) -> Dict[str, Any]:
    site, why = SITES[rec["site"]], live.refusal(rec)
    parts = (rec["view"] or {}).get("parts", [])
    boards = [{"name": v["name"], "qty": v["qty"], "assemble": v["assemble"], "params": dict(v["params"]), "files": _files(store, rec, v["downloads"])} for v in parts if v["board"]]
    covers = ["pcb"] + (["smt", "components"] if any(b["assemble"] for b in boards) else [])
    state = live.restore(store.live_price(rec["id"]))
    return {"quote": rec["id"], "title": (rec["view"] or {}).get("title", ""), "status": rec["status"], "can_write": not why, "blocked": why, "guide": str(live.GUIDE),
            "site": site.key, "site_name": site.name, "currency": site.currency, "pages": {"pcb": site.pcb_url, "smt": site.smt_url},
            "boards": boards, "not_boards": [v["name"] for v in parts if not v["board"]], "notes": rec["notes"], "warnings": (rec["quote"] or {}).get("warnings", []),
            "current": state["price"], "reason": state["reason"],
            # 金额和时间留空：照原样交回来会被拒绝
            "template": {"source": "web", "site": site.key, "currency": site.currency, "total": None, "items": [{"name": "页面上的费用名称", "amount": None}], "covers": covers, "read_at": None, "url": None,
                         "lead_days": None, "components": [{"lcsc": "C…", "unit_price": None, "stock": None, "qty": None, "amount": None}] if "smt" in covers else None, "note": None}}


def _set(store: Store, rec: Dict[str, Any], source: str) -> Dict[str, Any]:
    if source == "-":
        data = getattr(sys.stdin, "buffer", sys.stdin).read(_MAX_INPUT + 1)
    else:
        with open(Path(source), "rb") as f:
            data = f.read(_MAX_INPUT + 1)
    if len(data) > _MAX_INPUT:
        raise Rejected("价格 JSON 太大")
    try:
        raw = json.loads(data if isinstance(data, str) else data.decode("utf-8-sig"))
    except (ValueError, RecursionError):
        raise Rejected("价格不是有效的 JSON") from None
    stored = live.accept(rec, raw, time.time())
    _files(store, rec, [n for v in rec["view"]["parts"] if v["board"] for n in v["downloads"]])
    store.save_live_price(rec["id"], stored)
    price = stored["price"]
    return {"ok": True, "quote": rec["id"], "total": live.money(SITES[rec["site"]], price["total"]), "read_at": price["read_at"], "origin": live.origin(price)}


def _fail(store: Store, rec: Dict[str, Any], reason: str) -> Dict[str, Any]:
    why = live.refusal(rec)
    if why:
        raise Rejected(why, 409)
    text = live.words(reason, "reason", 500)
    store.save_live_price(rec["id"], {"reason": text, "written_at": int(time.time())})
    return {"ok": True, "quote": rec["id"], "total": None, "reason": text}


if __name__ == "__main__":
    sys.exit(main())
