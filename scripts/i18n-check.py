#!/usr/bin/env python3
"""Catalog gate: i18n/en.msg owns the keys; ja.msg and es.msg must have every one, with the same argument names. zh.msg may omit keys for English fallback."""
import re, sys, pathlib
root = pathlib.Path(__file__).resolve().parent.parent / "i18n"
def load(p):
    d = {}
    for n, l in enumerate(p.read_text(encoding="utf8").splitlines(), 1):
        l = l.strip()
        if not l or l.startswith("#"): continue
        k, sep, v = l.partition(" = ")
        if not sep or not re.fullmatch(r"[a-z][a-z0-9]*(\.[a-z][a-z0-9]*)*", k): sys.exit(f"{p.name}:{n}: bad entry: {l[:60]}")
        if p.name == "zh.msg" and (not v.strip() or re.search(r"\\(?![sn\\])", v)):
            sys.exit(f"{p.name}:{n}: empty message or invalid escape")
        if k in d: sys.exit(f"{p.name}:{n}: duplicate key {k}")
        d[k] = v
    return d
def block(s, i):
    """s[i] == '{': index of its matching '}'."""
    d = 0
    for j in range(i, len(s)):
        if s[j] == "{": d += 1
        elif s[j] == "}":
            d -= 1
            if d == 0: return j
    sys.exit(f"unbalanced braces: {s[:60]}")
def args(v, zh=False):
    out, i = set(), 0
    while i < len(v):
        if zh and v[i] == "}": sys.exit(f"unexpected closing brace: {v}")
        if v[i] == "{":
            j = block(v, i); inner = v[i + 1:j]; parts = [x.strip() for x in inner.split(",", 2)]
            if zh:
                if not re.fullmatch(r"[\w.-]+", parts[0]) or (len(parts) > 1 and parts[1] != "number"
                        and not (len(parts) == 3 and parts[1] in ("plural", "select"))):
                    sys.exit(f"invalid argument: {inner}")
                if len(parts) == 3 and parts[1] in ("plural", "select"):
                    rest, seen = parts[2], set()
                    while rest:
                        m = re.match(r"([\w.-]+)\s*\{", rest)
                        if not m or m[1] in seen or (parts[1] == "plural" and m[1] != "other"):
                            sys.exit(f"invalid branch: {inner}")
                        seen.add(m[1])
                        rest = rest[block(rest, m.end() - 1) + 1:].strip()
                    if "other" not in seen: sys.exit(f"missing other: {inner}")
            out.add(parts[0])
            if len(parts) == 3 and parts[1] in ("plural", "select"):
                k = 0
                while k < len(parts[2]):
                    if parts[2][k] == "{": e = block(parts[2], k); out |= args(parts[2][k + 1:e], zh); k = e
                    k += 1
            i = j
        i += 1
    return out
en = load(root / "en.msg")
bad = []
for lang in ("ja", "es", "zh"):
    cat = load(root / f"{lang}.msg")
    if lang != "zh":
        bad += [f"missing {lang}: {k}" for k in en if k not in cat]
    bad += [f"extra {lang} (no en): {k}" for k in cat if k not in en]
    bad += [f"args differ ({lang}): {k}: {sorted(args(en[k]))} vs {sorted(args(cat[k]))}" for k in en if k in cat and args(en[k]) != args(cat[k], lang == "zh")]
if bad: print("\n".join(bad)); sys.exit(1)
print(f"ok: {len(en)} keys, every one in ja and es, {len(cat)} in zh")
