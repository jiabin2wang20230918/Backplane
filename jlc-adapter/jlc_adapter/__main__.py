"""命令行入口：前台运行，Ctrl-C 或 SIGTERM 退出。"""
from __future__ import annotations

import signal
import sys
from typing import Optional, Sequence

from .config import ConfigError, load
from .server import serve
from .service import Service


def main(argv: Optional[Sequence[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # Windows 旧代码页打不出中文时不要崩
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    try:
        settings = load(argv)
        service = Service(settings)
        server, url = serve(service)
    except ConfigError as e:
        print(f"jlc-adapter：{e}", file=sys.stderr)
        return 2
    except OSError as e:
        print(f"jlc-adapter：监听 {settings.host}:{settings.port} 失败：{e}（换个 --port 试试）", file=sys.stderr)
        return 1
    print(f"jlc-adapter 已启动：{url}  站点 {service.site.name}（{service.site.host}，{service.site.currency}）")
    print(f"数据目录：{settings.data_dir}")
    print(f"在 Backplane 里把 order.server 设为 {url}。这里只打包、核对和跳转，不估价、不付款、不提交订单；实时价由 Codex 或 Claude Code 用 price.py 写回。Ctrl-C 退出。", flush=True)

    def stop(_sig: int, _frame: object) -> None:
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        service.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
