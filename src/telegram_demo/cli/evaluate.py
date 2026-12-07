"""Offline labeled-set evaluation CLI; no Telegram, Jev or application DB writes."""
from __future__ import annotations

import argparse
import sqlite3
import sys

from ..evaluation import evaluate, load_labels, template_rows, vietnamese_summary
from ..private_io import write_private_json, write_private_jsonl


def positive(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("phải >= 1")
    return number


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Đánh giá heuristic ngoại tuyến bằng JSONL gán nhãn")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="đo precision/recall, đồng thuận và quét ngưỡng")
    run.add_argument("--labels", action="append", required=True, metavar="FILE",
                     help="JSONL đã gán nhãn; có thể lặp lại")
    run.add_argument("--out", metavar="FILE", help="ghi báo cáo JSON riêng tư (0600)")
    template = commands.add_parser("template", help="tạo JSONL chưa gán nhãn (0600)")
    template.add_argument("--out", required=True, metavar="FILE")
    template.add_argument("--from-db", metavar="DB", help="SQLite chỉ đọc; lấy từ messages.text")
    template.add_argument("--limit", type=positive, default=300)
    template.add_argument("--random-seed", type=int, default=0)
    args = parser.parse_args(argv)
    try:
        if args.command == "run":
            report = evaluate(load_labels(args.labels))
            if args.out:
                write_private_json(args.out, report)
            print(vietnamese_summary(report))
        else:
            rows = template_rows(args.from_db, limit=args.limit, random_seed=args.random_seed)
            write_private_jsonl(args.out, rows)
            print(f"Đã ghi {len(rows)} tin chưa gán nhãn → {args.out} (0600)")
    except (OSError, ValueError, sqlite3.Error) as exc:
        print(f"[!] Đánh giá: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
