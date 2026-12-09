"""Shared-contact leads use only collected sources and read-only local evidence."""
import io
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import AsyncMock, patch
from contextlib import closing, redirect_stdout

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from telegram_demo import operators
from telegram_demo.analyzer import make_profile
from telegram_demo.cli import demo_telegram as web, demo_telegram_api as api
from telegram_demo.storage import Database


def post(source=10, mid=1, **extra):
    return {'channel': f'source{source}', 'chat_id': source, 'peer_type': 'channel',
            'entity_kind': 'channel', 'message_id': mid, 'text': '',
            'posted_at': '2026-12-01T00:00:00Z', **extra}


def profile(source=10, about='@sharedadmin', **extra):
    return make_profile(f'source{source}', 'channel', account_id=source, peer_type='channel',
                        about=about, source='telethon', source_profile=True, **extra)


class ContactTests(unittest.TestCase):
    def test_mentions_links_invites_and_bots(self):
        text = ('@Admin_1 @Admin_1 @HelperBOT https://t.me/Admin_1 http://telegram.me/s/Backup1 '
                'telegram.dog/Other1 t.me/+CaseSensitive_1- t.me/joinchat/OtherToken '
                't.me/helpERbot?start=hello')
        self.assertEqual(operators.extract_contacts(text), {
            ('username', 'admin_1'), ('username', 'backup1'), ('username', 'other1'),
            ('bot', 'helperbot'), ('invite', 'CaseSensitive_1-'), ('invite', 'OtherToken')})

    def test_numeric_plus_links_are_phones_not_invites(self):
        self.assertEqual(operators.extract_contacts(
            't.me/+123456789 https://telegram.me/+987654321?text=hello '
            't.me/+123abc t.me/joinchat/123456789'), {
                ('phone', '123456789'), ('phone', '987654321'),
                ('invite', '123abc'), ('invite', '123456789')})

    def test_post_links_emails_reserved_paths_and_invalid_handles(self):
        text = ('t.me/Someone/123 https://telegram.me/s/Someone/123 telegram.dog/c/123/456 '
                'x@domain.com @domain.com x@domain @abcd @1abcde @abcde_ @' + 'a' * 33 + ' '
                'not.me/Someone eviltelegram.me/Someone ' +
                ' '.join(f't.me/{path}' for path in operators._RESERVED))
        self.assertEqual(operators.extract_contacts(text), set())

    def test_boundaries_and_username_lengths(self):
        self.assertEqual(operators.extract_contacts('(@Abcde), @' + 'B' * 32 + '. @admin_name!'),
                         {('username', 'abcde'), ('username', 'b' * 32), ('username', 'admin_name')})
        self.assertEqual(operators.extract_contacts('t.me/Abcde/ t.me/s/Abcde?foo=bar'),
                         {('username', 'abcde')})


class NetworkTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Database(Path(temp.name) / 'operators.sqlite3')
        self.addCleanup(self.db.close)

    def save(self, posts=(), profiles=()):
        self.db.save_payload({'posts': list(posts), 'profiles': list(profiles)})

    def network(self, **kwargs):
        return operators.operator_network(self.db.conn, **kwargs)

    def test_about_clusters_coverage_and_readonly(self):
        self.save(profiles=[profile(), profile(20), profile(30, ''),
                            make_profile('person1', 'user', about='@sharedadmin')])
        self.db._entity('telegram', username='uncollected', kind='channel')
        self.db.conn.execute('PRAGMA query_only=ON')
        result = self.network()
        self.assertEqual(result['coverage'], {'sources': 3, 'with_about': 2})
        contact, = result['contacts']
        self.assertEqual((contact['kind'], contact['display'], contact['strength'], contact['common']),
                         ('username', '@sharedadmin', 6, False))
        self.assertIsNone(contact['target_source'])
        self.assertEqual([s['username'] for s in contact['sources']], ['source10', 'source20'])
        self.assertTrue(all(s['in_about'] and s['posts'] == 0 and s['sample_message_ids'] == []
                            for s in contact['sources']))
        self.assertEqual(result['clusters'], [{'sources': [
            {k: s[k] for k in ('id', 'label', 'username')} for s in contact['sources']],
            'contacts': ['@sharedadmin']}])
        self.assertEqual(self.network(min_sources=3)['contacts'], [])

    def test_phone_display_in_shared_contacts(self):
        self.save(profiles=[profile(10, 't.me/+123456789'), profile(20, 't.me/+123456789')])
        contact, = self.network()['contacts']
        self.assertEqual((contact['kind'], contact['value'], contact['display']),
                         ('phone', '123456789', 't.me/+123456789'))
        self.assertIsNone(contact['target_source'])

    def test_posts_forwarded_deleted_counts_and_samples(self):
        self.save(posts=[post(mid=i, text='@sharedadmin @sharedadmin',
                              posted_at=f'2026-12-0{i}T00:00:00Z') for i in range(1, 5)] + [
            post(20, text='@sharedadmin'),
            post(30, text='@sharedadmin', forwarded_from='Other author'),
            post(40, text='@sharedadmin', forwarded_from_peer={'peer_type': 'channel', 'telegram_id': 77}),
            post(50, text='@sharedadmin')])
        self.db.conn.execute("UPDATE messages SET deleted_at='2026-12-02' WHERE entity_id=(SELECT id FROM entities WHERE telegram_id='50')")
        contact, = self.network()['contacts']
        self.assertEqual(contact['strength'], 3)
        self.assertEqual([s['posts'] for s in contact['sources']], [4, 1])
        self.assertEqual(contact['sources'][0]['sample_message_ids'], [4, 3, 2])
        self.assertEqual(self.network(include_posts=False)['contacts'], [])

    def test_own_alias_ignored_but_advertised_source_retained(self):
        self.save(profiles=[profile(10, '@source10 @oldalias @source30', usernames=['oldalias']),
                            profile(20, '@source10 @oldalias @source30'), profile(30, '')])
        contact, = self.network()['contacts']
        self.assertEqual(contact['value'], 'source30')
        self.assertEqual(contact['target_source']['username'], 'source30')
        self.assertEqual(len(contact['sources']), 2)

    def test_latest_about_and_fallback_fields(self):
        self.save(profiles=[profile(fetched_at='2026-12-01'), profile(20, '', description='@backupadmin')])
        self.save(profiles=[profile(10, '', fetched_at='2026-12-02', bio='@backupadmin')])
        # An older snapshot imported later must not replace the newest about.
        self.save(profiles=[profile(10, '@wrongadmin', fetched_at='2026-11-01')])
        self.assertEqual([c['value'] for c in self.network()['contacts']], ['backupadmin'])
        self.save(profiles=[profile(20, '')])
        self.assertEqual(self.network()['contacts'], [])
        self.assertEqual(self.network()['coverage']['with_about'], 1)

    def test_common_contacts_do_not_join_clusters(self):
        self.save(profiles=[profile(i, '@genericbot') for i in range(10, 60, 10)] +
                  [profile(i, '') for i in range(60, 110, 10)])
        contact, = self.network()['contacts']
        self.assertTrue(contact['common'])
        self.assertEqual(self.network()['clusters'], [])
        self.save(profiles=[profile(110, '')])
        self.assertFalse(self.network()['contacts'][0]['common'])

    def test_transitive_clusters_ranking_and_limit(self):
        self.save(profiles=[profile(10, '@adminone'), profile(20, '@adminone @admintwo'),
                            profile(30, '@admintwo')],
                  posts=[post(10, text='@postadmin'), post(30, text='@postadmin')])
        result = self.network(limit=1)
        self.assertEqual([c['value'] for c in result['contacts']], ['adminone'])
        self.assertEqual(len(result['clusters'][0]['sources']), 3)
        self.assertEqual(result['clusters'][0]['contacts'], ['@adminone', '@admintwo', '@postadmin'])

    def test_time_window_only_filters_posts_without_default_window(self):
        self.save(posts=[post(text='@oldadmin', posted_at='2000-01-01'),
                         post(20, text='@oldadmin', posted_at='2000-01-01'),
                         post(mid=2, text='@newadmin', posted_at='2026-12-02T01:00:00+01:00'),
                         post(20, mid=2, text='@newadmin', posted_at='2026-12-02T00:00:00Z')],
                  profiles=[profile(), profile(20)])
        self.assertEqual(len(self.network()['contacts']), 3)
        self.assertEqual({c['value'] for c in self.network(since='2026-12-02', until='2026-12-02')['contacts']},
                         {'newadmin', 'sharedadmin'})
        self.assertEqual([c['value'] for c in self.network(until='1999-01-01')['contacts']], ['sharedadmin'])

    def test_legacy_schema_and_missing_required_tables(self):
        self.save(posts=[post(text='@sharedadmin'), post(20, text='@sharedadmin')])
        self.db.conn.executescript('DROP TABLE profile_snapshots; DROP TABLE message_forwards;')
        result = self.network()
        self.assertTrue(result['supported'])
        self.assertEqual(result['coverage'], {'sources': 2, 'with_about': 0})
        self.assertEqual(len(result['contacts']), 1)
        with closing(sqlite3.connect(':memory:')) as conn:
            self.assertFalse(operators.operator_network(conn)['supported'])

    def test_validation(self):
        for args in ({'min_sources': 1}, {'min_sources': 1001}, {'min_sources': True},
                     {'limit': 0}, {'limit': 501}, {'include_posts': 'false'}, {'include_posts': 1},
                     {'since': 'bad'}, {'since': '2026-12-02', 'until': '2026-12-01'}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.network(**args)


class ProfileRoundTripTests(unittest.IsolatedAsyncioTestCase):
    async def test_api_profile_and_messages_share_typed_identity_without_telethon(self):
        channel_type = type('Channel', (NS,), {})
        chat_type = type('Chat', (NS,), {})
        for entity_type, peer_type in ((channel_type, 'channel'), (chat_type, 'chat')):
            with self.subTest(peer_type=peer_type), tempfile.TemporaryDirectory() as temp:
                entity = entity_type(id=123, title='Nguồn', username=None, broadcast=False)
                client = NS(get_entity=AsyncMock(return_value=entity))
                full = AsyncMock(return_value=NS(full_chat=NS(about='@sharedadmin', participants_count=5)))

                class Client:
                    get_entity = client.get_entity

                    async def __call__(self, request):
                        return await full(request)

                functions = NS(channels=NS(GetFullChannelRequest=lambda **kw: kw),
                               messages=NS(GetFullChatRequest=lambda **kw: kw))
                with patch.object(api, 'Channel', channel_type, create=True), \
                        patch.object(api, 'User', type('User', (), {}), create=True), \
                        patch.object(api, 'functions', functions, create=True), \
                        patch.object(api, 'tl_utils', NS(get_display_name=lambda e: e.title), create=True), \
                        redirect_stdout(io.StringIO()):
                    prof, history = await api.lookup_entity(Client(), '123', 0, photo_dir='', save_photo=False)
                client.get_entity.assert_awaited_once_with(123)
                self.assertEqual(history, [])
                self.assertEqual((prof['account_id'], prof['peer_type']), (123, peer_type))
                self.assertNotIn('phone', prof)
                record = post(123, channel='123', peer_type=peer_type, entity_kind='group')
                with Database(Path(temp) / 'roundtrip.sqlite3') as db:
                    db.save_payload({'posts': [record], 'profiles': [{**prof, 'source_profile': True}]})
                    self.assertEqual(db.conn.execute('SELECT COUNT(*) FROM entities').fetchone()[0], 1)
                    row = db.conn.execute('''SELECT m.entity_id,p.entity_id,p.profile_json
                        FROM messages m JOIN profile_snapshots p ON p.entity_id=m.entity_id''').fetchone()
                    self.assertEqual(row[0], row[1])
                    self.assertEqual(json.loads(row[2])['about'], '@sharedadmin')


class WebSourceProfileTests(unittest.TestCase):
    def test_web_collect_captures_description_and_skip_flag(self):
        info = {'channel': 'source10', 'channel_title': 'Nguồn web',
                'channel_description': '@sharedadmin', 'subscribers': 123}
        for skip in (False, True):
            argv = ['web', '--channel', 'source10', '--no-report'] + (['--no-source-profile'] if skip else [])
            record = {'channel': 'source10', 'message_id': 1, 'text': 'Tin mới', 'source': 'web'}
            with self.subTest(skip=skip), patch.object(sys, 'argv', argv), \
                    patch.object(web, 'configure_storage'), \
                    patch.object(web, 'scrape_channel', return_value=([record], info)), \
                    patch.object(web, 'write_json', side_effect=lambda path, rows, *a, **kw: rows) as write, \
                    patch.object(web, 'print_history'), patch.object(web, 'print_profile') as print_profile:
                self.assertEqual(web._main(), 0)
            print_profile.assert_not_called()
            extra = write.call_args.kwargs['extra']
            if skip:
                self.assertNotIn('profiles', extra)
                continue
            prof, = extra['profiles']
            self.assertEqual((prof['source_profile'], prof['kind'], prof['source'], prof['about'],
                              prof['title'], prof['subscribers']),
                             (True, 'channel', 'web', '@sharedadmin', 'Nguồn web', 123))
            with tempfile.TemporaryDirectory() as temp, Database(Path(temp) / 'web.sqlite3') as db:
                db.save_payload({'posts': [record], **extra})
                self.assertEqual(db.conn.execute('SELECT COUNT(*) FROM entities').fetchone()[0], 1)
                self.assertEqual(db.conn.execute('SELECT COUNT(*) FROM messages m JOIN profile_snapshots p ON p.entity_id=m.entity_id').fetchone()[0], 1)
