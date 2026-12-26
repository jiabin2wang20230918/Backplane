"""站点定义与运行配置（命令行参数优先，其次环境变量，最后默认值）。"""
from __future__ import annotations

import argparse
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import List, Mapping, Optional, Sequence, Tuple


class ConfigError(Exception):
    """配置有误：启动时直接报给使用者。"""


@dataclass(frozen=True)
class Site:
    key: str
    name: str
    host: str
    currency: str
    symbol: str
    pcb_url: str
    smt_url: str


SITES = {
    "cn": Site("cn", "嘉立创", "jlc.com", "CNY", "¥", "https://www.jlc.com/", "https://www.jlc-smt.com/order"),
    "intl": Site("intl", "JLCPCB", "jlcpcb.com", "USD", "$", "https://cart.jlcpcb.com/quote", "https://cart.jlcpcb.com/quote"),
}

LOOPBACK = ("127.0.0.1", "localhost", "::1")
ROOT = Path(__file__).resolve().parent.parent


def python_command() -> List[str]:
    """写进命令里给人和 agent 照抄的 Python。随包的写绝对路径：用户可能没装 Python，macOS 的系统 python3 还会弹出安装窗口。

    -I 不受本机 Python 环境变量影响，-B 不往安装目录里写字节码。
    """
    if sys.executable and ROOT / "python" in Path(sys.executable).resolve().parents:
        return [sys.executable, "-IB"]
    return ["python3"]


@dataclass(frozen=True)
class Settings:
    host: str = "127.0.0.1"
    port: int = 8787
    site: str = "cn"
    provider: str = "package"
    data_dir: Path = Path(".")
    allow_hosts: Tuple[str, ...] = ()
    rotations: Optional[Path] = None
    max_upload_mb: int = 100
    quote_ttl_days: int = 7
    exit_on_stdin_close: bool = False


def default_data_dir(env: Mapping[str, str] = os.environ, platform: str = sys.platform) -> Path:
    """各平台的用户数据目录；刻意不落在 ~/.backplane* 里（那是 hub 的数据）。"""
    home = Path(env.get("HOME") or env.get("USERPROFILE") or Path.home())
    if platform == "darwin":
        return home / "Library" / "Application Support" / "jlc-adapter"
    if platform.startswith("win"):
        return Path(env.get("LOCALAPPDATA") or home / "AppData" / "Local") / "jlc-adapter"
    return Path(env.get("XDG_DATA_HOME") or home / ".local" / "share") / "jlc-adapter"


def _int(name: str, value: object, low: int, high: int) -> int:
    try:
        n = int(str(value))
    except ValueError:
        raise ConfigError(f"{name} 必须是整数：{value}") from None
    if not low <= n <= high:
        raise ConfigError(f"{name} 必须在 {low} 到 {high} 之间：{n}")
    return n


def load(argv: Optional[Sequence[str]] = None, env: Mapping[str, str] = os.environ) -> Settings:
    p = argparse.ArgumentParser(prog="jlc-adapter", description="Backplane 的嘉立创 / JLCPCB 本地下单适配服务（只打包、核对、保存实时报价和跳转，不估价、不付款、不提交订单）")
    p.add_argument("--host", help="监听地址，只接受回环地址（默认 127.0.0.1；环境变量 JLC_ADAPTER_HOST）")
    p.add_argument("--port", help="监听端口，0 为自动选择（默认 8787；JLC_ADAPTER_PORT）")
    p.add_argument("--site", help="cn = 国内嘉立创（¥），intl = JLCPCB（$）（默认 cn；JLC_ADAPTER_SITE）")
    p.add_argument("--provider", help="package = 打包并跳转（默认）；openapi 为预留（JLC_ADAPTER_PROVIDER）")
    p.add_argument("--data-dir", help="报价数据目录（JLC_ADAPTER_DATA_DIR）")
    p.add_argument("--allow-host", action="append", help="额外接受的 Host 名，如经 tailscale serve 访问时的机器名，可重复（JLC_ADAPTER_ALLOW_HOSTS，逗号分隔）")
    p.add_argument("--rotations", help="器件旋转修正表 JSON（JLC_ADAPTER_ROTATIONS）")
    p.add_argument("--max-upload-mb", help="单次上传上限 MB（默认 100；JLC_ADAPTER_MAX_UPLOAD_MB）")
    p.add_argument("--quote-ttl-days", help="未确认的报价多少天后过期（默认 7；JLC_ADAPTER_QUOTE_TTL_DAYS）")
    p.add_argument("--exit-on-stdin-close", action="store_true", help="标准输入关闭时退出。hub 用它拉起服务，hub 无论怎样结束，服务都会跟着退出")
    a = p.parse_args(argv)

    def pick(name: str, default: object) -> object:
        v = getattr(a, name)
        if v is None:
            v = env.get("JLC_ADAPTER_" + name.upper()) or default
        return v

    host = str(pick("host", "127.0.0.1")).strip("[]")
    if host not in LOOPBACK:
        # hub 只接受 https 或回环 http（settings/fab.rs server_host）；对外监听既用不上，也会暴露设计文件
        raise ConfigError(f"只能监听回环地址（{', '.join(LOOPBACK)}）：{host}。要从其他设备访问，请保持回环监听并用 tailscale serve 做 HTTPS 转发，见 README")
    site = str(pick("site", "cn")).lower()
    if site not in SITES:
        raise ConfigError(f"未知站点 {site}（可选：{', '.join(SITES)}）")
    hosts = a.allow_host if a.allow_host is not None else [h for h in env.get("JLC_ADAPTER_ALLOW_HOSTS", "").split(",")]
    rotations = pick("rotations", "")
    return Settings(
        host=host,
        port=_int("port", pick("port", 8787), 0, 65535),
        site=site,
        provider=str(pick("provider", "package")).lower(),
        data_dir=Path(str(pick("data_dir", default_data_dir(env)))).expanduser(),
        allow_hosts=tuple(h.strip().lower() for h in hosts if h.strip()),
        rotations=Path(str(rotations)).expanduser() if rotations else None,
        max_upload_mb=_int("max-upload-mb", pick("max_upload_mb", 100), 1, 1000),
        quote_ttl_days=_int("quote-ttl-days", pick("quote_ttl_days", 7), 1, 365),
        exit_on_stdin_close=a.exit_on_stdin_close,
    )
