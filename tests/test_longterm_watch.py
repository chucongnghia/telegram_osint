"""Only fake clients and temporary SQLite files; never Telegram/network/session IO."""
import asyncio
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from telegram_demo import longterm_watch as lw
from telegram_demo.storage import Database

UTC = timezone.utc
SINCE = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
Channel = type("Channel", (), {})
Chat = type("Chat", (), {})


def entity(tid=10, username="fixture", cls=Channel):
    result = cls()
    result.id, result.username, result.title = tid, username, "Fixture source"
    return result


def message(mid, *, seconds=0, text=None):
    return SimpleNamespace(id=mid, message=text if text is not None else f"message {mid}",
                           date=SINCE + timedelta(seconds=seconds))


class FloodWaitError(Exception):
    def __init__(self, seconds):
        self.seconds = seconds


class FakeClient:
    def __init__(self):
        self.entities = {10: entity(), 20: entity(20, "second")}
        self.messages = {10: [], 20: []}
        self.calls = []
        self.resolutions = []
        self.disconnected = 0
        self.fetch_started = threading.Event()
        self.block_fetch = False
        self.fetch_cancelled = threading.Event()
        self.failure = None
        self.fetch_active = 0
        self.max_fetch_active = 0

    async def get_entity(self, peer):
        self.resolutions.append(peer)
        if isinstance(peer, tuple):
            return self.entities[peer[1]]
        return next(value for value in self.entities.values() if value.username == peer)

    async def iter_messages(self, peer, **kwargs):
        self.calls.append((peer.id, kwargs))
        self.fetch_active += 1
        self.max_fetch_active = max(self.max_fetch_active, self.fetch_active)
        self.fetch_started.set()
        try:
            if self.failure is not None:
                raise self.failure
            if self.block_fetch:
                try:
                    await asyncio.Event().wait()
                except asyncio.CancelledError:
                    self.fetch_cancelled.set()
                    raise
            # Reverse history is oldest-first. Reversed source insertion order
            # deliberately prevents a fake that accidentally verifies its input.
            selected = sorted(self.messages[peer.id], key=lambda value: value.id)
            selected = [value for value in selected if value.id > kwargs["min_id"] and
                        ("offset_date" not in kwargs or value.date > kwargs["offset_date"])]
            for value in selected[:kwargs["limit"]]:
                await asyncio.sleep(0)
                yield value
        finally:
            self.fetch_active -= 1

    async def get_messages(self, peer, *, ids):
        return [next((m for m in self.messages[peer.id] if m.id == mid), None) for mid in ids]

    async def disconnect(self):
        self.disconnected += 1


class WatchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.store = self.root / "dashboard.sqlite3"
        self.database = self.root / "collection.sqlite3"
        self.source = {"id": 1, "namespace": "telegram", "peer_type": "channel",
                       "telegram_id": "10", "username": "fixture", "title": "Fixture source", "kind": "channel"}
        self.client = FakeClient()
        self.factory_calls = []
        self.managers = []
        self.peer_patch = patch.object(lw, "_typed_peer", side_effect=lambda kind, tid: (kind, tid))
        self.peer_patch.start()
        self.addCleanup(self.peer_patch.stop)
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(self.close_managers)
        with Database(self.database) as db:
            db.save_payload({"backend": "telegram", "profiles": [
                {"username": "fixture", "account_id": 10, "peer_type": "channel", "title": "Fixture source", "kind": "channel"},
                {"username": "second", "account_id": 20, "peer_type": "channel", "title": "Second source", "kind": "channel"}
            ]})

    def close_managers(self):
        for manager in self.managers:
            manager.close()

    def factory(self, session):
        self.factory_calls.append(session)
        return self.client

    def manager(self, **kwargs):
        manager = lw.WatchManager(self.store, connection_factory=self.factory,
                                  poll_seconds=kwargs.pop("poll_seconds", 0.02), **kwargs)
        self.managers.append(manager)
        return manager

    def create(self, manager, **kwargs):
        return manager.create(kwargs.pop("database", self.database), kwargs.pop("database_name", "collection"),
                              kwargs.pop("source", self.source), kwargs.pop("since", SINCE.isoformat()),
                              session=kwargs.pop("session", "auto-session"))

    def snapshot(self, manager, watch_id, db="collection"):
        return next(row for row in manager.list(db) if row["id"] == watch_id)

    def wait(self, predicate, description="condition", timeout=8):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            result = predicate()
            if result:
                return result
            time.sleep(0.005)
        self.fail(f"Timed out waiting for {description}")

    def watching(self, manager, watch_id, count=None, timeout=8):
        return self.wait(lambda: (row if row["status"] == "watching" and
                                 (count is None or row["collected_count"] == count) else None)
                         if (row := self.snapshot(manager, watch_id)) else None, "watching/stored count", timeout)

    def pause(self, manager, watch_id):
        manager.pause(watch_id, "collection")
        return self.wait(lambda: (row if row["status"] == "paused" else None)
                         if (row := self.snapshot(manager, watch_id)) else None, "paused")

    def test_lazy_empty_watch_has_no_phantom_progress(self):
        manager = self.manager()
        self.assertIsNone(manager._thread)
        self.assertEqual(self.factory_calls, [])
        self.assertEqual(manager.list("collection"), [])
        created = self.create(manager)
        self.assertEqual(created["status"], "queued")
        row = self.watching(manager, created["id"], 0)
        self.assertEqual(self.factory_calls, ["auto-session"])
        self.assertEqual(row["cursor"], 0)
        self.assertIsNone(row["last_message_at"])
        self.assertIsNone(row["last_message_id"])
        self.assertEqual(row["last_text"], "")
        self.assertEqual(row["db"], "collection")
        self.assertEqual(row["source_id"], 1)
        self.assertNotIn("session", row)
        _, options = self.client.calls[0]
        self.assertEqual(options, {"reverse": True, "min_id": 0, "limit": 100,
                                   "offset_date": SINCE - timedelta(seconds=1)})
        with Database(self.database) as db:
            self.assertEqual(db.stats()["messages"], 0)
        self.pause(manager, created["id"])

    def test_sender_falls_back_to_get_sender_once_per_id(self):
        person = SimpleNamespace(id=88, first_name="Minh", last_name="Tú")
        first = SimpleNamespace(id=600, message="one", date=SINCE, sender=None, sender_id=88,
                                get_sender=AsyncMock(return_value=person))
        second = SimpleNamespace(id=601, message="two", date=SINCE, sender=None, sender_id=88,
                                 get_sender=AsyncMock(return_value=person))
        broken = SimpleNamespace(id=602, message="three", date=SINCE, sender=None, sender_id=99,
                                 get_sender=AsyncMock(side_effect=RuntimeError("lookup failed")))
        self.client.messages[10] = [first, second, broken]
        manager = self.manager()
        created = self.create(manager)
        self.watching(manager, created["id"], 3)
        with Database(self.database) as db:
            authors = {int(record["message_id"]): record["author"]
                       for row in db.conn.execute("SELECT id FROM runs WHERE tool='longterm-watch' ORDER BY id")
                       for record in db.payload(row[0])["posts"]}
        self.assertEqual(authors, {600: "Minh Tú", 601: "Minh Tú", 602: ""})
        self.assertEqual(first.get_sender.await_count + second.get_sender.await_count, 1)
        self.pause(manager, created["id"])

    def test_sender_is_saved_with_each_message(self):
        signed = message(500, text="signed post")
        signed.post_author = "Thầy Bảy"
        member = message(501, text="member post")
        member.sender = SimpleNamespace(id=77, first_name="Hoàng", last_name="An")
        anonymous = message(502, text="anonymous group post")
        anonymous.sender = None
        self_post = message(503, text="channel self post")
        self_post.sender = entity()
        self.client.messages[10] = [signed, member, anonymous, self_post]
        manager = self.manager()
        created = self.create(manager)
        self.watching(manager, created["id"], 4)
        with Database(self.database) as db:
            authors = {int(record["message_id"]): record["author"]
                       for row in db.conn.execute("SELECT id FROM runs WHERE tool='longterm-watch' ORDER BY id")
                       for record in db.payload(row[0])["posts"]}
        self.assertEqual(authors, {500: "Thầy Bảy", 501: "Hoàng An", 502: "", 503: ""})
        self.pause(manager, created["id"])

    def test_each_saved_message_gets_heuristic_analysis(self):
        self.client.messages[10] = [message(600, text="hãy đốt nhà nó đi"),
                                    message(601, text="tin thường trong ngày")]
        manager = self.manager()
        created = self.create(manager)
        self.watching(manager, created["id"], 2)
        with Database(self.database) as db:
            rows = db.conn.execute(
                "SELECT m.message_id,a.score,a.level,a.analyzer_version FROM analyses a "
                "JOIN messages m ON m.id=a.message_id ORDER BY m.message_id").fetchall()
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0][0], "600")
        self.assertGreaterEqual(rows[0][1], 25)
        self.assertEqual(rows[0][2], "Suspicious")
        self.assertEqual(rows[0][3], lw.ANALYZER_VERSION)
        self.assertEqual(rows[1][1], 0)
        self.pause(manager, created["id"])

    def test_inclusive_same_date_oldest_first_bounded_backfill_then_poll(self):
        self.client.messages[10] = [message(400, seconds=1)] + [message(mid) for mid in range(205, 0, -1)]
        manager = self.manager()
        created = self.create(manager)
        row = self.watching(manager, created["id"], 206)
        self.assertEqual(row["cursor"], 400)
        self.assertEqual(row["last_text"], "message 400")
        self.assertTrue(all(call[1]["limit"] == 100 and call[1]["reverse"] for call in self.client.calls))
        self.assertEqual(self.client.calls[1][1]["min_id"], 100)
        self.assertNotIn("offset_date", self.client.calls[1][1])
        with Database(self.database) as db:
            batches = [db.payload(row[0])["posts"] for row in db.conn.execute(
                "SELECT id FROM runs WHERE tool='longterm-watch' ORDER BY id")]
            self.assertEqual([len(batch) for batch in batches], [100, 100, 6])
            ids = [int(record["message_id"]) for batch in batches for record in batch]
            self.assertEqual(ids, list(range(1, 206)) + [400])
            self.assertEqual(db.conn.execute("SELECT COUNT(*) FROM run_messages").fetchone()[0], 206)
        self.client.messages[10].append(message(401, seconds=3, text="actually persisted live"))
        row = self.watching(manager, created["id"], 207)
        self.assertEqual(row["last_text"], "actually persisted live")
        self.assertEqual(row["last_message_at"], (SINCE + timedelta(seconds=3)).isoformat())
        with Database(self.database) as db:
            self.assertEqual(db.messages(limit=1)[0]["text"], row["last_text"])
        self.pause(manager, created["id"])

    def test_pre_since_filter_and_no_model_or_media_calls(self):
        self.client.messages[10] = [message(1, seconds=-0.5), message(2, seconds=0)]
        manager = self.manager()
        with patch("telegram_demo.storage.persist_payload", side_effect=AssertionError("global CLI persistence forbidden")):
            created = self.create(manager)
            row = self.watching(manager, created["id"], 1)
        self.assertEqual(row["cursor"], 2)
        with Database(self.database) as db:
            saved = db.messages()
            self.assertEqual([item["message_id"] for item in saved], ["2"])
            self.assertEqual(saved[0]["pipeline_status"], {"collected": True, "downloaded": False})
            self.assertEqual(saved[0]["analysis"]["level"], "Normal", "local heuristic runs offline; no model call")
        self.pause(manager, created["id"])

    def test_pause_resume_cursor_duplicate_and_restart_no_network(self):
        self.client.messages[10] = [message(1), message(2)]
        manager = self.manager()
        created = self.create(manager)
        self.watching(manager, created["id"], 2)
        self.pause(manager, created["id"])
        self.client.messages[10].append(message(3))
        manager.resume(created["id"], "collection")
        row = self.watching(manager, created["id"], 3)
        self.assertEqual(row["cursor"], 3)
        # Simulate process exit with a persisted active state, after all writes stop.
        manager.close()
        with closing(sqlite3.connect(self.store)) as conn, conn:
            conn.execute("UPDATE longterm_watches SET status='backfill',desired=1")
        calls = len(self.factory_calls)
        restarted = self.manager()
        row = self.snapshot(restarted, created["id"])
        self.assertEqual((row["status"], row["phase"], row["error"]), ("paused", "interrupted", "interrupted"))
        self.assertIsNone(restarted._thread)
        self.assertEqual(len(self.factory_calls), calls)
        self.client.messages[10].append(message(4))
        restarted.resume(created["id"], "collection")
        row = self.watching(restarted, created["id"], 4)
        self.assertEqual(row["cursor"], 4)
        self.pause(restarted, created["id"])
        with Database(self.database) as db:
            self.assertEqual(db.stats()["messages"], 4)
            self.assertEqual(db.conn.execute("SELECT COUNT(*) FROM runs WHERE tool='longterm-watch'").fetchone()[0], 3)

    def test_tick_saves_three_messages_in_one_run(self):
        self.client.messages[10] = [message(1), message(2), message(3)]
        manager = self.manager()
        created = self.create(manager)
        row = self.watching(manager, created["id"], 3)
        self.pause(manager, created["id"])
        self.assertEqual(row["cursor"], 3)
        with Database(self.database) as db:
            runs = db.conn.execute("SELECT id FROM runs WHERE tool='longterm-watch'").fetchall()
            self.assertEqual(len(runs), 1)
            self.assertEqual([p["message_id"] for p in db.payload(runs[0][0])["posts"]], ["1", "2", "3"])

    def test_crash_between_data_commit_and_checkpoint_replays_same_run(self):
        self.client.messages[10] = [message(1), message(2), message(3, text="original saved text")]
        manager = self.manager()
        # Fail at the real boundary: save_payload committed, no receipt written.
        with patch.object(manager, "_receipt", side_effect=RuntimeError("simulate process loss")):
            created = self.create(manager)
            self.wait(lambda: self.snapshot(manager, created["id"])["status"] == "error")
        self.assertEqual(self.snapshot(manager, created["id"])["cursor"], 0)
        # Recovery must use saved posts even if Telegram's replay would differ.
        self.client.messages[10] = [message(3, text="edited but not saved")]
        manager.resume(created["id"], "collection")
        row = self.watching(manager, created["id"], 3)
        self.assertEqual((row["cursor"], row["last_text"]), (3, "original saved text"))
        self.pause(manager, created["id"])
        with Database(self.database) as db:
            self.assertEqual(db.stats()["messages"], 3)
            self.assertEqual(db.conn.execute("SELECT COUNT(*) FROM runs WHERE tool='longterm-watch'").fetchone()[0], 1)
        with closing(sqlite3.connect(self.store)) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM longterm_watch_receipts").fetchone()[0], 3)

    def test_pause_cancels_fetch_and_resume_rapidly_never_duplicate_worker(self):
        self.client.block_fetch = True
        manager = self.manager()
        created = self.create(manager)
        self.assertTrue(self.client.fetch_started.wait(2))
        thread = manager._thread
        row = manager.pause(created["id"], "collection")
        self.assertEqual(row["status"], "pausing")
        manager.resume(created["id"], "collection")
        self.assertTrue(self.client.fetch_cancelled.wait(2))
        self.wait(lambda: len(self.client.calls) >= 2)
        for _ in range(10):
            manager.resume(created["id"], "collection")
        self.assertIs(manager._thread, thread)
        self.assertEqual(self.client.max_fetch_active, 1)
        row = self.pause(manager, created["id"])
        self.assertEqual((row["collected_count"], row["cursor"]), (0, 0))

    def test_pause_during_save_is_pausing_until_commit_finishes(self):
        self.client.messages[10] = [message(1), message(2)]
        entered, release = threading.Event(), threading.Event()
        manager = self.manager()
        original = Database.save_payload
        def blocking(db, *args, **kwargs):
            if kwargs.get("tool") == "longterm-watch":
                entered.set()
                if not release.wait(3):
                    raise RuntimeError("test release timed out")
            return original(db, *args, **kwargs)
        with patch.object(Database, "save_payload", blocking):
            created = self.create(manager)
            try:
                self.assertTrue(entered.wait(2))
                row = manager.pause(created["id"], "collection")
                self.assertEqual(row["status"], "pausing")
                self.assertEqual(row["collected_count"], 0)
                self.assertEqual(self.snapshot(manager, created["id"])["status"], "pausing")
            finally:
                release.set()
            row = self.wait(lambda: (r if r["status"] == "paused" else None)
                            if (r := self.snapshot(manager, created["id"])) else None)
        self.assertEqual((row["collected_count"], row["cursor"]), (2, 2))
        with Database(self.database) as db:
            self.assertEqual({item["message_id"] for item in db.messages()}, {"1", "2"})
        manager.resume(created["id"], "collection")
        self.watching(manager, created["id"], 2)
        self.pause(manager, created["id"])

    def test_pause_discards_uncommitted_batch_and_refetches_on_resume(self):
        entered = threading.Event()
        original = self.client.iter_messages

        async def blocked_after_one(peer, **kwargs):
            yield message(1)
            # No write lock may span this network await.
            with Database(self.database) as db:
                db.conn.execute("BEGIN IMMEDIATE")
                db.conn.rollback()
            entered.set()
            await asyncio.Event().wait()

        self.client.messages[10] = [message(1), message(2)]
        self.client.iter_messages = blocked_after_one
        manager = self.manager()
        created = self.create(manager)
        self.assertTrue(entered.wait(2))
        row = self.pause(manager, created["id"])
        self.assertEqual((row["cursor"], row["collected_count"]), (0, 0))
        with Database(self.database) as db:
            self.assertEqual(db.stats()["messages"], 0)
        self.client.iter_messages = original
        manager.resume(created["id"], "collection")
        self.watching(manager, created["id"], 2)
        self.pause(manager, created["id"])

    def test_multiple_watches_share_one_serial_client_and_database_scope(self):
        manager = self.manager()
        other_db = self.root / "other.sqlite3"
        with Database(self.database) as db:
            db.backup(other_db)
        source2 = {**self.source, "id": 2, "telegram_id": "20", "username": "second"}
        self.client.messages[10] = [message(1)]
        self.client.messages[20] = [message(1, text="other database")]
        first = self.create(manager)
        second = self.create(manager, database=other_db, database_name="other", source=source2)
        self.watching(manager, first["id"], 1)
        self.wait(lambda: manager.list("other")[0]["collected_count"] == 1)
        self.assertEqual(manager.list("collection")[0]["id"], first["id"])
        for action in (manager.pause, manager.resume):
            with self.assertRaises(LookupError):
                action(second["id"], "collection")
        self.assertEqual(self.factory_calls, ["auto-session"])
        self.assertEqual(self.client.max_fetch_active, 1)
        self.pause(manager, first["id"])
        manager.pause(second["id"], "other")
        with Database(self.database) as db:
            self.assertEqual(db.messages()[0]["text"], "message 1")
        with Database(other_db) as db:
            self.assertEqual(db.messages()[0]["text"], "other database")

    def test_username_reassignment_or_peer_type_mismatch_fails_before_save(self):
        for replacement in (entity(99, "fixture"), entity(10, "fixture", Chat)):
            with self.subTest(replacement=type(replacement).__name__):
                self.client.entities[10] = replacement
                self.client.messages[replacement.id] = [message(1)]
                manager = self.manager()
                created = self.create(manager)
                row = self.wait(lambda: (r if r["status"] == "error" else None)
                                if (r := self.snapshot(manager, created["id"])) else None)
                self.assertEqual(row["error"], "source_identity_mismatch")
                self.assertEqual(row["collected_count"], 0)
                self.assertEqual(row["cursor"], 0)
                manager.close()
        with Database(self.database) as db:
            self.assertEqual(db.stats()["messages"], 0)

    def test_username_only_source_pins_identity_then_rejects_reassignment(self):
        with Database(self.database) as db, db.conn:
            db.conn.execute("UPDATE entities SET telegram_id=NULL WHERE id=1")
        manager = self.manager()
        self.client.messages[10] = [message(1)]
        created = self.create(manager, source={**self.source, "telegram_id": None})
        self.watching(manager, created["id"], 1)
        self.pause(manager, created["id"])
        with closing(sqlite3.connect(self.store)) as conn, conn:
            self.assertIn('"telegram_id": "10"', conn.execute("SELECT source_json FROM longterm_watches").fetchone()[0])
        self.client.entities[10] = entity(99)
        manager.resume(created["id"], "collection")
        self.wait(lambda: self.snapshot(manager, created["id"])["status"] == "error")
        self.assertEqual(self.snapshot(manager, created["id"])["collected_count"], 1)

    def test_failure_stops_without_retry_and_explicit_resume_recovers(self):
        self.client.failure = RuntimeError("api_hash=SECRET +84123456789 /private/session")
        manager = self.manager()
        created = self.create(manager)
        row = self.wait(lambda: (r if r["status"] == "error" else None)
                        if (r := self.snapshot(manager, created["id"])) else None)
        self.assertEqual(row["error"], "watch_failed")
        calls = len(self.client.calls)
        time.sleep(0.08)
        self.assertEqual(len(self.client.calls), calls)
        self.assertNotIn("SECRET", str(manager.list("collection")))
        self.client.failure = None
        self.client.messages[10] = [message(1)]
        manager.resume(created["id"], "collection")
        self.watching(manager, created["id"], 1)
        self.pause(manager, created["id"])

    def test_network_retry_recovers_and_clears_persisted_state(self):
        original = self.client.iter_messages
        attempts = []
        async def fail_once(peer, **kwargs):
            attempts.append(peer.id)
            if len(attempts) == 1:
                raise ConnectionError("SECRET connection reset")
            async for item in original(peer, **kwargs):
                yield item
        self.client.iter_messages = fail_once
        self.client.messages[10] = [message(1)]
        backoff = Mock(return_value=0.2)
        manager = self.manager(backoff=backoff)
        created = self.create(manager)
        row = self.wait(lambda: (r if r["error"] == "network_retry" else None)
                        if (r := self.snapshot(manager, created["id"])) else None)
        self.assertEqual((row["status"], row["retry_count"]), ("queued", 1))
        self.assertGreater(datetime.fromisoformat(row["retry_at"]), datetime.now(UTC))
        with manager._lock:
            self.assertEqual(manager._row(created["id"], "collection")["desired"], 1)
        self.wait(lambda: self.client.disconnected >= 1)
        self.assertNotIn("SECRET", str(row))
        row = self.watching(manager, created["id"], 1)
        self.wait(lambda: self.snapshot(manager, created["id"])["retry_count"] == 0)
        row = self.snapshot(manager, created["id"])
        self.assertIsNone(row["error"])
        self.assertIsNone(row["retry_at"])
        backoff.assert_called_once_with(1)
        self.assertEqual(self.factory_calls, ["auto-session", "auto-session"])
        with Database(self.database) as db:
            self.assertEqual(db.stats()["messages"], 1)
        # A later outage starts at attempt one again, including live polling.
        self.client.failure = ConnectionError("another SECRET reset")
        self.wait(lambda: self.snapshot(manager, created["id"])["error"] == "network_retry")
        self.assertEqual(self.snapshot(manager, created["id"])["retry_count"], 1)
        self.client.failure = None
        self.watching(manager, created["id"], 1)
        self.assertIsNone(self.snapshot(manager, created["id"])["error"])
        self.pause(manager, created["id"])

    def test_network_retry_exhausted_after_twenty_failures(self):
        self.client.failure = ConnectionError("SECRET")
        backoff = Mock(return_value=0)
        manager = self.manager(backoff=backoff)
        created = self.create(manager)
        self.wait(lambda: self.snapshot(manager, created["id"])["status"] == "error")
        row = self.snapshot(manager, created["id"])
        self.assertEqual((row["error"], row["retry_count"]), ("network_retry_exhausted", 20))
        self.assertIsNone(row["retry_at"])
        self.assertEqual(len(self.client.calls), 20)
        self.assertEqual(backoff.call_count, 19)
        with manager._lock:
            stored = manager._row(created["id"], "collection")
            self.assertEqual((stored["desired"], stored["auto_resume"]), (0, 0))
        self.client.failure = None
        manager.resume(created["id"], "collection")
        self.watching(manager, created["id"], 0)
        self.assertEqual(self.snapshot(manager, created["id"])["retry_count"], 0)
        self.pause(manager, created["id"])

    def test_network_backoff_pause_delete_and_other_watch_are_immediate(self):
        original = self.client.iter_messages
        async def fail_one(peer, **kwargs):
            if peer.id == 10:
                raise TimeoutError("SECRET")
            async for item in original(peer, **kwargs):
                yield item
        self.client.iter_messages = fail_one
        manager = self.manager(backoff=lambda attempt: 900)
        first = self.create(manager)
        self.wait(lambda: self.snapshot(manager, first["id"])["error"] == "network_retry")
        self.client.messages[20] = [message(1)]
        second = self.create(manager, source={**self.source, "id": 2, "telegram_id": "20", "username": "second"})
        self.watching(manager, second["id"], 1)
        started = time.monotonic()
        row = self.pause(manager, first["id"])
        self.assertLess(time.monotonic() - started, 0.5)
        self.assertIsNone(row["retry_at"])
        with manager._lock:
            self.assertEqual(manager._row(first["id"], "collection")["desired"], 0)
        manager.resume(first["id"], "collection")
        self.wait(lambda: self.snapshot(manager, first["id"])["error"] == "network_retry")
        started = time.monotonic()
        manager.delete(first["id"], "collection")
        self.assertLess(time.monotonic() - started, 0.5)
        self.assertNotIn(first["id"], manager._retry_counts)
        self.pause(manager, second["id"])

    def test_transient_classification_and_backoff_bounds(self):
        for name in ("ServerError", "TimedOutTimeoutError", "RpcCallFailError", "ConnectionResetError"):
            with self.subTest(name=name):
                self.assertTrue(lw._transient(type(name, (Exception,), {})("SECRET")))
        for exc in (OSError(), ConnectionError(), TimeoutError(), asyncio.TimeoutError()):
            self.assertTrue(lw._transient(exc))
        for name in ("FloodTestPhoneWaitError", "AuthKeyConnectionError", "UnauthorizedTimeoutError",
                     "SessionRevokedError", "UserDeactivatedError"):
            with self.subTest(name=name):
                self.assertFalse(lw._transient(type(name, (OSError,), {})("SECRET")))
        self.assertFalse(lw._transient(type("UnknownError", (Exception,), {})("SECRET")))
        for code in ("client_unavailable", "credentials_unavailable", "session_unavailable", "session_unauthorized"):
            self.assertFalse(lw._transient(RuntimeError(code)))
        self.assertFalse(lw._transient(lw._SourceMismatch()))
        self.assertFalse(lw._transient(lw._SourceUnavailable()))
        with patch.object(lw.random, "uniform", return_value=1):
            self.assertEqual([lw._backoff(n) for n in range(1, 12)],
                             [5, 10, 20, 40, 80, 160, 320, 640, 900, 900, 900])
        for jitter in (0.8, 1.2):
            with patch.object(lw.random, "uniform", return_value=jitter):
                self.assertEqual(lw._backoff(1), 5 * jitter)
                self.assertLessEqual(lw._backoff(19), 900)

    def test_source_unavailable_is_permanent_without_network_retry(self):
        self.client.failure = lw._SourceUnavailable("SECRET")
        backoff = Mock()
        manager = self.manager(backoff=backoff)
        created = self.create(manager)
        self.wait(lambda: self.snapshot(manager, created["id"])["status"] == "error")
        row = self.snapshot(manager, created["id"])
        self.assertEqual(row["error"], "source_unavailable")
        self.assertEqual(len(self.client.calls), 1)
        self.assertIsNone(row["retry_at"])
        with manager._lock:
            self.assertEqual(manager._row(created["id"], "collection")["desired"], 0)
        backoff.assert_not_called()

    def test_flood_reports_retry_but_does_not_block_other_watches_or_pause(self):
        original_iter = self.client.iter_messages
        async def flood_one(peer, **kwargs):
            if peer.id == 10:
                raise FloodWaitError(3600)
            async for item in original_iter(peer, **kwargs):
                yield item
        self.client.iter_messages = flood_one
        manager = self.manager()
        first = self.create(manager)
        row = self.wait(lambda: (r if r["error"] == "flood_wait" else None)
                        if (r := self.snapshot(manager, first["id"])) else None)
        self.assertGreater(datetime.fromisoformat(row["retry_at"]), datetime.now(UTC) + timedelta(minutes=59))
        second = self.create(manager, source={**self.source, "id": 2, "telegram_id": "20", "username": "second"})
        self.client.messages[20] = [message(1)]
        self.watching(manager, second["id"], 1)
        started = time.monotonic()
        self.pause(manager, first["id"])
        self.assertLess(time.monotonic() - started, 0.5)
        self.pause(manager, second["id"])
        self.assertIsNone(self.snapshot(manager, first["id"])["retry_at"])

    def test_data_save_failure_does_not_advance_checkpoint(self):
        self.client.messages[10] = [message(1)]
        manager = self.manager()
        with patch.object(Database, "save_payload", side_effect=sqlite3.OperationalError("disk full SECRET")):
            created = self.create(manager)
            row = self.wait(lambda: (r if r["status"] == "error" else None)
                            if (r := self.snapshot(manager, created["id"])) else None)
        self.assertEqual((row["cursor"], row["collected_count"], row["last_text"]), (0, 0, ""))
        manager.resume(created["id"], "collection")
        self.watching(manager, created["id"], 1)
        self.pause(manager, created["id"])

    def test_each_watch_counts_same_saved_message_once(self):
        manager = self.manager()
        self.client.messages[10] = [message(1)]
        first = self.create(manager)
        second = self.create(manager)
        self.watching(manager, first["id"], 1)
        self.watching(manager, second["id"], 1)
        self.pause(manager, first["id"])
        self.pause(manager, second["id"])
        for watch in (first, second):
            manager.resume(watch["id"], "collection")
            self.watching(manager, watch["id"], 1)
            self.pause(manager, watch["id"])
        with Database(self.database) as db:
            self.assertEqual(db.stats()["messages"], 1)
            self.assertEqual(db.conn.execute("SELECT COUNT(*) FROM run_messages").fetchone()[0], 2)
        with closing(sqlite3.connect(self.store)) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM longterm_watch_receipts").fetchone()[0], 2)

    def test_close_interrupts_stalled_fetch_and_restart_remains_offline(self):
        manager = self.manager()
        self.client.block_fetch = True
        created = self.create(manager)
        self.assertTrue(self.client.fetch_started.wait(2))
        started = time.monotonic()
        manager.close()
        self.assertLess(time.monotonic() - started, 0.5)
        self.assertTrue(self.client.fetch_cancelled.is_set())
        self.assertFalse(manager._thread.is_alive())
        calls = len(self.factory_calls)
        restarted = self.manager()
        row = self.snapshot(restarted, created["id"])
        self.assertEqual((row["status"], row["cursor"], row["collected_count"]), ("paused", 0, 0))
        self.assertEqual(len(self.factory_calls), calls)

    def test_restart_auto_resumes_only_interrupted_active_watches(self):
        self.client.messages[10] = [message(1)]
        manager = self.manager()
        active, paused = self.create(manager), self.create(manager)
        self.watching(manager, active["id"], 1)
        self.watching(manager, paused["id"], 1)
        self.pause(manager, paused["id"])
        manager.close()
        with closing(sqlite3.connect(self.store)) as conn:
            flags = dict(conn.execute("SELECT id,auto_resume FROM longterm_watches"))
        self.assertEqual(flags, {active["id"]: 1, paused["id"]: 0})
        calls = len(self.factory_calls)
        offline = self.manager()
        self.assertTrue(all(row["status"] == "paused" for row in offline.list("collection")))
        self.assertIsNone(offline._thread)
        self.assertEqual(len(self.factory_calls), calls)
        offline.close()
        self.client.messages[10].append(message(2))
        restarted = self.manager(auto_resume=True)
        self.watching(restarted, active["id"], 2)
        self.assertEqual(self.snapshot(restarted, paused["id"])["status"], "paused")
        self.assertEqual(self.snapshot(restarted, paused["id"])["collected_count"], 1)
        self.pause(restarted, active["id"])
        restarted.close()
        calls = len(self.factory_calls)
        again = self.manager(auto_resume=True)
        self.assertIsNone(again._thread)
        self.assertEqual(len(self.factory_calls), calls)

    def test_restart_crash_active_row_is_auto_resumed(self):
        manager = self.manager()
        with patch.object(manager, "_start"):
            created = self.create(manager)
        # Close the SQLite handle without lifecycle updates, as in process loss.
        manager._closed = True
        manager._store.close()
        self.client.messages[10] = [message(1)]
        restarted = self.manager(auto_resume=True)
        self.watching(restarted, created["id"], 1)
        self.pause(restarted, created["id"])

    def test_restart_auto_resume_validates_source_and_database_offline(self):
        manager = self.manager()
        with patch.object(manager, "_start"):
            missing_database = self.create(manager, database=self.root / "missing.sqlite3")
            missing_source = self.create(manager)
            mismatch = self.create(manager, source={**self.source, "id": 2, "telegram_id": "20"})
        manager.close()
        with Database(self.database) as db, db.conn:
            db.delete_source(1)
            db.conn.execute("UPDATE entities SET peer_type='chat' WHERE id=2")
        restarted = self.manager(auto_resume=True)
        for watch, error in ((missing_database, "source_unavailable"), (missing_source, "source_unavailable"),
                             (mismatch, "source_identity_mismatch")):
            row = self.snapshot(restarted, watch["id"])
            self.assertEqual((row["status"], row["error"]), ("paused", error))
            with restarted._lock:
                stored = restarted._row(watch["id"], "collection")
                self.assertEqual((stored["desired"], stored["auto_resume"]), (0, 0))
            # Manual resume shares the same validation and stays offline too.
            row = restarted.resume(watch["id"], "collection")
            self.assertEqual((row["status"], row["error"]), ("paused", error))
        self.assertIsNone(restarted._thread)
        self.assertEqual(self.factory_calls, [])
        self.assertFalse((self.root / "missing.sqlite3").exists())

    def test_explicit_pause_of_interrupted_watch_clears_auto_resume(self):
        manager = self.manager()
        with patch.object(manager, "_start"):
            created = self.create(manager)
        manager.close()
        offline = self.manager()
        self.pause(offline, created["id"])
        offline.close()
        restarted = self.manager(auto_resume=True)
        self.assertEqual(self.snapshot(restarted, created["id"])["status"], "paused")
        self.assertIsNone(restarted._thread)
        self.assertEqual(self.factory_calls, [])

    def test_restart_preserves_transient_retry_count_and_errors_stay_offline(self):
        self.client.failure = ConnectionError("SECRET")
        manager = self.manager(backoff=lambda attempt: 900)
        active = self.create(manager)
        self.wait(lambda: self.snapshot(manager, active["id"])["retry_count"] == 1)
        manager.close()
        restarted = self.manager(auto_resume=True, backoff=lambda attempt: 0)
        self.wait(lambda: self.snapshot(restarted, active["id"])["status"] == "error")
        self.assertEqual(self.snapshot(restarted, active["id"])["retry_count"], 20)
        self.assertEqual(len(self.client.calls), 20)
        restarted.close()
        calls = len(self.factory_calls)
        offline = self.manager(auto_resume=True)
        self.assertEqual(self.snapshot(offline, active["id"])["error"], "network_retry_exhausted")
        self.assertIsNone(offline._thread)
        self.assertEqual(len(self.factory_calls), calls)

    def test_existing_watch_store_migrates_retry_and_auto_resume_columns(self):
        with closing(sqlite3.connect(self.store)) as conn, conn:
            conn.execute("""CREATE TABLE longterm_watches (
                id TEXT PRIMARY KEY, database_path TEXT NOT NULL, database_name TEXT NOT NULL,
                source_json TEXT NOT NULL, since TEXT NOT NULL, session TEXT NOT NULL,
                status TEXT NOT NULL, phase TEXT NOT NULL, desired INTEGER NOT NULL,
                started_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                last_message_at TEXT, last_message_id INTEGER, last_text TEXT NOT NULL DEFAULT '',
                collected_count INTEGER NOT NULL DEFAULT 0, cursor INTEGER NOT NULL DEFAULT 0,
                error TEXT, retry_at TEXT)""")
            conn.execute("""INSERT INTO longterm_watches
                (id,database_path,database_name,source_json,since,session,status,phase,
                 desired,started_at,updated_at,collected_count,cursor)
                VALUES(?,?,?,?,?,?,'paused','watching',0,?,?,2,7)""",
                         ("legacy", str(self.database), "collection", json.dumps(self.source),
                          SINCE.isoformat(), "legacy-session", SINCE.isoformat(), SINCE.isoformat()))
        manager = self.manager()
        with closing(sqlite3.connect(self.store)) as conn:
            columns = {row[1]: row for row in conn.execute("PRAGMA table_info(longterm_watches)")}
        self.assertEqual(columns["retry_count"][3], 0)  # Nullable for old rows.
        self.assertEqual(columns["auto_resume"][3:5], (1, "0"))
        legacy = self.snapshot(manager, "legacy")
        self.assertEqual((legacy["status"], legacy["cursor"], legacy["collected_count"]), ("paused", 7, 2))
        self.assertIsNone(legacy["retry_count"])
        created = self.create(manager)
        self.watching(manager, created["id"], 0)
        self.pause(manager, created["id"])
        manager.close()
        restarted = self.manager(auto_resume=True)
        self.assertEqual(self.snapshot(restarted, created["id"])["retry_count"], 0)
        self.assertIsNone(restarted._thread)

    def test_flood_retries_only_after_reported_time_then_saves(self):
        manager = self.manager()
        self.client.failure = FloodWaitError(1)
        self.client.messages[10] = [message(1)]
        created = self.create(manager)
        self.wait(lambda: self.snapshot(manager, created["id"])["error"] == "flood_wait")
        calls = len(self.client.calls)
        self.assertEqual(self.snapshot(manager, created["id"])["collected_count"], 0)
        self.client.failure = None
        time.sleep(0.05)
        self.assertEqual(len(self.client.calls), calls)
        row = self.watching(manager, created["id"], 1)
        self.assertIsNone(row["error"])
        self.assertIsNone(row["retry_at"])
        self.pause(manager, created["id"])

    def test_failed_disconnect_never_opens_second_client(self):
        manager = self.manager()
        first = self.create(manager)
        self.watching(manager, first["id"], 0)
        async def broken_disconnect():
            raise RuntimeError("session path SECRET")
        self.client.disconnect = broken_disconnect
        second = self.create(manager, session="another-session")
        self.wait(lambda: self.snapshot(manager, second["id"])["status"] == "error")
        self.wait(lambda: self.snapshot(manager, first["id"])["status"] == "error")
        self.assertEqual(self.factory_calls, ["auto-session"])
        self.assertNotIn("SECRET", str(manager.list("collection")))

    def test_removed_database_and_source_fail_before_connecting(self):
        manager = self.manager()
        missing = self.root / "removed.sqlite3"
        created = self.create(manager, database=missing)
        self.wait(lambda: self.snapshot(manager, created["id"])["status"] == "error")
        self.assertEqual(self.snapshot(manager, created["id"])["error"], "source_unavailable")
        self.assertFalse(missing.exists())
        with Database(self.database) as db:
            db.delete_source(1)
        removed = self.create(manager)
        self.wait(lambda: self.snapshot(manager, removed["id"])["status"] == "error")
        self.assertEqual(self.snapshot(manager, removed["id"])["error"], "source_unavailable")
        self.assertEqual(self.factory_calls, [])
        with Database(self.database) as db:
            self.assertEqual(db.stats()["messages"], 0)
            self.assertIsNone(db.conn.execute("SELECT 1 FROM entities WHERE id=1").fetchone())

    def test_source_deleted_during_fetch_is_not_recreated_by_save(self):
        started, release = threading.Event(), threading.Event()
        async def pending(peer, **kwargs):
            started.set()
            while not release.is_set():
                await asyncio.sleep(0.005)
            yield message(1)
        self.client.iter_messages = pending
        manager = self.manager()
        created = self.create(manager)
        self.assertTrue(started.wait(2))
        try:
            with Database(self.database) as db:
                db.delete_source(1)
        finally:
            release.set()
        self.wait(lambda: self.snapshot(manager, created["id"])["status"] == "error")
        self.assertEqual(self.snapshot(manager, created["id"])["collected_count"], 0)
        with Database(self.database) as db:
            self.assertEqual(db.stats()["messages"], 0)
            self.assertIsNone(db.conn.execute("SELECT 1 FROM entities WHERE telegram_id='10'").fetchone())

    def test_photo_video_metadata_is_saved_without_downloading(self):
        photo, video = message(1, text=""), message(2, text="")
        photo.photo, video.video = object(), object()
        self.client.messages[10] = [photo, video]
        manager = self.manager()
        created = self.create(manager)
        self.watching(manager, created["id"], 2)
        self.pause(manager, created["id"])
        with Database(self.database) as db:
            saved = {int(item["message_id"]): item for item in db.messages()}
        self.assertEqual(saved[1]["media_types"], ["photo"])
        self.assertEqual(saved[2]["media_types"], ["video"])
        self.assertTrue(saved[1]["has_photo"])
        self.assertTrue(saved[2]["has_video"])
        for item in saved.values():
            self.assertTrue(item["has_media"])
            self.assertEqual(item["media_count"], 1)
            self.assertFalse(item["pipeline_status"]["downloaded"])

    def test_delete_paused_preserves_collection_and_receipts_of_other_watch_after_restart(self):
        photo = message(1)
        photo.photo = object()
        media = self.root / "retained-photo.jpg"
        media.write_bytes(b"existing collected media")
        self.client.messages[10] = [photo]
        manager = self.manager()
        first, second = self.create(manager), self.create(manager)
        for watch in (first, second):
            self.watching(manager, watch["id"], 1)
            self.pause(manager, watch["id"])
        with closing(sqlite3.connect(self.database)) as conn:
            before = list(conn.iterdump())
        calls = len(self.factory_calls)
        with patch.object(manager, "_factory", side_effect=AssertionError("delete must stay offline")):
            self.assertEqual(manager.delete(first["id"], "collection"), {"deleted": True, "id": first["id"]})
        self.assertEqual(len(self.factory_calls), calls)
        self.assertEqual(media.read_bytes(), b"existing collected media")
        with closing(sqlite3.connect(self.database)) as conn:
            self.assertEqual(list(conn.iterdump()), before)
        with closing(sqlite3.connect(self.store)) as conn:
            self.assertEqual(conn.execute("SELECT watch_id FROM longterm_watch_receipts").fetchall(), [(second["id"],)])
            self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertNotIn(first["id"], manager._due)
        manager.close()
        restarted = self.manager()
        self.assertEqual([row["id"] for row in restarted.list("collection")], [second["id"]])
        self.assertIsNone(restarted._thread)
        with self.assertRaises(LookupError):
            restarted.resume(first["id"], "collection")
        self.assertEqual(len(self.factory_calls), calls)

    def test_delete_error_without_existing_source_or_collection_database(self):
        manager = self.manager()
        missing = self.root / "missing.sqlite3"
        first = self.create(manager, database=missing)
        self.wait(lambda: self.snapshot(manager, first["id"])["status"] == "error")
        with Database(self.database) as db:
            db.delete_source(1)
        second = self.create(manager)
        self.wait(lambda: self.snapshot(manager, second["id"])["status"] == "error")
        for watch in (first, second):
            manager.delete(watch["id"], "collection")
        self.assertEqual(manager.list("collection"), [])
        self.assertEqual(self.factory_calls, [])
        self.assertFalse(missing.exists())
        with Database(self.database) as db:
            self.assertIsNone(db.conn.execute("SELECT 1 FROM entities WHERE id=1").fetchone())

    def test_delete_queued_stale_scheduler_row_does_not_cancel_other_watch(self):
        manager = self.manager()
        self.client.block_fetch = True
        self.client.messages[20] = [message(1)]
        with patch.object(manager, "_start"):
            first = self.create(manager)
            queued = self.create(manager)
            third = self.create(manager, source={**self.source, "id": 2, "telegram_id": "20", "username": "second"})
        manager._start()
        self.assertTrue(self.client.fetch_started.wait(2))
        try:
            with self.assertRaises(LookupError):
                manager.delete(first["id"], "wrong-db")
            manager.delete(queued["id"], "collection")
            self.assertEqual(manager._current, first["id"])
            self.assertFalse(self.client.fetch_cancelled.is_set())
        finally:
            self.client.block_fetch = False
            self.pause(manager, first["id"])
        self.watching(manager, third["id"], 1)
        self.pause(manager, third["id"])
        self.assertNotIn(queued["id"], [row["id"] for row in manager.list("collection")])
        self.assertEqual(self.client.max_fetch_active, 1)

    def test_delete_cancels_current_blocked_fetch_without_new_client(self):
        self.client.block_fetch = True
        manager = self.manager()
        created = self.create(manager)
        self.assertTrue(self.client.fetch_started.wait(2))
        manager.delete(created["id"], "collection")
        self.assertTrue(self.client.fetch_cancelled.is_set())
        self.assertEqual(self.client.fetch_active, 0)
        self.assertEqual(manager.list("collection"), [])
        self.assertEqual(self.factory_calls, ["auto-session"])
        with Database(self.database) as db:
            self.assertEqual(db.stats()["messages"], 0)

    def test_delete_waits_for_commit_and_receipt_excludes_resume_then_other_watch_continues(self):
        self.client.messages[10] = [message(1), message(2)]
        self.client.messages[20] = [message(1)]
        entered, release = threading.Event(), threading.Event()
        manager = self.manager()
        original = Database.save_payload
        outcomes, errors = [], []
        def blocking(db, *args, **kwargs):
            result = original(db, *args, **kwargs)
            if kwargs.get("tool") == "longterm-watch" and not entered.is_set():
                # Data is durable, but _save has not published its FK receipt.
                entered.set()
                if not release.wait(5):
                    raise RuntimeError("test release timed out")
            return result
        def remove(watch_id):
            try:
                outcomes.append(manager.delete(watch_id, "collection"))
            except Exception as exc:
                errors.append(exc)
        with patch.object(Database, "save_payload", blocking):
            first = self.create(manager)
            self.assertTrue(entered.wait(2))
            second = self.create(manager, source={**self.source, "id": 2, "telegram_id": "20", "username": "second"})
            deleter = threading.Thread(target=remove, args=(first["id"],))
            deleter.start()
            try:
                self.wait(lambda: self.snapshot(manager, first["id"])["status"] == "pausing")
                self.assertTrue(deleter.is_alive())
                self.assertEqual(self.snapshot(manager, first["id"])["collected_count"], 0)
                with closing(sqlite3.connect(self.database)) as conn:
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0], 2)
                with closing(sqlite3.connect(self.store)) as conn:
                    self.assertEqual(conn.execute("SELECT COUNT(*) FROM longterm_watch_receipts").fetchone()[0], 0)
                with self.assertRaises(RuntimeError):
                    manager.resume(first["id"], "collection")
                with self.assertRaises(RuntimeError):
                    manager.delete(first["id"], "collection")
                self.assertEqual(manager.pause(first["id"], "collection")["status"], "pausing")
            finally:
                release.set()
                deleter.join(3)
        self.assertFalse(deleter.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(outcomes, [{"deleted": True, "id": first["id"]}])
        self.watching(manager, second["id"], 1)
        self.pause(manager, second["id"])
        with Database(self.database) as db:
            self.assertEqual(sorted((item["chat_id"], item["message_id"]) for item in db.messages()),
                             [(10, "1"), (10, "2"), (20, "1")])
        with closing(sqlite3.connect(self.store)) as conn:
            self.assertEqual(conn.execute("SELECT watch_id FROM longterm_watch_receipts").fetchall(), [(second["id"],)])
            self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertTrue(manager._thread.is_alive())

    def test_delete_timeout_fails_closed_and_retry_waits_for_original_writer(self):
        self.client.messages[10] = [message(1)]
        entered, release = threading.Event(), threading.Event()
        manager = self.manager()
        original = Database.save_payload
        def blocking(db, *args, **kwargs):
            if kwargs.get("tool") == "longterm-watch":
                entered.set()
                if not release.wait(5):
                    raise RuntimeError("test release timed out")
            return original(db, *args, **kwargs)
        with patch.object(Database, "save_payload", blocking), patch.object(lw, "_DELETE_TIMEOUT_SECONDS", 0.03):
            created = self.create(manager)
            try:
                self.assertTrue(entered.wait(2))
                with self.assertRaisesRegex(RuntimeError, "still pausing"):
                    manager.delete(created["id"], "collection")
                self.assertEqual(self.snapshot(manager, created["id"])["status"], "pausing")
                with manager._lock:
                    self.assertEqual(manager._row(created["id"], "collection")["desired"], 0)
            finally:
                release.set()
            self.pause(manager, created["id"])
        manager.delete(created["id"], "collection")
        self.assertEqual(manager.list("collection"), [])
        with Database(self.database) as db:
            self.assertEqual(db.stats()["messages"], 1)
        with closing(sqlite3.connect(self.store)) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM longterm_watch_receipts").fetchone()[0], 0)

    def test_close_during_pending_delete_fails_closed_without_closed_store_access(self):
        self.client.messages[10] = [message(1)]
        entered, release = threading.Event(), threading.Event()
        manager = self.manager()
        original = Database.save_payload
        errors = []
        def blocking(db, *args, **kwargs):
            if kwargs.get("tool") == "longterm-watch":
                entered.set()
                if not release.wait(5):
                    raise RuntimeError("test release timed out")
            return original(db, *args, **kwargs)
        def remove(watch_id):
            try:
                manager.delete(watch_id, "collection")
            except Exception as exc:
                errors.append(exc)
        with patch.object(Database, "save_payload", blocking):
            created = self.create(manager)
            self.assertTrue(entered.wait(2))
            deleter = threading.Thread(target=remove, args=(created["id"],))
            deleter.start()
            closer = None
            try:
                self.wait(lambda: self.snapshot(manager, created["id"])["status"] == "pausing")
                closer = threading.Thread(target=manager.close)
                closer.start()
                deleter.join(2)
                self.assertFalse(deleter.is_alive())
                self.assertEqual(len(errors), 1)
                self.assertIsInstance(errors[0], RuntimeError)
                self.assertIn("closed", str(errors[0]))
                self.assertTrue(closer.is_alive())
            finally:
                release.set()
                deleter.join(3)
                if closer is not None:
                    closer.join(3)
        restarted = self.manager()
        self.assertEqual(self.snapshot(restarted, created["id"])["status"], "paused")
        restarted.delete(created["id"], "collection")
        with self.assertRaises(RuntimeError):
            manager.delete(created["id"], "collection")

    def test_delayed_cancel_targets_captured_task_not_next_watch(self):
        manager = self.manager()
        loop, current, subsequent = Mock(), Mock(), Mock()
        with manager._lock:
            manager._loop, manager._task = loop, current
            manager._notify(cancel=True)
            manager._task = subsequent
            callback = loop.call_soon_threadsafe.call_args.args[0]
            callback()
            manager._loop, manager._task = None, None
        current.cancel.assert_called_once_with()
        subsequent.cancel.assert_not_called()

    def test_input_validation_missing_scope_and_close(self):
        manager = self.manager()
        for source in ({**self.source, "namespace": "demo"},
                       {**self.source, "peer_type": ""},
                       {**self.source, "telegram_id": None, "username": ""},
                       {**self.source, "telegram_id": -10}):
            with self.assertRaises(ValueError):
                self.create(manager, source=source)
        with self.assertRaises(ValueError):
            self.create(manager, since="not-a-date")
        with self.assertRaises(ValueError):
            self.create(manager, database=self.store)
        with self.assertRaises(LookupError):
            manager.pause("missing", "collection")
        self.assertEqual(self.factory_calls, [])
        manager.close()
        manager.close()
        with self.assertRaises(RuntimeError):
            manager.list("collection")


class DefaultConnectionTests(unittest.TestCase):
    """Exercise the production factory without importing credentials or using a socket."""

    def setUp(self):
        from telegram_demo.cli import demo_telegram_api
        self.api = demo_telegram_api
        self.client = Mock(spec=['connect', 'is_user_authorized', 'disconnect'])
        self.client.connect = AsyncMock()
        self.client.is_user_authorized = AsyncMock(return_value=True)
        self.client.disconnect = AsyncMock()
        self.constructor = Mock(return_value=self.client)
        for name, replacement in (
            ('TelegramClient', self.constructor),
            ('load_credentials', Mock(return_value=(12345, 'fixture-only-api-hash'))),
            ('session_path', Mock(return_value='/fixture/tg_session')),
        ):
            patcher = patch.object(self.api, name, replacement)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch.object(lw.Path, 'is_file', return_value=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_cli_and_watch_records_capture_edit_date_in_utc(self):
        manager = object.__new__(lw.WatchManager)
        msg = message(1)
        msg.media = None
        for edit_date, expected in (
                (None, None),
                (datetime(2026, 1, 1, 15, tzinfo=timezone(timedelta(hours=3))), '2026-01-01T12:00:00+00:00'),
                (datetime(2026, 1, 1, 12), '2026-01-01T12:00:00+00:00')):
            msg.edit_date = edit_date
            cli = self.api.to_record(msg, entity())
            watch = manager._record({'id': 'fixture'}, {'peer_type': 'channel'}, entity(), msg, msg.date, '')
            self.assertEqual(cli['edited_at'], expected)
            self.assertEqual(watch['edited_at'], expected)

    def test_watch_records_include_reach_counters(self):
        manager = object.__new__(lw.WatchManager)
        for counters, expected in (
                ({}, (0, 0, 0)),
                ({'views': None, 'forwards': None, 'replies': None}, (0, 0, 0)),
                ({'views': 1234, 'forwards': 5, 'replies': SimpleNamespace(replies=6)}, (1234, 5, 6))):
            with self.subTest(counters=counters):
                msg = message(1)
                msg.media = None
                vars(msg).update(counters)
                record = manager._record({'id': 'fixture'}, {'peer_type': 'channel'}, entity(), msg, msg.date, '')
                self.assertEqual(tuple(record[key] for key in ('views', 'forwards', 'replies')), expected)
                cli = self.api.to_record(msg, entity())
                self.assertEqual({key: record[key] for key in ('views', 'forwards', 'replies')},
                                 {key: cli[key] for key in ('views', 'forwards', 'replies')})

    def test_default_factory_uses_authorized_existing_client_without_login(self):
        client = asyncio.run(lw._connect('fixture-session'))
        self.assertIs(client, self.client)
        self.api.session_path.assert_called_once_with('fixture-session')
        self.constructor.assert_called_once_with(
            '/fixture/tg_session', 12345, 'fixture-only-api-hash',
            flood_sleep_threshold=0, request_retries=0, connection_retries=0, retry_delay=0)
        self.client.connect.assert_awaited_once()
        self.client.is_user_authorized.assert_awaited_once()
        self.client.disconnect.assert_not_awaited()

    def test_missing_telethon_fails_before_credentials_or_session_access(self):
        with patch.object(self.api, 'TelegramClient', None):
            with self.assertRaisesRegex(RuntimeError, '^client_unavailable$'):
                asyncio.run(lw._connect('fixture-session'))
        self.api.load_credentials.assert_not_called()
        self.api.session_path.assert_not_called()

    def test_missing_credentials_and_session_do_not_connect(self):
        with patch.object(self.api, 'load_credentials', return_value=(0, '')):
            with self.assertRaisesRegex(RuntimeError, '^credentials_unavailable$'):
                asyncio.run(lw._connect('fixture-session'))
        self.api.session_path.assert_not_called()
        with patch.object(lw.Path, 'is_file', return_value=False):
            with self.assertRaisesRegex(RuntimeError, '^session_unavailable$'):
                asyncio.run(lw._connect('fixture-session'))
        self.constructor.assert_not_called()

    def test_unauthorized_or_failed_connection_disconnects_without_login(self):
        self.client.is_user_authorized.return_value = False
        with self.assertRaisesRegex(RuntimeError, '^session_unauthorized$'):
            asyncio.run(lw._connect('fixture-session'))
        self.client.disconnect.assert_awaited_once()
        self.client.disconnect.reset_mock()
        self.client.connect.side_effect = OSError('fixture connection failure')
        with self.assertRaisesRegex(OSError, '^fixture connection failure$'):
            asyncio.run(lw._connect('fixture-session'))
        self.client.disconnect.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
