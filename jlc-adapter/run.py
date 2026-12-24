#!/usr/bin/env python3
"""跨平台启动入口：python3 jlc-adapter/run.py [--site cn|intl] [--port 8787]"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from jlc_adapter.__main__ import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
