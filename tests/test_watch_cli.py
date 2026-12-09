"""Durable CLI interoperability, temporary stores and offline connections only."""
from contextlib import closing, redirect_stdout, redirect_stderr
import fcntl
import io
from pathlib import Path
import signal
import sqlite3
import sys
import tempfile
import threading
import time
import traceback
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from telegram_demo import longterm_watch as lw, paths
from telegram_demo.cli import watch
from telegram_demo.storage import Database
try:
    from .test_longterm_watch import FakeClient, SINCE, message
except ImportError:  # unittest discover -s tests imports top-level modules
    from test_longterm_watch import FakeClient, SINCE, message


class WatchCliTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.database = self.root / "collection.sqlite3"
        self.store = self.root / "dashboard.sqlite3"
        self.sessions = self.root / "sessions"
        self.sessions.mkdir()
        with closing(sqlite3.connect(self.sessions / "tg_session.session")) as conn:
            conn.execute("CREATE TABLE sessions(auth_key BLOB)")
            conn.execute("INSERT INTO sessions VALUES (X'0102')")
            conn.commit()
        patcher = patch.multiple(paths, DATA_DIR=self.root, SESSIONS_DIR=self.sessions, JSON_DIR=self.root / "json")
        patcher.start()
        self.addCleanup(patcher.stop)
        with Database(self.database) as db:
            db.save_payload({"backend": "telegram", "profiles": [
                {"username": "fixture", "account_id": 10, "peer_type": "channel", "kind": "channel"}]})
            self.source_id = db.conn.execute("SELECT id FROM entities WHERE username='fixture'").fetchone()[0]
            run_id = db.conn.execute("SELECT MIN(id) FROM runs").fetchone()[0]
            db.conn.execute("INSERT INTO group_summaries VALUES(?,?,?,?,?)", (run_id, self.source_id, 0, "", "{}"))
            db.conn.commit()

    def cli(self, *args, **kwargs):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            result = watch.main(["--db", str(self.database), *args], **kwargs)
        return result, out.getvalue(), err.getvalue()

    def rows(self):
        manager = lw.WatchManager(self.store, run_workers=False)
        try:
            return manager.list(self.database.name)
        finally:
            manager.close()

    def add(self, source="@fixture", *extra):
        result = self.cli("add", source, "--since", SINCE.isoformat(), *extra)
        self.assertEqual(result[0], 0, result)
        return self.rows()[-1]

    def test_add_username_id_and_link_share_dashboard_filename(self):
        with patch.object(lw, "_connect", side_effect=AssertionError("management must not connect")):
            for source in ("@fixture", str(self.source_id), "https://t.me/fixture", "t.me/s/fixture"):
                row = self.add(source)
                self.assertEqual(row["source_id"], self.source_id)
                self.assertEqual(row["db"], self.database.name)
        with closing(sqlite3.connect(self.store)) as conn:
            self.assertEqual(conn.execute("SELECT DISTINCT session FROM longterm_watches").fetchall(), [("tg_session",)])
            self.assertEqual(conn.execute("SELECT DISTINCT desired FROM longterm_watches").fetchall(), [(1,)])

    def test_uncollected_and_ineligible_sources_exit_two(self):
        with Database(self.database) as db:
            run_id = db.conn.execute("SELECT MIN(id) FROM runs").fetchone()[0]
            for username, kind, peer, collected in (("candidate", "channel", "channel", False),
                                                     ("person", "user", "user", True),
                                                     ("robot", "bot", "channel", True)):
                eid = db._entity("telegram", username=username, kind=kind, peer_type=peer)
                if collected:
                    db.conn.execute("INSERT INTO group_summaries VALUES(?,?,?,?,?)", (run_id, eid, 0, "", "{}"))
            db.conn.commit()
        for source in ("@missing", "@candidate", "@person", "@robot", "99999"):
            code, _, err = self.cli("add", source, "--since", "now")
            self.assertEqual(code, 2)
            self.assertIn("python3 main.py api --channel @x --limit 1", err)

    def test_session_and_since_validation(self):
        for session in ("missing", "../tg_session", "tg_bot_session"):
            self.assertEqual(self.cli("add", "@fixture", "--since", "now", "--session", session)[0], 2)
        for since in ("yesterday", "2026-01-01", "2999-01-01T00:00:00Z"):
            self.assertEqual(self.cli("add", "@fixture", "--since", since)[0], 2)
        self.assertEqual(self.cli("add", "@fixture", "--since", "now", "--session", "tg_session")[0], 0)

    def test_list_pause_resume_prefix_delete_dry_run_and_yes(self):
        row = self.add()
        prefix = row["id"][:8]
        code, out, _ = self.cli("list")
        self.assertEqual(code, 0)
        for text in (prefix, "fixture", "queued/backfill", "collected_count", "last_message_at", "error"):
            self.assertIn(text, out)
        self.assertEqual(self.cli("list", "--db", str(self.database))[0], 0)
        self.assertEqual(self.cli("pause", prefix)[0], 0)
        self.assertEqual(self.rows()[0]["status"], "paused")
        self.assertEqual(self.cli("resume", prefix)[0], 0)
        self.assertEqual(self.rows()[0]["status"], "queued")
        self.assertIn("--yes", self.cli("delete", prefix)[1])
        self.assertEqual(len(self.rows()), 1)
        self.assertEqual(self.cli("delete", prefix, "--yes")[0], 0)
        self.assertEqual(self.rows(), [])
        with Database(self.database) as db:
            self.assertIsNotNone(db.conn.execute("SELECT id FROM entities WHERE id=?", (self.source_id,)).fetchone())

    def test_ambiguous_and_missing_prefixes(self):
        first, second = self.add(), self.add()
        with closing(sqlite3.connect(self.store)) as conn:
            conn.execute("UPDATE longterm_watches SET id=? WHERE id=?", ("a" * 32, first["id"]))
            conn.execute("UPDATE longterm_watches SET id=? WHERE id=?", ("a" * 31 + "b", second["id"]))
            conn.commit()
        for action in ("pause", "resume", "delete"):
            code, _, err = self.cli(action, "a")
            self.assertEqual(code, 2)
            self.assertIn("không rõ ràng", err)
            self.assertEqual(self.cli(action, "fff")[0], 2)

    def test_add_and_resume_report_runner_status(self):
        idle = ("[i] Chưa có runner nào đang chạy: dùng `python3 main.py watch run` "
                "(hoặc mở tab Theo dõi dài hạn trên dashboard) để bắt đầu thu.")
        elsewhere = "[i] Runner đang chạy ở tiến trình khác sẽ nhận lượt này trong vài giây."
        for held in (False, True):
            with self.subTest(lease_held=held), open(str(self.store) + ".watch-lock", "a") as lease:
                if held:
                    fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
                for command in ("add", "resume"):
                    with self.subTest(command=command):
                        if command == "add":
                            result = self.cli("add", "@fixture", "--since", "now")
                            row = self.rows()[-1]
                        else:
                            self.assertEqual(self.cli("pause", row["id"])[0], 0)
                            result = self.cli("resume", row["id"])
                        code, out, err = result
                        self.assertEqual(code, 0, err)
                        self.assertEqual(out.splitlines()[-1], elsewhere if held else idle)
                        self.assertEqual(out.count("[i]"), 1)
                        self.assertNotIn(idle if held else elsewhere, out)

    def test_run_elsewhere_and_management_with_lease_held(self):
        row = self.add()
        with open(str(self.store) + ".watch-lock", "a") as lease:
            fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
            factory = Mock(side_effect=AssertionError("must not connect"))
            code, out, _ = self.cli("run", connection_factory=factory)
            self.assertEqual(code, 0)
            self.assertIn("Dashboard", out)
            factory.assert_not_called()
            self.add()
            self.assertEqual(self.cli("pause", row["id"])[0], 0)
            self.assertEqual(self.cli("resume", row["id"])[0], 0)
            self.assertEqual(self.cli("delete", row["id"], "--yes")[0], 0)

    def test_dashboard_and_cli_manage_the_same_rows(self):
        from telegram_demo import dashboard_service as ds

        row = self.add()
        with patch.multiple(ds, DATA_DIR=self.root, SESSIONS_DIR=self.sessions, JSON_DIR=self.root / "json"):
            app = ds.DashboardApp(self.database)
            # Use the real store with no Telegram worker for both frontends.
            app._watches = lw.WatchManager(self.store, run_workers=False)
            try:
                self.assertEqual(app.watches(self.database.name)["items"][0]["id"], row["id"])
                created = app.create_watch({"db": self.database.name, "source_id": self.source_id,
                                            "since": SINCE.isoformat()})["watch"]
                code, out, _ = self.cli("list")
                self.assertEqual(code, 0)
                self.assertIn(created["id"][:8], out)
                self.assertEqual(self.cli("pause", created["id"][:8])[0], 0)
                items = app.watches(self.database.name)["items"]
                self.assertEqual(next(item for item in items if item["id"] == created["id"])["status"], "paused")
                app.change_watch(row["id"], "pause", {"db": self.database.name})
                self.assertEqual(next(item for item in self.rows() if item["id"] == row["id"])["status"], "paused")
            finally:
                app.close()

    def test_cli_resume_clears_running_managers_old_retry_deadline(self):
        row = self.add()
        client = FakeClient()
        client.failure = OSError("offline fixture")
        with patch.object(lw, "_typed_peer", side_effect=lambda kind, tid: (kind, tid)):
            runner = lw.WatchManager(self.store, auto_resume=True, database_name=self.database.name,
                                     connection_factory=lambda session: client, poll_seconds=0.02,
                                     backoff=lambda attempt: 900)
            try:
                deadline = time.monotonic() + 2
                while time.monotonic() < deadline:
                    if runner.list(self.database.name)[0]["error"] == "network_retry":
                        break
                    time.sleep(0.01)
                else:
                    self.fail("runner did not enter retry")
                client.failure = None
                self.assertEqual(self.cli("pause", row["id"])[0], 0)
                self.assertEqual(self.cli("resume", row["id"])[0], 0)
                deadline = time.monotonic() + 2
                while time.monotonic() < deadline:
                    resumed = runner.list(self.database.name)[0]
                    if resumed["status"] == "watching":
                        break
                    time.sleep(0.01)
                else:
                    self.fail("CLI resume was delayed by the runner's old retry deadline")
                self.assertEqual(resumed["retry_count"], 0)
                self.assertIsNone(resumed["retry_at"])
            finally:
                runner.close()

    def test_run_collects_then_sigint_closes_and_preserves_auto_resume(self):
        row = self.add()
        manager = lw.WatchManager(self.store, run_workers=False)
        try:
            with Database(self.database) as db:
                source = dict(db.conn.execute("SELECT * FROM entities WHERE id=?", (self.source_id,)).fetchone())
            other = manager.create(self.database, "other.sqlite3", source, SINCE.isoformat(), "tg_session")
        finally:
            manager.close()
        client = FakeClient()
        client.messages[10] = [message(1, seconds=1, text="x" * 200)]
        callbacks = {}
        previous = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM)}
        def install(sig, handler):
            callbacks[sig] = handler
            return previous[sig]
        thread_errors = []
        def interrupt():
            try:
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    if self.rows()[0]["collected_count"] == 1:
                        # Let the CLI print the updated count before the signal.
                        time.sleep(0.05)
                        return
                    time.sleep(0.01)
            except Exception:
                thread_errors.append(traceback.format_exc())
            finally:
                callbacks[signal.SIGINT](signal.SIGINT, None)
        timer = threading.Thread(target=interrupt)
        with patch.object(lw, "_typed_peer", side_effect=lambda kind, tid: (kind, tid)), \
                patch.object(watch.signal, "signal", side_effect=install):
            timer.start()
            code, out, err = self.cli("run", connection_factory=lambda session: client, snapshot_seconds=0.01)
            timer.join(timeout=6)
        self.assertEqual(thread_errors, [], "\n".join(thread_errors))
        self.assertEqual(code, 130, err)
        self.assertIn("collected_count=1", out)
        self.assertNotIn("x" * 81, out)
        self.assertGreater(client.disconnected, 0)
        with closing(sqlite3.connect(self.store)) as conn:
            state = conn.execute("SELECT desired,auto_resume,status FROM longterm_watches WHERE id=?", (row["id"],)).fetchone()
        self.assertEqual(state, (0, 1, "paused"))
        self.assertEqual(callbacks, previous)
        with closing(sqlite3.connect(self.store)) as conn:
            other_state = conn.execute("SELECT desired,auto_resume,status FROM longterm_watches WHERE id=?",
                                       (other["id"],)).fetchone()
        self.assertEqual(other_state, (1, 0, "queued"), "run and close must only affect the selected database")

    def test_idle_run_picks_up_external_add_then_sigterm(self):
        client = FakeClient()
        callbacks = {}
        previous = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM)}
        def install(sig, handler):
            callbacks[sig] = handler
            return previous[sig]
        thread_errors = []
        def external_add():
            try:
                deadline = time.monotonic() + 6
                while not self.store.exists() and time.monotonic() < deadline:
                    time.sleep(0.01)
                # The foreground runner owns the lease but has no work yet.
                time.sleep(0.05)
                manager = lw.WatchManager(self.store, run_workers=False)
                try:
                    with Database(self.database) as db:
                        source = dict(db.conn.execute("SELECT * FROM entities WHERE id=?", (self.source_id,)).fetchone())
                    manager.create(self.database, self.database.name, source, SINCE.isoformat(), "tg_session")
                finally:
                    manager.close()
                client.fetch_started.wait(5)
            except Exception:
                thread_errors.append(traceback.format_exc())
            finally:
                callbacks[signal.SIGTERM](signal.SIGTERM, None)
        worker = threading.Thread(target=external_add)
        with patch.object(lw, "_typed_peer", side_effect=lambda kind, tid: (kind, tid)), \
                patch.object(watch.signal, "signal", side_effect=install):
            worker.start()
            code, _, err = self.cli("run", connection_factory=lambda session: client, snapshot_seconds=0.01)
            worker.join(timeout=7)
        self.assertEqual(thread_errors, [], "\n".join(thread_errors))
        self.assertEqual(code, 0, err)
        self.assertTrue(client.fetch_started.is_set())
        self.assertGreater(client.disconnected, 0)


if __name__ == "__main__":
    unittest.main()
