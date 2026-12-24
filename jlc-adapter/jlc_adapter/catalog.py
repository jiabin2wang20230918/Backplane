"""零件种类、选项与可接收的文件类型。

键集合与 hub 的 `allowed_fab_options`、文件规则与 `is_accepted_order_file`（native/host/src/settings/order.rs）一致，
取值来自 deploy/skills/fab-spec/SKILL.md。tests/test_contract.py 会直接读 Rust 源码核对键集合。
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

BOOL = "bool"
NUMBER = "number"
_COLORS = ["green", "black", "white", "blue", "red", "yellow", "purple"]
_FINISH = ["hasl_lead_free", "hasl", "enig", "osp"]

# 每个选项：可选值列表（第一个为默认值），或 BOOL / NUMBER
OPTIONS: Dict[str, Dict[str, Any]] = {
    "pcb": {"layers": [2, 1, 4, 6, 8, 10, 12, 14, 16], "thickness_mm": [1.6, 0.4, 0.6, 0.8, 1.0, 1.2, 2.0], "color": _COLORS,
            "finish": _FINISH, "copper_oz": [1, 2], "castellated": BOOL, "gold_fingers": BOOL, "panelized": BOOL},
    "flex": {"layers": [2, 1, 4], "thickness_mm": NUMBER, "coverlay": ["yellow", "black", "white"],
             "stiffener": ["none", "polyimide_0.1", "polyimide_0.15", "polyimide_0.2", "polyimide_0.225", "polyimide_0.25",
                           "fr4_0.1", "fr4_0.2", "fr4_0.4", "fr4_0.6", "fr4_0.8", "fr4_1.0", "fr4_1.2", "fr4_1.6",
                           "steel_0.1", "steel_0.2", "steel_0.3", "tape_3m468", "tape_tesa8854", "tape_3m9077"],
             "emi_shield": ["none", "one_side", "both_sides"], "gold_uin": [1, 2], "gold_fingers": BOOL},
    "hdi": {"layers": [4, 6, 8, 10, 12, 14, 16], "thickness_mm": [1.6, 0.6, 0.8, 1.0, 1.2, 1.4, 1.8, 2.0, 2.5, 3.0], "steps": [1, 2, 3],
            "laminate": ["np175f", "s1000_2m"], "color": _COLORS, "finish": _FINISH,
            "via_fill": ["plugged", "untented", "epoxy_filled", "copper_filled"], "castellated": BOOL, "gold_fingers": BOOL, "edge_plating": BOOL},
    "aluminum": {"thickness_mm": [1.6, 0.8, 1.0, 1.2], "color": ["white", "black"], "finish": ["hasl_lead_free", "hasl"]},
    "copper_core": {"thickness_mm": [1.6, 1.0, 1.2], "color": ["white", "black"]},
    "rogers": {"thickness_mm": [0.51, 0.76, 1.52], "color": ["green", "purple"], "finish": ["enig", "osp"], "gold_uin": [1, 2], "via_fill": ["tented", "untented"]},
    "ptfe": {"thickness_mm": [0.76, 1.52], "laminate": ["dk2.94", "dk3.0", "dk2.65", "dk2.55"], "finish": ["enig", "osp"], "gold_uin": [1, 2], "via_fill": ["tented", "untented"]},
    "3dp": {"process": ["mjf", "sla", "sls", "fdm", "slm"], "material": None, "color": None},
    "cnc": {"material": None, "finish": None, "tolerance": None},
    "sheetmetal": {"material": None, "thickness_mm": NUMBER, "finish": None},
}
FEATURES: Dict[str, List[str]] = {
    **{k: ["width_mm", "height_mm", "min_drill_mm"] for k in ("pcb", "flex", "hdi", "aluminum", "copper_core", "rogers", "ptfe")},
    **{k: ["volume_cm3", "area_cm2", "size_x_mm", "size_y_mm", "size_z_mm"] for k in ("3dp", "cnc")},
    "sheetmetal": ["flat_x_mm", "flat_y_mm", "cut_length_mm", "holes", "bends", "countersinks"],
}
BOARD_KINDS = ("pcb", "flex", "hdi", "aluminum", "copper_core", "rogers", "ptfe")
KIND_LAYERS = {"aluminum": 1, "copper_core": 1, "rogers": 2, "ptfe": 2}

KIND_WORDS = {"pcb": "FR-4 硬板", "flex": "FPC 软板", "hdi": "HDI 板", "aluminum": "铝基板", "copper_core": "铜基板", "rogers": "罗杰斯高频板",
              "ptfe": "PTFE 高频板", "3dp": "3D 打印件", "cnc": "CNC 件", "sheetmetal": "钣金件"}
FINISH_WORDS = {"hasl": "有铅喷锡", "hasl_lead_free": "无铅喷锡", "enig": "沉金", "osp": "OSP"}
COLOR_WORDS = {"green": "绿色", "black": "黑色", "white": "白色", "blue": "蓝色", "red": "红色", "yellow": "黄色", "purple": "紫色"}
OPTION_WORDS = {"layers": "层数", "thickness_mm": "板厚 mm", "color": "阻焊颜色", "finish": "表面处理", "copper_oz": "铜厚 oz", "castellated": "半孔",
                "gold_fingers": "金手指", "panelized": "拼板交付", "coverlay": "覆盖膜", "stiffener": "补强", "emi_shield": "电磁屏蔽膜", "gold_uin": "金厚 u\"",
                "steps": "HDI 阶数", "laminate": "板材", "via_fill": "过孔处理", "edge_plating": "板边包金"}

_EXTS = {"gbr", "gbrjob", "drl", "xln", "exc", "txt", "nc", "cnc", "zip", "csv", "step", "stp", "dxf", "json", "md"}


def ext_of(path: str) -> str:
    """最后一段路径的扩展名（小写）；`.gbr` 这种点文件没有扩展名。"""
    name = path.rsplit("/", 1)[-1]
    i = name.rfind(".")
    return "".join(c.lower() if c.isascii() else c for c in name[i + 1:]) if i > 0 else ""


def accepted_file(path: str) -> bool:
    ext = ext_of(path)
    return ext in _EXTS or re.fullmatch(r"g[a-z0-9]{1,3}", ext) is not None


def number(v: Any) -> Optional[float]:
    """JSON 数或数字字符串；布尔、非有限值与其他都不算。"""
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        return None
    try:
        f = float(v)
    except (ValueError, OverflowError):
        return None
    return f if f == f and abs(f) < 1e12 else None


def integer(v: Any) -> Optional[int]:
    f = number(v)
    return int(f) if f is not None and f == int(f) else None


def unknown_options(kind: str, options: Any) -> List[str]:
    return sorted(k for k in options if k not in OPTIONS[kind]) if isinstance(options, dict) else []


def bad_values(kind: str, options: Any) -> List[str]:
    """取值不在目录里的选项，每个一句话。"""
    out = []
    for k, v in (options.items() if isinstance(options, dict) else ()):
        allowed = OPTIONS[kind].get(k)
        if v is None or allowed is None:
            continue
        if allowed == BOOL:
            ok, want = isinstance(v, bool), "true/false"
        elif allowed == NUMBER:
            ok, want = (number(v) or 0) > 0, "正数"
        elif isinstance(allowed[0], str):
            ok, want = v in allowed, "、".join(allowed)
        else:
            ok, want = number(v) in [float(x) for x in allowed], "、".join(str(x) for x in allowed)
        if not ok:
            out.append(f"{OPTION_WORDS.get(k, k)}（{k}）不支持 {str(v)[:40]}，可选：{want}")
    return out


def option(kind: str, options: Any, key: str) -> Any:
    """选项值，未填时取目录默认值（该种类没有这个选项时为 None）。"""
    v = options.get(key) if isinstance(options, dict) else None
    allowed = OPTIONS[kind].get(key)
    if v is None and isinstance(allowed, list):
        return allowed[0]
    return v


def layers_of(kind: str, options: Any) -> int:
    return KIND_LAYERS.get(kind) or integer(option(kind, options, "layers")) or 2


def public() -> Dict[str, Any]:
    """GET /v1/catalog 的内容。"""
    def spec(allowed: Any) -> Any:
        return {"type": "bool"} if allowed == BOOL else {"type": "number"} if allowed == NUMBER else {"type": "any"} if allowed is None else {"type": "choice", "choices": allowed, "default": allowed[0]}
    return {"kinds": {k: {"options": {n: spec(a) for n, a in o.items()}, "features": FEATURES[k], "assembled": k == "pcb", "priced": k in BOARD_KINDS} for k, o in OPTIONS.items()}}


def describe(kind: str, options: Any) -> List[Tuple[str, str]]:
    """核对页上的参数表：每个选项一行，未填的写明取默认值。"""
    rows: List[Tuple[str, str]] = [("种类", KIND_WORDS.get(kind, kind))]
    given = options if isinstance(options, dict) else {}
    for k in OPTIONS[kind]:
        v = option(kind, options, k)
        if v is None or v is False:
            continue
        word = "是" if v is True else FINISH_WORDS.get(v, v) if k == "finish" else COLOR_WORDS.get(v, v) if k in ("color", "coverlay") else v
        rows.append((OPTION_WORDS.get(k, k), str(word) + ("" if given.get(k) is not None else "（默认）")))
    return rows
