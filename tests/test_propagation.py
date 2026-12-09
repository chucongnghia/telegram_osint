"""Deterministic, source-only propagation and migration contracts (no sockets)."""
from contextlib import closing
from datetime import datetime, timezone
from email.message import Message
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from telegram_demo import propagation as p, dashboard_service as ds, longterm_watch as lw
from telegram_demo.dashboard_core.common import DashboardError
from telegram_demo.dashboard_core.http import minimum_role
from telegram_demo.storage import Database, SCHEMA_VERSION

TEXT = ('Thông báo về hoạt động cộng đồng trong tuần này và các thông tin chi tiết '
        'được chia sẻ cho mọi người theo dõi để cùng chuẩn bị tốt cho chương trình. ' * 4)


def post(source=10, mid=1, **extra):
    return {'channel': f'source{source}', 'chat_id': source, 'peer_type': 'channel',
            'entity_kind': 'channel', 'message_id': mid, 'text': TEXT,
            'posted_at': '2026-12-01T00:00:00Z', **extra}


class FingerprintTests(unittest.TestCase):
    def test_determinism_normalization_and_signed_range(self):
        a = p.fingerprint(TEXT + ' https://example.org/one @account 123 😄')
        b = p.fingerprint(p.incitement.no_accent(TEXT.upper()) + ' https://other.org/two @other 999 🚀')
        self.assertEqual(a, b)
        self.assertEqual(a, p.fingerprint(TEXT))
        self.assertTrue(-(2**63) <= a[0] < 2**63)
        self.assertEqual(a[1], hashlib.sha256(p.normalized_text(TEXT).encode()).hexdigest())
        self.assertIsNone(p.fingerprint('short http://example.com ' * 1))
        self.assertIsNone(p.fingerprint(' @person 123 😄 ' * 30))

    def test_small_edit_has_small_hamming(self):
        a, b = p.fingerprint(TEXT)[0], p.fingerprint(TEXT + ' mới')[0]
        self.assertLessEqual(((a & p.MASK) ^ (b & p.MASK)).bit_count(), 3)


class PropagationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'test.sqlite3'
        self.db = Database(self.path)
        self.addCleanup(lambda: self.db.close())

    def save(self, *posts):
        self.db.save_payload({'posts': list(posts)})

    def clusters(self, **kwargs):
        return p.similar_clusters(self.db.conn, '2026-12-01', '2026-12-03', **kwargs)['clusters']

    def test_clusters_exact_and_sources_timeline_rank_flagged_parity(self):
        self.save(post(), post(10, 2), post(20, posted_at='2026-12-01T01:30:00Z',
            analysis={'incitement_score': 80, 'incitement_category': 'threat'}),
            post(30, text='unrelated short'), post(40, peer_type='user', entity_kind='user'))
        c = self.clusters()[0]
        self.assertEqual(c['source_count'], 2)
        self.assertEqual(c['message_count'], 3)
        self.assertEqual(c['flagged_count'], 1)
        self.assertEqual(c['max_heuristic_score'], 80)
        self.assertEqual(c['rank'], 2/3)
        self.assertEqual(c['representative_text'], TEXT)
        self.assertEqual(c['time_to_spread_minutes'], 90)
        self.assertEqual(c['first_appearance']['source']['id'], 1)
        self.assertEqual([t['message_id'] for t in c['timeline']], ['1', '2', '1'])
        self.assertEqual(self.clusters(min_sources=3), [])
        self.db.conn.execute('PRAGMA query_only=ON')
        self.assertEqual(len(self.clusters()), 1)

    def test_exact_duplicates_single_source_not_cluster(self):
        self.save(post(), post(10, 2))
        self.assertEqual(self.clusters(), [])

    def test_bands_near_duplicates_and_unrelated(self):
        self.save(post(), post(20, text=TEXT + ' mới'), post(30, text='completely unrelated weather and science reports from distant places with sunny skies and warm temperatures'))
        self.assertEqual(self.clusters()[0]['source_count'], 2)
        self.assertEqual(self.clusters(max_hamming=0), [])
        # Three changed bits across different bands must still be found.
        self.db.conn.execute("UPDATE message_fingerprints SET simhash=0,exact_sha256='a' WHERE message_row_id=1")
        self.db.conn.execute("UPDATE message_fingerprints SET simhash=?,exact_sha256='b' WHERE message_row_id=2", ((1 << 2) | (1 << 20) | (1 << 40),))
        self.assertEqual(self.clusters()[0]['source_count'], 2)

    def test_unsigned_hamming(self):
        self.save(post(), post(20, text=TEXT + ' something else'))
        self.db.conn.execute("UPDATE message_fingerprints SET simhash=-1,exact_sha256='a' WHERE message_row_id=1")
        self.db.conn.execute("UPDATE message_fingerprints SET simhash=-2,exact_sha256='b' WHERE message_row_id=2")
        self.assertEqual(self.clusters()[0]['source_count'], 2)

    def test_time_window_and_default_last_30_days(self):
        old = '2000-01-01T00:00:00Z'
        current = datetime.now(timezone.utc).isoformat()
        self.save(post(posted_at=old), post(20, posted_at=old))
        self.assertEqual(p.similar_clusters(self.db.conn)['clusters'], [])
        self.save(post(posted_at=current), post(20, posted_at=current))
        self.assertEqual(len(p.similar_clusters(self.db.conn)['clusters']), 1)
        self.assertEqual(self.clusters(), [])

    def test_graph_resolution_backfill_and_flagged_rule(self):
        origin = {'peer_type': 'channel', 'telegram_id': 77}
        self.save(post(forwarded_from_peer=origin, forwarded_message_id=42,
            analysis={'incitement_score': 95, 'incitement_category': 'criticism'}),
            post(20, forwarded_from_peer=origin, analysis={'incitement_score': 80, 'incitement_category': 'threat'}))
        graph = p.forward_graph(self.db.conn)
        self.assertEqual(len(graph['edges']), 2)
        self.assertTrue(any(n['label'] == 'channel:77' for n in graph['nodes']))
        self.assertEqual(sum(e['flagged_count'] for e in graph['edges']), 1)
        self.assertEqual(self.db.conn.execute('SELECT origin_message_id FROM message_forwards WHERE message_row_id=1').fetchone()[0], 42)
        self.save(post(77, channel_title='Known original'))
        self.assertEqual(self.db.conn.execute('SELECT COUNT(*) FROM message_forwards WHERE origin_entity_id IS NOT NULL').fetchone()[0], 2)
        self.assertTrue(any(n['label'] == 'Known original' for n in p.forward_graph(self.db.conn)['nodes']))
        self.assertEqual(p.forward_graph(self.db.conn, min_count=2)['edges'], [])
        # Query lazily resolves even if storage has not populated the FK.
        self.db.conn.execute('UPDATE message_forwards SET origin_entity_id=NULL')
        self.assertTrue(any(n['label'] == 'Known original' for n in p.forward_graph(self.db.conn)['nodes']))

    def test_no_user_origins_or_user_source_aggregation(self):
        self.save(post(forwarded_from_peer={'peer_type':'user','telegram_id':555}),
                  post(20, peer_type='user', entity_kind='user',
                       forwarded_from_peer={'peer_type':'channel','telegram_id':77}))
        self.assertEqual(self.db.conn.execute('SELECT COUNT(*) FROM message_forwards').fetchone()[0], 1)
        self.assertEqual(p.forward_graph(self.db.conn)['edges'], [])
        self.assertEqual(self.clusters(), [])

    def test_update_replaces_or_removes_derived_data(self):
        self.save(post(forwarded_from_peer={'peer_type':'chat','telegram_id':77}))
        self.save(post(text='short'))
        for table in ('message_forwards', 'message_fingerprints'):
            self.assertEqual(self.db.conn.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0], 0)

    def test_v10_migration_backfill_and_idempotence(self):
        self.save(post(forwarded_from_peer={'peer_type':'chat','telegram_id':77}), post(20, text='short'))
        before = [tuple(r) for r in self.db.conn.execute('SELECT * FROM messages')]
        self.db.conn.executescript('DROP TABLE message_forwards; DROP TABLE message_fingerprints; PRAGMA user_version=10;')
        self.db.close()
        for _ in range(2):
            self.db = Database(self.path)
            self.assertEqual(self.db.conn.execute('PRAGMA user_version').fetchone()[0], SCHEMA_VERSION)
            self.assertEqual([tuple(r) for r in self.db.conn.execute('SELECT * FROM messages')], before)
            self.assertEqual(self.db.conn.execute('SELECT simhash,exact_sha256,length FROM message_fingerprints').fetchone()[:], p.fingerprint(TEXT))
            self.assertEqual(self.db.conn.execute('SELECT COUNT(*) FROM message_forwards').fetchone()[0], 1)
            self.db.close()

    def test_derived_delete_cascades_and_origin_set_null(self):
        self.save(post(77), post(forwarded_from_peer={'peer_type':'channel','telegram_id':77}))
        self.db.conn.execute('DELETE FROM entities WHERE telegram_id=?', ('77',))
        self.assertIsNone(self.db.conn.execute('SELECT origin_entity_id FROM message_forwards').fetchone()[0])
        self.db.conn.execute('DELETE FROM messages')
        for table in ('message_forwards', 'message_fingerprints'):
            self.assertEqual(self.db.conn.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0], 0)

    def test_thorough_delete_purge_secure_bytes(self):
        marker = 'PRIVATEPROPAGATIONERASETOKEN'
        text = marker + ' confidential content held only briefly for propagation testing'
        self.save(post(text=text, forwarded_from_peer={'peer_type':'channel','telegram_id':77}))
        digest = p.fingerprint(text)[1].encode()
        self.db.purge_messages_before('2026-12-02T00:00:00Z')
        self.db.close()
        for file in self.path.parent.glob(self.path.name + '*'):
            self.assertNotIn(marker.encode(), file.read_bytes())
            self.assertNotIn(digest, file.read_bytes())

    def test_cluster_case_add_atomic_retry_and_validation(self):
        self.save(post(), post(20))
        cid = self.db.create_case('Cluster', actor='reviewer')['id']
        with self.assertRaises(LookupError):
            self.db.add_case_items(cid, [1, 999], actor='reviewer')
        self.assertEqual(self.db.get_case(cid)['items'], [])
        for _ in range(2):
            self.db.add_case_items(cid, [1, 2, 1], actor='reviewer')
        self.assertEqual(len(self.db.get_case(cid)['items']), 2)
        self.assertEqual(len(self.db.case_history(cid)), 3)
        with self.assertRaises(ValueError):
            self.db.add_case_items(cid, [True], actor='reviewer')

    def test_validation_and_legacy_empty(self):
        for kwargs in ({'since':'bad'}, {'since':'2026-12-03', 'until':'2026-12-01'}, {'max_hamming':4}, {'min_sources':1}, {'limit':0}, {'since':'9999-12-31T23:59:59-23:59'}, {'until':'0001-01-01'}):
            with self.assertRaises(ValueError):
                p.similar_clusters(self.db.conn, **kwargs)
        self.db.conn.executescript('DROP TABLE message_fingerprints; DROP TABLE message_forwards; PRAGMA user_version=10;')
        self.assertEqual(p.forward_graph(self.db.conn), {'supported':False, 'nodes':[], 'edges':[]})
        self.assertEqual(p.similar_clusters(self.db.conn), {'supported':False, 'clusters':[]})

    def test_cli_json_table_and_no_migration(self):
        self.save(post(), post(20))
        def run(*args):
            return subprocess.run([sys.executable, 'main.py', 'spread', '--db', str(self.path), *args],
                                  cwd=ROOT, text=True, capture_output=True, timeout=15)
        args = ['clusters', '--since', '2026-12-01', '--until', '2026-12-03']
        self.assertIn('Số nguồn', run(*args).stdout)
        self.assertEqual(json.loads(run(*args, '--json').stdout)['clusters'][0]['source_count'], 2)
        self.assertNotEqual(run('clusters', '--max-hamming', '64').returncode, 0)
        self.db.conn.executescript('DROP TABLE message_forwards; DROP TABLE message_fingerprints; PRAGMA user_version=10;')
        self.assertFalse(json.loads(run('graph', '--json').stdout)['supported'])
        self.assertEqual(self.db.conn.execute('PRAGMA user_version').fetchone()[0], 10)


class ForwardCaptureTests(unittest.TestCase):
    def test_cli_and_watch_source_capture_never_user_peer(self):
        from telegram_demo.cli.demo_telegram_api import to_record
        entity = type('Channel', (), {})()
        entity.id, entity.username, entity.title = 10, 'destination', 'Destination'
        manager = object.__new__(lw.WatchManager)
        for kind, tid in (('channel',77), ('chat',88), ('user',999)):
            peer = NS(**{kind+'_id':tid})
            msg = NS(id=1, message=TEXT, media=None, date=datetime.now(timezone.utc),
                     forward=NS(from_name='Display name', chat=None), fwd_from=NS(from_id=peer, channel_post=42))
            for record in (to_record(msg, entity), manager._record({'id':'watch'}, {'peer_type':'channel'}, entity, msg, msg.date, '')):
                self.assertEqual(record['forwarded_from'], 'Display name')
                if kind == 'user':
                    self.assertNotIn('forwarded_from_peer', record)
                else:
                    self.assertEqual(record['forwarded_from_peer'], {'peer_type':kind, 'telegram_id':tid})
                self.assertEqual(record['forwarded_message_id'], 42)


class SpreadDashboardTests(unittest.TestCase):
    def test_viewer_http_routes_validation_and_old_schema_read_only(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with patch.multiple(ds, DATA_DIR=root, JSON_DIR=root/'json', MEDIA_DIR=root/'media', SESSIONS_DIR=root/'sessions'):
                path = root/'collection.sqlite3'
                with Database(path) as db:
                    db.save_payload({'posts':[post(), post(20)]})
                app = ds.DashboardApp(path)
                self.addCleanup(app.close)
                with patch.object(ds,'lan_addresses',return_value=set()), patch.object(ds.ThreadingHTTPServer,'__init__',autospec=True,return_value=None) as init:
                    server = app.create_server(0)
                server.server_port = 8765
                Handler = init.call_args.args[2]
                def request(route):
                    handler = Handler.__new__(Handler)
                    handler.command, handler.path, handler.server = 'GET', route, server
                    handler.client_address = ('127.0.0.1',1234)
                    handler.connection = Mock()
                    handler.headers = Message()
                    handler.headers['Host'] = '127.0.0.1:8765'
                    handler.rfile, handler.wfile = io.BytesIO(), io.BytesIO()
                    handler.send_response, handler.send_header, handler.end_headers = Mock(), Mock(), Mock()
                    handler.do_GET()
                    return handler.send_response.call_args.args[0], json.loads(handler.wfile.getvalue())
                for view in ('graph','clusters'):
                    route = '/api/spread/'+view
                    self.assertEqual(minimum_role('GET',route),'viewer')
                    self.assertEqual(minimum_role('HEAD',route),'viewer')
                    status, result = request(route+'?since=2026-12-01&until=2026-12-03')
                    self.assertEqual(status,200)
                    self.assertTrue(result['supported'])
                for params in ('limit=0','max_hamming=4','since=bad','min_sources=1','unexpected=1','limit=x'):
                    self.assertEqual(request('/api/spread/clusters?'+params)[0],400)
                with closing(sqlite3.connect(path)) as conn:
                    conn.executescript('DROP TABLE message_fingerprints; DROP TABLE message_forwards; PRAGMA user_version=10;')
                for view in ('graph','clusters'):
                    self.assertFalse(request('/api/spread/'+view)[1]['supported'])
                with closing(sqlite3.connect(path)) as conn:
                    self.assertEqual(conn.execute('PRAGMA user_version').fetchone()[0],10)
