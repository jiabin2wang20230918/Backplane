"""收件：multipart 解析、manifest.json 校验、逐文件 sha256 核对。任何一项不过都抛 Rejected，什么也不落盘。"""
from __future__ import annotations

import hashlib
import json
import posixpath
import re
from typing import Any, Dict, List, Tuple

from . import catalog

MAX_FILES = 500


class Rejected(Exception):
    """请求不被接受；hub 把 `error` 原样转告使用者。"""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _param(header: str, name: str) -> Any:
    m = re.search(r'(?:^|[;\s])' + name + r'=(?:"((?:\\.|[^"\\])*)"|([^;\s]+))', header, re.I)
    if not m:
        return None
    return re.sub(r"\\(.)", r"\1", m.group(1)) if m.group(1) is not None else m.group(2)


def parse_multipart(body: bytes, content_type: str) -> List[Tuple[str, Any, bytes]]:
    """[(字段名, 文件名或 None, 内容)]。hub 用 curl 发：`manifest` 是普通字段，每个文件都是名为 `file` 的字段，文件名为相对路径。"""
    boundary = _param(content_type, "boundary")
    if not content_type.lower().startswith("multipart/form-data") or not boundary:
        raise Rejected("需要 multipart/form-data 请求")
    delim = b"--" + boundary.encode("latin-1", "replace")
    pos = 0 if body.startswith(delim) else body.find(b"\r\n" + delim) + 2
    if pos == 1:
        raise Rejected("multipart 内容不完整")
    out: List[Tuple[str, Any, bytes]] = []
    while True:
        pos += len(delim)
        if body[pos:pos + 2] == b"--":
            return out
        start = body.find(b"\r\n", pos)
        head_end = body.find(b"\r\n\r\n", start)
        end = body.find(b"\r\n" + delim, head_end + 4)
        if start < 0 or head_end < 0 or end < 0:
            raise Rejected("multipart 内容不完整")
        disposition = ""
        for line in body[start:head_end].decode("utf-8", "replace").split("\r\n"):
            k, _, v = line.partition(":")
            if k.strip().lower() == "content-disposition":
                disposition = v
        out.append((_param(disposition, "name") or "", _param(disposition, "filename"), body[head_end + 4:end]))
        if len(out) > MAX_FILES + 1:
            raise Rejected(f"文件太多（最多 {MAX_FILES} 个）")
        pos = end + 2


def safe_path(p: Any) -> bool:
    """同 hub 的 `safe`，另外拒绝冒号（Windows 盘符与数据流；这些路径会进入供下载的 zip）。`./a/b.gbr` 这类写法照收。"""
    return (isinstance(p, str) and 0 < len(p) <= 400 and not p.startswith("/") and ".." not in p
            and all(ord(c) >= 32 and c not in '"\\;:\x7f' for c in p) and posixpath.normpath(p) != ".")


def parse_manifest(raw: bytes) -> Dict[str, Any]:
    try:
        m = json.loads(raw.decode("utf-8-sig"))
    except (ValueError, RecursionError):
        raise Rejected("manifest.json 不是有效的 JSON") from None
    if not isinstance(m, dict):
        raise Rejected("manifest.json 必须是一个对象")
    if m.get("spec", 1) != 1:
        raise Rejected(f"不支持的 manifest 版本 spec={str(m['spec'])[:20]}")
    files, parts = m.get("files"), m.get("parts")
    if not isinstance(files, dict) or not files:
        raise Rejected("manifest.json 的 files 为空")
    if len(files) > MAX_FILES:
        raise Rejected(f"文件太多（最多 {MAX_FILES} 个）")
    if not isinstance(parts, list) or not parts:
        raise Rejected("manifest.json 的 parts 为空")
    for path in files:
        if not safe_path(path):
            raise Rejected(f"文件路径不安全：{path[:200]!r}")
        if not catalog.accepted_file(path):
            raise Rejected(f"不接受的文件类型：{path}")
    if len({posixpath.normpath(p) for p in files}) != len(files):
        raise Rejected("files 里有指向同一文件的重复路径")
    m["parts"] = [_part(p, i) for i, p in enumerate(parts)]
    return m


def _part(p: Any, i: int) -> Dict[str, Any]:
    if not isinstance(p, dict):
        raise Rejected(f"parts[{i}] 必须是一个对象")
    name = p.get("name") if isinstance(p.get("name"), str) and p["name"].strip() else f"part-{i + 1}"
    kind = p.get("kind")
    if not isinstance(kind, str) or kind not in catalog.OPTIONS:
        raise Rejected(f"{name}：未知或缺少 kind：{str(kind)[:40]}")
    options = p.get("options") if p.get("options") is not None else {}
    if not isinstance(options, dict):
        raise Rejected(f"{name}：options 必须是一个对象")
    unknown = catalog.unknown_options(kind, options)
    if unknown:
        raise Rejected("；".join(f"unknown option for {kind}: {k}" for k in unknown))
    qty = catalog.integer(p.get("qty", 1))
    assemble = catalog.integer(p.get("assemble") if p.get("assemble") is not None else 0)
    if qty is None or not 1 <= qty <= 1_000_000:
        raise Rejected(f"{name}：qty 必须是正整数")
    if assemble is None or assemble < 0:
        raise Rejected(f"{name}：assemble 必须是不小于 0 的整数")
    files = p.get("files") if isinstance(p.get("files"), dict) else {}
    features = p.get("features") if isinstance(p.get("features"), dict) else {}
    return {"name": name, "kind": kind, "qty": qty, "assemble": assemble, "options": options, "features": features, "files": files}


def receive(body: bytes, content_type: str) -> Tuple[Dict[str, Any], bytes, Dict[str, bytes]]:
    """一次上传：返回 (manifest, manifest 原文, {规范化路径: 内容})，内容已逐个对上 manifest 的 sha256。"""
    raw = None
    files: Dict[str, bytes] = {}
    for name, filename, data in parse_multipart(body, content_type):
        if name == "manifest":
            if raw is not None:
                raise Rejected("manifest 字段重复")
            raw = data
        elif name == "file":
            if not filename:
                raise Rejected("file 字段缺少文件名")
            if filename in files:
                raise Rejected(f"文件重复上传：{filename}")
            files[filename] = data
        else:
            raise Rejected(f"未知的表单字段：{name[:60]}")
    if raw is None:
        raise Rejected("缺少 manifest 字段")
    m = parse_manifest(raw)
    listed = m["files"]
    for path in files:
        if path not in listed:
            raise Rejected(f"上传了 manifest 没有列出的文件：{path}")
    for path, want in listed.items():
        if path not in files:
            raise Rejected(f"manifest 列出的文件没有上传：{path}")
        if not isinstance(want, str) or hashlib.sha256(files[path]).hexdigest() != want.strip().lower():
            raise Rejected(f"sha256 不匹配：{path}")
    return m, raw, {posixpath.normpath(p): data for p, data in files.items()}
