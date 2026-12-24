"""Read-only, per-board JLC SMT CSV preflight. No network or third-party modules."""
import argparse
import csv
import io
import math
import re
import sys
from pathlib import Path


def key(s):
    return re.sub(r"[\s_#()./-]", "", s.casefold())


def rows(path, fields):
    data = path.read_bytes()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("gb18030")
    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    header = [key(s) for s in next(reader, [])]
    mapping = {}
    for field, aliases in fields.items():
        indexes = [i for i, h in enumerate(header) if h in aliases.split()]
        if len(indexes) > 1 or (not indexes and field not in ("qty", "sku")):
            raise ValueError(f"{path.name}: 缺少或无法唯一识别 {field} 列")
        if indexes:
            mapping[field] = indexes[0]
    for row in reader:
        if not any(s.strip() for s in row):
            continue
        label = f"{path.name}:{reader.line_num}"
        if len(row) != len(header):
            raise ValueError(f"{label} 列数错误，请检查逗号及引号")
        yield label, {k: row[i].strip() for k, i in mapping.items()}


def number(s, unit):
    s = re.sub(f"({unit})$", "", s.casefold()).strip()
    try:
        return math.isfinite(float(s))
    except ValueError:
        return False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bom", type=Path)
    parser.add_argument("cpl", type=Path)
    parser.add_argument("--side", choices=["top", "bottom", "both", "any"], default="any")
    parser.add_argument("--exclude", nargs="+", default=[])
    parser.add_argument("--expected-count", type=int)
    args = parser.parse_args()
    ref = "ref refs designator designators reference references referencedesignator 位号 元件位号"
    bom = dict(ref=ref, qty="quantity qty 数量 每板 单板数量",
               sku="lcsc lcscpart lcscpartnumber jlcpcbpart jlcpcbpartnumber 立创编号 立创料号 嘉立创编号 c编号")
    cpl = dict(ref=ref, x="posx midx midxmm posxmm x x坐标", y="posy midy midymm posymm y y坐标",
               rot="rot rotation angle 角度 旋转 旋转角度", side="side layer 面 层 贴装层")
    errors, warnings = [], []
    parts, placements, codes = set(), set(), set()
    count = {"top": 0, "bottom": 0}
    for fields, path, seen in [(bom, args.bom, parts), (cpl, args.cpl, placements)]:
        for label, row in rows(path, fields):
            refs = re.split(r"[\s,，、;；]+", row["ref"].upper())
            for r in refs:
                if not re.fullmatch(r"[A-Z][A-Z_0-9]*\d[A-Z_0-9]*", r):
                    errors.append(f"{label} 空位号、范围或不支持的位号 {r!r}")
                if r in seen:
                    errors.append(f"{label} 位号重复 {r}")
                seen.add(r)
            if fields is bom:
                if "qty" in row and (not row["qty"].isdecimal() or int(row["qty"]) != len(refs)):
                    errors.append(f"{label} 数量与 {len(refs)} 个位号不符")
                sku = row.get("sku", "").upper()
                if not sku:
                    warnings.append(f"{label} 未指定 C 编号，需人工匹配")
                elif not re.fullmatch(r"C[0-9]+", sku):
                    errors.append(f"{label} C 编号格式异常 {sku}")
                else:
                    codes.add(sku)
                continue
            if len(refs) != 1:
                errors.append(f"{label} 坐标每行只能有一个位号")
            for axis, unit in [("x", "mm"), ("y", "mm"), ("rot", "°|deg")]:
                if not number(row[axis], unit):
                    errors.append(f"{label} {axis} 无效: {row[axis]}")
            side = key(row["side"])
            if side in ("top", "t", "front", "fcu", "toplayer", "正面", "顶层"):
                count["top"] += 1
            elif side in ("bottom", "b", "back", "bcu", "bottomlayer", "背面", "底层"):
                count["bottom"] += 1
            else:
                errors.append(f"{label} 未知贴装面 {row['side']}")
    if not parts or not placements:
        errors.append("空表")
    if args.expected_count is not None and len(parts) != args.expected_count:
        errors.append(f"预期每板 {args.expected_count} 个位号")
    sides = {s for s, n in count.items() if n}
    if args.side != "any" and sides != (set(count) if args.side == "both" else {args.side}):
        errors.append(f"贴装面与 {args.side} 要求不符")
    for title, diff in [("仅 BOM", parts - placements), ("仅 CPL", placements - parts),
                        ("误含排除项", (parts | placements) & {r.upper() for r in args.exclude})]:
        if diff:
            errors.append(f"{title}: {', '.join(sorted(diff))}")
    print(f"BOM {len(parts)} 位号 / {len(codes)} 种 C 编号；CPL {len(placements)} 位号"
          f"（顶 {count['top']} / 底 {count['bottom']}）")
    for msg in warnings:
        print("警告:", msg)
    for msg in errors:
        print("错误:", msg)
    print(f"{len(errors)} 错误，{len(warnings)} 警告")
    return int(bool(errors))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, csv.Error) as exc:
        sys.exit(f"无法检查: {exc}")
