"""Offline scheduler, retention protection, locking and health checks."""
from contextlib import closing, redirect_stdout
from datetime import datetime, timedelta, timezone
import io
import json
import os
from pathlib import Path
import sqlite3
import sys
import subprocess
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from telegram_demo import health, maintenance, paths, retention
from telegram_demo.cli import health as health_cli, maintenance as maintenance_cli
from telegram_demo.dashboard_core.jobs import JobStore
from telegram_demo.longterm_watch import WatchManager
from telegram_demo.storage import Database

NOW = datetime(2026, 12, 8, 12, tzinfo=timezone.utc)


class MaintenanceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.data, self.json = self.root / 'data', self.root / 'json_folder'
        self.data.mkdir(mode=0o700)
        self.json.mkdir(mode=0o700)
        patcher = patch.multiple(paths, DATA_DIR=self.data, JSON_DIR=self.json, PROJECT_ROOT=self.root, MEDIA_DIR=self.root / 'media')
        patcher.start()
        self.addCleanup(patcher.stop)
        self.db = self.data / 'collection.sqlite3'
        self.store = self.data / 'dashboard.sqlite3'
        with Database(self.db) as db:
            db.save_payload({'backend': 'web', 'posts': [
                {'channel': 'old', 'message_id': 1, 'text': 'PRIVATE_MESSAGE', 'posted_at': '2026-01-01T00:00:00Z'},
                {'channel': 'new', 'message_id': 2, 'text': 'recent', 'posted_at': NOW.isoformat()},
            ]})
        env = patch.dict(os.environ, {}, clear=True)
        env.start()
        self.addCleanup(env.stop)

    def configure(self, changes):
        return maintenance.configure(self.store, changes)

    def run_at(self, now=NOW, provider=None, **kwargs):
        return maintenance.run_due(self.store, self.db, now, provider, **kwargs)

    def test_defaults_off_idempotent_readonly_status(self):
        self.assertFalse(self.store.exists())
        self.assertFalse(maintenance.status(self.store)['policy']['backup_enabled'])
        self.assertFalse(self.store.exists())
        self.assertEqual(self.run_at()['actions'], [])
        self.assertEqual(self.run_at()['actions'], [])
        policy = maintenance.status(self.store)['policy']
        self.assertEqual(policy['backup_keep'], 7)
        self.assertEqual(policy['backup_dir'], str(self.data / 'backups'))

    def test_due_not_due_force_and_private_directory(self):
        directory = self.data / 'backups'
        self.configure({'backup_enabled': True, 'backup_dir': str(directory)})
        self.assertEqual(directory.stat().st_mode & 0o777, 0o700)
        def fake_backup(source, target, secret):
            self.assertEqual(secret, 'private-secret')
            target.write_bytes(b'ciphertext')
            target.chmod(0o600)
        with patch.object(maintenance, 'create_encrypted_backup', side_effect=fake_backup) as backup:
            self.assertTrue(all(a['ok'] for a in self.run_at(provider=lambda: 'private-secret')['actions']))
            self.assertEqual(backup.call_count, 2)
            self.assertEqual(self.run_at(NOW + timedelta(hours=23), lambda: 'private-secret')['actions'], [])
            self.run_at(NOW + timedelta(hours=24), lambda: 'private-secret')
            self.assertEqual(backup.call_count, 4)
            self.run_at(NOW + timedelta(hours=25), lambda: 'private-secret', force=True)
            self.assertEqual(backup.call_count, 6)
        self.assertNotIn('private-secret', json.dumps(maintenance.status(self.store)))

    def test_no_passphrase_records_code_and_does_not_run_backup(self):
        self.configure({'backup_enabled': True})
        with patch.object(maintenance, 'create_encrypted_backup') as backup:
            result = self.run_at()
            backup.assert_not_called()
        self.assertEqual(result['actions'][0]['detail']['code'], 'backup_no_passphrase')
        status = maintenance.status(self.store)
        self.assertEqual(status['state']['backup_result'], 'backup_no_passphrase')
        self.assertNotIn('backup_at', status['state'])
        self.assertEqual(status['log'][0]['detail'], {'code': 'backup_no_passphrase'})

    def test_scheduled_prune_reuses_plans_and_preserves_active_jobs_watched_entity(self):
        jobs = JobStore(self.store)
        self.addCleanup(jobs.close)
        manager = WatchManager(self.store, run_workers=False)
        self.addCleanup(manager.close)
        with Database(self.db) as db:
            entity = dict(db.conn.execute("SELECT * FROM entities WHERE username='old'").fetchone())
        source = {'id': entity['id'], 'namespace': 'telegram', 'username': 'old', 'telegram_id': 10, 'peer_type': 'channel', 'title': 'Old', 'kind': 'channel'}
        manager.create(self.db, self.db.name, source, NOW.isoformat(), 'session')
        with jobs.conn:
            jobs.conn.execute('INSERT INTO dashboard_jobs VALUES(?,?,?,?,?,?,?,?)',
                              ('a' * 32, 'collect', 'running', NOW.isoformat(), None, None, None, '{}'))
        for identifier in ('a', 'b'):
            file = self.json / f'dashboard_{identifier * 32}.json'
            file.write_text('{}')
            os.utime(file, ((NOW - timedelta(days=90)).timestamp(),) * 2)
        self.configure({'prune_job_files_days': 7, 'prune_messages_days': 30})
        real_plan = retention.job_file_plan
        real_purge = Database.purge_messages_before
        calls = []
        def purge(db, *args, **kwargs):
            calls.append(args)
            return real_purge(db, *args, **kwargs)
        with patch.object(retention, 'job_file_plan', wraps=real_plan) as planner, patch.object(Database, 'purge_messages_before', new=purge):
            result = self.run_at()
        self.assertTrue(all(a['ok'] for a in result['actions']), result)
        self.assertGreaterEqual(planner.call_count, 2)
        self.assertEqual(len(calls), 1)
        self.assertTrue((self.json / f'dashboard_{"a" * 32}.json').exists())
        self.assertFalse((self.json / f'dashboard_{"b" * 32}.json').exists())
        with Database(self.db, readonly=True) as db:
            self.assertEqual(db.conn.execute('SELECT COUNT(*) FROM messages').fetchone()[0], 1)
            self.assertIsNotNone(db.conn.execute('SELECT id FROM entities WHERE id=?', (entity['id'],)).fetchone())
            self.assertNotIn('PRIVATE_MESSAGE', ''.join(r[0] for r in db.conn.execute('SELECT payload_json FROM runs')))
        self.assertNotIn('PRIVATE_MESSAGE', json.dumps(maintenance.status(self.store)))
        self.assertEqual(self.run_at(NOW + timedelta(hours=2))['actions'], [])

    def test_policy_validation_and_corrupt_unsafe_policy_defense(self):
        for changes in ({'prune_messages_days': 6}, {'prune_messages_days': True}, {'backup_keep': 0},
                        {'backup_enabled': 'true'}, {'unknown': 1}, {'backup_dir': '../outside'}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.configure(changes)
        directory = self.root / 'unsafe'
        directory.mkdir(mode=0o777)
        directory.chmod(0o777)
        with self.assertRaises(ValueError):
            self.configure({'backup_dir': str(directory)})
        with maintenance.connect(self.store) as conn, conn:
            conn.execute('UPDATE maintenance_policy SET policy_json=?', (json.dumps({'prune_messages_days': 2}),))
        result = self.run_at()
        self.assertEqual(result['actions'][0]['detail']['code'], 'prune_messages_unsafe')

    def test_concurrent_lease_and_no_sensitive_exception_in_logs(self):
        self.configure({'backup_enabled': True})
        entered, release = threading.Event(), threading.Event()
        def blocked(*_):
            entered.set()
            self.assertTrue(release.wait(5))
            raise ValueError('PRIVATE_SECRET and PRIVATE_MESSAGE')
        with patch.object(maintenance, 'create_encrypted_backup', side_effect=blocked):
            thread = threading.Thread(target=lambda: self.run_at(provider=lambda: 'key'))
            thread.start()
            try:
                self.assertTrue(entered.wait(5))
                result = self.run_at(provider=lambda: 'key')
                self.assertTrue(result['locked'])
                state = health.lock_status(str(self.store) + '.maintenance-lock')
                self.assertEqual(state, {'held': True, 'pid': os.getpid()})
            finally:
                release.set()
                thread.join(timeout=5)
            self.assertFalse(thread.is_alive())
        self.assertFalse(health.lock_status(str(self.store) + '.maintenance-lock')['held'])
        self.assertNotIn('PRIVATE_', json.dumps(maintenance.status(self.store)))

    def test_lock_excludes_another_process(self):
        script = ('import json,sys; from telegram_demo.maintenance import run_due; '
                  'print(json.dumps(run_due(sys.argv[1], sys.argv[2])))')
        with maintenance.lease(self.store) as held:
            self.assertTrue(held)
            child = subprocess.run([sys.executable, '-c', script, str(self.store), str(self.db)],
                env={'PYTHONPATH': str(Path(__file__).resolve().parents[1] / 'src')},
                capture_output=True, text=True, timeout=10)
            self.assertEqual(child.returncode, 0, child.stderr)
            self.assertTrue(json.loads(child.stdout)['locked'])

    def test_passphrase_file_policy_and_scheduled_backup_retention_share_plan(self):
        secret = self.root / 'key'
        secret.write_text('PRIVATE_SECRET')
        secret.chmod(0o644)
        with self.assertRaises(ValueError):
            self.configure({'backup_passphrase_file': str(secret)})
        secret.chmod(0o400)
        self.configure({'backup_enabled': True, 'backup_passphrase_file': str(secret), 'backup_keep': 2})
        directory = self.data / 'backups'
        directory.mkdir(mode=0o700)
        old = directory / 'collection-backup-old.sqlite3.enc'
        old.write_bytes(b'old encrypted snapshot')
        os.utime(old, (1, 1))
        def backup(source, target, passphrase):
            self.assertEqual(passphrase, 'PRIVATE_SECRET')
            target.write_bytes(b'encrypted snapshot')
        with patch.object(maintenance, 'create_encrypted_backup', side_effect=backup), \
                patch.object(retention, 'backup_plan', wraps=retention.backup_plan) as planner:
            result = self.run_at()
        self.assertTrue(result['actions'][0]['ok'])
        self.assertGreaterEqual(planner.call_count, 2)
        self.assertFalse(old.exists())
        self.assertEqual(len(list(directory.glob('*.enc'))), 2)
        self.assertNotIn('PRIVATE_SECRET', json.dumps(maintenance.status(self.store)))

    def test_log_bounded_to_500(self):
        with maintenance.connect(self.store) as conn, conn:
            conn.executemany('INSERT INTO maintenance_log(at,action,ok,detail_json) VALUES(?,?,?,?)',
                             [(NOW.isoformat(), 'backup', 1, '{}')] * 510)
        self.configure({'backup_enabled': True})
        self.run_at()
        with closing(sqlite3.connect(self.store)) as conn:
            self.assertEqual(conn.execute('SELECT COUNT(*) FROM maintenance_log').fetchone()[0], 500)
        self.assertEqual(len(maintenance.status(self.store)['log']), 20)

    def test_later_success_does_not_hide_earlier_failure(self):
        self.configure({'prune_messages_days': 30, 'backup_enabled': True})
        def backup(source, target, secret):
            target.write_bytes(b'ciphertext')
        with patch.object(Database, 'purge_messages_before', side_effect=ValueError('PRIVATE_FAILURE')), \
                patch.object(maintenance, 'create_encrypted_backup', side_effect=backup):
            result = self.run_at(provider=lambda: 'secret')
        self.assertFalse(result['actions'][0]['ok'])
        self.assertTrue(result['actions'][1]['ok'])
        state = maintenance.status(self.store)['state']
        self.assertEqual(state['last_result'], 'prune_messages_failed')
        self.assertEqual(state['backup_result'], 'ok')
        self.assertNotIn('PRIVATE_FAILURE', json.dumps(state))

    def test_worker_ticks_immediately_and_stops_without_waiting_ten_minutes(self):
        ticked = threading.Event()
        with patch.object(maintenance, 'run_due', side_effect=lambda *_: ticked.set()) as run:
            worker = maintenance.MaintenanceWorker(self.store, self.db)
            try:
                self.assertTrue(ticked.wait(5))
            finally:
                worker.close()
            self.assertFalse(worker.thread.is_alive())
            run.assert_called_once_with(self.store, self.db)

    def test_watch_loop_owns_and_closes_maintenance_worker_for_selected_database(self):
        manager = WatchManager(self.store, run_workers=False, maintenance_db_path=self.db)
        self.addCleanup(manager.close)
        with patch.object(maintenance, 'MaintenanceWorker') as worker, \
                patch('telegram_demo.longterm_watch.threading.Thread') as thread, \
                patch('telegram_demo.longterm_watch.asyncio.run', side_effect=lambda coroutine: coroutine.close()):
            manager._thread_main()
        worker.assert_called_once_with(self.store, self.db)
        worker.return_value.close.assert_called_once_with()
        thread.return_value.start.assert_called_once_with()
        thread.return_value.join.assert_called_once_with()

    def test_health_disk_stale_watch_old_backup_and_no_side_effects(self):
        manager = WatchManager(self.store, run_workers=False)
        self.addCleanup(manager.close)
        with manager._store:
            manager._store.execute("INSERT INTO longterm_watches(id,database_path,database_name,source_json,since,session,status,phase,desired,started_at,updated_at,last_tick_at,interval_seconds) VALUES(?,?,?,?,?,?,'watching','watching',1,?,?,?,30)",
                ('a' * 32, str(self.db), self.db.name, '{}', NOW.isoformat(), 'session', NOW.isoformat(), NOW.isoformat(), (NOW - timedelta(seconds=91)).isoformat()))
        self.configure({'backup_enabled': True})
        with maintenance.connect(self.store) as conn, conn:
            conn.execute('UPDATE maintenance_policy SET state_json=?',
                         (json.dumps({'backup_at': (NOW - timedelta(hours=49)).isoformat(), 'backup_result': 'ok'}),))
        disk = SimpleNamespace(f_bavail=100, f_blocks=10000, f_frsize=1024**2)
        # mode=ro preserves application data while SQLite manages WAL/SHM.
        before = {p: p.read_bytes() for p in self.data.iterdir()
                  if p.is_file() and not p.name.endswith(('-wal', '-shm'))}
        result = health.collect_health(self.db, self.store, now=NOW, statvfs=lambda _: disk, media_dirs=[])
        self.assertEqual(result['status'], 'warn')
        checks = {r['name']: r for r in result['checks']}
        for name in ('disk', 'watches', 'backup'):
            self.assertEqual(checks[name]['status'], 'warn', checks[name])
        self.assertTrue(checks['watches']['detail']['items'][0]['stale'])
        self.assertEqual(checks['schema']['detail']['migration_pending'], False)
        self.assertEqual(checks['counts']['detail']['messages'], 2)
        self.assertNotIn('PRIVATE_MESSAGE', json.dumps(result))
        self.assertEqual({p: p.read_bytes() for p in self.data.iterdir()
                          if p.is_file() and not p.name.endswith(('-wal', '-shm'))}, before)

    def test_health_ok_error_and_migration_pending_without_migrating(self):
        disk = SimpleNamespace(f_bavail=20, f_blocks=100, f_frsize=1024**3)
        result = health.collect_health(self.db, self.store, now=NOW, statvfs=lambda _: disk, media_dirs=[])
        self.assertEqual(result['status'], 'ok', result)
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute('PRAGMA user_version=10')
        result = health.collect_health(self.db, self.store, now=NOW, statvfs=lambda _: disk, media_dirs=[])
        schema = next(c for c in result['checks'] if c['name'] == 'schema')
        self.assertTrue(schema['detail']['migration_pending'])
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], 10)
        result = health.collect_health(self.data / 'missing', self.store, now=NOW, statvfs=lambda _: disk, media_dirs=[])
        self.assertEqual(result['status'], 'error')
        self.assertFalse((self.data / 'missing').exists())

    def test_health_exit_codes_and_maintenance_cli(self):
        for status, code in health.EXIT_CODES.items():
            with patch.object(health_cli, 'collect_health', return_value={'status': status, 'checks': []}), redirect_stdout(io.StringIO()) as output:
                self.assertEqual(health_cli.main(['--json']), code)
                self.assertEqual(json.loads(output.getvalue())['status'], status)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(maintenance_cli.main(['config', 'prune_messages_days', 'null']), 0)
            self.assertEqual(maintenance_cli.main(['status']), 0)
            self.assertEqual(maintenance_cli.main(['run']), 0)
            self.assertEqual(maintenance_cli.main(['run', '--now']), 0)


if __name__ == '__main__':
    unittest.main()
