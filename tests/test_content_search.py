"""Offline content search contracts. Fake Telegram clients never open sockets."""
from datetime import datetime, timedelta, timezone
from email.message import Message as Headers
import io
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from telegram_demo import content_search as cs, propagation, dashboard_service as ds
from telegram_demo.cli import spread
from telegram_demo.storage import Database, SCHEMA_VERSION
from telegram_demo.dashboard_core.common import DashboardError
from telegram_demo.dashboard_core.http import minimum_role

try:
    from telethon import types, functions, errors
except ImportError:
    types = None

TEXT = ('Thông báo chương trình nghiên cứu khoa học cộng đồng về môi trường biển '
        'với hoạt động bảo tồn sinh vật và tài nguyên thiên nhiên tại địa phương. ' * 3)
NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)


def post(source=10, mid=1, text=TEXT, **kw):
    return {'channel': f'source{source}', 'chat_id': source, 'peer_type': 'channel',
            'entity_kind': 'channel', 'message_id': mid, 'text': text,
            'posted_at': NOW.isoformat(), 'author': 'An Nguyễn', **kw}


def origin():
    return {'id': 1, 'text': TEXT, 'message_id': 1, 'peer_type': 'channel',
            'telegram_id': 10, 'username': 'source10', 'author': 'An Nguyễn'}


def chat(tid=20, username='copy', broadcast=True, basic=False):
    cls = type('Chat' if basic else 'Channel', (), {})
    return _object(cls, id=tid, username=username, title='Copy source', broadcast=broadcast)


def _object(cls, **kwargs):
    obj = cls()
    obj.__dict__.update(kwargs)
    return obj


def message(mid=2, tid=20, text=TEXT, user=715139, **kw):
    return NS(id=mid, peer_id=types.PeerChannel(tid), message=text, from_id=types.PeerUser(user) if user else None,
              sender=NS(first_name='An', last_name='Nguyễn', id=user), date=NOW, media=None, **kw)


def page(messages=(), chats=None, next_rate=None):
    return NS(messages=list(messages), users=[], chats=chats if chats is not None else [chat()], next_rate=next_rate)


class FakeClient:
    def __init__(self, joined=(), public=(), quota=None, origin_user=715139):
        self.joined, self.public = list(joined), list(public)
        self.quota = quota or NS(remains=5, total_daily=10, stars_amount=25, query_is_free=False, wait_till=None)
        self.calls = []
        self.get_messages = AsyncMock(return_value=NS(from_id=types.PeerUser(origin_user) if origin_user else None))
        self.get_input_entity = AsyncMock(return_value=types.InputPeerChannel(20, 123))
        self.disconnect = AsyncMock()
    async def __call__(self, request):
        self.calls.append(request)
        if isinstance(request, functions.messages.SearchGlobalRequest):
            response = self.joined.pop(0) if self.joined else page()
        elif isinstance(request, functions.channels.CheckSearchPostsFloodRequest):
            response = self.quota
        elif isinstance(request, functions.channels.SearchPostsRequest):
            # An unset optional TL field serializes no Stars authorization.
            assert request.allow_paid_stars is None
            response = self.public.pop(0) if self.public else page()
        else:
            raise AssertionError(f'Forbidden request: {type(request).__name__}')
        if isinstance(response, BaseException):
            raise response
        return response


class PureTests(unittest.TestCase):
    def test_original_accents_stopwords_identifiers_and_hashtags(self):
        text = 'Tôi và bạn nghiên cứu sinh vật thiên nhiên biển https://example.com @person #BaoTon 123 😄'
        queries = cs.derive_queries(text)
        self.assertEqual(queries, ['nghiên cứu sinh vật thiên nhiên'])
        self.assertEqual(queries.hashtags, ['baoton'])
        for token in ('tôi', 'và', 'bạn', 'https', 'person', '123', 'baoton'):
            self.assertNotIn(token, ' '.join(queries))
        self.assertIn('nghiên', queries[0])
    def test_windows_nonoverlapping_distinctive_and_lengths(self):
        words = 'trúc nghiên trầm thiên nhiên biển vườn đồi rừng cánh đồng núi'.split()
        queries = cs.derive_queries(' '.join(words))
        self.assertEqual(len(queries), 2)
        self.assertTrue(all(4 <= len(q.split()) <= 6 and len(q) <= 120 for q in queries))
        self.assertFalse(set(queries[0].split()) & set(queries[1].split()))
        for q in queries:
            self.assertIn(q, ' '.join(words))
        self.assertTrue(all(len(q) <= 120 for q in cs.derive_queries(('a' * 35 + ' ') * 20)))
    def test_short_and_empty(self):
        self.assertEqual(cs.derive_queries('và nghiên cứu'), ['nghiên cứu'])
        for text in ('', 'và tôi là bạn 123 @someone #hash https://example.com 😄'):
            with self.assertRaisesRegex(ValueError, 'Tin quá ngắn để tìm'):
                cs.derive_queries(text)
    def test_similarity_tiers_and_short_containment(self):
        self.assertEqual(cs.similarity(TEXT, TEXT.upper())['kind'], 'exact')
        self.assertEqual(cs.similarity(TEXT, TEXT + ' khác')['kind'], 'near')
        self.assertEqual(cs.similarity('a b c d e f g h i j', 'a b c d e f g')['kind'], 'partial')
        self.assertIsNone(cs.similarity(TEXT, 'unrelated weather somewhere else')['kind'])
        self.assertEqual(cs.similarity('biển xanh', 'ngắm biển xanh buổi sáng')['containment'], 1)
        self.assertEqual(cs.similarity('', '')['kind'], None)
    def test_quota_unix_reset_timestamp_is_utc(self):
        value = cs.quota_record(NS(remains=0, total_daily=3, stars_amount=10, query_is_free=False, wait_till=int(NOW.timestamp())))
        self.assertEqual(value['wait_till'], NOW.isoformat())
    def test_validation(self):
        for kw in ({'scopes': []}, {'limit': 0}, {'limit': 201}, {'query': 'x'*201}, {'since': 'bad'},
                   {'since': '2026-12-03', 'until': '2026-12-01'}):
            params = {'scopes': {'joined'}, 'limit': 50, **kw}
            with self.assertRaises(ValueError):
                cs.search_options(TEXT, **params)
        self.assertEqual(cs.search_options('', {'joined'}, 50, 'override')[0], ['override'])


@unittest.skipIf(types is None, 'Telethon cần .venv-api')
class TelegramTests(unittest.IsolatedAsyncioTestCase):
    async def test_pagination_raw_cap_and_origin_dm_empty_service_skips(self):
        dm = message(3); dm.peer_id = types.PeerUser(999)
        empty = types.MessageEmpty(4, peer_id=types.PeerChannel(20))
        service = types.MessageService(5, types.PeerChannel(20), NOW, types.MessageActionEmpty())
        first = page([message(1, tid=10), dm, empty, service, message(6)], [chat(10), chat()], 77)
        second = page([message(7), message(8)], next_rate=78)
        client = FakeClient(joined=[first, second])
        result = await cs.run_search(client, origin(), scopes={'joined'}, limit=7)
        self.assertEqual(result['status'], 'done')
        self.assertEqual([h['message_id'] for h in result['hits']], [6, 7, 8])
        self.assertEqual(result['stats']['raw']['joined'], 7)
        requests = client.calls
        self.assertEqual(len(requests), 2)
        self.assertEqual(requests[0].limit, 7)
        self.assertEqual((requests[1].offset_rate, requests[1].offset_id, requests[1].limit), (77, 6, 2))
        self.assertEqual(client.get_messages.await_count, 1)
        self.assertEqual(client.get_messages.await_args.args[0], types.PeerChannel(10))
        self.assertTrue(all(h['same_sender'] and h['same_sender_basis'] == 'telegram_id' for h in result['hits']))
        self.assertNotIn('715139', json.dumps(result))
        self.assertNotIn('_msg_ref', json.dumps(result))
    async def test_dedupe_scopes_finish_init_record_and_analysis(self):
        msg = message(); msg._finish_init = Mock()
        client = FakeClient(joined=[page([msg])], public=[page([msg])])
        result = await cs.run_search(client, origin())
        self.assertEqual(len(result['hits']), 1)
        hit = result['hits'][0]
        self.assertEqual(hit['scopes'], ['joined', 'public'])
        self.assertEqual(hit['url'], 'https://t.me/copy/2')
        self.assertIn('analysis', hit['record'])
        msg._finish_init.assert_called_once()
        self.assertIsInstance(client.calls[-2], functions.channels.CheckSearchPostsFloodRequest)
    async def test_real_tl_entity_map_initializes_sender_and_forward_without_persisting_user_ids(self):
        user = types.User(715139, first_name='An', last_name='Nguyễn', access_hash=5)
        entity = types.Channel(20, 'Copy', types.ChatPhotoEmpty(), NOW, access_hash=1, username='copy', broadcast=True)
        msg = types.Message(2, types.PeerChannel(20), date=NOW, message=TEXT,
                            from_id=types.PeerUser(715139),
                            fwd_from=types.MessageFwdHeader(NOW, from_id=types.PeerUser(864197), from_name='Hidden source'))
        response = page([msg], [entity]); response.users = [user]
        client = FakeClient(joined=[response])
        client._self_id = 555
        client._mb_entity_cache = NS(get=lambda _: None)
        result = await cs.run_search(client, origin(), scopes={'joined'})
        self.assertEqual(result['status'], 'done')
        hit = result['hits'][0]
        self.assertTrue(hit['is_forward'])
        self.assertEqual(hit['record']['author'], 'An Nguyễn')
        self.assertTrue(hit['same_sender'])
        self.assertNotIn('864197', json.dumps(result))
        self.assertNotIn('715139', json.dumps(result))

    async def test_secondary_only_below_three_verified(self):
        text = 'bảo tồn sinh vật thiên nhiên biển nghiên cứu tài nguyên môi trường xanh'
        queries = cs.derive_queries(text)
        self.assertEqual(len(queries), 2)
        client = FakeClient(joined=[page(), page()])
        await cs.run_search(client, {**origin(), 'text': text}, scopes={'joined'})
        self.assertEqual([r.q for r in client.calls], queries)
        client = FakeClient(joined=[page([message(2, text=text), message(3, text=text), message(4, text=text)])])
        await cs.run_search(client, {**origin(), 'text': text}, scopes={'joined'})
        self.assertEqual(len(client.calls), 1)
    async def test_quota_exhausted_makes_no_posts_even_hashtags(self):
        client = FakeClient(quota=NS(remains=0, total_daily=10, stars_amount=25, query_is_free=False, wait_till=NOW))
        result = await cs.run_search(client, {**origin(), 'text': TEXT+' #nature'}, scopes={'public'})
        self.assertEqual(result['status'], 'error')
        self.assertEqual(result['error_code'], 'public_quota_exhausted')
        self.assertEqual(result['public_quota']['wait_till'], NOW.isoformat())
        self.assertEqual(len(client.calls), 1)
    async def test_free_query_at_zero_and_free_hashtag_mode(self):
        client = FakeClient(quota=NS(remains=0, total_daily=10, stars_amount=25, query_is_free=True, wait_till=None))
        result = await cs.run_search(client, {**origin(), 'text': TEXT+' #nature #baoton #third'}, scopes={'public'})
        requests = [r for r in client.calls if isinstance(r, functions.channels.SearchPostsRequest)]
        self.assertEqual(len(requests), 3)
        self.assertTrue(requests[0].query)
        self.assertEqual([r.hashtag for r in requests[1:]], ['nature', 'baoton'])
        self.assertTrue(all(r.allow_paid_stars is None for r in requests))
        self.assertEqual(result['status'], 'done')
    async def test_public_one_page_cap_and_scope_raw_limit(self):
        client = FakeClient(public=[page([message(i) for i in range(2, 7)], next_rate=99)])
        result = await cs.run_search(client, origin(), scopes={'public'}, limit=200)
        posts = [r for r in client.calls if isinstance(r, functions.channels.SearchPostsRequest)]
        self.assertEqual(len(posts), 1)
        self.assertEqual(posts[0].limit, 100)
        self.assertEqual(result['stats']['raw']['public'], 5)
    async def test_flood_scope_aborts_other_scope_still_runs(self):
        flood = errors.FloodWaitError(request=None, capture=90)
        client = FakeClient(joined=[flood], public=[page([message()])])
        result = await cs.run_search(client, origin())
        self.assertEqual(result['status'], 'partial')
        self.assertEqual(result['stats']['errors']['joined'], {'code': 'flood_wait', 'seconds': 90})
        self.assertEqual(result['hits'][0]['scopes'], ['public'])
    async def test_other_failure_keeps_hits_and_scope(self):
        client = FakeClient(joined=[page([message()], next_rate=1), ValueError('private error')], public=[page()])
        result = await cs.run_search(client, origin())
        self.assertEqual(result['status'], 'partial')
        self.assertEqual(len(result['hits']), 1)
        self.assertNotIn('private error', json.dumps(result))
    async def test_same_sender_display_unknown_different_and_channel_posts(self):
        client = FakeClient(joined=[page([message(2), message(3, user=None), message(4, user=23)])], origin_user=None)
        result = await cs.run_search(client, origin(), scopes={'joined'})
        self.assertEqual(result['hits'][0]['same_sender_basis'], 'display_name')
        self.assertIsNone(result['hits'][1]['same_sender'])
        client = FakeClient(joined=[page([message(user=22)])])
        self.assertFalse((await cs.run_search(client, origin(), scopes={'joined'}))['hits'][0]['same_sender'])
        client = FakeClient(joined=[page([message()])])
        client.get_messages.side_effect = ValueError('not accessible')
        self.assertEqual((await cs.run_search(client, origin(), scopes={'joined'}))['hits'][0]['same_sender_basis'], 'display_name')
    async def test_private_channel_basic_chat_urls_and_utc_window(self):
        basic = message(3, tid=30); basic.peer_id = types.PeerChat(30)
        excluded = message(4); excluded.date = NOW-timedelta(days=3)
        client = FakeClient(joined=[page([message(), basic, excluded], [chat(username=''), chat(30, username='', basic=True)])])
        result = await cs.run_search(client, origin(), scopes={'joined'}, since='2026-11-30T00:00:00Z', until='2026-12-02T00:00:00Z')
        self.assertEqual([h['url'] for h in result['hits']], ['https://t.me/c/20/2', ''])
        self.assertEqual(client.calls[0].min_date, datetime(2026, 11, 30, tzinfo=timezone.utc))
    async def test_legacy_username_resolves_group_only_never_fetches_dm(self):
        client = FakeClient(joined=[page([message()])])
        client.get_input_entity.return_value = types.InputPeerUser(864197, 1)
        result = await cs.run_search(client, {**origin(), 'telegram_id': None}, scopes={'joined'})
        client.get_messages.assert_not_called()
        self.assertTrue(result['hits'][0]['same_sender'])
        self.assertEqual(result['hits'][0]['same_sender_basis'], 'display_name')
        self.assertNotIn('864197', json.dumps(result))

    async def test_connect_never_login_and_flood_config(self):
        from telegram_demo.cli import demo_telegram_api as api
        client = NS(connect=AsyncMock(), is_user_authorized=AsyncMock(return_value=False), disconnect=AsyncMock())
        with patch.object(api, 'load_credentials', return_value=(123, 'hash')), patch.object(api, 'session_path', return_value='/tmp/fake'), patch('pathlib.Path.is_file', return_value=True), patch.object(api, 'TelegramClient', return_value=client) as constructor:
            with self.assertRaisesRegex(RuntimeError, 'session_unauthorized'):
                await cs.connect('test')
            self.assertEqual(constructor.call_args.kwargs['flood_sleep_threshold'], 30)
            client.disconnect.assert_awaited_once()


class SearchStorageFixture:
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)/'test.sqlite3'
        self.db = Database(self.path)
        self.addCleanup(lambda: self.db.close())
        self.db.save_payload({'posts': [post()]})
    def hit(self, similarity='exact', snippet=TEXT[:280]):
        return {'scopes': ['joined'], 'peer_type': 'channel', 'telegram_id': 20, 'username': 'source20', 'title': 'Copy',
                'is_broadcast': True, 'message_id': 2, 'posted_at': NOW.isoformat(), 'url': 'https://t.me/source20/2',
                'similarity': similarity, 'hamming': 0, 'containment': 1., 'same_sender': True,
                'same_sender_basis': 'telegram_id', 'is_forward': False, 'snippet': snippet, 'record': post(20, 2)}
    def finish(self, hits=None, save=False):
        sid = cs.start_search(self.db, cs.load_origin(self.db.conn, 1), {'joined'}, 50)
        cs.finish_search(self.db, sid, {'hits': hits if hits is not None else [self.hit()], 'status': 'done', 'stats': {}, 'finished_at': NOW.isoformat()}, save)
        return sid


class StorageTests(SearchStorageFixture, unittest.TestCase):
    def test_migrate_v11_idempotence_older_ro_unsupported(self):
        self.db.conn.executescript('DROP TABLE content_search_hits; DROP TABLE content_searches; PRAGMA user_version=11;')
        self.assertEqual(cs.searches(self.db.conn), {'supported': False})
        before = [tuple(r) for r in self.db.conn.execute('SELECT * FROM messages')]
        self.db.close()
        for _ in range(2):
            self.db = Database(self.path)
            self.assertEqual(self.db.conn.execute('PRAGMA user_version').fetchone()[0], SCHEMA_VERSION)
            self.assertTrue(cs.supported(self.db.conn))
            self.assertEqual([tuple(r) for r in self.db.conn.execute('SELECT * FROM messages')], before)
            self.db.close()
    def test_saved_upsert_clusters_and_partial_never_saved(self):
        sid = self.finish([self.hit(), {**self.hit('partial'), 'message_id': 3, 'record': post(30, 3)}], True)
        detail = cs.searches(self.db.conn, search_id=sid)
        self.assertEqual(self.db.conn.execute('SELECT COUNT(*) FROM messages').fetchone()[0], 2)
        self.assertTrue(detail['hits'][0]['saved'])
        self.assertFalse(detail['hits'][1]['saved'])
        self.assertEqual(detail['search']['stats']['new_places'], 1)
        self.assertEqual(detail['search']['stats']['saved'], 1)
        self.assertEqual(propagation.similar_clusters(self.db.conn, '2026-12-01', '2026-12-02')['clusters'][0]['source_count'], 2)
        self.finish(save=True)
        self.assertEqual(self.db.conn.execute('SELECT COUNT(*) FROM messages').fetchone()[0], 2)
        self.assertEqual(self.db.conn.execute("SELECT source FROM runs WHERE tool='content_search' LIMIT 1").fetchone()[0], 'tìm lan truyền tin #1')
    def test_search_saved_copies_keep_place_new_until_normal_collection(self):
        sid = self.finish(save=True)
        hit = cs.searches(self.db.conn, search_id=sid)['hits'][0]
        self.assertTrue(hit['saved'])
        self.assertFalse(hit['collected_source'])
        again = self.finish(save=True)
        self.assertEqual(cs.searches(self.db.conn, search_id=again)['search']['stats']['new_places'], 1)
        self.db.save_payload({'posts': [post(20, 7)]})
        self.assertTrue(cs.searches(self.db.conn, search_id=sid)['hits'][0]['collected_source'])
    def test_live_collected_and_late_entity_and_saved_link(self):
        sid = self.finish()
        self.assertFalse(cs.searches(self.db.conn, search_id=sid)['hits'][0]['collected_source'])
        self.db.save_payload({'posts': [post(20, 2)]})
        hit = cs.searches(self.db.conn, search_id=sid)['hits'][0]
        self.assertTrue(hit['collected_source'])
        self.assertTrue(hit['saved'])
        self.db.delete_message(hit['saved_message_row_id'])
        self.assertEqual(self.db.conn.execute('SELECT COUNT(*) FROM content_search_hits').fetchone()[0], 0)
    def test_stale_running_and_fresh_running(self):
        sid = cs.start_search(self.db, cs.load_origin(self.db.conn, 1), {'joined'}, 50)
        self.db.conn.execute('UPDATE content_searches SET created_at=? WHERE id=?', ((datetime.now(timezone.utc)-timedelta(hours=3)).isoformat(), sid))
        fresh = cs.start_search(self.db, cs.load_origin(self.db.conn, 1), {'joined'}, 50)
        cs.start_search(self.db, cs.load_origin(self.db.conn, 1), {'joined'}, 50)
        self.assertEqual(tuple(self.db.conn.execute('SELECT status,error_code FROM content_searches WHERE id=?', (sid,)).fetchone()), ('error', 'interrupted'))
        self.assertEqual(self.db.conn.execute('SELECT status FROM content_searches WHERE id=?', (fresh,)).fetchone()[0], 'running')
    def test_cascade_origin_saved_and_run_fk(self):
        sid = self.finish(save=True)
        run = self.db.conn.execute('SELECT saved_run_id FROM content_searches').fetchone()[0]
        with self.db.conn:
            self.db.conn.execute('DELETE FROM runs WHERE id=?', (run,))
        self.assertIsNone(self.db.conn.execute('SELECT saved_run_id FROM content_searches').fetchone()[0])
        self.db.delete_message(1)
        for table in ('content_searches', 'content_search_hits'):
            self.assertEqual(self.db.conn.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0], 0)
    def test_direct_foreign_key_cascades_saved_message_and_hit_entity(self):
        sid = self.finish(save=True)
        hit = cs.searches(self.db.conn, search_id=sid)['hits'][0]
        with self.db.conn:
            self.db.conn.execute('DELETE FROM messages WHERE id=?', (hit['saved_message_row_id'],))
        self.assertEqual(self.db.conn.execute('SELECT COUNT(*) FROM content_search_hits').fetchone()[0], 0)
        self.assertEqual(self.db.conn.execute('SELECT COUNT(*) FROM content_searches').fetchone()[0], 1)
        self.finish(save=False)
        with self.db.conn:
            self.db.conn.execute('DELETE FROM entities WHERE id=?', (hit['entity_id'],))
        self.assertEqual(self.db.conn.execute('SELECT COUNT(*) FROM content_search_hits').fetchone()[0], 0)

    def test_secure_delete_origin_source_and_retention_raw_bytes(self):
        for action in ('origin', 'source', 'retention'):
            with self.subTest(action=action):
                marker = 'CONTENTSEARCHPRIVATEERASETOKEN'+action.upper()
                query_marker = 'QUERYPRIVATEERASETOKEN'+action.upper()
                self.db.close()
                self.path = Path(self.temp.name)/f'{action}.sqlite3'
                self.db = Database(self.path)
                self.db.save_payload({'posts': [post()]})
                self.db.save_payload({'posts': [post(20, 99, text='unrelated retained source text')]})
                sid = self.finish([self.hit(snippet=marker)])
                with self.db.conn:
                    self.db.conn.execute('UPDATE content_searches SET queries_json=? WHERE id=?', (json.dumps([query_marker]), sid))
                self.db.conn.execute('PRAGMA wal_checkpoint(TRUNCATE)')
                self.assertIn(marker.encode(), self.path.read_bytes())
                if action == 'origin':
                    self.db.delete_message(1)
                elif action == 'source':
                    eid = self.db.conn.execute("SELECT id FROM entities WHERE telegram_id='20'").fetchone()[0]
                    self.db.delete_source(eid)
                else:
                    self.db.purge_messages_before('2026-12-02T00:00:00Z')
                for path in Path(self.temp.name).glob(action+'.sqlite3*'):
                    for token in (marker, query_marker):
                        self.assertNotIn(token.encode(), path.read_bytes(), str(path))


@unittest.skipIf(types is None, 'Telethon cần .venv-api')
class CLITests(SearchStorageFixture, unittest.TestCase):
    def run_cli(self, *args, client=None):
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.object(cs, 'connect', new=AsyncMock(return_value=client or FakeClient())), patch('sys.stdout', stdout), patch('sys.stderr', stderr):
            code = spread.main(['--db', str(self.path), *args])
        return code, stdout.getvalue(), stderr.getvalue()
    def test_search_table_exit_and_no_save(self):
        code, out, _ = self.run_cli('search', '--message', '1', '--scope', 'joined', '--no-save', client=FakeClient(joined=[page([message()])]))
        self.assertEqual(code, 0)
        for text in ('Mức khớp', 'Nguồn', 'Cùng người gửi', '1 nơi mới', '0 tin đã lưu'):
            self.assertIn(text, out)
        self.assertEqual(self.db.conn.execute('SELECT COUNT(*) FROM messages').fetchone()[0], 1)
    def test_partial_json_and_default_save(self):
        client = FakeClient(joined=[page([message()])], quota=NS(remains=0, total_daily=5, query_is_free=False, wait_till=None, stars_amount=10))
        code, out, _ = self.run_cli('search', '--message', '1', '--json', client=client)
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)['search']['status'], 'partial')
        self.assertEqual(self.db.conn.execute('SELECT COUNT(*) FROM messages').fetchone()[0], 2)
    def test_quota_never_posts(self):
        client = FakeClient()
        code, out, _ = self.run_cli('quota', client=client)
        self.assertEqual(code, 0)
        self.assertIn('5/10', out)
        self.assertIn('không trả Stars', out)
        self.assertEqual(len(client.calls), 1)
        self.assertIsNone(client.calls[0].query)
    def test_connection_error_recorded_and_invalid_input_no_connect(self):
        with patch.object(cs, 'connect', new=AsyncMock(side_effect=RuntimeError('session_unauthorized'))), patch('sys.stdout', io.StringIO()):
            self.assertEqual(spread.main(['--db', str(self.path), 'search', '--message', '1']), 1)
        self.assertEqual(self.db.conn.execute('SELECT error_code FROM content_searches').fetchone()[0], 'session_unauthorized')
        with patch.object(cs, 'connect', new=AsyncMock()) as connect, patch('sys.stderr', io.StringIO()):
            self.assertEqual(spread.main(['--db', str(self.path), 'search', '--message', '1', '--limit', '0']), 1)
            connect.assert_not_called()


class DashboardTests(SearchStorageFixture, unittest.TestCase):
    def app(self):
        root = Path(self.temp.name)
        patcher = patch.multiple(ds, DATA_DIR=root, JSON_DIR=root/'json', MEDIA_DIR=root/'media', SESSIONS_DIR=root/'sessions')
        patcher.start(); self.addCleanup(patcher.stop)
        app = ds.DashboardApp(self.path)
        self.addCleanup(app.close)
        return app
    def test_job_argv_validation_consent_and_duplicate(self):
        app = self.app()
        params = {'message_id': 1, 'scopes': ['joined'], 'save': False, 'limit': 200, 'query': 'nghiên cứu'}
        with patch.object(app, '_session', return_value='account'):
            argv, p, db = app.build_job('content_search', None, params, 'a'*32)
            self.assertEqual(argv[0], str(ROOT/'.venv-api/bin/python'))
            self.assertEqual(argv[2:7], ['spread', '--db', str(self.path), 'search', '--message'])
            self.assertIn('--no-save', argv)
            self.assertEqual(argv[argv.index('--session')+1], 'account')
            for extra in ({'scopes': ['public']}, {'scopes': ['public'], 'public_consent': False}):
                with self.assertRaises(DashboardError) as exc:
                    app.build_job('content_search', None, {**params, **extra}, 'b'*32)
                self.assertEqual((exc.exception.code, exc.exception.status), ('consent_required', 409))
            app.build_job('content_search', None, {**params, 'scopes': ['public'], 'public_consent': True}, 'b'*32)
            for extra in ({'scopes': []}, {'scopes': ['users']}, {'limit': True}, {'save': 1}, {'query': 'x'*201}, {'message_id': 0}, {'allow_paid_stars': 1}):
                with self.assertRaises(DashboardError):
                    app.build_job('content_search', None, {**params, **extra}, 'b'*32)
            with patch('threading.Thread.start'):
                app.submit({'kind': 'content_search', 'params': params})
                with self.assertRaises(DashboardError) as exc:
                    app.submit({'kind': 'content_search', 'params': params})
                self.assertEqual(exc.exception.code, 'job_active')
                app._workers = {key: [] for key in app._workers}
        self.assertEqual(minimum_role('POST', '/api/jobs'), 'admin')
    def test_viewer_api_new_old_and_validation(self):
        sid = self.finish()
        app = self.app()
        with patch.object(ds, 'lan_addresses', return_value=set()), patch.object(ds.ThreadingHTTPServer, '__init__', autospec=True, return_value=None) as init:
            server = app.create_server(0)
        server.server_port = 8765
        Handler = init.call_args.args[2]
        def request(route):
            handler = Handler.__new__(Handler)
            handler.command, handler.path, handler.server = 'GET', route, server
            handler.client_address, handler.connection = ('127.0.0.1', 1234), Mock()
            handler.headers = Headers(); handler.headers['Host'] = '127.0.0.1:8765'
            handler.rfile, handler.wfile = io.BytesIO(), io.BytesIO()
            handler.send_response, handler.send_header, handler.end_headers = Mock(), Mock(), Mock()
            handler.do_GET()
            return handler.send_response.call_args.args[0], json.loads(handler.wfile.getvalue())
        for route in ('/api/spread/searches', f'/api/spread/searches/{sid}'):
            self.assertEqual(minimum_role('GET', route), 'viewer')
            self.assertEqual(minimum_role('HEAD', route), 'viewer')
            status, data = request(route)
            self.assertEqual(status, 200)
            self.assertTrue(data['supported'])
        self.assertFalse(data['hits'][0]['collected_source'])
        self.assertFalse(data['hits'][0]['saved'])
        for query in ('limit=0', 'limit=x', 'message_id=0', 'unknown=1'):
            self.assertEqual(request('/api/spread/searches?'+query)[0], 400)
        self.assertEqual(request('/api/spread/searches/999')[0], 404)
        self.db.conn.executescript('DROP TABLE content_search_hits; DROP TABLE content_searches; PRAGMA user_version=11;')
        for route in ('/api/spread/searches', '/api/spread/searches/1'):
            self.assertEqual(request(route)[1], {'supported': False})
        self.assertEqual(self.db.conn.execute('PRAGMA user_version').fetchone()[0], 11)


class FloodUnwrapTests(unittest.TestCase):
    def test_short_flood_after_retries_is_reported_as_flood_wait(self):
        from telegram_demo import content_search

        class FloodWaitError(Exception):
            seconds = 12
        try:
            try:
                raise FloodWaitError()
            except FloodWaitError as flood:
                raise ValueError('Request was unsuccessful 3 time(s)') from flood
        except ValueError as exc:
            self.assertEqual(content_search._error(exc), {'code': 'flood_wait', 'seconds': 12})

    def test_rpc_name_kept_for_telegram_errors(self):
        from telegram_demo import content_search

        class RPCError(Exception):
            message = 'PREMIUM_ACCOUNT_REQUIRED'
        self.assertEqual(content_search._error(RPCError()), {'code': 'telegram_error', 'rpc': 'PREMIUM_ACCOUNT_REQUIRED'})

        class Weird(Exception):
            message = 'not an rpc name; private text'
        self.assertEqual(content_search._error(Weird()), {'code': 'telegram_error'})
