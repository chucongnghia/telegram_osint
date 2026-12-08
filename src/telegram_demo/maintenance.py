"""Opt-in maintenance, coordinated across runners by a private sidecar lease."""
from __future__ import annotations

from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
import fcntl
import json
import os
from pathlib import Path
import sqlite3
import stat
import threading

from . import paths, retention
from .backups import create_encrypted_backup, passphrase
from .private_io import private_directory
from .storage import Database

DEFAULTS = dict(prune_job_files_days=None, prune_messages_days=None, backup_enabled=False,
                backup_interval_hours=24, backup_keep=7, backup_dir=str(paths.DATA_DIR / 'backups'),
                backup_passphrase_file=None)


def defaults():
    return {**DEFAULTS, 'backup_dir': str(paths.DATA_DIR / 'backups')}


SCHEMA = '''
CREATE TABLE IF NOT EXISTS maintenance_policy (
 id INTEGER PRIMARY KEY CHECK(id=1), policy_json TEXT NOT NULL, state_json TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS maintenance_log (
 id INTEGER PRIMARY KEY, at TEXT NOT NULL, action TEXT NOT NULL, ok INTEGER NOT NULL, detail_json TEXT NOT NULL);
'''


def store_path(store):
    return Path(getattr(store, 'path', store)).expanduser().absolute()


def _now(now=None):
    if now is None:
        return datetime.now(timezone.utc)
    if isinstance(now, (int, float)):
        return datetime.fromtimestamp(now, timezone.utc)
    if now.tzinfo is None:
        raise ValueError('Thời gian bảo trì cần múi giờ.')
    return now.astimezone(timezone.utc)


@contextmanager
def connect(store):
    path = store_path(store)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with private_directory(path.parent) as directory:
        fd = os.open(path.name, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600, dir_fd=directory)
        os.fchmod(fd, 0o600)
        os.close(fd)
    with closing(sqlite3.connect(path, timeout=10)) as conn:
        conn.row_factory = sqlite3.Row
        conn.executescript(SCHEMA)
        with conn:
            conn.execute('INSERT OR IGNORE INTO maintenance_policy VALUES(1,?,?)', (json.dumps(defaults()), '{}'))
        yield conn


def _read(conn):
    row = conn.execute('SELECT policy_json,state_json FROM maintenance_policy WHERE id=1').fetchone()
    if row is None:
        return dict(policy=defaults(), state={}, log=[])
    policy, state = json.loads(row[0]), json.loads(row[1])
    if not isinstance(policy, dict) or not isinstance(state, dict):
        raise ValueError('Chính sách/trạng thái bảo trì trong kho không hợp lệ.')
    return dict(policy={**defaults(), **policy}, state=state,
                log=[dict(r) | {'ok': bool(r['ok']), 'detail': json.loads(r['detail_json'])}
                     for r in conn.execute('SELECT * FROM maintenance_log ORDER BY id DESC LIMIT 20')])


def status(store):
    """A read must never initialize or migrate the dashboard store."""
    empty = dict(policy=defaults(), state={}, log=[])
    if not store_path(store).exists():
        return empty
    with retention.readonly_snapshot(store_path(store)) as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='maintenance_policy'").fetchone():
            return empty
        return _read(conn)


def backup_directory(value, *, data_dir=None, create=False):
    data_dir = Path(data_dir or paths.DATA_DIR).absolute()
    raw = Path(value).expanduser()
    target = raw.absolute() if raw.is_absolute() else (paths.PROJECT_ROOT / raw).absolute()
    # A relative path must stay in project data, including after normalization.
    if not raw.is_absolute() and not target.resolve().is_relative_to(data_dir.resolve()):
        raise ValueError('Thư mục sao lưu tương đối phải nằm trong data/.')
    ancestor = target
    while not ancestor.exists():
        ancestor = ancestor.parent
    with private_directory(ancestor):
        if ancestor.stat().st_mode & stat.S_IWOTH:
            raise ValueError('Thư mục sao lưu không được nằm trong thư mục cho mọi người ghi.')
    if create:
        target.mkdir(parents=True, exist_ok=True, mode=0o700)
    if target.exists():
        with private_directory(target):
            if target.stat().st_mode & stat.S_IWOTH:
                raise ValueError('Thư mục sao lưu không được cho mọi người ghi.')
    return target


def configure(store, changes):
    if not isinstance(changes, dict) or not changes or set(changes) - set(DEFAULTS):
        raise ValueError('Chính sách bảo trì có khóa không hợp lệ.')
    changes = dict(changes)
    for key, value in changes.items():
        if key in ('prune_job_files_days', 'prune_messages_days'):
            if value is not None and (type(value) is not int or not (7 if key == 'prune_messages_days' else 0) <= value <= 36500):
                raise ValueError('Số ngày dọn tin phải từ 7; số ngày dọn file phải từ 0, hoặc null để tắt.')
        elif key in ('backup_interval_hours', 'backup_keep'):
            if type(value) is not int or not 1 <= value <= (8760 if key.endswith('hours') else 1000):
                raise ValueError('Chu kỳ/ số bản sao lưu cần là số nguyên dương trong giới hạn.')
        elif key == 'backup_enabled' and type(value) is not bool:
            raise ValueError('backup_enabled cần true hoặc false.')
        elif key == 'backup_dir':
            if not isinstance(value, str) or not value or len(value) > 4096:
                raise ValueError('Thư mục sao lưu không hợp lệ.')
            backup_directory(value, create=True)
        elif key == 'backup_passphrase_file' and value is not None:
            from .backups import read_passphrase_file
            if not isinstance(value, str):
                raise ValueError('Đường dẫn file mật khẩu không hợp lệ.')
            read_passphrase_file(value)
            changes[key] = str(Path(value).expanduser().absolute())
    with connect(store) as conn, conn:
        conn.execute('BEGIN IMMEDIATE')
        policy = _read(conn)['policy']
        policy.update(changes)
        conn.execute('UPDATE maintenance_policy SET policy_json=? WHERE id=1', (json.dumps(policy),))
    return status(store)


@contextmanager
def lease(store):
    path = store_path(store)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with private_directory(path.parent) as directory:
        fd = os.open(path.name + '.maintenance-lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600, dir_fd=directory)
    acquired = False
    try:
        os.fchmod(fd, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            acquired = True
        except BlockingIOError:
            pass
        if acquired:
            os.ftruncate(fd, 0)
            os.write(fd, str(os.getpid()).encode())
        yield acquired
    finally:
        os.close(fd)


def run_due(store, db_path, now=None, passphrase_provider=None, *, force=False):
    now = _now(now)
    with lease(store) as acquired:
        if not acquired:
            return {'locked': True, 'actions': []}
        with connect(store) as conn:
            snapshot = _read(conn)
        policy, state = snapshot['policy'], snapshot['state']
        actions = []
        run_error = None

        def due(action, hours):
            last = state.get(action + '_attempt_at')
            return force or not last or (now - datetime.fromisoformat(last)).total_seconds() >= hours * 3600

        def record(action, ok, detail):
            nonlocal run_error
            at = now.isoformat()
            if not ok and run_error is None:
                run_error = detail['code']
            state.update(last_run_at=at, last_result=run_error or 'ok')
            state[action + '_attempt_at'] = at
            state[action + '_result'] = 'ok' if ok else detail['code']
            if ok:
                state[action + '_at'] = at
            with connect(store) as conn, conn:
                conn.execute('INSERT INTO maintenance_log(at,action,ok,detail_json) VALUES(?,?,?,?)',
                             (at, action, ok, json.dumps(detail)))
                conn.execute('DELETE FROM maintenance_log WHERE id NOT IN (SELECT id FROM maintenance_log ORDER BY id DESC LIMIT 500)')
                conn.execute('UPDATE maintenance_policy SET state_json=? WHERE id=1', (json.dumps(state),))
            actions.append(dict(action=action, ok=ok, detail=detail))

        for action in ('prune_job_files', 'prune_messages', 'backup'):
            enabled = policy['backup_enabled'] if action == 'backup' else policy[action + '_days'] is not None
            if not enabled or not due(action, policy['backup_interval_hours'] if action == 'backup' else 24):
                continue
            try:
                if action == 'prune_job_files':
                    count = retention.prune_files(paths.JSON_DIR, retention.JOB_JSON_PATTERN,
                        lambda: retention.job_file_plan(paths.JSON_DIR, paths.DATA_DIR,
                            policy['prune_job_files_days'], now=now.timestamp()))
                    detail = {'files_deleted': count}
                elif action == 'prune_messages':
                    if policy['prune_messages_days'] < 7:
                        record(action, False, {'code': 'prune_messages_unsafe'})
                        continue
                    if not Path(db_path).is_file():
                        raise ValueError('Database chưa tồn tại.')
                    with Database(db_path) as db:
                        result = db.purge_messages_before(now - timedelta(days=policy['prune_messages_days']))
                    detail = {k: v for k, v in result.items() if type(v) is int}
                    detail['warnings_count'] = len(result.get('warnings', []))
                    if detail['warnings_count']:
                        record(action, False, {**detail, 'code': 'prune_messages_partial'})
                        continue
                else:
                    secret = (passphrase_provider() if passphrase_provider is not None
                              else passphrase(policy['backup_passphrase_file'], interactive=False))
                    if not secret:
                        record(action, False, {'code': 'backup_no_passphrase'})
                        continue
                    directory = backup_directory(policy['backup_dir'], create=True)
                    stamp = now.strftime('%Y%m%dT%H%M%S%fZ')
                    sources = list(dict.fromkeys((Path(db_path).absolute(), store_path(store))))
                    for source in sources:
                        create_encrypted_backup(source, directory / f'{source.stem}-backup-{stamp}.sqlite3.enc', secret)
                    deleted = retention.prune_files(directory, retention.BACKUP_FILE_PATTERN,
                        lambda: retention.backup_plan(directory, db_path, policy['backup_keep']))
                    detail = {'backups_created': len(sources), 'files_deleted': deleted}
                record(action, True, detail)
            except Exception:
                # Never persist exceptions: they can contain secrets or message text.
                record(action, False, {'code': action + '_failed'})
        return {'locked': False, 'actions': actions}


class MaintenanceWorker:
    def __init__(self, store, db_path):
        self.stop = threading.Event()
        def work():
            while not self.stop.is_set():
                try:
                    run_due(store, db_path)
                except (OSError, ValueError, sqlite3.Error):
                    pass
                self.stop.wait(600)
        self.thread = threading.Thread(target=work, name='telegram-maintenance', daemon=True)
        self.thread.start()

    def close(self):
        self.stop.set()
        self.thread.join()
