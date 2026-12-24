"""BOM 与坐标文件转换：Backplane 的 bom.csv / positions.csv → 嘉立创 SMT 的 BOM / CPL。

输入列（deploy/skills/backplane-buy/SKILL.md）：
  bom.csv        Designator, Quantity, Value, Footprint, MPN, Manufacturer, LCSC（LCSC 已知时才有）
  positions.csv  Designator, Mid X, Mid Y, Rotation, Layer
同时认 kicad-cli 的原始列名（Ref, Val, Package, PosX, PosY, Rot, Side；Reference、Qty…）。
"""
from __future__ import annotations

import csv
import io
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, NamedTuple, Optional, Tuple

from .config import ConfigError

MATCHED, MISSING, SUSPECT, DNP = "matched", "missing", "suspect", "dnp"
BOM_HEADER = ["Comment", "Designator", "Footprint", "LCSC Part #"]
CPL_HEADER = ["Designator", "Mid X", "Mid Y", "Layer", "Rotation"]

_COLUMNS = {
    "designator": ("designator", "designators", "reference", "references", "ref", "refs", "refdes"),
    "quantity": ("quantity", "qty", "quantityperpcb"),
    "value": ("value", "val", "comment"),
    "footprint": ("footprint", "package"),
    "mpn": ("mpn", "manufacturerpartnumber", "mfrpartnumber", "mfrpart", "mfrpn", "partnumber"),
    "manufacturer": ("manufacturer", "mfr"),
    "lcsc": ("lcsc", "lcscpart", "lcscpartnumber", "lcscpn", "lcscno", "jlcpcbpart", "jlcpcbpartnumber", "jlcpart", "supplierpart"),
    "dnp": ("dnp", "donotpopulate"),
    "x": ("midx", "posx", "x", "centerx"),
    "y": ("midy", "posy", "y", "centery"),
    "rotation": ("rotation", "rot", "angle"),
    "side": ("layer", "side"),
}
_UNITS = {"": 1.0, "mm": 1.0, "mil": 0.0254, "in": 25.4, "inch": 25.4}


@dataclass
class BomRow:
    refs: List[str]
    value: str
    footprint: str
    mpn: str
    manufacturer: str
    lcsc: str          # 校验过的 C 编号，没有或不合格为 ""
    status: str
    reasons: List[str] = field(default_factory=list)


@dataclass
class Bom:
    rows: List[BomRow] = field(default_factory=list)
    problems: List[str] = field(default_factory=list)

    def count(self, status: str) -> int:
        return sum(r.status == status for r in self.rows)

    def by_ref(self) -> Dict[str, BomRow]:
        return {ref: r for r in self.rows if r.status != DNP for ref in r.refs}


class Placement(NamedTuple):
    ref: str
    x: float
    y: float
    side: str       # Top | Bottom
    rotation: float
    footprint: str


@dataclass
class Placements:
    rows: List[Placement] = field(default_factory=list)
    problems: List[str] = field(default_factory=list)
    corrections: List[str] = field(default_factory=list)


def _table(data: bytes) -> List[Dict[str, str]]:
    """CSV 行，列名换成规范键；同一含义出现多列时取靠左的非空列。"""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        text = data.decode("utf-16", "replace")
    else:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("gb18030", "replace")
    head = text.lstrip().split("\n", 1)[0]
    delim = max(",;\t", key=head.count)
    try:
        rows = list(csv.reader(io.StringIO(text.lstrip(), newline=""), delimiter=delim))
    except csv.Error as e:
        raise ValueError(f"CSV 读不出来：{e}") from None
    if not rows:
        return []
    keys = []
    for h in rows[0]:
        n = re.sub(r"[^a-z0-9]", "", h.lower())
        keys.append(next((k for k, names in _COLUMNS.items() if n in names), ""))
    out = []
    for r in rows[1:]:
        if not any(c.strip() for c in r):
            continue
        d: Dict[str, str] = {k: "" for k in keys if k}
        for k, c in zip(keys, r):
            if k and not d[k]:
                d[k] = c.strip()
        out.append(d)
    return out


def expand_refs(cell: str) -> List[str]:
    """`R1,R2` / `R1 R2` / `R1-R4`（kicad-cli 的位号区间）→ 逐个位号。"""
    out: List[str] = []
    for t in re.split(r"[,;\s]+", cell.strip()):
        m = re.fullmatch(r"([A-Za-z_]+)(\d+)-([A-Za-z_]+)(\d+)", t)
        if m and m.group(1) == m.group(3) and 0 < int(m.group(4)) - int(m.group(2)) < 2000:
            out += [f"{m.group(1)}{i}" for i in range(int(m.group(2)), int(m.group(4)) + 1)]
        elif t:
            out.append(t)
    return out


def _lib_free(footprint: str) -> str:
    return footprint.rsplit(":", 1)[-1]


def _lcsc(cell: str) -> Tuple[str, str]:
    """(编号, 存疑原因)。只看格式，不联网核实。"""
    parts = [p for p in re.split(r"[,;/|\s]+", cell.strip()) if p and p != "~"]
    if not parts:
        return "", ""
    if len(parts) > 1:
        return "", f"一格里有多个编号：{cell[:60]}"
    n = parts[0].upper()
    return (n, "") if re.fullmatch(r"C[1-9]\d{0,11}", n) else ("", f"不是有效的 LCSC 编号：{cell[:60]}")


def read_bom(data: bytes) -> Bom:
    bom = Bom()
    try:
        table = _table(data)
    except ValueError as e:
        bom.problems.append(f"BOM {e}")
        return bom
    if not table or "designator" not in table[0]:
        bom.problems.append("BOM 是空的或没有 Designator 列")
        return bom
    for r in table:
        refs = expand_refs(r["designator"])
        lcsc, why = _lcsc(r.get("lcsc", ""))
        row = BomRow(refs, r.get("value", ""), _lib_free(r.get("footprint", "")), r.get("mpn", ""), r.get("manufacturer", ""), lcsc, MATCHED)
        if not refs:
            row.reasons.append("没有位号")
        if why:
            row.reasons.append(why)
        qty = r.get("quantity", "")
        if qty and qty != str(len(refs)):
            row.reasons.append(f"数量 {qty[:20]} 与位号个数 {len(refs)} 不一致")
        if row.value.upper() in ("DNP", "DNF", "NC"):
            row.reasons.append(f"Value 写着 {row.value}，确认是否要贴")
        if r.get("dnp", "").lower() in ("1", "yes", "y", "true", "x", "dnp"):
            row.status, row.reasons = DNP, ["标记为不贴（DNP），不进 BOM"]
        bom.rows.append(row)
    _cross_check(bom)
    for row in bom.rows:
        if row.status != DNP:
            row.status = SUSPECT if row.reasons else MATCHED if row.lcsc else MISSING
    if all(r.status == DNP for r in bom.rows):
        bom.problems.append("BOM 里没有要贴的器件")
    return bom


def _cross_check(bom: Bom) -> None:
    live = [r for r in bom.rows if r.status != DNP]
    first: Dict[str, BomRow] = {}
    for r in live:
        if not r.lcsc:
            continue
        o = first.setdefault(r.lcsc, r)
        if o is not r and (o.value.lower(), o.footprint) != (r.value.lower(), r.footprint):
            for x in (o, r):
                why = f"{r.lcsc} 被用在 Value 或封装不同的行上"
                if why not in x.reasons:
                    x.reasons.append(why)
    owner: Dict[str, BomRow] = {}
    for r in live:
        for ref in r.refs:
            o = owner.setdefault(ref, r)
            if o is not r or r.refs.count(ref) > 1:
                for x in {id(o): o, id(r): r}.values():
                    if f"位号 {ref} 重复" not in x.reasons:
                        x.reasons.append(f"位号 {ref} 重复")


def _cell(s: str) -> str:
    """表格软件会把 = 或 @ 开头的单元格当公式执行；元件值不会这样开头，加个撇号挡住。"""
    return "'" + s if s[:1] in ("=", "@") else s


def _csv(rows: List[List[str]]) -> bytes:
    buf = io.StringIO(newline="")
    csv.writer(buf, lineterminator="\r\n").writerows([[_cell(c) for c in r] for r in rows])
    text = buf.getvalue()
    return text.encode("ascii" if text.isascii() else "utf-8-sig")  # 有中文时带 BOM，Excel 打开不乱码


def jlc_bom(bom: Bom) -> bytes:
    """Comment 取 Value，没有 Value 时取 MPN；编号不合格的留空，好让嘉立创页面提示手工选料，而不是错配。"""
    return _csv([BOM_HEADER] + [[r.value or r.mpn, ",".join(r.refs), r.footprint, r.lcsc] for r in bom.rows if r.status != DNP and r.refs])


def _length(cell: str) -> Optional[float]:
    m = re.fullmatch(r"([+-]?(?:\d+\.?\d*|\.\d+))\s*(mm|mil|inch|in)?", cell.strip(), re.I)
    return float(m.group(1)) * _UNITS[(m.group(2) or "").lower()] if m else None


def _side(cell: str) -> str:
    c = cell.strip().lower()
    return "Top" if c in ("top", "t", "front", "f", "f.cu", "toplayer") else "Bottom" if c in ("bottom", "bot", "b", "back", "b.cu", "bottomlayer") else ""


def read_positions(data: bytes) -> Placements:
    out = Placements()
    try:
        table = _table(data)
    except ValueError as e:
        out.problems.append(f"坐标文件 {e}")
        return out
    need = {"designator": "Designator", "x": "Mid X", "y": "Mid Y", "rotation": "Rotation", "side": "Layer"}
    lack = [n for k, n in need.items() if not table or k not in table[0]]
    if lack:
        out.problems.append(f"坐标文件是空的或缺少列：{'、'.join(lack)}")
        return out
    bad, seen, dup = [], set(), []  # type: List[str], set, List[str]
    for r in table:
        x, y, rot, side = _length(r["x"]), _length(r["y"]), re.fullmatch(r"[+-]?\d+(?:\.\d*)?", r["rotation"]), _side(r["side"])
        ref = r["designator"]
        if not ref or x is None or y is None or not rot or not side:
            bad.append(ref or "（无位号）")
            continue
        if ref in seen:
            dup.append(ref)
        seen.add(ref)
        out.rows.append(Placement(ref, x, y, side, float(rot.group()) % 360, _lib_free(r.get("footprint", ""))))
    if bad:
        out.problems.append(f"坐标文件有 {len(bad)} 行读不懂：{_some(bad)}")
    if dup:
        out.problems.append(f"坐标文件里位号重复：{_some(dup)}")
    return out


def _some(refs: List[str], n: int = 8) -> str:
    return "、".join(refs[:n]) + (f" 等 {len(refs)} 个" if len(refs) > n else "")


class RotationTable:
    """器件旋转修正：LCSC 编号优先，其次按顺序第一条匹配的封装正则。修正值直接加到 KiCad 的角度上（逆时针为正，模 360）。

    JSON：{"rules": [{"lcsc": "C12345", "rotate": 90, "side": "any", "note": ""}, {"footprint": "^SOT-23", "rotate": 180}]}
    """

    def __init__(self, rules: Optional[List[Dict[str, object]]] = None):
        self.rules = []
        for i, r in enumerate(rules or []):
            where = f"旋转修正表第 {i + 1} 条"
            if not isinstance(r, dict) or ("lcsc" in r) == ("footprint" in r):
                raise ConfigError(f"{where}：lcsc 与 footprint 必须且只能写一个")
            rot, side = r.get("rotate"), r.get("side", "any")
            if isinstance(rot, bool) or not isinstance(rot, (int, float)):
                raise ConfigError(f"{where}：rotate 必须是数字")
            if side not in ("any", "top", "bottom"):
                raise ConfigError(f"{where}：side 只能是 any、top、bottom")
            try:
                pat = re.compile(str(r["footprint"])) if "footprint" in r else None
            except re.error as e:
                raise ConfigError(f"{where}：footprint 不是有效的正则：{e}") from None
            self.rules.append((str(r.get("lcsc", "")).upper(), pat, float(rot), side))
        self.rules.sort(key=lambda r: r[1] is not None)  # 稳定排序：编号规则在前

    @classmethod
    def load(cls, path: Optional[Path]) -> "RotationTable":
        if path is None:
            return cls()
        try:
            d = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise ConfigError(f"旋转修正表读不出来（{path}）：{e}") from None
        if not isinstance(d, dict) or not isinstance(d.get("rules"), list):
            raise ConfigError(f"旋转修正表（{path}）必须是 {{\"rules\": [...]}}")
        return cls(d["rules"])

    def offset(self, lcsc: str, footprint: str, side: str) -> Optional[float]:
        for code, pat, rot, on in self.rules:
            if on in ("any", side.lower()) and (pat.search(footprint) if pat else code == lcsc and lcsc):
                return rot
        return None


def _num(v: float, digits: int = 4) -> str:
    return f"{v:.{digits}f}".rstrip("0").rstrip(".") if round(v, digits) else "0"


def jlc_cpl(pos: Placements, bom: Bom, table: RotationTable) -> bytes:
    """坐标原样（mm），只有修正表命中的器件改角度，改了什么记在 `pos.corrections`。"""
    by_ref = bom.by_ref()
    rows = [CPL_HEADER]
    pos.corrections = []
    for p in pos.rows:
        b = by_ref.get(p.ref)
        add = table.offset(b.lcsc if b else "", p.footprint or (b.footprint if b else ""), p.side)
        rot = p.rotation
        if add is not None:
            rot = (rot + add) % 360
            pos.corrections.append(f"{p.ref}：{_num(p.rotation)}° → {_num(rot)}°")
        rows.append([p.ref, _num(p.x) + "mm", _num(p.y) + "mm", p.side, _num(rot)])
    return _csv(rows)


def cross_check(bom: Bom, pos: Placements) -> List[str]:
    """BOM 与坐标文件互相对不上的位号。"""
    in_bom, placed, dnp = bom.by_ref(), {p.ref for p in pos.rows}, {r for b in bom.rows if b.status == DNP for r in b.refs}
    out = []
    lost = [r for r in in_bom if r not in placed]
    if lost:
        out.append(f"BOM 里有 {len(lost)} 个位号没有坐标，不会被贴：{_some(lost)}")
    extra = [p.ref for p in pos.rows if p.ref not in in_bom and p.ref not in dnp]
    if extra:
        out.append(f"坐标文件里有 {len(extra)} 个位号不在 BOM 中，不会被贴：{_some(extra)}")
    return out
