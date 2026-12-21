"""Offline forward-origin contracts; fake coroutines perform no I/O or loop work."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from telegram_demo import content_search, dashboard_service as ds, forward_origins as fo, propagation
from telegram_demo.cli import spread
from telegram_demo.dashboard_core.common import DashboardError
from telegram_demo.dashboard_core.http import minimum_role
from telegram_demo.storage import SCHEMA_VERSION, Database

try:
    from telethon import functions, types
except ImportError:
    types = None


def ready(coroutine):
    """Complete fake-only coroutines without opening an asyncio socket pair."""
    try:
        coroutine.send(None)
    except StopIteration as done:
        return done.value
    finally:
        coroutine.close()
    raise AssertionError('Fake unexpectedly required event-loop I/O')


def chat(tid=77, username='origin77', cls='Channel', **extra):
    obj = type(cls, (), {})()
    obj.__dict__.update(id=tid, username=username, title='Nguồn gốc', broadcast=cls.startswith('Channel'))
    obj.__dict__.update(extra)
    return obj


def post(mid=1, origin=77, **extra):
    return {'channel': 'destination', 'chat_id': 10, 'peer_type': 'channel',
            'entity_kind': 'channel', 'message_id': mid, 'text': 'Nội dung chuyển tiếp',
            'posted_at': f'2026-12-{mid:02d}T00:00:00Z',
            'forwarded_from_peer': {'peer_type': 'channel', 'telegram_id': origin}, **extra}


def origin(tid=77, candidates=None, peer_type='channel'):
    return {'telegram_id': tid, 'peer_type': peer_type, 'candidates': candidates or [
        {'peer_type': 'channel', 'telegram_id': '10', 'username': 'destination', 'message_id': '1'}]}


class FakeClient:
    flood_sleep_threshold = 30

    def __init__(self, messages, full=None):
        self.messages = iter(messages)
        self.full = full or NS(full_chat=NS(participants_count=1234))
        self.peers, self.reads, self.requests = [], [], []
        self.id_error = None
        self.alias_peer = None

    async def get_input_entity(self, peer):
        self.peers.append(peer)
        if isinstance(peer, str):
            return self.alias_peer
        if self.id_error:
            raise self.id_error
        if isinstance(peer, types.PeerChat):
            return types.InputPeerChat(peer.chat_id)
        return types.InputPeerChannel(peer.channel_id, 123)

    async def get_messages(self, peer, ids):
        self.reads.append((peer, ids))
        value = next(self.messages)
        if isinstance(value, Exception):
            raise value
        return None if value is None else NS(forward=NS(chat=value))

    async def __call__(self, request):
        assert isinstance(request, functions.channels.GetFullChannelRequest), type(request).__name__
        assert self.flood_sleep_threshold == 0
        self.requests.append(request)
        if isinstance(self.full, Exception):
            raise self.full
        return self.full


class CaptureTests(unittest.TestCase):
    def test_usernames_only_for_matching_chats_and_active_aliases(self):
        for cls in propagation.CHAT_TYPES:
            obj = chat(cls=cls)
            kind = 'channel' if cls.startswith('Channel') else 'chat'
            msg = NS(forward=NS(chat=obj), fwd_from=NS(from_id=NS(**{kind+'_id': 77})))
            self.assertEqual(propagation.forward_fields(msg)['forwarded_from_username'], 'origin77')
            msg.fwd_from.from_id = NS(**{kind+'_id': 78})
            self.assertNotIn('forwarded_from_username', propagation.forward_fields(msg))
            msg.fwd_from.from_id = None
            obj.username = None
            obj.usernames = [NS(username='inactive', active=False), NS(username='@active_one', active=True),
                             NS(username='active_two', active=True)]
            self.assertEqual(propagation.forward_fields(msg)['forwarded_from_username'], 'active_one')
        for cls in ('User', 'UserEmpty', 'Bot'):
            msg = NS(forward=NS(chat=chat(cls=cls)), fwd_from=NS(from_id=NS(user_id=999)))
            self.assertNotIn('forwarded_from_username', propagation.forward_fields(msg))
            self.assertNotIn('forwarded_from_peer', propagation.forward_fields(msg))


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'collection.sqlite3'
        self.db = Database(self.path)
        self.addCleanup(self.db.close)

    def save(self, *posts):
        self.db.save_payload({'posts': list(posts)})

    def test_pending_order_candidates_namespace_and_exclusions(self):
        self.save(*(post(i, 77) for i in range(1, 6)), post(6, 88), post(7, 99), post(8, 100),
                  post(9, 101), post(10, 102), post(11, 103), post(12, 104),
                  post(13, 200, source='demo'))
        # Empty entity is eligible; username, collection (both forms), prior discovery are not.
        with self.db.transaction():
            self.db._entity('telegram', telegram_id=88)
            self.db._entity('telegram', 'knownuser', telegram_id=99)
        self.save({'channel': 'collected', 'chat_id': 100, 'peer_type': 'channel', 'message_id': 1})
        self.db.save_payload({'posts': [], 'groups': [{'channel': '101'}]})
        for tid, public in ((102, False), (103, True)):
            self.db.save_payload({'usernames': [{'telegram_id': tid, 'peer_type': 'channel',
                                                'username': '', 'public': public}]})
        with self.db.transaction():
            self.db._entity('telegram', telegram_id=104)
        rows = fo.pending(self.db.conn, 50)
        self.assertEqual([r['telegram_id'] for r in rows], [77, 88, 104])
        self.assertEqual(rows[0]['count'], 5)
        self.assertEqual([c['message_id'] for c in rows[0]['candidates']], ['5', '4', '3'])
        self.assertEqual(rows[0]['candidates'][0], {'peer_type': 'channel', 'telegram_id': '10',
                         'username': 'destination', 'message_id': '5'})
        self.assertEqual(len(fo.pending(self.db.conn, 1)), 1)
        for limit in (True, 0, 201):
            with self.assertRaises(ValueError):
                fo.pending(self.db.conn, limit)
        nodes = propagation.forward_graph(self.db.conn)['nodes']
        graph_pending = {int(n['telegram_id']) for n in nodes if n['needs_lookup'] and n['id'] != 'demo:channel:200'}
        self.assertEqual(graph_pending, {77, 88, 104})

    def test_save_id_only_reuses_entity_and_clears_pending(self):
        self.save(post())
        for public in (False, True, False):
            self.db.save_payload({'backend': 'telethon-forward-origins', 'source': 'forward-origins',
                'usernames': [{'telegram_id': 77, 'peer_type': 'channel', 'kind': 'channel',
                              'username': '', 'name': 'Nguồn gốc', 'public': public}]}, tool='forward_origins')
            self.assertEqual(fo.pending(self.db.conn), [])
        self.assertEqual(self.db.conn.execute("SELECT COUNT(*) FROM entities WHERE telegram_id='77'").fetchone()[0], 1)
        self.assertEqual(self.db.conn.execute('PRAGMA user_version').fetchone()[0], SCHEMA_VERSION)
        self.assertEqual(self.db.conn.execute('SELECT COUNT(*) FROM entities WHERE namespace!=?', ('telegram',)).fetchone()[0], 0)
        self.assertIsNotNone(self.db.conn.execute('SELECT origin_entity_id FROM message_forwards').fetchone()[0])

    def test_username_producers_keep_legacy_behavior_and_reuse_chat_ids(self):
        for tid, peer in ((True, 'channel'), (0, 'chat'), (-4, 'channel'), (77, 'user'), ('77', 'channel')):
            self.db.save_payload({'usernames': [{'username': f'test{len(str(tid))}{peer}',
                'telegram_id': tid, 'peer_type': peer}]})
        self.assertEqual(self.db.conn.execute('SELECT COUNT(*) FROM entities WHERE telegram_id IS NOT NULL').fetchone()[0], 0)
        for _ in range(2):
            self.db.save_payload({'usernames': ['legacyname', {'username': 'linked', 'telegram_id': 55,
                'peer_type': 'channel', 'kind': 'group'}, {'username': '', 'telegram_id': 55, 'peer_type': 'chat'}]})
        self.assertEqual(self.db.conn.execute("SELECT COUNT(*) FROM entities WHERE telegram_id='55'").fetchone()[0], 2)
        self.assertEqual(self.db.conn.execute("SELECT COUNT(*) FROM entities WHERE username='legacyname'").fetchone()[0], 1)

    def test_graph_fallback_malformed_private_collected_and_edges(self):
        self.save(post(1, forwarded_from='Tên cũ', forwarded_from_username='oldername', forwarded_message_id=4),
                  post(2, forwarded_from='Tên mới', forwarded_from_username='newername', forwarded_message_id=9),
                  post(3, forwarded_from='nguồn ẩn', text=' '), post(4, 88), post(5, 99))
        self.db.conn.execute("UPDATE messages SET record_json='malformed' WHERE message_id='3'")
        self.db.save_payload({'usernames': [{'telegram_id': 88, 'peer_type': 'channel', 'username': '',
                                            'public': True, 'subscribers': 9}]})
        self.db.save_payload({'usernames': [{'telegram_id': 88, 'peer_type': 'channel', 'username': '',
                                            'public': False, 'subscribers': 12}]})
        with self.db.transaction():
            self.db._entity('telegram', 'bad/url', telegram_id=99, title='Known')
        graph = propagation.forward_graph(self.db.conn)
        nodes = {int(n['telegram_id']): n for n in graph['nodes']}
        self.assertEqual((nodes[77]['label'], nodes[77]['username'], nodes[77]['url']),
                         ('Tên mới', 'newername', 'https://t.me/newername'))
        self.assertTrue(nodes[77]['needs_lookup'])
        self.assertFalse(nodes[77]['collected'])
        self.assertEqual(nodes[77]['visibility'], 'public')
        self.assertEqual((nodes[88]['visibility'], nodes[88]['subscribers']), ('private', 12))
        self.assertFalse(nodes[88]['needs_lookup'])
        self.assertEqual(nodes[99]['url'], '')
        self.assertTrue(nodes[10]['collected'])
        self.assertFalse(nodes[10]['needs_lookup'])
        edge = next(e for e in graph['edges'] if e['origin'] == nodes[77]['id'])
        self.assertEqual(edge['origin_post_url'], 'https://t.me/newername/9')
        self.assertEqual(edge['sample_message_id'], 2)
        self.assertEqual(next(e for e in graph['edges'] if e['origin'] == nodes[88]['id'])['origin_post_url'], '')

    def test_graph_resolved_origin_does_not_parse_record(self):
        self.save(post(forwarded_from='Stale', forwarded_from_username='stalename'))
        self.db.save_payload({'usernames': [{'telegram_id': 77, 'peer_type': 'channel',
            'username': 'resolvedname', 'name': 'Resolved', 'public': True, 'subscribers': 123}]})
        original_loads = json.loads
        def loads(value):
            self.assertNotIn('forwarded_from', value or '')
            return original_loads(value)
        with patch.object(propagation.json, 'loads', side_effect=loads):
            node = next(n for n in propagation.forward_graph(self.db.conn)['nodes'] if int(n['telegram_id']) == 77)
        self.assertEqual((node['label'], node['subscribers'], node['needs_lookup']), ('Resolved', 123, False))

    def test_graph_unknown_invalid_username_and_empty_edge(self):
        self.save(post(1, text=' ', forwarded_from='nguồn ẩn', forwarded_from_username='bad/url'),
                  post(2, 88), post(3, 99))
        self.db.conn.execute("UPDATE messages SET record_json='malformed' WHERE message_id='2'")
        self.db.conn.execute("UPDATE messages SET record_json='[]' WHERE message_id='3'")
        graph = propagation.forward_graph(self.db.conn)
        node = next(n for n in graph['nodes'] if int(n['telegram_id']) == 77)
        self.assertEqual((node['label'], node['username'], node['visibility'], node['url'], node['subscribers']),
                         ('channel:77', None, 'unknown', '', None))
        edge = next(e for e in graph['edges'] if e['origin'] == node['id'])
        self.assertIsNone(edge['sample_message_id'])

    def test_thousands_of_forwards_use_constant_queries_and_bounded_parsing(self):
        self.save(*(post(i, 77+i % 50, posted_at='2026-12-01T00:00:00Z',
                         forwarded_from='Nguồn gốc', forwarded_from_username=f'origin{77+i % 50}')
                    for i in range(1, 2001)))
        statements = []
        self.db.conn.set_trace_callback(statements.append)
        loads = json.loads
        parsed_records = []
        def parse(value):
            if value and 'forwarded_from' in value:
                parsed_records.append(value)
            return loads(value)
        try:
            with patch.object(propagation.json, 'loads', side_effect=parse):
                graph = propagation.forward_graph(self.db.conn)
            self.assertEqual(len(statements), 4)
            self.assertEqual(len(parsed_records), 50)
            self.assertEqual(sum(e['count'] for e in graph['edges']), 2000)
            statements.clear()
            self.assertEqual(len(fo.pending(self.db.conn)), 50)
            self.assertEqual(len(statements), 2)
        finally:
            self.db.conn.set_trace_callback(None)

    def test_cli_no_pending_and_invalid_limit_never_connect(self):
        with patch.object(content_search, 'connect', new=AsyncMock()) as connect:
            for args, code in (([], 0), (['--json'], 0), (['--limit', '0'], 1)):
                with redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()):
                    self.assertEqual(spread.main(['origins', '--db', str(self.path), *args]), code)
                if args == []:
                    self.assertIn('Không có nguồn', out.getvalue())
            connect.assert_not_called()

    def test_cli_partial_save_and_exit_error(self):
        self.save(post())
        row = {'username': 'origin77', 'name': 'Nguồn gốc', 'kind': 'channel', 'telegram_id': 77,
               'peer_type': 'channel', 'subscribers': None, 'public': True, 'keywords': ['nguồn gốc chuyển tiếp']}
        result = {'rows': [row], 'checked': 1, 'unavailable': 0, 'remaining': 1,
                  'error': {'code': 'flood_wait', 'seconds': 9}}
        async def run(session, origins):
            self.assertFalse(self.db.conn.in_transaction)
            return result
        with patch.object(spread, '_resolve_origins', side_effect=run), patch.object(spread.asyncio, 'run', side_effect=ready):
            with redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
                self.assertEqual(spread.main(['--db', str(self.path), 'origins', '--json']), 1)
        self.assertEqual(json.loads(out.getvalue())['public'], 1)
        self.assertIn('flood_wait', err.getvalue())
        self.assertEqual(fo.pending(self.db.conn), [])

    @unittest.skipIf(types is None, 'Telethon cần .venv-api')
    def test_cli_resolves_saves_and_disconnects(self):
        self.save(post())
        client = FakeClient([chat()])
        async def connect(session):
            self.assertEqual(session, 'account')
            self.assertFalse(self.db.conn.in_transaction)
            return client
        with patch.object(content_search, 'connect', side_effect=connect), \
                patch.object(content_search, 'disconnect', new=AsyncMock()) as disconnect, \
                patch.object(spread.asyncio, 'run', side_effect=ready), redirect_stdout(io.StringIO()) as out:
            self.assertEqual(spread.main(['origins', '--db', str(self.path), '--session', 'account', '--json']), 0)
        disconnect.assert_awaited_once_with(client)
        self.assertEqual(json.loads(out.getvalue())['rows'][0]['subscribers'], 1234)
        self.assertEqual(fo.pending(self.db.conn), [])
        run = self.db.conn.execute('SELECT tool,source,namespace FROM runs ORDER BY id DESC LIMIT 1').fetchone()
        self.assertEqual(tuple(run), ('forward_origins', 'forward-origins', 'telegram'))

    def test_cli_connection_error_and_unavailable_do_not_save(self):
        self.save(post())
        before = self.db.conn.execute('SELECT COUNT(*) FROM runs').fetchone()[0]
        with patch.object(content_search, 'connect', new=AsyncMock(side_effect=RuntimeError('session_unauthorized'))), \
                patch.object(spread.asyncio, 'run', side_effect=ready), \
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as err:
            self.assertEqual(spread.main(['origins', '--db', str(self.path)]), 1)
        self.assertIn('session_unauthorized', err.getvalue())
        result = {'rows': [], 'checked': 1, 'unavailable': 1, 'remaining': 0, 'error': None}
        with patch.object(spread, '_resolve_origins', new=AsyncMock(return_value=result)), \
                patch.object(spread.asyncio, 'run', side_effect=ready), redirect_stdout(io.StringIO()) as out:
            self.assertEqual(spread.main(['origins', '--db', str(self.path)]), 0)
        self.assertIn('không đọc được: 1', out.getvalue())
        self.assertEqual(self.db.conn.execute('SELECT COUNT(*) FROM runs').fetchone()[0], before)
        self.assertEqual(len(fo.pending(self.db.conn)), 1)

    def app(self):
        root = Path(self.temp.name)
        patcher = patch.multiple(ds, DATA_DIR=root, JSON_DIR=root/'json', MEDIA_DIR=root/'media', SESSIONS_DIR=root/'sessions')
        patcher.start()
        self.addCleanup(patcher.stop)
        app = ds.DashboardApp(self.path)
        self.addCleanup(app.close)
        return app

    def test_job_argv_bad_params_and_duplicate(self):
        app = self.app()
        with patch.object(app, '_session', return_value='account'):
            argv, params, db = app.build_job('forward_origins', None, {}, 'a'*32)
            self.assertEqual(argv, [str(ROOT/'.venv-api/bin/python'), str(ROOT/'main.py'),
                'spread', '--db', str(self.path), 'origins', '--session', 'account', '--limit', '50'])
            self.assertEqual(params, {'session': 'account', 'limit': 50})
            for bad in ({'limit': True}, {'limit': 0}, {'limit': 201}, {'limit': '50'}, {'join': True}, {'backend': 'api'}):
                with self.assertRaises(DashboardError):
                    app.build_job('forward_origins', None, bad, 'b'*32)
            with patch('threading.Thread.start'):
                job = app.submit({'kind': 'forward_origins', 'params': {}})
                self.assertEqual(job['kind'], 'forward_origins')
                with self.assertRaises(DashboardError) as exc:
                    app.submit({'kind': 'forward_origins', 'params': {}})
                self.assertEqual(exc.exception.code, 'job_active')
                app._workers = {key: [] for key in app._workers}
        self.assertEqual(minimum_role('POST', '/api/jobs'), 'admin')

    def test_search_results_hide_private_in_list_and_count(self):
        rid = self.db.save_payload({'usernames': [{'username': 'publicone', 'public': True},
            {'username': '', 'telegram_id': 77, 'peer_type': 'channel', 'public': False},
            {'username': 'legacyone'}, {'username': 'malformed'}]})
        self.db.conn.execute("UPDATE search_results SET result_json='malformed' WHERE entity_id="
                             "(SELECT id FROM entities WHERE username='malformed')")
        app = self.app()
        for exclude in (True, False):
            result = app.search_results(self.db.conn, run_id=rid, exclude_collected=exclude)
            self.assertEqual(result['total'], 3)
            self.assertEqual({r['username'] for r in result['items']}, {'publicone', 'legacyone', 'malformed'})


@unittest.skipIf(types is None, 'Telethon cần .venv-api')
class ResolveTests(unittest.TestCase):
    def test_public_private_and_subscriber_failure(self):
        client = FakeClient([chat(), chat(88, '', cls='ChatForbidden'), chat(99, 'public99')], full=ValueError())
        result = ready(fo.resolve(client, [origin(), origin(88, peer_type='chat'), origin(99)]))
        self.assertEqual((result['checked'], result['unavailable'], result['remaining'], result['error']), (3, 0, 0, None))
        self.assertEqual([r['public'] for r in result['rows']], [True, False, True])
        self.assertEqual(result['rows'][1]['kind'], 'group')
        self.assertTrue(all(r['subscribers'] is None for r in result['rows']))
        self.assertEqual(len(client.requests), 2)
        client = FakeClient([chat()])
        result = ready(fo.resolve(client, [origin()]))
        self.assertEqual(result['rows'][0]['subscribers'], 1234)
        self.assertEqual(result['rows'][0]['keywords'], ['nguồn gốc chuyển tiếp'])
        self.assertEqual(client.flood_sleep_threshold, 30)

    def test_mismatch_user_and_unavailable_are_not_private_rows(self):
        client = FakeClient([chat(999), chat(77, cls='User'), None, chat(77, cls='Chat')])
        result = ready(fo.resolve(client, [origin(), origin(), origin(), origin()]))
        self.assertEqual(result['unavailable'], 4)
        self.assertEqual(result['rows'], [])
        self.assertIsNone(result['error'])
        self.assertEqual(client.requests, [])

    def test_candidate_missing_error_then_success(self):
        candidates = [dict(origin()['candidates'][0], message_id=i) for i in (3, 2, 1)]
        client = FakeClient([None, ValueError('missing'), chat()])
        result = ready(fo.resolve(client, [origin(candidates=candidates)]))
        self.assertEqual([r[1] for r in client.reads], [3, 2, 1])
        self.assertEqual(len(result['rows']), 1)
        self.assertEqual(result['unavailable'], 0)
        self.assertTrue(all(isinstance(p, types.PeerChannel) for p in client.peers))

    def test_username_fallback_only_for_unresolvable_id_and_verified(self):
        for peer, accepted in ((types.InputPeerChannel(10, 123), True),
                               (types.InputPeerChannel(999, 123), False),
                               (types.InputPeerUser(10, 123), False)):
            client = FakeClient([chat()])
            client.id_error, client.alias_peer = ValueError('no access hash'), peer
            result = ready(fo.resolve(client, [origin()]))
            self.assertEqual(len(result['rows']), int(accepted))
            self.assertEqual(len(client.reads), int(accepted))
            self.assertEqual(client.peers[1], 'destination')
        client = FakeClient([None])
        ready(fo.resolve(client, [origin()]))
        self.assertEqual(len(client.peers), 1)

    def test_basic_chat_source_and_origin(self):
        source = dict(origin()['candidates'][0], peer_type='chat')
        value = chat(77, '', cls='Chat')
        value.broadcast = False
        client = FakeClient([value])
        result = ready(fo.resolve(client, [origin(peer_type='chat', candidates=[source])]))
        self.assertIsInstance(client.peers[0], types.PeerChat)
        self.assertEqual(result['rows'][0]['kind'], 'group')
        self.assertFalse(result['rows'][0]['public'])

    def test_flood_stops_immediately_and_keeps_rows(self):
        flood = type('FloodWaitError', (Exception,), {'seconds': 9})()
        client = FakeClient([chat(), flood, chat(99)])
        result = ready(fo.resolve(client, [origin(), origin(88), origin(99)]))
        self.assertEqual(len(client.reads), 2)
        self.assertEqual(len(result['rows']), 1)
        self.assertEqual(result['error'], {'code': 'flood_wait', 'seconds': 9})
        self.assertEqual((result['checked'], result['unavailable'], result['remaining']), (1, 0, 2))
        client = FakeClient([chat()], full=flood)
        result = ready(fo.resolve(client, [origin(), origin(88)]))
        self.assertEqual(len(result['rows']), 1)
        self.assertEqual(len(client.reads), 1)
        client = FakeClient([])
        client.id_error = flood
        result = ready(fo.resolve(client, [origin()]))
        self.assertEqual(len(client.peers), 1)
        self.assertEqual(result['unavailable'], 0)


if __name__ == '__main__':
    unittest.main()
