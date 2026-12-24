"""EDA 导出源：把"一次上传"变成与 EDA 无关的零件包。换 EDA 只需再写一个 EdaSource，转换与报价不动。"""
from __future__ import annotations

import posixpath
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from . import catalog, gerber


@dataclass
class PartFiles:
    """一个要做的零件和它的文件。文件内容保持 EDA 导出的原样。"""
    name: str
    kind: str
    qty: int
    assemble: int
    options: Dict[str, Any]
    features: Dict[str, Any]
    gerbers: Dict[str, bytes] = field(default_factory=dict)
    bom: Optional[bytes] = None
    positions: Optional[bytes] = None
    problems: List[str] = field(default_factory=list)

    @property
    def is_board(self) -> bool:
        return self.kind in catalog.BOARD_KINDS


class EdaSource(ABC):
    """一种 EDA 导出源。"""

    key = ""

    @abstractmethod
    def collect(self, manifest: Dict[str, Any], files: Dict[str, bytes]) -> List[PartFiles]:
        """从校验过的 manifest 与文件里取出每个零件；文件缺失写进 `problems`，不抛异常。"""


class KicadManifestSource(EdaSource):
    """默认：Backplane 的 backplane-buy 技能用 kicad-cli 导出的目录（gerbers/、bom.csv、positions.csv）。"""

    key = "kicad"

    def collect(self, manifest: Dict[str, Any], files: Dict[str, bytes]) -> List[PartFiles]:
        parts = manifest["parts"]
        only_board = sum(p["kind"] in catalog.BOARD_KINDS for p in parts) == 1
        out = []
        for p in parts:
            x = PartFiles(p["name"], p["kind"], p["qty"], p["assemble"], p["options"], p["features"])
            if x.is_board:
                self._gerbers(x, p["files"].get("gerbers"), files, only_board)
            if x.assemble:
                x.bom, x.positions = self._one(p["files"].get("bom"), files), self._one(p["files"].get("positions"), files)
            out.append(x)
        return out

    @staticmethod
    def _one(path: Any, files: Dict[str, bytes]) -> Optional[bytes]:
        return files.get(posixpath.normpath(path)) if isinstance(path, str) and path else None

    @staticmethod
    def _gerbers(x: PartFiles, where: Any, files: Dict[str, bytes], only_board: bool) -> None:
        """`files.gerbers` 是文件夹（技能的写法）或一个 zip；没写且只有一块板时，取全部 Gerber、钻孔与 zip。"""
        if isinstance(where, str) and where:
            root = posixpath.normpath(where)
            found = {root: files[root]} if root in files else {p: b for p, b in files.items() if root == "." or p.startswith(root + "/")}
        elif only_board:
            found = {p: b for p, b in files.items() if catalog.ext_of(p) not in ("csv", "step", "stp", "dxf", "json", "md")}
        else:
            found = {}
        for path, data in found.items():
            if catalog.ext_of(path) != "zip":
                x.gerbers[path] = data
                continue
            try:
                x.gerbers.update({f"{path}/{n}": b for n, b in gerber.expand_zip(data).items()})
            except ValueError as e:
                x.problems.append(f"{path}：{e}")
        if not x.gerbers and not x.problems:
            x.problems.append("没有找到 Gerber 文件")


class LcedaProCliSource(EdaSource):
    """预留：嘉立创EDA 专业版客户端自带的 `lceda-pro` CLI（V4.1.70+）。接入方法见 README「第二套 EDA」。"""

    key = "lceda-pro"

    def collect(self, manifest: Dict[str, Any], files: Dict[str, bytes]) -> List[PartFiles]:
        raise NotImplementedError("lceda-pro 导出源还没有实现")


SOURCES: Dict[str, EdaSource] = {s.key: s for s in (KicadManifestSource(),)}
