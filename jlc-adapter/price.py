#!/usr/bin/env python3
"""写回入口：python3 jlc-adapter/price.py list | show | set | fail。只读写本机的报价数据，不联网，不打开浏览器。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from jlc_adapter.price import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
