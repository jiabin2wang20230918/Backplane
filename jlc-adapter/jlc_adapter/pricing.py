"""参考估价：只按 pricing.json 的规则算，算不了的说明原因，不猜。"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import catalog
from .config import ConfigError, Site

DISCLAIMER = "参考估价，以{site}页面最终核价为准"
_OPTION_ADDERS = ("finish", "copper_oz", "castellated", "gold_fingers")
# 不影响参考价、也不必提醒的选项
_NEUTRAL = {"layers", "thickness_mm", "color", "coverlay", "panelized", "process", "material", "tolerance"}


@dataclass
class Price:
    lines: List[Tuple[str, float]] = field(default_factory=list)
    lead_days: int = 0
    problems: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)

    @property
    def total(self) -> float:
        return round(sum(a for _, a in self.lines), 2)


def load(path: Optional[Path], site: Site) -> Dict[str, Any]:
    p = path or Path(__file__).with_name("pricing.json")
    try:
        t = json.loads(p.read_text(encoding="utf-8"))["sites"][site.key]
        for kind in catalog.BOARD_KINDS:  # 早点发现缺项，而不是报价时才崩
            _tier(t["boards"][kind]["base"], 1), _tier(t["boards"][kind]["per_m2"], 1), _tier(t["lead_days"][kind], 1)
        t["min_qty"], t["included_m2"], t["adders"], t["lead_days"]["assembly"]
        t["assembly"]["setup"], t["assembly"]["stencil"], t["assembly"]["per_line"], t["assembly"]["per_placement"]
        return t
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise ConfigError(f"参考价规则表有误（{p}）：{type(e).__name__} {e}") from None


def _tier(table: Dict[str, float], n: int) -> float:
    """不小于 n 的最小一档；超出最高档时用最高档。"""
    keys = sorted(int(k) for k in table)
    return table[str(next((k for k in keys if k >= n), keys[-1]))]


def board(table: Dict[str, Any], kind: str, options: Dict[str, Any], qty: int, size: Optional[Tuple[float, float]], min_drill: Optional[float]) -> Price:
    """裸板的参考价。"""
    p = Price()
    if kind not in catalog.BOARD_KINDS:
        p.problems.append(f"{catalog.KIND_WORDS.get(kind, kind)}不在参考价规则内，请在嘉立创 3D 打印 / CNC 页面单独核价")
        return p
    p.problems += catalog.bad_values(kind, options)
    if not size or min(size) <= 0:
        p.problems.append("缺少板子尺寸（features.width_mm / height_mm）")
    if p.problems:
        return p
    n = max(qty, table["min_qty"])
    if n != qty:
        p.warnings.append(f"最少 {n} 块起订，按 {n} 块估价")
    area = size[0] * size[1] * n / 1e6
    layers, rule = catalog.layers_of(kind, options), table["boards"][kind]
    base = _tier(rule["base"], layers) + max(0.0, area - table["included_m2"]) * _tier(rule["per_m2"], layers)
    p.lines.append((f"{catalog.KIND_WORDS[kind]} {layers} 层 {size[0]:g}×{size[1]:g} mm ×{n}", round(base, 2)))
    adders = table["adders"]

    def add(label: str, a: Dict[str, float]) -> None:
        p.lines.append((label, round(a["flat"] + a["per_m2"] * area, 2)))

    for key in catalog.OPTIONS[kind]:
        v = catalog.option(kind, options, key)
        allowed = catalog.OPTIONS[kind][key]
        if v in (None, False) or key in _NEUTRAL:
            continue
        a = adders.get(key, {}) if key in _OPTION_ADDERS else {}
        if key == "finish":
            if v in a:
                add(catalog.FINISH_WORDS[v], a[v])
        elif key == "copper_oz":
            if str(catalog.integer(v)) in a:
                add(f"铜厚 {v} oz", a[str(catalog.integer(v))])
        elif v is True and a:
            add(catalog.OPTION_WORDS[key], a)
        elif v is True or (isinstance(allowed, list) and v != allowed[0]):
            p.warnings.append(f"{catalog.OPTION_WORDS.get(key, key)}（{v}）的加价没有计入参考价")
    small = adders.get("small_drill")
    if small and min_drill is not None and 0 < min_drill < small["below_mm"]:
        add(f"小孔 {min_drill:g} mm", small)
    p.lead_days = int(_tier(table["lead_days"][kind], layers))
    return p


def assembly(table: Dict[str, Any], boards: int, bom_lines: int, placements: int, sides: int) -> Price:
    """贴装费（不含元件）。`placements`：每块板的贴片数。"""
    a = table["assembly"]
    cost = a["setup"] + a["stencil"] * sides + a["per_line"] * bom_lines + a["per_placement"] * placements * boards
    return Price([(f"SMT 贴装 {boards} 块（{bom_lines} 种料、每板 {placements} 个，不含元件费）", round(cost, 2))], int(table["lead_days"]["assembly"]))
