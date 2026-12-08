"""Read-only operational health; no provider calls, migrations, or secrets."""
from __future__ import annotations

from datetime import datetime, timezone
import fcntl
import os
from pathlib import Path
import platform
import sqlite3

from . import alerts, maintenance, paths, reviews, versions
from .retention import readonly_snapshot
from .storage import SCHEMA_VERSION

EXIT_CODES = {'ok': 0, 'warn': 1, 'error': 2}


def lock_status(path):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return {'held': False, 'pid': None}
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            held = False
        except BlockingIOError:
            held = True
        raw = os.read(fd, 40).strip()
        return {'held': held, 'pid': int(raw) if held and raw.isdigit() else None}
    finally:
        os.close(fd)


def _size(path):
    path = Path(path)
    if path.is_symlink():
        return 0
    if path.is_dir():
        return sum(_size(p) for p in path.iterdir())
    return path.stat().st_size if path.exists() else 0


def collect_health(db_path=None, store=None, *, data_dir=None, media_dirs=None, now=None,
                   statvfs=None, watch_interval_seconds=30, jev_configured=None, config_path=None):
    data_dir = Path(data_dir or paths.DATA_DIR)
    db_path = Path(db_path or data_dir / 'telegram.sqlite3')
    store = maintenance.store_path(store or data_dir / 'dashboard.sqlite3')
    now = maintenance._now(now)
    checks = []

    def add(name, status, message, detail=None):
        checks.append(dict(name=name, status=status, message=message, detail=detail or {}))

    def age(value):
        if value is None:
            return None
        if isinstance(value, (float, int)):
            return max(0, now.timestamp() - value)
        return max(0, (now - datetime.fromisoformat(value).astimezone(timezone.utc)).total_seconds())

    try:
        sizes = {'collection': _size(db_path), 'wal': _size(str(db_path) + '-wal'),
                 'dashboard': _size(store), 'dashboard_wal': _size(str(store) + '-wal'),
                 'media': sum(_size(p) for p in (media_dirs if media_dirs is not None else (paths.MEDIA_DIR,)))}
        add('sizes', 'ok', 'Dung lượng cơ sở dữ liệu và media.', sizes)
    except OSError:
        add('sizes', 'warn', 'Không đọc đủ dung lượng file.')
    try:
        partition = data_dir
        while not partition.exists():
            partition = partition.parent
        info = (statvfs or os.statvfs)(partition)
        free, total = info.f_bavail * info.f_frsize, info.f_blocks * info.f_frsize
        low = free < 5 * 1024**3 or total == 0 or free / total < .1
        add('disk', 'warn' if low else 'ok', 'Dung lượng trống thấp (dưới 5 GB hoặc 10%).' if low else 'Phân vùng dữ liệu còn đủ chỗ.',
            {'free_bytes': free, 'total_bytes': total})
    except OSError:
        add('disk', 'error', 'Không đọc được dung lượng phân vùng dữ liệu.')
    try:
        with readonly_snapshot(db_path) as conn:
            version = conn.execute('PRAGMA user_version').fetchone()[0]
            add('schema', 'ok' if version == SCHEMA_VERSION else 'error' if version > SCHEMA_VERSION else 'warn',
                'Schema đã cập nhật.' if version == SCHEMA_VERSION else 'Cần kiểm tra/nâng cấp schema bằng db init.',
                {'version': version, 'expected': SCHEMA_VERSION, 'migration_pending': version < SCHEMA_VERSION})
            counts = dict(messages=conn.execute('SELECT COUNT(*) FROM messages').fetchone()[0],
                          sources=conn.execute('SELECT COUNT(*) FROM entities').fetchone()[0])
            try:
                counts['pending_reviews'] = reviews.stats(conn)['pending']
            except sqlite3.Error:
                counts['pending_reviews'] = None
            add('counts', 'warn' if counts['pending_reviews'] is None else 'ok',
                'Chưa đọc được hàng đợi duyệt; kiểm tra schema.' if counts['pending_reviews'] is None else 'Số liệu dữ liệu và hàng đợi duyệt.', counts)
    except (OSError, ValueError, sqlite3.Error):
        add('database', 'error', 'Không đọc được cơ sở dữ liệu thu thập.')
    try:
        alert_config = alerts.load_config(config_path)
        configured = bool(alert_config['enabled'] and
                          (alert_config['telegram_enabled'] or alert_config['email_enabled']))
        alert_detail = dict(configured=configured, last_sent=None, last_error=None)
        watch_rows, jobs = [], []
        if store.exists():
            with readonly_snapshot(store) as conn:
                tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                if 'longterm_watches' in tables:
                    columns = {r['name'] for r in conn.execute('PRAGMA table_info(longterm_watches)')}
                    tick_column = 'last_tick_at' if 'last_tick_at' in columns else 'updated_at'
                    interval_column = 'interval_seconds' if 'interval_seconds' in columns else str(float(watch_interval_seconds))
                    for r in conn.execute(f'SELECT id,status,error,{tick_column} AS tick,{interval_column} AS interval FROM longterm_watches'):
                        tick_age = age(r['tick'])
                        interval = r['interval'] or watch_interval_seconds
                        stale = r['status'] in ('watching', 'backfill', 'queued') and (tick_age is None or tick_age > 3 * interval)
                        watch_rows.append(dict(id=r['id'], status=r['status'], error_code=r['error'],
                                               last_tick_age_seconds=tick_age, interval_seconds=interval, stale=stale))
                if 'dashboard_jobs' in tables:
                    jobs = [dict(r) for r in conn.execute("SELECT id,kind,status FROM dashboard_jobs WHERE status NOT IN ('succeeded','failed','cancelled')")]
                if 'alert_log' in tables:
                    row = conn.execute("SELECT MAX(sent_at) FROM alert_log WHERE status='sent'").fetchone()
                    alert_detail['last_sent'] = row[0]
                    row = conn.execute("SELECT error_code,created_at FROM alert_log WHERE status='failed' ORDER BY id DESC LIMIT 1").fetchone()
                    if row:
                        alert_detail.update(last_error=row[0], last_error_at=row[1])
        watch_status = 'error' if any(r['status'] == 'error' for r in watch_rows) else 'warn' if any(r['stale'] or r['error_code'] for r in watch_rows) else 'ok'
        add('watches', watch_status, 'Trạng thái theo dõi; lượt bị trễ cần kiểm tra runner.' if watch_status != 'ok' else 'Các lượt theo dõi không có lỗi/trễ.',
            {'items': watch_rows, 'interval_seconds': watch_interval_seconds,
             'running': sum(r['status'] in ('watching', 'backfill', 'queued', 'pausing') for r in watch_rows),
             'paused': sum(r['status'] == 'paused' for r in watch_rows),
             'error': sum(r['status'] == 'error' for r in watch_rows)})
        add('jobs', 'ok', 'Tác vụ chưa kết thúc trong kho dashboard.', {'active': jobs, 'count': len(jobs)})
        alert_failed = alert_detail['last_error'] and (alert_detail['last_sent'] or 0) < alert_detail.get('last_error_at', 0)
        add('alerts', 'warn' if alert_failed else 'ok',
            'Cảnh báo có lỗi gửi gần đây.' if alert_failed else 'Cảnh báo đã bật.' if configured else 'Cảnh báo đang tắt/chưa cấu hình.', alert_detail)
    except (OSError, ValueError, sqlite3.Error):
        add('dashboard', 'error', 'Không đọc được trạng thái dashboard/cảnh báo.')
    if jev_configured is None:
        # Read only the boolean; never return any part of the key.
        import json
        configured = bool(os.environ.get('TYPESAFE_API_KEY'))
        try:
            configured |= bool(json.loads(Path(config_path or alerts.secrets_path()).read_text()).get('jev_key'))
        except (OSError, ValueError, TypeError, AttributeError):
            pass
        jev_configured = configured
    add('jev', 'ok', 'Khóa Jev đã cấu hình.' if jev_configured else 'Chưa cấu hình khóa Jev.', {'configured': bool(jev_configured)})
    try:
        snapshot = maintenance.status(store)
        policy, state = snapshot['policy'], snapshot['state']
        backup_age = age(state.get('backup_at'))
        overdue = policy['backup_enabled'] and (backup_age is None or backup_age > 2 * policy['backup_interval_hours'] * 3600)
        failed = policy['backup_enabled'] and state.get('backup_result', 'ok') != 'ok'
        add('backup', 'warn' if overdue or failed else 'ok',
            'Sao lưu bật nhưng đã quá hạn hoặc lần gần nhất chưa thành công.' if overdue or failed else 'Trạng thái sao lưu định kỳ bình thường.',
            {'enabled': policy['backup_enabled'], 'age_seconds': backup_age, 'last_at': state.get('backup_at'), 'result': state.get('backup_result')})
        add('maintenance', 'warn' if state.get('last_result', 'ok') != 'ok' else 'ok',
            'Lần bảo trì gần nhất có thao tác chưa thành công.' if state.get('last_result', 'ok') != 'ok' else 'Trạng thái bảo trì định kỳ.',
            {'last_run_at': state.get('last_run_at'), 'result': state.get('last_result')})
    except (OSError, ValueError, sqlite3.Error):
        add('maintenance', 'error', 'Không đọc được chính sách bảo trì.')
    for name in ('watch', 'alerts', 'maintenance'):
        try:
            detail = lock_status(str(store) + '.' + name + '-lock')
            add('lock_' + name, 'ok', f'Khóa {name}: ' + ('đang giữ.' if detail['held'] else 'đang rảnh.'), detail)
        except OSError:
            add('lock_' + name, 'warn', f'Không đọc được khóa {name}.')
    add('versions', 'ok', 'Phiên bản ứng dụng và môi trường.',
        {'app': versions.APP_VERSION, 'dashboard': versions.DASHBOARD_VERSION,
         'analyzer': versions.ANALYZER_VERSION, 'python': platform.python_version(), 'sqlite': sqlite3.sqlite_version})
    overall = max((c['status'] for c in checks), key=EXIT_CODES.get)
    return {'status': overall, 'at': now.isoformat(), 'checks': checks}
