"""Reach leads use only local channel evidence and never write to the database."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from telegram_demo.reach import reach_audit
from telegram_demo.storage import Database


def post(source=10, mid=1, **extra):
    return {'channel': f'source{source}', 'chat_id': source, 'peer_type': 'channel',
            'entity_kind': 'channel', 'message_id': mid, 'text': '', 'views': 100,
            'posted_at': '2026-12-01T00:00:00Z', 'collected_at': '2026-12-02T00:00:00Z', **extra}


def profile(source=10, **extra):
    return {'username': f'source{source}', 'account_id': source, 'peer_type': 'channel',
            'kind': 'channel', 'source_profile': True, 'fetched_at': '2026-12-02', **extra}


class ReachTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Database(Path(temp.name) / 'reach.sqlite3')
        self.addCleanup(self.db.close)

    def seed(self, values, subscribers=10000, source=10, **extra):
        self.db.save_payload({'posts': [post(source, i, views=value, **extra)
                                        for i, value in enumerate(values, 1)],
                              'profiles': [] if subscribers is None else [profile(source, subscribers=subscribers)]})

    def item(self, source=10, **kwargs):
        return next(item for item in reach_audit(self.db.conn, **kwargs)['items']
                    if item['source']['username'] == f'source{source}')

    @staticmethod
    def codes(item):
        return {flag['code'] for flag in item['flags']}

    def test_metrics_nearest_rank_forwarded_and_readonly(self):
        self.seed([10, 20, 30, 40, 50, 60], subscribers=1000, forwards=3, replies=2,
                  forwarded_from='Other channel')
        self.db.conn.execute('PRAGMA query_only=ON')
        item = self.item()
        self.assertEqual(item['posts'], 6)
        self.assertEqual((item['median_views'], item['p10_views'], item['p90_views']), (35, 10, 60))
        self.assertEqual(item['reach_ratio'], 0.035)
        self.assertAlmostEqual(item['forwards_per_1k'], 1000 * 18 / 210)
        self.assertAlmostEqual(item['replies_per_1k'], 1000 * 12 / 210)
        self.assertEqual(item['flags'], [])
        self.assertEqual(item['score'], 0)
        self.assertFalse(item['insufficient'])
        result = reach_audit(self.db.conn)
        self.assertTrue(result['supported'])
        self.assertEqual(result['coverage'], {'channels': 1, 'with_subscribers': 1})
        self.assertEqual(result['thresholds']['subscriber_jump']['max_days'], 3)
        self.assertEqual(result['thresholds']['min_age_hours'], 24)

    def test_flag_boundaries(self):
        cases = [
            ('ghost_audience', [29] * 5, 1000, {}, True),
            ('ghost_audience', [30] * 5, 1000, {}, False),
            ('ghost_audience', [1] * 5, 999, {}, False),
            ('over_reach', [1501] * 5, 1000, {}, True),
            ('over_reach', [1500] * 5, 1000, {}, False),
            ('flat_views', [100] * 8 + [114] * 2, 1000, {}, True),
            ('flat_views', [100] * 8 + [115] * 2, 1000, {}, False),
            ('flat_views', [100] * 9, 1000, {}, False),
            ('flat_views', [99] * 10, 1000, {}, False),
            ('no_forwards', [1000] * 20, 1000, {}, True),
            ('no_forwards', [1000] * 19, 1000, {}, False),
            ('no_forwards', [999] * 20, 1000, {}, False),
            ('no_forwards', [1000] * 20, 1000, {'forwards': 1}, False),
            ('no_subscribers', [100] * 5, None, {}, True),
            ('no_subscribers', [100] * 5, 1, {}, False),
        ]
        for source, (code, values, subscribers, extra, expected) in enumerate(cases, 100):
            with self.subTest(code=code, source=source):
                self.seed(values, subscribers, source, **extra)
                item = self.item(source)
                self.assertEqual(code in self.codes(item), expected)
                for flag in item['flags']:
                    self.assertTrue(flag['label'])
                    self.assertTrue(flag['detail'])
                    self.assertEqual(flag['severity'], 'info' if flag['code'] in
                                     ('no_forwards', 'no_subscribers') else 'warning')

    def test_insufficient_suppresses_all_but_no_subscribers(self):
        self.seed([1] * 4)
        self.seed([10000] * 4, None, 20)
        self.db.save_payload({'profiles': [profile(subscribers=20000, fetched_at='2026-12-03')]})
        self.assertTrue(self.item()['insufficient'])
        self.assertEqual(self.item()['flags'], [])
        self.assertEqual(self.codes(self.item(20)), {'no_subscribers'})
        self.assertEqual(self.item(20)['score'], 1)
        self.assertIn('ghost_audience', self.codes(self.item(min_posts=4)))

    def test_age_at_collection_column_record_fallback_and_recollection(self):
        self.db.save_payload({'posts': [
            post(mid=1, collected_at='2026-12-01T23:59:59Z'),
            post(mid=2, collected_at='2026-12-02T01:00:00+01:00'),  # exactly 24 hours
            post(mid=3, collected_at=None),  # unknown age is retained
            post(mid=4, collected_at='2026-12-01T00:00:00Z'),
        ]})
        self.assertEqual(self.item()['posts'], 2)
        self.assertEqual(self.item(min_age_hours=0)['posts'], 4)
        self.db.conn.execute("UPDATE messages SET collected_at=NULL WHERE message_id='1'")
        self.assertEqual(self.item()['posts'], 2)  # record still says under 24 hours
        self.db.conn.execute("UPDATE messages SET collected_at='2026-12-03' WHERE message_id='1'")
        self.assertEqual(self.item()['posts'], 3)  # column takes precedence
        self.db.save_payload({'posts': [post(mid=1, views=900, collected_at='2026-12-04')]})
        self.assertEqual(self.item()['p90_views'], 900)
        self.assertEqual(self.item()['posts'], 3)

    def test_young_only_source_remains_in_coverage_with_no_metrics(self):
        self.seed([100] * 5, collected_at='2026-12-01T01:00:00Z')
        result = reach_audit(self.db.conn)
        self.assertEqual(result['coverage']['channels'], 1)
        item, = result['items']
        self.assertEqual(item['posts'], 0)
        self.assertTrue(item['insufficient'])
        for key in ('median_views', 'p10_views', 'p90_views', 'reach_ratio',
                    'forwards_per_1k', 'replies_per_1k'):
            self.assertIsNone(item[key])

    def test_sources_deleted_invalid_views_and_window(self):
        self.db.save_payload({'posts': [
            post(mid=1, views=11, posted_at='2000-01-01'),
            post(mid=2, views=22),
            post(mid=3, views=33, posted_at='2026-12-02T01:00:00+01:00', collected_at=None),
            post(mid=4, views=9999),
            post(20, peer_type='chat', entity_kind='group'),
            post(30, entity_kind='user'), post(40, entity_kind='bot'),
            post(50, entity_kind='group', views=0),  # API supergroup has channel peer type
            *[post(60, i, views=value) for i, value in enumerate((0, -1, '20', 2.0, True, None), 1)],
            post(70),
        ]})
        self.db.conn.execute("UPDATE messages SET deleted_at='2026-12-03' WHERE message_id='4'")
        self.db.conn.execute("UPDATE messages SET record_json='broken' WHERE entity_id=(SELECT id FROM entities WHERE username='source70')")
        result = reach_audit(self.db.conn)
        self.assertEqual(result['coverage'], {'channels': 1, 'with_subscribers': 0})
        self.assertEqual(self.item()['posts'], 3)  # no default window
        self.assertEqual(self.item(since='2026-12-02', until='2026-12-02')['median_views'], 33)
        self.assertEqual(self.item(until='2000-01-01')['median_views'], 11)
        self.assertEqual(reach_audit(self.db.conn, since='2027-01-01')['items'], [])

    def test_replies_missing_zero_and_invalid_counters(self):
        self.seed([100] * 5)
        self.assertIsNone(self.item()['replies_per_1k'])
        self.assertEqual(self.item()['forwards_per_1k'], 0)
        self.db.save_payload({'posts': [post(replies=0), post(mid=2, replies=None),
                                        post(mid=3, replies=-5, forwards=-10),
                                        post(mid=4, replies='30', forwards='30'),
                                        post(mid=5, replies=True, forwards=True)]})
        self.assertEqual(self.item()['replies_per_1k'], 0)
        self.assertEqual(self.item()['forwards_per_1k'], 0)

    def test_latest_positive_snapshot_keys_and_run_date_fallback(self):
        self.seed([100] * 5, subscribers=None)
        snapshots = [
            profile(subscribers=1000, fetched_at='2026-12-01'),
            profile(subscribers=0, participants_count=2000, fetched_at='2026-12-02'),
            profile(subscribers='3000', participants_count=True, members=3000, fetched_at='2026-12-03'),
            profile(subscribers=0, members=-1, fetched_at='2026-12-05'),
            profile(subscribers=999, fetched_at='2026-11-01'),  # imported last, chronologically first
        ]
        for snapshot in snapshots:
            self.db.save_payload({'profiles': [snapshot]})
        item = self.item()
        self.assertEqual((item['subscribers'], item['subscribers_at']), (3000, '2026-12-03'))
        self.db.save_payload({'profiles': [profile(subscribers=4000)]})
        run = self.db.conn.execute('SELECT MAX(run_id) FROM profile_snapshots').fetchone()[0]
        self.db.conn.execute('UPDATE profile_snapshots SET fetched_at=NULL WHERE run_id=?', (run,))
        self.db.conn.execute("UPDATE runs SET created_at='2026-12-06' WHERE id=?", (run,))
        self.assertEqual((self.item()['subscribers'], self.item()['subscribers_at']), (4000, '2026-12-06'))

    def test_history_dedup_chronology_limit_and_jump_before_display_cutoff(self):
        self.seed([100] * 5, subscribers=None)
        start = datetime(2026, 1, 1, tzinfo=timezone.utc)
        for i in range(40):
            self.db.save_payload({'profiles': [profile(subscribers=1000 + i * 1000,
                                                       fetched_at=(start + timedelta(days=i)).isoformat())]})
        # Duplicate latest value must update subscribers_at without a duplicate history point.
        self.db.save_payload({'profiles': [profile(subscribers=40000, fetched_at='2026-02-10')]})
        item = self.item()
        self.assertEqual(len(item['subscriber_history']), 30)
        self.assertEqual([p['subscribers'] for p in item['subscriber_history']], list(range(11000, 40001, 1000)))
        self.assertEqual(item['subscribers_at'], '2026-02-10')
        self.assertIn('subscriber_jump', self.codes(item))
        flag = next(f for f in item['flags'] if f['code'] == 'subscriber_jump')
        self.assertIn('1.000 → 2.000', flag['detail'])
        self.assertIn('2026-01-01', flag['detail'])

    def test_subscriber_jump_boundaries_and_repeated_observation(self):
        cases = [
            (10000, 13000, '2026-12-04', True),  # 30%, exactly three days
            (10000, 12999, '2026-12-04', False),
            (1000, 2000, '2026-12-04', True),  # exactly 1000
            (1000, 1999, '2026-12-04', False),
            (10000, 13000, '2026-12-04T00:00:01Z', False),
            (10000, 9000, '2026-12-02', False),
        ]
        for source, (before, after, at, expected) in enumerate(cases, 100):
            with self.subTest(source=source):
                self.seed([100] * 5, subscribers=None, source=source)
                for count, date in ((before, '2026-12-01'), (after, at)):
                    self.db.save_payload({'profiles': [profile(source, subscribers=count, fetched_at=date)]})
                self.assertEqual('subscriber_jump' in self.codes(self.item(source)), expected)
        self.seed([100] * 5, subscribers=None)
        for count, at in ((1000, '2026-11-01'), (1000, '2026-12-01'), (2000, '2026-12-02')):
            self.db.save_payload({'profiles': [profile(subscribers=count, fetched_at=at)]})
        self.assertEqual(len(self.item()['subscriber_history']), 2)
        self.assertIn('subscriber_jump', self.codes(self.item()))

    def test_score_sort_ratio_none_last_label_and_limit_after_sort(self):
        self.seed([100] * 5, None, 10)  # score 1
        self.seed([1] * 5, 1000, 20)  # score 2, lower ratio first
        self.seed([2] * 5, 1000, 30)  # score 2
        self.seed([2000] * 20, 1000, 40)  # over + flat + no forwards = 5
        self.seed([100] * 5, 1000, 50)  # score 0
        result = reach_audit(self.db.conn, limit=1)
        self.assertEqual(result['coverage'], {'channels': 5, 'with_subscribers': 4})
        self.assertEqual(result['items'][0]['score'], 5)
        self.assertEqual([i['source']['username'] for i in reach_audit(self.db.conn)['items']],
                         ['source40', 'source20', 'source30', 'source10', 'source50'])
        self.seed([100] * 5, 1000, 60)
        self.db.conn.execute("UPDATE entities SET title='A' WHERE username='source60'")
        self.assertEqual([i['source']['username'] for i in reach_audit(self.db.conn)['items']][-2:],
                         ['source60', 'source50'])
        # Same score: unavailable ratio sorts after a measured ratio.
        self.seed([100] * 5, None, 70)
        self.seed([1000] * 10 + [2000] * 10, 10000, 80)
        score_one = [i for i in reach_audit(self.db.conn)['items'] if i['score'] == 1]
        self.assertEqual([i['source']['username'] for i in score_one], ['source80', 'source10', 'source70'])

    def test_missing_optional_and_required_tables(self):
        self.seed([100] * 5)
        self.db.conn.execute('PRAGMA foreign_keys=OFF')
        self.db.conn.execute('DROP TABLE runs')
        self.assertEqual(self.item()['subscribers'], 10000)
        self.db.conn.execute('DROP TABLE profile_snapshots')
        result = reach_audit(self.db.conn)
        self.assertTrue(result['supported'])
        self.assertEqual(result['coverage']['with_subscribers'], 0)
        self.assertEqual(self.codes(result['items'][0]), {'no_subscribers'})
        with closing(sqlite3.connect(':memory:')) as conn:
            self.assertFalse(reach_audit(conn)['supported'])
            conn.execute('CREATE TABLE messages(id INTEGER)')
            self.assertFalse(reach_audit(conn)['supported'])

    def test_validation(self):
        for args in ({'min_posts': 0}, {'min_posts': 1001}, {'min_posts': True}, {'min_posts': 5.0},
                     {'min_age_hours': -1}, {'min_age_hours': 721}, {'min_age_hours': False},
                     {'limit': 0}, {'limit': 501}, {'limit': '10'}, {'since': 'bad'},
                     {'until': 'bad'}, {'since': '2026-12-02', 'until': '2026-12-01'}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                reach_audit(self.db.conn, **args)
        for args in ({'min_posts': 1}, {'min_posts': 1000}, {'min_age_hours': 0},
                     {'min_age_hours': 720}, {'limit': 1}, {'limit': 500}):
            with self.subTest(args=args):
                self.assertTrue(reach_audit(self.db.conn, **args)['supported'])


if __name__ == '__main__':
    unittest.main()
