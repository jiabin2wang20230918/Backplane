"""实时报价：校验并呈现 Codex / Claude Code 从嘉立创页面读到的价格。

这里不算价、不联网、不打开浏览器。金额只有一个来源：price.py 写回的 live_price.json；没有它就没有金额。
"""
from __future__ import annotations

import re
import shlex
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit

from .bom import MATCHED, MISSING, SUSPECT
from .config import SITES, Site
from .manifest import Rejected

FILE = "live_price.json"
ROOT = Path(__file__).resolve().parent.parent
GUIDE = ROOT / "skills" / "jlc-live-quote" / "SKILL.md"
SOURCES = {"web": "官网", "jlc-assistant": " jlc-assistant"}
COVERS = {"pcb": "裸板", "smt": "贴装", "components": "元件费", "shipping": "运费", "tax": "税费"}
HOSTS = {"cn": ("jlc.com", "jlc-smt.com", "szlcsc.com"), "intl": ("jlcpcb.com", "lcsc.com")}
NOT_READ = "还没有从嘉立创页面读到实时价"
NO_FILES = "没有实时价：嘉立创要上传制造文件后才给出价格。请先用 Buy it 生成报价，再由 Codex 或 Claude Code 读取页面价格"
_ORDERED = ("placed", "shipped", "delivered")
_REQUIRED = ("source", "site", "currency", "total", "items", "covers", "read_at")
_OPTIONAL = ("url", "lead_days", "components", "note")
_CLOCK_SKEW = 300  # 读取时间最多比本机时钟快多少秒
_OLD_PRICE_WORDS = re.compile(r"参考估价|参考价|块估价")  # 旧版本按规则价写进记录的提醒


# ---- 校验写回的内容 ----

def _amount(v: Any, name: str, digits: int = 2) -> float:
    """页面上的数字原样采用：不四舍五入，不接受字符串，免得把“¥1,200”之类猜错。"""
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not abs(v) < 1e8:
        raise Rejected(f"{name} 必须是页面上的数字（JSON 数，不带币种符号和千分位）")
    if round(v, digits) != v:
        raise Rejected(f"{name} 最多 {digits} 位小数，请照抄页面上的数字：{v}")
    return v


def _count(v: Any, name: str) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v < 10 ** 12:
        raise Rejected(f"{name} 必须是不小于 0 的整数")
    return v


def words(v: Any, name: str, most: int = 200) -> str:
    if not isinstance(v, str):
        raise Rejected(f"{name} 必须是文字")
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", v).strip()
    if not text or len(text) > most:
        raise Rejected(f"{name} 不能为空，最多 {most} 个字符")
    return text


def _fields(v: Any, name: str, required: Any, optional: Any) -> Dict[str, Any]:
    if not isinstance(v, dict):
        raise Rejected(f"{name} 必须是一个对象")
    missing, extra = [k for k in required if v.get(k) is None], sorted(set(v) - set(required) - set(optional))
    if missing:
        raise Rejected(f"{name} 缺少 {'、'.join(missing)}")
    if extra:
        raise Rejected(f"{name} 里有不认识的字段：{'、'.join(str(k)[:40] for k in extra)}")
    return {k: x for k, x in v.items() if x is not None}


def _rows(v: Any, name: str, most: int) -> List[Any]:
    if not isinstance(v, list) or not 0 < len(v) <= most:
        raise Rejected(f"{name} 必须是 1 到 {most} 行的数组")
    return v


def _time(v: Any) -> datetime:
    try:
        t = datetime.fromisoformat(re.sub(r"[Zz]$", "+00:00", v))
        t.timestamp()
    except (TypeError, ValueError, OverflowError):
        raise Rejected("read_at 必须是 ISO 8601 时间，例如 2026-12-25T15:04:05+08:00") from None
    if t.tzinfo is None:
        raise Rejected("read_at 要带时区，例如 2026-12-25T15:04:05+08:00")
    return t


def _url(v: Any, site: str) -> str:
    """只留协议、域名和路径：查询串里可能有会话信息。"""
    try:
        u = urlsplit(v)
        host = (u.hostname or "").lower()
    except (TypeError, ValueError, AttributeError):
        raise Rejected("url 不是有效的网址") from None
    if u.scheme != "https" or not any(host == h or host.endswith("." + h) for h in HOSTS[site]):
        raise Rejected(f"url 必须是{SITES[site].name}的 https 页面（{'、'.join(HOSTS[site])}）")
    return words(f"https://{host}{u.path}", "url", 500)


def parse(raw: Any) -> Dict[str, Any]:
    """一次页面读数。字段不全或认不出就抛 Rejected，绝不补数。"""
    v = _fields(raw, "报价", _REQUIRED, _OPTIONAL)
    if v["source"] not in list(SOURCES):
        raise Rejected(f"source 必须是 {' 或 '.join(SOURCES)}")
    if v["site"] not in list(SITES):
        raise Rejected("site 必须是 cn（国内站）或 intl（国际站）")
    site = SITES[v["site"]]
    if v["currency"] != site.currency:
        raise Rejected(f"{site.name}的价格要用 {site.currency}，请把页面切换到这个币种后重新读取，不要自己换算")
    covers = v["covers"]
    if not isinstance(covers, list) or "pcb" not in covers or any(c not in list(COVERS) for c in covers):
        raise Rejected(f"covers 必须是数组，写明总价包含哪些：{'、'.join(COVERS)}，其中必须有 pcb")
    total, items = _amount(v["total"], "total"), []
    for i, x in enumerate(_rows(v["items"], "items", 200)):
        x = _fields(x, f"items[{i}]", ("name", "amount"), ())
        items.append({"name": words(x["name"], f"items[{i}].name"), "amount": _amount(x["amount"], f"items[{i}].amount", 6)})
    if total < 0 or (total == 0 and not any(x["amount"] for x in items)):
        raise Rejected("total 不能是负数；页面显示 0 元时，明细里要有原价和减免")
    out = {"source": v["source"], "site": site.key, "currency": site.currency, "total": total, "items": items, "covers": [c for c in COVERS if c in covers],
           "read_at": _time(v["read_at"]).isoformat(timespec="seconds"), "lead_days": _count(v.get("lead_days", 0), "lead_days"), "components": [], "url": "", "note": ""}
    if v.get("url") or v["source"] == "web":
        out["url"] = _url(v.get("url"), site.key)
    if v.get("note"):
        out["note"] = words(v["note"], "note", 500)
    for i, x in enumerate(_rows(v["components"], "components", 1000) if v.get("components") else ()):
        name = f"components[{i}]"
        x = _fields(x, name, ("lcsc",), ("unit_price", "stock", "qty", "amount"))
        if not isinstance(x["lcsc"], str) or not re.fullmatch(r"C[1-9]\d{0,11}", x["lcsc"]):
            raise Rejected(f"{name}.lcsc 必须是 C 开头的立创编号")
        if "unit_price" not in x and "stock" not in x:
            raise Rejected(f"{name} 至少要有 unit_price 或 stock")
        row: Dict[str, Any] = {"lcsc": x["lcsc"]}
        for k in ("unit_price", "amount"):
            if k in x:
                row[k] = _amount(x[k], f"{name}.{k}", 6)
                if row[k] < 0:
                    raise Rejected(f"{name}.{k} 不能是负数")
        row.update({k: _count(x[k], f"{name}.{k}") for k in ("stock", "qty") if k in x})
        out["components"].append(row)
    return out


def refusal(rec: Dict[str, Any]) -> str:
    """这份报价现在为什么不能写回价格；可以写时为空。`rec` 的状态已按过期换算。"""
    if rec["status"] in ("received", "analysing"):
        return "制造文件还在整理，稍后再写回"
    if rec["status"] != "ready":
        return "报价已过期，请重新报价" if rec["status"] == "expired" else "这份报价没有做成，请重新报价"
    if rec["quote"]["problems"]:
        return "报价有需要先解决的问题，文件会变，现在的价格不适用：" + "；".join(rec["quote"]["problems"])
    if (rec["order"] or {}).get("status") in _ORDERED:
        return "这份报价已经标记为下单"
    if rec["confirmed_at"]:
        return "使用者已经在核对页确认；价格有变化时，要先由使用者撤销确认"
    return ""


def accept(rec: Dict[str, Any], raw: Any, now: float) -> Dict[str, Any]:
    """校验一次写回，返回要存的内容。任何一项不对都抛 Rejected，原来的记录不动。"""
    why = refusal(rec)
    if why:
        raise Rejected(why, 409)
    price = parse(raw)
    if price["site"] != rec["site"]:
        raise Rejected(f"这份报价的目标是{SITES[rec['site']].name}，写回的是{SITES[price['site']].name}的价格")
    if "smt" in price["covers"] and not any(p.get("assemble") for p in rec["view"]["parts"]):
        raise Rejected("这份报价不贴装，covers 里不应该有 smt")
    at = _time(price["read_at"]).timestamp()
    if at > now + _CLOCK_SKEW:
        raise Rejected("read_at 在未来，请写实际读取页面的时间")
    if at < rec["created"] - 60:
        raise Rejected("read_at 早于这份报价，不是用这些制造文件读到的价格")
    return {"price": price, "written_at": int(now)}


def restore(stored: Any) -> Dict[str, Any]:
    """读回存下的内容 → {"price": …或 None, "reason": …}。坏了就当没有价格，不猜。"""
    if stored is None:
        return {"price": None, "reason": NOT_READ}
    try:
        if stored.get("reason"):
            return {"price": None, "reason": "没有读到实时价：" + words(stored["reason"], "reason", 500)}
        return {"price": parse(stored["price"]), "reason": ""}
    except (Rejected, AttributeError, KeyError, TypeError):
        return {"price": None, "reason": "写回的实时价读不出来，请重新读取页面并写回"}


# ---- 给 hub 和核对页的样子 ----

def money(site: Site, amount: float) -> str:
    """至少两位小数；页面给了更多位时（元件单价）原样显示。"""
    text = f"{abs(amount):.6f}".rstrip("0")
    whole, _, part = text.partition(".")
    return f"{'-' if amount < 0 else ''}{site.symbol}{whole}.{part:0<2}"


def when(price: Dict[str, Any]) -> str:
    return _time(price["read_at"]).isoformat(sep=" ", timespec="minutes")


def origin(price: Dict[str, Any]) -> str:
    return f"{SITES[price['site']].name}{SOURCES[price['source']]}（{'国内站' if price['site'] == 'cn' else '国际站'}）"


def command(verb: str, qid: str, data_dir: Path, ttl_days: int) -> str:
    args = ["python3", str(ROOT / "price.py"), verb, qid, "--data-dir", str(data_dir.resolve())] + (["--quote-ttl-days", str(ttl_days)] if ttl_days != 7 else [])
    return " ".join(map(shlex.quote, args))


def compose(rec: Dict[str, Any], state: Dict[str, Any], show: str) -> Dict[str, Any]:
    """契约里的 `quote`。没有写回的价格时 total 为 null，不给任何金额；`show` 是给 agent 的起始命令。"""
    site, base = SITES[rec["site"]], rec["quote"]
    problems, expired = base["problems"], rec["status"] == "expired"
    price: Optional[Dict[str, Any]] = None if problems or expired else state["price"]
    warnings = [w for w in base["warnings"] if not _OLD_PRICE_WORDS.search(w)]
    out: Dict[str, Any] = {"total": None, "currency": site.currency, "lead_days": 0, "pay_label": "", "markdown": "", "problems": problems, "unavailable": [], "warnings": warnings,
                           "shipping": {"ddp": base["shipping"]["ddp"], "included": False}, "live": price}
    said = _price_warnings(rec, price, site) if price else []
    if price:
        out.update({"total": price["total"], "lead_days": price["lead_days"],
                    # hub 从 "Buy now · " 后面取显示的总价（order_view.rs total_of），币种符号因此跟着站点走
                    "pay_label": f"Buy now · {money(site, price['total'])}"})
        out["shipping"]["included"] = "shipping" in price["covers"]
        out["warnings"] = said + warnings
    elif not problems and not expired:
        # 不进 problems：板子没有问题。hub 看到 unavailable 就不给 Buy now，并把原文转告 agent
        out["unavailable"] = [state["reason"], f"制造文件已备好，不需要改板，也不需要重新报价。Codex 或 Claude Code 请按 {GUIDE} 用 browser-use 读取页面价格并写回，第一步运行：{show}"]
    out["markdown"] = _markdown(rec, out, said, "报价已过期，之前读到的价格不再使用" if expired else state["reason"], site)
    return out


def _price_warnings(rec: Dict[str, Any], price: Dict[str, Any], site: Site) -> List[str]:
    out = [f"价格由 agent 于 {when(price)} 从{origin(price)}读取，以付款页面为准"]
    want = ["pcb"] + (["smt", "components"] if any(p.get("assemble") for p in rec["view"]["parts"]) else []) + ["shipping"]
    missing = [COVERS[c] for c in want if c not in price["covers"]]
    if missing:
        out.append("总价不含" + "、".join(missing))
    listed = round(sum(x["amount"] for x in price["items"]), 2)
    if abs(listed - price["total"]) > 0.05:
        out.append(f"明细相加是 {money(site, listed)}，与页面总价 {money(site, price['total'])} 不一致，这里采用页面总价")
    return out


def _markdown(rec: Dict[str, Any], quote: Dict[str, Any], said: List[str], reason: str, site: Site) -> str:
    price, out = quote["live"], []
    if price:
        out = ["| 项目 | 页面金额 |", "|---|---:|"] + [f"| {_md(x['name'])} | {money(site, x['amount'])} |" for x in price["items"]]
        out += [f"| **合计（页面价）** | **{money(site, price['total'])}** |", ""] + [f"- {_md(w)}" for w in said]
    elif not quote["problems"]:
        out = [f"**没有金额。** {_md(reason)}。", ""]
    for v in rec["view"]["parts"]:
        if v.get("bom"):
            n = {s: sum(r["status"] == s for r in v["bom"]) for s in (MATCHED, MISSING, SUSPECT)}
            out.append(f"- {_md(v['name'])} BOM：{n[MATCHED]} 行有 LCSC 编号，{n[MISSING]} 行缺失，{n[SUSPECT]} 行存疑")
    out += [f"- 需要解决：{_md(p)}" for p in quote["problems"]]
    out += ["", f"价格只采用{site.name}页面上的实时价，本机不估价。" + ("Buy now 打开本机的核对页；" if price else "") + f"提交订单和付款都由你在{site.name}（{site.host}）完成，这里不收款。"]
    return "\n".join(out)


def _md(s: str) -> str:
    """放进 markdown 表格或列表的一段外来文字：一行，竖线转义。"""
    return re.sub(r"[\x00-\x1f\x7f]+", " ", s).replace("|", "\\|")
