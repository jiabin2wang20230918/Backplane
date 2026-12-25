"""按填单计划（plan.py）操作嘉立创 / JLCPCB 网页，做到“停在这里”为止。

它能做的只有计划里那几种动作：打开下单页、把文件放进上传控件、在指定标签下点指定选项、填尺寸和备注。没有“点任意按钮”的能力：
下一步、提交、购物车、付款都由使用者点。遇到登录、验证码、弹窗、旧文件、认不准的控件就停下，说明停在哪一步。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple
from urllib.parse import urlsplit

from . import cdp, config, plan as planning
from .config import SITES, ConfigError
from .forms import FORBIDDEN, FORMS, Form
from .service import Store, with_expiry

# 页面里用的小函数。选项按“标签 → 同一行 → 文字完全一致”去找，不靠序号和坐标；点之前确认它没被别的东西盖住。
_LIB = r"""
const vis=e=>e.getClientRects().length>0&&getComputedStyle(e).visibility!=='hidden';
const txt=e=>((e&&e.innerText)||'').replace(/\s+/g,' ').trim();
const cls=e=>(e.getAttribute('class')||'').split(/\s+/);
const on=e=>cls(e).some(c=>c==='cur'||c==='checked'||c==='is-active'||/-checked$/.test(c));
const off=e=>e.disabled||cls(e).some(c=>/disab/.test(c));
const same=(t,w)=>t===w||t.replace(/\s*[（(].*$/,'')===w||t.replace(/\s+New$/,'')===w;
const OPT='button,.ant-radio-button-wrapper';
const rows=name=>{let a=[...document.querySelectorAll('label,[class*="label" i]')].filter(e=>vis(e)&&txt(e)===name);
  a=a.filter(e=>!a.some(o=>o!==e&&o.contains(e)));const all=[...new Set(a.map(e=>e.parentElement))].map(r=>({r,l:a.filter(e=>e.parentElement===r)[0]}));
  const live=all.filter(x=>[...x.r.querySelectorAll(OPT+',input,textarea')].some(e=>!x.l.contains(e)));return live.length?live:all;};  // 只读的汇总表里也有同名标签
const opts=(x,list)=>{let a=[...x.r.querySelectorAll(OPT)].filter(e=>!x.l.contains(e));
  if(list)a=[...document.querySelectorAll(list)].flatMap(u=>[...u.querySelectorAll('button')]);return a.filter(vis);};
const hit=e=>{e.scrollIntoView({block:'center',inline:'center',behavior:'instant'});const r=e.getBoundingClientRect();
  const t=document.elementFromPoint(r.left+r.width/2,r.top+r.height/2);return !!t&&e.contains(t);};
const near=i=>{let e=i,t='';for(let k=0;k<7&&e.parentElement&&!t;k++){e=e.parentElement;t=txt(e);}return t;};
const slot=role=>{const want={gerber:/gerber|PCB\s*文件/i,bom:/bom/i,cpl:/cpl|坐标|centroid|pick/i};
  return [...document.querySelectorAll('input[type=file]')].filter(i=>{const t=near(i);
    return t&&t.length<=300&&want[role].test(t)&&!Object.keys(want).some(o=>o!==role&&want[o].test(t));});};
"""


def _js(body: str, *args: Any) -> str:
    return "(()=>{" + _LIB + "return (" + body + ")(" + ",".join(json.dumps(a, ensure_ascii=False) for a in args) + ")})()"


_STATE = r"""()=>{const dialog=[...document.querySelectorAll('.el-dialog__wrapper,.el-message-box__wrapper,.ant-modal-wrap,[aria-modal="true"]')].filter(e=>vis(e)&&txt(e));
  const cap=[...document.querySelectorAll('iframe,div')].filter(e=>vis(e)&&/geetest|captcha|nc_wrapper|yidun/i.test((e.id||'')+' '+(e.getAttribute('class')||'')+' '+(e.src||''))&&e.getBoundingClientRect().height>30);
  const login=[...document.querySelectorAll('a,button,span,div')].some(e=>e.children.length===0&&vis(e)&&/^(Sign In|登录)$/i.test(txt(e)));
  return {url:location.href,ready:document.readyState,dialog:dialog.length?txt(dialog[0]).slice(0,60)||'（没有文字）':'',captcha:cap.length>0||/请完成.{0,6}验证|拖动.{0,4}滑块/.test(txt(document.body)),login}}"""
_READ = r"""(name,open,list)=>{const a=rows(name);if(a.length!==1)return {rows:a.length};const x=a[0];
  const t=open?x.r.querySelector(open):null;const o=opts(x,'').filter(e=>!(list&&e.closest(list)));
  return {rows:1,now:t?(t.value!==undefined?t.value:txt(t)):o.filter(on).map(txt).join('、'),options:o.map(e=>({text:txt(e),on:on(e),off:!!off(e)})),
    inputs:[...x.r.querySelectorAll('input,textarea')].filter(e=>vis(e)&&!['radio','checkbox','file'].includes(e.type)).map(e=>({value:e.value,ro:e.readOnly}))}}"""
_OPEN = r"""(name,open)=>{const a=rows(name);if(a.length!==1)return 'gone';const t=a[0].r.querySelector(open);if(!t)return 'gone';if(!hit(t))return 'covered';t.click();return 'ok'}"""
_CHOOSE = r"""(name,want,list,ban)=>{const a=rows(name);if(a.length!==1)return 'gone';const o=opts(a[0],list).filter(e=>same(txt(e),want));if(o.length!==1)return o.length?'many':'gone';
  const e=o[0];if(new RegExp(ban,'i').test(name)||new RegExp(ban,'i').test(txt(e)))return 'forbidden';if(off(e))return 'off';if(!hit(e))return 'covered';if(!on(e)||list)e.click();return 'ok'}"""
_FOCUS = r"""(name,i)=>{const a=rows(name);if(a.length!==1)return 'gone';const e=[...a[0].r.querySelectorAll('input,textarea')].filter(e=>vis(e)&&!['radio','checkbox','file'].includes(e.type))[i];
  if(!e||e.readOnly)return 'gone';if(!hit(e))return 'covered';e.focus();return document.activeElement===e?'ok':'gone'}"""
_SLOT = r"""(role,kinds)=>{const a=slot(role);const name=t=>(t.match(new RegExp('[^\\s/\\\\:：（）()]+\\.('+kinds+')(?![a-z])','i'))||[''])[0];
  return {n:a.length,used:a.some(i=>i.files.length>0),accept:a.length===1?a[0].accept:'',file:a.length===1?name(near(a[0])):'',page:name(txt(document.body))}}"""

_OLD_ORDER = re.compile(r"[?&](\w*order\w*(id|no|code)|edit\w*|modify\w*|copy\w*|reorder\w*)=|/(edit|modify|copy|reorder)", re.I)  # 地址像是在改旧订单
_LEFT = {"gone": "页面上没有唯一对应的选项", "many": "页面上有不止一个这样的选项", "off": "页面不允许选这一项", "forbidden": "属于不自动操作的内容"}


class Stopped(Exception):
    """停下来交给使用者；处理好后可以从同一步再试。"""


class Quit(Exception):
    """使用者选择不再自动填。"""


class Filler:
    def __init__(self, browser: cdp.Browser, form: Form, ask: Callable[[str], str], say: Callable[[str], None] = print, pause: float = 1.0, local: bool = False):
        self.browser, self.form, self.ask, self.say, self.pause = browser, form, ask, say, pause
        self.local = local  # 只给测试用：允许 http 的本机样例页
        self.page: Optional[cdp.Page] = None
        self.done: List[Dict[str, Any]] = []
        self.left: List[str] = []
        self.before = ""  # 上传之前页面上的层数，用来看出网站从文件里认出了什么

    # ---- 主流程 ----

    def run(self, steps: List[Dict[str, Any]], undecided: Sequence[Dict[str, Any]] = ()) -> None:
        """做到 stop 为止。浏览器留给使用者，由调用者等它关闭。"""
        for i, s in enumerate(steps, 1):
            name = f"第 {i}/{len(steps)} 步 {planning.describe(s)}"
            if s["do"] == "stop":
                self._report(s, undecided)
                return
            if s["do"] == "human":
                self.say(f"\n{name}")
                self._wait("做完后按回车继续，输入 q 结束自动填写：")
                continue
            while True:
                try:
                    self.say(name)
                    getattr(self, "_" + s["do"])(s)
                    break
                except Stopped as x:
                    self.say(f"  停在这一步：{x}")
                    skip = s["do"] == "upload"
                    if self._wait("  在浏览器里处理好后按回车重试这一步" + ("；自己上传、跳过这一步输入 s" if skip else "") + "；输入 q 结束自动填写：") == "s" and skip:
                        self.left.append(f"{s['name']}：没有自动上传，由你自己上传（{s['path']}）")
                        break

    def _wait(self, prompt: str) -> str:
        said = self.ask(prompt).strip().lower()
        if said in ("q", "quit", "exit"):
            raise Quit()
        return said

    def _report(self, s: Dict[str, Any], undecided: Sequence[Dict[str, Any]]) -> None:
        for x in self.done:  # 选后面的项时，网站可能改掉前面的
            now = self._read(x["label"])["now"]
            if not _same(now, x["option"]):
                self.left.append(f"{x['label']}：选过 {x['option']}，现在页面{'显示 ' + now if now else '上没有这个值了'}")
        if self.left:
            self.say("\n没有填上或对不上，请自己处理：")
            for t in self.left:
                self.say(f"  - {t}")
        if undecided:
            self.say("\n要你决定的项（括号里是网站自己的预选值，不是我们填的）：")
            for x in undecided:
                now = self._read(x["site_label"])["now"] if x["site_label"] else ""
                self.say(f"  - {x['site_label'] or x['name']}" + (f"（{now}）" if now else "") + (f"：{x['why']}" if x["why"] else ""))
        self.say(f"\n停在这里：{s['text']}")

    # ---- 每一步之前 ----

    def _ready(self) -> Dict[str, Any]:
        """确认当前页就是能动手的下单页；登录、验证码、弹窗、结算页一律停下。"""
        pages = [t for t in self.browser.pages() if self._ours(t["url"])]
        if self.page is None or self.page.target not in [t["targetId"] for t in pages] or len(pages) > 1:
            found = [self.page if self.page and self.page.target == t["targetId"] else self.browser.attach(t["targetId"]) for t in pages]
            if len(found) > 1:
                found = [p for p in found if p.eval("document.visibilityState") == "visible"]
            if len(found) != 1:
                raise Stopped("找不到唯一的下单页面，请只留一个下单页并让它显示在最前面" if found or pages else "浏览器里没有打开本站的页面")
            self.page = found[0]
        try:
            v = self.page.eval(_js(_STATE))
        except cdp.BrowserError as e:
            if self.browser.closed.is_set():
                raise
            raise Stopped(f"页面还没准备好（{e}）") from None
        u = urlsplit(v["url"])
        if not self._ours(v["url"]):
            raise Stopped(f"当前页面不在本站（{u.hostname}）")
        if (u.hostname or "").startswith("passport.") or re.search(r"/(login|signin)\b", u.path, re.I):
            raise Stopped("需要登录，请你自己登录")
        if re.search(r"checkout|shopping-?cart|/pay|payment|cashier", u.path + u.fragment, re.I):
            raise Stopped("页面已经到了购物车或付款环节，不再操作")
        if v["captcha"]:
            raise Stopped("出现了验证码，请你自己完成")
        if v["dialog"]:
            raise Stopped(f"有弹窗挡着：{v['dialog']}")
        return v

    def _ours(self, url: str) -> bool:
        u = urlsplit(url)
        host = (u.hostname or "").lower()
        return (u.scheme == "https" or self.local) and any(host == h or host.endswith("." + h) for h in self.form.hosts)

    def _read(self, label: str) -> Dict[str, Any]:
        """这一行现在的样子；读不到时 rows 不是 1。"""
        blank = {"rows": 0, "now": "", "options": [], "inputs": []}
        if self.page is None:
            return blank
        open_, list_ = self.form.dropdowns.get(label, ("", ""))
        return {**blank, **self.page.eval(_js(_READ, label, open_, list_))}

    # ---- 动作 ----

    def _open(self, s: Dict[str, Any]) -> None:
        if not self._ours(s["url"]):
            raise planning.PlanError(f"计划里的地址不在本站：{s['url']}")
        self.page = self.browser.attach(self.browser.pages()[0]["targetId"])
        self.page.go(s["url"])
        ready = self.form.smt_labels[1] if s["url"] == self.form.smt_url else self.form.fields["layers"][0]
        for _ in range(60):  # 单页应用还要自己取数据，等到表单出现
            time.sleep(self.pause / 2)
            if self.page.eval("document.readyState") != "loading" and self._read(ready)["rows"]:
                break
        time.sleep(self.pause * 2)
        self.before = self._read(self.form.fields["layers"][0])["now"]

    def _upload(self, s: Dict[str, Any]) -> None:
        v = self._ready()
        gerber = s["role"] == "gerber"
        if v["login"]:
            raise Stopped("页面显示还没有登录，请先登录再上传，免得草稿丢失")
        if gerber and _OLD_ORDER.search(v["url"]):
            raise Stopped("这个页面像是在修改或复制已有订单，请打开一张空白的新订单")
        kinds = "zip|rar" if gerber else "csv|xlsx?"
        box = self.page.eval(_js(_SLOT, s["role"], kinds))  # type: ignore[union-attr]
        old = box["file"] or (box["page"] if gerber or box["page"] == s["name"] else "")
        if box["n"] != 1:
            raise Stopped(f"页面上没有唯一的 {s['role'].upper()} 上传控件（找到 {box['n']} 个）；请走到能上传它的那一步")
        if box["used"] or old:
            raise Stopped(f"页面上已经有文件{'：' + old if old else ''}，不覆盖；请换一张空白的新订单，或自己先处理旧文件")
        if box["accept"] and Path(s["name"]).suffix.lower() not in box["accept"].lower() and "*" not in box["accept"]:
            raise Stopped(f"这个上传控件只收 {box['accept']}，与 {s['name']} 不符")
        verify(s)
        self.page.set_file(_js("role=>slot(role)[0]", s["role"]), s["path"])  # type: ignore[union-attr]
        stem = Path(s["name"]).stem
        for _ in range(180):
            time.sleep(self.pause)
            if self.page.eval(_js("t=>txt(document.body).includes(t)", stem)):  # type: ignore[union-attr]
                time.sleep(self.pause * 3)  # 等解析结果写进表单
                self.say(f"  已上传，页面上能看到 {stem}")
                return
        self.left.append(f"{s['name']}：放进了上传控件，但页面没有显示文件名，请确认它有没有传上去")
        self.say("  页面没有显示文件名，不重复上传，请你确认")

    def _choose(self, s: Dict[str, Any]) -> None:
        self._ready()
        label, want = s["label"], s["option"]
        if FORBIDDEN.search(label) or FORBIDDEN.search(want):
            raise planning.PlanError(f"不允许自动操作：{label} / {want}")
        v = self._read(label)
        if v["rows"] != 1:
            return self._leave(s, "页面上没有这一项" if not v["rows"] else "页面上有不止一个同名的项")
        if _same(v["now"], want):
            self.done.append(s)
            return self.say("  已经是这个值")
        if label == self.form.fields["layers"][0] and v["now"] != self.before:  # 不是网站的初始值：它从文件里认出了别的层数，或者你改过
            return self._leave(s, f"页面已经变成 {v['now']}，与计划不符；没有改它，请先查清")
        open_, list_ = self.form.dropdowns.get(label, ("", ""))
        if open_:
            self._act(self.page.eval(_js(_OPEN, label, open_)), s)  # type: ignore[union-attr]
            time.sleep(self.pause)
        got = self.page.eval(_js(_CHOOSE, label, want, list_, FORBIDDEN.pattern))  # type: ignore[union-attr]
        if got == "covered":
            raise Stopped(f"{label} 的选项被别的内容挡住了")
        if got != "ok":
            return self._leave(s, _LEFT[got])
        time.sleep(self.pause)
        now = self._read(label)["now"]
        if not _same(now, want):
            return self._leave(s, f"点了但页面没有选中，现在是 {now or '空'}")
        self.done.append(s)
        self.say("  已选")

    def _act(self, got: str, s: Dict[str, Any]) -> None:
        if got != "ok":
            raise Stopped(f"{s['label']} 的控件{'被别的内容挡住了' if got == 'covered' else '找不到'}")

    def _leave(self, s: Dict[str, Any], why: str) -> None:
        self.left.append(f"{s['label']}" + (f" 应为 {s['option']}" if s.get("option") else "") + f"：{why}")
        self.say(f"  没有填：{why}")

    def _size(self, s: Dict[str, Any]) -> None:
        self._ready()
        v = self._read(s["label"])
        boxes, unit = v["inputs"][:2], self.form.size_unit_mm
        if v["rows"] != 1 or len(boxes) != 2:
            return self._leave(s, "页面上没有这一项")
        if len(v["inputs"]) > 2 and v["inputs"][2]["value"] != "mm":  # JLCPCB 可以切换成 inch
            return self._leave(s, "页面的单位不是 mm，请自己核对尺寸")
        want = [x / unit for x in s["mm"]]
        if all(not x["value"] for x in boxes):
            for i, x in enumerate(want):
                self._type_into(s, i, f"{x:g}")
            boxes = self._read(s["label"])["inputs"][:2]
        try:
            now = [float(x["value"]) for x in boxes]
        except ValueError:
            return self._leave(s, f"读不懂页面上的尺寸：{' × '.join(x['value'] for x in boxes)}")
        if max(abs(a - b) * unit for a, b in zip(sorted(now), sorted(want))) > 0.5:
            return self._leave(s, f"页面上是 {now[0]:g} × {now[1]:g}，Gerber 实测 {want[0]:g} × {want[1]:g}；没有改它，请先查清")
        self.say("  尺寸一致")

    def _type(self, s: Dict[str, Any]) -> None:
        self._ready()
        v = self._read(s["label"])
        if v["rows"] != 1 or len(v["inputs"]) != 1:
            return self._leave(s, "页面上没有这一项，请自己粘贴制造备注")
        if v["inputs"][0]["value"]:
            return self._leave(s, "里面已经有内容，没有覆盖")
        self._type_into(s, 0, s["text"])
        if self._read(s["label"])["inputs"][0]["value"].strip() != s["text"].strip():
            return self._leave(s, "填进去的内容不完整，请自己核对")
        self.say("  已填写")

    def _type_into(self, s: Dict[str, Any], i: int, value: str) -> None:
        self._act(self.page.eval(_js(_FOCUS, s["label"], i)), s)  # type: ignore[union-attr]
        self.page.call("Input.insertText", {"text": value})  # type: ignore[union-attr]
        self.page.eval("document.activeElement.blur()")  # type: ignore[union-attr]
        time.sleep(self.pause / 2)


def _same(now: str, want: str) -> bool:
    return now == want or re.sub(r"\s*[（(].*$", "", now) == want or re.sub(r"\s+New$", "", now) == want


def verify(s: Dict[str, Any]) -> None:
    """上传前最后一刻再对一次摘要：传出去的必须就是计划里的那个文件。"""
    try:
        digest = hashlib.sha256(Path(s["path"]).read_bytes()).hexdigest()
    except OSError as e:
        raise planning.PlanError(f"要上传的文件不见了或读不了：{s['path']}（{e.strerror}）") from None
    if digest != s["sha256"]:
        raise planning.PlanError(f"文件在生成计划之后变了：{s['path']}")


# ---- 命令行 ----

def load_quote(settings: config.Settings, qid: str) -> Tuple[Dict[str, Any], Path]:
    root = settings.data_dir / "quotes"
    if not root.is_dir():
        raise planning.PlanError(f"没有找到报价数据：{root}（适配服务用了别的 --data-dir 时，这里也要加上）")
    store = Store(settings.data_dir)
    if qid == "latest":
        recs = [r for r in map(store.read, store.ids()) if r]
        if not recs:
            raise planning.PlanError("还没有任何报价")
        qid = max(recs, key=lambda r: r["created"])["id"]
    rec = store.read(qid)
    if rec is None:
        raise planning.PlanError(f"没有这份报价：{qid}")
    return with_expiry(rec, time.time(), settings.quote_ttl_days), store.dir(qid)


def main(argv: Optional[Sequence[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    p = argparse.ArgumentParser(prog="jlc-adapter fill", description="把一份本地报价变成嘉立创 / JLCPCB 的填单计划；加上 upload 才会打开浏览器上传和填写。从不提交订单，也不付款。")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name, about in (("list", "列出本机的报价"), ("plan", "只生成填单计划，不联网"), ("upload", "打开浏览器，上传文件并填写表单，停在提交之前")):
        c = sub.add_parser(name, help=about, description=about)
        c.add_argument("--data-dir", help="适配服务的数据目录，默认与服务相同")
        if name == "list":
            continue
        c.add_argument("quote", help="报价编号 q_…，或 latest")
        c.add_argument("--site", choices=sorted(SITES), help="换成另一个站点；默认用报价的站点")
        if name == "plan":
            c.add_argument("--json", action="store_true", help="输出 JSON")
        else:
            c.add_argument("--board", help="板名；报价里不止一块板时必填")
            c.add_argument("--stage", choices=("pcb", "smt"), default="pcb", help="国内站的贴片要等 PCB 订单审核通过后单独做：smt（默认 pcb）")
            c.add_argument("--browser", default="", help="Chrome 系浏览器的可执行文件（环境变量 JLC_ADAPTER_BROWSER）")
    a = p.parse_args(argv)
    try:
        settings = config.load(["--data-dir", a.data_dir] if a.data_dir else [])
        if a.cmd == "list":
            return _list(settings)
        rec, folder = load_quote(settings, a.quote)
        made = planning.build(rec, folder, a.site or "")
        if a.cmd == "plan":
            print(json.dumps(made, ensure_ascii=False, indent=2) if a.json else planning.text(made))
            return 0
        return upload(made, a.board, a.stage, a.browser)
    except (planning.PlanError, ConfigError, cdp.BrowserError) as e:
        print(f"没有完成：{e}", file=sys.stderr)
        return 1


def _list(settings: config.Settings) -> int:
    root = settings.data_dir / "quotes"
    store = Store(settings.data_dir) if root.is_dir() else None
    recs = [with_expiry(r, time.time(), settings.quote_ttl_days) for r in map(store.read, store.ids()) if r] if store else []
    for r in sorted(recs, key=lambda r: -r["created"]):
        print(f"{r['id']}  {time.strftime('%Y-%m-%d %H:%M', time.localtime(r['created']))}  {SITES[r['site']].name}  {r['status']}  {(r['view'] or {}).get('title', '')}")
    if not recs:
        print(f"还没有任何报价（{root}）")
    return 0


def pick(made: Dict[str, Any], board: Optional[str], stage: str) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """要执行的板和步骤；不能执行时说明原因。"""
    if made["blockers"]:
        raise planning.PlanError("还不能上传：" + "；".join(made["blockers"]))
    boards = [b for b in made["boards"] if board is None or b["name"] == board]
    if len(boards) != 1:
        raise planning.PlanError(f"{'没有这块板' if board else '报价里不止一块板'}，请用 --board 指定：{'、'.join(b['name'] for b in made['boards'])}")
    b = boards[0]
    if not b["automatic"]:
        raise planning.PlanError(f"{b['name']} 不是普通 FR-4 硬板，自动填写还没有做这种板材的表单；请照计划自己填")
    if stage not in b["runs"]:
        raise planning.PlanError("这块板不贴片，没有 smt 这一步" if not b["assemble"] else f"{made['site_name']}的贴片和 PCB 在同一张单里，用默认的 --stage pcb 就会接着做")
    return b, b["runs"][stage]


def upload(made: Dict[str, Any], board: Optional[str], stage: str, browser: str) -> int:
    planning.validate(made)
    b, steps = pick(made, board, stage)
    executable = cdp.find_browser(browser)
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise planning.PlanError("真正上传要由你在终端里运行并确认；这里不是终端，什么也没有做")
    print(planning.text({**made, "boards": [{**b, "runs": {stage: steps}}]}))
    names = "、".join(s["name"] for s in steps if s["do"] == "upload")
    print(f"\n接下来会打开一个空白的浏览器窗口，把 {names} 上传到{made['site_name']}并填写表单。不会提交订单，也不会付款。")
    if input(f"确认上传就输入 {made['site_host']}：").strip().lower() != made["site_host"]:
        print("没有确认，什么也没有做。")
        return 1
    form = FORMS[made["site"]]
    fields = b["smt_fields"] if stage == "smt" else b["fields"] + ([] if form.smt_url else b["smt_fields"])
    return drive(cdp.Browser(executable), form, steps, [x for x in fields if x["status"] != planning.FILL])


def drive(browser: cdp.Browser, form: Form, steps: List[Dict[str, Any]], undecided: Sequence[Dict[str, Any]]) -> int:
    """跑完步骤，然后一直等到使用者关掉浏览器，再删掉临时配置。"""
    code = 0
    try:
        try:
            Filler(browser, form, input).run(steps, undecided)
        except (Quit, EOFError):
            print("\n不再自动填写，页面留给你。")
        except planning.PlanError as e:
            code = 1
            print(f"\n没有完成：{e}。页面留给你。")
        print("\n核对、提交和付款请在这个浏览器窗口里完成。全部做完后关掉窗口；在这里按 Ctrl-C 也会关掉它。登录状态随后删除。", flush=True)
        while not browser.closed.wait(1) and browser.pages():  # macOS 上关掉窗口不等于退出
            pass
    except KeyboardInterrupt:
        print("\n正在关闭浏览器。")
    except cdp.BrowserError as e:
        if not browser.closed.is_set():
            code = 1
            print(f"\n没有完成：{e}", file=sys.stderr)
        else:
            print("\n浏览器已经关闭。")
    finally:
        browser.close()
    return code


if __name__ == "__main__":
    sys.exit(main())
