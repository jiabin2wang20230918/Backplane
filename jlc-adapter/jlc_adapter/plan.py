"""填单计划：从一份已经生成的报价，算出要上传的文件、能替使用者填的参数、必须由使用者决定的参数。只读本地文件，不联网。

参数的几种状态：
  fill      订单明确写了，或从 Gerber 量出来的，页面上也有一模一样的选项 → 自动填
  manual    值已知，但页面上没有完全对应的选项 → 使用者选
  default   订单没写，只是估价时按默认值算的 → 不填，使用者决定
  conflict  两处来源对不上 → 不填，使用者先查清
  unknown   订单里根本没有这项信息 → 不填，使用者决定
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import catalog, eda, gerber, preflight
from .bom import MISSING, SUSPECT
from .config import SITES
from .forms import FORBIDDEN, FORMS, Form
from .manifest import Rejected, parse_manifest

FILL, MANUAL, DEFAULT, CONFLICT, UNKNOWN = "fill", "manual", "default", "conflict", "unknown"
AUTOMATIC = ("open", "upload", "choose", "type", "size")  # 执行器自己会做的动作；其余是 human（等人）和 stop（到此为止）
NEVER = ["提交 PCB 或 SMT 订单", "加入购物车、结算或付款", "点“下一步 / NEXT”和解析、匹配 BOM 的按钮", "生产稿放行、DFM 最终提交", "取消或删除订单、替料", "登录、验证码和支付验证"]
_LABELS = {"kind": "板材", "layers": "层数", "size": "尺寸", "qty": "板子数量", "assembled": "是否贴片", "assemble": "贴片数量", "side": "贴装面", **{k: v for k, v in catalog.OPTION_WORDS.items() if k != "layers"}}


class PlanError(Exception):
    """做不出计划：文件缺失、被改过，或报价还没做好。"""


def build(rec: Dict[str, Any], folder: Path, site: str = "") -> Dict[str, Any]:
    """`rec` 是报价记录，`folder` 是它的目录（含 source.zip 与 out/）。`site` 可换成另一个站点。"""
    if rec["status"] not in ("ready", "expired") or not rec.get("view"):
        raise PlanError(f"报价还不能用（状态 {rec['status']}）" + (f"：{rec['error']}" if rec.get("error") else ""))
    key = site or rec["site"]
    if key not in FORMS:
        raise PlanError(f"未知站点 {key}（可选：{', '.join(FORMS)}）")
    raw, parts = _source(folder)
    views = rec["view"]["parts"]
    if len(views) != len(parts):
        raise PlanError("报价记录与原始文件的零件数不一致，请重新报价")
    boards = [_board(FORMS[key], raw["parts"][i], x, views[i], rec, folder) for i, x in enumerate(parts) if x.is_board]
    if not boards:
        raise PlanError("这份报价里没有电路板，没有可以填的下单表单")
    blockers = list(rec["quote"]["problems"])
    if rec["status"] == "expired":
        blockers.append("报价已过期，请在 Backplane 里重新报价")
    if (rec["order"] or {}).get("status") in ("placed", "shipped", "delivered"):
        blockers.append("这份报价已经标记为下单，再填一遍可能重复下单")
    out = {"plan": 1, "quote": rec["id"], "title": rec["view"]["title"], "site": key, "site_name": SITES[key].name, "site_host": SITES[key].host, "boards": boards,
           "skipped": [v["name"] for v in views if not v["board"]], "notes": rec["notes"], "blockers": blockers, "never": NEVER,
           "remarks": ([f"报价是按{SITES[rec['site']].name}做的，这里换成了{SITES[key].name}；估价和交期不适用"] if key != rec["site"] else [])}
    validate(out)
    return out


def _source(folder: Path) -> Tuple[Dict[str, Any], List[eda.PartFiles]]:
    path = folder / "source.zip"
    try:
        files = gerber.expand_zip(path.read_bytes(), limited=False)
        text = files.pop("manifest.json")
        manifest = parse_manifest(text)
        return json.loads(text.decode("utf-8-sig")), eda.SOURCES[manifest.get("eda", "kicad")].collect(manifest, files)
    except FileNotFoundError:
        raise PlanError(f"缺少收到的原始文件：{path}") from None
    except (OSError, ValueError, KeyError, Rejected) as e:
        raise PlanError(f"读不了原始文件 {path}：{e}") from None


def _files(view: Dict[str, Any], rec: Dict[str, Any], folder: Path, assembled: bool) -> List[Dict[str, Any]]:
    """要上传的文件。缺一个就停，不出半份计划。"""
    stem = view["stem"]
    want = [("gerber", f"{stem}-gerber.zip")] + ([("bom", f"{stem}-bom.csv"), ("cpl", f"{stem}-cpl.csv")] if assembled else [])
    out = []
    for role, name in want:
        path = (folder / "out" / name).resolve()
        if name not in rec["outputs"]:
            raise PlanError(f"{view['name']}：这份报价没有生成 {name}" + ("：" + "；".join(view["problems"]) if view["problems"] else ""))
        try:
            data = path.read_bytes()
        except OSError as e:
            raise PlanError(f"{view['name']}：要上传的文件不见了或读不了：{path}（{e.strerror}）。请重新报价") from None
        digest = hashlib.sha256(data).hexdigest()
        if rec.get("sha256", {}).get(name, digest) != digest:  # 旧版本留下的报价没有记录摘要
            raise PlanError(f"{view['name']}：{path} 与生成时不一样，可能被改过。请重新报价")
        out.append({"role": role, "name": name, "path": str(path), "size": len(data), "sha256": digest})
    return out


def _board(form: Form, raw: Dict[str, Any], x: eda.PartFiles, view: Dict[str, Any], rec: Dict[str, Any], folder: Path) -> Dict[str, Any]:
    files = _files(view, rec, folder, bool(x.assemble))
    pk = gerber.package(x.gerbers, view["stem"])
    given = {k: v for k, v in (raw.get("options") or {}).items() if v is not None}
    fields: List[Dict[str, Any]] = []

    def add(key: str, value: Any, status: str, source: str, why: str = "", label: str = "", option: str = "", shown: str = "", to: Optional[List[Dict[str, Any]]] = None) -> None:
        (fields if to is None else to).append({"key": key, "name": _LABELS.get(key, key), "value": value, "shown": shown or _shown(key, value), "status": status, "source": source, "why": why,
                       "site_label": label or form.fields.get(key, ("", {}))[0], "site_option": option})

    def known(key: str, value: Any, source: str) -> None:
        label, options = form.fields[key]
        option = str(value) if key == "qty" else options.get(value, "")
        add(key, value, FILL if option else MANUAL, source, "" if option else "页面上没有完全对应的选项，请你自己选", label, option)

    known("kind", x.kind, "订单")
    if "layers" in catalog.OPTIONS[x.kind]:
        layers = catalog.integer(given["layers"]) if "layers" in given else None
        if layers is None and pk.copper:
            known("layers", pk.copper, "Gerber 实测")
        elif layers is None:
            add("layers", catalog.layers_of(x.kind, {}), DEFAULT, "估价默认值", "订单没写，Gerber 里也数不出线路层")
        elif pk.copper and pk.copper != layers:
            add("layers", layers, CONFLICT, "订单", f"订单写 {layers} 层，Gerber 里有 {pk.copper} 个线路层")
        else:
            known("layers", layers, "订单，与 Gerber 一致" if pk.copper else "订单")
    size = _size(form, x, pk, add)

    panel = given.get("panelized") is True
    if "qty" not in raw:
        add("qty", x.qty, DEFAULT, "默认值", "订单没写数量")
    elif panel:
        add("qty", x.qty, UNKNOWN, "订单", f"订单写 {x.qty}，但这是拼板：说不清是拼板数还是小板数")
    else:
        known("qty", x.qty, "订单")

    bad = catalog.bad_values(x.kind, given)
    for k, allowed in catalog.OPTIONS[x.kind].items():
        if k == "layers":
            continue
        v = given.get(k)
        if v is None:
            if isinstance(allowed, list):
                hint = f"；KiCad 叠层写的是 {pk.thickness:g} mm，仅供参考" if k == "thickness_mm" and pk.thickness else ""
                add(k, allowed[0], DEFAULT, "估价默认值", "订单没写，这只是估价用的默认值" + hint)
            else:
                add(k, None, UNKNOWN, "", "订单没有说明")
        elif any(f"（{k}）" in b for b in bad):
            add(k, v, CONFLICT, "订单", next(b for b in bad if f"（{k}）" in b))
        elif k == "thickness_mm" and pk.thickness and abs(catalog.number(v) - pk.thickness) > 0.11:  # type: ignore[operator]
            add(k, v, CONFLICT, "订单", f"订单写 {catalog.number(v):g} mm，KiCad 叠层是 {pk.thickness:g} mm")
        elif k in form.fields:
            known(k, catalog.number(v) if isinstance(allowed, list) and not isinstance(allowed[0], str) else v, "订单")
        else:
            add(k, v, MANUAL, "订单", "这种板材的表单还没有做对应，请你自己选")

    ask = list(form.ask) + (list(form.ask_multilayer) if (pk.copper or catalog.layers_of(x.kind, given)) > 2 else [])
    for label, why in ask:
        if label not in [f["site_label"] for f in fields]:
            measured = f"；Gerber 里最小的金属化孔是 {pk.min_drill:g} mm" if pk.min_drill and "外径" in why else ""
            add("site:" + label, None, UNKNOWN, "", why + measured, label)

    if raw.get("assemble") is None:
        add("assembled", False, DEFAULT, "默认值", "订单没写要不要贴片")
    elif form.fields["assembled"][1]:
        known("assembled", bool(x.assemble), "订单")
    elif x.assemble:
        add("assembled", True, MANUAL, "订单", "这是一个开关，要先上传 Gerber；由你自己打开")
    smt: List[Dict[str, Any]] = []
    if x.assemble:
        add("assemble", x.assemble, FILL, "订单", "", form.smt_labels[0], str(x.assemble), to=smt)
        side = _side(files)
        if side:
            add("side", side, FILL, "CPL 坐标文件", "", form.smt_labels[1], form.sides[side], to=smt)
        else:
            add("side", None, UNKNOWN, "CPL 坐标文件", "坐标文件里没有 BOM 列出的器件，判断不了贴哪一面", form.smt_labels[1], to=smt)
        for label, why in form.ask_smt:
            add("site:" + label, None, UNKNOWN, "", why, label, to=smt)

    if x.kind != "pcb":
        for y in fields:
            if y["status"] == FILL:
                y.update(status=MANUAL, why="这种板材的表单还没有做自动填写，请你自己选")
    b = {"name": x.name, "kind": x.kind, "qty": x.qty, "assemble": x.assemble, "files": files, "fields": fields, "smt_fields": smt, "checks": _checks(view),
         "automatic": x.kind == "pcb", "runs": {}}
    if b["automatic"]:
        b["runs"] = _runs(form, b, size, rec["notes"])
    return b


def _size(form: Form, x: eda.PartFiles, pk: gerber.Package, add: Any) -> Optional[Tuple[float, float]]:
    w, h = (catalog.number(x.features.get(k)) for k in ("width_mm", "height_mm"))
    label = form.size_label
    if not pk.size:
        said = f"{w:g} × {h:g} mm" if w and h else None
        add("size", [w, h] if said else None, UNKNOWN, "订单" if said else "", "Gerber 里量不出板框", label, shown=said or "")
        return None
    shown = f"{pk.size[0]:g} × {pk.size[1]:g} mm"
    if w and h and max(abs(a - b) for a, b in zip(sorted((w, h)), sorted(pk.size))) > 1:
        add("size", list(pk.size), CONFLICT, "Gerber 实测", f"订单写 {w:g} × {h:g} mm，板框实测 {shown}", label, shown=shown)
        return None
    if x.options.get("panelized") is True:
        add("size", list(pk.size), UNKNOWN, "Gerber 实测", "这是拼板，要看页面问的是单片还是整拼的尺寸", label, shown=shown)
        return None
    add("size", list(pk.size), FILL, "Gerber 实测", "网站通常会自己识别；空着才填，对不上就停下来告诉你", label, shown=shown)
    return pk.size


def _side(files: List[Dict[str, Any]]) -> str:
    """按 CPL 里 BOM 也列出的位号判断贴哪一面；基准点之类不算。"""
    def rows(role: str) -> List[Dict[str, str]]:
        path = next(f["path"] for f in files if f["role"] == role)
        return list(csv.DictReader(io.StringIO(Path(path).read_text(encoding="utf-8-sig"))))
    refs = {r.strip() for row in rows("bom") for r in row["Designator"].split(",")}
    sides = {row["Layer"].strip().lower() for row in rows("cpl") if row["Designator"].strip() in refs}
    return "both" if sides == {"top", "bottom"} else sides.pop() if sides in ({"top"}, {"bottom"}) else ""


def _checks(view: Dict[str, Any]) -> List[str]:
    """贴片前要人工确认的事：离线核对的错误和警告、缺失或存疑的料号。"""
    c = view.get("check")
    out: List[str] = []
    if c:
        if c["status"] == preflight.FAILED:
            out.append(f"BOM / CPL 没能核对：{c['reason']}")
        for word, k in (("错误", "error"), ("警告", "warning")):
            out += [f"{word}：{s}" for s in c[k + "s"]]
            if c[k + "_count"] > len(c[k + "s"]):
                out.append(f"另有 {c[k + '_count'] - len(c[k + 's'])} 条{word}没有列出")
    elif view.get("bom"):
        out.append("这份报价没有 BOM / CPL 离线核对结果，请重新报价或自己核对")
    for r in view.get("bom") or []:
        if r["status"] in (MISSING, SUSPECT):
            word = "缺 LCSC 编号" if r["status"] == MISSING else "料号存疑"
            out.append(f"{word}：{', '.join(r['refs'])}（{r['value']}）" + (f"：{'；'.join(r['reasons'])}" if r["reasons"] else ""))
    out += [w for w in view["warnings"] if "没有坐标" in w or "不在 BOM" in w]
    if view["assemble"]:
        out.append("每个有方向的器件都要在网站的贴片预览里核对；离线核对不检查旋转角度")
    return out


def _runs(form: Form, b: Dict[str, Any], size: Optional[Tuple[float, float]], notes: str) -> Dict[str, List[Dict[str, Any]]]:
    """按顺序的步骤。国内站贴片要等 PCB 订单审核通过，所以分成两次运行；国际站在同一张单里。"""
    f = {x["role"]: x for x in b["files"]}
    human = lambda text: {"do": "human", "text": text}  # noqa: E731

    def choose(fields: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        return [{"do": "choose", "key": x["key"], "label": x["site_label"], "option": x["site_option"]} for x in fields if x["status"] == FILL and x["key"] != "size"]

    def upload(role: str) -> Dict[str, Any]:
        return {"do": "upload", "role": role, "path": f[role]["path"], "name": f[role]["name"], "sha256": f[role]["sha256"]}

    order = {"kind": 0, "layers": 1, "size": 2, "qty": 3, "assembled": 9}  # 国内站要先有尺寸才能选数量，先有数量才能选贴片
    steps = choose(sorted(b["fields"], key=lambda x: order.get(x["key"], 5)))
    if size:
        at = sum(order.get(s["key"], 5) < order["size"] for s in steps)
        steps.insert(at, {"do": "size", "label": form.size_label, "mm": list(size)})
    cn = bool(form.smt_url)
    if notes and cn:
        steps.append({"do": "type", "label": "PCB订单备注", "text": notes})
    first = [{"do": "open", "url": form.pcb_url}, human("在浏览器里登录，确认是要下单的账号；看一眼有没有同一块板的未完成订单或草稿，有就先处理，不要在旧单上改。页面弹出的公告和新手引导请先关掉"), upload("gerber")] + steps
    if not b["assemble"]:
        return {"pcb": first + [{"do": "stop", "text": "核对全部参数，补上由你决定的项，然后由你提交和付款"}]}
    if cn:
        return {"pcb": first + [{"do": "stop", "text": "核对全部参数，补上由你决定的项，然后由你提交 PCB 订单。订单审核通过后，再用 --stage smt 上传 BOM 和 CPL"}],
                "smt": [{"do": "open", "url": form.smt_url}, human("登录后选中这块板对应的 PCB 订单（核对订单号、文件名和数量，看它有没有已经建好的 SMT 单），再点“上传BOM和坐标”"),
                        upload("bom"), upload("cpl")] + choose(b["smt_fields"]) + [{"do": "stop", "text": "核对文件和参数，补上由你决定的项。后面的 BOM 匹配、料号和方向核对、提交和付款都由你操作"}]}
    return {"pcb": first + [human("核对 PCB 参数，补上由你决定的项；然后自己打开 PCB Assembly 开关")] + choose(b["smt_fields"])
            + [human("核对贴片参数并选好由你决定的项；然后自己点 NEXT，走到上传 BOM 和 CPL 的页面"), upload("bom"), upload("cpl"),
               {"do": "stop", "text": "核对两个文件都放对了位置。后面的 BOM 匹配、料号和方向核对、加入购物车和付款都由你操作"}]}


def validate(plan: Dict[str, Any]) -> None:
    """自动步骤只能是已知的几种，而且不碰提交、付款一类的文字。执行前会再查一次。"""
    for b in plan["boards"]:
        for steps in b["runs"].values():
            if not steps or steps[-1]["do"] != "stop":
                raise PlanError("计划没有以“停下来交给使用者”结尾")
            for s in steps:
                if s["do"] not in AUTOMATIC + ("human", "stop"):
                    raise PlanError(f"计划里有不认识的动作：{s['do']}")
                if s["do"] == "choose" and (FORBIDDEN.search(s["label"]) or FORBIDDEN.search(s["option"])):
                    raise PlanError(f"计划想操作不允许自动点的内容：{s['label']} / {s['option']}")


def _shown(key: str, v: Any) -> str:
    if v is None:
        return "—"
    if isinstance(v, bool):
        return "是" if v else "否"
    if key == "kind":
        return catalog.KIND_WORDS.get(v, str(v))
    if key == "side":
        return {"top": "只贴顶层", "bottom": "只贴底层", "both": "双面"}[v]
    words = {"finish": catalog.FINISH_WORDS, "color": catalog.COLOR_WORDS, "coverlay": catalog.COLOR_WORDS}.get(key, {})
    return words.get(v, f"{v:g}" if isinstance(v, float) else str(v)) if not isinstance(v, (list, dict)) else str(v)


STATUS_WORDS = {MANUAL: "已知，要你选", DEFAULT: "默认值，没有填", CONFLICT: "有冲突，没有填", UNKNOWN: "未知，没有填"}


def text(plan: Dict[str, Any]) -> str:
    """给终端看的计划。"""
    out = [f"填单计划 · {plan['site_name']}（{plan['site_host']}） · 报价 {plan['quote']}" + (f" · {plan['title']}" if plan["title"] else "")]
    out += [f"  ! {r}" for r in plan["remarks"]]
    if plan["blockers"]:
        out += ["", "不能开始上传，先解决："] + [f"  - {b}" for b in plan["blockers"]]
    for b in plan["boards"]:
        out += ["", f"== {b['name']}：{b['qty']} 块，" + (f"其中 {b['assemble']} 块贴片" if b["assemble"] else "不贴片"), "", "要上传的文件："]
        for f in b["files"]:
            out += [f"  {f['role']:<6} {f['path']}", f"         sha256 {f['sha256']}  {f['size']} 字节"]
        for title, fields in (("PCB", b["fields"]), ("贴片", b["smt_fields"])):
            fill = [x for x in fields if x["status"] == FILL]
            rest = [x for x in fields if x["status"] != FILL]
            if fill:
                out += ["", f"{title}：会替你填"] + [f"  {x['name']}：{x['shown']}  → {x['site_label']}" + (f" = {x['site_option']}" if x["site_option"] else "") + f"（{x['source']}）" for x in fill]
            if rest:
                out += ["", f"{title}：不会填，要你决定"]
                for x in rest:
                    name = x["site_label"] if x["key"].startswith("site:") else x["name"]
                    out.append(f"  [{STATUS_WORDS[x['status']]}] {name}" + ("" if x["value"] is None else f"：{x['shown']}") + (f" — {x['why']}" if x["why"] else ""))
        if b["checks"]:
            out += ["", "贴片前要人工确认："] + [f"  - {c}" for c in b["checks"]]
        if not b["automatic"]:
            out += ["", "这种板材的表单还没有做自动填写，请照上面的内容自己填。"]
        for stage, steps in b["runs"].items():
            out += ["", f"步骤（--stage {stage}）："] + [f"  {i}. {describe(s)}" for i, s in enumerate(steps, 1)]
    if plan["skipped"]:
        out += ["", f"不在计划里的零件（不是电路板）：{'、'.join(plan['skipped'])}"]
    out += ["", "制造备注：" + (plan["notes"].replace("\n", "\n  ") if plan["notes"] else "（无）")]
    if plan["notes"]:
        out.append("  国内站会填进“PCB订单备注”；JLCPCB 和 SMT 页面请自己粘贴。")
    out += ["", "从不自动做：" + "；".join(plan["never"]) + "。"]
    return "\n".join(out)


def describe(s: Dict[str, Any]) -> str:
    return {"open": lambda: f"打开 {s['url']}", "upload": lambda: f"上传 {s['role'].upper()}：{s['name']}", "choose": lambda: f"{s['label']} 选 {s['option']}",
            "type": lambda: f"填写 {s['label']}", "size": lambda: f"核对 {s['label']}：{s['mm'][0]:g} × {s['mm'][1]:g} mm，空着才填",
            "human": lambda: f"【停下，等你】{s['text']}", "stop": lambda: f"【停在这里】{s['text']}"}[s["do"]]()
