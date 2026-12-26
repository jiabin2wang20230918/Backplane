#!/usr/bin/env python3
"""The JLC order adapter as a build ships it: jlc-adapter/ and its own Python, in one folder beside the hub.

  scripts/jlc-adapter.py build DEST [--target T]   make DEST (a build's jlc-adapter/) for T, this machine's when not given
  scripts/jlc-adapter.py check DEST [--target T]   what `build` checks at its end, on a folder already made
  scripts/jlc-adapter.py pin [--release R --python V]   fetch every target's Python of that release, check it, and write its sha256 to the lock

DEST holds run.py, price.py, fill.py, jlc_adapter/ and skills/ as in the repository (no tests), and python/: the pinned CPython of
deploy/jlc-adapter-python.lock.json (python-build-standalone, `install_only_stripped`), so nothing of the machine's Python is needed. The hub
(native/host/src/settings/jlc_adapter.rs) starts python/bin/python3, on Windows python/python.exe.

The archive is used only when it has the lock's sha256; a target with none pinned is refused. The updater takes no link of either kind and no
name with a colon (update/run.rs members_ok, check_tree), so none is made here. With MACOS_SIGN_IDENTITY set, python/'s programs are signed as
the build's others are (release.yml). Python 3.9 or later; curl fetches.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

ROOT = Path(__file__).resolve().parent.parent
LOCK = ROOT / "deploy" / "jlc-adapter-python.lock.json"
SOURCE = ROOT / "jlc-adapter"
NOT_SHIPPED = ("tests", "python", "HUB_INTEGRATION.md", "__pycache__", "*.pyc", ".DS_Store")
SHIPPED = ("run.py", "price.py", "fill.py", "jlc_adapter/__main__.py", "skills/jlc-live-quote/SKILL.md", "skills/jlc-pcb-smt/scripts/check_bom_cpl.py")
# what the adapter never uses, by its path under python/ (the standard library's folder is written `std` here)
NOT_USED_TOP = {"include", "share", "libs", "tcl", "Scripts"}
NOT_USED_STD = {"test", "idlelib", "tkinter", "turtledemo", "ensurepip", "lib2to3", "site-packages", "turtle.py"}
NOT_USED_FILE = re.compile(r"(?i)(\.pyc|\.pdb|/(_tkinter|_test\w*|_ctypes_test|_xxtestfuzz|xxlimited\w*)\.[^/]*|/(tcl|tk)\d+t?\.dll)$")
MACHO = (b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe")


class Refused(Exception):
    """Nothing usable was made; the text says why."""


def host() -> str:
    system = {"Darwin": "darwin", "Linux": "linux", "Windows": "windows"}.get(platform.system(), platform.system().lower())
    machine = {"arm64": "arm64", "aarch64": "arm64", "x86_64": "x64", "amd64": "x64"}.get(platform.machine().lower(), platform.machine().lower())
    return f"{system}-{machine}"


def interpreter(target: str) -> str:
    return "python/python.exe" if target.startswith("windows") else "python/bin/python3"


def read_lock(path: Path) -> Dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def entry(lock: Dict[str, Any], target: str) -> Dict[str, str]:
    if target not in lock["targets"]:
        raise Refused(f"no Python is named for {target} (there is one for {', '.join(lock['targets'])})")
    return lock["targets"][target]


def file_name(lock: Dict[str, Any], target: str) -> str:
    return f"cpython-{lock['python']}+{lock['release']}-{entry(lock, target)['triple']}-install_only_stripped.tar.gz"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def default_cache() -> Path:
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "backplane" / "jlc-adapter-python"


def download(lock: Dict[str, Any], name: str, to: Path) -> None:
    url = f"{lock['source']}/{lock['release']}/{name.replace('+', '%2B')}"
    print(f"jlc-adapter: fetching {name}", file=sys.stderr)
    to.parent.mkdir(parents=True, exist_ok=True)
    part = to.with_name(to.name + ".part")
    r = subprocess.run(["curl", "-fsSL", "--retry", "3", "--proto", "=https", "--proto-redir", "=https", "-o", str(part), url])
    if r.returncode != 0:
        part.unlink(missing_ok=True)
        raise Refused(f"could not fetch {url} (curl {r.returncode})")
    os.replace(part, to)


def archive(lock: Dict[str, Any], target: str, cache: Path) -> Path:
    """The pinned archive, from the cache or its release; never one that does not match its sha256."""
    want, name = entry(lock, target)["sha256"], file_name(lock, target)
    if not re.fullmatch(r"[0-9a-f]{64}", want):
        raise Refused(f"no sha256 is pinned for {target} in {LOCK.name}: run `python3 scripts/jlc-adapter.py pin` on a machine with network access and commit the lock")
    path = cache / name
    if not path.is_file() or sha256(path) != want:
        download(lock, name, path)
    got = sha256(path)
    if got != want:
        path.unlink()
        raise Refused(f"{name} does not match its pinned sha256 (got {got}, want {want})")
    return path


def kept(name: str) -> Optional[str]:
    """Where a file of the archive goes under python/, or None when it is left out. `name` starts with the archive's own `python/`."""
    parts = name.split("/")
    if parts[0] != "python" or len(parts) < 2 or parts[1] in NOT_USED_TOP or "__pycache__" in parts or NOT_USED_FILE.search(name):
        return None
    rel = parts[1:]
    if rel[0] == "bin":  # the one real program; python and python3 are links to it
        return "bin/python3" if len(rel) == 2 and re.fullmatch(r"python3\.\d+", rel[1]) else None
    if rel[0] == "lib":  # beside the standard library only libpython, which the program may load by its full name
        if len(rel) == 2:
            return "/".join(rel) if rel[1].startswith("libpython") else None
        if not re.fullmatch(r"python3\.\d+", rel[1]):
            return None
        std = rel[2:]
    else:
        std = rel[1:] if rel[0] == "Lib" else []
    if std and (std[0] in NOT_USED_STD or std[0].startswith("config-")):
        return None
    return "/".join(rel)


def unpack(path: Path, dest: Path) -> None:
    """Only plain files, each read out and written here: no path of the archive's reaches the disk unchecked, and no link is made."""
    with tarfile.open(path, "r:gz") as tar:
        for m in tar:
            name = m.name[2:] if m.name.startswith("./") else m.name
            to = kept(name)
            if to is None or m.isdir():
                continue
            if m.issym() or m.islnk():
                if to.startswith("lib/libpython") or to == "bin/python3":
                    continue
                raise Refused(f"{path.name} holds a link where a file was expected: {name}")
            if not m.isfile() or any(p in ("", ".", "..") for p in to.split("/")) or re.search(r'[:\\\x00-\x1f]', to):
                raise Refused(f"{path.name} holds something that cannot be shipped: {name!r}")
            out = dest.joinpath(*to.split("/"))
            out.parent.mkdir(parents=True, exist_ok=True)
            with tar.extractfile(m) as src, open(out, "wb") as f:  # type: ignore[union-attr]
                shutil.copyfileobj(src, f)
            out.chmod(0o755 if m.mode & 0o111 else 0o644)


def sign(python: Path, target: str) -> None:
    """A release's Developer ID on every Mach-O of python/, libraries first; the archive's own ad hoc signatures stay without one."""
    identity = os.environ.get("MACOS_SIGN_IDENTITY")
    if not identity or not target.startswith("darwin") or platform.system() != "Darwin":
        return
    found = []
    for p in sorted(x for x in python.rglob("*") if x.is_file()):
        with open(p, "rb") as f:
            if f.read(4) in MACHO:
                found.append(p)
    for p in sorted(found, key=lambda x: x.parent.name == "bin"):
        subprocess.run(["codesign", "--force", "--options", "runtime", "--timestamp", "-s", identity, str(p)], check=True)


def check(dest: Path, target: str) -> None:
    """The folder as the hub and the updater need it; on its own platform, that it runs."""
    need = [*SHIPPED, interpreter(target)]
    missing = [f for f in need if not (dest / f).is_file()]
    if missing:
        raise Refused(f"{dest} has no {', '.join(missing)}")
    for p in dest.rglob("*"):
        if p.is_symlink() or (p.is_file() and p.stat().st_nlink > 1):
            raise Refused(f"{p} is a link: the updater refuses an archive that holds one")
        if ":" in p.name:
            raise Refused(f"{p} has a colon in its name: the updater refuses it")
    if target != host():
        print(f"jlc-adapter: {target} is not this machine ({host()}): its Python was not run", file=sys.stderr)
        return
    # as the hub starts it, bar the port: -I (none of the machine's Python settings), and no bytecode left in the build
    run = [str((dest / interpreter(target)).resolve()), "-I", "-B", "-X", "utf8"]
    with tempfile.TemporaryDirectory() as tmp:
        for what in (["-c", "import sys, ssl, json, zipfile, http.server, subprocess; assert sys.version_info >= (3, 9)"],
                     [str((dest / "run.py").resolve()), "--port", "0", "--data-dir", tmp, "--exit-on-stdin-close"]):
            r = subprocess.run(run + what, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=120)
            if r.returncode != 0:
                raise Refused(f"the bundled Python does not run the adapter (exit {r.returncode}): {r.stdout.decode('utf-8', 'replace').strip()[-500:]}")


def build(dest: Path, target: str, lock: Dict[str, Any], cache: Path) -> None:
    source = archive(lock, target, cache)
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(SOURCE, dest, ignore=shutil.ignore_patterns(*NOT_SHIPPED))
    unpack(source, dest / "python")
    pinned = {"python": lock["python"], "release": lock["release"], "file": source.name, "sha256": entry(lock, target)["sha256"]}
    (dest / "python" / "PINNED.json").write_text(json.dumps(pinned, indent=1) + "\n", encoding="utf-8")
    sign(dest / "python", target)
    check(dest, target)


def pin(lock_path: Path, release: str, version: str, cache: Path) -> None:
    """Every target's archive is fetched, held to the release's own SHA256SUMS, and unpacked and checked before the lock is written."""
    lock = read_lock(lock_path)
    lock["release"], lock["python"] = release or lock["release"], version or lock["python"]
    with tempfile.TemporaryDirectory() as tmp:
        sums_file = Path(tmp) / "SHA256SUMS"
        download(lock, "SHA256SUMS", sums_file)
        sums = {n.lstrip("*"): s for s, n in (line.split(None, 1) for line in sums_file.read_text(encoding="utf-8").splitlines() if line.strip())}
        for target in lock["targets"]:
            name = file_name(lock, target)
            if name not in sums:
                raise Refused(f"release {lock['release']} has no {name}")
            lock["targets"][target]["sha256"] = sums[name]
            build(Path(tmp) / target, target, lock, cache)
    lock_path.write_text(json.dumps(lock, indent=2) + "\n", encoding="utf-8")


def main(argv: Optional[Sequence[str]] = None) -> int:
    p = argparse.ArgumentParser(description=(__doc__ or "").split("\n", 1)[0])
    p.add_argument("--cache", type=Path, default=default_cache(), help="where fetched archives are kept")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("build", "check"):
        c = sub.add_parser(name)
        c.add_argument("dest", type=Path)
        c.add_argument("--target", default=host())
    c = sub.add_parser("pin")
    c.add_argument("--release", default="")
    c.add_argument("--python", default="")
    a = p.parse_args(argv)
    try:
        if a.cmd == "build":
            build(a.dest, a.target, read_lock(LOCK), a.cache)
        elif a.cmd == "check":
            check(a.dest, a.target)
        else:
            pin(LOCK, a.release, a.python, a.cache)
    except (Refused, OSError, tarfile.TarError, subprocess.SubprocessError) as e:
        print(f"jlc-adapter: {e}", file=sys.stderr)
        return 1
    print(f"jlc-adapter: ok {a.dest if a.cmd != 'pin' else LOCK}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
