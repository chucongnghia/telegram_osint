"""Human reviews use temporary DBs and real HTTP handlers without binding sockets."""
from contextlib import closing
from email.message import Message
import hashlib
import io
import json
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from telegram_demo import dashboard_service as ds, evaluation, incitement, paths, reviews
from telegram_demo.storage import Database, SCHEMA_VERSION
from telegram_demo.text_classifier import ClassifierStore


def post(mid=1, *, score=80, category='threat', **fields):
    return {'channel': 'review_fixture', 'message_id': mid, 'text': f'Fixture text {mid}',
            'posted_at': f'2026-01-{mid:02}T00:00:00Z',
            'analysis': {'incitement_score': score, 'incitement_category': category,
                         'incitement_category_vi': incitement.LABELS_VI[category],
                         'analyzer_version': 'fixture-v1'}, **fields}


def classify(db, mid, label, status='success'):
    text = db.conn.execute('SELECT text FROM messages WHERE id=?', (mid,)).fetchone()[0]
    ClassifierStore(db).save(
        {'message_row_id': mid, 'input_sha256': hashlib.sha256(text.encode()).hexdigest(),
         'state': {'text': text}, 'source': {}}, batch_id='fixture', provider='fixture',
        model='fixture', backend_key='fixture', status=status, label=label)


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'reviews.sqlite3'
        patcher = patch.multiple(paths, DATA_DIR=Path(self.temp.name),
                                 MEDIA_DIR=Path(self.temp.name) / 'media')
        patcher.start()
        self.addCleanup(patcher.stop)
        self.db = Database(self.path)
        self.addCleanup(lambda: self.db.close())
        self.db.save_payload({'posts': [post(1), post(2, score=0),
            post(3, score=90, category='call_to_protest'), post(4, score=95), post(5, score=0)]})
        classify(self.db, 2, 'call_to_violence')
        classify(self.db, 3, 'call_to_protest')
        classify(self.db, 5, 'threat')
        classify(self.db, 5, 'criticism')
        self.db.save_payload({'posts': [post(4, score=0, category='criticism')]})

    def test_v7_additive_migration_and_idempotence(self):
        self.db.conn.executescript('DROP TABLE message_reviews; PRAGMA user_version=7;')
        before = list(self.db.conn.iterdump())
        self.db.close()
        self.db = Database(self.path)
        self.assertEqual(self.db.conn.execute('PRAGMA user_version').fetchone()[0], SCHEMA_VERSION)
        self.assertTrue(reviews.supported(self.db.conn))
        # Remove the addition to compare all previous schema/data verbatim.
        self.db.conn.executescript('DROP TABLE message_reviews; PRAGMA user_version=7;')
        self.assertEqual(list(self.db.conn.iterdump()), before)
        self.db.close()
        self.db = Database(self.path)
        review = self.db.add_review(1, status='confirmed', reviewer='a')
        self.db.close()
        self.db = Database(self.path)
        self.assertEqual(self.db.review_history(1), [review])
        self.assertEqual([r['name'] for r in self.db.conn.execute(
            'PRAGMA index_info(idx_message_reviews_message)')], ['message_row_id', 'id'])

    def test_add_history_snapshot_and_durable_recollection(self):
        classify(self.db, 1, 'threat')
        first = self.db.add_review(1, status='confirmed', label='threat', flag=True,
                                   reviewer='alice', note='Ghi chú tiếng Việt\nline')
        self.assertEqual(first['heuristic_score'], 80)
        self.assertEqual(first['heuristic_category'], incitement.LABELS_VI['threat'])
        self.assertEqual(first['analyzer_version'], 'fixture-v1')
        self.assertEqual(first['jev_label'], 'threat')
        self.assertEqual(first['text_sha256'], hashlib.sha256(b'Fixture text 1').hexdigest())
        self.assertTrue(first['created_at'])
        second = self.db.add_review(1, status='false_positive', label='criticism', reviewer='bob')
        self.assertGreater(second['id'], first['id'])
        self.db.save_payload({'posts': [post(1)]})
        self.assertEqual(self.db.conn.execute('SELECT id FROM messages WHERE message_id="1"').fetchone()[0], 1)
        self.db.close()
        self.db = Database(self.path)
        self.assertEqual(self.db.review_history(1), [second, first])
        self.assertEqual(self.db.review_queue(status='all')[0]['id'], 3)  # highest score
        row = next(r for r in self.db.review_queue(status='all') if r['id'] == 1)
        self.assertEqual(row['review'], second)
        self.assertEqual(self.db.review_stats()['false_positive'], 1)
        self.assertEqual(self.db.review_stats()['confirmed'], 0)

    def test_pending_latest_analysis_jev_protest_filters_and_stats(self):
        self.assertEqual([r['id'] for r in self.db.review_queue()], [1, 2])
        self.assertEqual(self.db.review_stats()['pending'], 2)
        entity = self.db.conn.execute('SELECT entity_id FROM messages WHERE id=1').fetchone()[0]
        self.assertEqual([r['id'] for r in self.db.review_queue(entity_id=entity, min_score=50)], [1])
        self.assertEqual(self.db.review_queue(entity_id=99999), [])
        self.assertEqual([r['id'] for r in self.db.review_queue(order='recent', limit=1)], [2])
        self.assertEqual([r['id'] for r in self.db.review_queue(limit=1, offset=1)], [2])
        first = self.db.add_review(1, status='needs_more_info', reviewer='a')
        self.assertIsNone(first['jev_label'])
        self.assertEqual([r['id'] for r in self.db.review_queue()], [2])
        self.assertEqual(self.db.review_stats()['needs_more_info'], 1)
        self.db.add_review(1, status='escalated', reviewer='a')
        self.assertEqual([r['id'] for r in self.db.review_queue(status='escalated')], [1])
        self.assertEqual(self.db.review_queue(status='needs_more_info'), [])
        for status in ('confirmed', 'false_positive', 'dismissed'):
            self.db.add_review(1, status=status, reviewer='a')
            self.assertEqual(self.db.review_stats()[status], 1)
        self.assertEqual(self.db.review_stats()['needs_more_info'], 0)
        self.assertEqual(self.db.review_stats()['pending'], 1)
        # The latest unsuccessful classification replaces the earlier Jev flag.
        classify(self.db, 2, None, status='error')
        self.assertEqual(self.db.review_queue(), [])
        # Canonical category rows from older writers use the same flag policy.
        self.db.conn.execute("UPDATE analyses SET category='threat' WHERE message_id=4")
        self.db.conn.execute('UPDATE analyses SET score=80 WHERE message_id=4')
        self.db.conn.execute("UPDATE analyses SET analysis_json='{}' WHERE message_id=4")
        self.db.conn.commit()
        self.assertEqual([r['id'] for r in self.db.review_queue()], [4])

    def test_queue_uses_canonical_analysis_with_display_only_legacy_fallback(self):
        self.db.save_payload({'posts': [post(1, analysis={
            'incitement_score': 80, 'incitement_category': 'threat'})]})
        self.assertEqual([r['id'] for r in self.db.review_queue()], [1, 2])
        self.db.save_payload({'posts': [post(1, analysis={
            'scam_score': 80, 'scam_category_vi': incitement.LABELS_VI['threat']})]})
        self.assertEqual([r['id'] for r in self.db.review_queue()], [1, 2])
        self.db.save_payload({'posts': [post(1, analysis={
            'incitement_score': 80, 'incitement_category': 'call_to_protest',
            'scam_category': 'threat', 'scam_category_vi': incitement.LABELS_VI['threat']})]})
        self.assertEqual([r['id'] for r in self.db.review_queue()], [2])

    def test_review_labels_follow_current_rubric_without_schema_migration(self):
        label = 'future_rubric_label'
        with self.assertRaisesRegex(ValueError, 'incitement.LABELS'):
            self.db.add_review(1, status='confirmed', label=label, reviewer='a')
        self.assertEqual(self.db.review_history(1), [])
        with patch.object(incitement, 'LABELS', (*incitement.LABELS, label)):
            review = self.db.add_review(1, status='confirmed', label=label, reviewer='a')
        self.assertEqual(review['label'], label)
        self.assertEqual(self.db.review_history(1), [review])

    def test_review_and_queue_validation_is_strict_and_nonmutating(self):
        invalid = [{'status': value} for value in ('pending', '', None, [], 2)]
        invalid += [{'label': value} for value in ('', 'not_a_label', [], 3)]
        invalid += [{'flag': value} for value in ('true', 2, -1, 1.0, [], {})]
        invalid += [{'note': value} for value in (None, 'x' * 2001, '\x00')]
        invalid += [{'reviewer': value} for value in ('', ' ', 'x' * 65, None, [], 'a\nb')]
        for fields in invalid:
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.db.add_review(1, **{'status': 'confirmed', 'reviewer': 'a', **fields})
        for identity in (True, '1', 0, -1, 2**64, 99999):
            with self.subTest(identity=identity), self.assertRaises(ValueError):
                self.db.add_review(identity, status='confirmed', reviewer='a')
        for fields in ({'status': []}, {'status': 'bad'}, {'entity_id': True}, {'order': 'bad'},
                       {'min_score': '50'}, {'min_score': 101}, {'min_score': True},
                       {'limit': 0}, {'limit': 101}, {'offset': -1}, {'offset': True}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                self.db.review_queue(**fields)
        self.assertEqual(self.db.review_history(1), [])
        boundary = self.db.add_review(1, status='confirmed', note='a' * 2000, reviewer='a' * 64, flag=0)
        self.assertEqual(len(boundary['note']), 2000)

    def test_review_cascade_and_secure_delete_for_source_and_retention(self):
        # Message deletion has a separate raw-bytes regression in test_storage.
        for mode in ('source', 'retention'):
            with self.subTest(mode=mode):
                marker = f'unique_private_review_note_32ca_{mode}'
                self.db.add_review(1, status='dismissed', reviewer='a', note=marker)
                self.db.conn.execute('PRAGMA wal_checkpoint(TRUNCATE)')
                self.assertIn(marker.encode(), self.path.read_bytes())
                if mode == 'source':
                    self.db.delete_source(username='review_fixture')
                else:
                    self.db.purge_messages_before('2026-01-02T00:00:00Z')
                self.assertEqual(self.db.review_history(1), [])
                self.assertEqual(self.db.conn.execute('PRAGMA foreign_key_check').fetchall(), [])
                for path in (self.path, Path(str(self.path) + '-wal')):
                    if path.exists():
                        self.assertNotIn(marker.encode(), path.read_bytes())
                self.db.save_payload({'posts': [post(1)]})

    def test_reviews_survive_identity_promotion_with_duplicates(self):
        with Database(':memory:') as db:
            db.save_payload({'posts': [post(1, channel='resolved', chat_id=123)]})
            db.save_payload({'posts': [post(1, channel='provisional')]})
            original = db.add_review(2, status='confirmed', label='threat', reviewer='a')
            db.save_payload({'profiles': [{'username': 'provisional', 'account_id': 123}]})
            self.assertEqual(db.review_history(1), [{**original, 'message_row_id': 1}])
            self.assertEqual(db.review_history(2), [])

    def test_review_without_machine_analysis_and_nullable_fields(self):
        self.db.save_payload({'posts': [post(6, analysis=None)]})
        row = self.db.add_review(6, status='dismissed', reviewer='a')
        for field in ('label', 'flag', 'heuristic_score', 'heuristic_category', 'analyzer_version', 'jev_label'):
            self.assertIsNone(row[field])
        self.assertEqual(row['note'], '')

    def cli(self, *args):
        return subprocess.run([sys.executable, str(ROOT / 'main.py'), 'eval', *map(str, args)],
            cwd=self.temp.name, capture_output=True, text=True, timeout=20,
            env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})

    def test_export_format_latest_per_reviewer_skip_reasons_and_private_cli(self):
        self.db.add_review(1, status='confirmed', label='threat', reviewer='a')
        self.db.add_review(1, status='false_positive', label='criticism', reviewer='a', note='latest')
        self.db.add_review(1, status='escalated', label='threat', reviewer='b')
        self.db.add_review(2, status='confirmed', reviewer='a')  # no label
        self.db.add_review(3, status='needs_more_info', label='call_to_protest', reviewer='a')
        self.db.add_review(4, status='confirmed', label='criticism', reviewer='a')
        self.db.save_payload({'posts': [post(4, text='changed after review')]})
        self.db.add_review(5, status='dismissed', label='criticism', flag=True, reviewer='a')
        rows, counts = evaluation.review_labels(self.path)
        self.assertEqual(counts, {'exported': 3, 'skipped_text_changed': 1,
                                  'skipped_no_label': 1, 'skipped_no_flag': 1})
        self.assertEqual(rows[0], {'id': 'db:1', 'text': 'Fixture text 1', 'label': 'criticism',
                                   'flag': False, 'annotator': 'a', 'notes': 'latest'})
        self.assertEqual([row['flag'] for row in rows], [False, True, True])
        self.assertEqual([row['id'] for row in evaluation.review_labels(self.path, reviewer='b')[0]], ['db:1'])
        target = Path(self.temp.name) / 'gold.jsonl'
        result = self.cli('export-reviews', '--db', self.path, '--out', target)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('exported=3', result.stdout)
        self.assertIn('skipped_no_label=1', result.stdout)
        self.assertIn('Cảnh báo', result.stderr)
        self.assertEqual(evaluation.load_labels([target]), rows)
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)
        result = self.cli('export-reviews', '--db', self.path, '--out', target,
                          '--reviewer', 'b', '--since', '2000-01-01T00:00:00Z')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([row['annotator'] for row in evaluation.load_labels([target])], ['b'])
        report_path = Path(self.temp.name) / 'report.json'
        result = self.cli('run', '--from-db', self.path, '--out', report_path)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(report_path.read_text()), evaluation.evaluate(rows))
        self.assertEqual(self.cli('run', '--from-db', self.path, '--labels', target).returncode, 2)

    def test_export_since_filters_after_latest_and_text_change_does_not_resurrect_votes(self):
        self.db.add_review(1, status='confirmed', label='threat', reviewer='a')
        self.db.add_review(1, status='confirmed', reviewer='a')
        self.db.add_review(2, status='dismissed', label='criticism', reviewer='b')
        self.db.conn.execute("UPDATE message_reviews SET created_at='2026-01-01T00:00:00Z' WHERE reviewer='b'")
        self.db.conn.commit()
        rows, counts = evaluation.review_labels(self.path, since='2026-01-01T08:00:00+07:00')
        self.assertEqual(rows, [])
        self.assertEqual(counts['skipped_no_label'], 1)
        self.assertEqual(evaluation.review_labels(self.path, since='2099-01-01')[1]['exported'], 0)
        for since in ('invalid', 123):
            with self.assertRaises(ValueError):
                evaluation.review_labels(self.path, since=since)
        # An explicit flag makes needs_more_info a complete independent vote.
        self.db.add_review(1, status='needs_more_info', label='threat', flag=False, reviewer='a')
        rows, _ = evaluation.review_labels(self.path)
        self.assertFalse(rows[0]['flag'])
        self.db.save_payload({'posts': [post(1, text='edited')]})
        self.assertEqual(evaluation.review_labels(self.path)[1]['skipped_text_changed'], 1)

    def test_export_legacy_and_missing_database_are_read_only(self):
        self.db.conn.executescript('DROP TABLE message_reviews; PRAGMA user_version=7;')
        self.db.close()
        before = self.path.read_bytes()
        with self.assertRaises(ValueError):
            evaluation.review_labels(self.path)
        self.assertEqual(self.path.read_bytes(), before)
        missing = self.path.parent / 'missing.sqlite3'
        with self.assertRaises(sqlite3.Error):
            evaluation.review_labels(missing)
        self.assertFalse(missing.exists())

    def test_export_and_run_cannot_replace_input_database(self):
        before = list(self.db.conn.iterdump())
        for args in (('export-reviews', '--db'), ('run', '--from-db')):
            result = self.cli(*args, self.path, '--out', self.path)
            self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(list(self.db.conn.iterdump()), before)


class ReviewDashboardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'reviews.sqlite3'
        patcher = patch.multiple(ds, DATA_DIR=Path(self.temp.name), JSON_DIR=Path(self.temp.name),
                                 MEDIA_DIR=Path(self.temp.name) / 'media',
                                 SESSIONS_DIR=Path(self.temp.name) / 'sessions')
        patcher.start()
        self.addCleanup(patcher.stop)
        with Database(self.path) as db:
            db.save_payload({'posts': [post(1, media_type='video', author='Fixture author'),
                                      post(2, score=90, category='call_to_protest')]})
        self.app = ds.DashboardApp(self.path)
        self.addCleanup(self.app.close)
        with patch.object(ds, 'lan_addresses', return_value=set()), patch.object(
                ds.ThreadingHTTPServer, '__init__', autospec=True, return_value=None) as initialize:
            self.server = self.app.create_server(0)
        self.handler_type = initialize.call_args.args[2]
        self.server.server_port = 8765
        self.auth = {'X-Dashboard-Token': self.server.dashboard_token}

    def request(self, method, path, body=None, headers=None, raw=None):
        handler = self.handler_type.__new__(self.handler_type)
        handler.path, handler.command = path, method
        handler.client_address = ('127.0.0.1', 12345)
        handler.server = self.server
        handler.connection = Mock()
        handler.headers = Message()
        raw = (json.dumps(body).encode() if body is not None else b'') if raw is None else raw
        for key, value in {'Host': '127.0.0.1:8765', 'Content-Type': 'application/json',
                           'Content-Length': str(len(raw)), **(headers or {})}.items():
            handler.headers[key] = value
        handler.rfile, handler.wfile = io.BytesIO(raw), io.BytesIO()
        handler.send_response = Mock()
        handler.send_header = Mock()
        handler.end_headers = Mock()
        getattr(handler, 'do_' + method)()
        return handler.send_response.call_args.args[0], json.loads(handler.wfile.getvalue())

    def test_queue_summary_matches_messages_pending_excludes_protest_and_reviewed(self):
        code, queue = self.request('GET', '/api/reviews')
        self.assertEqual(code, 200)
        self.assertTrue(queue['reviews_supported'])
        self.assertEqual(queue['review_stats']['pending'], 1)
        self.assertEqual([r['id'] for r in queue['items']], [1])
        self.assertIsNone(queue['items'][0]['review'])
        messages = self.request('GET', '/api/messages')[1]['items']
        self.assertEqual(queue['items'][0],
                         next(row for row in messages if row['id'] == 1))
        body = {'db': self.path.name, 'message_id': 1, 'status': 'confirmed',
                'label': 'threat', 'reviewer': 'a', 'note': 'Review fixture'}
        code, result = self.request('POST', '/api/review', body, self.auth)
        self.assertEqual(code, 200, result)
        self.assertEqual(result['review_stats']['pending'], 0)
        self.assertEqual(self.request('GET', '/api/reviews')[1]['items'], [])
        self.assertEqual(self.request('GET', '/api/reviews?status=confirmed')[1]['items'][0]['review'], {**result['review'], 'stale': False})
        detail = self.request('GET', '/api/message?id=1')[1]
        self.assertEqual(detail['reviews'], [{**result['review'], 'stale': False}])
        self.assertEqual(detail['message']['review'], {**result['review'], 'stale': False})
        listed = self.request('GET', '/api/messages')[1]['items']
        self.assertEqual(next(row for row in listed if row['id'] == 1)['review'], {**result['review'], 'stale': False})
        self.assertEqual(queue['all_total'], len(messages))
        self.assertEqual(self.request('GET', '/api/bootstrap')[1]['labels_vi'], incitement.LABELS_VI)
        self.assertEqual(self.request('GET', '/api/messages/1')[1]['reviews'], detail['reviews'])
        self.assertEqual(self.request('GET', '/api/overview')[1]['review_stats'], result['review_stats'])

    def test_get_v7_does_not_migrate_and_post_does(self):
        with closing(sqlite3.connect(self.path)) as conn:
            conn.executescript('DROP TABLE message_reviews; PRAGMA user_version=7;')
            conn.execute('PRAGMA journal_mode=DELETE')
        before = self.path.read_bytes()
        self.path.chmod(0o400)
        code, queue = self.request('GET', '/api/reviews?status=pending')
        self.assertEqual(code, 200, queue)
        self.assertFalse(queue['reviews_supported'])
        self.assertIsNone(queue['items'][0]['review'])
        self.assertFalse(self.request('GET', '/api/message?id=1')[1]['reviews_supported'])
        self.assertEqual(self.request('GET', '/api/reviews?status=confirmed')[1]['items'], [])
        self.assertEqual(self.path.read_bytes(), before)
        self.path.chmod(0o600)
        code, result = self.request('POST', '/api/review', {'db': self.path.name, 'message_id': 1,
            'status': 'dismissed', 'reviewer': 'a'}, self.auth)
        self.assertEqual(code, 200, result)
        self.assertTrue(result['reviews_supported'])
        with closing(sqlite3.connect(self.path)) as conn:
            self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0], SCHEMA_VERSION)

    def test_telegram_status_fields_filters_versions_and_stale_reviews(self):
        with Database(self.path) as db:
            db.add_review(1, status='confirmed', reviewer='fixture')
            db.save_payload({'posts': [post(1, text='Edited <script> text', edited_at='2026-12-08T01:00:00+00:00')]})
            with db.conn:
                db.conn.execute("UPDATE messages SET deleted_at='2026-12-08T02:00:00+00:00' WHERE id=1")
        code, rows = self.request('GET', '/api/messages?telegram_status=edited')
        self.assertEqual(code, 200)
        self.assertEqual([r['id'] for r in rows['items']], [1])
        message = rows['items'][0]
        self.assertEqual(message['edited_at'], '2026-12-08T01:00:00+00:00')
        self.assertEqual(message['deleted_at'], '2026-12-08T02:00:00+00:00')
        self.assertEqual(message['versions_count'], 1)
        self.assertTrue(message['review']['stale'])
        self.assertEqual(self.request('GET', '/api/messages?telegram_status=deleted&ids_only=1')[1]['ids'], [1])
        detail = self.request('GET', '/api/messages/1')[1]
        self.assertEqual(detail['versions'][0]['text'], 'Fixture text 1')
        self.assertTrue(detail['versions'][0]['captured_at'])
        self.assertTrue(detail['reviews'][0]['stale'])
        queue = self.request('GET', '/api/reviews?status=confirmed')[1]['items'][0]
        self.assertEqual((queue['edited_at'], queue['deleted_at'], queue['versions_count']),
                         (message['edited_at'], message['deleted_at'], 1))
        self.assertEqual(self.request('GET', '/api/messages?telegram_status=invalid')[0], 400)

    def test_v8_readonly_messages_detail_and_filters_treat_missing_columns_as_null(self):
        with closing(sqlite3.connect(self.path)) as conn:
            conn.executescript("""DROP INDEX idx_messages_deleted;
                ALTER TABLE messages DROP COLUMN deleted_at;
                ALTER TABLE messages DROP COLUMN edited_at;
                PRAGMA user_version=8;""")
        before = self.path.read_bytes()
        for path in ('/api/messages', '/api/messages/1', '/api/reviews?status=all'):
            code, data = self.request('GET', path)
            self.assertEqual(code, 200, data)
            messages = data.get('items', [data.get('message')])
            for message in messages:
                self.assertIsNone(message['edited_at'])
                self.assertIsNone(message['deleted_at'])
                self.assertEqual(message['versions_count'], 0)
        for status in ('edited', 'deleted'):
            self.assertEqual(self.request('GET', '/api/messages?telegram_status=' + status)[1]['items'], [])
        self.assertEqual(self.path.read_bytes(), before)

    def test_post_auth_csrf_origin_and_strict_validation(self):
        body = {'db': self.path.name, 'message_id': 1, 'status': 'confirmed', 'reviewer': 'a'}
        for headers in ({}, {'X-Dashboard-Token': 'wrong'},
                        {**self.auth, 'Origin': 'https://evil.invalid'},
                        {**self.auth, 'Host': 'evil.invalid:8765'}):
            self.assertEqual(self.request('POST', '/api/review', body, headers)[0], 403)
        for invalid in ([], {}, {**body, 'extra': 1}, {**body, 'message_id': True},
                        {**body, 'reviewer': ''}, {**body, 'reviewer': None},
                        {**body, 'label': 'not_a_label'}, {**body, 'flag': 'true'},
                        {**body, 'status': 'pending'}, {**body, 'note': 'a' * 2001}):
            with self.subTest(invalid=invalid):
                self.assertEqual(self.request('POST', '/api/review', invalid, self.auth)[0], 400)
        self.assertEqual(self.request('POST', '/api/review?db=reviews.sqlite3', body, self.auth)[0], 400)
        self.assertEqual(self.request('POST', '/api/review', headers=self.auth,
                                     raw=b'{"db":"reviews.sqlite3","db":"other.sqlite3"}')[0], 400)
        for query in ('status=bad', 'limit=0', 'offset=-1', 'min_score=101', 'min_score=x',
                      'order=bad', 'source=-1', 'extra=1', 'status=all&status=pending'):
            with self.subTest(query=query):
                self.assertEqual(self.request('GET', '/api/reviews?' + query)[0], 400)
        with Database(self.path) as db:
            self.assertEqual(db.review_history(1), [])


if __name__ == '__main__':
    unittest.main()
