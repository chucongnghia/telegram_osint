"""Real dashboard handlers, role checks and privacy-preserving maintenance audit."""
import json
from unittest.mock import patch
import unittest

import test_dashboard_accounts as fixture
from telegram_demo import dashboard_service as ds
from telegram_demo.dashboard_core.http import minimum_role


class DashboardHealthTests(unittest.TestCase):
    setUp = fixture.AccountsTest.setUp
    request = fixture.AccountsTest.request
    enable = fixture.AccountsTest.enable

    def test_roles_health_policy_run_and_audit(self):
        self.enable()
        tokens = {role: self.store.new_session(self.store.user(role)) for role in ('admin', 'reviewer', 'viewer')}
        for route in ('/api/health', '/api/maintenance'):
            self.assertEqual(minimum_role('GET', route), 'admin')
            self.assertEqual(minimum_role('HEAD', route), 'admin')
            for role in ('reviewer', 'viewer'):
                self.assertEqual(self.request('GET', route, token=tokens[role])[0], 403)
            response, _, raw = self.request('GET', route, token=tokens['admin'])
            self.assertEqual(response, 200, raw)
            self.assertNotIn(b'PRIVATE_MESSAGE', raw)
        for role in ('reviewer', 'viewer'):
            for route in ('/api/maintenance/policy', '/api/maintenance/run'):
                self.assertEqual(self.request('POST', route, {}, token=tokens[role])[0], 403)
        self.assertEqual(self.request('POST', '/api/maintenance/policy', {'prune_messages_days': 6}, token=tokens['admin'])[0], 400)
        self.assertEqual(self.request('POST', '/api/maintenance/policy', {'prune_messages_days': 30}, token=tokens['admin'])[0], 200)
        self.assertEqual(self.request('POST', '/api/maintenance/run', {}, token=tokens['admin'])[0], 200)
        rows = self.store.audit_rows()
        self.assertTrue(any(r['action'] == 'maintenance_run' for r in rows))
        self.assertTrue(any(r['action'] == 'maintenance_policy_change' for r in rows))
        self.assertNotIn('PRIVATE_MESSAGE', json.dumps(rows))

    def test_healthz_local_public_minimal_remote_viewer_and_csrf(self):
        self.enable()
        code, _, raw = self.request('GET', '/healthz')
        self.assertEqual(code, 200)
        self.assertEqual(set(json.loads(raw)), {'ok'})
        self.assertIsInstance(json.loads(raw)['ok'], bool)
        code, _, raw = self.request('HEAD', '/healthz')
        self.assertEqual(code, 200)
        self.assertEqual(raw, b'')
        admin = self.store.new_session(self.store.user('admin'))
        code, _, _ = self.request('POST', '/api/maintenance/run', {}, token=admin, headers={'X-Dashboard-Token': 'wrong'})
        self.assertEqual(code, 403)
        with patch.object(ds, 'lan_addresses', return_value=set()), \
                patch.object(ds.ThreadingHTTPServer, '__init__', autospec=True, return_value=None) as init:
            self.app.create_server(0, '0.0.0.0')
        self.handler = init.call_args.args[2]
        self.assertEqual(self.request('GET', '/healthz')[0], 401)
        viewer = self.store.new_session(self.store.user('viewer'))
        code, _, raw = self.request('GET', '/healthz', token=viewer)
        self.assertEqual(code, 200)
        self.assertEqual(set(json.loads(raw)), {'ok'})


if __name__ == '__main__':
    unittest.main()
