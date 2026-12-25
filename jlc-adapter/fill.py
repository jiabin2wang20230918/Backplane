#!/usr/bin/env python3
"""上传并填写嘉立创 / JLCPCB 的下单表单：python3 jlc-adapter/fill.py plan|upload <报价编号>"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from jlc_adapter.fill import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
