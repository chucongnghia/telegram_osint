"""First-open SQLite races, using temporary databases and offline threads only."""
from contextlib import closing
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import time
import traceback
import unittest
from unittest.mock import Mock, call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from telegram_demo import storage
from telegram_demo.dashboard_core.accounts import AccountStore
from telegram_demo.dashboard_core.jobs import JobStore
from telegram_demo.longterm_watch import WatchManager


class EnableWalTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        path = Path(temp.name) / "locked.sqlite3"
        self.blocker = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.addCleanup(self.blocker.close)
        self.blocker.execute("CREATE TABLE fixture(value)")
        self.blocker.execute("BEGIN IMMEDIATE")
        self.conn = sqlite3.connect(path, timeout=5)
        self.addCleanup(self.conn.close)

    def test_busy_timeout_does_not_cover_wal_switch_but_helper_retries(self):
        from telegram_demo.sqlite_util import enable_wal

        started = time.monotonic()
        with self.assertRaisesRegex(sqlite3.OperationalError, "locked"):
            self.conn.execute("PRAGMA journal_mode=WAL")
        self.assertLess(time.monotonic() - started, 0.1)
        timer = threading.Timer(0.15, self.blocker.rollback)
        timer.start()
        try:
            started = time.monotonic()
            self.assertEqual(enable_wal(self.conn, timeout=5), "wal")
            self.assertGreaterEqual(time.monotonic() - started, 0.1)
        finally:
            timer.join()

    def test_locked_timeout_is_bounded(self):
        from telegram_demo.sqlite_util import enable_wal

        started = time.monotonic()
        with self.assertRaisesRegex(sqlite3.OperationalError, "locked"):
            enable_wal(self.conn, timeout=0.2)
        self.assertGreaterEqual(time.monotonic() - started, 0.19)
        self.assertLess(time.monotonic() - started, 1)

    def test_transaction_is_rejected_without_retry(self):
        from telegram_demo.sqlite_util import enable_wal

        self.conn.execute("BEGIN")
        with patch("telegram_demo.sqlite_util.time.sleep") as sleep:
            with self.assertRaisesRegex(sqlite3.Error, "(?i)transaction"):
                enable_wal(self.conn, timeout=5)
            sleep.assert_not_called()
        self.assertTrue(self.conn.in_transaction)

    def test_memory_mode(self):
        from telegram_demo.sqlite_util import enable_wal

        with closing(sqlite3.connect(":memory:")) as conn:
            self.assertEqual(enable_wal(conn, timeout=5), "memory")

    def test_retries_only_busy_and_locked_errors(self):
        from telegram_demo.sqlite_util import enable_wal

        conn = Mock(in_transaction=False)
        conn.execute.side_effect = [sqlite3.OperationalError("database is BUSY"),
                                    sqlite3.OperationalError("database is LOCKED"),
                                    Mock(fetchone=lambda: ("WAL",))]
        with patch("telegram_demo.sqlite_util.time.sleep") as sleep:
            self.assertEqual(enable_wal(conn, timeout=5), "wal")
            self.assertEqual(sleep.call_args_list, [call(0.005), call(0.01)])
        error = sqlite3.OperationalError("disk I/O error")
        conn.execute.reset_mock(side_effect=True)
        conn.execute.side_effect = error
        with patch("telegram_demo.sqlite_util.time.sleep") as sleep:
            with self.assertRaises(sqlite3.OperationalError) as raised:
                enable_wal(conn, timeout=5)
            self.assertIs(raised.exception, error)
            conn.execute.assert_called_once_with("PRAGMA journal_mode=WAL")
            sleep.assert_not_called()


class ConcurrentFirstOpenTests(unittest.TestCase):
    def check_concurrent_opens(self, factory, *, watch=False, rounds=5, thread_count=6):
        errors = []
        connect = sqlite3.connect

        class YieldingConnection(sqlite3.Connection):
            def execute(self, sql, parameters=()):
                if sql == "PRAGMA application_id" and threading.current_thread() is not threads[0]:
                    # Let one initializer commit between competing metadata reads.
                    time.sleep(0.01)
                return super().execute(sql, parameters)

        with tempfile.TemporaryDirectory() as temp:
            for round_number in range(rounds):
                path = Path(temp) / f"fresh-{round_number}.sqlite3"
                barrier = threading.Barrier(thread_count)

                def open_store():
                    try:
                        barrier.wait(timeout=5)
                        obj = factory(path)
                        if hasattr(obj, "close"):
                            obj.close()
                    except Exception:
                        errors.append(f"round {round_number}:\n{traceback.format_exc()}")

                threads = [threading.Thread(target=open_store) for _ in range(thread_count)]
                with patch.object(sqlite3, "connect", side_effect=lambda *args, **kwargs:
                                  connect(*args, **kwargs, factory=YieldingConnection)):
                    for thread in threads:
                        thread.start()
                    for thread in threads:
                        thread.join(timeout=10)
                self.assertFalse(any(thread.is_alive() for thread in threads))
                with closing(sqlite3.connect(path)) as conn:
                    self.assertEqual(conn.execute("PRAGMA journal_mode").fetchone()[0], "wal")
                    if watch:
                        columns = [row[1] for row in conn.execute("PRAGMA table_info(longterm_watches)")]
                        for name in ("last_reconciled_at", "retry_count", "last_tick_at",
                                     "interval_seconds", "auto_resume", "options_json"):
                            self.assertEqual(columns.count(name), 1)
        self.assertEqual(errors, [], "\n".join(errors))

    def test_database(self):
        self.check_concurrent_opens(storage.Database)

    def test_watch_manager(self):
        self.check_concurrent_opens(lambda path: WatchManager(path, run_workers=False), watch=True, rounds=10)

    def test_job_store(self):
        self.check_concurrent_opens(JobStore, rounds=3, thread_count=6)

    def test_account_store(self):
        self.check_concurrent_opens(AccountStore, rounds=3, thread_count=6)


class FirstOpenSnapshotTests(unittest.TestCase):
    def test_stale_empty_snapshot_repeats_initialisation_safely(self):
        connect = sqlite3.connect
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "collection.sqlite3"
            # WAL lets the winner commit while the loser holds its read snapshot.
            with closing(connect(path)) as conn:
                conn.execute("PRAGMA journal_mode=WAL")
            winner_schema = []
            winner_version = []
            initialisations = []
            winner_started = False

            def schema(conn):
                return [tuple(row) for row in conn.execute(
                    "SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name")]

            class LosingConnection(sqlite3.Connection):
                def execute(self, sql, parameters=()):
                    nonlocal winner_started
                    if sql == "PRAGMA application_id" and not winner_started:
                        winner_started = True
                        with storage.Database(path) as winner:
                            winner.save_payload({"posts": [
                                {"channel": "fixture", "message_id": "1", "text": "snapshotneedle"}]})
                            winner_schema.extend(schema(winner.conn))
                            winner_version.append(winner.conn.execute("PRAGMA user_version").fetchone()[0])
                    return super().execute(sql, parameters)

                def executescript(self, sql):
                    if storage.SCHEMA in sql:
                        initialisations.append(sql)
                    return super().executescript(sql)

            with patch.object(storage.sqlite3, "connect", side_effect=lambda *args, **kwargs:
                              connect(*args, **kwargs, factory=LosingConnection)):
                with storage.Database(path) as loser:
                    self.assertEqual(schema(loser.conn), winner_schema)
                    self.assertEqual(loser.conn.execute("PRAGMA user_version").fetchone()[0], winner_version[0])
                    self.assertEqual(winner_version[0], storage.SCHEMA_VERSION)
                    self.assertEqual(loser.conn.execute("PRAGMA application_id").fetchone()[0], storage.APPLICATION_ID)
                    self.assertEqual(len(loser.messages(keyword="snapshotneedle")), 1)
                    self.assertEqual(loser.stats()["runs"], 1)
                    if loser.conn.execute("SELECT 1 FROM sqlite_master WHERE name='messages_fts'").fetchone():
                        loser.conn.execute("INSERT INTO messages_fts(messages_fts,rank) VALUES('integrity-check',1)")
            self.assertEqual(len(initialisations), 2, "Both the winner and stale loser must initialise")


if __name__ == "__main__":
    unittest.main()
