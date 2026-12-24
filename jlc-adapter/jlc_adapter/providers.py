"""下单渠道：估价、把零件包做成可下单的文件与报价。Stage 1 只有"打包并跳转"，任何实现都不得在使用者确认前提交或付款。"""
from __future__ import annotations

import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from . import bom as smt
from . import catalog, gerber, preflight, pricing
from .config import ConfigError, Settings, Site, SITES
from .eda import PartFiles


@dataclass
class Result:
    """报价：`quote` 是给 hub 的契约字段，`view` 是核对页的数据，`outputs` 是可下载文件。"""
    quote: Dict[str, Any]
    view: Dict[str, Any]
    outputs: Dict[str, bytes] = field(default_factory=dict)


class OrderProvider(ABC):
    key = ""

    def __init__(self, site: Site):
        self.site = site

    @abstractmethod
    def estimate(self, part: Any) -> Dict[str, Any]:
        """POST /v1/estimate 里一个零件的回答（name、kind、from、problems、warnings、lead_days）。"""

    @abstractmethod
    def quote(self, manifest: Dict[str, Any], parts: List[PartFiles]) -> Result:
        """完整报价。在后台线程里调用，抛异常即 failed。"""


class PackageAndJumpProvider(OrderProvider):
    """打包成嘉立创格式 + 规则表参考价 + 本地核对页 + 跳转链接。不联网。"""

    key = "package"

    def __init__(self, site: Site, prices: Dict[str, Any], rotations: smt.RotationTable):
        super().__init__(site)
        self.prices, self.rotations = prices, rotations
        self.disclaimer = pricing.DISCLAIMER.format(site=site.name)

    # ---- 估价（裸板，不含文件） ----

    def estimate(self, part: Any) -> Dict[str, Any]:
        part = part if isinstance(part, dict) else {}
        name, kind = part.get("name"), part.get("kind")
        name, kind = name if isinstance(name, str) else "", kind if isinstance(kind, str) else ""
        # hub 按前 64 个字符比对 name（fab.rs row），长名字必须同样截断
        out: Dict[str, Any] = {"name": name[:64], "kind": kind, "from": None, "lead_days": 0, "problems": [], "warnings": []}
        options = part.get("options") if isinstance(part.get("options"), dict) else {}
        qty = catalog.integer(part.get("qty") if part.get("qty") is not None else 1)
        if kind not in catalog.OPTIONS:
            out["problems"] = [f"未知或缺少 kind：{kind[:40]}"]
        elif catalog.unknown_options(kind, options):
            out["problems"] = [f"unknown option for {kind}: {k}" for k in catalog.unknown_options(kind, options)]
        elif qty is None or qty < 1:
            out["problems"] = ["qty 必须是正整数"]
        else:
            p = pricing.board(self.prices, kind, options, qty, _size(part.get("features")), _feature(part.get("features"), "min_drill_mm"))
            if p.problems:
                out["problems"] = p.problems
            else:
                out.update({"from": p.total, "lead_days": p.lead_days, "warnings": [self.disclaimer] + p.warnings})
        return out

    # ---- 报价 ----

    def quote(self, manifest: Dict[str, Any], parts: List[PartFiles]) -> Result:
        lines: List[Tuple[str, float]] = []
        problems: List[str] = []
        warnings = [self.disclaimer + "；未含元件费、运费和税费"]
        outputs: Dict[str, bytes] = {}
        views, lead, stems = [], 0, set()  # type: List[Dict[str, Any]], int, set
        for i, x in enumerate(parts):
            if not x.is_board:
                warnings.append(f"{x.name}：{catalog.KIND_WORDS.get(x.kind, x.kind)}没有计价，请用原始文件在嘉立创 3D 打印 / CNC 页面单独下单")
                views.append({"name": x.name, "qty": x.qty, "params": catalog.describe(x.kind, x.options), "board": False})
                continue
            stem = re.sub(r"[^A-Za-z0-9]+", "-", x.name).strip("-")[:40] or "board"
            while stem.lower() in stems:
                stem = f"{stem}-{i + 1}"
            stems.add(stem.lower())
            v = self._board(x, stem, outputs)
            views.append(v)
            lines += [(f"{x.name} · {label}", amount) for label, amount in v["lines"]]
            problems += [f"{x.name}：{p}" for p in v["problems"]]
            warnings += [f"{x.name}：{w}" for w in v["warnings"]]
            lead = max(lead, v["lead_days"])
        if not any(v["board"] for v in views):
            problems.append("这份订单里没有电路板；3D 打印、CNC 与钣金件暂不支持，请用原始文件在嘉立创对应页面下单")
        warnings += self._ship(manifest)
        total = round(sum(a for _, a in lines), 2)
        domestic = self.site.key == "cn" and str(manifest.get("ship_to", "")).strip().lower() in ("cn", "china", "中国")
        quote = {
            "total": total,
            "currency": self.site.currency,
            "lead_days": lead,
            # hub 从 "Buy now · " 后面取显示的总价（order_view.rs total_of），币种符号因此跟着站点走
            "pay_label": f"Buy now · {self.site.money(total)}",
            "markdown": self._markdown(lines, total, views, problems),
            "problems": problems,
            "unavailable": [],
            "warnings": warnings,
            # 国内站寄国内没有关税；其余情况参考价不含税
            "shipping": {"ddp": domestic, "included": False},
        }
        view = {"site": self.site.key, "title": _text(manifest.get("title")), "ship_to": _text(manifest.get("ship_to")), "ship_region": _text(manifest.get("ship_region")),
                "parts": views, "lines": lines, "disclaimer": self.disclaimer}
        return Result(quote, view, outputs)

    def _ship(self, manifest: Dict[str, Any]) -> List[str]:
        to = str(manifest.get("ship_to", "")).strip().lower()
        china = to in ("cn", "china", "中国")
        if self.site.key == "cn" and to and not china:
            return ["收货地不在中国大陆：国内站可能不能直接寄送，可改用 --site intl"]
        if self.site.key == "intl" and china:
            return ["收货地在中国大陆：通常应使用国内站，可改用 --site cn"]
        return []

    def _board(self, x: PartFiles, stem: str, outputs: Dict[str, bytes]) -> Dict[str, Any]:
        v: Dict[str, Any] = {"name": x.name, "stem": stem, "board": True, "qty": x.qty, "assemble": x.assemble, "params": catalog.describe(x.kind, x.options),
                             "layers": [], "excluded": [], "lines": [], "lead_days": 0, "problems": list(x.problems), "warnings": [], "downloads": [], "bom": None}
        problems, warnings = v["problems"], v["warnings"]
        size = _size(x.features)
        drill = _feature(x.features, "min_drill_mm")
        if x.gerbers:
            pk = gerber.package(x.gerbers, stem)
            problems += pk.problems
            warnings += pk.warnings
            v["layers"] = [(e.path, e.word, e.out) for e in pk.entries]
            v["excluded"] = pk.excluded
            self._compare(x, pk, size, problems, warnings)
            size, drill = pk.size or size, pk.min_drill or drill
            v["params"] += [("Gerber 实测", f"{pk.copper} 个线路层，{pk.holes} 个孔" + (f"，最小金属化孔 {pk.min_drill:g} mm" if pk.min_drill else ""))]
            outputs[f"{stem}-gerber.zip"] = pk.zip
            v["downloads"].append((f"{stem}-gerber.zip", "Gerber 包（PCB 下单用）"))
        if size:
            v["params"].append(("尺寸", f"{size[0]:g} × {size[1]:g} mm"))
        v["params"].append(("数量", str(x.qty)))
        price = pricing.board(self.prices, x.kind, x.options, x.qty, size, drill)
        problems += [p for p in price.problems if p not in problems]
        warnings += price.warnings
        v["lines"], v["lead_days"] = price.lines, price.lead_days
        if x.assemble:
            self._assembly(x, stem, v, outputs)
        return v

    @staticmethod
    def _compare(x: PartFiles, pk: gerber.Package, size: Optional[Tuple[float, float]], problems: List[str], warnings: List[str]) -> None:
        """manifest 说的与 Gerber 实际的不一致：层数不对会做错板，其余只提醒。"""
        want = catalog.layers_of(x.kind, x.options)
        if pk.copper and pk.copper != want:
            msg = f"manifest 写的是 {want} 层，Gerber 里有 {pk.copper} 个线路层"
            (warnings if {want, pk.copper} == {1, 2} else problems).append(msg)
        if size and pk.size and max(abs(a - b) for a, b in zip(sorted(size), sorted(pk.size))) > 1:
            warnings.append(f"fab.json 的尺寸 {size[0]:g}×{size[1]:g} mm 与板框实测 {pk.size[0]:g}×{pk.size[1]:g} mm 不一致，按实测算")
        thick = catalog.number(catalog.option(x.kind, x.options, "thickness_mm"))
        if thick and pk.thickness and abs(thick - pk.thickness) > 0.11:
            warnings.append(f"下单板厚 {thick:g} mm 与 KiCad 叠层的 {pk.thickness:g} mm 不一致")
        if x.options.get("panelized") is True and pk.excluded:
            warnings.append("这是拼板：如果 V-CUT 或邮票孔画在注释层，请核对它在 Gerber 包里")

    def _assembly(self, x: PartFiles, stem: str, v: Dict[str, Any], outputs: Dict[str, bytes]) -> None:
        problems, warnings = v["problems"], v["warnings"]
        if x.kind != "pcb":
            problems.append(f"{catalog.KIND_WORDS[x.kind]}不支持贴装，请把 assemble 设为 0")
            return
        if x.assemble > x.qty:
            problems.append(f"贴装数量 {x.assemble} 大于板子数量 {x.qty}")
        elif x.assemble < 2:
            warnings.append("贴装通常 2 块起")
        if x.bom is None or x.positions is None:
            problems.append("要贴装但缺少 " + " 和 ".join(n for n, f in (("bom.csv", x.bom), ("positions.csv", x.positions)) if f is None))
            return
        b, pos = smt.read_bom(x.bom), smt.read_positions(x.positions)
        problems += b.problems + pos.problems
        if b.problems or pos.problems:
            return
        bom_name, cpl_name = f"{stem}-bom.csv", f"{stem}-cpl.csv"
        outputs[bom_name] = smt.jlc_bom(b)
        outputs[cpl_name] = smt.jlc_cpl(pos, b, self.rotations)
        v["downloads"] += [(bom_name, "BOM（SMT 下单用）"), (cpl_name, "CPL 坐标（SMT 下单用）")]
        v["check"] = preflight.check(bom_name, outputs[bom_name], cpl_name, outputs[cpl_name])
        # 只提醒，不进 problems：那会让 hub 收起 Buy now，而核对结果要由人判断
        if v["check"]["status"] == preflight.ERRORS:
            warnings.append(f"BOM / CPL 离线核对发现 {v['check']['error_count']} 个错误，详情见核对页")
        elif v["check"]["status"] == preflight.FAILED:
            warnings.append("BOM / CPL 离线核对没有完成，详情见核对页")
        v["bom"] = [{"refs": r.refs, "value": r.value, "footprint": r.footprint, "mpn": r.mpn, "lcsc": r.lcsc, "status": r.status, "reasons": r.reasons} for r in b.rows]
        v["corrections"] = pos.corrections
        warnings += smt.cross_check(b, pos)
        missing, suspect = b.count(smt.MISSING), b.count(smt.SUSPECT)
        if missing or suspect:
            warnings.append(f"BOM 有 {missing} 行缺 LCSC 编号、{suspect} 行存疑，需要在{self.site.name}页面手工选料")
        live = b.by_ref()
        placed = [p for p in pos.rows if p.ref in live]
        price = pricing.assembly(self.prices, x.assemble, sum(r.status != smt.DNP for r in b.rows), len(placed), len({p.side for p in placed}))
        v["lines"] = v["lines"] + price.lines
        v["lead_days"] += price.lead_days

    def _markdown(self, lines: List[Tuple[str, float]], total: float, views: List[Dict[str, Any]], problems: List[str]) -> str:
        out = ["| 项目 | 参考金额 |", "|---|---:|"] + [f"| {_md(label)} | {self.site.money(a)} |" for label, a in lines]
        out += [f"| **合计（参考）** | **{self.site.money(total)}** |", ""]
        for v in views:
            if v.get("bom"):
                n = {s: sum(r["status"] == s for r in v["bom"]) for s in (smt.MATCHED, smt.MISSING, smt.SUSPECT)}
                out.append(f"- {_md(v['name'])} BOM：{n[smt.MATCHED]} 行有 LCSC 编号，{n[smt.MISSING]} 行缺失，{n[smt.SUSPECT]} 行存疑")
        out += [f"- 需要解决：{_md(p)}" for p in problems]
        out += ["", f"{self.disclaimer}（{self.site.host}）；未含元件费、运费和税费。Buy now 打开本机的核对页，下载文件后由你自己在{self.site.name}下单付款；这里不收款，也不会自动提交订单。"]
        return "\n".join(out)


class JlcOpenApiProvider(OrderProvider):
    """预留：嘉立创开放平台 / JLCPCB API（需要申请权限）。接入要点见 README「下单渠道」。"""

    key = "openapi"

    def estimate(self, part: Any) -> Dict[str, Any]:
        raise NotImplementedError

    def quote(self, manifest: Dict[str, Any], parts: List[PartFiles]) -> Result:
        raise NotImplementedError


def make(s: Settings) -> OrderProvider:
    if s.provider == PackageAndJumpProvider.key:
        site = SITES[s.site]
        return PackageAndJumpProvider(site, pricing.load(s.pricing, site), smt.RotationTable.load(s.rotations))
    if s.provider == JlcOpenApiProvider.key:
        raise ConfigError("开放平台渠道（openapi）还没有实现，请用 --provider package")
    raise ConfigError(f"未知的下单渠道 {s.provider}（可选：package）")


def _feature(features: Any, key: str) -> Optional[float]:
    v = catalog.number(features.get(key)) if isinstance(features, dict) else None
    return v if v and v > 0 else None


def _size(features: Any) -> Optional[Tuple[float, float]]:
    w, h = _feature(features, "width_mm"), _feature(features, "height_mm")
    return (w, h) if w and h else None


def _text(v: Any) -> str:
    return v[:200] if isinstance(v, str) else ""


def _md(s: str) -> str:
    """放进 markdown 表格或列表的一段外来文字：一行，竖线转义。"""
    return re.sub(r"[\x00-\x1f\x7f]+", " ", s).replace("|", "\\|")
