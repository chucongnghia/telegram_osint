"""Offline labeled-set evaluation CLI; no Telegram, Jev or application DB writes."""
from __future__ import annotations

import argparse
from pathlib import Path
import sqlite3
import sys

from ..evaluation import evaluate, load_labels, review_labels, template_rows, vietnamese_summary
from ..private_io import write_private_json, write_private_jsonl


def positive(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("phải >= 1")
    return number


def _review_counts(counts):
    print('Reviews: ' + ', '.join(f'{key}={value}' for key, value in counts.items()))
    if counts['skipped_text_changed']:
        print(f"[!] Cảnh báo: bỏ qua {counts['skipped_text_changed']} phiếu vì văn bản đã thay đổi.", file=sys.stderr)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Đánh giá heuristic ngoại tuyến bằng JSONL gán nhãn")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="đo precision/recall, đồng thuận và quét ngưỡng")
    inputs = run.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--labels", action="append", metavar="FILE",
                     help="JSONL đã gán nhãn; có thể lặp lại")
    inputs.add_argument('--from-db', metavar='DB', help='đọc phiếu duyệt trực tiếp từ SQLite')
    run.add_argument("--out", metavar="FILE", help="ghi báo cáo JSON riêng tư (0600)")
    template = commands.add_parser("template", help="tạo JSONL chưa gán nhãn (0600)")
    template.add_argument("--out", required=True, metavar="FILE")
    template.add_argument("--from-db", metavar="DB", help="SQLite chỉ đọc; lấy từ messages.text")
    template.add_argument("--limit", type=positive, default=300)
    template.add_argument("--random-seed", type=int, default=0)
    export = commands.add_parser('export-reviews', help='xuất phiếu duyệt thành JSONL nhãn vàng (0600)')
    export.add_argument('--db', required=True, metavar='DB')
    export.add_argument('--out', required=True, metavar='FILE')
    export.add_argument('--since', metavar='ISO')
    export.add_argument('--reviewer', metavar='NAME')
    args = parser.parse_args(argv)
    try:
        database = getattr(args, 'db', None) or getattr(args, 'from_db', None)
        if database and args.out:
            source = Path(database).expanduser().resolve()
            if Path(args.out).expanduser().resolve() in {
                    Path(str(source) + suffix) for suffix in ('', '-wal', '-shm', '-journal')}:
                raise ValueError('Tệp đầu ra phải khác database nguồn và các tệp SQLite phụ')
        if args.command == "run":
            if args.from_db:
                rows, counts = review_labels(args.from_db)
                _review_counts(counts)
            else:
                rows = load_labels(args.labels)
            report = evaluate(rows)
            if args.out:
                write_private_json(args.out, report)
            print(vietnamese_summary(report))
        elif args.command == 'export-reviews':
            rows, counts = review_labels(args.db, since=args.since, reviewer=args.reviewer)
            write_private_jsonl(args.out, rows)
            _review_counts(counts)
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
