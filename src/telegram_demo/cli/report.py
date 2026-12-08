"""Create a private, aggregate-only report and optionally send via alert outbox."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys

from .. import alerts, paths, reports
from ..private_io import _private_text
from ..storage import APPLICATION_ID, DEFAULT_DB


def main(argv=None, *, transport=None):
    parser = argparse.ArgumentParser(description='Báo cáo định kỳ tiếng Việt, chỉ số liệu tổng hợp.')
    parser.add_argument('--db', default=str(DEFAULT_DB))
    parser.add_argument('--period', required=True, choices=('week', 'month'))
    parser.add_argument('--end', help='Ngày kết thúc UTC YYYY-MM-DD, không bao gồm ngày này')
    parser.add_argument('--out')
    parser.add_argument('--format', choices=('md', 'html'))
    parser.add_argument('--send', action='store_true', help='Gửi Markdown đến người nhận cảnh báo đã cấu hình')
    args = parser.parse_args(argv)
    dispatcher = None
    try:
        database = Path(args.db).expanduser().resolve()
        output = Path(args.out).expanduser().absolute() if args.out else None
        sidecar = paths.DATA_DIR / 'dashboard.sqlite3'
        if output:
            if output.suffix.lower() not in ('.md', '.html'):
                raise ValueError('--out phải có đuôi .md hoặc .html.')
            # Never let a report overwrite its input, sidecar or credentials.
            protected = (database, sidecar.resolve(), alerts.secrets_path().resolve())
            if output.resolve() in protected or (output.exists() and any(
                    path.exists() and output.samefile(path) for path in protected)):
                raise ValueError('Không thể ghi báo cáo đè database hoặc cấu hình.')
        format = args.format or ('html' if output and output.suffix.lower() == '.html' else 'md')
        with closing(sqlite3.connect(database.as_uri() + '?mode=ro', uri=True)) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute('PRAGMA query_only=ON')
            if conn.execute('PRAGMA application_id').fetchone()[0] not in (0, APPLICATION_ID):
                raise ValueError('Database không thuộc ứng dụng.')
            if not {'id', 'entity_id', 'text'} <= reports.trends.columns(conn, 'messages'):
                raise ValueError('Database thiếu bảng tin nhắn.')
            conn.execute('BEGIN')
            data = reports.build(conn, period=args.period, end=args.end,
                                 health=reports.watch_health(sidecar, database))
        summary = reports.render(data, 'md')
        document = reports.render(data, format)
        if output:
            with _private_text(output) as stream:
                stream.write(document)
        else:
            print(document, end='')
        if args.send:
            from ..dashboard_core.accounts import AccountStore
            config = alerts.load_config()
            if not config['enabled']:
                raise ValueError('Cảnh báo chưa được bật/cấu hình.')
            dispatcher = alerts.AlertDispatcher(sidecar, config, transport=transport)
            audit = AccountStore(sidecar)
            detail = {'period': args.period, 'since': data['since'], 'until': data['until']}
            audit.audit({'username': 'cli', 'role': 'admin'}, 'report_send_requested', detail=detail, client='cli')
            result = dispatcher.send_summary(summary)
            audit.audit({'username': 'cli', 'role': 'admin'}, 'report_send', detail={**detail, **result}, client='cli')
            print(json.dumps(result, ensure_ascii=False), file=sys.stderr)
            return int(bool(result.get('failed') or result.get('locked') or result.get('capped') or result.get('configured') is False))
        return 0
    except (ValueError, OverflowError, OSError, sqlite3.Error):
        print('Không tạo/gửi được báo cáo: kiểm tra ngày, database, đường dẫn và cấu hình cảnh báo.', file=sys.stderr)
        return 1
    finally:
        if dispatcher is not None:
            dispatcher.close()
