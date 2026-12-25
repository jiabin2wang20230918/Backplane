"""HTTP 层：/v1/* 是 hub 用的契约，/q/<id> 是给人看的核对页。"""
from __future__ import annotations

import json
import os
import re
import secrets
import socket
import socketserver
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, Optional, Tuple
from urllib.parse import parse_qs, quote, unquote, urlsplit

from . import __version__, catalog, page
from .config import LOOPBACK
from .manifest import Rejected
from .service import Service

_SMALL_BODY = 2 * 1024 * 1024
_TYPES = {"zip": "application/zip", "csv": "text/csv; charset=utf-8"}


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = os.name != "nt"  # Windows 上 SO_REUSEADDR 会让两个进程同时占一个端口

    def __init__(self, service: Service, host: str, port: int):
        self.service = service
        if ":" in host:
            self.address_family = socket.AF_INET6
        super().__init__((host, port), Handler)

    def server_bind(self) -> None:
        socketserver.TCPServer.server_bind(self)  # 跳过 HTTPServer 的反向 DNS 查询（macOS 上可能卡几秒）
        self.server_name, self.server_port = str(self.server_address[0]), self.server_address[1]

    @property
    def url(self) -> str:
        return f"http://{'[' + self.server_name + ']' if ':' in self.server_name else self.server_name}:{self.server_port}"


class Handler(BaseHTTPRequestHandler):
    server: Server
    server_version, sys_version = f"jlc-adapter/{__version__}", ""
    protocol_version = "HTTP/1.1"  # curl 上传大文件会先发 Expect: 100-continue，HTTP/1.1 下由基类应答
    timeout = 60

    # ---- 应答 ----

    def _send(self, code: int, body: bytes, ctype: str, headers: Optional[Dict[str, str]] = None) -> None:
        self.send_response(code)
        for k, v in {"Content-Type": ctype, "Content-Length": str(len(body)), "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
                     "Referrer-Policy": "same-origin", **(headers or {})}.items():
            self.send_header(k, v)
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, v: Any) -> None:
        self._send(code, json.dumps(v, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def _html(self, code: int, make: Any) -> None:
        nonce = secrets.token_urlsafe(16)
        csp = f"default-src 'none'; style-src 'nonce-{nonce}'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
        self._send(code, make(nonce).encode("utf-8"), "text/html; charset=utf-8", {"Content-Security-Policy": csp})

    def _fail(self, r: Rejected, human: bool) -> None:
        if human:
            self._html(r.status, lambda n: page.message("打不开这个页面" if r.status in (401, 404) else "没有完成", str(r), n))
        else:
            # hub 读 error（est_got）；备注接口先读 detail（notes_refused）
            self._json(r.status, {"error": str(r), "detail": str(r)})

    def log_message(self, fmt: str, *args: Any) -> None:
        """访问日志不留 token：查询串一律去掉。"""
        line = re.sub(r"\?\S*", "?…", (fmt % args))
        sys.stderr.write(f"{self.log_date_time_string()} {line}\n")

    # ---- 请求 ----

    def do_GET(self) -> None:
        self._run(b"")

    def do_POST(self) -> None:
        try:
            body = self._body()
        except Rejected as r:
            self.close_connection = True
            self._fail(r, False)
            return
        self._run(body)

    def _body(self) -> bytes:
        limit = self.server.service.settings.max_upload_mb * 1024 * 1024 if urlsplit(self.path).path == "/v1/quotes" else _SMALL_BODY
        raw = self.headers.get("Content-Length", "")
        if not re.fullmatch(r"\d{1,15}", raw) or self.headers.get("Transfer-Encoding"):
            raise Rejected("需要 Content-Length", 411)
        n = int(raw)
        if n > limit:
            left = min(n, 4 * limit)  # 读掉一部分再应答，否则 curl 只看到连接被重置
            while left > 0 and self.rfile.read(min(left, 1 << 20)):
                left -= 1 << 20
            raise Rejected(f"上传内容太大（上限 {limit // 1024 // 1024} MB）", 413)
        body = self.rfile.read(n)
        if len(body) != n:
            raise Rejected("请求没有发完")
        return body

    def _guard(self) -> None:
        """挡住浏览器里别的网页：Host 必须是本机名（防 DNS 重绑定），带 Origin 的请求必须同源。hub 的 curl 不带 Origin。"""
        host = self.headers.get("Host", "")
        name = host.rsplit(":", 1)[0] if re.search(r":\d+$", host) else host
        if name.strip("[]").lower() not in LOOPBACK + self.server.service.settings.allow_hosts:
            raise Rejected("不接受这个 Host；经反向代理访问时用 --allow-host 加上机器名", 403)
        origin = self.headers.get("Origin")
        if origin is not None and urlsplit(origin).netloc.lower() != host.lower():
            raise Rejected("拒绝跨站请求", 403)

    def _run(self, body: bytes) -> None:
        u = urlsplit(self.path)
        human = u.path.startswith("/q/")
        try:
            self._guard()
            self._route(self.command, unquote(u.path), parse_qs(u.query), body)
        except Rejected as r:
            self._fail(r, human)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except Exception as x:
            self.log_error("内部错误 %s: %s", type(x).__name__, x)
            self._fail(Rejected("适配服务内部出错，详情见它的日志", 500), human)

    def _route(self, method: str, path: str, query: Dict[str, Any], body: bytes) -> None:
        svc = self.server.service
        if path == "/v1/health" and method == "GET":
            # pricing 为 false 时 hub 会当成服务不可用（fab.rs health_got）；它只表示能接报价，不表示有本地价格
            self._json(200, {"ok": True, "pricing": True, "price_source": "jlc-page", "service": "jlc-adapter", "version": __version__, "site": svc.site.key, "currency": svc.site.currency, "provider": svc.provider.key})
        elif path == "/v1/catalog" and method == "GET":
            self._json(200, catalog.public())
        elif path == "/v1/estimate" and method == "POST":
            self._json(200, svc.estimate(self._parse(body)))
        elif path == "/v1/quotes" and method == "POST":
            self._json(202, svc.submit(body, self.headers.get("Content-Type", "")))
        elif path.startswith("/v1/quotes/"):
            self._quote(method, path[len("/v1/quotes/"):], body)
        elif path.startswith("/q/"):
            self._page(method, path[len("/q/"):], query, body)
        elif path in ("/v1/health", "/v1/catalog", "/v1/estimate", "/v1/quotes"):
            raise Rejected("不支持的请求方法", 405)
        else:
            raise Rejected("没有这个地址", 404)

    @staticmethod
    def _parse(body: bytes) -> Any:
        try:
            return json.loads(body.decode("utf-8"))
        except (ValueError, RecursionError):
            raise Rejected("请求内容不是有效的 JSON") from None

    def _quote(self, method: str, rest: str, body: bytes) -> None:
        svc = self.server.service
        m = re.fullmatch(r"Bearer\s+(\S+)", self.headers.get("Authorization", ""), re.I)
        token = m.group(1) if m else ""
        qid, _, tail = rest.partition("/")
        if tail == "" and method == "GET":
            self._json(200, svc.public(svc.open(qid, token)))
        elif tail == "notes" and method == "POST":
            svc.open(qid, token)  # 先认人，再看内容
            self._json(200, svc.notes(qid, token, self._parse(body)))
        else:
            raise Rejected("没有这个地址", 404)

    def _page(self, method: str, rest: str, query: Dict[str, Any], body: bytes) -> None:
        svc = self.server.service
        qid, _, tail = rest.partition("/")
        if method == "POST" and not tail:
            f = parse_qs(body.decode("utf-8", "replace"), max_num_fields=20)
            token = f.get("t", [""])[0]
            svc.act(qid, token, f.get("action", [""])[0], f.get("tracking", [""])[0])
            self._send(303, b"", "text/html; charset=utf-8", {"Location": f"/q/{quote(qid)}?t={quote(token)}"})
            return
        token = query.get("t", [""])[0]
        if method == "GET" and not tail:
            rec = svc.open(qid, token)
            made, why = svc.plan(rec) if rec["view"] and rec["status"] in ("ready", "expired") else (None, "")
            self._html(200, lambda n: page.render(rec, token, n, made, why, svc.fill_command(rec["id"])))
        elif method == "GET" and tail == "plan.json":
            made, why = svc.plan(svc.open(qid, token))
            if made is None:
                raise Rejected(why, 409)
            self._json(200, made)
        elif method == "GET" and tail.startswith("files/"):
            name, data = svc.download(svc.open(qid, token), tail[len("files/"):])
            self._send(200, data, _TYPES[catalog.ext_of(name)], {"Content-Disposition": f'attachment; filename="{name}"'})  # 名字只含 ASCII 字母数字与连字符
        else:
            raise Rejected("没有这个地址", 404)


def serve(service: Service) -> Tuple[Server, str]:
    """绑定端口并启动后台线程；调用者负责 serve_forever 与关闭。"""
    s = Server(service, service.settings.host, service.settings.port)
    service.start()
    return s, s.url
