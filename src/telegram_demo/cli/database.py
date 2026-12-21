#!/usr/bin/env python3
"""Manage the application's SQLite database without Telegram or network access."""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ..analyzer import json_path, resolve_json
from ..paths import DATA_DIR, JSON_DIR
from ..private_io import write_private_json
from ..retention import BACKUP_FILE_PATTERN, JOB_JSON_PATTERN, backup_plan, job_file_plan, prune_files
from ..storage import SCHEMA_VERSION, Database, add_storage_arguments


def positive(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("phải >= 1")
    return number


def nonnegative(value: str) -> int:
    number = int(value)
    if number < 0:
        raise argparse.ArgumentTypeError("phải >= 0")
    return number


def prune_data(args):
    plans = []
    if args.job_files:
        plans.append((JSON_DIR, JOB_JSON_PATTERN, job_file_plan(JSON_DIR, DATA_DIR, args.older_than or 0)))
    if args.backups:
        plans.append((DATA_DIR, BACKUP_FILE_PATTERN, backup_plan(DATA_DIR, args.db, args.keep)))
    for directory, _, files in plans:
        print(f"[i] {'Sẽ xóa' if not args.yes else 'Đã chọn'} {len(files)} file trong {directory}:")
        for name in sorted(files):
            print(f"  {directory / name}")
    if args.messages_older_than is not None:
        cutoff = datetime.now(timezone.utc) - timedelta(days=args.messages_older_than)
        with Database(args.db, readonly=not args.yes) as db:
            result = db.purge_messages_before(cutoff, dry_run=not args.yes)
            print(f"[i] {'Đã xóa' if args.yes else 'Sẽ xóa'} {result['messages']} tin có ngày Telegram trước {cutoff.isoformat()}")
            if args.yes:
                print(f"[i] Đã xóa {result['entities']} nguồn trống không còn tham chiếu; "
                      f"cập nhật {result['runs_rewritten']} run; {result['classifications']} phân loại, "
                      f"{result['image_analyses']} phân tích ảnh, {result['video_analyses']} phân tích video, "
                      f"{result['files_deleted']} file")
                for warning in result["warnings"]:
                    print(f"[!] {warning}", file=sys.stderr)
    if not args.yes:
        print("[!] Chỉ xem trước; thêm --yes để xóa thật.", file=sys.stderr)
        return 1
    for directory, pattern, files in plans:
        # Replan immediately before unlinking: protect newly started jobs and
        # backups whose age/rank/identity changed since the printed plan.
        def replan():
            current = (job_file_plan(JSON_DIR, DATA_DIR, args.older_than or 0) if pattern is JOB_JSON_PATTERN
                       else backup_plan(DATA_DIR, args.db, args.keep))
            return {name: info for name, info in files.items() if name in current}
        deleted = prune_files(directory, pattern, replan)
        print(f"[i] Đã xóa {deleted} file trong {directory}")
    if args.vacuum:
        with Database(args.db) as db:
            db.vacuum()
        print("[i] Đã VACUUM SQLite")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Khởi tạo, nhập JSON và tra cứu SQLite Telegram")
    add_storage_arguments(parser)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init", help="khởi tạo schema (an toàn khi chạy lại)")
    commands.add_parser("stats", help="đếm số bản ghi từng bảng")
    imp = commands.add_parser("import-json", help="nhập dữ liệu cũ, không nhập credential")
    imp.add_argument("files", nargs="*", help="tên JSON hoặc đường dẫn")
    imp.add_argument("--all", action="store_true", help="nhập các JSON dữ liệu trong json_folder/")
    runs = commands.add_parser("runs", help="lịch sử thu thập/tìm kiếm/nhập dữ liệu")
    runs.add_argument("--limit", type=positive, default=20)
    messages = commands.add_parser("messages", help="tra bài đã lưu; không cần mạng")
    messages.add_argument("--keyword", default="", help="khớp chuỗi con, không phân biệt dấu tiếng Việt")
    messages.add_argument("--username", default="")
    messages.add_argument("--limit", type=positive, default=20)
    profiles = commands.add_parser("profiles", help="lịch sử hồ sơ username đã tra")
    profiles.add_argument("username")
    profiles.add_argument("--limit", type=positive, default=20)
    aliases = commands.add_parser("aliases", help="lịch sử username ↔ Telegram ID")
    aliases.add_argument("username")
    aliases.add_argument("--namespace", default=None)
    merges = commands.add_parser("merges", help="lịch sử gộp nguồn và các lần bỏ qua")
    merges.add_argument("--limit", type=positive, default=50)
    results = commands.add_parser("results", help="kết quả username của một lượt tìm kiếm")
    results.add_argument("run_id", type=positive)
    export = commands.add_parser("export", help="xuất nguyên snapshot của một run ra JSON")
    export.add_argument("run_id", type=positive)
    export.add_argument("--out", required=True, help="tên trần → json_folder/")
    backup = commands.add_parser("backup", help="backup nhất quán bằng SQLite backup API")
    backup.add_argument("target", nargs="?", help="file backup mới, không ghi đè")
    backup.add_argument("--encrypt", action="store_true")
    backup.add_argument("--all", metavar="DIR", help="sao lưu cả collection và dashboard vào DIR")
    backup.add_argument("--passphrase-file", metavar="FILE")
    restore = commands.add_parser("restore", help="khôi phục sao lưu mã hóa vào file mới")
    restore.add_argument("file")
    restore.add_argument("target")
    restore.add_argument("--passphrase-file", metavar="FILE")
    verify = commands.add_parser("verify-backup", help="xác minh sao lưu mã hóa, không ghi plaintext")
    verify.add_argument("file")
    verify.add_argument("--passphrase-file", metavar="FILE")
    source = commands.add_parser("delete-source", help="xóa một nguồn và toàn bộ tin nhắn của nó")
    who = source.add_mutually_exclusive_group(required=True)
    who.add_argument("--username", help="username hoặc @username đã lưu")
    who.add_argument("--entity-id", type=positive, help="ID nội bộ của nguồn (cột id bảng entities)")
    who.add_argument("--telegram-id", help="ID Telegram (số) của nguồn")
    source.add_argument("--yes", action="store_true", help="xác nhận xóa thật; không có cờ này chỉ xem trước")
    message = commands.add_parser("delete-message", help="xóa một tin nhắn và phân loại Jev của nó")
    message.add_argument("message_id", type=positive, help="ID nội bộ của tin (cột id bảng messages)")
    message.add_argument("--yes", action="store_true", help="xác nhận xóa thật; không có cờ này chỉ xem trước")
    rescore = commands.add_parser(
        "rescore", help="chấm lại heuristic cho tin có điểm từ phiên bản cũ; mặc định chỉ xem trước")
    rescore.add_argument("--yes", action="store_true", help="ghi điểm mới (run 'rescore'); không sửa điểm cũ")
    rescore.add_argument("--sample", type=nonnegative, default=10, help="số ví dụ tin mới bị gắn cờ cần in")
    prune = commands.add_parser("prune", help="dọn dữ liệu quá hạn; mặc định chỉ xem trước")
    prune.add_argument("--job-files", action="store_true", help="dọn JSON tác vụ dashboard cũ, bỏ qua tác vụ đang chạy và file mới 10 phút")
    prune.add_argument("--older-than", type=nonnegative, help="tuổi file JSON theo ngày (mặc định 0)")
    prune.add_argument("--messages-older-than", type=nonnegative, help="xóa tin có ngày Telegram cũ hơn số ngày này")
    prune.add_argument("--backups", action="store_true", help="dọn *backup*.sqlite3 và .sqlite3.enc trong data/ cùng WAL/SHM")
    prune.add_argument("--keep", type=nonnegative, help="số backup mới nhất cần giữ (bắt buộc với --backups)")
    prune.add_argument("--yes", action="store_true", help="xác nhận xóa thật; không có cờ này chỉ xem trước")
    for command in (source, message, prune):
        command.add_argument("--vacuum", action="store_true", help="thu gọn SQLite sau khi xóa (có thể chậm)")
    args = parser.parse_args(argv)
    if args.no_db:
        parser.error("database.py quản lý SQLite nên không nhận --no-db")
    if args.command in ("restore", "verify-backup") or args.command == "backup" and (args.encrypt or args.all):
        from ..backups import create_encrypted_backup, restore_encrypted_backup, verify_encrypted_backup, passphrase, _aes
        try:
            _aes()  # Fail clearly before asking for a secret if the optional extra is absent.
            if args.command == "backup":
                if args.all and (args.target or not args.encrypt):
                    parser.error("--all DIR cần --encrypt và không nhận TARGET")
                secret = passphrase(args.passphrase_file, confirm=True)
                if args.all:
                    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
                    for source_db in dict.fromkeys((Path(args.db), DATA_DIR / 'dashboard.sqlite3')):
                        target = Path(args.all) / f'{source_db.stem}-backup-{stamp}.sqlite3.enc'
                        create_encrypted_backup(source_db, target, secret)
                        print(f'[i] Đã sao lưu mã hóa → {target}')
                else:
                    target = Path(args.target or f'data/backup-{datetime.now(timezone.utc):%Y%m%dT%H%M%S%fZ}.sqlite3.enc')
                    if not target.name.endswith('.sqlite3.enc'):
                        target = Path(str(target) + ('.enc' if target.suffix == '.sqlite3' else '.sqlite3.enc'))
                    create_encrypted_backup(args.db, target, secret)
                    print(f'[i] Đã sao lưu mã hóa → {target}')
            elif args.command == 'restore':
                restore_encrypted_backup(args.file, args.target, passphrase(args.passphrase_file))
                print('[i] Đã khôi phục và kiểm tra integrity_check.')
            else:
                verify_encrypted_backup(args.file, passphrase(args.passphrase_file))
                print('[i] Sao lưu mã hóa hợp lệ.')
            return 0
        except (ValueError, OSError, sqlite3.Error, EOFError) as exc:
            print(f'[!] Sao lưu mã hóa: {exc}', file=sys.stderr)
            return 2
    if args.command == 'backup' and (not args.target or args.passphrase_file):
        parser.error('backup cần TARGET; --passphrase-file cần --encrypt')
    if args.command == "prune":
        if not (args.job_files or args.backups or args.messages_older_than is not None):
            parser.error("prune cần --job-files, --messages-older-than hoặc --backups")
        if args.older_than is not None and not args.job_files:
            parser.error("--older-than cần --job-files")
        if args.backups != (args.keep is not None):
            parser.error("--backups và --keep N cần dùng cùng nhau")
        if (args.messages_older_than is not None or args.vacuum) and not Path(args.db).expanduser().is_file():
            parser.error("Database chưa tồn tại; không thể dọn tin/VACUUM")
        try:
            return prune_data(args)
        except (ValueError, OSError, sqlite3.Error, TypeError, OverflowError) as exc:
            print(f"[!] Dọn dữ liệu: {exc}", file=sys.stderr)
            return 2
    if args.command not in ("init", "import-json") and not Path(args.db).expanduser().is_file():
        print("[!] Database chưa tồn tại. Chạy: python3 main.py db init", file=sys.stderr)
        return 2
    try:
        with Database(args.db) as db:
            if args.command == "init":
                print(f"[i] SQLite sẵn sàng: {db.path} (schema v{SCHEMA_VERSION}, SQLite {sqlite3.sqlite_version})")
            elif args.command == "stats":
                print(json.dumps(db.stats(), ensure_ascii=False, indent=2))
            elif args.command == "runs":
                print(json.dumps(db.runs(args.limit), ensure_ascii=False, indent=2))
            elif args.command == "messages":
                print(json.dumps(db.messages(args.keyword, args.username, args.limit), ensure_ascii=False, indent=2))
            elif args.command == "profiles":
                print(json.dumps(db.profiles(args.username, args.limit), ensure_ascii=False, indent=2))
            elif args.command == "aliases":
                print(json.dumps(db.alias_history(args.username, args.namespace), ensure_ascii=False, indent=2))
            elif args.command == "merges":
                print(json.dumps(db.merge_log(args.limit), ensure_ascii=False, indent=2))
            elif args.command == "results":
                payload = db.payload(args.run_id)
                payload = payload if isinstance(payload, dict) else {}
                print(json.dumps({key: payload.get(key, []) for key in ("keywords", "usernames", "invite_links")}, ensure_ascii=False, indent=2))
            elif args.command == "export":
                payload = db.payload(args.run_id)
                target = Path(json_path(args.out))
                # Exports can contain personal information, like the database.
                if os.path.lexists(target):
                    raise FileExistsError(f"File exists: {target}")
                write_private_json(target, payload, indent=2)
                print(f"[i] Đã xuất run #{args.run_id} → {target}")
            elif args.command == "backup":
                db.backup(args.target)
                print(f"[i] Đã backup → {args.target}")
            elif args.command == "rescore":
                result = db.rescore_heuristic(dry_run=not args.yes, sample=args.sample)
                print(f"[i] Heuristic {result['analyzer_version']}: {result['messages']} tin, "
                      f"{result['current']} đã chấm bằng bản này, {result['rescored']} cần chấm lại.")
                print(f"[i] Đổi điểm: {result['score_changed']}; thêm cờ: {result['newly_flagged']}; "
                      f"bỏ cờ: {result['unflagged']}")
                for category, count in sorted(result["categories"].items(), key=lambda kv: -kv[1]):
                    print(f"    + {category}: {count}")
                for item in result["examples"]:
                    print(f"    #{item['message_id']} {item['score']:>3} {item['category']}: {item['text']}")
                if not args.yes:
                    if result["rescored"]:
                        print("[!] Chỉ xem trước; thêm --yes để ghi điểm mới.", file=sys.stderr)
                    return 0
                if result["run_id"] is None:
                    print("[i] Không có gì cần chấm lại.")
                else:
                    written = result["rescored"] - result["skipped_concurrent"]
                    print(f"[i] Đã ghi {written} điểm mới vào run #{result['run_id']} (tool=rescore); "
                          f"điểm cũ giữ nguyên trong lịch sử.")
                    if result["skipped_concurrent"]:
                        print(f"[i] Bỏ qua {result['skipped_concurrent']} tin vừa được chấm bởi tiến trình khác.")
            elif args.command == "delete-source":
                entity = db.resolve_entity(args.entity_id, username=args.username or "",
                                           telegram_id=int(args.telegram_id) if args.telegram_id else None)
                count = db.conn.execute("SELECT COUNT(*) FROM messages WHERE entity_id=?", (entity["id"],)).fetchone()[0]
                if not args.yes:
                    print(f"[i] Sẽ xóa nguồn {entity['username'] or entity['title'] or entity['id']} "
                          f"(id {entity['id']}, {count} tin nhắn) và phân loại Jev của các tin đó.")
                    print("[!] Thêm --yes để xóa thật.", file=sys.stderr)
                    return 1
                result = db.delete_source(entity_id=entity["id"])
                print(f"[i] Đã xóa nguồn {result['entity']['username'] or result['entity']['title'] or result['entity']['id']}: "
                      f"{result['messages']} tin, {result['classifications']} phân loại")
            elif args.command == "delete-message":
                row = db.conn.execute("SELECT entity_id FROM messages WHERE id=?", (args.message_id,)).fetchone()
                if row is None:
                    print(f"[!] Không có tin #{args.message_id}", file=sys.stderr)
                    return 2
                if not args.yes:
                    print(f"[i] Sẽ xóa tin #{args.message_id} và phân loại Jev của tin này.")
                    print("[!] Thêm --yes để xóa thật.", file=sys.stderr)
                    return 1
                result = db.delete_message(args.message_id)
                print(f"[i] Đã xóa tin #{result['message_id']} ({result['classifications']} phân loại)")
            elif args.command == "import-json":
                files = [Path(resolve_json(f)) for f in args.files]
                if args.all:
                    files += sorted(JSON_DIR.glob("*.json"))
                if not files:
                    parser.error("import-json cần FILE hoặc --all")
                errors = 0
                for path in dict.fromkeys(p.resolve() for p in files):
                    if args.all and path.name.lower() == "tg_api.json":
                        print(f"[skip] {path.name}: credential, không nhập")
                        continue
                    try:
                        rid = db.import_json(path)
                        print(f"[i] {path.name} → run #{rid} (nội dung đã nhập sẽ không nhân đôi)")
                    except (ValueError, OSError, sqlite3.Error, TypeError) as exc:
                        print(f"[!] {path.name}: {exc}", file=sys.stderr)
                        errors += 1
                return 1 if errors else 0
            if args.command in ("delete-source", "delete-message"):
                print(f"[i] Đã cập nhật {result['runs_rewritten']} run; xóa "
                      f"{result['image_analyses']} phân tích ảnh, {result['video_analyses']} phân tích video, "
                      f"{result['files_deleted']} file")
                for warning in result["warnings"]:
                    print(f"[!] {warning}", file=sys.stderr)
                if args.vacuum:
                    db.vacuum()
                    print("[i] Đã VACUUM SQLite")
                else:
                    print("[i] Có thể thêm --vacuum vào lệnh xóa để thu gọn SQLite.")
    except (ValueError, OSError, sqlite3.Error, TypeError) as exc:
        print(f"[!] SQLite: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
