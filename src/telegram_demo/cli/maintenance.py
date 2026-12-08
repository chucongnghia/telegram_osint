"""One-shot scheduled maintenance for cron and policy administration."""
import argparse
import json
import sqlite3
import sys

from .. import maintenance, paths
from ..storage import DEFAULT_DB


def main(argv=None):
    parser = argparse.ArgumentParser(description='Bảo trì định kỳ (mặc định tắt).')
    parser.add_argument('--db', default=str(DEFAULT_DB))
    commands = parser.add_subparsers(dest='command', required=True)
    run = commands.add_parser('run')
    run.add_argument('--now', action='store_true', help='bỏ qua chu kỳ, chỉ chạy những thao tác đã bật')
    commands.add_parser('status')
    config = commands.add_parser('config')
    config.add_argument('key')
    config.add_argument('value', help='JSON true/false/null/số hoặc đường dẫn')
    args = parser.parse_args(argv)
    store = paths.DATA_DIR / 'dashboard.sqlite3'
    try:
        if args.command == 'run':
            result = maintenance.run_due(store, args.db, force=args.now)
        elif args.command == 'config':
            try:
                value = json.loads(args.value)
            except ValueError:
                value = args.value
            result = maintenance.configure(store, {args.key: value})
        else:
            result = maintenance.status(store)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 1 if result.get('locked') or any(not a['ok'] for a in result.get('actions', [])) else 0
    except (OSError, ValueError, sqlite3.Error) as exc:
        print(f'[!] Bảo trì: {exc}', file=sys.stderr)
        return 2
