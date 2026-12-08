"""Trend windows, privacy, reports and real route handlers without sockets."""
from contextlib import closing, redirect_stdout, redirect_stderr
import io
from pathlib import Path
import sqlite3
import stat
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from telegram_demo import alerts, paths, reports, reviews, trends
from telegram_demo.cli import report
from telegram_demo.dashboard_core.http import ROUTE_ROLES
from telegram_demo.storage import Database
import test_reviews as fixtures


class TrendTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.db = Database(self.root / 'trends.sqlite3')
        self.addCleanup(self.db.close)
        posts = []
        for mid, channel, day, score, text in (
                (1, 'alpha', 10, 80, 'PRIVATE_MESSAGE_MARKER và của Tấn công @privateUser https://bad.vn/leak 0909-123-456'),
                (2, 'alpha', 11, 30, 'tấn công và là cho www.bad.com/secret t.me/privateUser +84 912 345 678 abc123 foo_bar'),
                (3, 'alpha', 12, 0, 'tấn công đã đang sẽ @privateUser'),
                (4, 'alpha', 4, 90, 'phá hoại'),
                (5, 'beta', 4, 80, 'tấn công'),
                (6, 'beta', 5, 70, 'nội dung cũ'),
                (7, 'beta', 6, 80, 'nội dung cũ'),
                (8, 'beta', 13, 80, 'tin mới'),
                (9, 'gamma', 13, 60, 'tín hiệu mới'),
                (10, 'alpha', 17, 100, 'ngoài cửa sổ'),
                (11, 'alpha', 9, 0, 'bình thường')):
            posts.append(fixtures.post(mid, channel=channel, score=score, text=text,
                posted_at=f'2026-03-{day:02}T00:00:00Z'))
        self.db.save_payload({'posts': posts})
        self.db.conn.execute('UPDATE messages SET collected_at=posted_at')
        fixtures.classify(self.db, 3, 'threat')
        self.db.add_review(1, status='confirmed', reviewer='PRIVATE_REVIEWER', note='PRIVATE_NOTE')
        self.db.add_review(2, status='false_positive', reviewer='PRIVATE_REVIEWER')
        self.db.conn.execute("UPDATE messages SET edited_at='2026-03-14',deleted_at='2026-03-15' WHERE id=1")
        self.db.conn.commit()

    def query(self, **args):
        return trends.query(self.db.conn, since='2026-03-10', until='2026-03-17', **args)

    def test_day_week_windows_metrics_distribution_and_source(self):
        result = self.query()
        self.assertEqual([row['day'] for row in result['buckets']], [f'2026-03-{day:02}' for day in range(10, 17)])
        self.assertEqual(result['totals']['collected'], 5)
        self.assertEqual(result['totals']['flagged'], 5)
        self.assertEqual(result['totals']['flagged_heuristic'], 4)
        self.assertEqual(result['totals']['flagged_jev'], 1)
        self.assertEqual(result['totals']['high_risk'], 3)
        self.assertEqual(result['totals']['mean_score'], 50)
        self.assertEqual(result['totals']['max_score'], 80)
        self.assertEqual(result['totals']['confirmed_rate'], .5)
        self.assertEqual(result['totals']['review_outcomes']['false_positive'], 1)
        self.assertEqual(result['totals']['jev_labels'], {'threat': 1})
        self.assertEqual((result['totals']['deleted'], result['totals']['edited']), (1, 1))
        weeks = self.query(bucket='week')['buckets']
        self.assertEqual([row['day'] for row in weeks], ['2026-03-09', '2026-03-16'])
        self.assertEqual([row['collected'] for row in weeks], [5, 0])
        self.assertEqual(weeks[0]['jev_labels'], {'threat': 1})
        alpha = result['sources'][0]['source']
        scoped = self.query(source=alpha)
        self.assertEqual(scoped['totals']['collected'], 3)
        self.assertEqual(scoped['sources'][0]['jev_labels'], {'threat': 1})
        self.assertEqual(result['previous_since'][:10], '2026-03-03')

    def test_growth_and_rising_terms_document_support_and_exclusions(self):
        result = self.query()
        self.assertEqual([(row['title'], row['growth']) for row in result['rising_sources']], [('alpha', 2), ('gamma', 1)])
        terms = {row['term']: row for row in result['rising_terms']}
        self.assertEqual(terms['tấn công']['current'], 3)
        self.assertEqual(terms['tấn công']['previous'], 1)
        for word in ('và', 'của', 'đã', 'đang', 'sẽ', 'privateuser', 'bad', 'secret', 'abc', 'foo', 'bar'):
            self.assertFalse(any(word in term.split() for term in terms), word)
        self.assertFalse(any(any(char.isdigit() for char in term) or '@' in term or 'http' in term for term in terms))
        self.assertEqual(trends._terms('tấn tấn tấn công', set()), {'tấn', 'công', 'tấn tấn', 'tấn công'})
        self.assertEqual(trends._terms('alpha @alpha abc123 foo_bar +84 912 345 678 https://bad.vn/name', {'alpha'}), set())
        self.assertEqual(trends._terms('person@example.dev bad.xyz/username tg://resolve?domain=someone www.bad.io', set()), set())
        self.assertEqual(trends._terms('127.0.0.1/privateUser 10.20.30.40:8080/path', set()), set())
        self.assertEqual(trends._terms('user\u200b_name 090\u200b1234567 @pri\u200bvateuser', set()), set())
        self.assertEqual(trends._terms('và của là những các một đã đang sẽ không', set()), set())
        self.db.conn.execute("UPDATE messages SET text=text || ' tấn công tấn công tấn công' WHERE id=1")
        repeated = {row['term']: row for row in self.query()['rising_terms']}
        self.assertEqual(repeated['tấn công']['current'], 3, 'support is message frequency, not word occurrences')

    def test_collection_time_latest_reviews_and_missing_scores(self):
        self.db.conn.execute("UPDATE messages SET posted_at='1999-01-01' WHERE id=1")
        self.assertEqual(self.query()['totals']['collected'], 5, 'collection time determines the cohort')
        self.db.add_review(1, status='dismissed', reviewer='second')
        totals = self.query()['totals']
        self.assertEqual(totals['reviewed'], 2, 'review history does not inflate the denominator')
        self.assertEqual(totals['review_outcomes']['confirmed'], 0)
        self.assertEqual(totals['review_outcomes']['dismissed'], 1)
        self.assertEqual(totals['confirmed_rate'], 0)
        self.db.conn.execute('DELETE FROM analyses WHERE message_id=3')
        totals = self.query()['totals']
        self.assertEqual(totals['mean_score'], 62.5, 'unanalyzed messages do not count as score zero')
        self.assertEqual(totals['flagged'], 5, 'Jev-only flags still count without heuristic analysis')

    def test_empty_and_legacy_are_read_only_with_sane_zeros(self):
        empty = trends.query(self.db.conn, since='2020-01-01', until='2020-01-08')
        self.assertEqual(empty['totals']['flagged'], 0)
        self.assertIsNone(empty['totals']['confirmed_rate'])
        self.assertEqual(empty['rising_terms'], [])
        self.assertEqual(empty['rising_sources'], [])
        with closing(sqlite3.connect(':memory:')) as old:
            old.executescript('CREATE TABLE messages(id INTEGER PRIMARY KEY,entity_id INTEGER,text TEXT,posted_at TEXT); INSERT INTO messages VALUES(1,1,"legacy", "2026-03-10");')
            old.execute('PRAGMA query_only=ON')
            before = list(old.iterdump())
            result = trends.query(old, since='2026-03-10', until='2026-03-17')
            self.assertEqual(result['totals']['collected'], 1)
            for key in ('flagged', 'high_risk', 'mean_score', 'max_score', 'deleted', 'edited', 'reviewed'):
                self.assertEqual(result['totals'][key], 0, key)
            self.assertEqual(result['totals']['jev_labels'], {})
            self.assertEqual(list(old.iterdump()), before)
        with closing(sqlite3.connect(':memory:')) as old:
            old.executescript('''CREATE TABLE messages(id,entity_id,text,posted_at);
                CREATE TABLE analyses(run_id,message_id,score,category);
                INSERT INTO messages VALUES(1,1,'old','2026-03-10');
                INSERT INTO analyses VALUES(1,1,80,'Đe doạ');''')
            old.execute('PRAGMA query_only=ON')
            self.assertEqual(trends.query(old, since='2026-03-10', until='2026-03-17')['totals']['flagged'], 1)

    def test_overview_queue_parity_with_both_breakdowns(self):
        from telegram_demo.dashboard_service import DashboardApp
        app = DashboardApp.__new__(DashboardApp)
        counts = app.overview(self.db.conn)['counts']
        joins, has_jev = reviews._joins(self.db.conn)
        flagged, args = reviews._flagged(has_jev)
        all_flagged = {row[0] for row in self.db.conn.execute('SELECT m.id' + joins + ' WHERE ' + flagged, args)}
        pending_sql, pending_args = reviews.queue_query(self.db.conn)
        pending = {row[0] for row in self.db.conn.execute(pending_sql, pending_args)}
        reviewed = {row[0] for row in self.db.conn.execute('SELECT DISTINCT message_row_id FROM message_reviews')}
        self.assertEqual(counts['flagged'], len(pending) + len(all_flagged & reviewed))
        self.assertEqual(counts['flagged'], len(all_flagged))
        self.assertGreater(counts['flagged_heuristic'], counts['flagged_jev'])
        self.db.conn.execute('DELETE FROM message_classifications')
        self.assertGreater(app.overview(self.db.conn)['counts']['flagged'], 0)
        # Latest stale Jev label continues to match review queue semantics;
        # valid-label distribution excludes it.
        fixtures.classify(self.db, 11, 'threat')
        self.db.conn.execute("UPDATE messages SET text='changed' WHERE id=11")
        self.assertEqual(reviews.flagged_counts(self.db.conn)['flagged_jev'], 1)

    def test_validation_and_timezone_boundaries(self):
        for args in ({'bucket': 'hour'}, {'source': -1}, {'source': True}, {'min_support': 1}, {'limit': 0}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.query(**args)
        for start, end in [('2026-03-10', '2026-03-10'), ('2020-01-01', '2026-03-10'), ('bad', '2026-03-10')]:
            with self.assertRaises(ValueError):
                trends.query(self.db.conn, since=start, until=end)
        result = trends.query(self.db.conn, since='2026-03-10T07:00:00+07:00', until='2026-03-11T07:00:00+07:00')
        self.assertEqual(result['totals']['collected'], 1)
        with patch('telegram_demo.trends.datetime') as clock:
            from datetime import datetime, timezone
            clock.now.return_value = datetime(2026, 3, 16, tzinfo=timezone.utc)
            clock.combine.side_effect = datetime.combine
            self.assertEqual(trends.window(days=7)[0].date().isoformat(), '2026-03-10')

    def test_report_periods_aggregate_privacy_html_and_private_cli(self):
        self.assertEqual(reports.period_window('month', '2026-03-31'), ('2026-02-28', '2026-03-31'))
        self.assertEqual(reports.period_window('week', '2026-03-17'), ('2026-03-10', '2026-03-17'))
        cid = self.db.create_case(title='PRIVATE_CASE_TITLE', actor='PRIVATE_ACTOR')['id']
        self.db.update_case(cid, status='closed', actor='PRIVATE_ACTOR')
        self.db.conn.execute("UPDATE cases SET created_at='2026-03-11'")
        # Immutable event table: create a fresh event at a fixed time.
        self.db.conn.execute("INSERT INTO case_events(case_id,at,actor,action,detail_json) VALUES(?,'2026-03-12','PRIVATE_ACTOR','status_changed','{\"to\":\"closed\"}')", (cid,))
        self.db.conn.commit()
        before = list(self.db.conn.iterdump())
        data = reports.build(self.db.conn, period='week', end='2026-03-17')
        self.assertEqual(data['cases'], {'available': True, 'opened': 1, 'closed': 1})
        for format in ('md', 'html'):
            document = reports.render(data, format)
            self.assertIn('Báo cáo định kỳ', document)
            self.assertIn('50.0%', document)
            self.assertIn('Cần xem xét: 5', document)
            for marker in ('PRIVATE_MESSAGE_MARKER', 'PRIVATE_REVIEWER', 'PRIVATE_NOTE', 'PRIVATE_CASE_TITLE', 'PRIVATE_ACTOR', '@privateUser'):
                self.assertNotIn(marker, document)
            self.assertNotIn('<script', document)
            self.assertNotIn('<link', document)
            target = self.root / f'report.{format}'
            target.write_text('old')
            target.chmod(0o644)
            with patch.object(paths, 'DATA_DIR', self.root), redirect_stderr(io.StringIO()):
                self.assertEqual(report.main(['--db', str(self.db.path), '--period', 'week', '--end', '2026-03-17', '--out', str(target)]), 0)
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)
            self.assertEqual(target.read_text(), document)
        self.assertEqual(list(self.db.conn.iterdump()), before)
        self.assertFalse((self.root / 'dashboard.sqlite3').exists(), 'report without --send does not create sidecar state')

    def test_report_send_fake_transport_audit_disabled_and_cap(self):
        fake = Mock()
        with patch.multiple(paths, DATA_DIR=self.root, JSON_DIR=self.root), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            args = ['--db', str(self.db.path), '--period', 'week', '--end', '2026-03-17', '--out', str(self.root / 'send.html'), '--send']
            self.assertEqual(report.main(args, transport=fake), 1)
            fake.send.assert_not_called()
            alerts.save_config({'enabled': True, 'email_enabled': True, 'smtp_host': 'smtp.example', 'smtp_from': 'from@example.test', 'recipients': ['to@example.test']})
            self.assertEqual(report.main(args, transport=fake), 0)
            self.assertGreaterEqual(fake.send.call_count, 1)
            self.assertEqual(fake.send.call_args_list[0].args[:2], ('email', 'to@example.test'))
            self.assertIn('<!doctype html>', (self.root / 'send.html').read_text())
            payload = ''.join(call.args[2] for call in fake.send.call_args_list)
            self.assertIn('# Báo cáo định kỳ', payload)
            self.assertNotIn('PRIVATE_MESSAGE_MARKER', payload)
            with closing(sqlite3.connect(self.root / 'dashboard.sqlite3')) as conn:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM alert_log WHERE db_name='__report__' AND status='sent'").fetchone()[0], fake.send.call_count)
                actions = [row[0] for row in conn.execute('SELECT action FROM dashboard_audit')]
                self.assertIn('report_send_requested', actions)
                self.assertIn('report_send', actions)
            alerts.save_config({'hourly_cap': 1})
            calls = fake.send.call_count
            self.assertEqual(report.main(args, transport=fake), 1)
            self.assertEqual(fake.send.call_count, calls)

    def test_watch_health_has_no_source_text_or_errors(self):
        sidecar = self.root / 'health.sqlite3'
        with closing(sqlite3.connect(sidecar)) as conn:
            conn.execute('CREATE TABLE longterm_watches(database_path,status,error,last_text)')
            conn.executemany('INSERT INTO longterm_watches VALUES(?,?,?,?)', [(str(Path(self.db.path).resolve()), status, 'SECRET_ERROR', 'SECRET_TEXT') for status in ('watching', 'paused', 'error')])
            conn.commit()
        health = reports.watch_health(sidecar, self.db.path)
        self.assertEqual((health['total'], health['active'], health['paused'], health['failed']), (3, 1, 1, 1))
        self.assertNotIn('SECRET', str(health))


class TrendRouteTests(unittest.TestCase):
    def test_viewer_route_validation_and_readonly_handler(self):
        import re
        self.assertTrue(any(method == 'GET' and role == 'viewer' and re.fullmatch(pattern, '/api/trends') for method, pattern, role in ROUTE_ROLES))
        harness = fixtures.ReviewDashboardTests()
        harness.setUp()
        self.addCleanup(harness.doCleanups)
        status, result = harness.request('GET', '/api/trends?since=2026-01-01&until=2026-02-01&bucket=week')
        self.assertEqual(status, 200)
        self.assertIn('buckets', result)
        for query in ('bucket=hour', 'source=0', 'days=0', 'min_support=1', 'limit=51', 'extra=1', 'since=oops', 'since=2026-03-17&until=2026-03-10'):
            with self.subTest(query=query):
                self.assertEqual(harness.request('GET', '/api/trends?' + query)[0], 400)


class SpokenStopwordTests(unittest.TestCase):
    def test_pronouns_dropped_but_accent_twins_kept(self):
        terms = trends._terms('Tao bảo mày mang xăng tới tạo bom, máy quay', set())
        self.assertNotIn('tao', {term.lower() for term in terms})
        self.assertNotIn('mày', terms)
        self.assertIn('tạo', terms)
        self.assertIn('máy', terms)


if __name__ == '__main__':
    unittest.main()
