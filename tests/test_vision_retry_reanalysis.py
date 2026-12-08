"""Retry/reanalysis contracts, entirely offline and without real waits."""
from contextlib import redirect_stdout, redirect_stderr
from datetime import datetime, timezone
from email.utils import format_datetime
from email.message import Message
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch
import urllib.error

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import test_image_pipeline as image_fixture
import test_video_models as vision_fixture
import test_dashboard_service as dashboard_fixture
from telegram_demo import video_models as vm, image_pipeline as ip
from telegram_demo.cli import image, video
from telegram_demo.dashboard_core.http import minimum_role


class RetryTests(unittest.TestCase):
    def setUp(self):
        self.fx = vision_fixture.VisionTests()
        self.fx.setUp()
        self.addCleanup(self.fx.doCleanups)
        self.sleep = Mock()
        self.client = vm.VisionClient(model='fixture', endpoint='http://localhost/v1',
                                      sleep=self.sleep, random=lambda: 0)

    def http(self, status, retry=None):
        return urllib.error.HTTPError('http://localhost', status, 'private-body',
            {'Retry-After': retry} if retry is not None else {}, io.BytesIO(b'private-body private-key'))

    def success(self):
        return vision_fixture.Response(json.dumps(vision_fixture.payload()).encode())

    def test_429_retry_after_capped_and_safe(self):
        self.fx.opener.open.side_effect = [self.http(429, '9999'), self.http(429, '9999'), self.http(429, '9999')]
        with self.assertRaises(vm.VideoModelError) as caught:
            self.client.describe(self.fx.frames)
        exc = caught.exception
        self.assertEqual(exc.code, 'rate_limited')
        self.assertEqual(exc.diagnostics, {'attempts': 3, 'http_status': 429, 'retry_after': 60})
        self.assertEqual([c.args[0] for c in self.sleep.call_args_list], [60, 60])
        self.assertEqual(exc.partial_result['diagnostics'], exc.diagnostics)
        self.assertNotIn('private', str(exc) + json.dumps(exc.partial_result))

    def test_503_then_success(self):
        self.fx.opener.open.side_effect = [self.http(503), self.success()]
        result = self.client.describe(self.fx.frames)
        self.assertEqual(result['diagnostics']['attempts'], 2)
        self.sleep.assert_called_once_with(2)

    def test_retry_after_http_date(self):
        when = format_datetime(datetime.fromtimestamp(1020, timezone.utc), usegmt=True)
        self.fx.opener.open.side_effect = [self.http(429, when), self.success()]
        with patch.object(vm.time, 'time', return_value=1000):
            self.client.describe(self.fx.frames)
        self.sleep.assert_called_once_with(20)

    def test_timeout_and_url_timeout(self):
        for error in (TimeoutError('private'), urllib.error.URLError(TimeoutError('private'))):
            self.fx.opener.open.side_effect = error
            with self.assertRaises(vm.VideoModelError) as caught:
                self.client.describe(self.fx.frames)
            self.assertEqual(caught.exception.code, 'vision_timeout')
            self.assertEqual(caught.exception.diagnostics['attempts'], 3)

    def test_retry_status_allowlist_and_attempt_limit(self):
        for status in (408, 429, 500, 502, 503, 504, 400, 401, 403, 404, 501):
            self.fx.opener.open.reset_mock()
            self.fx.opener.open.side_effect = self.http(status)
            with self.assertRaises(vm.VideoModelError):
                self.client.describe(self.fx.frames)
            self.assertEqual(self.fx.opener.open.call_count, 3 if status in (408,429,500,502,503,504) else 1)
        for value in (0, 7, True, 2.5):
            with self.assertRaises(vm.VideoModelError):
                vm.VisionClient(model='m', max_attempts=value).preflight()

    def test_total_wait_and_no_retry_invalid_response(self):
        client = vm.VisionClient(model='fixture', endpoint='http://localhost/v1',
                                sleep=self.sleep, random=lambda: 0, max_attempts=6)
        self.fx.opener.open.side_effect = self.http(503, '60')
        with self.assertRaises(vm.VideoModelError):
            client.describe(self.fx.frames)
        self.assertEqual(sum(c.args[0] for c in self.sleep.call_args_list), 120)
        self.fx.opener.open.reset_mock()
        self.fx.opener.open.side_effect = None
        self.fx.opener.open.return_value = vision_fixture.Response(b'not JSON')
        with self.assertRaises(vm.VideoModelError):
            client.describe(self.fx.frames)
        self.fx.opener.open.assert_called_once()


class ReanalysisTests(unittest.TestCase):
    def setUp(self):
        self.fx = image_fixture.ImagePipelineTests()
        self.fx.setUp()
        self.addCleanup(self.fx.doCleanups)

    def retry(self, aid, **kwargs):
        return ip.reanalyze_image(self.fx.store, aid, self.fx.root / ('again-' + str(self.fx.db.conn.execute('SELECT MAX(id) FROM image_analyses').fetchone()[0])),
                                  ocr=self.fx.ocr, vision=self.fx.vision, **kwargs)

    def failed(self, code='rate_limited'):
        exc = vm.VideoModelError(code, 'safe')
        exc.partial_result = {'diagnostics': {'attempts': 3, 'http_status': 429, 'retry_after': 5}}
        self.fx.vision.describe.side_effect = exc
        with self.assertRaises(RuntimeError):
            self.fx.process(options={'vision_requested': True, 'ocr_language': 'eng'})
        return self.fx.db.conn.execute('SELECT MAX(id) FROM image_analyses').fetchone()[0]

    def test_append_only_reuse_ocr_and_diagnostics(self):
        aid = self.failed()
        old = self.fx.store.analysis(aid)
        self.assertEqual(old['vision']['diagnostics']['http_status'], 429)
        self.fx.vision.describe.side_effect = None
        self.fx.ocr.recognize.reset_mock()
        new = self.fx.store.analysis(self.retry(aid))
        self.assertEqual(new['status'], 'ready')
        self.assertGreater(new['id'], aid)
        self.assertEqual(self.fx.store.analysis(aid), old)
        self.assertEqual(new['ocr']['reused_from'], aid)
        self.assertEqual(new['options']['reanalysis_of'], aid)
        self.assertEqual(new['options']['ocr_language'], 'eng')
        self.fx.ocr.recognize.assert_not_called()

    def test_original_missing_changed_symlink_outside_and_parent_link(self):
        for kind in ('missing', 'changed', 'symlink', 'outside', 'parent_link'):
            aid = self.fx.process()
            row = self.fx.store.analysis(aid)
            path = Path(row['media']['original_path'])
            if kind == 'missing':
                path.unlink()
            elif kind == 'changed':
                path.chmod(0o600)
                path.write_bytes(b'changed')
            elif kind == 'symlink':
                path.unlink()
                path.symlink_to(self.fx.source)
            elif kind == 'outside':
                row['media']['original_path'] = str(self.fx.source)
            else:
                link = self.fx.root / 'linked'
                link.symlink_to(path.parent, target_is_directory=True)
                row['media']['original_path'] = str(link / path.name)
                row['artifact_dir'] = str(link)
            with self.subTest(kind=kind), self.assertRaisesRegex(ValueError, 'original_missing'):
                ip.retained_original(row)

    def test_no_reuse_and_ocr_only_run(self):
        aid = self.fx.process(vision=False)
        self.fx.ocr.recognize.reset_mock()
        new = ip.reanalyze_image(self.fx.store, aid, self.fx.root / 'ocr-again', ocr=self.fx.ocr)
        self.fx.ocr.recognize.assert_called_once()
        self.assertEqual(self.fx.store.analysis(new)['status'], 'partial')
        self.fx.ocr.recognize.reset_mock()
        self.retry(aid, reuse_ocr=False)
        self.fx.ocr.recognize.assert_called_once()

    def test_batch_latest_success_dedupe_and_ocr_failure_exclusion(self):
        aid = self.failed()
        self.assertEqual([r['id'] for r in ip.failed_reanalyses(self.fx.store)], [aid])
        latest = self.failed('network_error')
        self.assertEqual([r['id'] for r in ip.failed_reanalyses(self.fx.store)], [latest])
        self.fx.vision.describe.side_effect = None
        self.fx.process()
        self.assertEqual(ip.failed_reanalyses(self.fx.store), [])
        self.fx.source.write_bytes(b'other bytes')
        self.fx.media['sha256'] = ip.file_hash(self.fx.source)
        self.fx.media['size'] = self.fx.source.stat().st_size
        self.fx.ocr.inspect.return_value = dict(self.fx.media)
        self.failed('invalid_response')
        self.assertEqual(ip.failed_reanalyses(self.fx.store), [])

    def test_batch_sequential_pause_and_stop(self):
        rows = [{'id': 10}, {'id': 20}, {'id': 30}]
        events = []
        def run(aid):
            events.append(('run', aid))
            if aid == 10:
                raise vm.VideoModelError('rate_limited', 'safe')
            if aid == 30:
                raise vm.VideoModelError('configuration', 'safe')
        with patch.object(ip, 'failed_reanalyses', return_value=rows):
            counts = ip.reanalyze_failed(self.fx.store, run, sleep=lambda seconds: events.append(('sleep', seconds)))
        self.assertEqual(events, [('run', 10), ('sleep', 15), ('run', 20), ('sleep', 4), ('run', 30)])
        self.assertEqual(counts, {'selected': 3, 'succeeded': 1, 'failed': 2, 'stopped': True})
        calls = Mock(side_effect=vm.VideoModelError('remote_disabled', 'safe'))
        with patch.object(ip, 'failed_reanalyses', return_value=rows):
            self.assertTrue(ip.reanalyze_failed(self.fx.store, calls, sleep=Mock())['stopped'])
        calls.assert_called_once()

    def test_cli_vision_timeout_independent_and_reanalysis_options(self):
        self.fx.vision.provenance = {'provider': 'openai', 'model': 'fixture'}
        with patch('telegram_demo.image_ocr.LocalOCR', return_value=self.fx.ocr) as ocr, \
             patch.object(vm, 'VisionClient', return_value=self.fx.vision) as client, \
             patch.object(image, 'MEDIA_DIR', self.fx.root / 'media'):
            rc, _, error = self.fx.cli('analyze', self.fx.source, '--vision', '--vision-model', 'fixture',
                                       '--timeout', '12', '--vision-timeout', '100')
            self.assertEqual(rc, 0, error)
            self.assertEqual(ocr.call_args.kwargs['timeout'], 12)
            self.assertEqual(client.call_args.kwargs['timeout'], 100)
            aid = self.fx.db.conn.execute('SELECT MAX(id) FROM image_analyses').fetchone()[0]
            rc, _, error = self.fx.cli('reanalyze', aid)
            self.assertEqual(rc, 0, error)
            self.assertEqual(client.call_args.kwargs['timeout'], 90)

    def test_video_timeout_independent_from_ffmpeg_and_ocr(self):
        args = image.argparse.Namespace(command='analyze', file=str(self.fx.source), timeout=12,
            ffmpeg=None, ffprobe=None, skip_vision=False, skip_transcript=True, ocr=True,
            ocr_language='eng', ocr_timeout=8, tesseract=None, vision_provider='openai',
            vision_model='fixture', vision_url='http://localhost/v1', vision_timeout=100,
            allow_remote=False, interval=5, max_frames=12, max_duration=600, message_id=None)
        store = Mock()
        store.analysis.return_value = {'status': 'ready', 'video_sha256': 'a'*64, 'artifact_dir': '',
            'media': {'frames': [], 'media': {'has_audio': False}}, 'evidence': {'gaps': []}}
        with patch('telegram_demo.video_media.FFmpegMedia') as media, \
             patch.object(vm, 'VisionClient') as vision, \
             patch('telegram_demo.image_ocr.LocalOCR') as ocr, \
             patch.object(video, 'MEDIA_DIR', self.fx.root), \
             patch.object(video, 'process_video', return_value=1), redirect_stdout(io.StringIO()):
            self.assertEqual(video.analyze(store, args), 0)
        self.assertEqual(media.call_args.kwargs['timeout'], 12)
        self.assertEqual(vision.call_args.kwargs['timeout'], 100)
        self.assertEqual(ocr.call_args.kwargs['timeout'], 8)
        with self.assertRaises(image.argparse.ArgumentTypeError):
            video.vision_timeout('301')

    def test_cli_batch_counts_and_config_stop(self):
        self.failed()
        with patch.object(vm, 'VisionClient') as client, redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()):
            client.return_value.preflight.side_effect = vm.VideoModelError('configuration', 'safe')
            rc = image.main(['--db', str(self.fx.path), 'reanalyze-failed'])
        self.assertEqual(rc, 1)
        self.assertTrue(json.loads(out.getvalue())['stopped'])
        self.assertEqual(self.fx.db.conn.execute('SELECT COUNT(*) FROM image_analyses').fetchone()[0], 1)

    def test_original_allowlist_and_failed_batch_snapshot(self):
        aid = self.failed()
        old = self.fx.store.analysis(aid)
        with self.assertRaisesRegex(ValueError, 'original_missing'):
            ip.retained_original(old, [self.fx.root / 'elsewhere'])
        run = Mock()
        counts = ip.reanalyze_failed(self.fx.store, run, analysis_ids=[aid + 1], sleep=Mock())
        run.assert_not_called()
        self.assertEqual(counts['selected'], 0)


class DashboardRetryTests(unittest.TestCase):
    def setUp(self):
        self.fx = dashboard_fixture.DashboardTest()
        self.fx.setUp()
        self.addCleanup(self.fx.doCleanups)
        self.fx.app.settings({'vision_provider': 'gemini', 'vision_model': 'fixture', 'vision_key': 'private-key'})
        self.original = self.fx.root / 'media' / 'original.png'
        self.original.write_bytes(b'offline')
        with ip.Database(self.fx.dbpath) as db:
            store = ip.ImageStore(db)
            self.aid = store.save_analysis({'path': str(self.original), 'original_path': str(self.original),
                'artifact_dir': str(self.original.parent), 'sha256': ip.file_hash(self.original),
                'size': 7, 'width': 1, 'height': 1, 'format': 'PNG'},
                ocr={'status': 'success', 'text': 'saved'}, vision={'status': 'error', 'reason': 'rate_limited'},
                status='error', error_code='rate_limited', options={'vision_requested': True}, message_row_id=1)

    def test_job_consent_flags_and_limits(self):
        app = self.fx.app
        with self.assertRaisesRegex(Exception, 'đồng ý'):
            app.build_job('image_reanalyze', 'test.sqlite3', {'image_id': self.aid}, 'a'*32)
        argv, params, _ = app.build_job('image_reanalyze', 'test.sqlite3', {'image_id': self.aid, 'allow_remote': True}, 'a'*32)
        self.assertIn('reanalyze', argv)
        self.assertIn('--vision-timeout', argv)
        self.assertEqual(argv[argv.index('--vision-timeout') + 1], '90')
        self.assertNotIn('private-key', ' '.join(argv))
        self.assertEqual(params['message_ids'], [1])
        for limit in (0, 21):
            with self.assertRaises(Exception):
                app.build_job('image_reanalyze_failed', 'test.sqlite3', {'limit': limit, 'allow_remote': True}, 'a'*32)
        self.assertEqual(minimum_role('POST', '/api/jobs'), 'admin')

    def test_duplicate_guard_shared_and_batch(self):
        app = self.fx.app
        with patch('telegram_demo.dashboard_core.jobs.threading.Thread'):
            app.submit({'kind': 'image_reanalyze', 'params': {'image_id': self.aid, 'allow_remote': True}})
            with self.assertRaisesRegex(Exception, 'đang có tác vụ'):
                app.submit({'kind': 'image_reanalyze', 'params': {'image_id': self.aid, 'allow_remote': True}})
            with self.assertRaisesRegex(Exception, 'đang có tác vụ'):
                app.submit({'kind': 'image_reanalyze_failed', 'params': {'allow_remote': True}})
            with patch.object(app, 'build_job', return_value=([], {'message_id': 1, 'part_type': 'image'}, self.fx.dbpath)):
                with self.assertRaisesRegex(Exception, 'đang có tác vụ'):
                    app.submit({'kind': 'message_extract'})
        # Fake threads never consume these queues; keep cleanup immediate.
        app._workers = {'short': []}

    def test_deep_link_history_and_newer_analysis(self):
        with ip.Database(self.fx.dbpath) as db:
            store = ip.ImageStore(db)
            old = store.analysis(self.aid)
            for index in range(22):
                newest = store.save_analysis(old['media'], ocr=old['ocr'], vision={'status': 'success'},
                    status='partial', options=old['options'], message_row_id=1)
        with self.fx.app.read_db('test.sqlite3') as conn:
            result = self.fx.app.images(conn, self.aid)
        self.assertEqual(len(result['analyses']), 21)
        self.assertEqual(result['analyses'][-1]['id'], self.aid)
        self.assertEqual(result['analyses'][-1]['newer_analysis_id'], newest)
        self.assertEqual(result['failed_count'], 0)

    def test_job_http_route_audit_without_socket(self):
        from telegram_demo import dashboard_service as ds
        from telegram_demo.dashboard_core.common import DashboardError
        app = self.fx.app
        class FakeServer:
            def __init__(self, address, handler_class):
                self.handler_class = handler_class
        with patch('telegram_demo.dashboard_core.http.ThreadingHTTPServer', FakeServer), \
             patch.object(ds, 'lan_addresses', return_value=[]):
            server = app.create_server(port=0)
        handler_class = server.handler_class
        handler = object.__new__(handler_class)
        handler.command = 'POST'
        handler.client_address = ('127.0.0.1', 123)
        handler._guard = Mock()
        handler._query = Mock(return_value=('/api/jobs', {}))
        handler._authorize = Mock()
        handler._reply = Mock()
        for kind, params in [('image_reanalyze', {'image_id': self.aid, 'allow_remote': True}),
                             ('image_reanalyze_failed', {'limit': 1, 'allow_remote': True})]:
            body = json.dumps({'kind': kind, 'params': params}).encode()
            handler.headers = Message()
            handler.headers['Content-Type'] = 'application/json'
            handler.headers['Content-Length'] = str(len(body))
            handler.rfile = io.BytesIO(body)
            with patch.object(app, 'submit', return_value={'id': 'a'*32, 'kind': kind, 'params': {'db': 'test.sqlite3'}}) as submit, \
                 patch.object(app, '_audit') as audit:
                handler._post()
                self.assertEqual(submit.call_args.args[0]['kind'], kind)
                audit.assert_called_once_with(handler, 'job_submit', 'a'*32, {'kind': kind, 'db': 'test.sqlite3'})
        handler._guard.assert_called_with(mutation=True)
        handler._authorize.assert_called_with('/api/jobs')

        with patch.object(app._accounts, 'enabled', return_value=True):
            for role in ('viewer', 'reviewer'):
                handler.dashboard_user = {'role': role}
                with self.assertRaises(DashboardError):
                    handler_class._authorize(handler, '/api/jobs')
            handler.dashboard_user = {'role': 'admin'}
            handler_class._authorize(handler, '/api/jobs')
        handler.server = image.argparse.Namespace(server_port=9999, allowed_hosts={'localhost'}, dashboard_token='csrf')
        handler.path = '/api/jobs'
        handler.headers['Host'] = 'localhost:9999'
        with self.assertRaises(DashboardError) as caught:
            handler_class._guard(handler, mutation=True)
        self.assertEqual(caught.exception.code, 'csrf')
        handler.headers['X-Dashboard-Token'] = 'csrf'
        handler_class._guard(handler, mutation=True)

    def test_newer_success_same_message_with_different_sha_excludes_failure(self):
        with ip.Database(self.fx.dbpath) as db:
            store = ip.ImageStore(db)
            old = store.analysis(self.aid)
            store.save_analysis({**old['media'], 'sha256': 'b'*64}, ocr=old['ocr'],
                vision={'status': 'success'}, status='partial', options=old['options'], message_row_id=1)
            self.assertEqual(ip.failed_reanalyses(store), [])
            self.assertEqual(store.analysis(self.aid), old)

    def test_public_count_newer_link_and_missing_original(self):
        with self.fx.app.read_db('test.sqlite3') as conn:
            result = self.fx.app.images(conn)
        self.assertEqual(result['failed_count'], 1)
        self.assertNotIn('private-key', json.dumps(result))
        self.original.unlink()
        with self.assertRaisesRegex(Exception, 'original_missing'):
            self.fx.app.build_job('image_reanalyze', 'test.sqlite3', {'image_id': self.aid, 'allow_remote': True}, 'a'*32)


if __name__ == '__main__':
    unittest.main()
