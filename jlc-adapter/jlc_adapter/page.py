"""本地核对确认页。所有外来文字都过 `e()` 转义；没有脚本，CSP 只放行本页样式与同源表单。"""
from __future__ import annotations

import html
from typing import Any, Dict, List, Sequence, Tuple
from urllib.parse import quote

from . import preflight
from .bom import DNP, MATCHED, MISSING, SUSPECT
from .config import SITES, Site

STATUS_WORDS = {MATCHED: "已有编号", MISSING: "缺失", SUSPECT: "存疑", DNP: "不贴"}
ORDER_WORDS = {"placed": "已在嘉立创下单，生产中", "shipped": "已发货", "delivered": "已收货"}

CSS = """
:root{color-scheme:light dark;--bg:#fff;--fg:#1b1f24;--dim:#59636e;--line:#d1d9e0;--panel:#f6f8fa;--accent:#0b5bd3;--ok:#1a7f37;--warn:#8a5a00;--bad:#c62828}
@media(prefers-color-scheme:dark){:root{--bg:#0f1216;--fg:#e6eaef;--dim:#97a1ac;--line:#333b44;--panel:#181d23;--accent:#6aa9ff;--ok:#56c271;--warn:#e0a93b;--bad:#ff7b72}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.6 system-ui,-apple-system,"PingFang SC","Microsoft YaHei",sans-serif}
main{max-width:1000px;margin:0 auto;padding:28px 20px 60px}h1{font-size:22px;margin:0}h2{font-size:17px;margin:34px 0 10px}h3{font-size:15px;margin:22px 0 8px}
p{margin:8px 0}.dim{color:var(--dim)}.bad{color:var(--bad)}.warn{color:var(--warn)}.ok{color:var(--ok)}
.box{border:1px solid var(--line);border-left-width:4px;padding:10px 14px;margin:12px 0;background:var(--panel)}.box.bad{border-left-color:var(--bad)}.box.warn{border-left-color:var(--warn)}.box.ok{border-left-color:var(--ok)}
.box li{color:var(--fg)}ul{margin:6px 0;padding-left:20px}
.scroll{overflow-x:auto}table{border-collapse:collapse;width:100%;font-size:14px}th,td{text-align:left;padding:6px 10px;border-bottom:1px solid var(--line);vertical-align:top;overflow-wrap:anywhere}
th{color:var(--dim);font-weight:500;white-space:nowrap}td.num,th.num{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}tr.sum td{font-weight:600}
code,.mono{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:13px}.tag{white-space:nowrap;font-weight:600}
.row{display:flex;flex-wrap:wrap;gap:10px;align-items:center;margin:12px 0}form{display:inline-flex;gap:8px;margin:0}
.btn{display:inline-block;padding:8px 14px;border:1px solid var(--line);background:var(--panel);color:var(--fg);font:inherit;text-decoration:none;cursor:pointer}
.btn.main{background:var(--accent);border-color:var(--accent);color:var(--bg)}.btn:focus-visible,input:focus-visible,summary:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
input[type=text]{font:inherit;padding:7px 10px;border:1px solid var(--line);background:var(--bg);color:var(--fg)}pre{white-space:pre-wrap;overflow-wrap:anywhere;margin:6px 0;font:inherit}
"""


def e(v: Any) -> str:
    return html.escape(str(v), quote=True)


def _table(head: Sequence[str], rows: Sequence[Sequence[str]], num: int = -1) -> str:
    """单元格是已经转义好的 HTML；`num` 是右对齐的列。"""
    c = lambda i: ' class="num"' if i == num else ""  # noqa: E731
    h = "".join(f"<th{c(i)}>{e(t)}</th>" for i, t in enumerate(head))
    return f'<div class="scroll"><table><thead><tr>{h}</tr></thead><tbody>' + "".join("<tr>" + "".join(f"<td{c(i)}>{x}</td>" for i, x in enumerate(r)) + "</tr>" for r in rows) + "</tbody></table></div>"


def _box(tone: str, title: str, items: List[str]) -> str:
    return f'<div class="box {tone}"><strong>{e(title)}</strong><ul>' + "".join(f"<li>{e(i)}</li>" for i in items) + "</ul></div>" if items else ""


def document(title: str, body: str, nonce: str, refresh: bool = False) -> str:
    again = '<meta http-equiv="refresh" content="3">' if refresh else ""
    return (f'<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">{again}'
            f'<title>{e(title)}</title><style nonce="{e(nonce)}">{CSS}</style></head><body><main>{body}</main></body></html>')


def message(title: str, text: str, nonce: str) -> str:
    return document(title, f"<h1>{e(title)}</h1><p>{e(text)}</p>", nonce)


def render(rec: Dict[str, Any], token: str, nonce: str) -> str:
    site, status = SITES[rec["site"]], rec["status"]
    if status in ("received", "analysing"):
        return document("正在整理文件", "<h1>正在整理文件</h1><p>正在转换成嘉立创格式并估价，页面会自动刷新。</p>", nonce, refresh=True)
    if status == "failed":
        return message("报价没有做成", rec["error"], nonce)
    q, v, base = rec["quote"], rec["view"], f"/q/{quote(rec['id'])}"
    t = f"?t={quote(token)}"
    order = (rec["order"] or {}).get("status", "")
    order = "" if order == "cancelled" else order

    def form(action: str, label: str, main: bool = False, extra: str = "") -> str:
        return (f'<form method="post" action="{e(base)}"><input type="hidden" name="t" value="{e(token)}"><input type="hidden" name="action" value="{e(action)}">{extra}'
                f'<button class="btn{" main" if main else ""}">{e(label)}</button></form>')

    ship = " ".join(x for x in (v["ship_to"], f"({v['ship_region']})" if v["ship_region"] else "") if x) or "未填写"
    out = [f"<h1>{e(v['title'] or '下单核对')}</h1>",
           f'<p>目标站点：<strong>{e(site.name)}</strong>（{e(site.host)}，{e(site.currency)}） · 收货地：{e(ship)} · 报价编号 <code>{e(rec["id"])}</code></p>',
           f'<p class="dim">{e(v["disclaimer"])}。这个页面只在你的电脑上运行：不收款，也不会替你提交订单。</p>']
    if status == "expired":
        out.append(_box("bad", "报价已过期", ["请在 Backplane 里重新报价；文件仍可下载。"]))
    if order:
        track = (rec["order"] or {}).get("tracking", "")
        out.append(_box("ok", ORDER_WORDS[order], [f"运单号：{track}"] if track else ["Backplane 会在下次查询时显示这个状态。"]))
    out.append(_box("bad", "需要先解决", q["problems"]))
    out.append(_box("warn", "请留意", q["warnings"]))

    out.append("<h2>费用估算</h2>")
    out.append(_table(["项目", f"参考金额（{site.currency}）"], [[e(label), e(site.money(a))] for label, a in v["lines"]] + [["<strong>合计（参考）</strong>", f"<strong>{e(site.money(q['total']))}</strong>"]], num=1))
    if q["lead_days"]:
        out.append(f'<p class="dim">参考交期约 {e(q["lead_days"])} 天，不含运输。</p>')
    for p in v["parts"]:
        out.append(_part(p, base, t))

    out.append("<h2>去下单</h2><ol>")
    out.append("<li>核对上面的参数和 BOM，下载转换好的文件。</li>")
    out.append(f"<li>在{e(site.name)}上传 Gerber 包，按参数表选工艺；要贴片的再上传 BOM 和 CPL，并在贴片预览里核对每个器件的方向。</li>")
    out.append("<li>由你自己在网站上付款，然后回到这里标记已下单。</li></ol>")
    out.append(_links(site, any(p.get("bom") for p in v["parts"])))
    if rec["notes"]:
        out.append(f'<h3>制造备注</h3><p class="dim">下单时请粘贴到{e(site.name)}的订单备注里，它不会自动带过去。</p><div class="box"><pre>{e(rec["notes"])}</pre></div>')
    out.append(_actions(rec, order, form))
    out.append(f'<p class="dim"><a href="{e(base)}/files/source.zip{e(t)}">下载收到的全部原始文件</a></p>')
    return document(f"{v['title'] or '下单核对'} · {site.name}", "".join(out), nonce)


def _links(site: Site, smt: bool) -> str:
    links = [(site.pcb_url, f"打开{site.name}下单页")] + ([(site.smt_url, "打开 SMT 下单页")] if smt and site.smt_url != site.pcb_url else [])
    return '<div class="row">' + "".join(f'<a class="btn{" main" if i == 0 else ""}" href="{e(u)}" target="_blank" rel="noopener noreferrer">{e(w)}</a>' for i, (u, w) in enumerate(links)) + "</div>"


def _actions(rec: Dict[str, Any], order: str, form: Any) -> str:
    if rec["status"] != "ready":
        return ""
    track = '<input type="text" name="tracking" maxlength="100" placeholder="运单号（可选）" aria-label="运单号">'
    if order == "delivered":
        return ""
    if order:
        return '<div class="row">' + (form("shipped", "标记已发货", True, track) if order == "placed" else "") + form("delivered", "标记已收货", order == "shipped") + form("cancelled", "撤销下单标记") + "</div>"
    if rec["confirmed_at"]:
        return '<p class="ok">已确认。制造备注已锁定。</p><div class="row">' + form("placed", f"我已在{SITES[rec['site']].name}完成下单", True) + form("unconfirm", "撤销确认") + "</div>"
    if rec["quote"]["problems"]:
        return '<p class="dim">解决上面的问题并重新报价后才能确认。</p>'
    return '<p class="dim">确认只是记录你核对过了，并锁定制造备注；不会提交任何订单。</p><div class="row">' + form("confirm", "我已核对，确认") + "</div>"


def _part(p: Dict[str, Any], base: str, t: str) -> str:
    out = [f"<h2>{e(p['name'])}</h2>"]
    out.append(_table(["参数", "值"], [[e(k), e(x)] for k, x in p["params"]] + ([["贴装", e(f"{p['assemble']} 块" if p["assemble"] else "不贴装")]] if p["board"] else [["数量", e(p["qty"])]])))
    if not p["board"]:
        return "".join(out)
    if p["downloads"]:
        out.append('<div class="row">' + "".join(f'<a class="btn" href="{e(base)}/files/{e(quote(name))}{e(t)}">下载 {e(label)}</a>' for name, label in p["downloads"]) + "</div>")
    if p["bom"]:
        out.append(_bom(p["bom"]))
        if p.get("check"):  # 旧版本留下的报价没有核对结果
            out.append(_check(p["check"]))
        if p["corrections"]:
            out.append(f"<details><summary>按修正表改了 {len(p['corrections'])} 个器件的角度</summary><ul>" + "".join(f"<li>{e(c)}</li>" for c in p["corrections"]) + "</ul></details>")
    if p["layers"]:
        out.append(f"<details><summary>Gerber 包里的 {len(p['layers'])} 个文件</summary>" + _table(["原文件", "层", "包内文件名"], [[f'<span class="mono">{e(a)}</span>', e(b), f'<span class="mono">{e(c)}</span>'] for a, b, c in p["layers"]]) + "</details>")
    if p["excluded"]:
        out.append(f"<details><summary>没有放进包的 {len(p['excluded'])} 个文件</summary>" + _table(["文件", "原因"], [[f'<span class="mono">{e(a)}</span>', e(b)] for a, b in p["excluded"]]) + "</details>")
    return "".join(out)


def _check(c: Dict[str, Any]) -> str:
    """check_bom_cpl.py 对生成的两个文件的核对结果（preflight.py）。"""
    def more(items: List[str], total: int) -> List[str]:
        return items + ([f"另有 {total - len(items)} 条没有列出"] if total > len(items) else [])

    out = ["<h3>BOM / CPL 离线核对</h3>"]
    if c["status"] == preflight.FAILED:
        out.append(_box("bad", "没能核对，请人工检查这两个文件", [c["reason"]]))
    else:
        tone = "bad" if c["error_count"] else "ok"
        out.append(f'<p><span class="{tone}">{e(c["error_count"])} 个错误</span> · <span class="{"warn" if c["warning_count"] else "dim"}">{e(c["warning_count"])} 个警告</span>'
                   + (f'<span class="dim">。{e(c["summary"])}</span>' if c["summary"] else "") + "</p>")
        out.append(_box("bad", "错误：上传前先排查", more(c["errors"], c["error_count"])))
        out.append(_box("warn", "警告：需要人工处理", more(c["warnings"], c["warning_count"])))
    out.append('<p class="dim">核对的是上面可下载的 BOM 和 CPL，只看格式和位号是否对应；不联网，不检查库存、封装、坐标位置和旋转角度，也发现不了两张表共同漏掉的器件。</p>')
    return "".join(out)


def _bom(rows: List[Dict[str, Any]]) -> str:
    n = {s: sum(r["status"] == s for r in rows) for s in STATUS_WORDS}
    tone = {MATCHED: "ok", MISSING: "bad", SUSPECT: "warn", DNP: "dim"}
    order: Tuple[str, ...] = (MISSING, SUSPECT, MATCHED, DNP)  # 要处理的排前面
    body = [[f'<span class="tag {tone[r["status"]]}">{e(STATUS_WORDS[r["status"]])}</span>', e(", ".join(r["refs"])), e(r["value"]), e(r["footprint"]), e(r["mpn"]),
             f'<span class="mono">{e(r["lcsc"] or "—")}</span>', e("；".join(r["reasons"]))] for r in sorted(rows, key=lambda r: order.index(r["status"]))]
    return ("<h3>BOM 与 LCSC 编号</h3>"
            f'<p><span class="ok">已有编号 {n[MATCHED]}</span> · <span class="bad">缺失 {n[MISSING]}</span> · <span class="warn">存疑 {n[SUSPECT]}</span>'
            '<span class="dim">。只检查编号格式与一致性，没有联网核实型号和库存。</span></p>'
            + _table(["状态", "位号", "Value", "封装", "MPN", "LCSC", "说明"], body))
