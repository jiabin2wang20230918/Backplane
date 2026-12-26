"""用 jlc-pcb-smt 技能自带的 check_bom_cpl.py 核对生成的 BOM / CPL。离线、只读。

脚本在单独的进程里跑，拿到的是临时目录里的副本。它报错、超时、缺失或输出异常都只变成核对结果，不影响报价。
"""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List

SCRIPT = Path(__file__).resolve().parent.parent / "skills" / "jlc-pcb-smt" / "scripts" / "check_bom_cpl.py"
TIMEOUT = 20.0  # 秒；正常不到一秒
SHOWN_MAX = 100  # 每类最多记多少条，总数另记
_TEXT_MAX = 1000
OK, ERRORS, FAILED = "ok", "errors", "failed"


def check(bom_name: str, bom: bytes, cpl_name: str, cpl: bytes) -> Dict[str, Any]:
    """核对一对文件。`status`：ok 没有错误（可能有警告）；errors 有错误；failed 没能核对，原因在 `reason`。"""
    if not SCRIPT.is_file():
        return _failed("找不到核对脚本 skills/jlc-pcb-smt/scripts/check_bom_cpl.py")
    if not sys.executable:
        return _failed("找不到 Python 解释器")
    tmp = None
    try:
        tmp = Path(tempfile.mkdtemp(prefix="jlc-adapter-"))
        paths = [tmp / bom_name, tmp / cpl_name]  # 用下载时的文件名，提示里的“文件:行号”才对得上
        for path, data in zip(paths, (bom, cpl)):
            path.write_bytes(data)
        # -I：不受环境变量和当前目录影响；-B：不往安装目录写字节码；-X utf8：Windows 旧代码页也能输出中文
        run = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", str(SCRIPT), *map(str, paths)], cwd=str(tmp), stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=TIMEOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        return _failed(f"核对脚本超过 {TIMEOUT:g} 秒没有结束")
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        return _failed(f"核对脚本没能运行：{e}")
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)
    return _read(run.returncode, _text(run.stdout), _text(run.stderr))


def _read(code: int, out: str, err: str) -> Dict[str, Any]:
    """只有退出码、结尾的合计和逐条消息三者一致才算核对过，否则一律当作没能核对。"""
    lines = [s for s in out.split("\n") if s.strip()]
    total = re.fullmatch(r"(\d+) 错误，(\d+) 警告", lines[-1].strip()) if lines else None
    if total:
        errors, warnings = _tagged(lines, "错误:"), _tagged(lines, "警告:")
        if (int(total.group(1)), int(total.group(2)), code) == (len(errors), len(warnings), int(bool(errors))):
            return {"status": ERRORS if errors else OK, "reason": "", "summary": "" if lines[0].startswith(("错误:", "警告:")) or len(lines) == 1 else _cut(lines[0]),
                    "errors": errors[:SHOWN_MAX], "warnings": warnings[:SHOWN_MAX], "error_count": len(errors), "warning_count": len(warnings)}
    said = [s.strip() for s in err.split("\n") if s.strip()]
    if said and said[0].startswith("无法检查:"):
        return _failed(" ".join(said))
    return _failed(f"核对脚本输出异常（退出码 {code}）" + (f"：{said[-1]}" if said else ""))


def _tagged(lines: List[str], tag: str) -> List[str]:
    return [_cut(s[len(tag):].strip()) for s in lines if s.startswith(tag)]


def _failed(reason: str) -> Dict[str, Any]:
    return {"status": FAILED, "reason": _cut(reason), "summary": "", "errors": [], "warnings": [], "error_count": 0, "warning_count": 0}


def _text(b: bytes) -> str:
    return b.decode("utf-8", "replace").replace("\r\n", "\n")


def _cut(s: str) -> str:
    return s if len(s) <= _TEXT_MAX else s[:_TEXT_MAX] + "…"
