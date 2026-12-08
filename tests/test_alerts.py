"""Offline alerts: temporary stores, injected time, no providers or sockets."""
from contextlib import closing, redirect_stdout, redirect_stderr
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import stat
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from telegram_demo import alerts, incitement, paths, reviews
from telegram_demo.cli import alerts as cli
from telegram_demo.longterm_watch import WatchManager
from telegram_demo.storage import Database
from telegram_demo.text_classifier import ClassifierStore


def post(mid, score=80, category='threat', channel='fixture'):
    return dict(channel=channel, message_id=mid, text='PRIVATE_BODY_' + str(mid),
                posted_at='2026-01-01T01:00:00Z', analysis=dict(incitement_score=score,
                incitement_category=category, incitement_category_vi=incitement.LABELS_VI[category]))


class FakeTransport:
    def __init__(self):
        self.calls = []
        self.fail = False

    def send(self, channel, destination, text, config):
        self.calls.append((channel, destination, text))
        if self.fail:
            raise OSError(config.get('bot_token', '') + config.get('smtp_password', ''))


class AlertTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.db_path, self.store_path = self.root / 'collection.sqlite3', self.root / 'dashboard.sqlite3'
        self.patch = patch.multiple(paths, DATA_DIR=self.root, JSON_DIR=self.root / 'json')
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.db = Database(self.db_path)
        self.addCleanup(self.db.close)
        self.now = 10000.
        self.transport = FakeTransport()
        self.config = dict(enabled=True, telegram_enabled=True, bot_token='123:SECRET_TOKEN',
                           chat_ids=['-10010'], smtp_password='SECRET_PASSWORD')
        self.dispatchers = []
        self.addCleanup(lambda: [d.close() for d in self.dispatchers])
        self.d = self.dispatcher()

    def dispatcher(self, **changes):
        d = alerts.AlertDispatcher(self.store_path, {**self.config, **changes},
                                   clock=lambda: self.now, transport=self.transport)
        self.dispatchers.append(d)
        return d

    def save(self, *posts):
        self.db.save_payload({'posts': list(posts)})

    def classify(self, mid, label):
        text = self.db.conn.execute('SELECT text FROM messages WHERE id=?', (mid,)).fetchone()[0]
        ClassifierStore(self.db).save(dict(message_row_id=mid, input_sha256=hashlib.sha256(text.encode()).hexdigest(),
            state={'text': text}, source={}), batch_id='fixture', provider='fixture', model='fixture',
            backend_key='fixture', status='success', label=label)

    def scan(self, d=None):
        return (d or self.d).scan_once(self.db_path, self.db_path.name)

    def logs(self):
        with closing(sqlite3.connect(self.store_path)) as conn:
            conn.row_factory = sqlite3.Row
            return [dict(r) for r in conn.execute('SELECT * FROM alert_log ORDER BY id')]

    def test_no_backlog_and_minimal_metadata(self):
        self.save(post(1))
        self.assertTrue(self.scan()['initialized'])
        self.assertFalse(self.transport.calls)
        self.save(post(2))
        self.assertEqual(self.scan()['sent'], 1)
        payload = self.transport.calls[0][2]
        for fragment in ('https://t.me/fixture/2', '2026-01-01', 'High-risk', incitement.LABELS_VI['threat'], 'mở tab Duyệt'):
            self.assertIn(fragment, payload)
        self.assertNotIn('PRIVATE_BODY', payload)
        self.assertNotIn('PRIVATE_BODY', str(self.logs()))
        self.assertEqual(self.scan()['sent'], 0)

    def test_review_queue_flagged_parity_and_latest_jev(self):
        self.scan()
        messages = [post(i, score, category) for i, (score, category) in enumerate(
            [(80, 'threat'), (60, 'criticism'), (20, 'threat'), (99, 'call_to_protest'),
             (0, 'criticism'), (0, 'threat'), (80, 'threat')], 1)]
        self.save(*messages)
        self.classify(5, 'threat')
        self.classify(6, 'threat')
        self.classify(6, 'criticism')
        self.db.add_review(7, status='dismissed', reviewer='fixture')
        query, args = reviews.queue_query(self.db.conn)
        expected = {r[0] for r in self.db.conn.execute(query, args)}
        d = self.dispatcher(min_score=incitement.THRESHOLD_SUSPICIOUS, cooldown_seconds=0)
        self.d.close()
        self.scan(d)
        actual = {r['message_row_id'] for r in self.logs()}
        self.assertEqual(actual, expected)
        self.assertEqual(actual, {1, 5})

    def test_low_score_jev_bypasses_threshold_and_late_classification(self):
        self.scan()
        self.save(post(1, 0, 'criticism'))
        self.assertEqual(self.scan()['queued'], 0)
        self.classify(1, 'threat')
        self.assertEqual(self.scan()['sent'], 1)
        self.assertIn('Jev: threat', self.transport.calls[0][2])

    def test_default_threshold_requires_heuristic_sixty(self):
        self.scan()
        self.save(post(1, 59))
        self.assertEqual(self.scan()['sent'], 0)
        self.save(post(1, 60))
        self.assertEqual(self.scan()['sent'], 1)

    def test_source_cooldown_durable_aggregate(self):
        self.scan()
        self.save(post(1), post(2), post(3))
        self.assertEqual(self.scan()['sent'], 1)
        self.assertEqual(sum(r['status'] == 'suppressed' for r in self.logs()), 2)
        self.d.close()
        d = self.dispatcher()
        self.now += 599
        self.assertEqual(self.scan(d)['sent'], 0)
        self.now += 1
        self.assertEqual(self.scan(d)['sent'], 1)
        self.assertIn('2 tin mới cần xem tại fixture', self.transport.calls[-1][2])
        self.assertIsNone(self.logs()[-1]['message_row_id'])
        self.assertEqual(self.scan(d)['sent'], 0)

    def test_hourly_cap_one_global_summary_across_databases(self):
        self.d.close()
        d = self.dispatcher(hourly_cap=1, cooldown_seconds=0)
        self.scan(d)
        self.save(post(1), post(2), post(3, channel='second'))
        self.assertEqual(self.scan(d)['sent'], 1)
        second = self.root / 'second.sqlite3'
        with Database(second) as other:
            d.scan_once(second, second.name)
            other.save_payload({'posts': [post(1)]})
            self.assertEqual(d.scan_once(second, second.name)['sent'], 0)
        self.now += 3599
        self.assertEqual(self.scan(d)['sent'], 0)
        self.now += 1
        self.assertEqual(self.scan(d)['sent'], 1)
        self.assertIn('3 tin mới cần xem (tổng hợp giới hạn giờ)', self.transport.calls[-1][2])
        self.assertEqual(len(self.transport.calls), 2)

    def test_cap_summary_also_starts_source_cooldown(self):
        self.d.close()
        d = self.dispatcher(hourly_cap=2)
        self.scan(d)
        self.save(post(1), post(2, channel='second'), post(3))
        self.assertEqual(self.scan(d)['sent'], 2)
        self.now += 3600
        self.assertEqual(self.scan(d)['sent'], 1)
        self.save(post(4))
        self.assertEqual(self.scan(d)['sent'], 0)
        self.now += 600
        self.assertEqual(self.scan(d)['sent'], 1)
        self.assertIn('1 tin mới cần xem tại fixture', self.transport.calls[-1][2])

    def test_dedup_across_restarts(self):
        self.scan()
        self.save(post(1))
        self.scan()
        self.d.close()
        self.now += 1000
        self.assertEqual(self.scan(self.dispatcher())['sent'], 0)
        self.assertEqual(len(self.transport.calls), 1)

    def test_retry_backoff_give_up_and_no_exception_secrets(self):
        self.scan()
        self.save(post(1))
        self.transport.fail = True
        self.assertEqual(self.scan()['failed'], 1)
        self.assertEqual(self.logs()[0]['attempts'], 1)
        self.now += 29
        self.assertEqual(self.scan()['failed'], 0)
        self.now += 1
        self.assertEqual(self.scan()['failed'], 1)
        self.d.close()
        d = self.dispatcher()
        for delay in (60, 120, 240):
            self.now += delay
            self.assertEqual(self.scan(d)['failed'], 1)
        self.now += 9999
        self.assertEqual(self.scan(d)['failed'], 0)
        row = self.logs()[0]
        self.assertEqual(row['attempts'], 5)
        self.assertIsNone(row['retry_at'])
        self.assertEqual(row['error_code'], 'delivery_failed')
        shown = json.dumps(d.status()) + str(self.logs())
        self.assertNotIn('SECRET_TOKEN', shown)
        self.assertNotIn('SECRET_PASSWORD', shown)

    def test_retry_success_does_not_repeat_successful_destination(self):
        self.d.close()
        d = self.dispatcher(chat_ids=['1', '2'])
        def send(channel, destination, text, config):
            if destination == '2' and self.now == 10000:
                raise OSError('SECRET_PASSWORD')
        self.transport.send = Mock(side_effect=send)
        self.scan(d)
        self.save(post(1))
        self.assertEqual(self.scan(d), {'queued': 1, 'sent': 1, 'failed': 1})
        self.now += 30
        self.assertEqual(self.scan(d)['sent'], 1)
        self.assertEqual([c.args[1] for c in self.transport.send.call_args_list], ['1', '2', '2'])

    def test_snippet_opt_in_bounded_and_internal_link(self):
        self.scan()
        item = post(1)
        item.update(text='Z' * 500, channel='invalid username')
        self.save(item)
        self.d.close()
        d = self.dispatcher(include_snippet=True)
        self.scan(d)
        text = self.transport.calls[0][2]
        self.assertIn('Z' * 120, text)
        self.assertNotIn('Z' * 121, text)
        self.assertIn('#message 1', text)

    def test_saved_tme_link_when_source_has_no_username(self):
        self.scan()
        self.save(post(1))
        self.db.conn.execute("UPDATE entities SET username=NULL")
        self.db.conn.execute("UPDATE messages SET url='https://t.me/c/123/1'")
        self.db.conn.commit()
        self.scan()
        self.assertIn('https://t.me/c/123/1', self.transport.calls[0][2])

    def test_source_allowlist(self):
        self.scan()
        self.save(post(1), post(2, channel='second'))
        source = self.db.conn.execute('SELECT entity_id FROM messages WHERE id=1').fetchone()[0]
        self.d.close()
        self.assertEqual(self.scan(self.dispatcher(source_ids=[source]))['sent'], 1)

    def test_lease_blocks_scan_test_and_cursor(self):
        self.scan()
        self.save(post(1))
        second = self.dispatcher()
        self.assertEqual(self.scan(second), {'locked': True})
        self.assertEqual(second.test(), {'locked': True})
        self.assertEqual(second.init_cursor(self.db_path, self.db_path.name), {'locked': True})
        self.d.close()
        self.assertEqual(self.scan(second)['sent'], 1)
        self.assertEqual(stat.S_IMODE(Path(str(self.store_path) + '.alerts-lock').stat().st_mode), 0o600)

    def test_collection_read_only_and_no_schema_changes(self):
        self.scan()
        self.save(post(1))
        before = list(self.db.conn.iterdump())
        self.scan()
        self.assertEqual(before, list(self.db.conn.iterdump()))
        with closing(self.d._database(self.db_path)) as conn:
            with self.assertRaises(sqlite3.OperationalError):
                conn.execute('DELETE FROM messages')

    def test_private_config_preserves_other_settings(self):
        path = paths.JSON_DIR / 'dashboard_secrets.json'
        path.parent.mkdir()
        path.write_text(json.dumps({'jev_key': 'OTHER_KEY', 'vision': {'key': 'VISION_KEY'}}))
        config = alerts.save_config(self.config)
        self.assertEqual(json.loads(path.read_text())['jev_key'], 'OTHER_KEY')
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(alerts.load_config(), config)
        self.assertNotIn('SECRET_', json.dumps(alerts.public_config(config)))
        for changes in ({'min_score': -1}, {'enabled': 'false'}, {'unknown': 'SECRET'},
                        {'recipients': ['a\nb@example.com']}, {'smtp_security': 'none'},
                        {'bot_token': 'invalid/token'}, {'source_ids': [True]}, {'smtp_port': 0}):
            with self.subTest(changes=list(changes)):
                with self.assertRaises(ValueError):
                    alerts.save_config(changes)
        self.assertEqual(alerts.load_config(), config)

    def test_cli_config_status_test_run_cursor(self):
        def call(*args):
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                code = cli.main(args, transport=self.transport, clock=lambda: self.now)
            self.assertNotIn('SECRET_', out.getvalue() + err.getvalue())
            return code, out.getvalue()
        self.assertEqual(call('config', 'set', 'enabled', 'true')[0], 0)
        for key, value in (('telegram_enabled', 'true'), ('chat_ids', '["1"]')):
            self.assertEqual(call('config', 'set', key, value)[0], 0)
        with patch.object(cli.getpass, 'getpass', return_value=self.config['bot_token']):
            self.assertEqual(call('config', 'set-secret', 'bot_token')[0], 0)
        self.assertEqual(call('config', 'show')[0], 0)
        self.save(post(1))
        self.assertEqual(call('init-cursor', '--db', str(self.db_path))[0], 0)
        self.save(post(2))
        self.assertEqual(call('run', '--once', '--db', str(self.db_path))[0], 0)
        self.assertEqual(call('status')[0], 0)
        self.assertEqual(call('test')[0], 0)
        self.assertEqual(len(self.transport.calls), 2)
        with closing(sqlite3.connect(self.store_path)) as conn:
            audit = str(conn.execute('SELECT action,detail_json FROM dashboard_audit').fetchall())
            self.assertIn('alert_config_change', audit)
            self.assertIn('alert_test', audit)
            self.assertNotIn('SECRET_', audit)

    def test_discovery_ignores_foreign_databases_backups_and_symlinks(self):
        with closing(sqlite3.connect(self.root / 'foreign.sqlite3')) as conn:
            conn.execute('CREATE TABLE unrelated(id)')
        (self.root / 'linked.sqlite3').symlink_to(self.db_path)
        with Database(self.root / 'backup.sqlite3'):
            pass
        self.assertEqual(alerts.collection_paths(self.root), [self.db_path])

    def test_disabled_does_not_initialize_or_send(self):
        self.d.close()
        d = self.dispatcher(enabled=False)
        self.save(post(1))
        self.assertEqual(self.scan(d), {'disabled': True})
        self.assertEqual(d.status()['cursors'], [])
        self.assertEqual(d.test()['sent'], 1)  # Explicit test works while disabled.

    def test_watch_runner_owner_invokes_alerts_management_client_does_not(self):
        called = threading.Event()
        with patch.object(alerts, 'runner_scan', side_effect=lambda *args: called.set()):
            manager = WatchManager(self.store_path, alert_databases=[self.db_path])
            manager.start()
            try:
                self.assertTrue(called.wait(2))
                called.clear()
                second = WatchManager(self.store_path, alert_databases=[self.db_path])
                try:
                    self.assertEqual(second.start(), 'elsewhere')
                    self.assertFalse(called.wait(.05))
                finally:
                    second.close()
            finally:
                manager.close()
            called.clear()
            manager = WatchManager(self.store_path, run_workers=False)
            manager.start()
            manager.close()
            self.assertFalse(called.is_set())


class TransportTests(unittest.TestCase):
    def setUp(self):
        self.config = alerts.validate_config(dict(bot_token='123:TOKEN', smtp_host='smtp.example',
            smtp_port=587, smtp_user='alice', smtp_password='PASSWORD', smtp_from='a@example.com'))

    def test_telegram_https_json_no_preview(self):
        response = Mock()
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        response.read.return_value = b'{"ok":true}'
        with patch.object(alerts.request, 'urlopen', return_value=response) as open_url:
            alerts.Transport().send('telegram', '-100123', 'Metadata', self.config)
        req = open_url.call_args.args[0]
        self.assertEqual(req.full_url, 'https://api.telegram.org/bot123:TOKEN/sendMessage')
        self.assertEqual(req.method, 'POST')
        self.assertEqual(json.loads(req.data), dict(chat_id='-100123', text='Metadata', link_preview_options={'is_disabled': True}))
        self.assertEqual(open_url.call_args.kwargs['timeout'], 15)

    def test_telegram_rejected(self):
        with patch.object(alerts.request, 'urlopen') as open_url:
            open_url.return_value.__enter__.return_value.read.return_value = b'{"ok":false}'
            with self.assertRaises(RuntimeError):
                alerts.Transport().send('telegram', '1', 'test', self.config)

    def test_smtp_tls_and_ssl(self):
        for security, factory in [('starttls', 'SMTP'), ('ssl', 'SMTP_SSL')]:
            with self.subTest(security=security), patch.object(alerts.smtplib, factory) as smtp:
                config = {**self.config, 'smtp_security': security}
                alerts.Transport().send('email', 'b@example.com', 'Metadata tiếng Việt', config)
                client = smtp.return_value.__enter__.return_value
                client.login.assert_called_once_with('alice', 'PASSWORD')
                self.assertEqual(client.starttls.call_count, int(security == 'starttls'))
                message = client.send_message.call_args.args[0]
                self.assertEqual(message['From'], 'a@example.com')
                self.assertEqual(message['To'], 'b@example.com')
                self.assertIn('Metadata tiếng Việt', message.get_content())
                self.assertNotIn('PASSWORD', message.as_string())
