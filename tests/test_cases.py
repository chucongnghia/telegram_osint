"""Case lifecycle, private deletion, and portable evidence without network access."""
from email.message import Message
import getpass
import hashlib
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import sqlite3
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from telegram_demo import dashboard_service as ds, evidence, incitement, paths, versions
from telegram_demo.dashboard_core.http import minimum_role
from telegram_demo.storage import Database, SCHEMA_VERSION
from telegram_demo.text_classifier import ClassifierStore


def post(mid=17, **fields):
    return {'channel': 'casefixture', 'message_id': mid, 'text': 'PRIVATE_CASE_MESSAGE_TOKEN',
            'posted_at': '2025-01-01T00:00:00Z',
            'analysis': {'incitement_score': 80, 'incitement_category': 'threat'}, **fields}


class CaseTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.media = self.root / 'media'
        self.media.mkdir()
        patcher = patch.multiple(paths, PROJECT_ROOT=self.root, DATA_DIR=self.root,
            JSON_DIR=self.root / 'json', MEDIA_DIR=self.media,
            IMAGE_ARTIFACT_DIR=self.media / 'images', VIDEO_ARTIFACT_DIR=self.media / 'video')
        patcher.start()
        self.addCleanup(patcher.stop)
        self.path = self.root / 'collection.sqlite3'
        self.db = Database(self.path)
        self.addCleanup(lambda: self.db.close())
        self.db.save_payload({'posts': [post()]}, analyzer_version='original-analyzer')
        self.case = self.db.create_case('Hồ sơ thử', description='Mô tả', actor='analyst')

    def add(self, mid=1):
        return self.db.add_case_item(self.case['id'], message_row_id=mid, actor='analyst')

    def export(self, **kwargs):
        return evidence.build_evidence_package(self.db, self.case['id'], actor='exporter', **kwargs)

    def manifest(self, result):
        with zipfile.ZipFile(result['path']) as package:
            return json.loads(package.read('manifest.json'))

    def test_v9_migration_is_additive_and_idempotent(self):
        before = {table: [tuple(r) for r in self.db.conn.execute(f'SELECT * FROM {table}')]
                  for table in ('runs', 'messages', 'analyses', 'message_versions', 'message_reviews')}
        self.db.conn.executescript('''DROP TRIGGER case_message_deleted; DROP TRIGGER case_entity_deleted;
            DROP TABLE case_items; DROP TABLE case_events; DROP TABLE cases; PRAGMA user_version=9;''')
        self.db.close()
        for _ in range(2):
            self.db = Database(self.path)
            self.assertEqual(self.db.conn.execute('PRAGMA user_version').fetchone()[0], SCHEMA_VERSION)
            self.assertEqual(SCHEMA_VERSION, 14)
            for table, rows in before.items():
                self.assertEqual([tuple(r) for r in self.db.conn.execute(f'SELECT * FROM {table}')], rows)
            self.assertEqual(self.db.list_cases(), [])
            self.db.close()

    def test_crud_events_and_validation(self):
        cid = self.case['id']
        item = self.add()
        self.db.update_case(cid, title='Đổi tên', description='Mới', status='in_progress', actor='b')
        self.db.add_case_note(cid, 'Ghi chú độc lập', actor='b')
        self.assertEqual(len(self.db.list_cases(status='in_progress')), 1)
        self.assertEqual(self.db.list_cases(status='closed'), [])
        self.assertEqual(self.db.get_case(cid)['items'][0]['id'], item['id'])
        with self.assertRaises(sqlite3.IntegrityError):
            self.add()
        self.db.remove_case_item(cid, message_row_id=1, actor='b')
        self.assertEqual(self.db.get_case(cid)['items'], [])
        for sql in ('UPDATE case_events SET actor=actor', 'DELETE FROM case_events'):
            with self.assertRaises(sqlite3.IntegrityError):
                with self.db.conn:
                    self.db.conn.execute(sql)
        self.assertEqual([r['action'] for r in self.db.case_history(cid)],
                         ['created', 'item_added', 'status_changed', 'updated', 'note_added', 'item_removed'])
        for title in ('', ' ', 'x' * 201, None, 'a\x00'):
            with self.assertRaises(ValueError):
                self.db.create_case(title, actor='a')
        for fields in ({'status': 'invalid'}, {'description': 'x' * 5001}):
            with self.assertRaises(ValueError):
                self.db.update_case(cid, **fields, actor='a')
        for body in ('x' * 5001, '', None):
            with self.assertRaises(ValueError):
                self.db.add_case_note(cid, body, actor='a')
        for fields in ({}, {'message_row_id': True}, {'message_row_id': 1, 'note': 'x' * 2001}):
            with self.assertRaises(ValueError):
                self.db.add_case_item(cid, **fields, actor='a')
        with self.assertRaises(LookupError):
            self.db.add_case_item(cid, entity_id=999, actor='a')
        with self.assertRaises(sqlite3.IntegrityError):
            with self.db.conn:
                self.db.conn.execute("INSERT INTO case_items(case_id,added_at) VALUES(?, 'now')", (cid,))
        with self.assertRaises(LookupError):
            self.db.get_case(999)

    def test_source_items_remove_and_cascade(self):
        self.db.add_case_item(1, entity_id=1, note='user note', actor='a')
        with self.assertRaises(ValueError):
            self.db.add_case_item(1, entity_id=1, actor='a')
        item = self.db.get_case(1)['items'][0]
        self.db.remove_case_item(1, item_id=item['id'], actor='a')
        self.assertFalse(self.db.get_case(1)['items'])
        self.add()
        with self.db.conn:
            self.db.conn.execute('DELETE FROM cases WHERE id=1')
        for table in ('case_items', 'case_events'):
            self.assertEqual(self.db.conn.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0], 0)

    def test_delete_case_removes_history_but_not_sources(self):
        self.add()
        self.db.add_case_note(self.case['id'], 'ghi chú', actor='a')
        result = self.db.delete_case(self.case['id'], actor='a')
        self.assertEqual(result, {'id': self.case['id'], 'title': 'Hồ sơ thử', 'item_count': 1})
        with self.assertRaises(LookupError):
            self.db.get_case(self.case['id'])
        with self.assertRaises(LookupError):
            self.db.delete_case(self.case['id'], actor='a')
        for table in ('case_items', 'case_events'):
            self.assertEqual(self.db.conn.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0], 0)
        self.assertEqual(self.db.conn.execute('SELECT COUNT(*) FROM messages').fetchone()[0], 1)

    def test_cli_delete_requires_yes(self):
        from telegram_demo.cli import cases as cli_cases
        self.db.close()
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            cli_cases.main(['--db', str(self.path), 'delete', str(self.case['id'])])
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli_cases.main(['--db', str(self.path), 'delete', str(self.case['id']), '--yes']), 0)
        self.assertEqual(json.loads(out.getvalue())['item_count'], 0)
        self.db = Database(self.path)
        self.assertEqual(self.db.list_cases(), [])

    def test_identity_promotion_keeps_case_references(self):
        with Database(':memory:') as db:
            db.save_payload({'posts': [post(channel='resolved', chat_id=123)]})
            db.save_payload({'posts': [post(channel='provisional')]})
            db.create_case('promotion', actor='a')
            db.add_case_item(1, message_row_id=2, actor='a')
            db.add_case_item(1, entity_id=2, actor='a')
            db.save_payload({'profiles': [{'username': 'provisional', 'account_id': 123}]})
            items = db.get_case(1)['items']
            self.assertEqual(items[0]['message_row_id'], 1)
            self.assertEqual(items[1]['entity_id'], 1)
            self.assertTrue(all(item['removed_message_id'] is None for item in items))
            self.assertFalse(any(event['action'] == 'item_source_deleted' for event in db.case_history(1)))

    def test_thorough_delete_tombstones_and_raw_bytes(self):
        for method in ('delete_message', 'delete_source', 'purge_messages_before'):
            with self.subTest(method=method):
                # Separate DBs let each path demonstrate physical erasure.
                target = self.root / f'{method}.sqlite3'
                with Database(target) as db:
                    db.save_payload({'posts': [post()]})
                    db.save_payload({'posts': [post(text='NEW_PRIVATE_CASE_TOKEN')]})
                    db.create_case('case', actor='a')
                    db.add_case_item(1, message_row_id=1, actor='a')
                    db.add_case_item(1, entity_id=1, actor='a')
                    getattr(db, method)('2026-01-01' if method == 'purge_messages_before' else 1)
                    case = db.get_case(1)
                    self.assertIsNone(case['items'][0]['message_row_id'])
                    self.assertEqual(case['items'][0]['removed_message_id'], '17')
                    events = [e for e in case['events'] if e['action'] == 'item_source_deleted']
                    self.assertTrue(events)
                    self.assertTrue(any(e['detail'].get('message_id') == '17' for e in events))
                    self.assertNotIn('PRIVATE_CASE', json.dumps(case))
                    if method == 'delete_source':
                        self.assertIsNone(case['items'][1]['entity_id'])
                        self.assertTrue(case['items'][1]['removed_message_id'].startswith('entity:'))
                for file in self.root.glob(target.name + '*'):
                    self.assertNotIn(b'PRIVATE_CASE_MESSAGE_TOKEN', file.read_bytes(), file.name)
                    self.assertNotIn(b'NEW_PRIVATE_CASE_TOKEN', file.read_bytes(), file.name)

    def test_export_manifest_histories_permissions_hashes_and_source_expansion(self):
        media = self.media / 'photo.jpg'
        media.write_bytes(b'original media bytes')
        self.db.save_payload({'posts': [post(text='exact new text\nline two', media_path=str(media),
                                           edited_at='2026-01-02T00:00:00Z', deleted_at='2026-01-03T00:00:00Z')]},
                             analyzer_version='latest-analyzer', import_key='fixture-import')
        with self.db.conn:
            self.db.conn.execute("UPDATE messages SET deleted_at='2026-01-03T00:00:00Z' WHERE id=1")
        self.db.add_review(1, status='confirmed', reviewer='reviewer', note='review history')
        text = self.db.conn.execute('SELECT text FROM messages WHERE id=1').fetchone()[0]
        ClassifierStore(self.db).save({'message_row_id': 1, 'input_sha256': hashlib.sha256(text.encode()).hexdigest(),
            'state': {'text': text}, 'source': {}}, batch_id='fixture', provider='fixture', model='model-x',
            backend_key='backend', status='success', label='threat')
        self.db.add_case_item(1, entity_id=1, actor='a')
        self.db.add_case_note(1, 'manual note', actor='a')
        result = self.export()
        self.assertEqual(stat.S_IMODE(Path(result['path']).stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(Path(result['path']).parent.stat().st_mode), 0o700)
        self.assertEqual(Path(result['path']).parent, paths.JSON_DIR / 'exports')
        self.assertRegex(Path(result['path']).name, evidence.EXPORT_PATTERN)
        manifest = self.manifest(result)
        self.assertEqual(manifest['source_database'], self.path.name)
        self.assertEqual(manifest['analyzer_version'], versions.ANALYZER_VERSION)
        self.assertEqual(manifest['rubric_version'], incitement.RUBRIC_VERSION)
        self.assertEqual(manifest['generated_by'], 'exporter')
        message = manifest['items'][0]['message']
        self.assertEqual(message['text'], text)
        self.assertEqual(message['analysis']['analyzer_version'], 'latest-analyzer')
        self.assertEqual(message['classifications'][0]['model'], 'model-x')
        self.assertEqual(message['reviews'][0]['note'], 'review history')
        self.assertEqual(message['message_versions'][0]['text'], 'PRIVATE_CASE_MESSAGE_TOKEN')
        self.assertEqual(message['runs'][-1]['import_key'], 'fixture-import')
        self.assertEqual(message['source']['username'], 'casefixture')
        self.assertTrue(message['edited_at'] and message['deleted_at'])
        entry = message['media'][0]
        with zipfile.ZipFile(result['path']) as package:
            self.assertEqual(package.read(entry['path']), media.read_bytes())
            self.assertEqual(entry['sha256'], hashlib.sha256(media.read_bytes()).hexdigest())
        report = evidence.verify_evidence_package(result['path'])
        self.assertTrue(report['valid'], report)
        self.assertEqual(report['sha256'], result['sha256'])
        self.assertEqual(self.db.case_history(1)[-1]['detail'], {'sha256': result['sha256']})

    def test_missing_media_listed_and_symlinks_outside_paths_refused(self):
        self.add()
        def attach(path):
            self.db.save_payload({'posts': [post(media_path=str(path))]})
        attach(self.media / 'missing.png')
        result = self.export()
        self.assertEqual(self.manifest(result)['items'][0]['message']['media'][0]['status'], 'missing')
        self.assertTrue(evidence.verify_evidence_package(result['path'])['valid'])
        outside = self.root / 'private.txt'
        outside.write_text('DO NOT EXPORT')
        link = self.media / 'link.png'
        link.symlink_to(outside)
        nested = self.media / 'linked-dir'
        nested.symlink_to(self.root, target_is_directory=True)
        for path in (outside, link, nested / 'private.txt', self.media / '..' / 'private.txt'):
            attach(path)
            count = len(self.db.case_history(1))
            with self.assertRaises((ValueError, OSError)):
                self.export()
            self.assertEqual(len(self.db.case_history(1)), count)
        self.assertEqual(len(list((paths.JSON_DIR / 'exports').glob('*.zip'))), 1)
        self.assertEqual(len(list((paths.JSON_DIR / 'exports').glob('*.tmp'))), 0)

    def test_artifact_files_and_size_guard(self):
        directory = self.media / 'images' / 'one'
        directory.mkdir(parents=True)
        (directory / 'ocr.json').write_text('{"text":"artifact text"}')
        original = self.media / 'image.jpg'
        original.write_bytes(b'123456789')
        with self.db.conn:
            self.db.conn.execute('''INSERT INTO image_analyses(created_at,pipeline_version,message_row_id,
                source_path,image_sha256,status,artifact_dir,options_json,media_json,ocr_json,vision_json,evidence_json)
                VALUES('now','p',1,?,'abc','ready',?,'{}','{}','{}','{}','{}')''', (str(original), str(directory)))
        self.add()
        with patch.object(evidence, 'MEDIA_LIMIT', 5):
            with self.assertRaises(ValueError):
                self.export()
            result = self.export(allow_large=True)
        message = self.manifest(result)['items'][0]['message']
        self.assertEqual(len(message['media']), 2)
        self.assertTrue(evidence.verify_evidence_package(result['path'])['valid'])
        (directory / 'link').symlink_to(original)
        with self.assertRaises((ValueError, OSError)):
            self.export()

    def test_export_preserves_existing_destination_permissions_and_history_media(self):
        old = self.media / 'old.jpg'
        new = self.media / 'new.jpg'
        old.write_bytes(b'old media')
        new.write_bytes(b'new media')
        self.db.save_payload({'posts': [post(text='first text', media_path=str(old))]})
        self.db.save_payload({'posts': [post(text='edited text', media_path=str(new))]})
        self.add()
        directory = self.root / 'existing'
        directory.mkdir(mode=0o755)
        result = self.export(out_dir=directory)
        self.assertEqual(stat.S_IMODE(directory.stat().st_mode), 0o755)
        media = self.manifest(result)['items'][0]['message']['media']
        self.assertEqual({row['sha256'] for row in media},
                         {hashlib.sha256(p.read_bytes()).hexdigest() for p in (old, new)})
        self.assertTrue(evidence.verify_evidence_package(result['path'])['valid'])

    def test_shared_media_is_counted_once_and_large_file_rejected_before_read(self):
        media = self.media / 'shared.jpg'
        media.write_bytes(b'123456')
        self.db.save_payload({'posts': [post(media_path=str(media)), post(18, media_path=str(media))]})
        self.add(1)
        self.add(2)
        with patch.object(evidence, 'MEDIA_LIMIT', 7):
            result = self.export()
        with zipfile.ZipFile(result['path']) as package:
            self.assertEqual(sum(name.startswith('media/') for name in package.namelist()), 1)
        self.assertTrue(evidence.verify_evidence_package(result['path'])['valid'])
        with media.open('wb') as stream:
            stream.truncate(evidence.MEDIA_LIMIT + 1)
        with patch.object(evidence, '_digest', side_effect=AssertionError('Must not read >2 GB file')):
            with self.assertRaises(ValueError):
                self.export()

    def test_timestamp_collision_never_replaces_existing_package(self):
        self.add()
        fixed = evidence.datetime.now(evidence.timezone.utc)
        with patch.object(evidence, 'datetime') as clock:
            clock.now.return_value = fixed
            original = self.export()
            content = Path(original['path']).read_bytes()
            event_count = len(self.db.case_history(1))
            with self.assertRaises(FileExistsError):
                self.export()
        self.assertEqual(Path(original['path']).read_bytes(), content)
        self.assertEqual(len(self.db.case_history(1)), event_count)
        self.assertFalse(list(Path(original['path']).parent.glob('*.tmp')))

    def test_tamper_checksums_schema_duplicate_and_unlisted_files_fail(self):
        self.add()
        result = self.export()
        with zipfile.ZipFile(result['path']) as package:
            files = {name: package.read(name) for name in package.namelist()}
        bad = self.root / 'tampered.zip'
        def write(entries):
            with zipfile.ZipFile(bad, 'w') as package:
                for name, content in entries.items():
                    package.writestr(name, content)
        write({**files, 'manifest.json': files['manifest.json'].replace(b'PRIVATE_CASE', b'ALTERED_CASE')})
        self.assertFalse(evidence.verify_evidence_package(bad)['valid'])
        manifest = json.loads(files['manifest.json'])
        for key, value in (('format_version', 999), ('items', {}), ('generated_at', 'invalid')):
            changed = json.dumps({**manifest, key: value}).encode()
            sums = f'{hashlib.sha256(changed).hexdigest()}  manifest.json\n'.encode()
            write({'manifest.json': changed, 'SHA256SUMS': sums})
            self.assertFalse(evidence.verify_evidence_package(bad)['valid'])
        write({**files, '../escape.txt': b'escape'})
        self.assertFalse(evidence.verify_evidence_package(bad)['valid'])
        bad.write_bytes(b'not a zip')
        self.assertFalse(evidence.verify_evidence_package(bad)['valid'])

    def test_export_tombstone_empty_case_and_explicit_messages(self):
        self.add()
        self.db.delete_message(1)
        result = self.export()
        self.assertIsNone(self.manifest(result)['items'][0]['message'])
        self.assertTrue(evidence.verify_evidence_package(result['path'])['valid'])
        self.db.create_case('empty', actor='a')
        empty = evidence.build_evidence_package(self.db, 2, actor='a')
        self.assertEqual(self.manifest(empty)['items'], [])
        self.db.save_payload({'posts': [post()]})
        standalone = evidence.build_evidence_package(self.db, [1], actor='a')
        self.assertIsNone(self.manifest(standalone)['case'])
        self.assertTrue(evidence.verify_evidence_package(standalone['path'])['valid'])

    def cli(self, *args):
        return subprocess.run([sys.executable, str(ROOT / 'main.py'), 'case', *map(str, args)],
            cwd=self.root, capture_output=True, text=True, timeout=20)

    def test_cli_add_multiple_message_ids(self):
        self.db.save_payload({'posts': [post(18), post(19)]})
        for flags in (('--message', 1, 3), ('--message', 1, '--message', 3)):
            with self.subTest(flags=flags):
                case = self.db.create_case('CLI messages', actor='analyst')
                result = self.cli('add', case['id'], *flags, '--db', self.path)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual([item['message_row_id'] for item in json.loads(result.stdout)], [1, 3])
                self.assertEqual([item['message_row_id'] for item in self.db.get_case(case['id'])['items']],
                                 [1, 3])

    def test_cli_lifecycle_export_and_verify_exit_codes(self):
        def run(*args):
            result = self.cli(*args, '--db', self.path)
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)
        new = run('new', 'CLI title', '--description', 'CLI description')
        self.assertEqual(new['created_by'], getpass.getuser())
        cid = new['id']
        self.assertEqual(len(run('list')), 2)
        run('add', cid, '--message', 1)
        run('add', cid, '--source', 1)
        run('note', cid, 'CLI note')
        run('status', cid, 'closed')
        self.assertEqual(run('list', '--status', 'closed')[0]['id'], cid)
        self.assertEqual(run('show', cid)['status'], 'closed')
        exported = run('export', cid, '--out', self.root / 'export')
        verified = self.cli('verify', exported['path'])
        self.assertEqual(verified.returncode, 0, verified.stderr)
        self.assertTrue(json.loads(verified.stdout)['valid'])
        standalone = run('export-messages', 1, '--out', self.root / 'export')
        self.assertEqual(self.cli('verify', standalone['path']).returncode, 0)
        run('remove', cid, '--message', 1)
        self.assertEqual(self.cli('verify', self.root / 'missing.zip').returncode, 1)
        self.assertEqual(self.cli('new', '', '--db', self.path).returncode, 2)


class CaseDashboardTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        patcher = patch.multiple(ds, DATA_DIR=self.root, JSON_DIR=self.root / 'json', MEDIA_DIR=self.root / 'media',
                                SESSIONS_DIR=self.root / 'sessions')
        patcher.start()
        self.addCleanup(patcher.stop)
        self.path = self.root / 'collection.sqlite3'
        with Database(self.path) as db:
            db.save_payload({'posts': [post()]})
        self.app = ds.DashboardApp(self.path)
        self.addCleanup(self.app.close)
        with patch.object(ds, 'lan_addresses', return_value=set()), patch.object(
                ds.ThreadingHTTPServer, '__init__', autospec=True, return_value=None) as initialize:
            self.server = self.app.create_server(0)
        self.handler = initialize.call_args.args[2]
        self.server.server_port = 8765
        for role in ('admin', 'reviewer', 'viewer'):
            self.app._accounts.add(role, 'fixture-password', role)
        self.tokens = {}
        for role in ('admin', 'reviewer', 'viewer'):
            code, headers, _ = self.request('POST', '/login', {'username': role, 'password': 'fixture-password'}, form=True)
            self.assertEqual(code, 302)
            self.tokens[role] = headers['Set-Cookie'].split(';')[0].split('=', 1)[1]

    def request(self, method, route, body=None, role=None, form=False, csrf=True):
        handler = self.handler.__new__(self.handler)
        handler.command, handler.path = method, route
        handler.server = self.server
        handler.client_address = ('127.0.0.1', 1234)
        handler.connection = Mock()
        handler.headers = Message()
        from urllib.parse import urlencode
        raw = (urlencode(body) if form else json.dumps(body)).encode() if body is not None else b''
        headers = {'Host': '127.0.0.1:8765', 'Content-Length': str(len(raw)),
                   'Content-Type': 'application/x-www-form-urlencoded' if form else 'application/json'}
        if role:
            headers['Cookie'] = 'dashboard_session=' + self.tokens[role]
            if csrf:
                headers['X-Dashboard-Token'] = self.server.dashboard_token
        for key, value in headers.items():
            handler.headers[key] = value
        handler.rfile, handler.wfile = io.BytesIO(raw), io.BytesIO()
        handler.send_response, handler.send_header, handler.end_headers = Mock(), Mock(), Mock()
        getattr(handler, 'do_' + method)()
        return handler.send_response.call_args.args[0], dict(c.args for c in handler.send_header.call_args_list), handler.wfile.getvalue()

    def mutate(self, route, body, role='reviewer', expected=200):
        code, _, raw = self.request('POST', route, {'db': self.path.name, **body}, role)
        self.assertEqual(code, expected, raw)
        return json.loads(raw)

    def test_add_cluster_atomic_retry_and_roles(self):
        with Database(self.path) as db:
            db.save_payload({'posts': [post(18)]})
        cid = self.mutate('/api/cases', {'title': 'Cụm lan truyền'})['id']
        route = f'/api/cases/{cid}/add-item'
        self.mutate(route, {'message_row_ids': [1, 2]}, role='viewer', expected=403)
        self.mutate(route, {'message_row_ids': [1, 999]}, expected=404)
        code, _, raw = self.request('GET', f'/api/cases/{cid}', role='viewer')
        self.assertEqual(json.loads(raw)['items'], [])
        for _ in range(2):
            result = self.mutate(route, {'message_row_ids': [1, 2, 1]})
            self.assertEqual(len(result['items']), 2)
        self.mutate(route, {'message_row_ids': [1], 'entity_id': 1}, expected=400)
        self.mutate(route, {'message_row_ids': [True]}, expected=400)
        code, _, raw = self.request('GET', f'/api/cases/{cid}', role='viewer')
        self.assertEqual(len(json.loads(raw)['items']), 2)

    def test_routes_roles_audit_and_private_download(self):
        self.assertEqual(minimum_role('GET', '/api/cases'), 'viewer')
        for action in ('update', 'status', 'add-item', 'remove-item', 'note', 'export'):
            self.assertEqual(minimum_role('POST', '/api/cases/1/' + action), 'reviewer')
        self.assertEqual(self.request('GET', '/api/cases')[0], 401)
        self.mutate('/api/cases', {'title': 'SECRET_TITLE'}, role='viewer', expected=403)
        self.assertEqual(self.request('POST', '/api/cases', {'db': self.path.name, 'title': 'a'}, 'reviewer', csrf=False)[0], 403)
        created = self.mutate('/api/cases', {'title': 'SECRET_TITLE', 'description': 'SECRET_DESCRIPTION'})
        self.assertEqual(created['created_by'], 'reviewer')
        self.mutate('/api/cases/1/update', {'title': 'SECRET_CHANGED'})
        self.mutate('/api/cases/1/status', {'status': 'in_progress'})
        self.mutate('/api/cases/1/add-item', {'message_row_id': 1, 'note': 'SECRET_ITEM_NOTE'})
        self.mutate('/api/cases/1/note', {'body': 'SECRET_NOTE'})
        self.mutate('/api/cases/1/export', {}, role='viewer', expected=403)
        result = self.mutate('/api/cases/1/export', {})
        url = result['download_url']
        self.assertEqual(self.request('GET', url, role='viewer')[0], 403)
        code, headers, raw = self.request('GET', url, role='reviewer')
        self.assertEqual(code, 200)
        self.assertEqual(hashlib.sha256(raw).hexdigest(), result['sha256'])
        self.assertTrue(headers['Content-Disposition'].startswith('attachment;'))
        self.assertEqual(headers['Content-Type'], 'application/zip')
        self.assertEqual(self.request('HEAD', url, role='reviewer')[2], b'')
        for route in ('/api/cases', '/api/cases?status=in_progress', '/api/cases/1'):
            self.assertEqual(self.request('GET', route, role='viewer')[0], 200)
        self.mutate('/api/cases/1/remove-item', {'message_row_id': 1})
        audit = self.app._accounts.audit_rows(100, 0)
        case_audit = [row for row in audit if row['action'].startswith('case_')]
        self.assertEqual(len(case_audit), 7)
        self.assertTrue(all(row['username'] == 'reviewer' for row in case_audit))
        raw_audit = json.dumps(case_audit)
        self.assertIn(result['sha256'], raw_audit)
        self.assertNotIn('SECRET_', raw_audit)
        self.assertNotIn('PRIVATE_CASE_MESSAGE_TOKEN', raw_audit)

    def test_delete_case_admin_only_cascades_and_keeps_messages(self):
        self.assertEqual(minimum_role('POST', '/api/cases/1/delete'), 'admin')
        cid = self.mutate('/api/cases', {'title': 'SECRET_DELETE_TITLE'})['id']
        self.mutate(f'/api/cases/{cid}/add-item', {'message_row_id': 1, 'note': 'SECRET_DELETE_NOTE'})
        self.mutate(f'/api/cases/{cid}/note', {'body': 'SECRET_DELETE_BODY'})
        keep = self.mutate('/api/cases', {'title': 'other'})['id']
        self.mutate(f'/api/cases/{keep}/add-item', {'message_row_id': 1})
        for role in ('viewer', 'reviewer'):
            self.mutate(f'/api/cases/{cid}/delete', {}, role=role, expected=403)
        self.mutate(f'/api/cases/{cid}/delete', {'force': True}, role='admin', expected=400)
        result = self.mutate(f'/api/cases/{cid}/delete', {}, role='admin')
        self.assertEqual((result['id'], result['item_count']), (cid, 1))
        self.assertEqual(self.request('GET', f'/api/cases/{cid}', role='viewer')[0], 404)
        self.mutate(f'/api/cases/{cid}/delete', {}, role='admin', expected=404)
        with Database(self.path) as db:
            self.assertEqual(db.conn.execute('SELECT COUNT(*) FROM messages').fetchone()[0], 1)
            for table in ('case_items', 'case_events'):
                self.assertEqual(db.conn.execute(f'SELECT COUNT(*) FROM {table} WHERE case_id=?', (cid,)).fetchone()[0], 0)
            self.assertEqual(len(db.get_case(keep)['items']), 1)
        audit = [row for row in self.app._accounts.audit_rows(100, 0) if row['action'] == 'case_delete']
        self.assertEqual([row['username'] for row in audit], ['admin'])
        self.assertNotIn('SECRET_', json.dumps(audit))

    def test_invalid_input_traversal_symlink_and_legacy_schema(self):
        for body in ({}, {'title': ''}, {'title': 'a', 'actor': 'forged'}):
            self.mutate('/api/cases', body, expected=400)
        self.mutate('/api/cases', {'title': 'case'})
        self.mutate('/api/cases/1/add-item', {}, expected=400)
        self.mutate('/api/cases/1/add-item', {'message_row_id': 999}, expected=404)
        self.mutate('/api/cases/1/status', {'status': 'bad'}, expected=400)
        self.mutate('/api/cases/1/update', {'title': None}, expected=400)
        self.mutate('/api/cases/1/export', {'out_dir': '/tmp'}, expected=400)
        self.assertEqual(self.request('GET', '/api/cases?status=bad', role='viewer')[0], 400)
        self.assertEqual(self.request('GET', '/api/cases/999', role='viewer')[0], 404)
        result = self.mutate('/api/cases/1/export', {})
        name = result['download_url'].rsplit('/', 1)[1]
        target = ds.JSON_DIR / 'exports' / name
        target.unlink()
        target.symlink_to(self.path)
        self.assertEqual(self.request('GET', result['download_url'], role='reviewer')[0], 404)
        for suffix in ('../collection.sqlite3', '%2e%2e%2fcollection.sqlite3', 'case-1.zip'):
            self.assertEqual(self.request('GET', '/api/cases/download/' + suffix, role='admin')[0], 404)
        with Database(self.path) as db:
            db.conn.executescript('DROP TABLE cases; PRAGMA user_version=9;')
        self.assertEqual(self.request('GET', '/api/cases', role='viewer')[0], 409)


if __name__ == '__main__':
    unittest.main()
