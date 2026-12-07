"""Offline event hints and advisory runner leases, without Telethon installed."""
import asyncio
from contextlib import closing
import fcntl
import os
import sqlite3
import stat
import sys
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

try:
    from . import test_longterm_watch as fixture
except ImportError:  # unittest discover -s tests imports top-level modules
    import test_longterm_watch as fixture

lw = fixture.lw


class _WatchFixture:
    setUp = fixture.WatchTests.setUp
    close_managers = fixture.WatchTests.close_managers
    factory = fixture.WatchTests.factory
    manager = fixture.WatchTests.manager
    create = fixture.WatchTests.create
    snapshot = fixture.WatchTests.snapshot
    wait = fixture.WatchTests.wait
    watching = fixture.WatchTests.watching
    pause = fixture.WatchTests.pause


class EventClient(fixture.FakeClient):
    def __init__(self):
        super().__init__()
        self.handlers = []
        self.added = []
        self.removed = []
        self.lifecycle = []

    def add_event_handler(self, handler, builder):
        self.handlers.append((handler, builder))
        self.added.append((handler, builder))
        self.lifecycle.append("add")

    def remove_event_handler(self, handler, builder):
        self.handlers.remove((handler, builder))
        self.removed.append((handler, builder))
        self.lifecycle.append("remove")

    async def disconnect(self):
        self.lifecycle.append("disconnect")
        await super().disconnect()


class EventWatchTests(_WatchFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.client = EventClient()
        self.new_message = Mock(side_effect=lambda: SimpleNamespace(chats=None))
        self.mark_peer = Mock(side_effect=lambda peer: {
            "channel": -1_000_000_000_000 - peer[1], "chat": -peer[1], "user": peer[1]}[peer[0]])
        patcher = patch.dict(sys.modules, {
            "telethon": SimpleNamespace(events=SimpleNamespace(NewMessage=self.new_message)),
            "telethon.utils": SimpleNamespace(get_peer_id=self.mark_peer),
        })
        patcher.start()
        self.addCleanup(patcher.stop)

    def emit(self, manager, chat_id, handler=None):
        handler = handler or self.client.handlers[0][0]
        # Access to message content is forbidden even for a known chat.
        class Hint:
            @property
            def message(self):
                raise AssertionError("event content must never be inspected")
        event = Hint()
        event.chat_id = chat_id
        asyncio.run_coroutine_threadsafe(handler(event), manager._loop).result(timeout=2)
        # Drain call_soon_threadsafe's wake callback too.
        done = threading.Event()
        manager._loop.call_soon_threadsafe(done.set)
        self.assertTrue(done.wait(2))

    def test_watched_event_wakes_fetch_unknown_event_does_nothing(self):
        manager = self.manager(event_poll_seconds=30)
        watch = self.create(manager)
        self.watching(manager, watch["id"], 0)
        self.assertEqual(len(self.client.calls), 1)
        self.assertEqual(len(self.client.handlers), 1)
        self.new_message.assert_called_once_with()
        self.mark_peer.assert_called_with(("channel", 10))
        self.assertEqual(manager._event_watches, {-1_000_000_000_010: {watch["id"]}})
        self.emit(manager, -1_000_000_000_099)
        time.sleep(0.08)
        self.assertEqual(len(self.client.calls), 1)
        self.client.messages[10] = [fixture.message(1, text="fetched through polling")]
        started = time.monotonic()
        self.emit(manager, -1_000_000_000_010)
        row = self.watching(manager, watch["id"], 1)
        self.assertLess(time.monotonic() - started, 1)
        self.assertEqual(len(self.client.calls), 2)
        self.assertEqual(row["last_text"], "fetched through polling")
        with closing(sqlite3.connect(self.store)) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM longterm_watch_receipts").fetchone()[0], 1)

    def test_poll_fallback_and_backfill_with_events(self):
        self.client.messages[10] = [fixture.message(mid) for mid in range(1, 202)]
        manager = self.manager(event_poll_seconds=0.3)
        original = manager._tick
        completed, gaps = [], []
        async def timed_tick(row):
            if completed:
                gaps.append(time.monotonic() - completed[-1])
            result = await original(row)
            completed.append(time.monotonic())
            return result
        manager._tick = timed_tick
        watch = self.create(manager)
        self.watching(manager, watch["id"], 201)
        self.assertEqual(len(gaps), 2)
        self.assertTrue(all(gap < 0.2 for gap in gaps), gaps)
        self.assertEqual(len(self.client.calls), 3)
        time.sleep(0.08)
        self.assertEqual(len(self.client.calls), 3)
        self.wait(lambda: len(self.client.calls) == 4, timeout=1)

    def test_no_event_methods_or_import_uses_old_poll_cadence(self):
        for client, missing_import in ((fixture.FakeClient(), False), (EventClient(), True)):
            with self.subTest(missing_import=missing_import):
                self.client = client
                with patch.dict(sys.modules, {"telethon": None} if missing_import else {}):
                    manager = self.manager(poll_seconds=0.08, event_poll_seconds=30)
                    watch = self.create(manager)
                    self.watching(manager, watch["id"], 0)
                    time.sleep(0.02)
                    self.assertEqual(len(client.calls), 1)
                    self.wait(lambda: len(client.calls) >= 2, timeout=1)
                    self.assertIsNone(manager._event_handler)
                    manager.close()

    def test_pause_delete_and_new_watch_refresh_mapping_and_late_handlers_are_inert(self):
        manager = self.manager(event_poll_seconds=30)
        first = self.create(manager)
        self.watching(manager, first["id"], 0)
        stale = self.client.handlers[0][0]
        second = self.create(manager, source={**self.source, "id": 2, "telegram_id": "20", "username": "second"})
        self.watching(manager, second["id"], 0)
        self.assertEqual(len(self.client.added), 1)
        self.assertIn(-1_000_000_000_020, manager._event_watches)
        self.pause(manager, first["id"])
        self.assertNotIn(-1_000_000_000_010, manager._event_watches)
        manager.delete(second["id"], "collection")
        self.wait(lambda: not self.client.handlers)
        self.assertEqual(manager._event_watches, {})
        self.assertEqual(self.client.lifecycle, ["add", "remove", "disconnect"])
        calls = len(self.client.calls)
        self.emit(manager, -1_000_000_000_010, stale)
        self.emit(manager, -1_000_000_000_020, stale)
        self.assertEqual(len(self.client.calls), calls)
        manager.resume(first["id"], "collection")
        self.wait(lambda: len(self.client.calls) > calls)
        self.watching(manager, first["id"], 0)
        self.assertEqual(len(self.client.handlers), 1)
        calls = len(self.client.calls)
        self.emit(manager, -1_000_000_000_010, stale)
        time.sleep(0.05)
        self.assertEqual(len(self.client.calls), calls)
        handler = self.client.handlers[0][0]
        manager.close()
        self.assertEqual(self.client.handlers, [])
        # Even delivery from an unrelated loop after close must be harmless.
        asyncio.run(handler(SimpleNamespace(chat_id=-1_000_000_000_010)))

    def test_pause_all_removes_handler_before_disconnect(self):
        manager = self.manager()
        watch = self.create(manager)
        self.watching(manager, watch["id"])
        self.pause(manager, watch["id"])
        self.wait(lambda: self.client.disconnected == 1)
        self.assertEqual(self.client.handlers, [])
        self.assertEqual(self.client.lifecycle, ["add", "remove", "disconnect"])

    def test_client_replacement_and_failed_disconnect_remove_handlers(self):
        manager = self.manager()
        first = self.create(manager)
        self.watching(manager, first["id"])
        old = self.client
        replacement = EventClient()
        manager._factory = lambda session: replacement
        self.pause(manager, first["id"])
        second = self.create(manager, session="another-session")
        self.watching(manager, second["id"])
        self.assertEqual(old.handlers, [])
        self.assertEqual(len(old.removed), 1)
        self.assertEqual(len(replacement.handlers), 1)
        async def fail_disconnect():
            self.assertEqual(replacement.handlers, [])
            raise RuntimeError("disconnect failed")
        replacement.disconnect = fail_disconnect
        manager.close()
        self.assertEqual(replacement.handlers, [])
        self.assertEqual(len(replacement.removed), 1)

    def test_hint_during_inflight_fetch_is_not_overwritten(self):
        manager = self.manager(event_poll_seconds=30)
        watch = self.create(manager)
        self.watching(manager, watch["id"])
        entered, release = threading.Event(), threading.Event()
        original = self.client.iter_messages
        async def delayed(peer, **kwargs):
            if not entered.is_set():
                entered.set()
                while not release.is_set():
                    await asyncio.sleep(0.005)
            async for item in original(peer, **kwargs):
                yield item
        self.client.iter_messages = delayed
        self.emit(manager, -1_000_000_000_010)
        self.assertTrue(entered.wait(2))
        try:
            self.emit(manager, -1_000_000_000_010)
        finally:
            release.set()
        self.wait(lambda: len(self.client.calls) == 3, timeout=1)

    def test_event_does_not_bypass_flood_wait(self):
        self.client.failure = fixture.FloodWaitError(3600)
        manager = self.manager()
        watch = self.create(manager)
        self.wait(lambda: self.snapshot(manager, watch["id"])["error"] == "flood_wait")
        deadline = manager._due[watch["id"]]
        self.emit(manager, -1_000_000_000_010)
        time.sleep(0.06)
        self.assertEqual(manager._due[watch["id"]], deadline)
        self.assertEqual(len(self.client.calls), 1)

    def test_one_event_wakes_all_watches_for_peer(self):
        manager = self.manager(event_poll_seconds=30)
        first, second = self.create(manager), self.create(manager)
        self.watching(manager, first["id"])
        self.watching(manager, second["id"])
        self.assertEqual(len(self.client.added), 1)
        self.assertEqual(manager._event_watches[-1_000_000_000_010], {first["id"], second["id"]})
        self.emit(manager, -1_000_000_000_010)
        self.wait(lambda: len(self.client.calls) == 4, timeout=1)

    def test_marked_chat_id_does_not_collide_with_same_channel_id(self):
        with fixture.Database(self.database) as db:
            db.save_payload({"profiles": [{"account_id": 10, "peer_type": "chat", "username": "group"}]})
            source = dict(db.conn.execute("SELECT * FROM entities WHERE peer_type='chat'").fetchone())
        original = self.client.get_entity
        async def resolve(peer):
            return fixture.entity(10, "group", fixture.Chat) if peer == ("chat", 10) else await original(peer)
        self.client.get_entity = resolve
        manager = self.manager(event_poll_seconds=30)
        channel = self.create(manager)
        chat = self.create(manager, source=source)
        self.watching(manager, channel["id"])
        self.watching(manager, chat["id"])
        self.assertEqual(manager._event_watches, {
            -1_000_000_000_010: {channel["id"]}, -10: {chat["id"]}})
        self.emit(manager, -10)
        self.wait(lambda: len(self.client.calls) == 3, timeout=1)
        self.assertGreater(manager._due[channel["id"]] - time.monotonic(), 20)

    def test_network_disconnect_unregisters_and_registration_failure_polls(self):
        self.client.failure = ConnectionError("offline")
        manager = self.manager(backoff=lambda attempt: 900)
        watch = self.create(manager)
        self.wait(lambda: self.snapshot(manager, watch["id"])["error"] == "network_retry")
        self.wait(lambda: self.client.disconnected == 1)
        self.assertEqual(self.client.handlers, [])
        self.assertEqual(self.client.lifecycle, ["add", "remove", "disconnect"])
        self.client.failure = None
        self.client.add_event_handler = Mock(side_effect=RuntimeError("updates unavailable"))
        manager.resume(watch["id"], "collection")  # Already desired: its retry stays in force.
        self.pause(manager, watch["id"])
        manager.resume(watch["id"], "collection")
        self.watching(manager, watch["id"])
        self.assertIsNone(manager._event_handler)
        calls = len(self.client.calls)
        self.wait(lambda: len(self.client.calls) > calls, timeout=1)

    def test_malformed_event_never_raises_into_delivery(self):
        manager = self.manager()
        watch = self.create(manager)
        self.watching(manager, watch["id"])
        handler = self.client.handlers[0][0]
        for event in (object(), SimpleNamespace(chat_id=[])):
            asyncio.run_coroutine_threadsafe(handler(event), manager._loop).result(timeout=2)
        self.assertEqual(len(self.client.calls), 1)

    def test_event_interval_validation(self):
        for value in (0, -1, float("inf"), float("nan")):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.manager(event_poll_seconds=value)


class RunnerLockTests(_WatchFixture, unittest.TestCase):
    def lease(self):
        fd = os.open(str(self.store) + ".watch-lock", os.O_CREAT | os.O_RDWR, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        self.addCleanup(os.close, fd)
        return fd

    def stored_rows(self):
        with closing(sqlite3.connect(self.store)) as conn:
            return conn.execute("SELECT * FROM longterm_watches ORDER BY id").fetchall()

    def test_external_lock_prevents_constructor_recovery_start_and_close_updates(self):
        seed = self.manager()
        with patch.object(seed, "_start"):
            watch = self.create(seed)
        seed.close()  # No worker ever owned these rows.
        before = self.stored_rows()
        lease = self.lease()
        manager = self.manager(auto_resume=True)
        self.assertEqual(self.stored_rows(), before)
        self.assertIsNone(manager._thread)
        self.assertEqual(manager.runner_status(), "elsewhere")
        self.assertTrue(manager.runner_active_elsewhere)
        self.assertEqual(self.factory_calls, [])
        added = self.create(manager)
        manager.resume(watch["id"], "collection")
        self.assertIsNone(manager._thread)
        self.assertTrue(manager._row(added["id"], "collection")["desired"])
        before_close = self.stored_rows()
        manager.close()
        self.assertEqual(self.stored_rows(), before_close)
        fcntl.flock(lease, fcntl.LOCK_UN)
        restarted = self.manager(auto_resume=True)
        self.watching(restarted, watch["id"])
        self.watching(restarted, added["id"])
        self.assertEqual(restarted.runner_status(), "here")

    def test_same_process_second_manager_creates_and_resumes_for_owner(self):
        owner = self.manager()
        active = self.create(owner)
        self.watching(owner, active["id"])
        self.assertEqual(owner.runner_status(), "here")
        second = self.manager(auto_resume=True)
        self.assertEqual(self.snapshot(second, active["id"])["status"], "watching")
        self.assertEqual(second.runner_status(), "elsewhere")
        self.assertIsNone(second._thread)
        added = self.create(second)
        self.watching(owner, added["id"])
        self.pause(owner, added["id"])
        self.client.messages[10] = [fixture.message(1)]
        second.resume(added["id"], "collection")
        self.watching(owner, added["id"], 1)
        self.assertIsNone(second._thread)
        with owner._lock:
            before = self.stored_rows()
            second.close()
            self.assertEqual(self.stored_rows(), before)
        self.assertEqual(self.client.max_fetch_active, 1)
        owner.close()
        restarted = self.manager(auto_resume=True)
        self.watching(restarted, active["id"], 1)
        self.assertEqual(restarted.runner_status(), "here")

    def test_idle_manager_close_leaves_rows_owned_by_later_runner(self):
        idle = self.manager()
        owner = self.manager()
        watch = self.create(owner)
        self.watching(owner, watch["id"])
        self.assertTrue(idle.runner_active_elsewhere)
        with owner._lock:
            before = self.stored_rows()
            idle.close()
            self.assertEqual(self.stored_rows(), before)

    def test_lock_is_private_separate_from_jobstore_and_released_on_close(self):
        from telegram_demo.dashboard_core.jobs import JobStore
        jobs = JobStore(self.store)
        self.addCleanup(jobs.close)
        manager = self.manager()
        self.assertEqual(manager.runner_status(), "idle")
        watch = self.create(manager)
        self.watching(manager, watch["id"])
        path = self.root / "dashboard.sqlite3.watch-lock"
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        inode = path.stat().st_ino
        manager.close()
        lease = self.lease()
        self.assertEqual(path.stat().st_ino, inode)
        fcntl.flock(lease, fcntl.LOCK_UN)
        restarted = self.manager(auto_resume=True)
        self.watching(restarted, watch["id"])

    def test_lock_symlink_is_rejected(self):
        target = self.root / "do-not-touch"
        target.write_bytes(b"fixture")
        (self.root / "dashboard.sqlite3.watch-lock").symlink_to(target)
        with self.assertRaises(OSError):
            self.manager()
        self.assertEqual(target.read_bytes(), b"fixture")

    def test_worker_failure_releases_lock(self):
        manager = self.manager()
        with patch.object(manager, "_run", side_effect=RuntimeError("loop failed")), \
                patch.object(threading, "excepthook") as hook:
            self.create(manager)
            manager._thread.join(2)
            self.assertFalse(manager._thread.is_alive())
            hook.assert_called_once()
        self.assertIsNone(manager._runner_fd)
        lease = self.lease()
        fcntl.flock(lease, fcntl.LOCK_UN)


if __name__ == "__main__":
    unittest.main()
