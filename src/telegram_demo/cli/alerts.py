"""Configure and run opt-in alerts without exposing credentials on argv."""
from __future__ import annotations

import argparse
import getpass
import json
from pathlib import Path
import signal
import sqlite3
import sys
import threading

from .. import alerts, paths


def main(argv=None, *, transport=None, clock=None, interval=30):
    parser = argparse.ArgumentParser(description='Cảnh báo tin mới cần duyệt.')
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('status')
    commands.add_parser('test')
    run = commands.add_parser('run')
    run.add_argument('--db', action='append', default=[])
    run.add_argument('--once', action='store_true')
    init = commands.add_parser('init-cursor')
    init.add_argument('--db', action='append', required=True)
    config = commands.add_parser('config').add_subparsers(dest='action', required=True)
    config.add_parser('show')
    setting = config.add_parser('set')
    setting.add_argument('key', choices=sorted(alerts.DEFAULTS))
    setting.add_argument('value', help='Giá trị JSON; chuỗi SMTP có thể nhập trực tiếp')
    secret = config.add_parser('set-secret')
    secret.add_argument('key', choices=sorted(alerts.SECRET_KEYS))
    args = parser.parse_args(argv)
    dispatcher = None
    handlers = {}
    stop = threading.Event()
    try:
        if args.command == 'config':
            if args.action != 'show':
                if args.action == 'set-secret':
                    value = getpass.getpass('Bí mật (không hiển thị): ')
                else:
                    try:
                        value = json.loads(args.value)
                    except ValueError:
                        value = args.value
                alerts.save_config({args.key: value})
                from ..dashboard_core.accounts import AccountStore
                AccountStore(paths.DATA_DIR / 'dashboard.sqlite3').audit(
                    {'username': 'cli', 'role': 'admin'}, 'alert_config_change', detail={'keys': [args.key]}, client='cli')
            print(json.dumps(alerts.public_config(alerts.load_config()), ensure_ascii=False))
            return 0
        kwargs = {'transport': transport}
        if clock is not None:
            kwargs['clock'] = clock
        dispatcher = alerts.AlertDispatcher(paths.DATA_DIR / 'dashboard.sqlite3', alerts.load_config(), **kwargs)
        if args.command == 'status':
            print(json.dumps(dispatcher.status(), ensure_ascii=False))
            return 0
        if args.command == 'test':
            from ..dashboard_core.accounts import AccountStore
            result = dispatcher.test()
            AccountStore(paths.DATA_DIR / 'dashboard.sqlite3').audit(
                {'username': 'cli', 'role': 'admin'}, 'alert_test', client='cli')
            print(json.dumps(result, ensure_ascii=False))
            return int(bool(result.get('failed') or result.get('locked') or result.get('capped') or result.get('configured') is False))
        databases = [Path(p).expanduser().resolve() for p in args.db]
        if not databases:
            databases = alerts.collection_paths(paths.DATA_DIR)
        # State is keyed by dashboard database name; refuse ambiguous aliases.
        if len({p.name for p in databases}) != len(databases):
            raise ValueError('Tên database phải khác nhau.')
        if args.command == 'init-cursor':
            for db in databases:
                result = dispatcher.init_cursor(db, db.name)
                print(json.dumps({'db': db.name, **result}, ensure_ascii=False))
                if result.get('locked'):
                    return 1
            return 0
        if not dispatcher.acquire():
            print('Dispatcher đang chạy ở tiến trình khác.', file=sys.stderr)
            return 1
        for sig in (signal.SIGINT, signal.SIGTERM):
            handlers[sig] = signal.signal(sig, lambda *_: stop.set())
        while not stop.is_set():
            dispatcher.config = alerts.load_config()
            for db in databases:
                result = dispatcher.scan_once(db, db.name)
                print(json.dumps({'db': db.name, **result}, ensure_ascii=False), flush=True)
            if args.once:
                break
            stop.wait(interval)
        return 0
    except (OSError, ValueError, sqlite3.Error, EOFError):
        print('Không xử lý được cảnh báo (configuration_or_storage).', file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    finally:
        if dispatcher is not None:
            dispatcher.close()
        for sig, handler in handlers.items():
            signal.signal(sig, handler)


if __name__ == '__main__':
    raise SystemExit(main())
