"""Offline optional watch processing, durable budgets and interface contracts."""
import asyncio
import base64
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sqlite3
import stat
import threading
import unittest
from unittest.mock import Mock, patch

import test_longterm_watch as fixture
import test_watch_cli as cli_fixture
import test_dashboard_accounts as accounts_fixture
from telegram_demo import longterm_watch as lw, paths
from telegram_demo.analyzer import analyze
from telegram_demo.image_ocr import OCRError
from telegram_demo.collection_jev import CollectionJev
from telegram_demo.storage import Database
from telegram_demo.watch_media import MAX_PHOTO_BYTES
from telegram_demo.dashboard_core.http import minimum_role

PNG = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aZ1cAAAAASUVORK5CYII=')
OCR_TEXT = 'Hãy mua bán ma túy liên hệ 0901234567 https://fixture.example'


def photo(mid, size=50):
    msg = fixture.message(mid, text='caption')
    msg.photo = fixture.SimpleNamespace(sizes=[fixture.SimpleNamespace(size=size)])
    return msg


class WatchOptionsTests(unittest.TestCase):
    setUp = fixture.WatchTests.setUp
    close_managers = fixture.WatchTests.close_managers
    manager = fixture.WatchTests.manager
    factory = fixture.WatchTests.factory
    snapshot = fixture.WatchTests.snapshot
    wait = fixture.WatchTests.wait
    pause = fixture.WatchTests.pause
    watching = fixture.WatchTests.watching

    def create(self, manager, options=None):
        return manager.create(self.database, 'collection', self.source, fixture.SINCE.isoformat(), options=options)

    def tick(self, manager, watch):
        return asyncio.run(manager._tick(manager._row(watch['id'], 'collection')))

    def records(self):
        with Database(self.database) as db:
            return [json.loads(row[0]) for row in db.conn.execute('SELECT record_json FROM messages ORDER BY CAST(message_id AS INTEGER)')]

    def media_patches(self):
        media = patch.object(paths, 'MEDIA_DIR', self.root / 'media')
        media.start(); self.addCleanup(media.stop)
        engine = Mock()
        engine.recognize.return_value = {'text': OCR_TEXT, 'words': [], 'provider': 'tesseract'}
        ocr = patch('telegram_demo.record_ocr.LocalOCR', return_value=engine)
        ocr.start(); self.addCleanup(ocr.stop)
        async def download(message, file):
            file.write(PNG)
        self.client.download_media = Mock(side_effect=download)
        return engine

    def test_options_defaults_migration_validation_and_merge(self):
        manager = self.manager(run_workers=False)
        watch = self.create(manager)
        self.assertEqual(watch['options'], {'ocr': False, 'jev': False})
        manager.set_options(watch['id'], 'collection', {'ocr': True})
        self.assertEqual(manager.set_options(watch['id'], 'collection', {'jev': True})['options'], {'ocr': True, 'jev': True})
        for options in ([], None, {'ocr': 1}, {'jev': 'true'}, {'api_key': 'SECRET'}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                manager.set_options(watch['id'], 'collection', options)
        with self.assertRaises(LookupError):
            manager.set_options(watch['id'], 'other', {'ocr': False})
        with self.assertRaises(ValueError):
            self.create(manager, {'extra': True})
        for limit in (True, -1, 1.5, '2', 1_000_001):
            with self.assertRaises(ValueError):
                manager.set_jev_daily_limit(limit)
        manager.close()
        reopened = self.manager(run_workers=False)
        self.assertEqual(reopened.list('collection')[0]['options'], {'ocr': True, 'jev': True})
        self.assertIn('options_json', [r[1] for r in reopened._store.execute('PRAGMA table_info(longterm_watches)')])
        reopened.close()
        with closing(sqlite3.connect(self.store)) as legacy:
            legacy.execute('ALTER TABLE longterm_watches DROP COLUMN options_json')
            legacy.commit()
        migrated = self.manager(run_workers=False)
        self.assertEqual(migrated.list('collection')[0]['options'], {'ocr': False, 'jev': False})
        self.assertEqual(migrated._store.execute('SELECT options_json FROM longterm_watches').fetchone()[0], '{}')

    def test_ocr_evidence_analysis_private_media_and_thorough_delete(self):
        engine = self.media_patches()
        self.client.messages[10] = [photo(1)]
        manager = self.manager(run_workers=False)
        watch = self.create(manager, {'ocr': True})
        self.assertFalse(self.tick(manager, watch))
        record = self.records()[0]
        self.assertEqual(record['ocr_text'], OCR_TEXT)
        self.assertEqual(record['analysis'], analyze(record, ocr_text=OCR_TEXT))
        self.assertNotEqual(record['analysis'], analyze(record))
        self.assertTrue(record['pipeline_status']['ocr_done'])
        self.assertTrue(record['pipeline_status']['downloaded'])
        image = Path(record['media_path'])
        self.assertEqual(image, self.root / 'media/watch' / watch['id'] / '1.jpg')
        engine.recognize.assert_called_once_with(str(image))
        self.assertEqual(stat.S_IMODE(image.stat().st_mode), 0o600)
        for directory in (image.parent, image.parent.parent, self.root / 'media'):
            self.assertEqual(stat.S_IMODE(directory.stat().st_mode), 0o700)
        with Database(self.database) as db:
            result = db.delete_message(db.conn.execute('SELECT id FROM messages').fetchone()[0])
        self.assertEqual(result['files_deleted'], 1)
        self.assertFalse(image.exists())

    def test_ocr_cap_cursor_and_immediate_full_signal(self):
        self.media_patches()
        self.client.messages[10] = [photo(i) for i in range(1, 5)]
        manager = self.manager(run_workers=False, ocr_per_tick=2)
        watch = self.create(manager, {'ocr': True})
        self.assertTrue(self.tick(manager, watch))
        self.assertEqual(self.snapshot(manager, watch['id'])['cursor'], 2)
        self.assertEqual(len(self.records()), 2)
        self.assertTrue(self.tick(manager, watch))
        self.assertEqual(self.snapshot(manager, watch['id'])['cursor'], 4)
        self.assertFalse(self.tick(manager, watch))
        self.assertEqual(self.client.calls[1][1]['min_id'], 2)

    def test_retention_removes_owned_watch_photo(self):
        self.media_patches()
        self.client.messages[10] = [photo(1)]
        manager = self.manager(run_workers=False)
        watch = self.create(manager, {'ocr': True})
        self.tick(manager, watch)
        image = Path(self.records()[0]['media_path'])
        with patch.object(paths, 'DATA_DIR', self.root), Database(self.database) as db:
            result = db.purge_messages_before((fixture.SINCE + timedelta(days=1)).isoformat())
        self.assertEqual(result['messages'], 1)
        self.assertEqual(result['files_deleted'], 1)
        self.assertFalse(image.exists())
        self.assertEqual(manager.list('collection')[0]['id'], watch['id'])

    def test_ocr_full_runs_next_tick_without_poll_delay(self):
        self.media_patches()
        self.client.messages[10] = [photo(i) for i in range(1, 4)]
        manager = self.manager(ocr_per_tick=1, poll_seconds=30)
        watch = self.create(manager, {'ocr': True})
        self.watching(manager, watch['id'], 3)
        self.assertGreaterEqual(len(self.client.calls), 4)

    def test_download_failures_and_both_byte_limits_still_save(self):
        engine = self.media_patches()
        self.client.messages[10] = [photo(1), photo(2, MAX_PHOTO_BYTES + 1), photo(3), photo(4)]
        async def download(message, file):
            if message.id == 1:
                raise OSError('PRIVATE_DOWNLOAD_DETAIL')
            if message.id == 4:
                file.write(PNG)
                file.truncate(MAX_PHOTO_BYTES + 1)
                return
            file.write(b'x' * (MAX_PHOTO_BYTES + 1))
        self.client.download_media.side_effect = download
        manager = self.manager(run_workers=False)
        self.tick(manager, self.create(manager, {'ocr': True}))
        records = self.records()
        self.assertEqual(len(records), 4)
        self.assertEqual([r['pipeline_status']['download_error'] for r in records], ['download_failed', 'photo_too_large', 'photo_too_large', 'photo_too_large'])
        self.assertEqual(self.client.download_media.call_count, 3)
        engine.recognize.assert_not_called()
        self.assertNotIn('PRIVATE_DOWNLOAD_DETAIL', str(records))
        self.assertFalse(list((self.root / 'media').rglob('*.part')))

    def test_ocr_failure_and_nonphoto_media(self):
        engine = self.media_patches()
        engine.recognize.side_effect = OCRError('missing_binary', 'PRIVATE_OCR_DETAIL')
        video = fixture.message(2); video.video = object()
        doc = photo(3); doc.document = object()
        self.client.messages[10] = [photo(1), video, doc]
        manager = self.manager(run_workers=False)
        self.tick(manager, self.create(manager, {'ocr': True}))
        records = self.records()
        self.assertEqual(records[0]['pipeline_status']['ocr_error'], 'missing_binary')
        self.assertFalse(records[0]['pipeline_status']['ocr_done'])
        self.assertEqual(self.client.download_media.call_count, 1)
        self.assertNotIn('PRIVATE_OCR_DETAIL', str(records))

    def test_invalid_ocr_output_never_prevents_commit(self):
        engine = self.media_patches()
        engine.recognize.return_value = None
        self.client.messages[10] = [photo(1)]
        manager = self.manager(run_workers=False)
        self.tick(manager, self.create(manager, {'ocr': True}))
        self.assertEqual(self.records()[0]['pipeline_status']['ocr_error'], 'invalid_output')

    def test_symlink_components_and_files_are_refused(self):
        self.media_patches()
        self.client.messages[10] = [photo(1)]
        manager = self.manager(run_workers=False)
        target = self.root / 'outside'; target.mkdir()
        for component in ('media', 'watch', 'watch_id', 'file', 'part'):
            with self.subTest(component=component):
                watch = self.create(manager, {'ocr': True})
                root = self.root / component
                if component == 'media':
                    root.symlink_to(target, target_is_directory=True)
                else:
                    (root / 'watch').mkdir(parents=True)
                    if component == 'watch':
                        (root / 'watch').rmdir()
                        (root / 'watch').symlink_to(target, target_is_directory=True)
                    elif component == 'watch_id':
                        (root / 'watch' / watch['id']).symlink_to(target, target_is_directory=True)
                    else:
                        directory = root / 'watch' / watch['id']; directory.mkdir()
                        (directory / ('1.jpg' if component == 'file' else '1.jpg.part')).symlink_to(target / 'protected')
                with patch.object(paths, 'MEDIA_DIR', root):
                    self.tick(manager, watch)
                self.assertEqual(self.records()[0]['pipeline_status']['download_error'], 'download_failed')
                self.assertFalse((target / 'protected').exists())
        self.client.download_media.assert_not_called()

    def test_pause_during_ocr_discards_records_reuses_download(self):
        engine = self.media_patches()
        self.client.messages[10] = [photo(1)]
        entered, release = threading.Event(), threading.Event()
        def recognize(path):
            entered.set()
            if not release.wait(5):
                raise RuntimeError('test_timeout')
            return {'text': OCR_TEXT}
        engine.recognize.side_effect = recognize
        manager = self.manager()
        watch = self.create(manager, {'ocr': True})
        self.assertTrue(entered.wait(5))
        try:
            manager.pause(watch['id'], 'collection')
            self.assertEqual(self.records(), [])
            self.assertEqual(self.snapshot(manager, watch['id'])['cursor'], 0)
        finally:
            release.set()
        self.pause(manager, watch['id'])
        self.assertEqual(self.records(), [])
        manager.resume(watch['id'], 'collection')
        self.watching(manager, watch['id'], 1)
        self.assertEqual(self.client.download_media.call_count, 1)

    def fake_jev(self, calls, *, used=None, fail=False):
        owner = self
        class FakeJev:
            def __init__(self, *, limit, api_key):
                self.limit, self.key, self.attempts_total = limit, api_key, 0
            def process_run(self, db_path, run_id):
                # Calls occur after both databases commit, and without the lock.
                acquired = owner.current_manager._lock.acquire(blocking=False)
                owner.assertTrue(acquired)
                if acquired:
                    owner.current_manager._lock.release()
                with closing(sqlite3.connect(owner.store)) as conn:
                    count = conn.execute('SELECT COUNT(*) FROM longterm_watch_receipts WHERE run_id=?', (run_id,)).fetchone()[0]
                    owner.assertGreater(count, 0)
                with Database(db_path) as db:
                    owner.assertEqual(db.conn.execute('SELECT id FROM runs WHERE id=?', (run_id,)).fetchone()[0], run_id)
                calls.append((self.limit, db_path, run_id, self.key))
                self.attempts_total = self.limit if used is None else used
                if fail:
                    raise RuntimeError('PRIVATE_KEY_MESSAGE')
        return patch.object(lw, 'CollectionJev', FakeJev)

    def test_jev_after_commit_remaining_global_budget_and_utc_rollover(self):
        day = [datetime(2026, 1, 1, 23, 59, tzinfo=timezone.utc)]
        manager = self.manager(run_workers=False, jev_key_provider=lambda: 'PRIVATE_KEY', clock=lambda: day[0])
        self.current_manager = manager
        manager.set_jev_daily_limit(3)
        first = self.create(manager, {'jev': True})
        second = self.create(manager, {'jev': True})
        self.client.messages[10] = [fixture.message(1), fixture.message(2)]
        calls = []
        with self.fake_jev(calls):
            self.tick(manager, first)
            self.assertEqual(manager.jev_usage()['classified'], 2)
            self.tick(manager, second)
            self.assertEqual([call[0] for call in calls], [2, 1])
            self.client.messages[10].append(fixture.message(3))
            self.tick(manager, first)
            self.assertEqual(self.snapshot(manager, first['id'])['error'], 'jev_budget_exhausted')
            self.tick(manager, first)  # Empty tick preserves a nonfatal warning.
            self.assertEqual(self.snapshot(manager, first['id'])['error'], 'jev_budget_exhausted')
            self.assertEqual(len(self.records()), 3)
            day[0] += timedelta(minutes=2)
            self.client.messages[10].append(fixture.message(4))
            self.tick(manager, first)
        self.assertEqual([call[0] for call in calls], [2, 1, 1])
        self.assertEqual(manager.jev_usage()['classified'], 1)
        self.assertIsNone(self.snapshot(manager, first['id'])['error'])
        with closing(sqlite3.connect(self.store)) as conn:
            self.assertEqual(conn.execute('SELECT * FROM jev_usage ORDER BY day').fetchall(), [('2026-01-01', 3), ('2026-01-02', 1)])
            for table in ('longterm_watches', 'jev_usage', 'watch_jev_batches', 'watch_settings'):
                self.assertNotIn('PRIVATE_KEY', str(conn.execute('SELECT * FROM ' + table).fetchall()))

    def test_no_key_failure_unused_slots_and_rechecks_never_classify(self):
        manager = self.manager(run_workers=False, jev_key_provider=lambda: None)
        watch = self.create(manager, {'jev': True})
        self.client.messages[10] = [fixture.message(1)]
        with patch.object(lw, 'CollectionJev') as classifier:
            self.tick(manager, watch)
            self.assertEqual(self.snapshot(manager, watch['id'])['error'], 'jev_unavailable')
            classifier.assert_not_called()
        self.assertEqual(manager.jev_usage()['classified'], 0)
        manager._jev_key_provider = lambda: 'PRIVATE_KEY'
        self.current_manager = manager
        self.client.messages[10].extend([fixture.message(2), fixture.message(3)])
        calls = []
        with self.fake_jev(calls, used=1, fail=True):
            self.tick(manager, watch)
        self.assertEqual(manager.jev_usage()['classified'], 1)
        self.assertEqual(self.snapshot(manager, watch['id'])['error'], 'jev_failed')
        self.assertEqual(len(self.records()), 3)
        self.client.messages[10][0].message = 'edited text'
        manager._recheck_pending.add((watch['id'], 1))
        with patch.object(lw, 'CollectionJev') as classifier:
            self.tick(manager, watch)
            classifier.assert_not_called()
        self.assertEqual(self.records()[0]['text'], 'edited text')

    def test_budget_claim_blocks_paid_replay_and_survives_reopen(self):
        manager = self.manager(run_workers=False, jev_key_provider=lambda: 'PRIVATE_KEY')
        manager.set_jev_daily_limit(10)
        self.current_manager = manager
        watch = self.create(manager, {'jev': True})
        self.client.messages[10] = [fixture.message(1)]
        calls = []
        with self.fake_jev(calls):
            self.tick(manager, watch)
            row = manager._row(watch['id'], 'collection')
            run = calls[0][2]
            manager._jev_batch(row, run, 1)
        self.assertEqual(len(calls), 1)
        manager.close()
        reopened = self.manager(run_workers=False)
        self.assertEqual(reopened.jev_usage()['classified'], 1)
        self.assertEqual(reopened.jev_usage()['limit'], 10)

    def test_env_key_forwarding_without_process_environment_mutation(self):
        with patch.dict(os.environ, {'TYPESAFE_API_KEY': 'ENV_PRIVATE_KEY'}):
            self.assertEqual(CollectionJev(api_key='MEMORY_PRIVATE_KEY').client._api_key, 'MEMORY_PRIVATE_KEY')
            self.assertEqual(CollectionJev().client._api_key, 'ENV_PRIVATE_KEY')
            manager = self.manager(run_workers=False)
            self.assertEqual(manager._jev_key_provider(), 'ENV_PRIVATE_KEY')
            watch = self.create(manager, {'jev': True})
            self.current_manager = manager
            self.client.messages[10] = [fixture.message(1)]
            calls = []
            with self.fake_jev(calls):
                self.tick(manager, watch)
            self.assertEqual(calls[0][3], 'ENV_PRIVATE_KEY')
            self.assertEqual(os.environ['TYPESAFE_API_KEY'], 'ENV_PRIVATE_KEY')

    def test_two_managers_reserve_same_global_budget_without_holding_lock(self):
        manager = self.manager(run_workers=False, jev_key_provider=lambda: 'PRIVATE_KEY')
        other = self.manager(run_workers=False, jev_key_provider=lambda: 'PRIVATE_KEY')
        manager.set_jev_daily_limit(1)
        first, second = self.create(manager), self.create(other)
        entered, release = threading.Event(), threading.Event()
        class BlockingJev:
            attempts_total = 0
            def __init__(self, **kwargs):
                pass
            def process_run(self, *_args):
                entered.set()
                if not release.wait(5):
                    raise RuntimeError('test_timeout')
                self.attempts_total = 1
        result = []
        thread = threading.Thread(target=lambda: result.append(manager._jev_batch(manager._row(first['id'], 'collection'), 123, 1)))
        with patch.object(lw, 'CollectionJev', BlockingJev):
            thread.start()
            try:
                self.assertTrue(entered.wait(5))
                self.assertTrue(manager._lock.acquire(blocking=False))
                manager._lock.release()
                self.assertEqual(other.jev_usage()['classified'], 1)
                self.assertEqual(other._jev_batch(other._row(second['id'], 'collection'), 124, 1), 'jev_budget_exhausted')
            finally:
                release.set()
                thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(result, ['jev_budget_exhausted'])
        self.assertEqual(manager.jev_usage()['classified'], 1)


class WatchOptionCliTests(unittest.TestCase):
    setUp = cli_fixture.WatchCliTests.setUp
    cli = cli_fixture.WatchCliTests.cli
    rows = cli_fixture.WatchCliTests.rows
    add = cli_fixture.WatchCliTests.add

    def test_add_set_list_and_global_config(self):
        watch = self.add('@fixture', '--ocr', '--jev')
        self.assertEqual(watch['options'], {'ocr': True, 'jev': True})
        self.assertEqual(self.cli('set', watch['id'][:8], '--ocr', 'off')[0], 0)
        self.assertEqual(self.rows()[0]['options'], {'ocr': False, 'jev': True})
        self.assertEqual(self.cli('set', watch['id'])[0], 2)
        self.assertEqual(self.cli('config', 'jev-daily-limit', '7')[0], 0)
        code, out, _ = self.cli('list')
        self.assertEqual(code, 0)
        self.assertIn('ocr=off,jev=on', out)
        self.assertIn('0/7', out)
        self.assertEqual(self.cli('config', 'jev-daily-limit', '-1')[0], 2)


class WatchOptionDashboardTests(unittest.TestCase):
    setUp = accounts_fixture.AccountsTest.setUp
    request = accounts_fixture.AccountsTest.request
    enable = accounts_fixture.AccountsTest.enable

    def test_options_routes_validation_roles_usage_and_audit(self):
        self.enable()
        tokens = {role: self.store.new_session(self.store.user(role)) for role in ('viewer', 'reviewer', 'admin')}
        manager = lw.WatchManager(self.root / 'data/dashboard.sqlite3', run_workers=False)
        self.app._watches = manager
        source = {'id': 1, 'namespace': 'telegram', 'peer_type': 'channel', 'telegram_id': '10', 'username': 'one'}
        watch = manager.create(self.db, self.db.name, source, fixture.SINCE.isoformat())
        route = f"/api/watches/{watch['id']}/options"
        self.assertEqual(minimum_role('POST', route), 'admin')
        for role in ('viewer', 'reviewer'):
            for path, data in ((route, {'db': self.db.name, 'options': {'ocr': True}}),
                               ('/api/settings', {'jev_daily_limit': 7}),
                               ('/api/watches', {'db': self.db.name, 'source_id': 1, 'since': fixture.SINCE.isoformat(), 'options': {'jev': True}})):
                self.assertEqual(self.request('POST', path, data, token=tokens[role])[0], 403)
        for options in ({'jev': 'true'}, {'ocr': 1}, {'key': 'PRIVATE_KEY'}, None):
            status, _, _ = self.request('POST', route, {'db': self.db.name, 'options': options}, token=tokens['admin'])
            self.assertEqual(status, 400)
        status, _, raw = self.request('POST', route, {'db': self.db.name, 'options': {'ocr': True, 'jev': True}}, token=tokens['admin'])
        self.assertEqual(status, 200, raw)
        self.assertEqual(json.loads(raw)['watch']['options'], {'ocr': True, 'jev': True})
        status, _, raw = self.request('POST', '/api/settings', {'jev_daily_limit': 7}, token=tokens['admin'])
        self.assertEqual(status, 200, raw)
        self.assertEqual(json.loads(raw)['config']['jev_daily_limit'], 7)
        self.assertEqual(self.request('POST', '/api/settings', {'jev_daily_limit': True}, token=tokens['admin'])[0], 400)
        status, _, raw = self.request('GET', f'/api/watches?db={self.db.name}', token=tokens['viewer'])
        self.assertEqual(status, 200, raw)
        self.assertEqual(json.loads(raw)['jev_usage']['limit'], 7)
        self.assertEqual(json.loads(raw)['items'][0]['options']['jev'], True)
        self.assertTrue(any(row['action'] == 'watch_options_change' for row in self.store.audit_rows()))
        self.assertNotIn('PRIVATE_KEY', str(self.store.audit_rows()))

    def test_dashboard_create_options_and_in_memory_key_provider(self):
        self.app._session = Mock(return_value='fixture')
        self.app._watch_source = Mock(return_value={'id': 1, 'namespace': 'telegram', 'peer_type': 'channel', 'telegram_id': '10'})
        self.app._jev_key = 'PRIVATE_KEY'
        with patch.object(lw.WatchManager, '_start'):
            watch = self.app.create_watch({'db': self.db.name, 'source_id': 1, 'since': fixture.SINCE.isoformat(), 'options': {'ocr': True, 'jev': True}})['watch']
        self.assertTrue(watch['options']['ocr'])
        self.assertEqual(self.app._watches._jev_key_provider(), 'PRIVATE_KEY')
        self.app._jev_key = 'ROTATED_PRIVATE_KEY'
        self.assertEqual(self.app._watches._jev_key_provider(), 'ROTATED_PRIVATE_KEY')
        self.assertNotIn('PRIVATE_KEY', str(watch))
