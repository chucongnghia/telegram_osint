"""Case management and offline evidence verification."""
from __future__ import annotations

import argparse
import getpass
import json
import os
import sqlite3
import sys

from ..cases import STATUSES
from ..evidence import build_evidence_package, verify_evidence_package
from ..storage import DEFAULT_DB, Database
from .database import positive


def main(argv=None):
    parser = argparse.ArgumentParser(description='Hồ sơ vụ việc và gói bằng chứng')
    parser.add_argument('--db', default=os.environ.get('TELEGRAM_DB_PATH') or str(DEFAULT_DB))
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ('new', 'list', 'show', 'add', 'remove', 'note', 'status', 'delete', 'export', 'export-messages', 'verify'):
        sub = commands.add_parser(name)
        if name != 'verify':
            # Accept --db both before and after the subcommand.
            sub.add_argument('--db', default=argparse.SUPPRESS)
        if name in ('show', 'add', 'remove', 'note', 'status', 'delete', 'export'):
            sub.add_argument('id', type=positive)
        if name == 'new':
            sub.add_argument('title')
            sub.add_argument('--description', default='')
        if name == 'list':
            sub.add_argument('--status', choices=STATUSES)
        if name == 'add':
            group = sub.add_mutually_exclusive_group(required=True)
            group.add_argument('--message', nargs='+', action='extend', type=positive)
            group.add_argument('--source', type=positive)
        if name == 'remove':
            sub.add_argument('--message', type=positive, required=True)
        if name == 'note':
            sub.add_argument('text')
        if name == 'status':
            sub.add_argument('status', choices=STATUSES)
        if name in ('export', 'export-messages'):
            sub.add_argument('--out', metavar='DIR')
            sub.add_argument('--allow-large', action='store_true')
        if name == 'export-messages':
            sub.add_argument('message_ids', nargs='+', type=positive)
        if name == 'delete':
            sub.add_argument('--yes', action='store_true', required=True,
                             help='xác nhận xóa hồ sơ cùng các mục và lịch sử (tin nhắn gốc được giữ)')
        if name == 'verify':
            sub.add_argument('file')
    args = parser.parse_args(argv)
    try:
        if args.command == 'verify':
            result = verify_evidence_package(args.file)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0 if result['valid'] else 1
        actor = getpass.getuser()
        with Database(args.db) as db:
            if args.command == 'new':
                result = db.create_case(args.title, description=args.description, actor=actor)
            elif args.command == 'list':
                result = db.list_cases(status=args.status)
            elif args.command == 'show':
                result = db.get_case(args.id)
            elif args.command == 'add':
                if args.message:
                    # Validate all IDs before committing the first item.
                    messages = list(dict.fromkeys(args.message))
                    existing = {item['message_row_id'] for item in db.get_case(args.id)['items']}
                    for mid in messages:
                        if mid in existing:
                            raise ValueError(f'Tin #{mid} đã có trong hồ sơ')
                        if not db.conn.execute('SELECT 1 FROM messages WHERE id=?', (mid,)).fetchone():
                            raise LookupError('Không tìm thấy tin nhắn')
                    result = [db.add_case_item(args.id, message_row_id=mid, actor=actor) for mid in messages]
                else:
                    result = db.add_case_item(args.id, entity_id=args.source, actor=actor)
            elif args.command == 'remove':
                db.remove_case_item(args.id, message_row_id=args.message, actor=actor)
                result = db.get_case(args.id)
            elif args.command == 'note':
                result = db.add_case_note(args.id, args.text, actor=actor)
            elif args.command == 'status':
                result = db.update_case(args.id, status=args.status, actor=actor)
            elif args.command == 'delete':
                result = db.delete_case(args.id, actor=actor)
            else:
                result = build_evidence_package(db, args.id if args.command == 'export' else None,
                    message_ids=args.message_ids if args.command == 'export-messages' else None,
                    actor=actor, out_dir=args.out, allow_large=args.allow_large)
                print('Gói chứa dữ liệu cá nhân; lưu trữ và chuyển giao an toàn.', file=sys.stderr)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (ValueError, LookupError, sqlite3.Error, OSError) as exc:
        parser.error(str(exc))
