"""Alert settings use real authorization and audit handlers, without sockets."""
import json
import sqlite3
from contextlib import closing
import unittest
from unittest.mock import patch

import test_dashboard_accounts as fixture
from telegram_demo import alerts
from telegram_demo.dashboard_core.http import minimum_role


class AlertDashboardTests(unittest.TestCase):
    setUp = fixture.AccountsTest.setUp
    request = fixture.AccountsTest.request
    enable = fixture.AccountsTest.enable

    def test_admin_only_config_and_test_and_no_secret_in_response_or_audit(self):
        self.enable()
        tokens = {role: self.store.new_session(self.store.user(role)) for role in ('viewer', 'reviewer', 'admin')}
        for role in ('viewer', 'reviewer'):
            for route, body in (('/api/settings', {'alerts': {'enabled': True}}), ('/api/alerts/test', {})):
                status, _, raw = self.request('POST', route, body, token=tokens[role])
                self.assertEqual(status, 403)
                self.assertEqual(json.loads(raw)['code'], 'forbidden')
        self.assertEqual(minimum_role('POST', '/api/alerts/test'), 'admin')
        self.app._watch_call = fixture.Mock()
        settings = dict(enabled=True, bot_token='123:PRIVATE_TOKEN_MARKER', telegram_enabled=True,
                        chat_ids=['1'], smtp_password='PRIVATE_SMTP_PASSWORD_MARKER')
        status, _, raw = self.request('POST', '/api/settings', {'alerts': settings}, token=tokens['admin'])
        self.assertEqual(status, 200, raw)
        self.app._watch_call.assert_called_once_with('start')
        public = json.loads(raw)['config']['alerts']
        self.assertTrue(public['bot_token_set'])
        self.assertTrue(public['smtp_password_set'])
        self.assertNotIn('PRIVATE_', raw.decode())
        # Other secret saves preserve the alerts block and vice versa.
        status, _, raw = self.request('POST', '/api/settings', {'jev_key': 'PRIVATE_JEV_KEY_MARKER'}, token=tokens['admin'])
        self.assertEqual(status, 200)
        saved = json.loads(fixture.ds._secrets_path().read_text())
        self.assertEqual(saved['alerts']['bot_token'], settings['bot_token'])
        status, _, _ = self.request('POST', '/api/settings', {'alerts': {'hourly_cap': 5}}, token=tokens['admin'])
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(fixture.ds._secrets_path().read_text())['jev_key'], 'PRIVATE_JEV_KEY_MARKER')
        with patch.object(alerts.Transport, 'send', side_effect=OSError('PRIVATE_TOKEN_MARKER')):
            status, _, raw = self.request('POST', '/api/alerts/test', {}, token=tokens['admin'])
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)['failed'], 1)
        self.assertNotIn('PRIVATE_', raw.decode())
        for token in tokens.values():
            status, _, raw = self.request('GET', '/api/bootstrap', token=token)
            self.assertEqual(status, 200)
            self.assertNotIn('PRIVATE_', raw.decode())
        audits = self.store.audit_rows()
        changes = [r for r in audits if r['action'] == 'alert_config_change']
        self.assertEqual(len(changes), 2)
        self.assertEqual(json.loads(changes[-1]['detail_json']), {'keys': sorted(settings)})
        self.assertTrue(any(r['action'] == 'alert_test' for r in audits))
        self.assertNotIn('PRIVATE_', str(audits))
        with closing(sqlite3.connect(self.root / 'data/dashboard.sqlite3')) as conn:
            self.assertNotIn('PRIVATE_', str(conn.execute('SELECT * FROM alert_log').fetchall()))
        self.assertNotIn('PRIVATE_', self.app._sanitize('123:PRIVATE_TOKEN_MARKER PRIVATE_SMTP_PASSWORD_MARKER'))

    def test_rejects_mixed_or_invalid_config_without_echoing_values(self):
        self.enable()
        token = self.store.new_session(self.store.user('admin'))
        for data in ({'alerts': {'bot_token': 'PRIVATE_BAD_TOKEN'}},
                     {'alerts': {'include_snippet': 'true'}}, {'alerts': {}, 'jev_key': 'PRIVATE_KEY'}):
            status, _, raw = self.request('POST', '/api/settings', data, token=token)
            self.assertEqual(status, 400)
            self.assertNotIn('PRIVATE_', raw.decode())
        status, _, raw = self.request('POST', '/api/alerts/test', {'bot_token': 'PRIVATE_TOKEN'}, token=token)
        self.assertEqual(status, 400)
        self.assertNotIn('PRIVATE_', raw.decode())
