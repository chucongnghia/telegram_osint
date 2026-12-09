"""Durable Telegram watches with opt-in local OCR and budgeted Jev calls.

One manager owns one lazy worker thread/event loop and at most one connected
client. ``connection_factory(session)`` may return a client (or ``(client, error)``)
synchronously or asynchronously; it exists for offline tests/embedding. Clients
must provide get_entity, iter_messages, get_messages and disconnect, as Telethon does.
An advisory sidecar lease permits only one worker per store. Optional Telegram
updates only wake that worker. Polling is authoritative for new messages; scoped
hints trigger rechecks.

Collection runs use a deterministic import_key before the dashboard receipt is
committed. If the process dies between those two databases, replay reuses the
same run, then repairs the receipt/checkpoint without double counting. No RAM
history accumulates: each scheduler turn consumes at most 100 messages.
"""
from __future__ import annotations

import asyncio
from contextlib import closing
import fcntl
import hashlib
import inspect
import json
import logging
import math
import os
from pathlib import Path
import random
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

from .analyzer import ANALYZER_VERSION, analyze, clean_text
from .storage import Database
from .sqlite_util import enable_wal
from .time_range import as_utc
from .record_ocr import apply_ocr_record
from .collection_jev import CollectionJev
from . import paths
from .watch_media import download_photo, PhotoTooLarge
from . import watch_budget


_ACTIVE = ("queued", "backfill", "watching", "pausing")
_DELETE_TIMEOUT_SECONDS = 5
_SCHEMA = """
CREATE TABLE IF NOT EXISTS longterm_watches (
    id TEXT PRIMARY KEY, database_path TEXT NOT NULL, database_name TEXT NOT NULL,
    source_json TEXT NOT NULL, since TEXT NOT NULL, session TEXT NOT NULL,
    status TEXT NOT NULL, phase TEXT NOT NULL, desired INTEGER NOT NULL,
    started_at TEXT NOT NULL, updated_at TEXT NOT NULL,
    last_message_at TEXT, last_message_id INTEGER, last_text TEXT NOT NULL DEFAULT '',
    collected_count INTEGER NOT NULL DEFAULT 0, cursor INTEGER NOT NULL DEFAULT 0,
    error TEXT, retry_at TEXT, retry_count INTEGER,
    auto_resume INTEGER NOT NULL DEFAULT 0, last_reconciled_at TEXT,
    options_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS longterm_watches_db ON longterm_watches(database_name);
CREATE TABLE IF NOT EXISTS longterm_watch_receipts (
    watch_id TEXT NOT NULL REFERENCES longterm_watches(id), message_id INTEGER NOT NULL,
    run_id INTEGER NOT NULL, PRIMARY KEY(watch_id,message_id)
);
CREATE TABLE IF NOT EXISTS watch_jev_batches (
    database_path TEXT NOT NULL, run_id INTEGER NOT NULL, day TEXT NOT NULL,
    reserved INTEGER NOT NULL, PRIMARY KEY(database_path,run_id)
);
""" + watch_budget.SCHEMA


def _options(options):
    if not isinstance(options, dict) or set(options) - {"ocr", "jev"} or any(
            type(value) is not bool for value in options.values()):
        raise ValueError("Watch options must contain only ocr/jev booleans")
    return options


async def _thread_work(function, *args):
    # Cancelling an await does not stop its worker thread. Drain it before
    # publishing pause/deletion or closing the store, then discard its records.
    task = asyncio.create_task(asyncio.to_thread(function, *args))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                continue
            except Exception:
                break
        try:
            task.result()
        except Exception:
            pass
        raise


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _backoff(attempt: int) -> float:
    base = min(900, 5 * 2 ** (attempt - 1))
    return min(900, base * random.uniform(0.8, 1.2))


def _transient(exc: Exception) -> bool:
    name = type(exc).__name__
    if isinstance(exc, (_SourceMismatch, _SourceUnavailable)) or any(
            part in name for part in ("AuthKey", "Unauthorized", "SessionRevoked", "UserDeactivated", "FloodTestPhone")):
        return False
    if isinstance(exc, RuntimeError) and exc.args and exc.args[0] in (
            "client_unavailable", "credentials_unavailable", "session_unavailable", "session_unauthorized"):
        return False
    return isinstance(exc, (OSError, TimeoutError, asyncio.TimeoutError)) or any(
        part in name for part in ("ServerError", "Timeout", "RpcCallFail", "Connection"))


def _error_code(exc: Exception) -> str:
    # Never retain exception text: it may contain credentials or message bodies.
    return ("source_identity_mismatch" if isinstance(exc, _SourceMismatch) else
            "source_unavailable" if isinstance(exc, _SourceUnavailable) else "watch_failed")


def _date(value) -> datetime:
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if not isinstance(value, datetime):
        raise ValueError("Invalid start/message date")
    # A direct local datetime uses the host's local zone; the HTTP API requires
    # an explicit offset so browser-local times never depend on the server.
    return value.astimezone(timezone.utc)


def _identity(entity) -> tuple[str, int]:
    name = type(entity).__name__
    peer_type = ({"Channel": "channel", "ChannelForbidden": "channel",
                  "Chat": "chat", "ChatForbidden": "chat", "ChatEmpty": "chat",
                  "User": "user", "UserEmpty": "user"}).get(name)
    if not peer_type:
        raise ValueError("Unsupported resolved peer")
    return peer_type, int(entity.id)


def _typed_peer(peer_type: str, telegram_id: int):
    from telethon.tl.types import PeerChannel, PeerChat, PeerUser
    return {"channel": PeerChannel, "chat": PeerChat, "user": PeerUser}[peer_type](telegram_id)


async def _connect(session: str):
    # Reuse credential/path helpers, but never start/login/join or use Telethon's
    # automatic flood sleeps/retries, which would hide cancellation/progress.
    from .cli import demo_telegram_api as api
    if api.TelegramClient is None:
        raise RuntimeError("client_unavailable")
    api_id, api_hash = api.load_credentials(SimpleNamespace(api_id=None, api_hash=None))
    if not api_id or not api_hash:
        raise RuntimeError("credentials_unavailable")
    path = api.session_path(session)
    if not Path(path + ".session").is_file():
        raise RuntimeError("session_unavailable")
    client = api.TelegramClient(path, api_id, api_hash, flood_sleep_threshold=0,
                                request_retries=0, connection_retries=0, retry_delay=0)
    try:
        await client.connect()
        if not await client.is_user_authorized():
            raise RuntimeError("session_unauthorized")
    except BaseException:
        try:
            await asyncio.wait_for(client.disconnect(), timeout=5)
        except Exception:
            pass
        raise
    return client


class WatchManager:
    """Own durable watches; backoff(attempt) optionally supplies retry seconds.

    run_workers=False opens a store-only management client. A foreground runner
    may set database_name to scope recovery and scheduling to one collection DB;
    the dashboard's default runner handles every collection DB in this store.
    """

    def __init__(self, store_path, *, connection_factory=None, poll_seconds=3, event_poll_seconds=30,
                 auto_resume: bool = False, backoff=None, run_workers: bool = True,
                 database_name: str | None = None, alert_databases=None, alert_config_path=None,
                 reconcile_seconds=6 * 3600, reconcile_days=7, ocr_per_tick=10,
                 jev_key_provider=None, clock=None, maintenance_db_path=None):
        # Management clients only mutate durable intent. They neither recover
        # interrupted rows nor claim the lease/start a Telegram connection.
        self._alert_config_path = alert_config_path
        self._maintenance_db_path = maintenance_db_path
        if type(ocr_per_tick) is not int or not 1 <= ocr_per_tick <= 100:
            raise ValueError("ocr_per_tick must be an integer from 1 to 100")
        self._ocr_per_tick = ocr_per_tick
        self._jev_key_provider = jev_key_provider or (lambda: os.environ.get("TYPESAFE_API_KEY"))
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._alert_databases = alert_databases
        self._run_workers = run_workers
        self._database_name = database_name
        self._poll_seconds = float(poll_seconds)
        self._event_poll_seconds = float(event_poll_seconds)
        self._reconcile_seconds = float(reconcile_seconds)
        self._reconcile_days = float(reconcile_days)
        for name, seconds in (("reconcile_seconds", self._reconcile_seconds),
                              ("reconcile_days", self._reconcile_days),
                              ("poll_seconds", self._poll_seconds),
                              ("event_poll_seconds", self._event_poll_seconds)):
            if not math.isfinite(seconds) or seconds <= 0:
                raise ValueError(f"{name} must be positive and finite")
        self.store_path = Path(store_path).expanduser().resolve()
        self.store_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(self.store_path, os.O_CREAT | os.O_RDWR, 0o600)
        os.close(fd)
        os.chmod(self.store_path, 0o600)
        self._lock = threading.RLock()
        self._idle = threading.Condition(self._lock)
        self._deleting = set()
        self._store = sqlite3.connect(self.store_path, timeout=10, check_same_thread=False)
        self._store.row_factory = sqlite3.Row
        self._store.execute("PRAGMA foreign_keys=ON")
        enable_wal(self._store, timeout=10)
        self._store.executescript(_SCHEMA)
        with self._store:
            if not self._store.in_transaction:
                self._store.execute("BEGIN IMMEDIATE")
            columns = {row["name"] for row in self._store.execute("PRAGMA table_info(longterm_watches)")}
            for name, definition in (("last_reconciled_at", "TEXT"), ("retry_count", "INTEGER"),
                                     ("last_tick_at", "TEXT"), ("interval_seconds", "REAL"),
                                     ("auto_resume", "INTEGER NOT NULL DEFAULT 0"),
                                     ("options_json", "TEXT NOT NULL DEFAULT '{}'")):
                if name not in columns:
                    self._store.execute(f"ALTER TABLE longterm_watches ADD COLUMN {name} {definition}")
        self._factory = connection_factory or _connect
        self._runner_fd = None
        self._closed = False
        self._thread = None
        self._loop = None
        self._wake = None
        self._task = None
        self._current = None
        self._client = None
        self._client_session = None
        self._disconnect_failed = False
        self._event_handler = None
        self._event_handlers = []
        self._resolved_peers = {}
        self._event_watches = {}
        self._event_pending = set()
        self._recheck_pending = set()  # (watch_id, Telegram message id); no content
        self._reconcile_pending = {}
        self._due = {}
        self._backoff = backoff or _backoff
        self._retry_counts = {row["id"]: row["retry_count"] or 0 for row in self._store.execute(
            "SELECT id,retry_count FROM longterm_watches")}
        # Recovery is a runner operation too: opening a second dashboard must
        # never interrupt watches owned by a live worker in another manager.
        try:
            if self._run_workers and self._acquire_runner_lock():
                with self._store:
                    self._store.execute(
                        "UPDATE longterm_watches SET status='paused',phase='interrupted',desired=0,"
                        "auto_resume=CASE WHEN desired=1 THEN 1 ELSE 0 END,"
                        "error='interrupted',retry_at=NULL,updated_at=? WHERE status IN (?,?,?,?)"
                        + self._scope_sql(), (_now(), *_ACTIVE, *self._scope_args()))
                    self._store.execute("UPDATE longterm_watches SET auto_resume=0 WHERE status='error'"
                                        + self._scope_sql(), self._scope_args())
                if auto_resume:
                    rows = self._store.execute("SELECT * FROM longterm_watches WHERE auto_resume=1"
                                               + self._scope_sql(), self._scope_args()).fetchall()
                    for row in rows:
                        self._resume_watch(row, reset_retry=False)
                    if any(self._running(row["id"]) for row in rows):
                        self._start()
        except BaseException:
            self._release_runner_lock()
            self._store.close()
            raise
        finally:
            if self._thread is None:
                self._release_runner_lock()

    def _acquire_runner_lock(self):
        if self._runner_fd is not None:
            return True
        # Separate from JobStore's lease on the database inode. Never unlink
        # this file: a replacement inode would allow two simultaneous owners.
        fd = os.open(str(self.store_path) + ".watch-lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            os.fchmod(fd, 0o600)
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd)
            return False
        except BaseException:
            os.close(fd)
            raise
        self._runner_fd = fd
        os.ftruncate(fd, 0)
        os.write(fd, str(os.getpid()).encode())
        return True

    def _scope_sql(self):
        return " AND database_name=?" if self._database_name is not None else ""

    def _scope_args(self):
        return (self._database_name,) if self._database_name is not None else ()

    def start(self):
        """Keep a foreground runner alive, including while no watches exist."""
        self._start()
        return self.runner_status()

    def _release_runner_lock(self):
        if self._runner_fd is not None:
            os.close(self._runner_fd)
            self._runner_fd = None

    def runner_status(self) -> str:
        """Return 'here', 'elsewhere', or 'idle' without starting a worker."""
        with self._lock:
            if self._closed:
                return "idle"
            if self._runner_fd is not None:
                return "here"
            if not self._acquire_runner_lock():
                return "elsewhere"
            self._release_runner_lock()
            return "idle"

    @property
    def runner_active_elsewhere(self) -> bool:
        return self.runner_status() == "elsewhere"

    def _check_open(self):
        if self._closed:
            raise RuntimeError("Watch manager is closed")

    def _row(self, watch_id, database_name):
        row = self._store.execute(
            "SELECT * FROM longterm_watches WHERE id=? AND database_name=?",
            (watch_id, database_name)).fetchone()
        if row is None:
            raise LookupError("Watch not found")
        return row

    def _snapshot(self, row) -> dict:
        source = json.loads(row["source_json"])
        result = {key: row[key] for key in (
            "id", "since", "status", "phase", "started_at", "updated_at",
            "last_message_at", "last_message_id", "last_text", "collected_count",
            "cursor", "error", "retry_at", "retry_count")}
        result.update(options={"ocr": False, "jev": False, **json.loads(row["options_json"])},
                      jev_usage=self.jev_usage(),
                      db=row["database_name"], database_name=row["database_name"],
                      source_id=source["id"], source_title=source.get("title") or "",
                      source_username=source.get("username") or "")
        return result

    def _notify(self, *, cancel=False):
        if self._loop is not None:
            # A synchronous save may finish before this callback runs. Capture
            # its task now, never cancel a different watch's subsequent turn.
            task = self._task if cancel else None
            def wake():
                if self._wake is not None:
                    self._wake.set()
                if task is not None:
                    task.cancel()
            self._loop.call_soon_threadsafe(wake)

    def _start(self):
        with self._lock:
            self._check_open()
            if not self._run_workers:
                return
            if self._thread is None or not self._thread.is_alive():
                if not self._acquire_runner_lock():
                    return
                self._thread = threading.Thread(target=self._thread_main, name="telegram-longterm-watch", daemon=True)
                try:
                    self._thread.start()
                except BaseException:
                    self._thread = None
                    self._release_runner_lock()
                    raise
            self._notify()

    def create(self, database: Path, database_name: str, source: dict, since: str, session: str = '', options=None) -> dict:
        options = _options({} if options is None else options)
        since = _date(since).isoformat()
        database = Path(database).expanduser().resolve()
        if database == self.store_path:
            raise ValueError("Collection database must differ from watch store")
        if not isinstance(source, dict) or source.get("namespace") != "telegram":
            raise ValueError("Watch requires a real Telegram source")
        source = {key: source.get(key) for key in (
            "id", "namespace", "peer_type", "telegram_id", "username", "title", "kind")}
        if source["id"] is None or not database_name:
            raise ValueError("Watch requires a source and database name")
        peer_type = source.get("peer_type")
        if peer_type not in ("channel", "chat", "user"):
            raise ValueError("Watch requires a typed source")
        if source.get("telegram_id") is not None:
            tid = int(source["telegram_id"])
            if tid <= 0:
                raise ValueError("Watch requires an unmarked positive Telegram ID")
            source["telegram_id"] = str(tid)
        elif not str(source.get("username") or "").strip():
            raise ValueError("Watch requires Telegram ID or username, never a title")
        with self._lock:
            self._check_open()
            watch_id, timestamp = uuid4().hex, _now()
            with self._store:
                self._store.execute(
                    "INSERT INTO longterm_watches(id,database_path,database_name,source_json,since,session,"
                    "status,phase,desired,started_at,updated_at,options_json) VALUES(?,?,?,?,?,?,'queued','backfill',1,?,?,?)",
                    (watch_id, str(database), str(database_name), json.dumps(source), since, str(session), timestamp, timestamp, json.dumps(options)))
            result = self._snapshot(self._row(watch_id, database_name))
            self._start()
            return result

    def set_options(self, watch_id, database_name, options):
        options = _options(options)
        with self._lock:
            self._check_open()
            row = self._row(watch_id, database_name)
            merged = {**json.loads(row["options_json"]), **options}
            self._update(watch_id, options_json=json.dumps(merged))
            self._notify()
            return self._snapshot(self._row(watch_id, database_name))

    def jev_usage(self):
        with self._lock:
            self._check_open()
            return watch_budget.usage(self._store, self._clock)

    def set_jev_daily_limit(self, limit):
        with self._lock:
            self._check_open()
            watch_budget.set_limit(self._store, limit)
            return self.jev_usage()

    def list(self, database_name: str) -> list[dict]:
        with self._lock:
            self._check_open()
            return [self._snapshot(row) for row in self._store.execute(
                "SELECT * FROM longterm_watches WHERE database_name=? ORDER BY started_at,id", (database_name,))]

    def pause(self, watch_id: str, database_name: str) -> dict:
        with self._lock:
            self._check_open()
            row = self._row(watch_id, database_name)
            self._update(watch_id, auto_resume=0)
            if row["status"] in _ACTIVE:
                current = self._current == watch_id
                with self._store:
                    self._store.execute(
                        "UPDATE longterm_watches SET desired=0,status=?,auto_resume=0,retry_at=NULL,updated_at=? WHERE id=?",
                        ("pausing" if current else "paused", _now(), watch_id))
                self._notify(cancel=current)
                self._refresh_event_watches()
            return self._snapshot(self._row(watch_id, database_name))

    def resume(self, watch_id: str, database_name: str) -> dict:
        with self._lock:
            self._check_open()
            row = self._row(watch_id, database_name)
            if watch_id in self._deleting:
                raise RuntimeError("Watch deletion is in progress")
            self._update(watch_id, auto_resume=0)
            if not row["desired"]:
                self._resume_watch(row)
            if self._running(watch_id) or self._current == watch_id:
                self._start()
            return self._snapshot(self._row(watch_id, database_name))

    def _resume_watch(self, row, *, reset_retry=True):
        watch_id = row["id"]
        try:
            row = self._preflight(row)
        except Exception as exc:
            self._update(watch_id, status="paused", desired=0, auto_resume=0,
                         error=_error_code(exc), retry_at=None)
            return
        # A rapid resume during a save queues the next turn after that writer.
        status = "pausing" if self._current == watch_id else "queued"
        phase = "backfill" if row["phase"] == "interrupted" else row["phase"]
        if reset_retry:
            self._retry_counts[watch_id] = 0
        self._update(watch_id, desired=1, status=status, phase=phase, auto_resume=0,
                     error=None, retry_at=None, retry_count=self._retry_counts.get(watch_id, 0))
        self._due.pop(watch_id, None)

    def delete(self, watch_id: str, database_name: str) -> dict:
        """Forget one scoped watch, never its collection data.

        Stop scheduling first, then wait for the current fetch/save/receipt to
        acknowledge cancellation. A bounded timeout leaves the watch stopped
        (pausing until its writer finishes) and permits an explicit retry.
        """
        with self._idle:
            self._check_open()
            self._row(watch_id, database_name)
            if watch_id in self._deleting:
                raise RuntimeError("Watch deletion is in progress")
            self._deleting.add(watch_id)
            try:
                current = self._current == watch_id
                with self._store:
                    self._store.execute(
                        "UPDATE longterm_watches SET desired=0,status=?,auto_resume=0,retry_at=NULL,updated_at=? WHERE id=?",
                        ("pausing" if current else "paused", _now(), watch_id))
                self._notify(cancel=current)
                self._refresh_event_watches()
                self._idle.wait_for(lambda: self._current != watch_id or self._closed,
                                    timeout=_DELETE_TIMEOUT_SECONDS)
                self._check_open()
                if self._current == watch_id:
                    raise RuntimeError("Watch is still pausing; retry deletion")
                # No writer can start: desired=0, and resume is excluded while
                # this deletion owns the ID. Receipts have a non-cascading FK.
                with self._store:
                    self._store.execute("DELETE FROM longterm_watch_receipts WHERE watch_id=?", (watch_id,))
                    self._store.execute("DELETE FROM longterm_watches WHERE id=? AND database_name=?",
                                        (watch_id, database_name))
                self._due.pop(watch_id, None)
                self._resolved_peers.pop(watch_id, None)
                self._event_pending.discard(watch_id)
                self._recheck_pending = {(wid, mid) for wid, mid in self._recheck_pending if wid != watch_id}
                self._reconcile_pending.pop(watch_id, None)
                self._retry_counts.pop(watch_id, None)
                return {"deleted": True, "id": watch_id}
            finally:
                self._deleting.discard(watch_id)

    def close(self):
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._idle.notify_all()
            if self._runner_fd is not None:
                self._interrupt_on_close()
            self._notify(cancel=True)
            thread = self._thread
        if thread is not None:
            thread.join()  # No 'paused'/closed claim while a commit is still running.
        with self._lock:
            self._release_runner_lock()
            self._store.close()

    def _interrupt_on_close(self):
        with self._store:
            self._store.execute(
                "UPDATE longterm_watches SET auto_resume=CASE WHEN desired=1 THEN 1 ELSE 0 END,"
                "desired=0,status=CASE WHEN id=? THEN 'pausing' ELSE 'paused' END,"
                "phase='interrupted',error='interrupted',"
                "updated_at=?,retry_at=NULL WHERE status IN (?,?,?,?)" + self._scope_sql(),
                (self._current, _now(), *_ACTIVE, *self._scope_args()))

    def _update(self, watch_id, **values):
        with self._lock, self._store:
            values["updated_at"] = _now()
            columns = ",".join(f"{key}=?" for key in values)
            self._store.execute(f"UPDATE longterm_watches SET {columns} WHERE id=?", (*values.values(), watch_id))

    def _running(self, watch_id):
        with self._lock:
            row = self._store.execute("SELECT desired,status FROM longterm_watches WHERE id=?", (watch_id,)).fetchone()
            return not self._closed and row is not None and row["desired"] and row["status"] != "pausing"

    def _thread_main(self):
        # This thread exists only while we own the watch lease. Alert delivery
        # has its own lease so a standalone dispatcher can take precedence.
        alert_stop = threading.Event()

        def alert_loop():
            from . import alerts, paths
            while not alert_stop.is_set():
                try:
                    if self._alert_databases is not None:
                        databases = list(self._alert_databases() if callable(self._alert_databases) else self._alert_databases)
                    else:
                        with self._lock:
                            databases = [Path(row[0]) for row in self._store.execute(
                                "SELECT DISTINCT database_path FROM longterm_watches WHERE 1=1"
                                + self._scope_sql(), self._scope_args())]
                        databases += [p for p in alerts.collection_paths(paths.DATA_DIR)
                                      if p != self.store_path and
                                      (self._database_name is None or p.name == self._database_name)]
                    alerts.runner_scan(self.store_path, list(dict.fromkeys(databases)), self._alert_config_path)
                except (OSError, ValueError, sqlite3.Error):
                    pass  # Only constant error codes are stored by the dispatcher.
                alert_stop.wait(30)

        alert_thread = threading.Thread(target=alert_loop, name="telegram-alerts", daemon=True)
        alert_thread.start()
        from .maintenance import MaintenanceWorker
        # CLI passes its selected DB, dashboards use their active collection.
        maintenance_worker = None
        try:
            database = self._maintenance_db_path
            if database is None:
                databases = self._alert_databases() if callable(self._alert_databases) else self._alert_databases
                database = next(iter(databases or ()), paths.DATA_DIR / 'telegram.sqlite3')
            maintenance_worker = MaintenanceWorker(self.store_path, database)
            asyncio.run(self._run())
        finally:
            if maintenance_worker is not None:
                maintenance_worker.close()
            alert_stop.set()
            alert_thread.join()
            with self._lock:
                self._release_runner_lock()

    def _register_events(self):
        client = self._client
        if not (callable(getattr(client, "add_event_handler", None)) and
                callable(getattr(client, "remove_event_handler", None))):
            return
        try:
            from telethon import events
            builders = [("new", events.NewMessage()), ("edit", events.MessageEdited()),
                        ("delete", events.MessageDeleted())]
        except ImportError:
            return

        token = object()

        async def hint(event, kind="new"):
            try:
                chat_id = event.chat_id
                # Unscoped deletes are ambiguous across chats. Never infer a peer.
                with self._lock:
                    if self._closed or self._event_handler is not token or chat_id not in self._event_watches:
                        return
                    ids = (() if kind == "new" else
                           event.deleted_ids if kind == "delete" else (event.id,))
                    ids = tuple(int(mid) for mid in ids if int(mid) > 0)
                    loop = self._loop
                if loop is not None:
                    loop.call_soon_threadsafe(wake_chat, chat_id, ids)
            except Exception:
                pass  # Optional update delivery must never fail the watch.

        def wake_chat(chat_id, ids):
            try:
                with self._lock:
                    if self._closed or self._event_handler is not token:
                        return
                    for watch_id in self._event_watches.get(chat_id, ()):
                        row = self._store.execute(
                            "SELECT desired,status,retry_at FROM longterm_watches WHERE id=?", (watch_id,)).fetchone()
                        if row is not None and row["desired"] and row["status"] != "pausing":
                            self._recheck_pending.update((watch_id, mid) for mid in ids)
                            # Keep hints during RPC waits without bypassing them.
                            if not row["retry_at"]:
                                self._due[watch_id] = 0
                                self._event_pending.add(watch_id)
                                if self._wake is not None:
                                    self._wake.set()
            except Exception:
                pass

        with self._lock:
            self._event_handler = token
        try:
            for kind, builder in builders:
                async def handler(event, kind=kind):
                    await hint(event, kind)
                self._event_handlers.append((handler, builder))
                client.add_event_handler(handler, builder)
        except Exception:
            self._unregister_events()

    def _unregister_events(self):
        with self._lock:
            handlers, self._event_handlers = self._event_handlers, []
            self._event_handler = None
            self._resolved_peers.clear()
            self._event_watches.clear()
            self._event_pending.clear()
            # Recheck IDs survive reconnect/backoff until a successful fetch.
        for handler, builder in handlers:
            try:
                self._client.remove_event_handler(handler, builder)
            except Exception:
                pass

    def _refresh_event_watches(self):
        with self._lock:
            watches = {}
            if self._event_handler is not None:
                for row in self._store.execute(
                        "SELECT id FROM longterm_watches WHERE desired=1 AND status!='pausing' AND session=?",
                        (self._client_session,)):
                    peer = self._resolved_peers.get(row["id"])
                    if peer is not None:
                        watches.setdefault(peer, set()).add(row["id"])
            self._event_watches = watches

    async def _disconnect(self):
        self._unregister_events()
        if self._client is None:
            return True
        try:
            result = self._client.disconnect()
            if inspect.isawaitable(result):
                await asyncio.wait_for(result, timeout=5)
        except Exception:
            # Never open a second session/client after uncertain teardown.
            # Keep the reference for the final cleanup attempt at close.
            self._disconnect_failed = True
            return False
        self._client = None
        self._client_session = None
        return True

    async def _run(self):
        with self._lock:
            self._loop, self._wake = asyncio.get_running_loop(), asyncio.Event()
        try:
            while not self._closed:
                self._wake.clear()
                with self._lock:
                    self._refresh_event_watches()
                    rows = self._store.execute(
                        "SELECT * FROM longterm_watches WHERE desired=1" + self._scope_sql()
                        + " ORDER BY started_at,id", self._scope_args()).fetchall()
                for row in rows:
                    if self._closed:
                        break
                    watch_id = row["id"]
                    with self._lock:
                        # A store-only client may have resumed this watch while
                        # this runner retained an old polling/backoff deadline.
                        if row["status"] == "queued" and not row["retry_at"]:
                            self._due.pop(watch_id, None)
                            self._retry_counts[watch_id] = row["retry_count"] or 0
                        if not self._running(watch_id) or self._due.get(watch_id, 0) > time.monotonic():
                            continue
                        self._current = watch_id
                        self._event_pending.discard(watch_id)
                        self._task = asyncio.create_task(self._tick(row))
                        task = self._task
                    try:
                        full = await task
                        # A hint arriving during a fetch deserves another turn;
                        # do not overwrite it with the fallback deadline.
                        with self._lock:
                            immediate = full or watch_id in self._event_pending
                            self._event_pending.discard(watch_id)
                            interval = (self._event_poll_seconds if self._event_handler is not None
                                        else self._poll_seconds)
                            self._update(watch_id, interval_seconds=interval)
                            self._due[watch_id] = time.monotonic() + (0 if immediate else interval)
                    except asyncio.CancelledError:
                        pass
                    except Exception as exc:
                        disconnect = False
                        with self._lock:
                            # Pause/close may win the race with a failed fetch.
                            if self._running(watch_id):
                                seconds = getattr(exc, "seconds", None)
                                if "FloodWait" in type(exc).__name__ and isinstance(seconds, (int, float)) and math.isfinite(seconds):
                                    seconds = max(1, float(seconds))
                                    self._due[watch_id] = time.monotonic() + seconds
                                    self._update(watch_id, error="flood_wait", retry_at=(datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat())
                                elif _transient(exc):
                                    attempt = self._retry_counts.get(watch_id, 0) + 1
                                    self._retry_counts[watch_id] = attempt
                                    if attempt >= 20:
                                        self._update(watch_id, status="error", phase="error", desired=0,
                                                     auto_resume=0, error="network_retry_exhausted",
                                                     retry_count=attempt, retry_at=None)
                                    else:
                                        seconds = self._backoff(attempt)
                                        self._due[watch_id] = time.monotonic() + seconds
                                        self._update(watch_id, status="queued", error="network_retry",
                                                     retry_count=attempt,
                                                     retry_at=(datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat())
                                    disconnect = True
                                else:
                                    self._update(watch_id, status="error", phase="error", desired=0,
                                                 auto_resume=0, error=_error_code(exc), retry_at=None)
                                    disconnect = True
                        if disconnect and not self._disconnect_failed:
                            await self._disconnect()
                    finally:
                        with self._lock:
                            current = self._store.execute("SELECT * FROM longterm_watches WHERE id=?", (watch_id,)).fetchone()
                            if current is not None and (current["status"] == "pausing" or not current["desired"] and current["status"] != "error"):
                                self._update(watch_id, status="queued" if current["desired"] and not self._closed else "paused")
                            self._current, self._task = None, None
                            self._idle.notify_all()
                with self._lock:
                    active = self._store.execute("SELECT COUNT(*) FROM longterm_watches WHERE desired=1"
                                                 + self._scope_sql(), self._scope_args()).fetchone()[0]
                if not active and not self._disconnect_failed:
                    await self._disconnect()
                if self._closed:
                    break
                due = [self._due.get(row["id"], 0) for row in rows]
                timeout = max(0.01, min(self._poll_seconds, min(due) - time.monotonic())) if due else self._poll_seconds
                try:
                    await asyncio.wait_for(self._wake.wait(), timeout=timeout)
                except asyncio.TimeoutError:
                    pass
        finally:
            await self._disconnect()
            with self._lock:
                with self._store:
                    self._store.execute("UPDATE longterm_watches SET status='paused',desired=0,updated_at=? WHERE status IN (?,?,?,?)"
                                        + self._scope_sql(), (_now(), *_ACTIVE, *self._scope_args()))
                self._current, self._task = None, None
                self._loop, self._wake = None, None
                self._idle.notify_all()

    async def _resolve(self, client, row):
        source = json.loads(row["source_json"])
        tid, peer_type = source.get("telegram_id"), source["peer_type"]
        # Known typed IDs are authoritative. Username resolution is only a
        # fallback for a missing access-hash, and must pass the same ID check.
        if tid is not None:
            try:
                entity = await asyncio.wait_for(client.get_entity(_typed_peer(peer_type, int(tid))), timeout=30)
            except (ValueError, TypeError):
                if not source.get("username"):
                    raise
                entity = await asyncio.wait_for(client.get_entity(source["username"]), timeout=30)
        else:
            entity = await asyncio.wait_for(client.get_entity(source["username"]), timeout=30)
        resolved_type, resolved_id = _identity(entity)
        if resolved_type != peer_type or tid is not None and int(tid) != resolved_id:
            raise _SourceMismatch()
        if tid is None:
            source["telegram_id"] = str(resolved_id)
            self._update(row["id"], source_json=json.dumps(source))
        if self._event_handler is not None:
            from telethon.utils import get_peer_id
            with self._lock:
                self._resolved_peers[row["id"]] = get_peer_id(_typed_peer(resolved_type, resolved_id))
                self._refresh_event_watches()
        return entity, source

    def _preflight(self, row):
        """Read only: never recreate a removed database or a deleted source."""
        path = Path(row["database_path"])
        if not path.is_file():
            raise _SourceUnavailable()
        source = json.loads(row["source_json"])
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=10)) as conn:
            existing = conn.execute(
                "SELECT namespace,peer_type,telegram_id,username FROM entities WHERE id=?", (source["id"],)).fetchone()
        if existing is None:
            raise _SourceUnavailable()
        if existing[0] != "telegram" or existing[1] != source["peer_type"]:
            raise _SourceMismatch()
        known, expected = existing[2], source.get("telegram_id")
        if known is not None and expected is not None and int(known) != int(expected):
            raise _SourceMismatch()
        if known is None and (not existing[3] or str(existing[3]).lstrip("@").casefold() !=
                              str(source.get("username") or "").lstrip("@").casefold()):
            raise _SourceMismatch()
        if known is not None and expected is None:
            # Another collection may already have promoted a web-only source.
            source["telegram_id"] = str(known)
            self._update(row["id"], source_json=json.dumps(source))
            row = dict(row)
            row["source_json"] = json.dumps(source)
        return row

    async def _tick(self, row):
        watch_id = row["id"]
        if not self._running(watch_id):
            return False
        self._update(watch_id, last_tick_at=self._clock().isoformat(),
                     interval_seconds=self._event_poll_seconds if self._event_handler is not None else self._poll_seconds)
        row = self._preflight(row)
        phase = "watching" if row["phase"] == "watching" else "backfill"
        self._update(watch_id, status="queued" if row["error"] == "network_retry" else phase, phase=phase)
        if self._disconnect_failed:
            raise RuntimeError("connection_cleanup_failed")
        if self._client is None or self._client_session != row["session"]:
            if not await self._disconnect():
                raise RuntimeError("connection_cleanup_failed")
            result = self._factory(row["session"])
            result = await asyncio.wait_for(result, timeout=30) if inspect.isawaitable(result) else result
            if isinstance(result, tuple):
                result, error = result
                if error:
                    raise RuntimeError("connection_failed")
            if result is None:
                raise RuntimeError("connection_failed")
            self._client, self._client_session = result, row["session"]
            self._register_events()
        entity, source = await self._resolve(self._client, row)
        self._preflight(row)  # Source/database may disappear while resolving.
        since = _date(row["since"])
        cursor = row["cursor"]
        seen = 0
        photo_count, ocr_full = 0, False
        options = json.loads(row["options_json"])
        jev_error = row["error"] if options.get("jev") and row["error"] in (
            "jev_failed", "jev_unavailable", "jev_budget_exhausted") else None
        if jev_error == "jev_budget_exhausted":
            usage = self.jev_usage()
            if usage["classified"] < usage["limit"]:
                jev_error = None
        records, authors = [], {}
        # Fetch/author awaits finish before taking the collection write lock.
        # Pausing or cancelling discards fetched, uncommitted records; the
        # durable cursor stays put so the next tick simply refetches them.
        with Database(row["database_path"]) as db:
            # Anchor keys to the starting cursor as well as the message range.
            # Recover a committed batch before fetching: its end may differ from
            # a fresh fetch after new messages arrive or old ones are deleted.
            prefix = f"longterm-watch:{watch_id}:{cursor}:"
            pending = db.conn.execute(
                "SELECT id FROM runs WHERE import_key>=? AND import_key<? ORDER BY id",
                (prefix, prefix[:-1] + ";")).fetchall()
            for run in pending:
                self._receipt(watch_id, db, run["id"])
                if options.get("jev"):
                    jev_error = await _thread_work(self._jev_batch, row, run["id"], len(db.payload(run["id"])["posts"]))
            if pending:
                with self._lock:
                    cursor = self._row(watch_id, row["database_name"])["cursor"]
            batch_cursor = cursor
            kwargs = {"reverse": True, "min_id": cursor, "limit": 100}
            if not cursor:
                # Telegram date offsets have second precision and are exclusive.
                kwargs["offset_date"] = since - timedelta(seconds=1)
            async for message in self._client.iter_messages(entity, **kwargs):
                if not self._running(watch_id):
                    return False
                seen += 1
                if seen > 100:
                    break
                mid = int(message.id)
                if mid <= cursor:
                    continue
                posted = _date(message.date)
                if posted >= since:
                    author = await self._author_for(message, entity, authors)
                    record = self._record(row, source, entity, message, posted, author)
                    if options.get("ocr") and record["has_photo"] and not record["has_video"] and getattr(message, "document", None) is None:
                        photo_count += 1
                        try:
                            path = await download_photo(self._client, message, paths.MEDIA_DIR, watch_id)
                        except Exception as exc:
                            record["pipeline_status"].update(download_error="photo_too_large" if isinstance(exc, PhotoTooLarge) else "download_failed", ocr_done=False)
                        else:
                            record["media_path"] = path
                            record["pipeline_status"]["downloaded"] = True
                            await _thread_work(apply_ocr_record, record, path)
                    records.append(record)
                cursor = mid
                if photo_count >= self._ocr_per_tick:
                    ocr_full = True
                    break
            if not self._running(watch_id):
                return False
            if records:
                run_id = self._save(row, source, records, db, batch_cursor)
                if options.get("jev"):
                    jev_error = await _thread_work(self._jev_batch, row, run_id, len(records))
            # Pre-since messages only move the cursor, after any batch commit.
            self._update(watch_id, cursor=cursor)
            # Poll/backfill first. Rechecks never publish receipts or cursor progress.
            if seen < 100 and not ocr_full and phase == "watching":
                await self._recheck(row, source, entity, db)
        with self._lock:
            if not self._running(watch_id):
                return False
            self._retry_counts[watch_id] = 0
            # Publish successful progress and cleared retry state together.
            values = dict(status=phase, retry_count=0, error=jev_error, retry_at=None)
            if seen < 100 and not ocr_full:
                values.update(status="watching", phase="watching")
            self._update(watch_id, **values)
        with self._lock:
            more = any(wid == watch_id for wid, _ in self._recheck_pending)
        return ocr_full or seen >= 100 or more or bool(self._reconcile_pending.get(watch_id))

    def _jev_batch(self, row, run_id, batch_size):
        """Reserve a global cap before IO; no store lock spans model calls.

        Completed attempts consume the daily ledger (including failed HTTP
        attempts). A crash conservatively retains its reservation. Batch claims
        prevent paid replay after a crash between the commit and the checkpoint.
        """
        classifier = None
        day, reserved = None, 0
        claimed = False
        error = None
        try:
            key = self._jev_key_provider()
            if not isinstance(key, str) or not key.strip():
                self._update(row["id"], error="jev_unavailable")
                return "jev_unavailable"
            with self._lock, self._store:
                self._store.execute("BEGIN IMMEDIATE")
                if self._store.execute("SELECT 1 FROM watch_jev_batches WHERE database_path=? AND run_id=?",
                                       (row["database_path"], run_id)).fetchone():
                    return None
                usage = self.jev_usage()
                day = usage["day"]
                reserved = min(batch_size, max(0, usage["limit"] - usage["classified"]))
                if not reserved:
                    self._update(row["id"], error="jev_budget_exhausted")
                    return "jev_budget_exhausted"
                self._store.execute("INSERT INTO jev_usage(day,classified) VALUES(?,?) "
                                    "ON CONFLICT(day) DO UPDATE SET classified=classified+excluded.classified", (day, reserved))
                self._store.execute("INSERT INTO watch_jev_batches VALUES(?,?,?,?)",
                                    (row["database_path"], run_id, day, reserved))
            claimed = True
            classifier = CollectionJev(limit=reserved, api_key=key)
            classifier.process_run(row["database_path"], run_id)
        except Exception:
            self._update(row["id"], error="jev_failed")
            error = "jev_failed"
        finally:
            if claimed:
                # Preserve unknown outcomes conservatively; return unused slots
                # when the classifier can report its exact number of attempts.
                used = getattr(classifier, "attempts_total", reserved) if classifier is not None else 0
                used = max(0, min(reserved, used))
                with self._lock, self._store:
                    self._store.execute("UPDATE jev_usage SET classified=classified-? WHERE day=?", (reserved - used, day))
                    self._store.execute("UPDATE watch_jev_batches SET reserved=? WHERE database_path=? AND run_id=?",
                                        (used, row["database_path"], run_id))
        if error is None:
            usage = self.jev_usage()
            if usage["classified"] >= usage["limit"]:
                error = "jev_budget_exhausted"
                self._update(row["id"], error=error)
        return error

    async def _recheck(self, row, source, entity, db):
        watch_id = row["id"]
        # Original collection runs identify this watch's observations without
        # extending the age window through later rechecks. Scope to the source.
        last = row["last_reconciled_at"]
        if watch_id not in self._reconcile_pending and (not last or
                (datetime.now(timezone.utc) - _date(last)).total_seconds() >= self._reconcile_seconds):
            cutoff = (datetime.now(timezone.utc) - timedelta(days=self._reconcile_days)).isoformat()
            prefix = f"longterm-watch:{watch_id}:"
            ids = db.conn.execute("""SELECT DISTINCT CAST(m.message_id AS INTEGER) AS mid
                FROM messages m JOIN run_messages rm ON rm.message_id=m.id JOIN runs r ON r.id=rm.run_id
                WHERE m.entity_id=? AND r.created_at>=? AND r.import_key LIKE ?
                AND r.import_key NOT LIKE ? ORDER BY mid DESC LIMIT 1000""",
                (source["id"], cutoff, prefix + "%", prefix + "recheck:%")).fetchall()
            self._reconcile_pending[watch_id] = {r[0] for r in ids}
        with self._lock:
            hints = {mid for wid, mid in self._recheck_pending if wid == watch_id}
        periodic = self._reconcile_pending.get(watch_id, set())
        ids = sorted(hints | periodic)[:100]
        if not ids:
            if watch_id in self._reconcile_pending:
                self._update(watch_id, last_reconciled_at=_now())
                del self._reconcile_pending[watch_id]
            return
        placeholders = ",".join("?" for _ in ids)
        existing = {int(r["message_id"]): r for r in db.conn.execute(
            f"SELECT * FROM messages WHERE entity_id=? AND message_id IN ({placeholders})",
            (source["id"], *map(str, ids)))}
        # Unknown event IDs must not create new messages outside cursor polling.
        wanted = [mid for mid in ids if mid in existing]
        with self._lock:
            consumed = {(watch_id, mid) for mid in ids} & self._recheck_pending
            self._recheck_pending.difference_update(consumed)
        try:
            await self._recheck_batch(row, source, entity, db, ids, wanted, existing)
        except BaseException:
            with self._lock:
                self._recheck_pending.update(consumed)
            raise
        if not self._running(watch_id):
            with self._lock:
                self._recheck_pending.update(consumed)
            return
        periodic.difference_update(ids)
        if watch_id in self._reconcile_pending and not periodic:
            self._update(watch_id, last_reconciled_at=_now())
            del self._reconcile_pending[watch_id]

    async def _recheck_batch(self, row, source, entity, db, ids, wanted, existing):
        watch_id = row["id"]
        records, deleted, restored = [], [], []
        if wanted:
            fetched = await asyncio.wait_for(self._client.get_messages(entity, ids=wanted), timeout=30)
            # Fail closed on malformed/partial responses; only explicit None is a deletion.
            if len(fetched) != len(wanted):
                raise OSError("incomplete_recheck")
            authors = {}
            for mid, message in zip(wanted, fetched):
                if message is None:
                    if not existing[mid]["deleted_at"]:
                        deleted.append(mid)
                    continue
                if int(message.id) != mid:
                    raise OSError("mismatched_recheck")
                record = self._record(row, source, entity, message, _date(message.date),
                                     await self._author_for(message, entity, authors))
                if record["text"] != existing[mid]["text"] or record["edited_at"] != existing[mid]["edited_at"]:
                    records.append(record)
                if existing[mid]["deleted_at"]:
                    restored.append(mid)
        if not self._running(watch_id):
            return
        # Synchronous writes; pause/delete waits for this writer as for ingestion.
        self._preflight(row)
        if records:
            fingerprint = {"ids": ids, "versions": [(r["message_id"], r["edited_at"], r["text"]) for r in records]}
            digest = hashlib.sha256(json.dumps(fingerprint, ensure_ascii=False).encode()).hexdigest()
            self._save(row, source, records, db, None,
                       import_key=f"longterm-watch:{watch_id}:recheck:{ids[0]}-{ids[-1]}:{digest}")
        with db.conn:
            for mid in deleted:
                db.conn.execute("UPDATE messages SET deleted_at=? WHERE entity_id=? AND message_id=? AND deleted_at IS NULL",
                                (_now(), source["id"], str(mid)))
            for mid in restored:
                db.conn.execute("UPDATE messages SET deleted_at=NULL WHERE entity_id=? AND message_id=?",
                                (source["id"], str(mid)))
                logging.getLogger(__name__).info("Telegram message restored watch=%s message=%s", watch_id, mid)

    async def _author_for(self, message, entity, cache):
        author = _author_of(message, entity)
        if author or getattr(entity, "broadcast", False):
            return author
        if getattr(message, "sender", None) is not None:
            return ""
        key = getattr(message, "sender_id", None)
        get_sender = getattr(message, "get_sender", None)
        if key is None or not callable(get_sender):
            return ""
        if key not in cache:
            try:  # Tên người gửi là phụ; lỗi mạng không được chặn việc lưu tin.
                cache[key] = await get_sender()
            except Exception:
                cache[key] = None
        person = cache[key]
        if person is None or getattr(person, "id", None) == getattr(entity, "id", None):
            return ""
        name = " ".join(part for part in (getattr(person, "first_name", None),
                                          getattr(person, "last_name", None)) if part).strip()
        return name or str(getattr(person, "title", None) or getattr(person, "username", None) or "").strip()

    def _record(self, row, source, entity, message, posted, author):
        watch_id, mid = row["id"], int(message.id)
        text = clean_text(getattr(message, "message", None) or "")
        edited = as_utc(getattr(message, "edit_date", None))
        username = str(getattr(entity, "username", None) or "")
        has_photo = getattr(message, "photo", None) is not None
        has_video = getattr(message, "video", None) is not None
        media_types = (["photo"] if has_photo else []) + (["video"] if has_video else [])
        record = {"message_id": str(mid), "chat_id": int(entity.id),
                  "peer_type": source["peer_type"], "entity_kind": source.get("kind") or "unknown",
                  "channel": username or str(entity.id),
                  "channel_title": str(getattr(entity, "title", None) or source.get("title") or ""),
                  "author": author,
                  "views": getattr(message, "views", 0) or 0,
                  "forwards": getattr(message, "forwards", 0) or 0,
                  "replies": (getattr(message.replies, "replies", 0)
                              if getattr(message, "replies", None) else 0),
                  "text": text, "posted_at": posted.isoformat(), "collected_at": _now(),
                  "edited_at": edited.isoformat() if edited else None,
                  "url": f"https://t.me/{username}/{mid}" if username else "",
                  "source": "telegram-api", "watch_id": watch_id,
                  "has_media": bool(getattr(message, "media", None) is not None or media_types),
                  "has_photo": has_photo, "has_video": has_video,
                  "media_types": media_types, "media_count": len(media_types),
                  "pipeline_status": {"collected": True, "downloaded": False}}
        # Tin theo dõi cũng phải có điểm heuristic như tin thu thập qua CLI,
        # nếu không bảng Tin nhắn hiện "Chưa chấm" dù quy tắc chạy cục bộ.
        from .propagation import forward_fields
        record.update(forward_fields(message))
        record["analysis"] = analyze(record)
        return record

    def _save(self, row, source, records, db, cursor, *, import_key=None):
        # Synchronous: cancellation cannot report 'paused' halfway through
        # this batch commit and its receipt in the separate watch database.
        watch_id = row["id"]
        # Hold the collection write lock while checking source ownership. A
        # concurrent delete must not slip between this check and _entity's upsert.
        if not Path(row["database_path"]).is_file():
            raise _SourceUnavailable()
        db.conn.execute("BEGIN IMMEDIATE")
        existing = db.conn.execute("SELECT namespace,peer_type,telegram_id,username FROM entities WHERE id=?",
                                   (source["id"],)).fetchone()
        if existing is None:
            raise _SourceUnavailable()
        if (existing[0] != "telegram" or existing[1] != source["peer_type"] or
                existing[2] is not None and int(existing[2]) != int(source["telegram_id"]) or
                existing[2] is None and str(existing[3] or "").casefold() != str(source.get("username") or "").casefold()):
            raise _SourceMismatch()
        run_id = db.save_payload({"backend": "telethon-longterm-watch", "posts": records},
                                 tool="longterm-watch", source="longterm-watch",
                                 import_key=import_key or f"longterm-watch:{watch_id}:{cursor}:{records[0]['message_id']}-{records[-1]['message_id']}",
                                 analyzer_version=ANALYZER_VERSION)
        if import_key is None:
            self._receipt(watch_id, db, run_id)
        return run_id

    def _receipt(self, watch_id, db, run_id):
        # Read the immutable committed batch, including on crash replay. Never
        # present newer fetched text as saved progress or count a message twice.
        committed = db.payload(run_id)["posts"]
        latest = max(committed, key=lambda record: int(record["message_id"]))
        mid = int(latest["message_id"])
        with self._lock, self._store:
            inserted = 0
            for record in committed:
                inserted += self._store.execute(
                    "INSERT OR IGNORE INTO longterm_watch_receipts(watch_id,message_id,run_id) VALUES(?,?,?)",
                    (watch_id, int(record["message_id"]), run_id)).rowcount
            self._store.execute(
                "UPDATE longterm_watches SET cursor=MAX(cursor,?),collected_count=collected_count+?,"
                "last_message_at=?,last_message_id=?,last_text=?,updated_at=? WHERE id=?",
                (mid, inserted, latest["posted_at"], mid, latest["text"][:500], _now(), watch_id))


def _author_of(message, entity) -> str:
    """Best-effort sender label from data Telegram already returned."""
    author = str(getattr(message, "post_author", None) or "").strip()
    if author:
        return author
    sender = getattr(message, "sender", None)
    if sender is None:
        return ""
    if getattr(sender, "id", None) == getattr(entity, "id", None):
        return str(getattr(entity, "title", None) or "") if getattr(entity, "broadcast", False) else ""
    name = " ".join(part for part in (getattr(sender, "first_name", None),
                                      getattr(sender, "last_name", None)) if part).strip()
    return name or str(getattr(sender, "title", None) or getattr(sender, "username", None) or "").strip()


class _SourceMismatch(ValueError):
    pass


class _SourceUnavailable(RuntimeError):
    pass
