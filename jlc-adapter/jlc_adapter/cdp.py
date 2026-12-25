"""用标准库驱动本机 Chrome：DevTools 协议走一对管道（--remote-debugging-pipe），不监听端口，别的程序连不进来。

每次用一个全新的临时配置目录，关掉即删，所以不会留下登录状态；也因此看不到使用者平时浏览器里的账号。
管道一断 Chrome 就会退出，调用者要一直开着，直到使用者自己关掉浏览器。
"""
from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

# 新进程里把管道搬到 Chrome 固定读写的 3 号和 4 号，再换成 Chrome 本身
_EXEC = "import os,sys;r,w=int(sys.argv[1]),int(sys.argv[2]);os.dup2(r,3);os.dup2(w,4);os.close(r);os.close(w);os.execv(sys.argv[3],sys.argv[3:])"
_MAC = ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/Applications/Chromium.app/Contents/MacOS/Chromium",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge")
_LINUX = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge")


class BrowserError(Exception):
    """浏览器用不了、没有应答或已被关掉。"""


def find_browser(chosen: str = "", env: Mapping[str, str] = os.environ, platform: str = sys.platform) -> str:
    """Chrome 系浏览器的可执行文件；找不到时说明怎么办。"""
    if platform.startswith("win"):
        raise BrowserError("自动上传填单目前只支持 macOS 和 Linux；Windows 上请用 plan 生成计划，照着手工填写")
    named = chosen or env.get("JLC_ADAPTER_BROWSER", "")
    if named:
        found = shutil.which(str(Path(named).expanduser()))
        if not found:
            raise BrowserError(f"指定的浏览器打不开：{named}")
        return found
    for c in (_MAC if platform == "darwin" else _LINUX):
        found = shutil.which(c)
        if found:
            return found
    raise BrowserError("没有找到 Google Chrome、Chromium 或 Edge。装一个，或用 --browser 指定可执行文件；不装也能用 plan 生成计划，照着手工填写")


class Browser:
    def __init__(self, executable: str, headless: bool = False, extra: List[str] = []):  # noqa: B006 - 只读
        import fcntl  # 只有 POSIX 有；Windows 在 find_browser 就停了
        self.profile = tempfile.mkdtemp(prefix="jlc-adapter-browser-")
        self._pending: Dict[int, "queue.Queue[Dict[str, Any]]"] = {}
        self._id, self._lock, self.closed = 0, threading.Lock(), threading.Event()
        in_r, in_w = os.pipe()
        out_r, out_w = os.pipe()
        r, w = fcntl.fcntl(in_r, fcntl.F_DUPFD, 10), fcntl.fcntl(out_w, fcntl.F_DUPFD, 10)
        args = [executable, "--remote-debugging-pipe", f"--user-data-dir={self.profile}", "--no-first-run", "--no-default-browser-check",
                "--password-store=basic", "--use-mock-keychain", "--disable-sync", *(["--headless=new"] if headless else []), *extra, "about:blank"]
        try:
            # 新会话：在终端按 Ctrl-C 只到本程序，不会先把浏览器打断
            self.proc = subprocess.Popen([sys.executable, "-I", "-c", _EXEC, str(r), str(w), *args], pass_fds=(r, w), stdin=subprocess.DEVNULL,
                                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        except OSError as e:
            os.close(in_w)
            os.close(out_r)
            shutil.rmtree(self.profile, ignore_errors=True)
            raise BrowserError(f"浏览器没能启动：{e}") from None
        finally:
            for fd in (in_r, out_w, r, w):
                os.close(fd)
        self._in, self._out = os.fdopen(in_w, "wb", buffering=0), os.fdopen(out_r, "rb", buffering=0)
        threading.Thread(target=self._read, name="cdp", daemon=True).start()
        try:
            self.call("Browser.getVersion", timeout=30)
        except BrowserError:
            self.close()
            raise

    def _read(self) -> None:
        buf = b""
        try:
            while True:
                data = self._out.read(1 << 16)
                if not data:
                    break
                buf += data
                *whole, buf = buf.split(b"\0")
                for raw in whole:
                    m = json.loads(raw)
                    waiting = self._pending.get(m.get("id", 0))
                    if waiting:
                        waiting.put(m)
        except (OSError, ValueError):
            pass
        self._out.close()
        self.closed.set()

    def call(self, method: str, params: Optional[Dict[str, Any]] = None, session: str = "", timeout: float = 20) -> Dict[str, Any]:
        answer: "queue.Queue[Dict[str, Any]]" = queue.Queue()
        with self._lock:
            self._id += 1
            n = self._id
            self._pending[n] = answer
            data = json.dumps({"id": n, "method": method, "params": params or {}, **({"sessionId": session} if session else {})}).encode() + b"\0"
            try:
                while data:
                    data = data[self._in.write(data):]
            except (OSError, ValueError):
                self._pending.pop(n, None)
                raise BrowserError("浏览器已经关闭") from None
        end = time.monotonic() + timeout
        try:
            while True:
                try:
                    m = answer.get(timeout=0.2)
                    break
                except queue.Empty:
                    if self.closed.is_set():
                        raise BrowserError("浏览器已经关闭") from None
                    if time.monotonic() > end:
                        raise BrowserError(f"浏览器 {timeout:g} 秒没有应答（{method}）") from None
        finally:
            self._pending.pop(n, None)
        if "error" in m:
            raise BrowserError(f"浏览器拒绝了 {method}：{m['error'].get('message', '')}")
        return m.get("result", {})

    def pages(self) -> List[Dict[str, Any]]:
        return [t for t in self.call("Target.getTargets")["targetInfos"] if t["type"] == "page"]

    def attach(self, target: str) -> "Page":
        return Page(self, self.call("Target.attachToTarget", {"targetId": target, "flatten": True})["sessionId"], target)

    def close(self) -> None:
        """关掉浏览器并删掉临时配置（含登录状态）。只碰自己启动的这个进程。"""
        try:
            self._in.close()
        except OSError:
            pass
        try:
            self.proc.wait(10)
        except subprocess.TimeoutExpired:
            self.proc.terminate()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        for _ in range(20):  # 子进程可能还在写最后几个文件
            shutil.rmtree(self.profile, ignore_errors=True)
            if not os.path.exists(self.profile):
                return
            time.sleep(0.1)


class Page:
    def __init__(self, browser: Browser, session: str, target: str):
        self.browser, self.session, self.target = browser, session, target

    def call(self, method: str, params: Optional[Dict[str, Any]] = None, timeout: float = 20) -> Dict[str, Any]:
        return self.browser.call(method, params, self.session, timeout)

    def go(self, url: str) -> None:
        r = self.call("Page.navigate", {"url": url}, timeout=60)
        if r.get("errorText"):
            raise BrowserError(f"打不开 {url}：{r['errorText']}")

    def eval(self, expression: str) -> Any:
        r = self.call("Runtime.evaluate", {"expression": expression, "returnByValue": True, "awaitPromise": True})
        if "exceptionDetails" in r:
            d = r["exceptionDetails"]
            raise BrowserError("页面脚本出错：" + str(d.get("exception", {}).get("description") or d.get("text"))[:300])
        return r["result"].get("value")

    def set_file(self, expression: str, path: str) -> None:
        """`expression` 得到一个 <input type=file>；把本地文件放进去，等同于使用者在选择框里选中它。"""
        r = self.call("Runtime.evaluate", {"expression": expression})
        node = r.get("result", {}).get("objectId")
        if not node:
            raise BrowserError("找不到上传控件")
        self.call("DOM.setFileInputFiles", {"files": [path], "objectId": node}, timeout=60)
