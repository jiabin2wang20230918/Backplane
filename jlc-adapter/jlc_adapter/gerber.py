"""Gerber / Excellon 识别与打包：认出每个文件是哪一层，按嘉立创通行的扩展名改名装进一个 zip，内容逐字节不变。

判层优先级：X2 的 TF.FileFunction → KiCad 文件名（-F_Cu、-In1_Cu…）→ Protel 扩展名。
"""
from __future__ import annotations

import io
import json
import math
import re
import zipfile
import zlib
from dataclasses import dataclass, field
from typing import Dict, List, NamedTuple, Optional, Tuple

from .catalog import ext_of

# 角色 → 输出扩展名（内层是 G1、G2…，钻孔另行命名）
OUT_EXT = {"F.Cu": "GTL", "B.Cu": "GBL", "F.Mask": "GTS", "B.Mask": "GBS", "F.Silk": "GTO", "B.Silk": "GBO", "F.Paste": "GTP", "B.Paste": "GBP", "Outline": "GKO", "V-Cut": "VCUT.GBR"}
ROLE_WORDS = {"F.Cu": "顶层线路", "B.Cu": "底层线路", "F.Mask": "顶层阻焊", "B.Mask": "底层阻焊", "F.Silk": "顶层丝印", "B.Silk": "底层丝印",
              "F.Paste": "顶层钢网", "B.Paste": "底层钢网", "Outline": "板框", "V-Cut": "V-CUT", "PTH": "金属化孔", "NPTH": "非金属化孔", "Drill": "钻孔"}
_BY_NAME = [(r"F_Cu", "F.Cu"), (r"B_Cu", "B.Cu"), (r"F_Mask", "F.Mask"), (r"B_Mask", "B.Mask"), (r"F_Silk(?:S|screen)", "F.Silk"), (r"B_Silk(?:S|screen)", "B.Silk"),
            (r"F_Paste", "F.Paste"), (r"B_Paste", "B.Paste"), (r"Edge_Cuts", "Outline"),
            (r"(?:F|B)_(?:Adhes(?:ive)?|CrtYd|Courtyard|Fab)|Dwgs_User|User_\w+|Cmts_User|Eco[12]_User|Margin", "-")]
_BY_EXT = {"gtl": "F.Cu", "gbl": "B.Cu", "gts": "F.Mask", "gbs": "B.Mask", "gto": "F.Silk", "gbo": "B.Silk", "gtp": "F.Paste", "gbp": "B.Paste",
           "gko": "Outline", "gm1": "Outline", "gml": "Outline", "gm": "Outline"}
_DRILL_EXT = {"drl", "xln", "exc", "txt", "nc", "cnc"}
_ZIP_MAX_FILES, _ZIP_MAX_BYTES = 300, 300 * 1024 * 1024
_FULL_TURN = 2 * math.pi


class Match(NamedTuple):
    role: str    # OUT_EXT 的键、"In<n>.Cu"、"PTH" / "NPTH" / "Drill"，"-" 为不随单发送，"?" 为认不出
    source: str  # x2 | name | ext


class Entry(NamedTuple):
    path: str
    role: str
    out: str

    @property
    def word(self) -> str:
        return ROLE_WORDS.get(self.role) or re.sub(r"In(\d+)\.Cu", r"内层 \1", self.role)


@dataclass
class Package:
    zip: bytes = b""
    entries: List[Entry] = field(default_factory=list)
    excluded: List[Tuple[str, str]] = field(default_factory=list)
    copper: int = 0
    size: Optional[Tuple[float, float]] = None
    thickness: Optional[float] = None
    min_drill: Optional[float] = None
    holes: int = 0
    problems: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)


def _x2(func: str) -> Optional[str]:
    f = [x.strip() for x in func.split(",")]
    kind, side = f[0].lower(), {"top": "F", "bot": "B"}.get(f[-1].lower(), "")
    if kind == "copper" and len(f) >= 3:
        n = re.fullmatch(r"L(\d+)", f[1])
        side = {"top": "F", "bot": "B"}.get(f[2].lower(), "")
        return f"{side}.Cu" if side else f"In{int(n.group(1)) - 1}.Cu" if n else None
    for word, role in (("soldermask", "Mask"), ("legend", "Silk"), ("paste", "Paste")):
        if kind == word and side:
            return f"{side}.{role}"
    if kind == "profile":
        return "Outline"
    if kind == "vcut":
        return "V-Cut"
    if kind in ("plated", "nonplated", "mixedplating"):
        return {"plated": "PTH", "nonplated": "NPTH", "mixedplating": "Drill"}[kind]
    return "-"  # Drillmap、Glue、AssemblyDrawing、Other…：给人看的图层


def classify(path: str, data: bytes) -> Match:
    head = data[:65536].decode("latin-1")
    m = re.search(r"TF\.FileFunction,([^*\r\n]+)", head)
    if m:
        role = _x2(m.group(1))
        if role:
            return Match(role, "x2")
    name, ext = path.rsplit("/", 1)[-1], ext_of(path)
    if re.search(r"drl_map\.\w+$", name, re.I):
        return Match("-", "name")
    if ext in _DRILL_EXT:
        if "M48" not in head:
            return Match("-", "ext")
        npth = re.search(r"NPTH|NonPlated", name, re.I)
        return Match("NPTH" if npth else "PTH" if re.search(r"PTH", name) else "Drill", "name")
    stem = name[: name.rfind(".")] if "." in name else name
    inner = re.search(r"(?:^|[-_.])In(\d+)_Cu$", stem, re.I)
    if inner:
        return Match(f"In{int(inner.group(1))}.Cu", "name")
    for pat, role in _BY_NAME:
        if re.search(r"(?:^|[-_.])(?:" + pat + r")$", stem, re.I):
            return Match(role, "name")
    if ext in _BY_EXT:
        return Match(_BY_EXT[ext], "ext")
    inner = re.fullmatch(r"gp?(\d+)", ext)
    if inner:
        return Match(f"In{int(inner.group(1))}.Cu", "ext")
    if ext in ("gta", "gba", "gbrjob") or re.fullmatch(r"gm\d+|gd\d+|gg\d+|gdd|gpt|gpb", ext):
        return Match("-", "ext")
    return Match("?", "ext")


def outline_size(data: bytes) -> Optional[Tuple[float, float]]:
    """板框 Gerber 中心线的外接矩形 (宽, 高) mm；读不懂的写法返回 None（宁可没有，也不猜）。"""
    text = data.decode("latin-1")
    fs = re.search(r"%FSLAX\d(\d)Y\d(\d)\*%", text)
    mo = re.search(r"%MO(MM|IN)\*%", text)
    if not fs or not mo:
        return None
    unit = 25.4 if mo.group(1) == "IN" else 1.0
    sx, sy = unit / 10 ** int(fs.group(1)), unit / 10 ** int(fs.group(2))
    x = y = 0.0
    mode, multi, last = 1, False, 2
    xs: List[float] = []
    ys: List[float] = []
    for block in re.sub(r"%[^%]*%", "", text).replace("\r", "").replace("\n", "").split("*"):
        if re.match(r"G0?4(?!\d)", block):
            continue
        for g in re.findall(r"G(\d+)", block):
            g = int(g)
            mode, multi = (g, multi) if g in (1, 2, 3) else (mode, g == 75 if g in (74, 75) else multi)
        c = {k: int(v) for k, v in re.findall(r"([XYIJ])([+-]?\d+)", block)}
        d = re.search(r"D0?([123])$", block)
        if not c and not d:
            continue
        if d:
            last = int(d.group(1))
        nx, ny = c["X"] * sx if "X" in c else x, c["Y"] * sy if "Y" in c else y
        if last == 1:
            xs += [x, nx]
            ys += [y, ny]
            if mode in (2, 3) and multi:
                cx, cy = x + c.get("I", 0) * sx, y + c.get("J", 0) * sy
                r, a, b = math.hypot(x - cx, y - cy), math.atan2(y - cy, x - cx), math.atan2(ny - cy, nx - cx)
                if mode == 2:
                    a, b = b, a
                sweep = (b - a) % _FULL_TURN or _FULL_TURN
                for q in range(4):  # 圆弧经过的四个极点
                    if (q * math.pi / 2 - a) % _FULL_TURN <= sweep:
                        xs.append(cx + r * round(math.cos(q * math.pi / 2)))
                        ys.append(cy + r * round(math.sin(q * math.pi / 2)))
        x, y = nx, ny
    if not xs:
        return None
    w, h = max(xs) - min(xs), max(ys) - min(ys)
    return (round(w, 2), round(h, 2)) if w > 0 and h > 0 else None


def drills(data: bytes) -> Dict[float, int]:
    """Excellon 里每种孔径（mm）的孔数。"""
    unit, tools, tool = 1.0, {}, ""  # type: float, Dict[str, float], str
    hits: Dict[float, int] = {}
    for line in data.decode("latin-1").splitlines():
        line = line.strip()
        if line.startswith(("INCH", "M72")):
            unit = 25.4
        elif line.startswith(("METRIC", "M71")):
            unit = 1.0
        m = re.match(r"T0*(\d+)(.*)$", line)
        if m:
            c = re.search(r"C(\d*\.?\d+)", m.group(2))
            if c:
                tools[m.group(1)] = float(c.group(1))
            else:
                tool = m.group(1)
        elif line[:1] in ("X", "Y") and tool in tools:
            d = round(tools[tool] * unit, 3)
            hits[d] = hits.get(d, 0) + 1
    return hits


def expand_zip(data: bytes, limited: bool = True) -> Dict[str, bytes]:
    """zip 里的文件。外来的 zip 限制个数与解压后的总量，读的时候就数，不信文件头；自己存的（limited=False）不限。"""
    out: Dict[str, bytes] = {}
    left = _ZIP_MAX_BYTES
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            infos = [i for i in z.infolist() if not i.is_dir() and not i.filename.startswith("__MACOSX/")]
            if limited and len(infos) > _ZIP_MAX_FILES:
                raise ValueError(f"zip 里的文件太多（最多 {_ZIP_MAX_FILES} 个）")
            for i in infos:
                with z.open(i) as f:
                    b = f.read(left + 1) if limited else f.read()
                left -= len(b)
                if limited and left < 0:
                    raise ValueError("zip 解压后太大")
                out[i.filename] = b
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError, EOFError, OSError, zlib.error) as e:
        raise ValueError(f"zip 打不开：{e}") from None
    return out


def make_zip(files: List[Tuple[str, bytes]]) -> bytes:
    """内容相同则字节相同的 zip（时间戳固定）。"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files:
            info = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            info.compress_type, info.external_attr = zipfile.ZIP_DEFLATED, 0o644 << 16
            z.writestr(info, data)
    return buf.getvalue()


def _job(data: bytes, pk: Package) -> None:
    try:
        g = json.loads(data.decode("utf-8", "replace"))["GeneralSpecs"]
        t, s = g.get("BoardThickness"), g.get("Size") or {}
        pk.thickness = float(t) if t else None
        if s.get("X") and s.get("Y"):
            pk.size = (round(float(s["X"]), 2), round(float(s["Y"]), 2))
    except (ValueError, KeyError, TypeError, AttributeError):
        pass


def package(files: Dict[str, bytes], stem: str) -> Package:
    """把一块板的制造文件打成嘉立创的 gerber zip。`stem`：zip 内文件名的前缀（ASCII）。"""
    pk = Package()
    layers: Dict[str, List[Tuple[str, bytes, str]]] = {}
    holes: List[Tuple[str, str, bytes]] = []
    unknown: List[Tuple[str, bytes]] = []
    for path in sorted(files):
        data = files[path]
        if ext_of(path) == "gbrjob":
            _job(data, pk)
            pk.excluded.append((path, "KiCad 任务文件，只用来读尺寸与板厚"))
            continue
        role, source = classify(path, data)
        if role == "-":
            pk.excluded.append((path, "装配、注释类图层或说明文件，不参与制板"))
        elif role == "?":
            unknown.append((path, data))
        elif role in ("PTH", "NPTH", "Drill"):
            holes.append((role, path, data))
        else:
            layers.setdefault(role, []).append((path, data, source))

    _pick_outline(layers, pk)
    _renumber_inner(layers)
    out: List[Tuple[str, bytes]] = []
    for role in sorted(layers, key=_order):
        found = layers[role]
        ext = OUT_EXT.get(role) or "G" + re.sub(r"\D", "", role)
        if len(found) > 1:
            pk.problems.append(f"{Entry('', role, '').word}有 {len(found)} 个文件（{'、'.join(f[0] for f in found)}），无法判断用哪个")
        path, data, _ = found[0]
        pk.entries.append(Entry(path, role, f"{stem}.{ext}"))
        out.append((f"{stem}.{ext}", data))
    _add_drills(holes, stem, pk, out)
    for path, data in unknown:
        name = f"{stem}-" + re.sub(r"[^A-Za-z0-9._-]+", "_", path.rsplit("/", 1)[-1])
        while any(name == n for n, _ in out):
            name = "x-" + name
        pk.entries.append(Entry(path, "未识别", name))
        out.append((name, data))
        pk.warnings.append(f"认不出 {path} 是哪一层，已原样放进 Gerber 包，请在嘉立创预览里核对")

    pk.copper = sum(1 for r in layers if r.endswith(".Cu"))
    if not pk.copper:
        pk.problems.append("Gerber 里没有线路层")
    inner = sorted(int(r[2:-3]) for r in layers if r.startswith("In"))
    if inner != list(range(1, len(inner) + 1)):
        pk.problems.append(f"内层编号不连续（{'、'.join(map(str, inner))}），可能漏了文件")
    if "Outline" not in layers:
        pk.problems.append("Gerber 里没有板框（Edge.Cuts）")
    else:
        pk.size = outline_size(layers["Outline"][0][1]) or pk.size
    if not holes:
        pk.warnings.append("没有钻孔文件；如果板上有孔，请重新导出")
    if pk.copper and not any(r.endswith(".Mask") for r in layers):
        pk.warnings.append("没有阻焊层文件")
    pk.zip = make_zip(out)
    return pk


def _order(role: str) -> Tuple[int, int]:
    if role.startswith("In"):
        return 1, int(role[2:-3])
    keys = ["F.Cu", "In", "B.Cu", *[k for k in OUT_EXT if k not in ("F.Cu", "B.Cu")]]
    return keys.index(role), 0


def _pick_outline(layers: Dict[str, List[Tuple[str, bytes, str]]], pk: Package) -> None:
    """GKO 与 GM1 都可能是板框：X2 标明的 > 名为 Edge_Cuts 的 > GKO > GM1，其余不发并提醒。"""
    found = layers.get("Outline", [])
    if len(found) < 2:
        return
    def rank(f: Tuple[str, bytes, str]) -> int:
        return {"x2": 0, "name": 1}.get(f[2], 2 if ext_of(f[0]) == "gko" else 3)
    found.sort(key=rank)
    if rank(found[0]) == rank(found[1]):
        return  # 同等可信的两个板框：交给重复层的报错
    layers["Outline"] = found[:1]
    for path, _, _ in found[1:]:
        pk.excluded.append((path, "另一个板框候选"))
        pk.warnings.append(f"有多个板框候选，用了 {found[0][0]}，没有用 {path}")


def _renumber_inner(layers: Dict[str, List[Tuple[str, bytes, str]]]) -> None:
    """只靠扩展名认出的内层，编号起点因工具而异（G1、G2 或 GP1），按顺序重排为 1、2、3…"""
    keys = sorted((k for k in layers if k.startswith("In")), key=lambda k: int(k[2:-3]))
    if keys and all(f[2] == "ext" for k in keys for f in layers[k]):
        moved = [layers.pop(k) for k in keys]
        for i, v in enumerate(moved, 1):
            layers[f"In{i}.Cu"] = v


def _add_drills(holes: List[Tuple[str, str, bytes]], stem: str, pk: Package, out: List[Tuple[str, bytes]]) -> None:
    seen: Dict[str, int] = {}
    plated: List[float] = []
    for role, path, data in holes:
        seen[role] = seen.get(role, 0) + 1
        gerber = ext_of(path) not in _DRILL_EXT  # Gerber X2 格式的钻孔文件
        name = f"{stem}-{role}{'' if seen[role] == 1 else '-' + str(seen[role])}.{'GBR' if gerber else 'DRL'}"
        pk.entries.append(Entry(path, role, name))
        out.append((name, data))
        if gerber:
            pk.warnings.append(f"{path} 是 Gerber X2 格式的钻孔，嘉立创更稳妥的是 Excellon（.drl），请核对孔")
            continue
        found = drills(data)
        pk.holes += sum(found.values())
        if role != "NPTH":
            plated += list(found)
        if re.search(r"TF\.FileFunction,\w+,\d+,\d+,(?:Blind|Buried)", data[:4096].decode("latin-1")):
            pk.warnings.append(f"{path} 含盲孔或埋孔，需要在嘉立创单独确认工艺")
    pk.min_drill = min(plated) if plated else None
