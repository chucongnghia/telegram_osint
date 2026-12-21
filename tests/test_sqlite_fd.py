"""Database helpers must preserve SQLite's process-wide POSIX inode locks."""
from contextlib import ExitStack, closing, nullcontext
import importlib.util
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from telegram_demo import alerts, backups, health, maintenance, retention, watch_budget
from telegram_demo.dashboard_core.accounts import AccountStore
from telegram_demo.dashboard_core.jobs import JobStore
from telegram_demo.longterm_watch import WatchManager
from telegram_demo.private_io import ensure_private_db_file, private_directory
from telegram_demo.sqlite_util import readonly_connection
from telegram_demo.storage import Database

# An ordinary WAL writer can coexist with a reader. EXCLUSIVE locking_mode
# instead needs the main DB's exclusive POSIX lock, exposing a stray raw close.
PROBE = '''
import sqlite3, sys
with sqlite3.connect(sys.argv[1], timeout=0) as conn:
    conn.execute('PRAGMA locking_mode=EXCLUSIVE')
    try:
        conn.execute('BEGIN EXCLUSIVE')
    except sqlite3.OperationalError as exc:
        if 'locked' not in str(exc).lower():
            raise
        print('locked')
    else:
        print('acquired')
'''


class PrivateDatabaseFileTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.path = self.root / 'private.sqlite3'

    def test_create_private_regular_file(self):
        ensure_private_db_file(self.path)
        self.assertTrue(stat.S_ISREG(self.path.lstat().st_mode))
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(self.path.stat().st_size, 0)

    def test_existing_file_mode_fixed_without_open_or_content_change(self):
        self.path.write_bytes(b'preserve contents')
        inode = self.path.stat().st_ino
        for mode in (0o644, 0o400, 0o600, 0o700):
            with self.subTest(mode=oct(mode)):
                self.path.chmod(mode)
                with patch('telegram_demo.private_io.os.open', side_effect=AssertionError('raw open')):
                    ensure_private_db_file(self.path)
                self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
                self.assertEqual(self.path.stat().st_ino, inode)
                self.assertEqual(self.path.read_bytes(), b'preserve contents')

    def test_symlink_and_dangling_symlink_refused(self):
        target = self.root / 'target'
        for exists in (False, True):
            with self.subTest(exists=exists):
                if exists:
                    target.write_text('untouched')
                    target.chmod(0o644)
                self.path.symlink_to(target)
                with self.assertRaises(OSError):
                    ensure_private_db_file(self.path)
                self.path.unlink()
                if exists:
                    self.assertEqual(target.read_text(), 'untouched')
                    self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o644)
                else:
                    self.assertFalse(target.exists())

    def test_non_regular_files_refused_without_opening(self):
        for kind in ('directory', 'fifo'):
            with self.subTest(kind=kind):
                self.path.mkdir() if kind == 'directory' else os.mkfifo(self.path)
                with patch('telegram_demo.private_io.os.open', side_effect=AssertionError('raw open')):
                    with self.assertRaisesRegex(ValueError, 'file thường'):
                        ensure_private_db_file(self.path)
                self.path.rmdir() if kind == 'directory' else self.path.unlink()

    def test_create_race_rechecks_winner_without_opening_it(self):
        original_open = os.open
        def race(path, flags, mode, **kwargs):
            self.assertTrue(flags & os.O_EXCL)
            self.path.write_text('created by another process')
            self.path.chmod(0o644)
            return original_open(path, flags, mode, **kwargs)
        with patch('telegram_demo.private_io.os.open', side_effect=race) as opened:
            ensure_private_db_file(self.path)
        self.assertEqual(opened.call_count, 1)
        self.assertEqual(self.path.read_text(), 'created by another process')
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)

    def test_dir_fd_creation_and_mode_fix(self):
        with private_directory(self.root) as directory:
            ensure_private_db_file(self.path.name, dir_fd=directory)
            self.path.chmod(0o644)
            with patch('telegram_demo.private_io.os.open', side_effect=AssertionError('raw open')):
                ensure_private_db_file(self.path.name, dir_fd=directory)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)

    def test_maintenance_keeps_symlink_ancestor_protection(self):
        alias = self.root / 'alias'
        alias.symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(OSError):
            with maintenance.connect(alias / self.path.name):
                self.fail('symlink ancestor accepted')
        self.assertFalse(self.path.exists())


class SQLiteDescriptorLockTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.path = self.root / 'dashboard.sqlite3'
        # Initialize all schemas before taking the protected read transaction.
        with Database(self.path):
            pass
        AccountStore(self.path)
        with closing(JobStore(self.path)), closing(WatchManager(self.path, run_workers=False)), \
                closing(alerts.AlertDispatcher(self.path, {})), maintenance.connect(self.path), \
                watch_budget.open_budget(self.path):
            pass

    def probe(self):
        child = subprocess.run([sys.executable, '-c', PROBE, str(self.path)],
                               capture_output=True, text=True, timeout=10)
        self.assertEqual(child.returncode, 0, child.stderr)
        self.assertIn(child.stdout.strip(), ('locked', 'acquired'))
        return child.stdout.strip()

    def protect(self, stack):
        holder = stack.enter_context(closing(sqlite3.connect(self.path)))
        self.assertEqual(holder.execute('PRAGMA journal_mode').fetchone()[0], 'wal')
        holder.execute('BEGIN')
        holder.execute('SELECT COUNT(*) FROM messages').fetchone()
        self.assertTrue(holder.in_transaction)
        self.assertEqual(self.probe(), 'locked')
        return holder

    def test_each_helper_preserves_read_transaction_locks(self):
        helpers = {
            'ensure_private_db_file': lambda: nullcontext(ensure_private_db_file(self.path)),
            'maintenance.connect': lambda: maintenance.connect(self.path),
            'retention.readonly_snapshot': lambda: retention.readonly_snapshot(self.path),
            'retention.dashboard_state': lambda: retention.dashboard_state(self.root),
            'sqlite_util.readonly_connection': lambda: readonly_connection(self.path),
            'watch_budget.open_budget': lambda: watch_budget.open_budget(self.path),
            'accounts.AccountStore': lambda: nullcontext(AccountStore(self.path)),
            'alerts.AlertDispatcher': lambda: closing(alerts.AlertDispatcher(self.path, {})),
            'longterm_watch.WatchManager': lambda: closing(WatchManager(self.path, run_workers=False)),
            'jobs.JobStore': lambda: closing(JobStore(self.path)),
            'storage.Database': lambda: Database(self.path),
        }
        for name, helper in helpers.items():
            with self.subTest(helper=name), ExitStack() as stack:
                holder = self.protect(stack)
                with helper():
                    self.assertEqual(self.probe(), 'locked')
                # Closing the helper's connections/leases must preserve locks too.
                self.assertEqual(self.probe(), 'locked')
                self.assertTrue(holder.in_transaction)
            self.assertEqual(self.probe(), 'acquired')

    def test_health_preserves_read_transaction_locks(self):
        with ExitStack() as stack:
            self.protect(stack)
            result = health.collect_health(self.path, self.path, data_dir=self.root, media_dirs=[],
                                           config_path=self.root / 'missing.json', jev_configured=False)
            self.assertFalse({'database', 'dashboard'} & {c['name'] for c in result['checks']})
            self.assertEqual(self.probe(), 'locked')
        self.assertEqual(self.probe(), 'acquired')

    @unittest.skipUnless(importlib.util.find_spec('cryptography'), 'cryptography unavailable')
    def test_encrypted_backup_preserves_read_transaction_locks_and_wal_data(self):
        with ExitStack() as stack:
            holder = self.protect(stack)
            with holder:
                holder.execute('INSERT INTO maintenance_log VALUES(1,?,?,?,?)',
                               ('now', 'fixture', 1, '{}'))
            holder.execute('BEGIN')
            holder.execute('SELECT * FROM maintenance_log').fetchall()
            target = self.root / 'backup.sqlite3.enc'
            backups.create_encrypted_backup(self.path, target, 'test passphrase')
            self.assertEqual(self.probe(), 'locked')
            restored = self.root / 'restored.sqlite3'
            backups.restore_encrypted_backup(target, restored, 'test passphrase')
            with closing(sqlite3.connect(restored)) as conn:
                self.assertEqual(conn.execute('SELECT action FROM maintenance_log').fetchone()[0], 'fixture')
        self.assertEqual(self.probe(), 'acquired')

    def test_probe_detects_historical_raw_close_bug(self):
        # Only temporary data, with no writes after releasing the protected lock.
        with ExitStack() as stack:
            self.protect(stack)
            fd = os.open(self.path, os.O_RDONLY)
            os.close(fd)
            self.assertEqual(self.probe(), 'acquired')

    def test_shared_sidecar_lease_liveness_and_release(self):
        with ExitStack() as stack:
            self.protect(stack)
            first, second = JobStore(self.path), None
            try:
                with retention.dashboard_state(self.root) as (_, live):
                    self.assertTrue(live)
                second = JobStore(self.path)
                first.close()
                with retention.dashboard_state(self.root) as (_, live):
                    self.assertTrue(live)
                second.close()
                with retention.dashboard_state(self.root) as (_, live):
                    self.assertFalse(live)
                self.assertEqual(self.probe(), 'locked')
            finally:
                first.close()
                if second is not None:
                    second.close()
        self.assertEqual(stat.S_IMODE(Path(str(self.path) + '.live-lock').stat().st_mode), 0o600)

    def test_snapshot_is_private_readonly_stable_and_includes_wal(self):
        with closing(sqlite3.connect(self.path)) as writer:
            with writer:
                writer.execute('INSERT INTO maintenance_log VALUES(1,?,?,?,?)', ('now', 'wal', 1, '{}'))
            self.assertGreater(Path(str(self.path) + '-wal').stat().st_size, 0)
            with retention.readonly_snapshot(self.path) as snapshot:
                filename = snapshot.execute('PRAGMA database_list').fetchone()[2]
                self.assertEqual(stat.S_IMODE(Path(filename).stat().st_mode), 0o600)
                self.assertEqual(snapshot.execute('SELECT action FROM maintenance_log').fetchone()[0], 'wal')
                with writer:
                    writer.execute('DELETE FROM maintenance_log')
                self.assertEqual(snapshot.execute('SELECT COUNT(*) FROM maintenance_log').fetchone()[0], 1)
                with self.assertRaisesRegex(sqlite3.OperationalError, 'readonly'):
                    snapshot.execute('DELETE FROM maintenance_log')
            self.assertFalse(Path(filename).exists())

    def test_snapshot_rejects_symlink_database_and_wal(self):
        alias = self.root / 'alias.sqlite3'
        alias.symlink_to(self.path)
        with self.assertRaises(OSError):
            with retention.readonly_snapshot(alias):
                self.fail('symlink database accepted')
        wal = Path(str(self.path) + '-wal')
        wal.symlink_to(self.path)
        with self.assertRaises(OSError):
            with retention.readonly_snapshot(self.path):
                self.fail('symlink WAL accepted')

    def test_missing_scan_creates_no_database_or_lease(self):
        missing = self.root / 'missing'
        with retention.dashboard_state(missing) as state:
            self.assertEqual(state, (None, False))
        self.assertFalse(missing.exists())
        lease = Path(str(self.path) + '.live-lock')
        lease.unlink()
        with retention.dashboard_state(self.root) as (_, live):
            self.assertFalse(live)
        self.assertFalse(lease.exists())


if __name__ == '__main__':
    unittest.main()
