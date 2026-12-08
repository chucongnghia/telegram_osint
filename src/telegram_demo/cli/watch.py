"""Manage durable watches shared with the dashboard, or run them in foreground."""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import re
import signal
import sqlite3
import sys
import threading
from urllib.parse import urlsplit

from .. import paths
from ..longterm_watch import WatchManager
from ..storage import APPLICATION_ID, add_storage_arguments, watch_source_rows
from ..watch_sessions import watch_session


def _cell(value):
    return " ".join(str(value if value is not None else "—").split())


def _source(database, raw):
    source_id = int(raw) if re.fullmatch(r"[0-9]+", raw) else None
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        if conn.execute("PRAGMA application_id").fetchone()[0] != APPLICATION_ID:
            raise ValueError("Database không thuộc ứng dụng.")
        rows = (watch_source_rows(conn, source_id)
                if source_id is None or 1 <= source_id <= 2**62 else [])
    if source_id is not None:
        matches = rows
    else:
        name = raw.strip()
        if name.startswith(("t.me/", "telegram.me/", "www.t.me/")):
            name = "https://" + name
        if "://" in name:
            url = urlsplit(name)
            if url.scheme not in ("https", "http") or url.hostname not in ("t.me", "www.t.me", "telegram.me"):
                raise ValueError("SOURCE cần là @username, link t.me hoặc ID nguồn trong database.")
            parts = url.path.strip("/").split("/")
            name = parts[1] if len(parts) > 1 and parts[0] == "s" else parts[0]
        name = name.lstrip("@").casefold()
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,31}", name):
            raise ValueError("SOURCE cần là @username, link t.me hoặc ID nguồn trong database.")
        matches = [row for row in rows if str(row.get("username") or "").lstrip("@").casefold() == name]
    if len(matches) != 1:
        raise ValueError("Nguồn chưa được thu thập hoặc không hỗ trợ theo dõi (chỉ kênh/nhóm). "
                         "Hãy chạy python3 main.py api --channel @x --limit 1 trước.")
    return matches[0]


def _since(raw):
    if raw == "now":
        return datetime.now(timezone.utc).isoformat()
    try:
        value = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if value.tzinfo is None or value > datetime.now(timezone.utc):
            raise ValueError
        return value.astimezone(timezone.utc).isoformat()
    except (ValueError, OverflowError):
        raise ValueError("--since cần ISO có múi giờ, không trong tương lai, hoặc now.") from None


def _find(manager, database_name, prefix):
    if not re.fullmatch(r"[a-f0-9]{1,32}", prefix):
        raise ValueError("ID cần là ID hoặc tiền tố ID của lượt theo dõi.")
    matches = [row for row in manager.list(database_name) if row["id"].startswith(prefix)]
    if not matches:
        raise ValueError("Không tìm thấy lượt theo dõi trong database đã chọn.")
    if len(matches) > 1:
        raise ValueError("Tiền tố ID không rõ ràng; hãy nhập thêm ký tự.")
    return matches[0]


def _run(manager, database_name, *, snapshot_seconds):
    previous = {}
    stopped = threading.Event()
    received = []

    def stop(signum, _frame):
        received.append(signum)
        stopped.set()

    try:
        for sig in (signal.SIGINT, signal.SIGTERM):
            previous[sig] = signal.signal(sig, stop)
        if manager.start() == "elsewhere":
            print("[i] Dashboard hoặc một watch run khác đang chạy các lượt theo dõi.")
            return 0
        print("[i] Đang theo dõi dài hạn; Ctrl+C để dừng runner.", flush=True)
        counts = {}
        while not stopped.is_set():
            for row in manager.list(database_name):
                count = row["collected_count"]
                if counts.get(row["id"]) != count:
                    snippet = _cell(row.get("last_text", ""))[:80]
                    print(f"{row['id'][:8]} {_cell(row['source_username'] or row['source_title'])} "
                          f"{row['status']}/{row['phase']} collected_count={count} "
                          f"last_message_at={_cell(row['last_message_at'])} {snippet}", flush=True)
                    counts[row["id"]] = count
            stopped.wait(snapshot_seconds)
        return 130 if signal.SIGINT in received else 0
    except KeyboardInterrupt:
        return 130
    finally:
        manager.close()
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def main(argv=None, *, connection_factory=None, snapshot_seconds=2) -> int:
    """connection_factory/snapshot_seconds are injection hooks for offline tests."""
    parser = argparse.ArgumentParser(description="Theo dõi dài hạn, dùng chung trạng thái với dashboard.")
    add_storage_arguments(parser)
    commands = parser.add_subparsers(dest="command", required=True)
    add = commands.add_parser("add", help="Thêm nguồn đã thu thập")
    add.add_argument("source", metavar="SOURCE")
    add.add_argument("--since", required=True, metavar="ISO|now")
    add.add_argument("--session", default="", metavar="NAME")
    add.add_argument("--ocr", action="store_true", help="Tải ảnh và OCR cục bộ")
    add.add_argument("--jev", action="store_true", help="Gửi nội dung tới Jev (có phí)")
    change = commands.add_parser("set", help="Đổi tùy chọn theo dõi")
    change.add_argument("id", metavar="ID")
    change.add_argument("--ocr", choices=("on", "off"))
    change.add_argument("--jev", choices=("on", "off"))
    config = commands.add_parser("config", help="Ngân sách Jev dùng chung cho mọi lượt")
    config.add_argument("setting", choices=("jev-daily-limit",))
    config.add_argument("value", type=int, metavar="N")
    commands.add_parser("list", help="Liệt kê lượt theo dõi")
    for action in ("pause", "resume", "delete"):
        sub = commands.add_parser(action)
        sub.add_argument("id", metavar="ID")
        if action == "delete":
            sub.add_argument("--yes", action="store_true", help="Xác nhận xóa lượt (giữ tin đã lưu)")
    commands.add_parser("run", help="Chạy runner ở foreground")
    # Accept storage flags before or after the subcommand, without a child's
    # defaults overwriting an explicitly supplied parent --db.
    for sub in commands.choices.values():
        add_storage_arguments(sub)
        for action in sub._actions:
            if action.dest in ("db", "no_db"):
                action.default = argparse.SUPPRESS
    args = parser.parse_args(argv)
    if args.no_db:
        parser.error("Theo dõi dài hạn cần --db; không dùng --no-db.")
    database = Path(args.db).expanduser().resolve()
    # Dashboard keys watches by filename, including an explicitly selected DB.
    database_name = database.name
    manager = None
    try:
        if args.command == "add":
            source = _source(database, args.source)
            since = _since(args.since)
            session = watch_session(paths.SESSIONS_DIR, args.session)
        manager = WatchManager(paths.DATA_DIR / "dashboard.sqlite3",
                               auto_resume=args.command == "run", run_workers=args.command == "run",
                               database_name=database_name, connection_factory=connection_factory,
                               maintenance_db_path=database,
                               alert_databases=[database])
        if args.command == "run":
            return _run(manager, database_name, snapshot_seconds=snapshot_seconds)
        if args.command == "add":
            row = manager.create(database, database_name, source, since, session, {"ocr": args.ocr, "jev": args.jev})
            print(f"Đã thêm lượt theo dõi {row['id']} — {_cell(row['source_title'])}.")
        elif args.command == "list":
            usage = manager.jev_usage()
            print(f"Jev UTC {usage['day']}: {usage['classified']}/{usage['limit']}")
            print("id\tsource\tstatus/phase\tsince\tcollected_count\tlast_message_at\terror\toptions")
            for row in manager.list(database_name):
                print("\t".join(_cell(value) for value in (
                    row["id"][:8], row["source_username"] or row["source_title"],
                    f"{row['status']}/{row['phase']}", row["since"], row["collected_count"],
                    row["last_message_at"], row["error"],
                    f"ocr={'on' if row['options']['ocr'] else 'off'},jev={'on' if row['options']['jev'] else 'off'}")))
        elif args.command == "config":
            usage = manager.set_jev_daily_limit(args.value)
            print(f"Jev UTC {usage['day']}: {usage['classified']}/{usage['limit']}")
        else:
            row = _find(manager, database_name, args.id)
            if args.command == "set":
                options = {key: getattr(args, key) == "on" for key in ("ocr", "jev") if getattr(args, key) is not None}
                if not options:
                    raise ValueError("Cần --ocr on|off hoặc --jev on|off.")
                manager.set_options(row["id"], database_name, options)
                print(f"set: {row['id']}")
            elif args.command == "delete" and not args.yes:
                print(f"Sẽ xóa lượt {row['id']}; giữ tin đã thu thập. Thêm --yes để xác nhận.")
            else:
                if args.command == "resume":
                    _source(database, str(row["source_id"]))
                getattr(manager, args.command)(row["id"], database_name)
                print(f"{args.command}: {row['id']}")
        if args.command in ("add", "resume"):
            if manager.runner_status() == "elsewhere":
                print("[i] Runner đang chạy ở tiến trình khác sẽ nhận lượt này trong vài giây.")
            else:
                print("[i] Chưa có runner nào đang chạy: dùng `python3 main.py watch run` "
                      "(hoặc mở tab Theo dõi dài hạn trên dashboard) để bắt đầu thu.")
        return 0
    except (ValueError, LookupError, OSError, sqlite3.Error, RuntimeError) as exc:
        print(f"[!] {exc}", file=sys.stderr)
        return 2
    finally:
        if manager is not None:
            manager.close()


if __name__ == "__main__":
    sys.exit(main())
