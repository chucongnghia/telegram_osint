"""Text translation derivatives: immutable evidence, atomic CLI writes and old schemas."""
import io
import json
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from telegram_demo import search_index, vision_translations as vt
from telegram_demo.cli import image, video
from telegram_demo.dashboard_core.queries import QueriesMixin
from telegram_demo.storage import Database
from telegram_demo.video_models import VideoModelError


class TranslationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'test.sqlite3'
        self.db = Database(self.path)
        self.addCleanup(lambda: self.db.close())
        self.db.save_payload({'posts': [{'channel': 'fixture', 'message_id': 1,
            'text': 'caption', 'media_types': ['photo', 'video']}]})
        self.mid = self.db.conn.execute('SELECT id FROM messages').fetchone()[0]

    def analysis(self, kind, frames):
        column = 'ocr_json' if kind == 'image' else 'transcript_json'
        with self.db.transaction():
            return self.db.conn.execute(f'''INSERT INTO {kind}_analyses
                (created_at,pipeline_version,message_row_id,source_path,{kind}_sha256,status,
                 artifact_dir,options_json,media_json,{column},vision_json,evidence_json)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?)''', ('2026-01-01', 'fixture', self.mid,
                '/missing', 'hash', 'ready', '/missing', '{}', '{}', '{}',
                json.dumps({'status': 'success', 'frames': frames}), '{"original":"evidence"}')).lastrowid

    def save(self, kind, aid, frames):
        with self.db.transaction():
            self.db.conn.execute('INSERT INTO vision_translations '
                '(kind,analysis_id,created_at,frames_json) VALUES(?,?,?,?)',
                (kind, aid, '2026-01-01', json.dumps(frames)))

    def run_cli(self, kind, aid):
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(output):
            code = (image if kind == 'image' else video).main(['--db', str(self.path), 'translate',
                str(aid), '--vision-provider', 'openai', '--vision-model', 'local',
                '--vision-url', 'http://localhost/v1', '--vision-timeout', '12'])
        return code, output.getvalue()

    def test_cli_skips_existing_saves_once_reindexes_and_preserves_evidence(self):
        for kind in ('image', 'video'):
            with self.subTest(kind=kind):
                aid = self.analysis(kind, [{'timestamp': 0, 'description': 'one'},
                    {'timestamp': 1, 'description': 'two', 'description_vi': 'Có sẵn'},
                    {'timestamp': 2, 'description': 'three'}, {'timestamp': 3, 'description': ''}])
                self.save(kind, aid, [{'index': 2, 'timestamp': 2, 'description_vi': 'Đã dịch'}])
                before = tuple(self.db.conn.execute(f'SELECT * FROM {kind}_analyses WHERE id=?', (aid,)).fetchone())
                with patch('telegram_demo.video_models.VisionClient.translate_descriptions',
                           return_value=(['Cánh buồm'], 'resolved')) as translate, \
                     patch.object(search_index, 'reindex_message', wraps=search_index.reindex_message) as reindex:
                    code, output = self.run_cli(kind, aid)
                self.assertEqual(code, 0, output)
                translate.assert_called_once_with(['one'])
                reindex.assert_called_once()
                self.assertEqual(reindex.call_args.args[1], self.mid)
                self.assertEqual(tuple(self.db.conn.execute(f'SELECT * FROM {kind}_analyses WHERE id=?', (aid,)).fetchone()), before)
                rows = self.db.conn.execute('SELECT model,frames_json FROM vision_translations WHERE kind=? AND analysis_id=? ORDER BY id', (kind, aid)).fetchall()
                self.assertEqual(len(rows), 2)
                self.assertEqual(rows[-1]['model'], 'resolved')
                self.assertEqual([f['description_vi'] for f in json.loads(rows[-1]['frames_json'])],
                                 ['Cánh buồm', 'Có sẵn', 'Đã dịch'])
                found = QueriesMixin().messages(self.db.conn, query='buồm')
                self.assertEqual([item['id'] for item in found['items']], [self.mid])
                self.assertEqual(self.db.conn.execute('SELECT search_text FROM messages').fetchone()[0], 'caption')
                with patch('telegram_demo.video_models.VisionClient.translate_descriptions') as translate:
                    code, output = self.run_cli(kind, aid)
                self.assertEqual(code, 0)
                self.assertIn('Không còn mô tả', output)
                translate.assert_not_called()
                self.assertEqual(self.db.conn.execute('SELECT COUNT(*) FROM vision_translations WHERE kind=? AND analysis_id=?', (kind, aid)).fetchone()[0], 2)

    def test_failure_and_reindex_failure_save_nothing(self):
        for kind in ('image', 'video'):
            aid = self.analysis(kind, [{'timestamp': 0, 'description': 'scene'}])
            with patch('telegram_demo.video_models.VisionClient.translate_descriptions',
                       side_effect=VideoModelError('invalid_response', 'Invalid response')):
                code, output = self.run_cli(kind, aid)
            self.assertNotEqual(code, 0)
            self.assertIn('chưa lưu', output)
            with patch('telegram_demo.video_models.VisionClient.translate_descriptions', return_value=(['Cảnh'], None)), \
                 patch.object(search_index, 'reindex_message', side_effect=RuntimeError('reindex failed')):
                self.assertNotEqual(self.run_cli(kind, aid)[0], 0)
            self.assertEqual(self.db.conn.execute('SELECT COUNT(*) FROM vision_translations').fetchone()[0], 0)

    def test_failure_in_second_provider_batch_saves_no_partial_translation(self):
        from tests.test_video_models import Response, payload

        for kind in ('image', 'video'):
            aid = self.analysis(kind, [{'timestamp': i, 'description': 'scene'} for i in range(21)])
            responses = [Response(json.dumps(payload({'translations': ['Cảnh'] * 20})).encode()),
                         Response(json.dumps(payload({'translations': []})).encode())]
            with patch('telegram_demo.video_models.urllib.request.build_opener') as build:
                build.return_value.open.side_effect = responses
                code, output = self.run_cli(kind, aid)
            self.assertNotEqual(code, 0)
            self.assertIn('chưa lưu', output)
            self.assertEqual(build.return_value.open.call_count, 2)
            self.assertEqual(self.db.conn.execute('SELECT COUNT(*) FROM vision_translations').fetchone()[0], 0)

    def test_merge_latest_index_timestamp_and_original_text(self):
        aid = self.analysis('video', [])
        self.save('video', aid, [{'index': 0, 'timestamp': 0, 'description_vi': 'Cũ'}])
        self.save('video', aid, [{'index': 0, 'timestamp': 0, 'description_vi': 'Mới'},
            {'index': 1, 'timestamp': 999, 'description_vi': 'Sai thời điểm'},
            {'index': 2, 'timestamp': 2, 'description_vi': 'Ghi đè'},
            {'index': -1, 'timestamp': 2, 'description_vi': 'Sai chỉ số'}])
        vision = {'frames': [{'timestamp': 0, 'description': 'one'},
            {'timestamp': 1, 'description': 'two'},
            {'timestamp': 2, 'description': 'three', 'description_vi': 'Bản gốc'}]}
        self.assertTrue(vt.merge(self.db.conn, 'video', aid, vision))
        self.assertEqual(vision['frames'][0]['description_vi'], 'Mới')
        self.assertNotIn('description_vi', vision['frames'][1])
        self.assertEqual(vision['frames'][2]['description_vi'], 'Bản gốc')
        self.assertFalse(vt.merge(self.db.conn, 'image', aid, {'frames': []}))
        self.db.conn.execute('DROP TABLE vision_translations')
        self.assertTrue(vt.merge(self.db.conn, 'video', aid, {'frames': [{'description': 'scene'}]}))

    def test_v13_migration_adds_table_without_changing_evidence(self):
        aid = self.analysis('image', [{'timestamp': 0, 'description': 'scene'}])
        before = tuple(self.db.conn.execute('SELECT * FROM image_analyses WHERE id=?', (aid,)).fetchone())
        self.db.conn.executescript('DROP TABLE vision_translations; PRAGMA user_version=13;')
        self.db.close()
        self.db = Database(self.path)
        self.assertEqual(self.db.conn.execute('PRAGMA user_version').fetchone()[0], 14)
        self.assertEqual(tuple(self.db.conn.execute('SELECT * FROM image_analyses WHERE id=?', (aid,)).fetchone()), before)
        self.assertEqual(self.db.conn.execute('SELECT COUNT(*) FROM vision_translations').fetchone()[0], 0)

    def test_delete_message_cleans_both_kinds_only_for_deleted_analyses(self):
        for kind in ('image', 'video'):
            aid = self.analysis(kind, [])
            self.save(kind, aid, [])
        self.save('image', 999, [])
        self.db.delete_message(self.mid)
        self.assertEqual([row['analysis_id'] for row in self.db.conn.execute('SELECT * FROM vision_translations')], [999])

    def test_native_vietnamese_description_is_searchable(self):
        for kind, word in [('image', 'ngọn đuốc'), ('video', 'cầu vồng')]:
            self.analysis(kind, [{'timestamp': 0, 'description': 'scene', 'description_vi': word}])
        with self.db.transaction():
            search_index.reindex_message(self.db.conn, self.mid)
        for word in ('đuốc', 'vồng'):
            self.assertEqual([r['id'] for r in QueriesMixin().messages(self.db.conn, query=word)['items']], [self.mid])


if __name__ == '__main__':
    unittest.main()
