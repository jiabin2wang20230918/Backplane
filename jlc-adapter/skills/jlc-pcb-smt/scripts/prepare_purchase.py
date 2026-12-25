"""Convert a screened hand-buy CSV to a single-batch LCSC BOM, offline."""
import argparse
import csv
import re
from pathlib import Path


def collect(args):
    quantity = args.total or args.per_board
    columns = [args.code, args.model, quantity]
    parts = {}
    with args.source.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        header = [s.strip() for s in next(reader, [])]
        if len(set(columns)) != 3 or any(header.count(k) != 1 for k in columns):
            raise ValueError(f"列缺失、重复或映射冲突：{columns}")
        indexes = [header.index(k) for k in columns]
        for row in reader:
            if not any(s.strip() for s in row):
                continue
            line = reader.line_num
            if len(row) != len(header):
                raise ValueError(f"第 {line} 行列数不符")
            code, model, amount = (row[i].strip() for i in indexes)
            code = code.upper()
            if not re.fullmatch(r"C[1-9][0-9]*", code):
                raise ValueError(f"第 {line} 行立创编码无效")
            if code in parts:
                raise ValueError(f"第 {line} 行 {code} 重复，请核对后按料号汇总")
            if not model or model[0] in "=+-@" or not model.isprintable():
                raise ValueError(f"第 {line} 行请填写明确的纯文本型号")
            if not re.fullmatch(r"[0-9]+", amount) or int(amount) < 1:
                raise ValueError(f"第 {line} 行用量必须为正整数")
            parts[code] = (model, int(amount) * (args.boards or 1))
    if not parts:
        raise ValueError("没有采购行")
    return parts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path, help="新建商城 CSV，不覆盖既有文件")
    parser.add_argument("--code", default="立创编号")
    parser.add_argument("--model", default="型号")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--total", help="整批数量列名，不再乘板数")
    mode.add_argument("--per-board", help="单板用量列名，需指定 --boards")
    parser.add_argument("--boards", type=int)
    args = parser.parse_args()
    if args.total is not None and args.boards is not None:
        parser.error("整批用量禁止再次乘板数")
    if args.per_board is not None and (args.boards is None or args.boards < 1):
        parser.error("单板用量须指定正整数 --boards")
    try:
        parts = collect(args)
        with args.output.open("x", encoding="utf-8-sig", newline="") as out:
            writer = csv.writer(out, lineterminator="\n")
            writer.writerow(["立创编码", "商品型号", "单套用量"])
            for code, (model, qty) in parts.items():
                writer.writerow([code, model, qty])
    except (OSError, ValueError, csv.Error) as exc:
        parser.error(str(exc))
    print(f"{len(parts)} 种，{sum(n for _, n in parts.values())} 件；商城选 1 套，额外备损 0。")


if __name__ == "__main__":
    main()
