"""Offline dashboard tests. Every database, media file, and backup is temporary."""
from contextlib import closing, contextmanager
from email.message import Message
import hashlib
import http.client
import io
import json
import os
from pathlib import Path
import sqlite3
import stat
import sys
import tempfile
import time
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import ANY, Mock, patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from telegram_demo import dashboard_service as ds
from telegram_demo import incitement
from telegram_demo.storage import APPLICATION_ID, Database
from telegram_demo.text_classifier import ClassifierStore


class FakeWatchManager:
    """No worker, Telegram client, process, or model is created by API tests."""
    def __init__(self):
        self.items = []
        self.calls = []
        self.closed = 0
        self.error = None

    def list(self, name):
        self.calls.append(("list", name))
        if self.error:
            raise self.error
        return [dict(item) for item in self.items if item["db"] == name]

    def create(self, database, name, source, since, session=""):
        self.calls.append(("create", database, name, source, since, session))
        if self.error:
            raise self.error
        item = {"id": "a" * 32, "db": name, "database_name": name,
                "source_id": source["id"], "source_title": source["title"],
                "source_username": source["username"], "since": since, "status": "queued",
                "phase": "queued", "started_at": None, "updated_at": "2026-01-01T00:00:00Z",
                "last_message_at": None, "last_message_id": None, "last_text": "",
                "collected_count": 0, "cursor": None, "error": None, "retry_at": None,
                "database": str(database), "session": session, "api_hash": "DO_NOT_EXPOSE"}
        self.items.append(item)
        return dict(item)

    def _change(self, action, watch_id, name):
        self.calls.append((action, watch_id, name))
        if self.error:
            raise self.error
        item = next((item for item in self.items if item["id"] == watch_id and item["db"] == name), None)
        if item is None:
            raise LookupError("private path/session must not escape")
        item["status"] = "paused" if action == "pause" else "queued"
        return dict(item)

    def pause(self, watch_id, name):
        return self._change("pause", watch_id, name)

    def resume(self, watch_id, name):
        return self._change("resume", watch_id, name)

    def delete(self, watch_id, name):
        self._change("delete", watch_id, name)
        self.items = [item for item in self.items if not (item["id"] == watch_id and item["db"] == name)]
        return {"deleted": True, "id": watch_id}

    def close(self):
        self.closed += 1


class DashboardTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        for directory in ("data", "media", "sessions", "json_folder", "static"):
            (self.root / directory).mkdir()
        self.patcher = patch.multiple(ds, PROJECT_ROOT=self.root, DATA_DIR=self.root / "data",
                                     MEDIA_DIR=self.root / "media", SESSIONS_DIR=self.root / "sessions",
                                     JSON_DIR=self.root / "json_folder", STATIC_DIR=self.root / "static")
        self.patcher.start()
        self.dbpath = self.root / "data" / "test.sqlite3"
        with Database(self.dbpath) as db:
            db.save_payload({"backend": "web", "posts": [
                {"channel": "publicone", "message_id": 1, "text": "Cảnh báo chuyển tiền", "posted_at": "2026-01-14T12:00:00Z", "url": "https://t.me/publicone/1", "analysis": {"scam_score": 95, "level": "cao", "scam_category_vi": "Từ khoá"}},
                {"channel": "publicone", "message_id": 2, "text": "Tin thường", "posted_at": "2026-01-12T12:00:00Z", "analysis": {"scam_score": 5, "level": "thấp"}},
                {"channel": "sample", "message_id": 3, "text": "Demo only", "source": "demo", "posted_at": "2026-01-14T13:00:00Z"},
            ]}, tool="test", source="test")
            store = ClassifierStore(db)
            self.classification(store, 1, "Cảnh báo chuyển tiền", "call_to_violence")
            self.classification(store, 1, "Cảnh báo chuyển tiền", "criticism")
            self.classification(store, 2, "Tin thường", "insufficient_information")
            db.save_payload({"backend": "web", "profiles": [{"username": "publicone", "title": "Public One", "kind": "user", "phone": "+12345", "bio": "Saved public bio", "api_hash": "DO_NOT_EXPOSE", "common_groups": [{"id": 3, "title": "Visible", "auth_key": "DO_NOT_EXPOSE"}]}]})
        self.app = ds.DashboardApp(self.dbpath)
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(self.patcher.stop)
        self.addCleanup(self.app.close)

    @staticmethod
    def classification(store, mid, text, label=None, status="success"):
        store.save({"message_row_id": mid, "input_sha256": hashlib.sha256(text.encode()).hexdigest(),
                    "state": {"text": text}, "source": {"api_hash": "DO_NOT_EXPOSE"}},
                   batch_id="test", provider="test", model="test-model", backend_key="test",
                   status=status, label=label, error_code="http_error" if status == "error" else None)

    def telegram_session(self, name="tg_session", auth_key=b"fixture-auth-key"):
        path = self.root / "sessions" / f"{name}.session"
        with closing(sqlite3.connect(path)) as conn:
            conn.execute("CREATE TABLE sessions (auth_key BLOB)")
            conn.execute("INSERT INTO sessions VALUES (?)", (auth_key,))
            conn.commit()
        interpreter = self.root / ".venv-api" / "bin" / "python"
        interpreter.parent.mkdir(parents=True, exist_ok=True)
        interpreter.write_text("fake", encoding="utf-8")
        return path

    def fake_watches(self):
        manager = FakeWatchManager()
        constructor = Mock(return_value=manager)
        module = SimpleNamespace(WatchManager=constructor)
        patcher = patch.dict(sys.modules, {"telegram_demo.longterm_watch": module})
        patcher.start()
        self.addCleanup(patcher.stop)
        return manager, constructor

    def test_watch_retry_fields_and_auto_resume_constructor_without_sockets(self):
        manager, constructor = self.fake_watches()
        manager.items.append({"id": "a" * 32, "db": "test.sqlite3", "status": "queued",
                              "error": "network_retry", "retry_count": 3,
                              "retry_at": "2026-01-01T00:00:20+00:00",
                              "database_path": "/private/collection", "session": "private-session"})
        result = self.app.watches("test.sqlite3")
        constructor.assert_called_once_with(self.root / "data" / "dashboard.sqlite3", auto_resume=True,
                                            maintenance_db_path=self.dbpath,
                                            alert_databases=ANY, alert_config_path=self.root / "json_folder/dashboard_secrets.json",
                                            jev_key_provider=ANY)
        self.assertEqual(result["items"], [{"id": "a" * 32, "db": "test.sqlite3", "status": "queued",
                                            "error": "network_retry", "retry_count": 3,
                                            "retry_at": "2026-01-01T00:00:20+00:00"}])

    def watch_source(self, username="watched", kind="channel", peer_type="channel", namespace="telegram", collected=True):
        with Database(self.dbpath) as db:
            source_id = db._entity(namespace, username=username, kind=kind, peer_type=peer_type)
            if collected:
                run_id = db.conn.execute("SELECT MIN(id) FROM runs").fetchone()[0]
                db.conn.execute("INSERT INTO group_summaries VALUES(?,?,?,?,?)", (run_id, source_id, 0, "", "{}"))
            db.conn.commit()
        return source_id

    def test_bootstrap_reports_server_older_than_sources_on_disk(self):
        from telegram_demo.dashboard_core import settings
        self.assertIs(self.app.bootstrap("token")["server_stale"], False)
        with patch.object(settings, "source_fingerprint", return_value="changed-on-disk"):
            self.assertIs(self.app.bootstrap("token")["server_stale"], True)
        fingerprint = settings.source_fingerprint()
        self.assertRegex(fingerprint, r"^[0-9a-f]{64}$")
        self.assertEqual(fingerprint, settings.source_fingerprint())

    def test_watch_list_is_lazy_readonly_and_only_lists_collected_real_chat_sources(self):
        manager, constructor = self.fake_watches()
        expected = {self.watch_source(), self.watch_source("legacy", kind="unknown"),
                    self.watch_source("group", kind="group", peer_type="chat")}
        with Database(self.dbpath) as db:
            db.save_payload({"backend": "api", "posts": [{"channel": "messagesonly", "message_id": 600,
                                                        "text": "Collected message without summary"}]}, "collect")
            expected.add(db.conn.execute("SELECT id FROM entities WHERE username='messagesonly'").fetchone()[0])
        for username, kind, peer, namespace, collected in (
                ("profile", "channel", "channel", "telegram", False),
                ("demo", "channel", "channel", "demo", True),
                ("person", "user", "user", "telegram", True),
                ("bot", "bot", "channel", "telegram", True),
                ("wrongpeer", "channel", "user", "telegram", True),
                ("untypedgroup", "group", "group", "telegram", True)):
            self.watch_source(username, kind, peer, namespace, collected)
        self.app.bootstrap("fixture")
        constructor.assert_not_called()
        self.assertIsNone(self.app._watches)
        before = self.dbpath.read_bytes()
        server = self.start_server()
        with patch.object(ds.subprocess, "Popen", side_effect=AssertionError("no process")), \
                patch.object(ds.urllib.request, "urlopen", side_effect=AssertionError("no Telegram network")), \
                patch.object(self.app, "_session", side_effect=AssertionError("no session on list")):
            status, _, raw = self.request(server, "GET", "/api/watches?db=test.sqlite3")
        self.assertEqual(status, 200, raw)
        response = json.loads(raw)
        self.assertEqual(response["items"], [])
        self.assertEqual({source["id"] for source in response["sources"]}, expected)
        self.assertTrue(all(set(source) == {"id", "title", "username", "kind"} for source in response["sources"]))
        self.assertTrue(response["now"].endswith("+00:00"))
        constructor.assert_called_once_with(self.root / "data" / "dashboard.sqlite3", auto_resume=True,
                                            maintenance_db_path=self.dbpath,
                                            alert_databases=ANY, alert_config_path=self.root / "json_folder/dashboard_secrets.json",
                                            jev_key_provider=ANY)
        self.assertEqual(manager.calls, [("list", "test.sqlite3")])
        self.assertEqual(before, self.dbpath.read_bytes())
        for query in ("", "?db=", "?db=test.sqlite3&extra=1", "?db=test.sqlite3&db=test.sqlite3"):
            self.assertEqual(self.request(server, "GET", "/api/watches" + query)[0], 400)
        self.app.close()
        self.app.close()
        self.assertEqual(manager.closed, 1)

    def test_watch_routes_create_pause_resume_and_token_guards(self):
        manager, _ = self.fake_watches()
        source_id = self.watch_source()
        self.telegram_session()
        server = self.start_server()
        token = json.loads(self.request(server, "GET", "/api/bootstrap")[2])["token"]
        auth = {"X-Dashboard-Token": token}
        payload = {"db": "test.sqlite3", "source_id": source_id, "since": "2020-01-02T10:00:00+07:00"}
        self.assertEqual(self.request(server, "POST", "/api/watches", payload)[0], 403)
        self.assertEqual(self.request(server, "POST", "/api/watches", payload, {"X-Dashboard-Token": "wrong"})[0], 403)
        self.assertEqual(self.request(server, "POST", "/api/watches", payload, {**auth, "Origin": "https://evil.invalid"})[0], 403)
        with patch.object(ds.subprocess, "Popen", side_effect=AssertionError("no process")), \
                patch.object(ds.urllib.request, "urlopen", side_effect=AssertionError("no network")):
            status, _, raw = self.request(server, "POST", "/api/watches", payload, auth)
        self.assertEqual(status, 200, raw)
        watch = json.loads(raw)["watch"]
        self.assertEqual((watch["status"], watch["since"]), ("queued", "2020-01-02T03:00:00Z"))
        create_call = manager.calls[-1]
        self.assertEqual(create_call[1:3], (self.dbpath, "test.sqlite3"))
        self.assertEqual(create_call[-1], "tg_session")
        self.assertTrue({"id", "namespace", "peer_type", "telegram_id", "first_seen", "last_seen"} <= set(create_call[3]))
        self.assertNotIn(str(self.root), raw.decode())
        self.assertNotIn(b"DO_NOT_EXPOSE", raw)
        self.assertNotIn("session", watch)
        for action, expected in (("pause", "paused"), ("resume", "queued")):
            route = f"/api/watches/{watch['id']}/{action}"
            self.assertEqual(self.request(server, "POST", route, {"db": "test.sqlite3"})[0], 403)
            status, _, raw = self.request(server, "POST", route, {"db": "test.sqlite3"}, auth)
            self.assertEqual(status, 200, raw)
            self.assertEqual(json.loads(raw)["watch"]["status"], expected)
        listing = json.loads(self.request(server, "GET", "/api/watches?db=test.sqlite3")[2])
        self.assertEqual(listing["items"][0]["id"], watch["id"])
        self.assertNotIn("DO_NOT_EXPOSE", json.dumps(listing))
        self.assertNotIn(str(self.root), json.dumps(listing))

    def test_watch_strict_source_date_database_and_body_validation(self):
        manager, constructor = self.fake_watches()
        source_id = self.watch_source()
        forbidden = [self.watch_source("demo", namespace="demo"),
                     self.watch_source("user", kind="user", peer_type="user"),
                     self.watch_source("bot", kind="bot"), self.watch_source("profile", collected=False)]
        self.telegram_session()
        server = self.start_server()
        auth = {"X-Dashboard-Token": json.loads(self.request(server, "GET", "/api/bootstrap")[2])["token"]}
        payload = {"db": "test.sqlite3", "source_id": source_id, "since": "2020-01-01T00:00:00Z"}
        for bad in (True, False, 0, -1, 1.0, "1", None, 2**63):
            self.assertEqual(self.request(server, "POST", "/api/watches", {**payload, "source_id": bad}, auth)[0], 400)
        for bad in (999999, *forbidden):
            status, _, raw = self.request(server, "POST", "/api/watches", {**payload, "source_id": bad}, auth)
            self.assertEqual(status, 404, raw)
            self.assertEqual(json.loads(raw)["code"], "invalid_source")
        for bad in ("2020-01-01", "2020-01-01T00:00:00", "2020-01-01 00:00:00Z", "2020-02-31T00:00:00Z",
                    "2020-01-01T00:00:00+99:00", "2020-01-01T00:00:00+01:99",
                    "9999-01-01T00:00:00Z", "tomorrow", "", True, None):
            status, _, raw = self.request(server, "POST", "/api/watches", {**payload, "since": bad}, auth)
            self.assertEqual(status, 400, (bad, raw))
        for bad in ("../test.sqlite3", "unknown.sqlite3", "test-backup.sqlite3", "", None, 1):
            self.assertIn(self.request(server, "POST", "/api/watches", {**payload, "db": bad}, auth)[0], (400, 404))
        for bad in ({}, [], {**payload, "session": "tg_session"}, {"db": "test.sqlite3", "source_id": source_id}):
            self.assertEqual(self.request(server, "POST", "/api/watches", bad, auth)[0], 400)
        with self.assertRaises(ds.DashboardError):
            self.app.create_watch(None)
        self.assertEqual(self.request(server, "POST", "/api/watches?db=test.sqlite3", payload, auth)[0], 400)
        constructor.assert_not_called()
        self.assertEqual(manager.calls, [])

    def test_watch_resume_revalidates_deleted_or_uncollected_sources_and_database(self):
        manager, _ = self.fake_watches()
        source_id = self.watch_source()
        self.telegram_session()
        watch = self.app.create_watch({"db": "test.sqlite3", "source_id": source_id, "since": "2020-01-01T00:00:00Z"})["watch"]
        self.app.change_watch(watch["id"], "pause", {"db": "test.sqlite3"})
        with Database(self.root / "data" / "other.sqlite3"):
            pass
        server = self.start_server()
        auth = {"X-Dashboard-Token": json.loads(self.request(server, "GET", "/api/bootstrap")[2])["token"]}
        for action in ("pause", "resume"):
            route = f"/api/watches/{watch['id']}/{action}"
            for bad in ({}, {"db": "test.sqlite3", "extra": True}, {"db": None}):
                self.assertEqual(self.request(server, "POST", route, bad, auth)[0], 400)
            self.assertEqual(self.request(server, "POST", route, {"db": "other.sqlite3"}, auth)[0], 404)
            self.assertEqual(self.request(server, "POST", f"/api/watches/{'b' * 32}/{action}", {"db": "test.sqlite3"}, auth)[0], 404)
        self.assertEqual(self.request(server, "POST", "/api/watches/bad/resume", {"db": "test.sqlite3"}, auth)[0], 404)
        with Database(self.dbpath) as db:
            db.conn.execute("DELETE FROM group_summaries WHERE entity_id=?", (source_id,))
            db.conn.commit()
        resume_count = len([call for call in manager.calls if call[0] == "resume"])
        route = f"/api/watches/{watch['id']}/resume"
        self.assertEqual(self.request(server, "POST", route, {"db": "test.sqlite3"}, auth)[0], 404)
        with Database(self.dbpath) as db:
            db.delete_source(entity_id=source_id)
        self.assertEqual(self.request(server, "POST", route, {"db": "test.sqlite3"}, auth)[0], 404)
        self.assertEqual(len([call for call in manager.calls if call[0] == "resume"]), resume_count)
        with self.app.read_db() as conn:
            self.assertIsNone(conn.execute("SELECT id FROM entities WHERE id=?", (source_id,)).fetchone())

    def test_watch_delete_route_guards_scope_exact_body_and_no_source_session_validation(self):
        manager, _ = self.fake_watches()
        source_id = self.watch_source()
        self.telegram_session()
        watch = self.app.create_watch({"db": "test.sqlite3", "source_id": source_id,
                                       "since": "2020-01-01T00:00:00Z"})["watch"]
        with Database(self.dbpath) as db:
            db.delete_source(source_id)
        with Database(self.root / "data" / "other.sqlite3"):
            pass
        server = self.start_server()
        auth = {"X-Dashboard-Token": json.loads(self.request(server, "GET", "/api/bootstrap")[2])["token"]}
        route, payload = f"/api/watches/{watch['id']}/delete", {"db": "test.sqlite3"}
        before = list(manager.calls)
        for headers in ({}, {"X-Dashboard-Token": "wrong"}, {**auth, "Origin": "https://evil.invalid"},
                        {**auth, "Host": "evil.invalid"}, {**auth, "Sec-Fetch-Site": "cross-site"}):
            self.assertEqual(self.request(server, "POST", route, payload, headers)[0], 403)
        self.assertEqual(manager.calls, before)
        for bad in ({}, [], {"db": "test.sqlite3", "extra": True}, {"db": None}, {"db": 3}):
            self.assertEqual(self.request(server, "POST", route, bad, auth)[0], 400)
        for bad in ("../test.sqlite3", "unknown.sqlite3", ""):
            self.assertIn(self.request(server, "POST", route, {"db": bad}, auth)[0], (400, 404))
        self.assertEqual(self.request(server, "POST", route + "?db=test.sqlite3", payload, auth)[0], 400)
        for bad_id in ("bad", "a" * 31, "A" * 32, "g" * 32, "b" * 32):
            self.assertEqual(self.request(server, "POST", f"/api/watches/{bad_id}/delete", payload, auth)[0], 404)
        self.assertEqual(self.request(server, "POST", route, {"db": "other.sqlite3"}, auth)[0], 404)
        self.assertEqual(len(manager.items), 1)
        for error in (RuntimeError("private secret"), sqlite3.OperationalError("private secret")):
            manager.error = error
            status, _, raw = self.request(server, "POST", route, payload, auth)
            self.assertEqual(status, 409, raw)
            self.assertEqual(json.loads(raw)["code"], "watch_unavailable")
            self.assertNotIn(b"secret", raw)
            self.assertEqual(len(manager.items), 1)
        manager.error = None
        with patch.object(self.app, "_session", side_effect=AssertionError("no session validation")), \
                patch.object(self.app, "_watch_source", side_effect=AssertionError("no source validation")), \
                patch.object(ds.subprocess, "Popen", side_effect=AssertionError("no process")), \
                patch.object(ds.urllib.request, "urlopen", side_effect=AssertionError("no network")):
            status, _, raw = self.request(server, "POST", route, payload, auth)
        self.assertEqual(status, 200, raw)
        self.assertEqual(json.loads(raw), {"deleted": True, "id": watch["id"]})
        self.assertEqual(manager.items, [])
        self.assertEqual(self.request(server, "POST", route, payload, auth)[0], 404)

    def test_watch_delete_real_manager_preserves_temp_collection_and_is_durable(self):
        from telegram_demo.longterm_watch import WatchManager
        source_id = self.watch_source()
        store_path = self.root / "data" / "dashboard.sqlite3"
        manager = WatchManager(store_path, connection_factory=Mock(side_effect=AssertionError("no client")))
        self.app._watches = manager
        source = {"id": source_id, "namespace": "telegram", "peer_type": "channel",
                  "username": "watched", "telegram_id": None, "title": "Fixture", "kind": "channel"}
        with patch.object(manager, "_start"):
            watch = manager.create(self.dbpath, "test.sqlite3", source, "2020-01-01T00:00:00Z")
        manager.pause(watch["id"], "test.sqlite3")
        with manager._lock, manager._store:
            manager._store.execute("INSERT INTO longterm_watch_receipts VALUES(?,?,?)", (watch["id"], 1, 1))
        with closing(sqlite3.connect(self.dbpath)) as conn:
            before = list(conn.iterdump())
        server = self.start_server()
        auth = {"X-Dashboard-Token": json.loads(self.request(server, "GET", "/api/bootstrap")[2])["token"]}
        with patch.object(self.app, "_session", side_effect=AssertionError("no session validation")):
            status, _, raw = self.request(server, "POST", f"/api/watches/{watch['id']}/delete", {"db": "test.sqlite3"}, auth)
        self.assertEqual(status, 200, raw)
        self.assertEqual(json.loads(raw), {"deleted": True, "id": watch["id"]})
        with closing(sqlite3.connect(self.dbpath)) as conn:
            self.assertEqual(list(conn.iterdump()), before)
        with closing(sqlite3.connect(store_path)) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM longterm_watch_receipts").fetchone()[0], 0)
            self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])
        self.assertIsNone(manager._thread)
        manager._factory.assert_not_called()
        manager.close()
        restarted = WatchManager(store_path, connection_factory=Mock(side_effect=AssertionError("no client")))
        try:
            self.assertEqual(restarted.list("test.sqlite3"), [])
            self.assertIsNone(restarted._thread)
        finally:
            restarted.close()

    def test_watch_requires_existing_session_and_sanitizes_manager_errors(self):
        manager, constructor = self.fake_watches()
        source_id = self.watch_source()
        payload = {"db": "test.sqlite3", "source_id": source_id, "since": "2020-01-01T00:00:00Z"}
        with self.assertRaises(ds.DashboardError) as raised:
            self.app.create_watch(payload)
        self.assertEqual(raised.exception.code, "session_required")
        constructor.assert_not_called()
        self.assertEqual(list((self.root / "sessions").iterdir()), [])
        self.telegram_session()
        server = self.start_server()
        auth = {"X-Dashboard-Token": json.loads(self.request(server, "GET", "/api/bootstrap")[2])["token"]}
        for error, expected in ((ValueError("/private/key secret"), 400), (LookupError("/private/key secret"), 404),
                                (RuntimeError("/private/key secret"), 409), (sqlite3.OperationalError("/private/key secret"), 409)):
            manager.error = error
            status, _, raw = self.request(server, "POST", "/api/watches", payload, auth)
            self.assertEqual(status, expected, raw)
            self.assertNotIn(b"private", raw)
            self.assertNotIn(b"secret", raw)

    def test_telegram_jobs_use_api_and_logged_in_session_without_ui_options(self):
        self.telegram_session()
        operations = (
            ("collect", {"channels": "publicone"}),
            ("lookup", {"username": "123456789"}),
            ("search", {"keyword": "tin tức"}),
            ("linked_groups", {"channels": "publicone"}),
            ("download", {"url": "https://t.me/publicone/42"}),
        )
        for kind, submitted in operations:
            with self.subTest(kind=kind):
                argv, params, _ = self.app.build_job(kind, None, submitted, "fixture")
                self.assertEqual(params["session"], "tg_session")
                self.assertEqual(argv[argv.index("--session") + 1], "tg_session")
                self.assertEqual(argv[0], str(self.root / ".venv-api" / "bin" / "python"))
                self.assertNotIn("--login", argv)
                if kind in ("collect", "lookup", "search"):
                    self.assertEqual(params["backend"], "api")
                if kind == "collect":
                    self.assertIn("--non-interactive", argv)
                if kind in ("lookup", "search"):
                    self.assertIn("--api", argv)
                self.assertNotIn("session", submitted)
                self.assertNotIn("backend", submitted)

    def test_media_download_album_flag_and_library_routing(self):
        self.telegram_session()
        argv, params, _ = self.app.build_job("download", None, {"url": "https://t.me/publicone/42"}, "fixture")
        self.assertNotIn("--album", argv)
        self.assertEqual((params["album"], params["library"]), (False, "video"))
        argv, params, _ = self.app.build_job(
            "download", None, {"url": "https://t.me/publicone/42", "album": True, "library": "image"}, "fixture")
        self.assertEqual(argv[-1], "--album")
        self.assertNotIn("image", argv, "library only routes the UI link")
        for bad in ({"album": "yes"}, {"library": "../x"}, {"library": "audio"}):
            with self.subTest(bad=bad), self.assertRaises(ds.DashboardError):
                self.app.build_job("download", None, {"url": "https://t.me/publicone/42", **bad}, "fixture")

    def test_default_session_is_preferred_to_more_recent_named_session(self):
        default = self.telegram_session()
        named = self.telegram_session("tg_session_other")
        os.utime(default, ns=(1_000_000_000, 1_000_000_000))
        os.utime(named, ns=(2_000_000_000, 2_000_000_000))
        self.assertEqual(self.app._session(""), "tg_session")

    def test_automatic_session_skips_empty_default_and_uses_recent_user_session(self):
        self.telegram_session(auth_key=None)
        older = self.telegram_session("tg_session_older")
        newer = self.telegram_session("tg_session_newer")
        bot = self.telegram_session("tg_bot_session")
        os.utime(older, ns=(1_000_000_000, 1_000_000_000))
        os.utime(newer, ns=(2_000_000_000, 2_000_000_000))
        os.utime(bot, ns=(3_000_000_000, 3_000_000_000))
        self.assertEqual(self.app._session(""), "tg_session_newer")

    def test_missing_session_reports_login_required_without_creating_files(self):
        with self.assertRaises(ds.DashboardError) as missing:
            self.app.build_job("search", None, {"keyword": "tin tức"}, "fixture")
        self.assertEqual(missing.exception.code, "session_required")
        self.assertEqual(missing.exception.status, 409)
        self.assertIn("đăng nhập", str(missing.exception))
        self.assertNotIn("chọn phiên", str(missing.exception))
        self.assertEqual(list((self.root / "sessions").iterdir()), [])

    def test_automatic_session_ignores_invalid_empty_bot_and_symlink_files(self):
        self.telegram_session(auth_key=b"")
        self.telegram_session("tg_session_null", auth_key=None)
        self.telegram_session("tg_bot_session")
        self.telegram_session("other")
        (self.root / "sessions" / "tg_session_broken.session").write_bytes(b"not sqlite")
        outside = self.root / "outside.session"
        with closing(sqlite3.connect(outside)) as conn:
            conn.execute("CREATE TABLE sessions (auth_key BLOB)")
            conn.execute("INSERT INTO sessions VALUES (?)", (b"outside-auth-key",))
            conn.commit()
        (self.root / "sessions" / "tg_session_link.session").symlink_to(outside)
        before = {p.name: p.read_bytes() for p in (self.root / "sessions").iterdir() if not p.is_symlink()}
        with self.assertRaises(ds.DashboardError) as missing:
            self.app._session("")
        self.assertEqual(missing.exception.code, "session_required")
        after = {p.name: p.read_bytes() for p in (self.root / "sessions").iterdir() if not p.is_symlink()}
        self.assertEqual(before, after, "session probing must not change session databases")

    def test_messages_filter_by_ids_for_job_navigation(self):
        with Database(self.dbpath) as db:
            conn = db.conn
            one = self.app.messages(conn, ids="1,3")
            self.assertEqual(one["total"], 2)
            self.assertEqual([row["id"] for row in one["items"]], [3, 1])
            for bad in ("0", "abc", "1,,x", ",".join(["1"] * 101)):
                with self.assertRaises(ds.DashboardError):
                    self.app.messages(conn, ids=bad)

    def test_legacy_analysis_stored_and_displayed_in_listing_and_detail(self):
        # setUp saves legacy-only analyses, just like JSON from older runs.
        with self.app.read_db() as conn:
            listing = self.app.messages(conn, ids="1")
            detail = self.app.message_detail(conn, 1)
            saved = json.loads(conn.execute(
                "SELECT analysis_json FROM analyses WHERE message_id=1").fetchone()[0])
        self.assertNotIn("incitement_score", saved)
        self.assertNotIn("incitement_category_vi", saved)
        item = listing["items"][0]
        self.assertEqual((item["score"], item["level"], item["heuristic_category"]),
                         (95, "cao", "Từ khoá"))
        analysis = detail["analyses"][0]
        self.assertEqual((analysis["score"], analysis["level"], analysis["category_vi"]),
                         (95, "cao", "Từ khoá"))

    def test_message_search_fts_and_instr_return_identical_pages_and_ids(self):
        with Database(self.dbpath) as db:
            db.save_payload({"posts": [
                {"channel": "sample", "message_id": 10, "text": 'ĐẦU tư prefixMIDword "quoted" AND OR NEAR *'},
                {"channel": "sample", "message_id": 11, "text": 'a\x7fb literal\x80control'},
                {"channel": "sample", "message_id": 12, "text": 'before\0after NUL text'},
                {"channel": "sample", "message_id": 13, "text": 'abcς abcſ'},
                {"channel": "sample", "message_id": 14, "text": 'abcσ abcs'},
            ]})
        queries = ("", "tiền", "CHUYỂN TIỀN", "ixMIDw", '"quoted"', "AND", "OR NEAR", "NEAR *",
                   '" AND', '*', '"', '"""', "or", "ư", "a\x7fb", "literal\x80control", "after NUL",
                   "abcσ", "abcs", "missing")
        with self.app.read_db() as conn:
            has_fts = self.app._messages_fts_available(conn)
            for query in queries:
                with self.subTest(query=query):
                    statements = []
                    conn.set_trace_callback(statements.append)
                    actual = self.app.messages(conn, query=query)
                    selected = self.app.message_ids(conn, query=query)
                    conn.set_trace_callback(None)
                    with patch.object(self.app, "_messages_fts_available", return_value=False):
                        self.assertEqual(actual, self.app.messages(conn, query=query))
                        self.assertEqual(selected, self.app.message_ids(conn, query=query))
                    uses_fts = any("m.id IN (SELECT rowid FROM messages_fts" in s for s in statements)
                    folded = ds.search_text(query)
                    expected_fts = has_fts and len(folded) >= 3 and not any(
                        ds.unicodedata.category(c) == "Cc" for c in folded)
                    self.assertEqual(uses_fts, expected_fts)
            self.assertEqual(self.app.messages(conn, query="a\x7fb")["total"], 1)
            self.assertEqual(self.app.messages(conn, query="after NUL")["total"], 1)
            # Existing input validation rejects NUL before it reaches SQLite.
            for query in ("a\0b", "\0", "literal\x01control"):
                with self.subTest(rejected=query), self.assertRaises(ds.DashboardError):
                    self.app.messages(conn, query=query)

    def test_v6_message_listing_without_fts_does_not_migrate(self):
        with Database(self.dbpath) as db:
            db.conn.executescript("""DROP TRIGGER IF EXISTS messages_fts_insert;
                DROP TRIGGER IF EXISTS messages_fts_update; DROP TRIGGER IF EXISTS messages_fts_delete;
                DROP TABLE IF EXISTS messages_fts; DROP INDEX IF EXISTS idx_messages_search_nul;
                DROP INDEX idx_analyses_message_run;
                PRAGMA user_version=6;""")
        before = self.dbpath.read_bytes()
        with self.app.read_db() as conn:
            self.assertFalse(self.app._messages_fts_available(conn))
            sql, _ = self.app._message_filters(conn, query="CHUYỂN TIỀN")
            self.assertIn("instr(m.search_text,?)", sql)
            self.assertEqual(self.app.messages(conn, query="CHUYỂN TIỀN")["total"], 1)
            self.assertEqual(self.app.messages(conn)["total"], 3)
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 6)
            self.assertNotIn("messages_fts", self.app._tables(conn))
        self.assertEqual(self.dbpath.read_bytes(), before)

    def test_latest_analysis_uses_covering_message_run_index(self):
        with Database(self.dbpath) as db:
            if not self.app._messages_fts_available(db.conn):
                self.skipTest("SQLite FTS5/trigram unavailable")
            db.save_payload({"posts": [{"channel": "publicone", "message_id": 1,
                "text": "Cảnh báo chuyển tiền", "analysis": {"scam_score": 77, "level": "latest"}}]})
        with self.app.read_db() as conn:
            sql, args = self.app._message_filters(conn, query="chuyển")
            plan = [row[3] for row in conn.execute("EXPLAIN QUERY PLAN " + sql, args)]
            self.assertTrue(any("COVERING INDEX idx_analyses_message_run (message_id=?)" in step
                                for step in plan), plan)
            self.assertTrue(any("messages_fts VIRTUAL TABLE INDEX" in step for step in plan), plan)
            self.assertTrue(any("idx_messages_search_nul" in step for step in plan), plan)
            item, = self.app.messages(conn, query="chuyển")["items"]
            self.assertEqual((item["score"], item["level"]), (77, "latest"))

    def test_message_ids_select_all_matches_filters_and_caps(self):
        with self.app.read_db() as conn:
            everything = self.app.message_ids(conn)
            self.assertEqual(everything["total"], self.app.messages(conn)["total"])
            self.assertEqual(len(everything["ids"]), everything["total"])
            self.assertEqual(len(set(everything["ids"])), everything["total"])
            self.assertFalse(everything["truncated"])
            counted = self.app.messages(conn)["total"]
            capped = self.app.message_ids(conn, limit=1)
            self.assertEqual(len(capped["ids"]), 1)
            self.assertEqual(capped["total"], counted)
            self.assertTrue(capped["truncated"])
            self.assertEqual(self.app.message_ids(conn, ids="1")["ids"], [1])
            self.assertEqual(self.app.message_ids(conn, ids="1")["total"], 1)
            for bad in ("0", "abc", "1,,x"):
                with self.assertRaises(ds.DashboardError):
                    self.app.message_ids(conn, ids=bad)
        server = self.start_server()
        auth = {"X-Dashboard-Token": json.loads(self.request(server, "GET", "/api/bootstrap")[2])["token"]}
        status, _, raw = self.request(server, "GET", "/api/messages?db=test.sqlite3&ids_only=1&limit=nonsense", headers=auth)
        self.assertEqual(status, 200, raw)
        body = json.loads(raw)
        self.assertEqual(set(body), {"ids", "total", "truncated"})
        self.assertEqual(len(body["ids"]), body["total"])

    def start_server(self):
        server = self.app.create_server(0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join, 3)
        self.addCleanup(server.shutdown)
        return server

    def test_operator_route_viewer_and_validation_without_sockets(self):
        from telegram_demo.dashboard_core.http import minimum_role

        with Database(self.dbpath) as db:
            db.save_payload({'profiles': [
                {'username': name, 'kind': 'channel', 'about': '@sharedadmin', 'source_profile': True}
                for name in ('firstsource', 'secondsource')]})
        with patch.object(ds, 'lan_addresses', return_value=set()), \
                patch.object(ds.ThreadingHTTPServer, '__init__', autospec=True, return_value=None) as init:
            server = self.app.create_server(0)
        server.server_port = 8765
        handler_type = init.call_args.args[2]

        def request(params=''):
            handler = handler_type.__new__(handler_type)
            handler.command, handler.path, handler.server = 'GET', '/api/spread/operators' + params, server
            handler.client_address = ('127.0.0.1', 1234)
            handler.connection = Mock()
            handler.headers = Message()
            handler.headers['Host'] = '127.0.0.1:8765'
            handler.headers['Cookie'] = 'dashboard_session=viewer-session'
            handler.rfile, handler.wfile = io.BytesIO(), io.BytesIO()
            handler.send_response, handler.send_header, handler.end_headers = Mock(), Mock(), Mock()
            with patch.object(self.app._accounts, 'enabled', return_value=True), \
                    patch.object(self.app._accounts, 'session', return_value={'username': 'reader', 'role': 'viewer'}):
                handler.do_GET()
            return handler.send_response.call_args.args[0], json.loads(handler.wfile.getvalue())

        self.assertEqual(minimum_role('GET', '/api/spread/operators'), 'viewer')
        self.assertEqual(minimum_role('HEAD', '/api/spread/operators'), 'viewer')
        for value in ('0', '1', 'true', 'false'):
            status, result = request('?include_posts=' + value)
            self.assertEqual(status, 200, result)
            self.assertEqual(result['contacts'][0]['display'], '@sharedadmin')
            self.assertEqual(len(result['contacts'][0]['sources']), 2)
        for params in ('limit=0', 'limit=x', 'min_sources=1', 'min_sources=1001', 'include_posts=yes',
                       'include_posts=', 'since=bad', 'until=bad', 'max_hamming=1', 'unexpected=1'):
            with self.subTest(params=params):
                self.assertEqual(request('?' + params)[0], 400)

    def test_reach_route_viewer_and_validation_without_sockets(self):
        from telegram_demo.dashboard_core.http import minimum_role

        with Database(self.dbpath) as db:
            db.save_payload({'posts': [
                {'channel': 'reachsource', 'chat_id': 888, 'peer_type': 'channel', 'entity_kind': 'channel',
                 'message_id': mid, 'views': 200, 'posted_at': '2026-12-01', 'collected_at': '2026-12-03'}
                for mid in range(1, 6)],
                'profiles': [{'username': 'reachsource', 'account_id': 888, 'peer_type': 'channel',
                              'kind': 'channel', 'source_profile': True, 'subscribers': 45000}]})
        with patch.object(ds, 'lan_addresses', return_value=set()), \
                patch.object(ds.ThreadingHTTPServer, '__init__', autospec=True, return_value=None) as init:
            server = self.app.create_server(0)
        server.server_port = 8765
        handler_type = init.call_args.args[2]

        def request(params='', method='GET'):
            handler = handler_type.__new__(handler_type)
            handler.command, handler.path, handler.server = method, '/api/reach' + params, server
            handler.client_address = ('127.0.0.1', 1234)
            handler.connection = Mock()
            handler.headers = Message()
            handler.headers['Host'] = '127.0.0.1:8765'
            handler.headers['Cookie'] = 'dashboard_session=viewer-session'
            handler.rfile, handler.wfile = io.BytesIO(), io.BytesIO()
            handler.send_response, handler.send_header, handler.end_headers = Mock(), Mock(), Mock()
            with patch.object(self.app._accounts, 'enabled', return_value=True), \
                    patch.object(self.app._accounts, 'session', return_value={'username': 'reader', 'role': 'viewer'}):
                handler.do_GET()
            return handler.send_response.call_args.args[0], handler.wfile.getvalue()

        self.assertEqual(minimum_role('GET', '/api/reach'), 'viewer')
        self.assertEqual(minimum_role('HEAD', '/api/reach'), 'viewer')
        status, raw = request('?since=2026-12-01&until=2026-12-02&min_posts=5&min_age_hours=24&limit=1')
        result = json.loads(raw)
        self.assertEqual(status, 200, result)
        self.assertEqual(result['items'][0]['source']['username'], 'reachsource')
        self.assertEqual(result['items'][0]['flags'][0]['code'], 'ghost_audience')
        self.assertEqual(result['coverage'], {'channels': 1, 'with_subscribers': 1})
        self.assertEqual(request(method='HEAD'), (200, b''))
        for params in ('min_posts=0', 'min_posts=1001', 'min_posts=true', 'min_posts=1.5',
                       'min_age_hours=-1', 'min_age_hours=721', 'min_age_hours=x',
                       'limit=0', 'limit=501', 'limit=x', 'since=bad', 'until=bad',
                       'since=2026-12-03&until=2026-12-01', 'unexpected=1', 'limit=1&limit=2'):
            with self.subTest(params=params):
                self.assertEqual(request('?' + params)[0], 400)

    def request(self, server, method, path, payload=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
        h = {"Host": f"127.0.0.1:{server.server_port}"}
        h.update(headers or {})
        body = None if payload is None else json.dumps(payload)
        if body is not None:
            h.setdefault("Content-Type", "application/json")
        conn.request(method, path, body, h)
        response = conn.getresponse()
        raw = response.read()
        result = (response.status, dict(response.getheaders()), raw)
        conn.close()
        return result

    def test_latest_classifications_separate_from_heuristics_and_daily_gaps(self):
        with self.app.read_db() as conn:
            overview = self.app.overview(conn)
            self.assertEqual(overview["counts"]["messages"], 3)
            self.assertEqual(overview["counts"]["classified"], 2)
            self.assertEqual(overview["counts"]["flagged"], 0)
            self.assertEqual(overview["labels"], [{"label": "criticism", "count": 1},
                                                   {"label": "insufficient_information", "count": 1}])
            public = next(source for source in overview["sources"] if source["username"] == "publicone")
            demo = next(source for source in overview["sources"] if source["username"] == "sample")
            self.assertEqual(public["namespace"], "telegram")
            self.assertEqual(public["labels"], overview["labels"])
            self.assertEqual((public["classified_count"], public["flagged_count"]), (2, 0))
            self.assertEqual(public["flagged"], 0, "an unknown legacy category is not an incitement flag")
            self.assertEqual(demo["namespace"], "demo")
            self.assertEqual(demo["labels"], [])
            self.assertEqual((demo["classified_count"], demo["flagged_count"]), (0, 0))
            self.assertEqual(len(overview["daily"]), 14)
            self.assertEqual(next(x["count"] for x in overview["daily"] if x["day"] == "2026-01-13"), 0)
            self.assertEqual(overview["daily"][-1], {"day": "2026-01-14", "count": 2})
            self.assertEqual(self.app.messages(conn, label="criticism")["total"], 1)
            self.assertEqual(self.app.messages(conn, label="unclassified")["total"], 1)
            self.assertEqual(self.app.messages(conn, query="' OR 1=1 --")["total"], 0)
            self.assertEqual(self.app.messages(conn, query="canh bao")["total"], 1)
            self.assertIn("demo", {r["namespace"] for r in self.app.messages(conn)["items"]})

    def test_sources_and_overview_flagged_exclude_protest_and_use_latest_analysis(self):
        posts = [{"channel": "review", "message_id": index, "text": label,
                  "analysis": {"scam_score": 25, "level": "Suspicious",
                               "scam_category_vi": incitement.LABELS_VI[label]}}
                 for index, label in enumerate(incitement.LABELS, 1)]
        posts.extend([
            {"channel": "review", "message_id": 120, "text": "below threshold",
             "analysis": {"scam_score": 24, "level": "Normal", "scam_category_vi": "Đe doạ"}},
            {"channel": "review", "message_id": 121, "text": "updated protest",
             "analysis": {"scam_score": 100, "level": "High-risk", "scam_category_vi": "Kêu gọi bạo lực"}},
        ])
        with Database(self.dbpath) as db:
            db.save_payload({"backend": "web", "posts": posts})
            db.save_payload({"backend": "web", "posts": [{
                **posts[-1], "analysis": {"scam_score": 100, "level": "High-risk",
                                        "scam_category_vi": incitement.LABELS_VI["call_to_protest"]},
            }]})
            store = ClassifierStore(db)
            for row in db.conn.execute("SELECT id,text FROM messages WHERE text IN (" +
                                       ",".join("?" for _ in incitement.LABELS) + ")", incitement.LABELS):
                self.classification(store, row["id"], row["text"], row["text"])
        with self.app.read_db() as conn:
            source = next(row for row in self.app.sources(conn) if row["username"] == "review")
            flagged = len(incitement.FLAGGED_LABELS)
            self.assertEqual((source["message_count"], source["flagged"]),
                             (len(incitement.LABELS) + 2, flagged))
            overview = self.app.overview(conn)
        source = next(row for row in overview["sources"] if row["username"] == "review")
        self.assertEqual((source["flagged"], source["flagged_count"]), (flagged, flagged))
        self.assertEqual(source["classified_count"], len(incitement.LABELS))
        self.assertEqual(overview["counts"]["flagged"], flagged)
        with self.app.read_db() as conn:
            hate = self.app.messages(conn, label="group:hate", limit=50)
            single = self.app.messages(conn, label="regional_discrimination", limit=50)
            with self.assertRaises(ds.DashboardError):
                self.app.messages(conn, label="group:nope")
        self.assertEqual({row["text"] for row in hate["items"]},
                         {"regional_discrimination", "hate_speech", "harassment", "doxxing"})
        self.assertEqual([row["text"] for row in single["items"]], ["regional_discrimination"])

    def test_overview_heuristic_distribution_uses_latest_analysis_per_source(self):
        def post(channel, message_id, score, category):
            return {"channel": channel, "message_id": message_id, "text": f"{channel}-{message_id}",
                    "analysis": {"scam_score": score, "level": incitement.level_of(score),
                                 "scam_category_vi": incitement.LABELS_VI[category]}}
        with Database(self.dbpath) as db:
            db.save_payload({"backend": "web", "posts": [
                post("heura", 1, 70, "call_to_violence"), post("heura", 2, 30, "scam"),
                post("heura", 3, 10, "threat"), post("heurb", 1, 40, "gambling"),
                post("heurb", 2, 45, "gambling")]})
            # The latest run wins: an older signal must not survive a newer Normal score.
            db.save_payload({"backend": "web", "posts": [post("heurb", 2, 5, "gambling")]})
        with self.app.read_db() as conn:
            overview = self.app.overview(conn)
        sources = {row["username"]: row["heuristic"] for row in overview["sources"]}
        self.assertEqual(sources["heura"]["levels"], {"High-risk": 1, "Suspicious": 1, "Normal": 1, "unscored": 0})
        self.assertEqual(sources["heura"]["categories"], [{"label": "call_to_violence", "count": 1}, {"label": "scam", "count": 1}])
        self.assertEqual(sources["heurb"]["categories"], [{"label": "gambling", "count": 1}])
        self.assertEqual((sources["heura"]["signals"], sources["heurb"]["signals"]), (2, 1))
        total = overview["heuristic"]
        self.assertEqual(total["signals"], sum(row["heuristic"]["signals"] for row in overview["sources"]))
        self.assertEqual(sum(total["levels"].values()), overview["counts"]["messages"])
        self.assertEqual(total["signals"], sum(item["count"] for item in total["categories"]))

    def test_overview_source_distributions_use_exact_entity_ids_and_latest_labels(self):
        with Database(self.dbpath) as db:
            db.save_payload({"backend": "api", "posts": [
                {"channel": "shared", "chat_id": 111, "channel_title": "Same title", "message_id": 1, "text": "first"},
                {"channel": "shared", "chat_id": 111, "channel_title": "Same title", "message_id": 2, "text": "second"},
                {"channel": "shared", "chat_id": 111, "channel_title": "Same title", "message_id": 1, "text": "demo", "source": "demo"},
                {"channel": "shared", "chat_id": 222, "channel_title": "Same title", "message_id": 1, "text": "other entity"},
            ]}, tool="fixture")
            store = ClassifierStore(db)
            expected = {}
            for row in db.conn.execute("SELECT id,entity_id,text FROM messages WHERE text IN ('first','second','demo','other entity')"):
                label = {"first": "criticism", "second": "criticism", "demo": "threat",
                         "other entity": "call_to_property_damage"}[row["text"]]
                self.classification(store, row["id"], row["text"], "call_to_violence")
                self.classification(store, row["id"], row["text"], label)
                distribution = expected.setdefault(row["entity_id"], {})
                distribution[label] = distribution.get(label, 0) + 1
        with self.app.read_db() as conn:
            overview = self.app.overview(conn)
        sources = [source for source in overview["sources"] if source["username"] == "shared"]
        self.assertEqual(len(sources), 3, "same username/title must not merge distinct IDs")
        self.assertEqual({source["namespace"] for source in sources}, {"telegram", "demo"})
        for source in sources:
            self.assertEqual({row["label"]: row["count"] for row in source["labels"]}, expected[source["id"]])
            total = sum(expected[source["id"]].values())
            self.assertEqual(source["classified_count"], total)
            self.assertEqual(source["flagged_count"], 0 if "criticism" in expected[source["id"]] else total)
        all_labels = {}
        for source in overview["sources"]:
            for row in source["labels"]:
                all_labels[row["label"]] = all_labels.get(row["label"], 0) + row["count"]
        self.assertEqual(all_labels, {row["label"]: row["count"] for row in overview["labels"]})
        self.assertEqual(sum(source["classified_count"] for source in overview["sources"]), overview["counts"]["classified"])
        self.assertEqual(sum(source["flagged_count"] for source in overview["sources"]), overview["counts"]["flagged"])
        self.assertEqual((overview["counts"]["classified"], overview["counts"]["flagged"]), (6, 2))
        self.assertNotIn("call_to_violence", all_labels, "historical duplicate labels must not count")

    def test_overview_source_distributions_exclude_latest_errors_stale_and_skipped(self):
        with Database(self.dbpath) as db:
            store = ClassifierStore(db)
            self.classification(store, 1, "Cảnh báo chuyển tiền", status="error")
            self.classification(store, 2, "outdated input", "threat")
            self.classification(store, 3, "Demo only", "threat")
            self.classification(store, 3, "Demo only", status="skipped")
        with self.app.read_db() as conn:
            overview = self.app.overview(conn)
        self.assertEqual(overview["labels"], [])
        # Label distribution excludes stale inputs; the review queue still uses
        # the latest Jev label when deciding whether the message needs review.
        self.assertEqual((overview["counts"]["classified"], overview["counts"]["flagged"]), (0, 1))
        self.assertEqual(overview['counts']['flagged_jev'], 1)
        for source in overview["sources"]:
            self.assertEqual(source["labels"], [])
            self.assertEqual(source['classified_count'], 0)
        self.assertEqual(sum(source['flagged_count'] for source in overview['sources']), 1)

    def test_overview_source_distribution_query_count_does_not_grow_with_sources(self):
        def overview_query_count():
            statements = []
            with self.app.read_db() as conn:
                conn.set_trace_callback(statements.append)
                try:
                    self.app.overview(conn)
                finally:
                    conn.set_trace_callback(None)
            return len(statements)

        before = overview_query_count()
        with Database(self.dbpath) as db:
            db.save_payload({"posts": [], "groups": [{"channel": f"fixture{index}", "channel_title": "Same title"}
                                                        for index in range(50)]}, tool="fixture")
            db.save_payload({"profiles": [{"username": f"lookup{index}"} for index in range(50)]}, tool="fixture")
        self.assertEqual(overview_query_count(), before, "overview must not query per source")
        with self.app.read_db() as conn:
            empty_sources = [source for source in self.app.overview(conn)["sources"] if not source["message_count"]]
        self.assertGreaterEqual(len(empty_sources), 50)
        for source in empty_sources:
            self.assertEqual(source["labels"], [])
            self.assertEqual((source["classified_count"], source["flagged_count"]), (0, 0))

    def test_overview_empty_database_has_no_synthetic_labels(self):
        with Database(self.root / "data" / "empty.sqlite3"):
            pass
        with self.app.read_db("empty.sqlite3") as conn:
            overview = self.app.overview(conn)
        self.assertEqual(overview["sources"], [])
        self.assertEqual(overview["labels"], [])
        self.assertEqual(overview["daily"], [])
        self.assertEqual((overview["counts"]["classified"], overview["counts"]["flagged"]), (0, 0))

    def test_latest_error_does_not_count_old_label(self):
        with Database(self.dbpath) as db:
            self.classification(ClassifierStore(db), 1, "old", status="error")
        with self.app.read_db() as conn:
            self.assertEqual(self.app.overview(conn)["counts"]["classified"], 1)
            self.assertEqual(self.app.messages(conn, label="unclassified")["total"], 2)
            detail = self.app.message_detail(conn, 1)
            self.assertTrue(detail["classifications"][0]["stale"])
            self.assertFalse(detail["classifications"][1]["stale"])
            self.assertNotIn("DO_NOT_EXPOSE", json.dumps(detail))

    def test_message_detail_projects_heuristic_signals_without_raw_json(self):
        payload = {
            "summary": "Nhóm chính: Đe doạ | Tín hiệu: Đe doạ",
            "context": "reporting",
            "requires_review": True,
            "risk_score": 35,
            "rubric_version": "incitement-v1:2026-11-21",
            "incitement_category_vi": "Đe doạ",
            "signals": [
                {"label_vi": "Đe doạ", "points": 32.0, "matched": ["thanh toán"]},
                {"label_vi": "<script>", "points": -5.4, "matched": ["nguồn tin"]},
            ],
            "evidence": ["câu dẫn chứng " * 100],
        }
        with Database(self.dbpath) as db:
            db.conn.execute("UPDATE analyses SET analysis_json=? WHERE message_id=1",
                            (json.dumps(payload, ensure_ascii=False),))
            db.conn.commit()
        with self.app.read_db() as conn:
            detail = self.app.message_detail(conn, 1)
        analysis = detail["analyses"][0]
        self.assertEqual(analysis["summary"], payload["summary"])
        self.assertEqual(analysis["category_vi"], "Đe doạ")
        self.assertEqual(analysis["context"], "reporting")
        self.assertTrue(analysis["requires_review"])
        self.assertEqual([(s["label"], s["points"], s["matched"]) for s in analysis["signals"]],
                         [("Đe doạ", 32.0, ["thanh toán"]), ("<script>", -5.4, ["nguồn tin"])])
        self.assertNotIn("analysis_json", analysis)
        self.assertNotIn("evidence", analysis)

    def test_stale_labels_error_filters_sources_and_text_bounds(self):
        with Database(self.dbpath) as db:
            db.conn.execute("UPDATE messages SET text=? WHERE id=1", ("edited text" * 2000,))
            db.conn.execute("UPDATE analyses SET score=25 WHERE message_id=2")
            db.conn.commit()
        with self.app.read_db() as conn:
            data = self.app.messages(conn, username="PUBLICONE")
            self.assertEqual(data["total"], 2)
            edited = next(m for m in data["items"] if m["id"] == 1)
            self.assertTrue(edited["classification_stale"])
            self.assertEqual(len(edited["text"]), 16000)
            self.assertEqual(self.app.messages(conn, label="criticism")["total"], 0)
            self.assertEqual(self.app.messages(conn, label="unclassified")["total"], 2)
            self.assertEqual(self.app.overview(conn)["counts"]["classified"], 1)
            self.assertEqual(self.app.overview(conn)["counts"]["flagged"], 0)
            self.assertEqual(self.app.messages(conn, username="' OR 1=1 --")["total"], 0)
        with Database(self.dbpath) as db:
            self.classification(ClassifierStore(db), 2, "Tin thường", status="error")
        with self.app.read_db() as conn:
            self.assertEqual(self.app.messages(conn, label="error")["total"], 1)

    def test_messages_expose_sender_and_tolerate_bad_record_json(self):
        with Database(self.dbpath) as db:
            row = db.conn.execute("SELECT id, record_json FROM messages ORDER BY id LIMIT 1").fetchone()
            record = json.loads(row["record_json"] or "{}")
            record["author"] = "Người gửi thử"
            db.conn.execute("UPDATE messages SET record_json=? WHERE id=?", (json.dumps(record), row["id"]))
            broken = db.conn.execute("SELECT id FROM messages ORDER BY id DESC LIMIT 1").fetchone()["id"]
            if broken != row["id"]:
                db.conn.execute("UPDATE messages SET record_json=? WHERE id=?", ("{not json", broken))
            db.conn.commit()
        with self.app.read_db() as conn:
            item = self.app.messages(conn, ids=str(row["id"]))["items"][0]
            self.assertEqual(item["sender"], "Người gửi thử")
            self.assertNotIn("message_author", item)
            self.assertNotIn("entity_kind", item)
            if broken != row["id"]:
                safe = self.app.messages(conn, ids=str(broken))["items"][0]
                self.assertEqual(safe["sender"], "")

    def test_message_kind_filter_matches_part_flags(self):
        with self.app.read_db() as conn:
            rows = self.app.messages(conn)["items"]
            expected = {
                "text": [row["id"] for row in rows if (row.get("text") or "").strip()],
                "image": [row["id"] for row in rows if row.get("has_photo")],
                "video": [row["id"] for row in rows if row.get("has_video")],
            }
            for kind, ids in expected.items():
                with self.subTest(kind=kind):
                    data = self.app.messages(conn, kind=kind)
                    self.assertEqual(sorted(row["id"] for row in data["items"]), sorted(ids))
                    self.assertEqual(data["total"], len(ids))
                    self.assertEqual(sorted(self.app.message_ids(conn, kind=kind)["ids"]), sorted(ids))
            for bad in ("audio", "Text", "1 OR 1=1"):
                with self.assertRaises(ds.DashboardError):
                    self.app.messages(conn, kind=bad)
        server = self.start_server()
        auth = {"X-Dashboard-Token": json.loads(self.request(server, "GET", "/api/bootstrap")[2])["token"]}
        status, _, raw = self.request(server, "GET", "/api/messages?db=test.sqlite3&kind=image", headers=auth)
        self.assertEqual(status, 200, raw)
        self.assertEqual(json.loads(raw)["total"], len(expected["image"]))
        status, _, raw = self.request(server, "GET", "/api/messages?db=test.sqlite3&ids_only=1&kind=video", headers=auth)
        self.assertEqual(status, 200, raw)
        self.assertEqual(sorted(json.loads(raw)["ids"]), sorted(expected["video"]))
        status, _, _ = self.request(server, "GET", "/api/messages?db=test.sqlite3&kind=audio", headers=auth)
        self.assertEqual(status, 400)

    def test_messages_source_filter_uses_entity_id_and_lists_sources(self):
        with self.app.read_db() as conn:
            row = conn.execute("SELECT entity_id, COUNT(*) AS total FROM messages GROUP BY entity_id ORDER BY total DESC LIMIT 1").fetchone()
            data = self.app.messages(conn, source=str(row["entity_id"]))
            self.assertEqual(data["total"], row["total"])
            self.assertTrue(all(item["channel"] or item["username"] for item in data["items"]))
            listed = {source["id"] for source in data["sources"]}
            self.assertIn(row["entity_id"], listed)
            self.assertEqual(set(data["sources"][0]), {"id", "title", "username", "kind"})
            self.assertFalse(data["sources_truncated"])
            with self.assertRaises(ds.DashboardError):
                self.app.messages(conn, source="0")
            with self.assertRaises(ds.DashboardError):
                self.app.messages(conn, source="abc")
            with self.assertRaises(ds.DashboardError):
                self.app.messages(conn, source="1 OR 1=1")
        with Database(self.dbpath) as db:
            db.conn.execute("DELETE FROM messages WHERE entity_id=?", (row["entity_id"],))
            db.conn.commit()
        with self.app.read_db() as conn:
            self.assertEqual(self.app.messages(conn, source=str(row["entity_id"]))["total"], 0)
            self.assertNotIn(row["entity_id"], {source["id"] for source in self.app.messages(conn)["sources"]})

    def test_read_only_old_schema_and_database_allowlist(self):
        before = self.dbpath.read_bytes()
        with self.app.read_db() as conn:
            with self.assertRaises(sqlite3.OperationalError):
                conn.execute("DELETE FROM messages")
        self.assertEqual(before, self.dbpath.read_bytes())
        foreign = self.root / "data" / "foreign.sqlite3"
        with closing(sqlite3.connect(foreign)) as conn:
            conn.execute("CREATE TABLE private (secret)")
        backup = self.root / "data" / "test-backup.sqlite3"
        backup.write_bytes(before)
        link = self.root / "data" / "link.sqlite3"
        link.symlink_to(self.dbpath)
        self.assertEqual(set(self.app.databases()), {"test.sqlite3"})
        for name in ("../test.sqlite3", "foreign.sqlite3", "test-backup.sqlite3", "link.sqlite3"):
            with self.assertRaises(ds.DashboardError):
                self.app.database_path(name)
        with Database(self.dbpath) as db:
            db.conn.executescript("DROP TABLE message_classifications; DROP TABLE video_classifications; DROP TABLE video_analyses; DROP TABLE image_classifications; DROP TABLE image_analyses; PRAGMA user_version=1;")
        with self.app.read_db() as conn:
            overview = self.app.overview(conn)
            self.assertEqual(overview["counts"]["classified"], 0)
            self.assertEqual(overview["labels"], [])
            for source in overview["sources"]:
                self.assertEqual(source["labels"], [])
                self.assertEqual((source["classified_count"], source["flagged_count"]), (0, 0))
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 1)
            self.assertNotIn("video_analyses", self.app._tables(conn))

    def test_missing_db_explicit_without_creation_and_custom_db(self):
        missing = self.root / "data" / "missing.sqlite3"
        app = ds.DashboardApp(missing)
        self.addCleanup(app.close)
        self.assertEqual(app.bootstrap("token")["active_database"], "missing.sqlite3")
        with self.assertRaises(ds.DashboardError) as raised:
            with app.read_db():
                pass
        self.assertEqual(raised.exception.code, "database_missing")
        self.assertFalse(missing.exists())
        custom = self.root / "custom.sqlite3"
        with Database(custom):
            pass
        customapp = ds.DashboardApp(custom)
        self.addCleanup(customapp.close)
        with customapp.read_db() as conn:
            self.assertEqual(conn.execute("PRAGMA application_id").fetchone()[0], APPLICATION_ID)

    def test_profiles_redact_raw_and_safe_media(self):
        image = self.root / "media" / "portrait.jpg"
        image.write_bytes(b"jpeg")
        with Database(self.dbpath) as db:
            db.save_payload({"profiles": [{"username": "publicone", "kind": "user", "title": "Latest", "phone": "+999", "photo_path": str(image), "api_hash": "DO_NOT_EXPOSE"}]})
        with self.app.read_db() as conn:
            result = self.app.profiles(conn)
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["items"][0]["title"], "Latest")
        self.assertEqual(result["items"][0]["phone"], "+999")
        self.assertIn("/api/media?path=portrait.jpg", result["items"][0]["photo_url"])
        self.assertNotIn("DO_NOT_EXPOSE", json.dumps(result))

    def test_http_bootstrap_host_origin_csrf_and_security_headers(self):
        server = self.start_server()
        status, headers, raw = self.request(server, "GET", "/api/bootstrap")
        self.assertEqual(status, 200)
        data = json.loads(raw)
        self.assertEqual(data["version"], "1.0")
        self.assertTrue(data["token"])
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        self.assertIn("script-src 'self';", headers["Content-Security-Policy"])
        self.assertNotIn("Access-Control-Allow-Origin", headers)
        for host in ("evil.test", "127.0.0.1:1", "localhost", f"127.0.0.1:{server.server_port}.evil"):
            self.assertEqual(self.request(server, "GET", "/api/bootstrap", headers={"Host": host})[0], 403)
        self.assertEqual(self.request(server, "GET", "/api/bootstrap", headers={"Host": f"localhost:{server.server_port}"})[0], 200)
        for origin in ("null", "https://evil.test", "http://localhost:1"):
            for endpoint in ("/api/bootstrap", "/api/jobs", "/api/media?path=a.jpg"):
                self.assertEqual(self.request(server, "GET", endpoint, headers={"Origin": origin})[0], 403)
        self.assertEqual(self.request(server, "POST", "/api/settings", {"jev_key": "temporary-key"})[0], 403)
        auth = {"X-Dashboard-Token": data["token"]}
        status, _, raw = self.request(server, "POST", "/api/settings", {"jev_key": "temporary-key"}, auth)
        self.assertEqual(status, 200)
        self.assertNotIn(b"temporary-key", raw)
        self.assertTrue(json.loads(raw)["config"]["jev_configured"])
        status, _, raw = self.request(server, "POST", "/api/settings", {"clear_jev": True}, auth)
        self.assertEqual(status, 200)
        self.assertIsNone(self.app._jev_key)
        for invalid in ({"jev_key": ""}, {"jev_key": "x" * 513}, {"jev_key": "a\nb"}, {"clear_jev": False}):
            self.assertEqual(self.request(server, "POST", "/api/settings", invalid, auth)[0], 400)

    def test_delete_results_pass_through_without_automatic_vacuum(self):
        with patch.object(Database, "vacuum", side_effect=AssertionError("no automatic VACUUM")):
            message = self.app.delete_message({"db": "test.sqlite3", "id": 1})
            source = self.app.delete_source({"db": "test.sqlite3", "entity_id": message["deleted"]["entity_id"]})
        for response in (message, source):
            deleted = response["deleted"]
            self.assertTrue(deleted["vacuum_recommended"])
            self.assertEqual(deleted["runs_rewritten"], 1 if response is message else 2)
            self.assertEqual(deleted["image_analyses"], 0)
            self.assertEqual(deleted["video_analyses"], 0)
            self.assertEqual(deleted["files_deleted"], 0)
            self.assertEqual(deleted["warnings"], [])

    def test_delete_source_and_message_endpoints(self):
        name = "delete.sqlite3"
        with Database(self.root / "data" / name) as db:
            db.save_payload({"posts": [
                {"channel": "alpha", "message_id": "1", "text": "a1", "url": "https://t.me/alpha/1"},
                {"channel": "alpha", "message_id": "2", "text": "a2", "url": "https://t.me/alpha/2"},
                {"channel": "beta", "message_id": "1", "text": "b1", "url": "https://t.me/beta/1"},
            ]}, tool="web", source="demo")
        server = self.start_server()
        bootstrap = json.loads(self.request(server, "GET", "/api/bootstrap")[2])
        auth = {"X-Dashboard-Token": bootstrap["token"], "Origin": f"http://127.0.0.1:{server.server_port}"}
        sources = json.loads(self.request(server, "GET", f"/api/sources?db={name}")[2])["items"]
        self.assertEqual(len(sources), 2)
        messages = json.loads(self.request(server, "GET", f"/api/messages?db={name}&username=alpha")[2])["items"]
        self.assertEqual(len(messages), 2)
        target = messages[0]["id"]
        status, _, raw = self.request(server, "POST", "/api/delete-message", {"db": name, "id": target}, auth)
        self.assertEqual(status, 200, raw)
        self.assertEqual(json.loads(raw)["deleted"]["message_id"], target)
        for key in ("runs_rewritten", "image_analyses", "video_analyses", "files_deleted", "warnings", "vacuum_recommended"):
            self.assertIn(key, json.loads(raw)["deleted"])
        self.assertTrue(json.loads(raw)["deleted"]["vacuum_recommended"])
        self.assertEqual(len(json.loads(self.request(server, "GET", f"/api/messages?db={name}&username=alpha")[2])["items"]), 1)
        alpha = next(item for item in sources if item["username"] == "alpha")
        status, _, raw = self.request(server, "POST", "/api/delete-source",
                                       {"db": name, "entity_id": alpha["id"]}, auth)
        self.assertEqual(status, 200, raw)
        self.assertEqual(json.loads(raw)["deleted"]["messages"], 1)
        self.assertEqual(json.loads(raw)["deleted"]["runs_rewritten"], 1)
        self.assertTrue(json.loads(raw)["deleted"]["vacuum_recommended"])
        remaining = json.loads(self.request(server, "GET", f"/api/sources?db={name}")[2])["items"]
        self.assertEqual([item["username"] for item in remaining], ["beta"])
        self.assertEqual(self.request(server, "POST", "/api/delete-source", {"db": name, "entity_id": 999999}, auth)[0], 404)
        self.assertEqual(self.request(server, "POST", "/api/delete-message", {"db": name, "id": 999999}, auth)[0], 404)
        self.assertEqual(self.request(server, "POST", "/api/delete-source", {"db": name}, auth)[0], 400)
        self.assertEqual(self.request(server, "POST", "/api/delete-message", {"db": name, "id": target}, {})[0], 403)

    def test_http_ui_post_shapes_database_body_and_query_rejection(self):
        alternate = self.root / "data" / "selected.sqlite3"
        with Database(alternate):
            pass
        server = self.start_server()
        bootstrap = json.loads(self.request(server, "GET", "/api/bootstrap")[2])
        auth = {"X-Dashboard-Token": bootstrap["token"], "Origin": f"http://127.0.0.1:{server.server_port}"}
        status, _, raw = self.request(server, "POST", "/api/settings", {"jev_key": "ui-memory-key"}, auth)
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(raw)["config"]["jev_configured"])
        self.assertNotIn(b"ui-memory-key", raw)
        class FakeProcess:
            pid = 999999997
            stdout = io.BytesIO(b"fixture only\n")
            def poll(self):
                return 0
            def wait(self, timeout=None):
                return 0
        body = {"kind": "collect", "db": "selected.sqlite3", "params": {"demo": True, "backend": "web", "limit": 2}}
        with patch.object(ds.subprocess, "Popen", return_value=FakeProcess()) as popen:
            status, _, raw = self.request(server, "POST", "/api/jobs", body, auth)
            self.assertEqual(status, 200, raw)
            job = json.loads(raw)["job"]
            self.assertEqual(job["params"]["db"], "selected.sqlite3")
            self.app._queues["short"].join()
            self.assertIn(str(alternate), popen.call_args.args[0])
            self.assertEqual(popen.call_args.kwargs["env"]["TYPESAFE_API_KEY"], "ui-memory-key")
            self.assertNotIn("ui-memory-key", str(popen.call_args.args[0]))
            status, _, raw = self.request(server, "POST", f"/api/jobs/{job['id']}/cancel", {}, auth)
            self.assertEqual(status, 200, raw)
            self.assertEqual(json.loads(raw)["id"], job["id"])
            status, _, raw = self.request(server, "GET", f"/api/jobs/{job['id']}")
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(raw)["logs"], ["fixture only"])
            for route, payload in (("/api/jobs", body), ("/api/settings", {"clear_jev": True}), (f"/api/jobs/{job['id']}/cancel", {})):
                status, headers, raw = self.request(server, "POST", route + "?db=selected.sqlite3", payload, auth)
                self.assertEqual(status, 400)
                self.assertEqual(headers["Cache-Control"], "no-store")
                self.assertIn("code", json.loads(raw))
            self.assertEqual(popen.call_count, 1)
        self.assertEqual(self.request(server, "POST", "/api/settings", {"clear_jev": True}, auth)[0], 200)
        for route, key in (("overview", "counts"), ("messages", "items"), ("messages/1", "message"), ("sources", "items"), ("runs", "items"), ("profiles", "items"), ("videos", "analyses"), ("images", "analyses")):
            status, _, raw = self.request(server, "GET", "/api/" + route + "?db=test.sqlite3")
            self.assertEqual(status, 200, route)
            self.assertIn(key, json.loads(raw))

    def test_http_media_ranges_and_traversal(self):
        (self.root / "media" / "clip.mp4").write_bytes(b"0123456789")
        (self.root / "media" / "photo.jpg").write_bytes(b"photo")
        secret = self.root / "secret.jpg"
        secret.write_bytes(b"SECRET")
        (self.root / "media" / "escape.jpg").symlink_to(secret)
        (self.root / "media" / "config.json").write_text('{"secret":true}')
        server = self.start_server()
        status, headers, raw = self.request(server, "GET", "/api/media?path=clip.mp4", headers={"Range": "bytes=2-5"})
        self.assertEqual((status, raw), (206, b"2345"))
        self.assertEqual(headers["Content-Range"], "bytes 2-5/10")
        self.assertEqual(self.request(server, "GET", "/api/media?path=clip.mp4", headers={"Range": "bytes=-2"})[2], b"89")
        self.assertEqual(self.request(server, "GET", "/api/media?path=clip.mp4", headers={"Range": "bytes=99-"})[0], 416)
        self.assertEqual(self.request(server, "GET", "/api/media?path=photo.jpg")[2], b"photo")
        for path in ("../secret.jpg", "%2fetc%2fpasswd", "escape.jpg", "config.json", "..%5csecret.jpg"):
            self.assertIn(self.request(server, "GET", "/api/media?path=" + path)[0], (400, 403, 404))
        for path in ("/../main.py", "/%2e%2e/main.py", "/config/tg_api.json", "/.env"):
            self.assertEqual(self.request(server, "GET", path)[0], 404)

    def test_classify_accepts_more_than_100_explicit_ids(self):
        self.app.settings({"jev_key": "memory-key"})
        ids = list(range(1, 151))
        argv, params, _ = self.app.build_job("classify", None, {"message_ids": ids}, "id")
        self.assertEqual(params["limit"], 150)
        self.assertEqual(argv.count("--message-id"), 150)
        with self.assertRaises(ds.DashboardError):
            self.app.build_job("classify", None, {"message_ids": list(range(1, 5002))}, "id")
        with self.assertRaises(ds.DashboardError):
            self.app.build_job("classify", None, {"message_ids": [0]}, "id")

    def test_job_validation_fixed_argv_without_key(self):
        self.telegram_session()
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(ds.DashboardError):
                self.app.build_job("classify", None, {}, "id")
            self.app.settings({"jev_key": "memory-key"})
            argv, params, _ = self.app.build_job("classify", None, {"query": "literal query", "limit": 4}, "id")
            self.assertIn("--keyword", argv)
            self.assertIn("literal query", argv)
            self.assertNotIn("memory-key", str(argv) + str(params))
            argv, _, _ = self.app.build_job("collect", None, {"channels": "one,@two", "limit": 3}, "id")
            self.assertIn("--no-photo", argv)
            self.assertNotIn("--jev", argv)
            self.assertIn(str(self.root / "json_folder" / "dashboard_id.json"), argv)
            for kind, params in (("collect", {"channels": "--login"}), ("collect", {"channels": "one", "limit": True}),
                                 ("collect", {"channels": "one", "extra": "--login"}), ("search", {"backend": "web", "keyword": "x"}),
                                 ("download", {"url": "https://evil.test/x", "session": "../private"}),
                                 ("group_discover", {}), ("video_analyze", {"path": "../anything.mp4"})):
                with self.assertRaises(ds.DashboardError):
                    self.app.build_job(kind, None, params, "id")
        for params in ({"channels": "one"}, {"channels": "one", "once": False}):
            with self.assertRaises(ds.DashboardError) as rejected:
                self.app.build_job("watch", None, params, "id")
            self.assertEqual(rejected.exception.code, "unsupported")
            self.assertIn("theo dõi dài hạn", str(rejected.exception))

    def test_watch_job_post_is_unsupported_and_historic_records_remain(self):
        with self.assertRaises(ds.DashboardError) as rejected:
            self.app.submit({"kind": "watch", "params": {"channels": "one"}})
        self.assertEqual(rejected.exception.code, "unsupported")
        historic = {"id": "historic-watch", "kind": "watch", "status": "succeeded",
                    "created_at": "2020-01-01T00:00:00Z", "started_at": None,
                    "ended_at": "2020-01-01T00:01:00Z", "exit_code": 0,
                    "params": {"channels": "one", "once": True, "minutes": 2}}
        self.app._store.record(historic)
        self.app.close()
        restarted = ds.DashboardApp(self.dbpath)
        self.addCleanup(restarted.close)
        self.assertIn("historic-watch", [row["id"] for row in restarted.jobs()])
        self.assertEqual(restarted.job("historic-watch")["params"], historic["params"])

    def test_collect_analyze_shares_collect_argv_and_requires_media_choice(self):
        self.telegram_session()
        with patch.dict(os.environ, {}, clear=True):
            argv, params, db = self.app.build_job("collect_analyze", None,
                {"channels": "one,@two", "limit": 7, "image": True, "linked_groups": True}, "fixture")
            self.assertEqual(db, self.dbpath)
            self.assertIn("api", argv)
            self.assertIn("--no-photo", argv)
            self.assertNotIn("--jev", argv)
            self.assertEqual(argv[argv.index("--limit") + 1], "7")
            self.assertIn("--include-linked-groups", argv)
            self.assertIn("--non-interactive", argv)
            self.assertEqual(argv[argv.index("--channel") + 1], "one")
            self.assertEqual(argv[argv.index("--channel", argv.index("--channel") + 1) + 1], "two")
            self.assertTrue(params["image"])
            self.assertFalse(params["video"])
            with self.assertRaises(ds.DashboardError):
                self.app.build_job("collect_analyze", None, {"channels": "one"}, "id")
            with self.assertRaises(ds.DashboardError):
                self.app.build_job("collect_analyze", None,
                    {"channels": "one", "image": True, "video_interval": 0.2}, "id")
            with self.assertRaises(ds.DashboardError):
                self.app.build_job("collect_analyze", None, {"channels": "one", "image": True, "extra": "x"}, "id")
            with self.assertRaises(ds.DashboardError):
                self.app.build_job("collect_analyze", None, {"channels": "one", "video": True, "video_model": "large"}, "id")
            with self.assertRaises(ds.DashboardError):
                self.app.build_job("collect_analyze", None, {"channels": "one", "image": True, "analyze_limit": 0}, "id")
            with self.assertRaises(ds.DashboardError):
                self.app.build_job("collect_analyze", None, {"channels": "one", "image": True, "analyze_limit": 201}, "id")

    def test_collect_time_range_reaches_cli_as_utc_bounds(self):
        self.telegram_session()
        with patch.dict(os.environ, {}, clear=True):
            argv, params, _ = self.app.build_job("collect", None,
                {"channels": "one", "limit": 5, "since": "2026-12-01T00:00:00+07:00",
                 "until": "2026-12-03T00:00:00+07:00"}, "id")
            self.assertEqual(argv[argv.index("--since") + 1], "2026-11-30T17:00:00Z")
            self.assertEqual(argv[argv.index("--until") + 1], "2026-12-02T17:00:00Z")
            self.assertEqual(params["since"], "2026-11-30T17:00:00Z")
            without_range, without_params, _ = self.app.build_job("collect", None,
                {"channels": "one", "limit": 5}, "id")
            self.assertNotIn("--since", without_range)
            self.assertNotIn("--until", without_range)
            self.assertNotIn("since", without_params)
            ranged, _, _ = self.app.build_job("collect_analyze", None,
                {"channels": "one", "image": True, "since": "2026-12-01", "until": "2026-12-01"}, "id")
            self.assertIn("--since", ranged)
            self.assertIn("--until", ranged)
            self.assertLess(ranged[ranged.index("--since") + 1], ranged[ranged.index("--until") + 1])
            for params in ({"channels": "one", "since": "2026-12-02", "until": "2026-12-01"},
                           {"channels": "one", "since": "2026-02-31"},
                           {"channels": "one", "until": "hôm qua"},
                           {"channels": "one", "since": "x" * 80}):
                with self.assertRaises(ds.DashboardError):
                    self.app.build_job("collect", None, params, "id")

    def test_collect_analyze_media_argv_matches_cli_contract(self):
        self.telegram_session()
        video_python = self.root / ".venv-video" / "bin" / "python"
        video_python.parent.mkdir(parents=True)
        video_python.write_text("fake", encoding="utf-8")
        _, params, db = self.app.build_job("collect_analyze", None,
            {"channels": "one", "image": True, "video": True, "video_ocr": False}, "fixture")
        job = {"id": "fixture", "params": params, "_db": db}
        image = self.app._media_analyze_argv(job, "image", self.root / "media" / "one.jpg", 55)
        self.assertEqual(image[0], sys.executable)
        self.assertIn("image", image)
        self.assertIn("--ocr-language", image)
        self.assertNotIn("--vision", image)
        self.assertEqual(image[image.index("--message-id") + 1], "55")
        video = self.app._media_analyze_argv(job, "video", self.root / "media" / "one.mp4", 55)
        self.assertEqual(video[0], str(video_python))
        self.assertEqual(video[video.index("--whisper-model") + 1], "tiny")
        self.assertEqual(video[video.index("--interval") + 1], "5")
        self.assertEqual(video[video.index("--max-frames") + 1], "12")
        self.assertEqual(video[video.index("--max-duration") + 1], "600")
        self.assertIn("--skip-vision", video)
        self.assertNotIn("--ocr", video)
        for argv in (image, video):
            self.assertNotIn("--allow-model-download", argv)
            self.assertNotIn("--allow-remote", argv)

    def test_collect_analyze_selects_only_pending_parts_of_new_runs(self):
        self.telegram_session()
        _, params, db = self.app.build_job("collect_analyze", None,
            {"channels": "one", "image": True, "video": True}, "fixture")
        job = {"id": "fixture", "params": params, "_db": db}
        baseline = self.app._latest_run_id(db)
        with Database(self.dbpath) as store:
            store.save_payload({"backend": "web", "posts": [
                {"channel": "chan", "message_id": 41, "text": "Tin có ảnh", "media_types": ["photo"]},
                {"channel": "chan", "message_id": 42, "text": "Tin có video", "media_types": ["video"]},
                {"channel": "chan", "message_id": 43, "text": "Tin chỉ có chữ"},
                {"channel": "chan", "message_id": 44, "text": "Ảnh thứ hai", "media_types": ["photo"]},
            ]}, tool="collect", source="chan")
        with self.app.read_db() as conn:
            expected = [(row[0], "image") for row in conn.execute("SELECT id FROM messages WHERE message_id=41")] + \
                       [(row[0], "video") for row in conn.execute("SELECT id FROM messages WHERE message_id=42")] + \
                       [(row[0], "image") for row in conn.execute("SELECT id FROM messages WHERE message_id=44")]
        parts = self.app._new_media_parts(job, baseline)
        self.assertEqual([(part["id"], part["kind"]) for part in parts], expected)
        _, capped_params, _ = self.app.build_job("collect_analyze", None,
            {"channels": "one", "image": True, "video": True, "analyze_limit": 1}, "cap")
        capped = self.app._new_media_parts({"id": "cap", "params": capped_params, "_db": db}, baseline)
        self.assertEqual([(part["id"], part["kind"]) for part in capped], [expected[0], expected[1]],
                         "the cap keeps the first parts of each type only")
        self.assertEqual(self.app._new_media_parts(job, self.app._latest_run_id(db)), [])

    def test_collect_analyze_runs_one_child_per_new_part(self):
        self.telegram_session()
        argv, params, db = self.app.build_job("collect_analyze", None,
            {"channels": "one", "image": True}, "fixture")
        job = {"id": "fixture", "params": params, "_db": db, "_argv": argv, "logs": []}
        preview = self.root / "media" / "preview.jpg"
        preview.write_bytes(b"fixture preview")
        with patch.object(self.app, "_new_media_parts", return_value=[{"id": 41, "kind": "image"}]), \
                patch.object(self.app, "message_media",
                             return_value={"url": "https://cdn.telesco.pe/file/p?path=preview.jpg"}), \
                patch.object(self.app, "_run_child", return_value=0) as child:
            self.assertEqual(self.app._collect_analyze(job), 0)
        self.assertEqual(child.call_count, 2)
        collect_argv = child.call_args_list[0].args[1]
        self.assertIn("--channel", collect_argv)
        part_argv = child.call_args_list[1].args[1]
        self.assertIn("--message-id", part_argv)
        self.assertEqual(part_argv[part_argv.index("--message-id") + 1], "41")

    def test_only_short_lane_has_workers(self):
        with patch.object(self.app, "build_job", return_value=(["fake"], {}, self.dbpath)), \
                patch.object(self.app, "_run_child", return_value=0):
            job = self.app.submit({"kind": "collect"})
            self.app._queues["short"].join()
            self.assertEqual(self.app.job(job["id"])["status"], "succeeded")
            self.assertEqual(set(self.app._workers), {"short"})
            self.assertEqual(len(self.app._workers["short"]), 1)

    def test_close_cancels_running_and_queued_short_jobs(self):
        started = {"collect": threading.Event()}
        release = threading.Event()
        self.addCleanup(release.set)

        def run(job, argv):
            started[job["kind"]].set()
            while job["id"] not in self.app._cancelled:
                if release.wait(0.01):
                    break
            return 0

        with patch.object(self.app, "build_job", side_effect=lambda k, d, p, i: (["fake"], p, self.dbpath)), \
                patch.object(self.app, "_run_child", side_effect=run):
            store_path = self.app._store.path
            jobs = []
            for kind, count in (("collect", 6),):
                jobs.append(self.app.submit({"kind": kind}))
                self.assertTrue(started[kind].wait(3))
                jobs.extend(self.app.submit({"kind": kind}) for _ in range(count - 1))
            self.app.close()
            for job in jobs:
                self.assertEqual(self.app.job(job["id"])["status"], "cancelled")
                self.assertTrue(self.app._jobs[job["id"]]["_drained"])
            for lane in ("short",):
                self.assertEqual(self.app._queues[lane].unfinished_tasks, 0)
                self.assertTrue(all(not worker.is_alive() for worker in self.app._workers[lane]))
            with closing(sqlite3.connect(store_path)) as conn:
                persisted = conn.execute("SELECT id,status,ended_at FROM dashboard_jobs").fetchall()
            self.assertEqual({row[0] for row in persisted}, {job["id"] for job in jobs})
            self.assertTrue(all(row[1] == "cancelled" and row[2] for row in persisted))
            with self.assertRaises(ds.DashboardError) as closed:
                self.app.submit({"kind": "collect"})
            self.assertEqual(closed.exception.code, "closed")

    def test_short_queue_capacity_and_global_job_cap_remains(self):
        with patch.object(self.app, "build_job", side_effect=lambda k, d, p, i: (["fake"], p, self.dbpath)), \
                patch.object(threading.Thread, "start"):
            for kind in ("collect",):
                for _ in range(8):
                    self.app.submit({"kind": kind})
                with self.assertRaises(ds.DashboardError) as full:
                    self.app.submit({"kind": kind})
                self.assertEqual(full.exception.code, "queue_full")
                self.assertIn("Hàng đợi", str(full.exception))
            # Fill the retained-job cap without relying on worker scheduling.
            for index in range(32):
                self.app._jobs[f"retained-{index}"] = {"status": "running", "kind": "collect"}
            with self.assertRaises(ds.DashboardError) as full:
                self.app.submit({"kind": "collect"})
            self.assertIn("40", str(full.exception))
        # These queues deliberately have no running workers.
        self.app._jobs.clear()
        for workers in self.app._workers.values():
            workers.clear()

    def test_cancel_grace_escalates_owned_process(self):
        for kind, grace in (("watch", 3), ("collect", 3)):
            with self.subTest(kind=kind):
                process = Mock()
                process.wait.side_effect = [ds.subprocess.TimeoutExpired("fake", grace),
                                            ds.subprocess.TimeoutExpired("fake", 2), 0]
                self.app._jobs["grace-test"] = {"kind": kind}
                self.app._processes["grace-test"] = process
                with patch.object(self.app, "_signal_process") as signal_process:
                    self.app._finish_cancel("grace-test", process)
                self.assertEqual([call.kwargs["timeout"] for call in process.wait.call_args_list], [grace, 2, 2])
                self.assertEqual([call.args[1] for call in signal_process.call_args_list],
                                 [ds.signal.SIGTERM, ds.signal.SIGKILL])
        del self.app._jobs["grace-test"]
        del self.app._processes["grace-test"]

    def test_cancel_only_owned_group_and_drain_queued_cancel(self):
        reading, release = threading.Event(), threading.Event()
        class BlockingOutput:
            def read1(self, size):
                reading.set()
                if not release.wait(5):
                    raise RuntimeError("cancel did not release fake child")
                return b""
            def close(self):
                pass
        class FakeProcess:
            pid = 999999998
            stdout = BlockingOutput()
            returncode = None
            def poll(self):
                return self.returncode
            def wait(self, timeout=None):
                self.returncode = -2
                release.set()
                return self.returncode
        with patch.object(ds.subprocess, "Popen", return_value=FakeProcess()) as popen, patch.object(ds.os, "killpg") as killpg:
            active = self.app.submit({"kind": "collect", "params": {"demo": True}})
            self.assertTrue(reading.wait(3))
            queued = self.app.submit({"kind": "collect", "params": {"demo": True}})
            self.assertEqual(self.app.cancel(queued["id"])["status"], "cancelled")
            self.assertEqual(self.app.cancel(active["id"])["status"], "cancelling")
            self.app._queues["short"].join()
            self.assertEqual(self.app.job(active["id"])["status"], "cancelled")
            self.assertEqual(self.app.job(queued["id"])["status"], "cancelled")
            self.assertEqual(popen.call_count, 1)
            killpg.assert_called_once_with(999999998, ds.signal.SIGINT)
            self.assertFalse(self.app._processes)

    def test_video_export_paths_evidence_and_bounded_scan(self):
        clip = self.root / "media" / "clip.mp4"
        clip.write_bytes(b"video")
        frame = self.root / "media" / "frame.jpg"
        frame.write_bytes(b"photo")
        with Database(self.dbpath) as db:
            db.conn.execute("""INSERT INTO video_analyses(created_at,pipeline_version,source_path,video_sha256,status,
                artifact_dir,options_json,media_json,transcript_json,vision_json,evidence_json)
                VALUES(?,?,?,?,?,?,?,?,?,?,?)""", ("2026-01-14", "test", str(clip), "hash", "partial", str(frame.parent),
                '{"api_key":"DO_NOT_EXPOSE"}', json.dumps({"frames": [{"path": str(frame), "timestamp": 1.5}, {"path": "/etc/passwd", "timestamp": 2}], "local_ocr": {"status": "success", "provider": "tesseract", "text": "Video chữ", "frames": [{"timestamp": 1.5, "words": [{"text": "chữ", "confidence": 90}]}], "source_path": "/secret", "api_key": "DO_NOT_EXPOSE"}}),
                '{"text":"Public words"}', '{"status":"skipped"}', '{"sampling":{"selected":1},"secret":"DO_NOT_EXPOSE","source_json":{"x":1},"nan":NaN}'))
            db.conn.commit()
        with self.app.read_db() as conn:
            result = self.app.videos(conn)
        self.assertEqual(result["files"][0]["path"], "clip.mp4")
        self.assertEqual(result["files"][0]["source_ids"], [])
        self.assertEqual(result["sources"], [])
        analysis = result["analyses"][0]
        self.assertEqual(analysis["source_path"], "clip.mp4")
        self.assertEqual(analysis["frames"], [{"url": "/api/media?path=frame.jpg", "timestamp": 1.5}])
        self.assertEqual(analysis["local_ocr"]["text"], "Video chữ")
        self.assertEqual(analysis["local_ocr"]["frames"][0]["words"][0]["confidence"], 90)
        self.assertNotIn("/secret", json.dumps(result))
        self.assertNotIn(str(self.root), json.dumps(result))
        self.assertNotIn("DO_NOT_EXPOSE", json.dumps(result))
        self.assertIsNone(analysis["evidence"]["nan"])
        for i in range(210):
            (self.root / "media" / f"clip{i}.mp4").write_bytes(b"v")
        with self.app.read_db() as conn:
            self.assertLessEqual(len(self.app.videos(conn)["files"]), 200)

    def test_translation_jobs_validate_argv_consent_and_duplicate_guard(self):
        ids = {}
        with Database(self.dbpath) as db:
            for kind in ('image', 'video'):
                ids[kind] = self.library_analysis(db.conn, kind, '/missing')
            db.conn.commit()
        self.app.settings({'vision_provider': 'openai', 'vision_model': 'local',
                           'vision_url': 'http://localhost/v1'})
        for kind in ('image', 'video'):
            job_kind, id_key = kind + '_translate', kind + '_id'
            for value, status in ((9999, 404), (ids[kind], 409)):
                with self.assertRaises(ds.DashboardError) as caught:
                    self.app.build_job(job_kind, None, {id_key: value}, 'fixture')
                self.assertEqual(caught.exception.status, status)
            with Database(self.dbpath) as db:
                db.conn.execute(f'UPDATE {kind}_analyses SET vision_json=? WHERE id=?',
                    (json.dumps({'frames': [{'timestamp': 0, 'description': 'scene'}]}), ids[kind]))
                db.conn.commit()
            argv, params, _ = self.app.build_job(job_kind, None, {id_key: ids[kind]}, 'fixture')
            self.assertEqual(argv[2:7], [kind, '--db', str(self.dbpath), 'translate', str(ids[kind])])
            self.assertIn('--vision-model', argv)
            self.assertNotIn('--vision', argv)
            self.assertFalse(params['allow_remote'])
            with patch.object(threading.Thread, 'start'):
                self.app.submit({'kind': job_kind, 'params': {id_key: ids[kind]}})
                with self.assertRaises(ds.DashboardError) as caught:
                    self.app.submit({'kind': job_kind, 'params': {id_key: ids[kind]}})
                self.assertEqual(caught.exception.status, 409)
                self.assertIn('đang được dịch', str(caught.exception))
            self.app._workers['short'].clear()
        self.app.settings({'vision_provider': 'openai', 'vision_model': 'remote',
                           'vision_url': 'https://api.openai.com/v1', 'vision_key': 'fixture-key'})
        for kind in ('image', 'video'):
            with self.assertRaises(ds.DashboardError) as caught:
                self.app.build_job(kind + '_translate', None, {kind + '_id': ids[kind]}, 'fixture')
            self.assertEqual(caught.exception.code, 'consent_required')
            argv, _, _ = self.app.build_job(kind + '_translate', None,
                {kind + '_id': ids[kind], 'allow_remote': True}, 'fixture')
            self.assertIn('--allow-remote', argv)

    def test_media_translations_merge_latest_and_support_missing_table(self):
        ids = {}
        with Database(self.dbpath) as db:
            for kind in ('image', 'video'):
                aid = ids[kind] = self.library_analysis(db.conn, kind, '/missing')
                vision = {'status': 'success', 'frames': [
                    {'timestamp': 0, 'description': 'scene'},
                    {'timestamp': 1, 'description': 'other', 'description_vi': 'Có sẵn'},
                    {'timestamp': 2, 'description': 'last'}]}
                db.conn.execute(f'UPDATE {kind}_analyses SET vision_json=? WHERE id=?', (json.dumps(vision), aid))
                for vi in ('Cũ', 'Mới'):
                    db.conn.execute('INSERT INTO vision_translations(kind,analysis_id,created_at,frames_json) VALUES(?,?,?,?)',
                        (kind, aid, '2026-01-01', json.dumps([
                            {'index': 0, 'timestamp': 0, 'description_vi': vi},
                            {'index': 1, 'timestamp': 1, 'description_vi': 'Ghi đè'},
                            {'index': 2, 'timestamp': 99, 'description_vi': 'Sai thời điểm'}])))
            db.conn.commit()
        for kind in ('image', 'video'):
            with self.app.read_db() as conn:
                item = getattr(self.app, kind + 's')(conn)['analyses'][0]
            self.assertTrue(item['vision_translatable'])
            self.assertEqual(item['vision']['frames'][0]['description_vi'], 'Mới')
            self.assertEqual(item['vision']['frames'][1]['description_vi'], 'Có sẵn')
            self.assertNotIn('description_vi', item['vision']['frames'][2])
        with Database(self.dbpath) as db:
            for kind in ('image', 'video'):
                db.conn.execute('INSERT INTO vision_translations(kind,analysis_id,created_at,frames_json) VALUES(?,?,?,?)',
                    (kind, ids[kind], '2026-01-02', json.dumps([
                        {'index': 0, 'timestamp': 0, 'description_vi': 'Cảnh'},
                        {'index': 2, 'timestamp': 2, 'description_vi': 'Cuối'}])))
            db.conn.commit()
        for kind in ('image', 'video'):
            with self.app.read_db() as conn:
                self.assertFalse(getattr(self.app, kind + 's')(conn)['analyses'][0]['vision_translatable'])
        with Database(self.dbpath) as db:
            db.conn.execute('DROP TABLE vision_translations')
            db.conn.commit()
        for kind in ('image', 'video'):
            with self.app.read_db() as conn:
                item = getattr(self.app, kind + 's')(conn)['analyses'][0]
            self.assertTrue(item['vision_translatable'])
            self.assertNotIn('description_vi', item['vision']['frames'][0])

    @staticmethod
    def library_analysis(conn, kind, path, message_id=None):
        evidence = "ocr_json" if kind == "image" else "transcript_json"
        return conn.execute(f"""INSERT INTO {kind}_analyses
            (created_at,pipeline_version,message_row_id,source_path,{kind}_sha256,status,
             artifact_dir,options_json,media_json,{evidence},vision_json,evidence_json)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""", ("2026-01-14", "fixture", message_id,
            str(path), "fixture-hash", "partial", "private-artifacts", "{}", "{}", "{}", "{}", "{}")).lastrowid

    def test_media_library_sources_use_exact_paths_and_entity_primary_keys(self):
        with Database(self.dbpath) as db:
            db.save_payload({"backend": "api", "posts": [
                {"channel": "librarychannel", "chat_id": 456, "peer_type": "channel",
                 "entity_kind": "channel", "message_id": 1, "text": "channel attachment"},
                {"channel": "libraryuser", "chat_id": 456, "peer_type": "user",
                 "entity_kind": "user", "message_id": 1, "text": "user attachment"},
                {"channel": "outsideonly", "chat_id": 789, "message_id": 1, "text": "outside attachment"},
            ]})
            rows = {row["text"]: dict(row) for row in db.conn.execute(
                "SELECT m.id,m.entity_id,m.text FROM messages m WHERE text LIKE '% attachment'")}
            channel, user, outside = (rows[key] for key in
                ("channel attachment", "user attachment", "outside attachment"))
            db.conn.execute("UPDATE entities SET username='shared',title='Same title' WHERE id IN (?,?)",
                            (channel["entity_id"], user["entity_id"]))
            for kind, extension in (("image", "png"), ("video", "mp4")):
                for folder in ("one", "two"):
                    (self.root / "media" / kind / folder).mkdir(parents=True, exist_ok=True)
                first = self.root / "media" / kind / "one" / f"shared.{extension}"
                second = self.root / "media" / kind / "two" / f"shared.{extension}"
                local = self.root / "media" / f"local.{extension}"
                for path in (first, second, local):
                    path.write_bytes(b"fixture")
                (self.root / "media" / f"linked.{extension}").symlink_to(first)
                self.library_analysis(db.conn, kind, first, channel["id"])
                self.library_analysis(db.conn, kind, f"media/{kind}/one/shared.{extension}", user["id"])
                self.library_analysis(db.conn, kind, first, channel["id"])  # duplicate provenance
                self.library_analysis(db.conn, kind, f"{kind}/two/shared.{extension}", user["id"])
                self.library_analysis(db.conn, kind, f"/private/shared.{extension}", outside["id"])
                self.library_analysis(db.conn, kind, f"linked.{extension}", outside["id"])
                self.library_analysis(db.conn, kind, f"{kind}/one/../two/shared.{extension}", outside["id"])
                self.library_analysis(db.conn, kind, f"shared.{extension}", outside["id"])
                for _ in range(25):
                    self.library_analysis(db.conn, kind, local)  # push every link beyond history page
            db.conn.commit()
        before = self.dbpath.read_bytes()
        with self.app.read_db() as conn, patch.object(ds.urllib.request, "urlopen") as network, \
                patch.object(ds.subprocess, "Popen") as process:
            for kind, extension in (("image", "png"), ("video", "mp4")):
                with self.subTest(kind=kind):
                    result = getattr(self.app, kind + "s")(conn)
                    files = {item["path"]: item["source_ids"] for item in result["files"]}
                    self.assertEqual(files, {
                        f"{kind}/one/shared.{extension}": sorted([channel["entity_id"], user["entity_id"]]),
                        f"{kind}/two/shared.{extension}": [user["entity_id"]],
                        f"local.{extension}": [],
                    })
                    self.assertEqual(result["sources"], [
                        {"id": channel["entity_id"], "title": "Same title", "username": "shared",
                         "kind": "channel", "telegram_id": "456"},
                        {"id": user["entity_id"], "title": "Same title", "username": "shared",
                         "kind": "user", "telegram_id": "456"},
                    ])
                    self.assertEqual(len(result["analyses"]), 20)
                    self.assertTrue(all(item["source_path"] == f"local.{extension}" for item in result["analyses"]))
                    self.assertNotIn(str(self.root), json.dumps(result))
            self.assertEqual(conn.total_changes, 0)
            network.assert_not_called()
            process.assert_not_called()
        self.assertEqual(before, self.dbpath.read_bytes(), "library enrichment must never write or migrate")

    def test_media_library_sources_include_only_exact_collector_attachment_paths(self):
        for kind, extension in (("image", "png"), ("video", "mp4")):
            folder = self.root / "media" / kind
            folder.mkdir()
            first, second = folder / f"first.{extension}", folder / f"second.{extension}"
            local = folder / f"local.{extension}"
            for path in (first, second, local):
                path.write_bytes(b"fixture")
            with Database(self.dbpath) as db:
                db.save_payload({"backend": "api", "posts": [
                    {"channel": "attachments", "message_id": f"{kind}-one", "media_path": str(first)},
                    {"channel": "attachments", "message_id": f"{kind}-two", "media_path": f"media/{kind}/second.{extension}"},
                    {"channel": "attachments", "message_id": f"{kind}-three", "media_path": f"{kind}/first.{extension}"},
                    {"channel": "unproven", "message_id": f"{kind}-basename", "media_path": local.name},
                    {"channel": "unproven", "message_id": f"{kind}-photo", "photo_path": str(local)},
                    {"channel": "unproven", "message_id": f"{kind}-url", "media_path": f"https://example.test/{kind}/local.{extension}"},
                    {"channel": "unproven", "message_id": f"{kind}-nested", "media": {"path": str(local)}},
                    {"channel": "unproven", "message_id": f"{kind}-array", "media_path": [str(local)]},
                ]})
                source_id = db.conn.execute("SELECT id FROM entities WHERE username='attachments'").fetchone()[0]
                # Malformed and non-object records must not break attribution.
                db.conn.execute("UPDATE messages SET record_json='not json' WHERE message_id=?", (f"{kind}-photo",))
                db.conn.execute("UPDATE messages SET record_json='[]' WHERE message_id=?", (f"{kind}-nested",))
                db.conn.commit()
            with self.app.read_db() as conn:
                result = getattr(self.app, kind + "s")(conn)
            self.assertEqual({item["path"]: item["source_ids"] for item in result["files"]}, {
                f"{kind}/first.{extension}": [source_id], f"{kind}/second.{extension}": [source_id],
                f"{kind}/local.{extension}": [],
            })
            self.assertEqual([source["id"] for source in result["sources"]], [source_id])

    def test_media_library_sources_gracefully_handle_minimal_and_legacy_schemas(self):
        (self.root / "media" / "local.png").write_bytes(b"fixture")
        (self.root / "media" / "local.mp4").write_bytes(b"fixture")
        schemas = (
            "",  # no optional linkage tables at all
            "CREATE TABLE entities(id INTEGER PRIMARY KEY); CREATE TABLE messages(id INTEGER PRIMARY KEY);",
            """CREATE TABLE entities(id INTEGER PRIMARY KEY,title TEXT);
               CREATE TABLE messages(id INTEGER PRIMARY KEY,entity_id INTEGER,record_json TEXT);
               CREATE TABLE image_analyses(id INTEGER PRIMARY KEY,source_path TEXT);
               CREATE TABLE video_analyses(id INTEGER PRIMARY KEY,source_path TEXT);
               CREATE TABLE image_classifications(id INTEGER PRIMARY KEY);
               CREATE TABLE video_classifications(id INTEGER PRIMARY KEY);
               INSERT INTO entities VALUES(1,'Unlinked');
               INSERT INTO messages VALUES(7,1,'{}');
               INSERT INTO image_analyses VALUES(1,'local.png');
               INSERT INTO video_analyses VALUES(1,'local.mp4');""",
        )
        for schema in schemas:
            with self.subTest(schema=schema), closing(sqlite3.connect(":memory:")) as conn:
                conn.row_factory = sqlite3.Row
                conn.executescript(schema)
                conn.execute("PRAGMA query_only=ON")
                before = conn.total_changes
                for method, path in ((self.app.images, "local.png"), (self.app.videos, "local.mp4")):
                    result = method(conn)
                    self.assertEqual([(item["path"], item["source_ids"]) for item in result["files"]], [(path, [])])
                    self.assertEqual(result["sources"], [])
                    self.assertEqual(result["analyses"], [])
                    self.assertEqual(result["classifications"], [])
                self.assertEqual(conn.total_changes, before)

    def test_media_library_legacy_analysis_without_message_link_keeps_history(self):
        with closing(sqlite3.connect(":memory:")) as conn:
            conn.row_factory = sqlite3.Row
            conn.executescript("""CREATE TABLE entities(id INTEGER PRIMARY KEY,title TEXT);
                CREATE TABLE messages(id INTEGER PRIMARY KEY,entity_id INTEGER,record_json TEXT);
                INSERT INTO entities VALUES(1,'Attachment source');
                INSERT INTO messages VALUES(8,1,'{"media_path":"linked.png"}');""")
            for kind, extension, evidence in (("image", "png", "ocr_json"), ("video", "mp4", "transcript_json")):
                (self.root / "media" / f"linked.{extension}").write_bytes(b"fixture")
                conn.execute(f"""CREATE TABLE {kind}_analyses (
                    id INTEGER PRIMARY KEY,status TEXT,source_path TEXT,{kind}_sha256 TEXT,
                    created_at TEXT,error_code TEXT,media_json TEXT,{evidence} TEXT,
                    vision_json TEXT,evidence_json TEXT)""")
                conn.execute(f"INSERT INTO {kind}_analyses VALUES(1,'partial',?,'hash','2026-01-14',NULL,'{{}}','{{}}','{{}}','{{}}')",
                             (f"linked.{extension}",))
            conn.execute("PRAGMA query_only=ON")
            for kind in ("image", "video"):
                result = getattr(self.app, kind + "s")(conn)
                self.assertEqual(len(result["analyses"]), 1, "missing linkage does not erase compatible legacy history")
                expected = [1] if kind == "image" else []
                self.assertEqual(result["files"][0]["source_ids"], expected)
                self.assertEqual(result["sources"], ([{"id": 1, "title": "Attachment source",
                    "username": None, "kind": "unknown", "telegram_id": None}] if kind == "image" else []))

    def test_media_library_scan_prioritizes_originals_without_raising_entry_bound(self):
        # Create original trees first, artifacts last: the old LIFO traversal
        # consumed its entire page in generated frames before reaching previews.
        for directory in ("previews", "telegram_downloads/nested", "images", "videos"):
            (self.root / "media" / directory).mkdir(parents=True)
        originals = []
        with Database(self.dbpath) as db:
            for kind, extension in (("image", "png"), ("video", "mp4")):
                for directory in ("previews", "telegram_downloads/nested"):
                    path = self.root / "media" / directory / f"original.{extension}"
                    path.write_bytes(b"fixture")
                    self.library_analysis(db.conn, kind, path, 1)
                    originals.append(path.relative_to(self.root / "media").as_posix())
            source_id = db.conn.execute("SELECT entity_id FROM messages WHERE id=1").fetchone()[0]
            db.conn.commit()
        for directory in ("images", "videos"):
            for index in range(240):
                (self.root / "media" / directory / f"frame-{index}.png").write_bytes(b"generated frame")
        local = self.root / "media" / "local.png"
        local.write_bytes(b"unlinked local asset")
        real_scandir = ds.os.scandir
        examined = []
        class CountedEntry:
            def __init__(self, entry):
                self.entry = entry
            def __getattr__(self, name):
                return getattr(self.entry, name)
            def is_symlink(self):
                examined.append(self.entry.path)
                return self.entry.is_symlink()
        @contextmanager
        def counted_scandir(path):
            with real_scandir(path) as entries:
                yield (CountedEntry(entry) for entry in entries)
        with self.app.read_db() as conn, patch.object(ds.os, "scandir", side_effect=counted_scandir):
            for kind, extension in (("image", "png"), ("video", "mp4")):
                examined.clear()
                result = getattr(self.app, kind + "s")(conn)
                self.assertEqual(len(examined), 200, "directories and non-matching frame files share the original bound")
                files = {item["path"]: item["source_ids"] for item in result["files"]}
                for relative in originals:
                    if relative.endswith("." + extension):
                        self.assertEqual(files[relative], [source_id])
                self.assertEqual([source["id"] for source in result["sources"]], [source_id])
                if kind == "image":
                    self.assertEqual(files["local.png"], [], "directory priority must not invent provenance")
                    self.assertTrue(any(path.startswith("videos/") or path.startswith("images/") for path in files))

    def test_media_library_sources_exclude_files_outside_scanner_page(self):
        for kind, extension in (("image", "png"), ("video", "mp4")):
            visible = self.root / "media" / f"visible.{extension}"
            hidden = self.root / "media" / f"not-scanned.{extension}"
            visible.write_bytes(b"fixture")
            hidden.write_bytes(b"fixture")
            with Database(self.dbpath) as db:
                self.library_analysis(db.conn, kind, hidden, 1)
                db.conn.commit()
            with self.app.read_db() as conn, patch.object(self.app, "_media_files", return_value=[{"path": visible.name}]):
                result = getattr(self.app, kind + "s")(conn)
            self.assertEqual(result["files"], [{"path": visible.name, "source_ids": []}])
            self.assertEqual(result["sources"], [])

    def test_media_library_source_queries_do_not_grow_with_files_or_links(self):
        def query_count(method):
            statements = []
            with self.app.read_db() as conn:
                conn.set_trace_callback(statements.append)
                method(conn)
                conn.set_trace_callback(None)
            return len(statements)

        for kind, extension in (("image", "png"), ("video", "mp4")):
            with self.subTest(kind=kind):
                path = self.root / "media" / f"batch.{extension}"
                path.write_bytes(b"fixture")
                with Database(self.dbpath) as db:
                    self.library_analysis(db.conn, kind, path, 1)
                    db.conn.commit()
                method = getattr(self.app, kind + "s")
                small = query_count(method)
                with Database(self.dbpath) as db:
                    for index in range(35):
                        path = self.root / "media" / f"batch-{index}.{extension}"
                        path.write_bytes(b"fixture")
                        self.library_analysis(db.conn, kind, path, 2)
                    db.conn.commit()
                self.assertEqual(query_count(method), small, "must batch provenance reads, never query per file")

    def test_media_library_source_queries_materialize_only_scanned_paths_not_records(self):
        marker = "UNRELATED-LARGE-MESSAGE-NEVER-MATERIALIZE"
        with Database(self.dbpath) as db:
            db.conn.execute("UPDATE messages SET record_json=? WHERE id=1", (
                json.dumps({"text": marker * 20000, "media_path": "/private/unrelated.png"}),))
            for kind, extension in (("image", "png"), ("video", "mp4")):
                (self.root / "media" / f"scanned.{extension}").write_bytes(b"fixture")
                self.library_analysis(db.conn, kind, f"./scanned.{extension}", 1)
                for index in range(30):
                    self.library_analysis(db.conn, kind, f"/private/unrelated-{index}.{extension}", 1)
            db.conn.commit()
        for kind, extension in (("image", "png"), ("video", "mp4")):
            relative = f"scanned.{extension}"
            with Database(self.dbpath) as db:
                db.conn.execute("UPDATE messages SET record_json=? WHERE id=2", (
                    json.dumps({"media_path": f"./media/{relative}"}),))
                source_id = db.conn.execute("SELECT entity_id FROM messages WHERE id=1").fetchone()[0]
                db.conn.commit()
            materialized_paths = []
            def bounded_row(cursor, row):
                names = [column[0] for column in cursor.description]
                self.assertNotIn("record_json", names, "never return a whole message JSON to Python")
                for value in row:
                    if isinstance(value, str):
                        self.assertNotIn(marker, value)
                if "source_path" in names:
                    value = row[names.index("source_path")]
                    self.assertIn(value, (f"./{relative}", f"./media/{relative}"))
                    materialized_paths.append(value)
                return sqlite3.Row(cursor, row)
            with self.app.read_db() as conn:
                conn.row_factory = bounded_row
                columns = self.app._media_columns(conn, kind)
                files = [{"path": relative}]
                with patch.object(ds, "_json", side_effect=AssertionError("do not parse message records in Python")):
                    sources = self.app._media_library_sources(conn, files, kind, columns)
            self.assertEqual(set(materialized_paths), {f"./{relative}", f"./media/{relative}"})
            self.assertEqual(files, [{"path": relative, "source_ids": [source_id]}])
            self.assertEqual([source["id"] for source in sources], [source_id])

    def test_media_library_sources_keep_analysis_links_without_sqlite_json_functions(self):
        path = self.root / "media" / "no-json.png"
        path.write_bytes(b"fixture")
        with Database(self.dbpath) as db:
            self.library_analysis(db.conn, "image", path, 1)
            source_id = db.conn.execute("SELECT entity_id FROM messages WHERE id=1").fetchone()[0]
            db.conn.commit()
        with self.app.read_db() as conn:
            # Deny only JSON functions to model a build where the optional
            # extension is unavailable; ordinary analysis attribution must work.
            class NoJsonConnection:
                def execute(self, sql, args=()):
                    if "json_valid(" in sql:
                        raise sqlite3.OperationalError("no such function: json_valid")
                    return conn.execute(sql, args)
            result = self.app.images(NoJsonConnection())
        self.assertEqual(result["files"][0]["source_ids"], [source_id])
        self.assertEqual([source["id"] for source in result["sources"]], [source_id])

    def image_fixture(self):
        image = self.root / "media" / "poster.png"
        image.write_bytes(b"fixture image, never decoded")
        ocr = {"status": "success", "provider": "tesseract", "version": "5.fixture", "languages": ["vie", "eng"],
               "text": "Cảnh báo <script>not HTML</script>", "words": [{"text": "Cảnh", "confidence": 94.5,
               "bbox": {"left": 1, "top": 2, "width": 30, "height": 10}}],
               "image": {"width": 300, "height": 200, "source_path": "/secret"}, "api_key": "DO_NOT_EXPOSE",
               "limitations": ["OCR does not understand scenes"]}
        with Database(self.dbpath) as db:
            cursor = db.conn.execute("""INSERT INTO image_analyses(created_at,pipeline_version,source_path,image_sha256,status,
                artifact_dir,options_json,media_json,ocr_json,vision_json,evidence_json)
                VALUES(?,?,?,?,?,?,?,?,?,?,?)""", ("2026-01-14", "test", str(image), "imagehash", "partial", str(image.parent),
                '{"api_key":"DO_NOT_EXPOSE"}', json.dumps({"width": 300, "path": str(image)}), json.dumps(ocr),
                '{"status":"skipped"}', '{"gaps":["vision_skipped"],"secret":"DO_NOT_EXPOSE","nan":NaN}'))
            image_id = cursor.lastrowid
            db.conn.execute("""INSERT INTO image_classifications(image_analysis_id,created_at,batch_id,provider,model,
                backend_key,rubric_version,rubric_json,evidence_sha256,evidence_json,source_json,status,label)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""", (image_id, "2026-01-14", "fixture", "mock", "fixture-model", "mock",
                "1", "{}", "hash", "{}", '{"secret":"DO_NOT_EXPOSE"}', "success", "insufficient_information"))
            db.conn.commit()
        return image, image_id

    def test_http_images_schema4_safe_evidence_and_media_refs(self):
        image, image_id = self.image_fixture()
        (self.root / "media" / "sub").mkdir()
        (self.root / "media" / "sub" / "nested.webp").write_bytes(b"fixture")
        (self.root / "media" / "linked.png").symlink_to(image)
        (self.root / "media" / "linked-dir").symlink_to(self.root / "media" / "sub", target_is_directory=True)
        (self.root / "media" / "not-ocr.gif").write_bytes(b"fixture")
        before = self.dbpath.read_bytes()
        server = self.start_server()
        status, headers, raw = self.request(server, "GET", "/api/images")
        self.assertEqual(status, 200, raw)
        self.assertEqual(headers["Cache-Control"], "no-store")
        result = json.loads(raw)
        self.assertEqual({f["path"] for f in result["files"]}, {"poster.png", "sub/nested.webp"})
        self.assertTrue(all(f["source_ids"] == [] for f in result["files"]))
        self.assertEqual(result["sources"], [])
        analysis = result["analyses"][0]
        self.assertEqual(analysis["id"], image_id)
        self.assertEqual(analysis["source_path"], "poster.png")
        self.assertEqual(analysis["source_url"], "/api/media?path=poster.png")
        self.assertEqual(analysis["source_sha256"], "imagehash")
        self.assertEqual(analysis["ocr"]["words"][0]["confidence"], 94.5)
        self.assertEqual(analysis["ocr"]["text"], "Cảnh báo <script>not HTML</script>")
        self.assertEqual(analysis["evidence"]["gaps"], ["vision_skipped"])
        self.assertIsNone(analysis["evidence"]["nan"])
        self.assertNotIn("DO_NOT_EXPOSE", raw.decode())
        self.assertNotIn(str(self.root), raw.decode())
        self.assertNotIn("/secret", raw.decode())
        self.assertEqual(result["classifications"][0]["image_analysis_id"], image_id)
        self.assertEqual(self.request(server, "GET", analysis["source_url"])[2], image.read_bytes())
        self.assertEqual(before, self.dbpath.read_bytes(), "image dashboard must never mutate/migrate storage")
        self.assertEqual(self.request(server, "GET", "/api/images?db=../test.sqlite3")[0], 400)
        self.assertEqual(self.request(server, "GET", "/api/images?limit=1000000")[0], 400)
        self.assertEqual(self.request(server, "GET", "/api/images?source=1")[0], 400)
        for i in range(210):
            (self.root / "media" / f"image{i}.png").write_bytes(b"fixture")
        with self.app.read_db() as conn:
            self.assertLessEqual(len(self.app.images(conn)["files"]), 200)

    def test_http_images_absent_on_read_only_schema1_through3(self):
        with closing(sqlite3.connect(self.dbpath)) as conn:
            conn.executescript("DROP TABLE image_classifications; DROP TABLE image_analyses;")
        server = self.start_server()
        for version in (1, 2, 3):
            with closing(sqlite3.connect(self.dbpath)) as conn:
                conn.execute(f"PRAGMA user_version={version}")
            before = self.dbpath.read_bytes()
            status, _, raw = self.request(server, "GET", "/api/images")
            self.assertEqual(status, 200, raw)
            self.assertEqual(json.loads(raw), {"files": [], "analyses": [], "classifications": [], "sources": [], "failed_count": 0})
            self.assertEqual(before, self.dbpath.read_bytes())
            with self.app.read_db() as conn:
                self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], version)
                self.assertNotIn("image_analyses", self.app._tables(conn))

    def test_image_job_argv_is_accepted_by_actual_cli_parser(self):
        from telegram_demo.cli import image as image_cli

        image = self.root / "media" / "parser-contract.png"
        image.write_bytes(b"fixture image, analyze is mocked")
        with patch.dict(os.environ, {}, clear=True):
            argv, _, _ = self.app.build_job("image_analyze", None,
                                          {"path": image.name, "ocr_language": "eng"}, "parser-contract")

        def inspect_dispatch(store, args):
            # Keep the actual parser, Database and ImageStore boundary. Only OCR /
            # vision execution is mocked, so flag drift must fail this contract.
            self.assertEqual(store.db.conn.execute("PRAGMA database_list").fetchone()[2], str(self.dbpath))
            self.assertEqual(args.command, "analyze")
            self.assertEqual(args.file, str(image))
            self.assertEqual(args.db, str(self.dbpath))
            self.assertEqual(args.timeout, 30)
            self.assertEqual(args.ocr_language, "eng")
            self.assertFalse(args.vision)
            self.assertFalse(args.allow_remote)
            return 0

        with patch.object(image_cli, "analyze", side_effect=inspect_dispatch) as analyze:
            # Strip the launcher, main.py and its image dispatcher only; do not
            # reconstruct parser arguments independently of DashboardApp.
            self.assertEqual(image_cli.main(argv[3:]), 0)
            analyze.assert_called_once()

    def test_image_and_video_ocr_fixed_jobs_and_validation(self):
        image, image_id = self.image_fixture()
        clip = self.root / "media" / "clip.mp4"
        clip.write_bytes(b"fixture")
        (self.root / ".venv-video" / "bin").mkdir(parents=True)
        (self.root / ".venv-video" / "bin" / "python").write_text("fixture, never executed")
        with patch.dict(os.environ, {}, clear=True):
            argv, params, _ = self.app.build_job("image_analyze", None, {"path": "poster.png"}, "fixture")
            self.assertEqual(argv[:3], [ds.sys.executable, str(self.root / "main.py"), "image"])
            self.assertIn(str(image), argv)
            self.assertEqual(argv[argv.index("--ocr-language") + 1], "vie+eng")
            self.assertEqual(argv[argv.index("--timeout") + 1], "30")
            self.assertNotIn("--vision", argv)
            self.assertFalse(params["vision"])
            self.assertNotIn("--allow-remote", argv)
            self.assertNotIn("--allow-model-download", argv)
            for language in ("vie+eng", "eng", "vie"):
                args, _, _ = self.app.build_job("image_analyze", None, {"path": "poster.png", "ocr_language": language}, "fixture")
                self.assertEqual(args[args.index("--ocr-language") + 1], language)
            invalid = [
                {"path": "../poster.png"}, {"path": str(image)}, {"path": "clip.mp4"},
                {"path": "poster.png", "ocr_language": "--help"}, {"path": "poster.png", "ocr_language": ["eng"]},
                {"path": "poster.png", "vision": "true"}, {"path": "poster.png", "vision": True},
                {"path": "poster.png", "tesseract": "/bin/sh"}, {"path": "poster.png", "allow_remote": "yes"},
                {"path": "poster.png", "ocr_timeout": 10000}, {"path": "poster.png", "language": "eng"},
            ]
            for suffix in ("gif", "bmp", "tiff"):
                (self.root / "media" / f"unsupported.{suffix}").write_bytes(b"fixture")
                invalid.append({"path": f"unsupported.{suffix}"})
            (self.root / "media" / "link.png").symlink_to(image)
            invalid.append({"path": "link.png"})
            for params in invalid:
                with self.subTest(params=params), self.assertRaises(ds.DashboardError):
                    self.app.build_job("image_analyze", None, params, "fixture")
            with self.assertRaises(ds.DashboardError):
                self.app.build_job("image_classify", None, {"image_id": image_id}, "fixture")
            self.app.settings({"jev_key": "mock-key-never-called"})
            argv, _, _ = self.app.build_job("image_classify", None, {"image_id": image_id, "allow_partial": True, "recheck": True}, "fixture")
            self.assertEqual(argv[2:7], ["image", "--db", str(self.dbpath), "classify", str(image_id)])
            self.assertIn("--allow-partial", argv)
            self.assertIn("--recheck", argv)
            for params in ({"image_id": 0}, {"image_id": 999}, {"image_id": True}, {"image_id": image_id, "allow_partial": "true"}):
                with self.assertRaises(ds.DashboardError):
                    self.app.build_job("image_classify", None, params, "fixture")
            for language in ("auto", "vi", "en"):
                argv, params, _ = self.app.build_job("video_analyze", None, {"path": "clip.mp4", "language": language}, "fixture")
                self.assertIn("--ocr", argv)
                self.assertEqual(argv[argv.index("--ocr-language") + 1], "vie+eng")
                self.assertIn("--skip-vision", argv)
                self.assertTrue(params["ocr"])
                self.assertNotIn("--allow-model-download", argv)
                self.assertNotIn("--allow-remote", argv)
            argv, _, _ = self.app.build_job("video_analyze", None, {"path": "clip.mp4", "ocr": False}, "fixture")
            self.assertNotIn("--ocr", argv)
            self.assertNotIn("--ocr-language", argv)
            for params in ({"path": "clip.mp4", "ocr": 1}, {"path": "clip.mp4", "ocr_language": "auto"}, {"path": "clip.mp4", "language": "eng"}):
                with self.assertRaises(ds.DashboardError):
                    self.app.build_job("video_analyze", None, params, "fixture")

    def test_share_key_gates_remote_clients_but_local_stays_open(self):
        app = ds.DashboardApp(self.dbpath, share_key="secret-key-123")
        self.addCleanup(app.close)
        server = app.create_server(0, "127.0.0.1")
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        host = f"127.0.0.1:{server.server_port}"

        def request(method, path, body=None, headers=None):
            conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            try:
                conn.request(method, path, body=body, headers={"Host": host, **(headers or {})})
                response = conn.getresponse()
                return response.status, response.getheaders(), response.read()
            finally:
                conn.close()

        # Mở local vẫn như bản gốc: không cần khóa cho kết nối loopback.
        status, _, _ = request("GET", "/")
        self.assertNotEqual(status, 401, "loopback mở như bản gốc, không bị chặn khóa")
        self.assertEqual(request("GET", "/api/bootstrap")[0], 200)
        # Từ máy khác (IP LAN) thì phải có khóa.
        self.assertFalse(ds.loopback_client("192.168.1.50"))
        self.assertTrue(ds.loopback_client("127.0.0.1"))
        self.assertTrue(ds.loopback_client("::1"))

        class Headers:
            def __init__(self, values):
                self.values = {key.lower(): value for key, value in values.items()}

            def get(self, name, default=""):
                return self.values.get(name.lower(), default)

        class Handler:
            def __init__(self, path, cookie=""):
                self.path = path
                self.headers = Headers({"Cookie": cookie} if cookie else {})
                self.sent = []

            def send_response(self, status):
                self.sent.append(status)

            def send_header(self, name, value):
                self.sent.append((name, value))

            def end_headers(self):
                pass

        remote = Handler("/")
        self.assertEqual(app._access(remote), ("login", 401))
        self.assertEqual(app._access(Handler("/?key=sai-khoa")), ("login", 401))
        query_key = Handler("/?key=secret-key-123")
        self.assertEqual(app._access(query_key), ("login", 401))
        self.assertEqual(query_key.sent, [], "query keys must not set cookies or redirect")
        with patch.object(ds, "loopback_client", return_value=False):
            status, headers, body = request("GET", "/?key=secret-key-123")
        self.assertEqual(status, 401)
        self.assertNotIn("Set-Cookie", dict(headers))
        self.assertNotIn("Location", dict(headers))
        self.assertIn(b'action="/login"', body)
        session_cookie = f"dashboard_access={app._access_token}"
        self.assertIsNone(app._access(Handler("/api/bootstrap", cookie=session_cookie)))
        for path in ("/style.css", "/logo.svg", "/favicon.ico", "/assets/fonts/font.woff2"):
            self.assertIsNone(app._access(Handler(path)))

    def share_login_handler(self):
        """Get the real request handler without binding a socket or starting a server."""
        app = ds.DashboardApp(self.dbpath, share_key="secret-key-123")
        self.addCleanup(app.close)
        with patch.object(ds, "lan_addresses", return_value=set()), \
                patch.object(ds.ThreadingHTTPServer, "__init__", autospec=True, return_value=None) as initialize:
            app.create_server(0)
        return app, initialize.call_args.args[2]

    def remote_login(self, handler_type, key, address="192.168.1.50"):
        handler = handler_type.__new__(handler_type)
        body = ds.urllib.parse.urlencode({"key": key}).encode()
        handler.path = "/login"
        handler.command = "POST"
        handler.client_address = (address, 54321)
        handler.headers = {"Content-Length": str(len(body)),
                           "Content-Type": "application/x-www-form-urlencoded"}
        handler.rfile = io.BytesIO(body)
        handler.wfile = io.BytesIO()
        handler.send_response = Mock()
        handler.send_header = Mock()
        handler.end_headers = Mock()
        handler.do_POST()
        handler.send_response.assert_called_once()
        return (handler.send_response.call_args.args[0],
                dict(call.args for call in handler.send_header.call_args_list),
                handler.wfile.getvalue())

    def test_share_query_key_cannot_create_access_cookie(self):
        app, _ = self.share_login_handler()
        for path in ("/", "/?key=wrong-key", "/?key=secret-key-123"):
            with self.subTest(path=path):
                handler = Mock(path=path, headers={})
                self.assertEqual(app._access(handler), ("login", 401))
                handler.send_response.assert_not_called()
                handler.send_header.assert_not_called()
        cookie = f"dashboard_access={app._access_token}"
        self.assertIsNone(app._access(Mock(path="/api/bootstrap", headers={"Cookie": cookie})))
        for path in ("/style.css", "/logo.svg", "/favicon.ico", "/assets/fonts/font.woff2"):
            self.assertIsNone(app._access(Mock(path=path, headers={})))

    def test_share_login_accepts_only_correct_form_key(self):
        app, handler = self.share_login_handler()
        status, headers, _ = self.remote_login(handler, "wrong-key")
        self.assertEqual(status, 401)
        self.assertNotIn("Set-Cookie", headers)
        status, headers, _ = self.remote_login(handler, "secret-key-123")
        self.assertEqual(status, 302)
        self.assertEqual(headers["Location"], "/")
        self.assertEqual(headers["Set-Cookie"],
                         f"dashboard_access={app._access_token}; Path=/; HttpOnly; SameSite=Lax; Max-Age=604800")

    def test_share_login_blocks_correct_key_after_ten_failures(self):
        app, handler = self.share_login_handler()
        for _ in range(10):
            self.assertEqual(self.remote_login(handler, "wrong-key")[0], 401)
        with patch.object(ds.secrets, "compare_digest", wraps=ds.secrets.compare_digest) as compare:
            status, headers, _ = self.remote_login(handler, "secret-key-123")
            self.assertEqual(status, 429)
            self.assertNotIn("Set-Cookie", headers)
            compare.assert_not_called()
        self.assertEqual(len(app._login_failures["192.168.1.50"]), 10)
        self.assertEqual(self.remote_login(handler, "secret-key-123", address="192.168.1.51")[0], 302)

    def test_share_login_success_resets_failures(self):
        app, handler = self.share_login_handler()
        for _ in range(3):
            self.assertEqual(self.remote_login(handler, "wrong-key")[0], 401)
        self.assertEqual(self.remote_login(handler, "secret-key-123")[0], 302)
        self.assertNotIn("192.168.1.50", app._login_failures)
        for _ in range(10):
            self.assertEqual(self.remote_login(handler, "wrong-key")[0], 401)
        self.assertEqual(self.remote_login(handler, "wrong-key")[0], 429)

    def test_share_login_successes_never_count_toward_limit(self):
        app, handler = self.share_login_handler()
        for _ in range(12):
            self.assertEqual(self.remote_login(handler, "secret-key-123")[0], 302)
        self.assertEqual(app._login_failures, {})
        for _ in range(10):
            self.assertEqual(self.remote_login(handler, "wrong-key")[0], 401)
        self.assertEqual(self.remote_login(handler, "wrong-key")[0], 429)

    def test_share_login_prunes_expired_failures_for_all_ips(self):
        app, handler = self.share_login_handler()
        app._login_failures.update({
            "192.168.1.50": [1999.0] * 10,
            "192.168.1.51": [1399.0, 1400.0],
            "192.168.1.52": [1399.0, 1400.1],
        })
        with patch.object(ds.time, "monotonic", return_value=2000.0):
            self.assertEqual(self.remote_login(handler, "secret-key-123")[0], 429)
        self.assertNotIn("192.168.1.51", app._login_failures)
        self.assertEqual(app._login_failures["192.168.1.52"], [1400.1])
        with patch.object(ds.time, "monotonic", return_value=2600.0):
            self.assertEqual(self.remote_login(handler, "secret-key-123")[0], 302)
            self.assertTrue(app._allow_login_attempt("192.168.1.53"))
        self.assertEqual(app._login_failures, {})

    def test_job_history_survives_restart(self):
        job = self.app.submit({"kind": "db_backup", "db": self.dbpath.name, "params": {}})
        deadline = time.time() + 15
        while time.time() < deadline:
            current = self.app.job(job["id"])
            if current["status"] in ds.TERMINAL:
                break
            time.sleep(0.05)
        self.assertEqual(current["status"], "succeeded", current)
        self.assertIn("Đã tạo bản sao SQLite", "\n".join(current["logs"]))
        store = ds.JobStore(self.root / "data" / "dashboard.sqlite3")
        try:
            self.assertEqual(store.logs(job["id"])[-1], current["logs"][-1])
            self.assertTrue(any(row["id"] == job["id"] for row in store.recent(50)))
        finally:
            store.close()
        self.app.close()
        restarted = ds.DashboardApp(self.dbpath)
        self.addCleanup(restarted.close)
        self.assertTrue(any(row["id"] == job["id"] for row in restarted.jobs()),
                        "history is reloaded from SQLite after a restart")
        restored = restarted.job(job["id"])
        self.assertEqual(restored["kind"], "db_backup")
        self.assertEqual(restored["status"], "succeeded")
        self.assertTrue(restored["logs"], "logs are restored from SQLite")

    def test_job_store_orders_and_caps_logs(self):
        store = ds.JobStore(self.root / "data" / "jobs.sqlite3")
        try:
            job = {"id": "j1", "kind": "collect", "status": "queued", "created_at": ds._now(),
                   "started_at": None, "ended_at": None, "exit_code": None, "params": {"channels": "x"}}
            store.record(job)
            for index in range(5):
                store.append("j1", f"dòng {index}")
            self.assertEqual(store.logs("j1", 3), ["dòng 2", "dòng 3", "dòng 4"])
            recent = store.recent(10)
            self.assertEqual(recent[0]["id"], "j1")
            self.assertEqual(recent[0]["params"], {"channels": "x"})
            second = dict(job, id="j2", created_at=ds._now())
            store.record(second)
            store.prune(1)
            self.assertEqual([row["id"] for row in store.recent(10)], ["j2"])
        finally:
            store.close()

    def test_profile_lookup_accepts_numeric_id_only_for_api_backend(self):
        (self.root / "sessions" / "tg_session_test.session").write_bytes(b"not read")
        (self.root / ".venv-api" / "bin").mkdir(parents=True)
        (self.root / ".venv-api" / "bin" / "python").write_text("fake")
        argv, params, _ = self.app.build_job("lookup", None,
            {"username": "123456789, @durov", "backend": "api", "session": "tg_session_test"}, "fixture")
        self.assertIn("123456789", argv)
        self.assertIn("durov", argv)
        self.assertIn("--api", argv)
        self.assertEqual(params["username"], "123456789, @durov")
        self.assertNotIn("--sensitive-profile", argv)
        with self.assertRaises(ds.DashboardError):
            self.app.build_job("lookup", None,
                {"username": "durov", "backend": "api", "sensitive_profile": True}, "fixture")
        with self.assertRaises(ds.DashboardError) as rejected:
            self.app.build_job("lookup", None, {"username": "-1001234567890", "backend": "web"}, "fixture")
        self.assertIn("Telegram API", str(rejected.exception))
        # Usernames keep working on the web backend.
        argv, _, _ = self.app.build_job("lookup", None, {"username": "durov", "backend": "web"}, "fixture")
        self.assertNotIn("--api", argv)
        self.assertNotIn("--sensitive-profile", argv)

    def test_telegram_api_settings_write_private_file_and_redact(self):
        path = self.root / "json_folder" / "tg_api.json"
        path.write_text('{"bot_token": "keep-me"}', encoding="utf-8")
        digest = "ab" * 16
        result = self.app.settings({"api_id": 123456, "api_hash": digest.upper()})
        self.assertEqual(result["config"]["api_id"], 123456)
        self.assertTrue(result["config"]["api_configured"])
        saved = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(saved, {"bot_token": "keep-me", "api_id": 123456, "api_hash": digest})
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertNotIn(digest, json.dumps(result))
        self.assertIn(digest, self.app._redactions)
        for bad in ({"api_id": 1}, {"api_hash": digest}, {"api_id": 0, "api_hash": digest},
                    {"api_id": 5, "api_hash": "zz"}, {"api_id": "x", "api_hash": digest},
                    {"api_id": 5, "api_hash": digest, "jev_key": "extra"}):
            with self.assertRaises(ds.DashboardError):
                self.app.settings(bad)
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["api_id"], 123456)
        with patch.dict(os.environ, {"TG_API_ID": "999", "TG_API_HASH": "cd" * 16}):
            self.assertEqual(self.app.config()["api_id"], 999)

    def test_collect_job_always_uses_jev_with_full_budget(self):
        self.app.settings({"jev_key": "k" * 20})
        (self.root / "sessions" / "tg_session.session").write_bytes(b"not read")
        (self.root / ".venv-api" / "bin").mkdir(parents=True)
        (self.root / ".venv-api" / "bin" / "python").write_text("fake")
        argv, _, _ = self.app.build_job("collect", None,
            {"channels": "one", "backend": "api", "limit": 50, "session": "tg_session",
             "jev": True, "jev_limit": 1000}, "id")
        self.assertIn("--jev", argv)
        self.assertIn("1000", argv)
        with self.assertRaises(ds.DashboardError):
            self.app.build_job("collect", None,
                {"channels": "one", "backend": "api", "limit": 50, "session": "tg_session",
                 "jev": True, "jev_limit": 1001}, "id")

    def test_message_media_uses_cached_preview_and_rejects_text_only(self):
        import hashlib
        url = "https://t.me/example/42"
        with Database(self.root / "data" / "media.sqlite3") as db:
            db.save_payload({"posts": [{"channel": "example", "message_id": "42", "text": "ảnh",
                                        "url": url, "has_media": True, "media_types": ["photo"]},
                                       {"channel": "example", "message_id": "43", "text": "chữ thôi",
                                        "url": "https://t.me/example/43"}]}, tool="web", source="demo")
        preview = ds.preview_dir() / (hashlib.sha256(url.encode()).hexdigest()[:32] + ".jpg")
        preview.parent.mkdir(parents=True, exist_ok=True)
        preview.write_bytes(b"\xff\xd8\xff\xdb")
        with self.app.read_db("media.sqlite3") as conn:
            photo = conn.execute("SELECT id FROM messages WHERE message_id='42'").fetchone()[0]
            text_only = conn.execute("SELECT id FROM messages WHERE message_id='43'").fetchone()[0]
            result = self.app.message_media(conn, photo)
            self.assertEqual(result["kind"], "photo")
            self.assertTrue(result["cached"])
            self.assertTrue(result["url"].startswith("/api/media?path=previews%2F"))
            self.assertIn("has_photo", dict(conn.execute(self.app._message_select(conn) + " WHERE m.id=?", (photo,)).fetchone()))
            with self.assertRaises(ds.DashboardError) as missing:
                self.app.message_media(conn, text_only)
            self.assertEqual(missing.exception.code, "no_media")

    def multipart_fixture(self, kinds=("photo", "video"), url="https://t.me/publicone/44"):
        with Database(self.dbpath) as db:
            db.save_payload({"posts": [{"channel": "publicone", "message_id": 44,
                "text": "Original caption, not extracted evidence", "media_types": list(kinds), "url": url}]})
            return db.conn.execute("SELECT id FROM messages WHERE message_id='44'").fetchone()[0]

    def video_interpreter_fixture(self):
        candidate = self.root / ".venv-video" / "bin" / "python"
        candidate.parent.mkdir(parents=True, exist_ok=True)
        candidate.write_text("fixture, never executed", encoding="utf-8")
        return candidate

    def test_message_extract_builds_independent_offline_argv(self):
        mid = self.multipart_fixture()
        interpreter = self.video_interpreter_fixture()
        with patch.dict(os.environ, {}, clear=True), patch.object(ds.urllib.request, "urlopen") as network, \
                patch.object(ds.subprocess, "Popen") as process, patch.object(self.app, "message_media") as prepare:
            self.app.settings({"vision_provider": "openai", "vision_model": "fixture-vl",
                "vision_url": "http://127.0.0.1:11434/v1/chat/completions"})
            image, image_params, _ = self.app.build_job("message_extract", None,
                {"message_id": mid, "part_type": "image"}, "fixture")
            video, video_params, _ = self.app.build_job("message_extract", None,
                {"message_id": mid, "part_type": "video"}, "fixture")
            network.assert_not_called()
            process.assert_not_called()
            prepare.assert_not_called()
        self.assertEqual(image[0], sys.executable)
        self.assertEqual(video[0], str(interpreter))
        self.assertEqual(image[2], "image")
        self.assertEqual(video[2], "video")
        self.assertEqual(image[image.index("--db") + 1], str(self.dbpath))
        for argv in (image, video):
            self.assertEqual(argv[argv.index("--message-id") + 1], str(mid))
            self.assertNotIn("--allow-model-download", argv)
        image_path, video_path = (Path(argv[argv.index("analyze") + 1]) for argv in (image, video))
        self.assertEqual(image_path.suffix, ".jpg")
        self.assertEqual(video_path.suffix, ".mp4")
        self.assertNotEqual(image_path, video_path)
        self.assertFalse(image_path.exists())
        self.assertFalse(video_path.exists())
        self.assertEqual(image[image.index("--ocr-language") + 1], "vie+eng")
        self.assertEqual(image[image.index("--timeout") + 1], "30")
        self.assertFalse(any(flag.startswith("--vision") for flag in image))
        self.assertIn("--skip-transcript", video)
        self.assertNotIn("--skip-vision", video)
        self.assertNotIn("--ocr", video)
        for flag, value in (("--interval", "5"), ("--max-frames", "12"), ("--max-duration", "600"),
                            ("--vision-model", "fixture-vl")):
            self.assertEqual(video[video.index(flag) + 1], value)
        self.assertEqual(image_params, {"message_id": mid, "part_type": "image", "allow_remote": False, "ocr_language": "vie+eng"})
        self.assertEqual(video_params["part_type"], "video")

    def test_message_extract_rejects_invalid_ids_types_and_extra_inputs(self):
        mid = self.multipart_fixture(("photo",))
        bad_params = ({}, {"message_id": mid}, {"message_id": 0, "part_type": "image"},
            {"message_id": True, "part_type": "image"}, {"message_id": str(mid), "part_type": "image"},
            {"message_id": mid, "part_type": "photo"}, {"message_id": mid, "part_type": "text"},
            {"message_id": mid, "part_type": ["image"]},
            {"message_id": mid, "part_type": "image", "allow_remote": "yes"},
            {"message_id": mid, "part_type": "image", "path": "/tmp/arbitrary.jpg"},
            {"message_id": mid, "part_type": "image", "url": "https://example.com"},
            {"message_id": mid, "part_type": "image", "ocr_language": "bad;lang"})
        for params in bad_params:
            with self.subTest(params=params), self.assertRaises(ds.DashboardError):
                self.app.build_job("message_extract", None, params, "fixture")
        for requested, part, code in ((9999, "image", "not_found"), (1, "image", "no_media"), (mid, "video", "no_media")):
            with self.subTest(requested=requested, part=part), self.assertRaises(ds.DashboardError) as error:
                self.app.build_job("message_extract", None, {"message_id": requested, "part_type": part}, "fixture")
            self.assertEqual(error.exception.code, code)

    def test_message_extract_video_requires_vision_consent_and_dependencies(self):
        mid = self.multipart_fixture()
        params = {"message_id": mid, "part_type": "video"}
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(ds.DashboardError) as missing:
                self.app.build_job("message_extract", None, params, "fixture")
            self.assertEqual(missing.exception.code, "configuration")
            self.app.settings({"vision_provider": "gemini", "vision_model": "fixture-vision", "vision_key": "fixture-private-key"})
            with self.assertRaises(ds.DashboardError) as consent:
                self.app.build_job("message_extract", None, params, "fixture")
            self.assertEqual(consent.exception.code, "consent_required")
            with self.assertRaises(ds.DashboardError) as dependency:
                self.app.build_job("message_extract", None, {**params, "allow_remote": True}, "fixture")
            self.assertEqual(dependency.exception.code, "dependency")
            self.video_interpreter_fixture()
            argv, safe, _ = self.app.build_job("message_extract", None, {**params, "allow_remote": True}, "fixture")
            self.assertIn("--allow-remote", argv)
            self.assertNotIn("fixture-private-key", " ".join(argv) + json.dumps(safe))
            image, _, _ = self.app.build_job("message_extract", None, {"message_id": mid, "part_type": "image"}, "fixture")
            self.assertFalse(any(flag.startswith("--vision") for flag in image))

    def test_message_extract_explicit_configs_build_offline_analysis_argv(self):
        mid = self.multipart_fixture()
        interpreter = self.video_interpreter_fixture()
        with patch.dict(os.environ, {}, clear=True), patch.object(ds.urllib.request, "urlopen") as network, \
                patch.object(ds.subprocess, "Popen") as process, patch.object(self.app, "message_media") as prepare:
            self.app.settings({"vision_provider": "openai", "vision_model": "fixture-vl",
                "vision_url": "http://127.0.0.1:11434/v1/chat/completions"})
            for vision in (False, True):
                with self.subTest(kind="image", vision=vision):
                    submitted = {"message_id": mid, "part_type": "image", "vision": vision, "ocr_language": "eng"}
                    argv, safe, _ = self.app.build_job("message_extract", None, submitted, "fixture")
                    self.assertEqual(argv[0], sys.executable)
                    self.assertEqual(argv[argv.index("--message-id") + 1], str(mid))
                    self.assertEqual(argv[argv.index("--ocr-language") + 1], "eng")
                    self.assertEqual(argv[argv.index("--timeout") + 1], "30")
                    self.assertEqual("--vision" in argv, vision)
                    self.assertNotIn("--skip-ocr", argv)
                    self.assertEqual(safe["vision"], vision)
                    self.assertNotIn("allow_remote", submitted)
                for ocr in (False, True):
                    with self.subTest(kind="video", vision=vision, ocr=ocr):
                        submitted = {"message_id": mid, "part_type": "video", "vision": vision,
                            "language": "en", "model": "base", "interval": 2.5, "ocr": ocr, "ocr_language": "vie"}
                        argv, safe, _ = self.app.build_job("message_extract", None, submitted, "fixture")
                        self.assertEqual(argv[0], str(interpreter))
                        for flag, value in (("--message-id", str(mid)), ("--whisper-model", "base"),
                                            ("--language", "en"), ("--interval", "2.5"),
                                            ("--max-frames", "12"), ("--max-duration", "600")):
                            self.assertEqual(argv[argv.index(flag) + 1], value)
                        self.assertEqual("--skip-vision" in argv, not vision)
                        self.assertEqual("--vision-model" in argv, vision)
                        self.assertEqual("--ocr" in argv, ocr)
                        self.assertEqual("--ocr-language" in argv, ocr)
                        if ocr:
                            self.assertEqual(argv[argv.index("--ocr-language") + 1], "vie")
                        self.assertNotIn("--vision", argv)
                        self.assertNotIn("--skip-transcript", argv)
                        self.assertNotIn("--allow-model-download", argv)
                        self.assertNotIn("--allow-remote", argv)
                        self.assertEqual(safe, {**submitted, "allow_remote": False})
                        self.assertFalse(Path(argv[argv.index("analyze") + 1]).exists())
            network.assert_not_called()
            process.assert_not_called()
            prepare.assert_not_called()

    def test_message_extract_explicit_video_defaults_and_supported_ranges(self):
        mid = self.multipart_fixture()
        self.video_interpreter_fixture()
        with patch.dict(os.environ, {}, clear=True):
            argv, safe, _ = self.app.build_job("message_extract", None,
                {"message_id": mid, "part_type": "video", "vision": False}, "fixture")
            self.assertEqual(safe, {"message_id": mid, "part_type": "video", "vision": False,
                "allow_remote": False, "ocr_language": "vie+eng", "language": "vi", "model": "tiny",
                "interval": 5.0, "ocr": True})
            self.assertEqual(argv[argv.index("--interval") + 1], "5")
            self.assertIn("--skip-vision", argv)
            self.assertIn("--ocr", argv)
            self.assertNotIn("--skip-transcript", argv)
            for language, model, interval in (("vi", "tiny", 0.5), ("en", "base", 60), ("auto", "tiny", "1.5")):
                with self.subTest(language=language, model=model, interval=interval):
                    argv, safe, _ = self.app.build_job("message_extract", None,
                        {"message_id": mid, "part_type": "video", "vision": False, "language": language,
                         "model": model, "interval": interval}, "fixture")
                    self.assertEqual(argv[argv.index("--language") + 1], language)
                    self.assertEqual(argv[argv.index("--whisper-model") + 1], model)
                    self.assertEqual(safe["interval"], float(interval))

    def test_message_extract_explicit_configs_reject_invalid_values(self):
        mid = self.multipart_fixture()
        self.video_interpreter_fixture()
        invalid = {
            "vision": (None, "false", 0, 1, []), "allow_remote": (None, "yes", 1),
            "language": (None, "eng", "--help", ["vi"]), "model": (None, "small", "--help", ["tiny"]),
            "interval": (None, True, False, [], {}, "bad", 0, 0.49, 60.01, float("nan"), float("inf"), -float("inf")),
            "ocr": (None, "false", 0, 1, []), "ocr_language": (None, "auto", "--help", ["eng"]),
        }
        with patch.dict(os.environ, {}, clear=True), patch.object(ds.urllib.request, "urlopen") as network, \
                patch.object(ds.subprocess, "Popen") as process, patch.object(self.app, "message_media") as prepare:
            for field, values in invalid.items():
                for value in values:
                    with self.subTest(field=field, value=value), self.assertRaises(ds.DashboardError):
                        self.app.build_job("message_extract", None,
                            {"message_id": mid, "part_type": "video", "vision": False, field: value}, "fixture")
            for vision in (None, "false", 0, []):
                with self.subTest(image_vision=vision), self.assertRaises(ds.DashboardError):
                    self.app.build_job("message_extract", None,
                        {"message_id": mid, "part_type": "image", "vision": vision}, "fixture")
            for field in ("path", "url", "allow_model_download", "skip_transcript", "max_frames", "max_duration"):
                with self.subTest(field=field), self.assertRaises(ds.DashboardError):
                    self.app.build_job("message_extract", None,
                        {"message_id": mid, "part_type": "video", "vision": False, field: True}, "fixture")
            network.assert_not_called()
            process.assert_not_called()
            prepare.assert_not_called()

    def test_message_extract_explicit_vision_requires_configuration_and_video_interpreter(self):
        mid = self.multipart_fixture()
        with patch.dict(os.environ, {}, clear=True):
            for kind in ("image", "video"):
                with self.subTest(kind=kind), self.assertRaises(ds.DashboardError) as missing:
                    self.app.build_job("message_extract", None,
                        {"message_id": mid, "part_type": kind, "vision": True}, "fixture")
                self.assertEqual(missing.exception.code, "configuration")
            # OCR-only images need neither vision configuration nor the video interpreter.
            image, _, _ = self.app.build_job("message_extract", None,
                {"message_id": mid, "part_type": "image", "vision": False}, "fixture")
            self.assertNotIn("--vision", image)
            with self.assertRaises(ds.DashboardError) as dependency:
                self.app.build_job("message_extract", None,
                    {"message_id": mid, "part_type": "video", "vision": False}, "fixture")
            self.assertEqual(dependency.exception.code, "dependency")
            self.video_interpreter_fixture()
            video, _, _ = self.app.build_job("message_extract", None,
                {"message_id": mid, "part_type": "video", "vision": False}, "fixture")
            self.assertIn("--skip-vision", video)
            self.assertNotIn("--skip-transcript", video)

    def test_message_extract_explicit_remote_vision_requires_server_consent(self):
        mid = self.multipart_fixture()
        self.video_interpreter_fixture()
        with patch.dict(os.environ, {}, clear=True), patch.object(ds.urllib.request, "urlopen") as network:
            for provider in ("gemini", "openai"):
                settings = {"vision_provider": provider, "vision_model": "remote-fixture", "vision_key": "private-fixture-key"}
                if provider == "openai":
                    settings["vision_url"] = "https://vision.example/v1/chat/completions"
                self.app.settings(settings)
                for kind in ("image", "video"):
                    params = {"message_id": mid, "part_type": kind, "vision": True}
                    for consent in ({}, {"allow_remote": False}):
                        with self.subTest(provider=provider, kind=kind, consent=consent), \
                                self.assertRaises(ds.DashboardError) as denied:
                            self.app.build_job("message_extract", None, {**params, **consent}, "fixture")
                        self.assertEqual(denied.exception.code, "consent_required")
                    argv, safe, _ = self.app.build_job("message_extract", None, {**params, "allow_remote": True}, "fixture")
                    self.assertEqual(argv.count("--allow-remote"), 1)
                    self.assertEqual(argv[argv.index("--vision-provider") + 1], provider)
                    self.assertNotIn("private-fixture-key", " ".join(argv) + json.dumps(safe))
                    if kind == "video":
                        self.assertNotIn("--skip-transcript", argv)
                    argv, _, _ = self.app.build_job("message_extract", None, {**params, "vision": False}, "fixture")
                    self.assertNotIn("--allow-remote", argv)
                    self.assertNotIn("--vision-provider", argv)
            network.assert_not_called()

    def test_message_extract_explicit_configs_parse_with_actual_cli(self):
        from telegram_demo.cli import image as image_cli, video as video_cli
        mid = self.multipart_fixture()
        self.video_interpreter_fixture()
        with patch.dict(os.environ, {}, clear=True):
            self.app.settings({"vision_provider": "openai", "vision_model": "fixture-vl",
                "vision_url": "http://127.0.0.1:11434/v1/chat/completions"})
            for kind, cli in (("image", image_cli), ("video", video_cli)):
                for vision in (False, True):
                    for ocr in ((False, True) if kind == "video" else (True,)):
                        params = {"message_id": mid, "part_type": kind, "vision": vision, "ocr_language": "eng"}
                        if kind == "video":
                            params.update(language="auto", model="base", interval=0.5, ocr=ocr)
                        argv, _, _ = self.app.build_job("message_extract", None, params, "fixture")
                        def dispatch(store, args):
                            self.assertEqual(args.message_id, mid)
                            self.assertEqual(args.db, str(self.dbpath))
                            self.assertFalse(args.allow_remote)
                            if kind == "video":
                                self.assertFalse(args.skip_transcript)
                                self.assertEqual(args.skip_vision, not vision)
                                self.assertEqual(args.ocr, ocr)
                                self.assertEqual((args.whisper_model, args.language, args.interval), ("base", "auto", 0.5))
                                self.assertEqual((args.max_frames, args.max_duration), (12, 600))
                                self.assertFalse(args.allow_model_download)
                            else:
                                self.assertEqual(args.vision, vision)
                                self.assertFalse(args.skip_ocr)
                                self.assertEqual(args.timeout, 30)
                            if kind == "image" or ocr:
                                self.assertEqual(args.ocr_language, "eng")
                            if vision:
                                self.assertEqual(args.vision_model, "fixture-vl")
                            return 0
                        with self.subTest(kind=kind, vision=vision, ocr=ocr), \
                                patch.object(cli, "analyze", side_effect=dispatch) as analyze:
                            self.assertEqual(cli.main(argv[3:]), 0)
                            analyze.assert_called_once()

    def test_message_media_selects_explicit_parts_and_preserves_photo_default(self):
        mid = self.multipart_fixture()
        page = "https://t.me/publicone/44"
        previews = self.root / "media" / "previews"
        previews.mkdir()
        for suffix in (".jpg", ".mp4"):
            (previews / ds._preview_name(page, suffix)).write_bytes(b"fixture")
        with self.app.read_db() as conn, patch.object(ds.urllib.request, "urlopen") as network:
            image = self.app.message_media(conn, mid, kind="image")
            video = self.app.message_media(conn, mid, kind="video")
            self.assertEqual(image["kind"], "image")
            self.assertEqual(video["kind"], "video")
            self.assertNotEqual(image["url"], video["url"])
            self.assertEqual(self.app.message_media(conn, mid)["kind"], "video")
            network.assert_not_called()
        mid = self.multipart_fixture(("image",))
        with self.app.read_db() as conn:
            self.assertEqual(self.app.message_media(conn, mid)["kind"], "photo")

    def test_http_message_media_optional_kind_and_query_validation(self):
        mid = self.multipart_fixture()
        previews = self.root / "media" / "previews"
        previews.mkdir()
        for suffix in (".jpg", ".mp4"):
            (previews / ds._preview_name("https://t.me/publicone/44", suffix)).write_bytes(b"fixture")
        server = self.start_server()
        with patch.object(ds.urllib.request, "urlopen") as network, patch.object(ds.subprocess, "Popen") as process:
            for kind in ("image", "video"):
                status, _, raw = self.request(server, "GET", f"/api/message-media?id={mid}&kind={kind}")
                self.assertEqual(status, 200, raw)
                self.assertEqual(json.loads(raw)["kind"], kind)
            for query in (f"id={mid}&kind=photo", f"id={mid}&kind=image&kind=video",
                          f"id={mid}&path=arbitrary", "id=abc", "id=0", "kind=image"):
                self.assertEqual(self.request(server, "GET", "/api/message-media?" + query)[0], 400)
            status, _, raw = self.request(server, "GET", "/api/messages")
            self.assertEqual(status, 200, raw)
            self.assertTrue(all("parts" in row for row in json.loads(raw)["items"]))
            network.assert_not_called()
            process.assert_not_called()

    def test_message_media_refuses_private_urls_and_symlinked_cache(self):
        for url in ("https://t.me/c/123/44", "https://example.com/photo.jpg", "https://t.me/publicone", "https://t.me/+private/44"):
            mid = self.multipart_fixture(url=url)
            with self.subTest(url=url), self.app.read_db() as conn, patch.object(ds.urllib.request, "urlopen") as network:
                with self.assertRaises(ds.DashboardError) as error:
                    self.app.message_media(conn, mid, kind="image")
                self.assertEqual(error.exception.code, "media_unavailable")
                network.assert_not_called()
        mid = self.multipart_fixture()
        previews = self.root / "media" / "previews"
        previews.mkdir()
        outside = self.root / "outside.jpg"
        outside.write_bytes(b"do not overwrite")
        (previews / ds._preview_name("https://t.me/publicone/44", ".jpg")).symlink_to(outside)
        with self.app.read_db() as conn, patch.object(ds.urllib.request, "urlopen") as network:
            with self.assertRaises(ds.DashboardError):
                self.app.message_media(conn, mid, kind="image")
            network.assert_not_called()
        self.assertEqual(outside.read_bytes(), b"do not overwrite")

    def test_message_extract_worker_prepares_selected_attachment_and_cancel_stops_launch(self):
        mid = self.multipart_fixture()
        prepared = self.root / "media" / "prepared.jpg"
        prepared.write_bytes(b"fixture")
        calls = []
        def prepare(conn, message_id, *, kind):
            calls.append((message_id, kind, conn.execute("PRAGMA query_only").fetchone()[0]))
            with self.assertRaises(sqlite3.OperationalError):
                conn.execute("DELETE FROM messages")
            active = next(job for job in self.app._jobs.values() if job["status"] == "running")
            self.app.cancel(active["id"])
            return {"kind": kind, "url": "/api/media?path=prepared.jpg", "cached": True}
        with patch.object(self.app, "message_media", side_effect=prepare), patch.object(ds.subprocess, "Popen") as popen:
            job = self.app.submit({"kind": "message_extract", "params": {"message_id": mid, "part_type": "image"}})
            self.app._queues["short"].join()
            popen.assert_not_called()
        self.assertEqual(calls, [(mid, "image", 1)])
        self.assertEqual(self.app.job(job["id"])["status"], "cancelled")
        self.assertEqual(self.app.job(job["id"])["params"]["message_id"], mid)

    def test_message_extract_worker_launches_linked_image_and_video_after_preparation(self):
        class FakeProcess:
            pid = 999999999
            def __init__(self):
                self.stdout = io.BufferedReader(io.BytesIO(b"prepared fixture\n"))
                self.returncode = None
            def wait(self, timeout=None):
                self.returncode = 0
                return 0
            def poll(self):
                return self.returncode
        mid = self.multipart_fixture()
        self.video_interpreter_fixture()
        self.app.settings({"vision_provider": "openai", "vision_model": "fixture-vl",
            "vision_url": "http://127.0.0.1:11434/v1/chat/completions"})
        prepared = []
        def prepare(conn, message_id, *, kind):
            self.assertEqual(message_id, mid)
            prepared.append(kind)
            file = self.root / "media" / ("prepared.jpg" if kind == "image" else "prepared.mp4")
            file.write_bytes(b"fixture")
            return {"kind": kind, "url": "/api/media?path=" + file.name, "cached": True}
        with patch.object(self.app, "message_media", side_effect=prepare), \
                patch.object(ds.subprocess, "Popen", side_effect=lambda *args, **kwargs: FakeProcess()) as popen:
            for kind in ("image", "video"):
                job = self.app.submit({"kind": "message_extract", "params": {"message_id": mid, "part_type": kind}})
                self.app._queues["short"].join()
                self.assertEqual(self.app.job(job["id"])["status"], "succeeded")
                launched = popen.call_args.args[0]
                self.assertEqual(launched[launched.index("--message-id") + 1], str(mid))
                self.assertIn("prepared.", launched[launched.index("analyze") + 1])
        self.assertEqual(prepared, ["image", "video"])

    def test_message_extract_worker_reports_unavailable_attachment_without_launch(self):
        mid = self.multipart_fixture()
        with patch.object(self.app, "message_media", side_effect=ds.DashboardError(
                "Không thấy ảnh/video công khai trong bài viết.", "media_unavailable", 404)), \
                patch.object(ds.subprocess, "Popen") as popen:
            job = self.app.submit({"kind": "message_extract", "params": {"message_id": mid, "part_type": "image"}})
            self.app._queues["short"].join()
            popen.assert_not_called()
        result = self.app.job(job["id"])
        self.assertEqual(result["status"], "failed")
        self.assertIn("media_unavailable", json.dumps(result["logs"]))

    def test_message_media_downloads_photo_element_not_video_poster(self):
        mid = self.multipart_fixture()
        poster = "https://cdn1.telesco.pe/file/poster.jpg"
        image = "https://cdn1.telesco.pe/file/actual-image.jpg"
        embed = (f'<video poster="{poster}" src="https://cdn1.telesco.pe/video.mp4"></video>'
                 f'<a class="tgme_widget_message_photo_wrap blured" style="background-image:url(\'{image}\')"></a>')
        def download(source, target):
            self.assertEqual(source, image)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"fixture")
        with self.app.read_db() as conn, patch.object(self.app, "_fetch_text", return_value=embed), \
                patch.object(self.app, "_download_preview", side_effect=download) as fetch:
            result = self.app.message_media(conn, mid, kind="image")
            self.assertEqual(result["kind"], "image")
            fetch.assert_called_once()
        # An image declaration alone must not turn the video poster into OCR evidence.
        cache = self.root / "media" / "previews" / ds._preview_name("https://t.me/publicone/44", ".jpg")
        cache.unlink()
        with self.app.read_db() as conn, patch.object(self.app, "_fetch_text", return_value=f'<video poster="{poster}"></video>'), \
                patch.object(self.app, "_download_preview") as fetch:
            with self.assertRaises(ds.DashboardError) as error:
                self.app.message_media(conn, mid, kind="image")
            self.assertEqual(error.exception.code, "media_unavailable")
            fetch.assert_not_called()

    def test_message_extract_argv_parses_with_actual_image_and_video_cli(self):
        from telegram_demo.cli import image as image_cli, video as video_cli
        mid = self.multipart_fixture()
        self.video_interpreter_fixture()
        self.app.settings({"vision_provider": "openai", "vision_model": "fixture-vl",
            "vision_url": "http://127.0.0.1:11434/v1/chat/completions"})
        for kind, cli in (("image", image_cli), ("video", video_cli)):
            argv, _, _ = self.app.build_job("message_extract", None, {"message_id": mid, "part_type": kind}, "fixture")
            def dispatch(store, args):
                self.assertEqual(args.message_id, mid)
                self.assertEqual(args.db, str(self.dbpath))
                if kind == "video":
                    self.assertTrue(args.skip_transcript)
                    self.assertFalse(args.skip_vision)
                    self.assertFalse(args.ocr)
                    self.assertEqual(args.vision_model, "fixture-vl")
                else:
                    self.assertFalse(args.vision)
                return 0
            with self.subTest(kind=kind), patch.object(cli, "analyze", side_effect=dispatch) as analyze:
                self.assertEqual(cli.main(argv[3:]), 0)
                analyze.assert_called_once()

    def test_message_extract_deduplicates_active_same_part_but_not_other_part(self):
        mid = self.multipart_fixture()
        self.video_interpreter_fixture()
        self.app.settings({"vision_provider": "openai", "vision_model": "fixture-vl",
            "vision_url": "http://127.0.0.1:11434/v1/chat/completions"})
        with patch.object(threading.Thread, "start"):
            first = self.app.submit({"kind": "message_extract", "params": {"message_id": mid, "part_type": "image"}})
            with self.assertRaises(ds.DashboardError) as duplicate:
                self.app.submit({"kind": "message_extract", "params": {"message_id": mid, "part_type": "image"}})
            self.assertEqual(duplicate.exception.code, "job_active")
            other = self.app.submit({"kind": "message_extract", "params": {"message_id": mid, "part_type": "video"}})
            self.assertNotEqual(first["id"], other["id"])
        # This test intentionally never started a queue worker.
        self.app._workers["short"].clear()

    def test_message_parts_project_linked_results_in_list_detail_and_overview(self):
        mid = self.multipart_fixture()
        with Database(self.dbpath) as db:
            from telegram_demo.image_schema import IMAGE_SCHEMA
            from telegram_demo.video_schema import VIDEO_SCHEMA
            db.conn.executescript(IMAGE_SCHEMA + VIDEO_SCHEMA)
            common = ("2026-01-01", "fixture", mid, "/private/never-expose", "f" * 64, "ready", "/private/artifact", "{}", "{}")
            db.conn.execute("INSERT INTO image_analyses (created_at,pipeline_version,message_row_id,source_path,image_sha256,status,artifact_dir,options_json,media_json,ocr_json,vision_json,evidence_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (*common, json.dumps({"status": "success", "text": "OCR extracted image"}), "{}", "{}"))
            db.conn.execute("INSERT INTO video_analyses (created_at,pipeline_version,message_row_id,source_path,video_sha256,status,artifact_dir,options_json,media_json,transcript_json,vision_json,evidence_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (*common, json.dumps({"status": "success", "text": "not semantic evidence"}), json.dumps({"status": "success", "frames": [{"timestamp": 1.5, "description": "Semantic video scene"}]}), "{}"))
            db.conn.commit()
        with self.app.read_db() as conn, patch.object(self.app, "message_media") as download:
            listed = self.app.messages(conn, ids=str(mid))["items"][0]
            detail = self.app.message_detail(conn, mid)["message"]
            recent = next(row for row in self.app.overview(conn)["recent_messages"] if row["id"] == mid)
            download.assert_not_called()
        for row in (listed, detail, recent):
            parts = {part["kind"]: part for part in row["parts"]}
            self.assertEqual(parts["text"]["content"], "Original caption, not extracted evidence")
            self.assertEqual(parts["image"]["content"], "OCR extracted image")
            self.assertIn("Semantic video scene", parts["video"]["content"])
            self.assertNotIn("not semantic evidence", parts["video"]["content"])
            self.assertNotIn("/private/", json.dumps(row))

    def test_search_candidates_become_sources_only_after_collection(self):
        with Database(self.dbpath) as db:
            search_run = db.save_payload({"backend": "api", "keywords": ["fulbright"], "usernames": [
                {"username": "chosen", "title": "Selected channel", "kind": "channel"},
                {"username": "notchosen", "title": "Search result only", "kind": "group"},
            ]}, tool="search")
            db.save_payload({"profiles": [{"username": "lookuponly", "common_groups": [
                {"username": "relatedonly", "id": 88, "kind": "group"}]}]}, tool="lookup")
            chosen_id = db.conn.execute("SELECT id FROM entities WHERE username='chosen'").fetchone()[0]
        with self.app.read_db() as conn:
            self.assertEqual({source["username"] for source in self.app.sources(conn)}, {"publicone", "sample"})
            overview = self.app.overview(conn)
            self.assertEqual(overview["counts"]["entities"], 2, "search/profile metadata must not inflate collected source count")
            self.assertEqual(len(overview["sources"]), 2)
            self.assertEqual(self.app.search_results(conn, run_id=search_run)["total"], 2)
            self.assertGreater(conn.execute("SELECT COUNT(*) FROM entities").fetchone()[0], 2,
                               "keep discovery identities and history; do not delete their records")
        with Database(self.dbpath) as db:
            payload = {"backend": "api", "posts": [{"channel": "chosen", "message_id": 1, "text": "Collected"}]}
            db.save_payload(payload, tool="collect")
            db.save_payload(payload, tool="collect")  # a retry must not duplicate the source or message
        with self.app.read_db() as conn:
            sources = self.app.sources(conn)
            self.assertEqual({source["username"] for source in sources}, {"publicone", "sample", "chosen"})
            chosen = next(source for source in sources if source["username"] == "chosen")
            self.assertEqual((chosen["id"], chosen["message_count"]), (chosen_id, 1))
            self.assertEqual(self.app.overview(conn)["counts"]["entities"], 3)
            remaining = self.app.search_results(conn, run_id=search_run)
            self.assertEqual([row["username"] for row in remaining["items"]], ["notchosen"])
            self.assertEqual(remaining["total"], 1)
            self.assertEqual(self.app.search_results(conn, run_id=search_run, exclude_collected=False)["total"], 2)

    def test_collected_empty_sources_keep_their_collection_summary(self):
        with Database(self.dbpath) as db:
            search_run = db.save_payload({"usernames": [{"username": "emptyselected"}, {"username": "candidateonly"}]}, tool="search")
            db.save_payload({"posts": [], "groups": [{"channel": "emptyselected", "channel_title": "Collected, no posts"}]}, tool="collect")
        with self.app.read_db() as conn:
            sources = self.app.sources(conn)
            self.assertNotIn("candidateonly", {source["username"] for source in sources})
            empty = next(source for source in sources if source["username"] == "emptyselected")
            self.assertEqual(empty["message_count"], 0)
            overview = self.app.overview(conn)
            self.assertEqual(overview["counts"]["entities"], 3)
            self.assertEqual(next(source for source in overview["sources"] if source["id"] == empty["id"])["labels"], [])
            remaining = self.app.search_results(conn, run_id=search_run)
            self.assertEqual([row["username"] for row in remaining["items"]], ["candidateonly"])
            self.assertEqual(remaining["total"], 1)

    def test_search_results_lists_saved_sources(self):
        with Database(self.dbpath) as db:
            db.save_payload({"backend": "api", "keywords": ["đầu tư"], "usernames": [
                {"username": "chanone", "name": "Kênh Một", "kind": "channel", "keywords": ["đầu tư"],
                 "subscribers": 12345, "similar_to": ["otherchannel"]},
                {"username": "usertwo", "name": "Người Hai", "kind": "user", "keywords": ["đầu tư", "lãi"]}]},
                tool="test", source="test")
        with self.app.read_db(None) as conn:
            result = self.app.search_results(conn, 10)
        self.assertEqual(result["total"], 2)
        self.assertEqual({item["username"] for item in result["items"]}, {"chanone", "usertwo"})
        channel = next(item for item in result["items"] if item["username"] == "chanone")
        self.assertEqual(channel["kind"], "channel")
        self.assertEqual(channel["title"], "Kênh Một")
        self.assertEqual(channel["keywords"], ["đầu tư"])
        self.assertEqual(channel["subscribers"], 12345)
        self.assertEqual(channel["similar_to"], ["otherchannel"])
        user = next(item for item in result["items"] if item["username"] == "usertwo")
        self.assertIsNone(user["subscribers"])
        self.assertEqual(user["similar_to"], [])
        # Only the newest search run is shown, and collected sources are hidden.
        with Database(self.dbpath) as db:
            db.save_payload({"backend": "api", "usernames": [
                {"username": "chanone", "name": "Kênh Một", "kind": "channel"}]}, tool="test", source="test")
            db.save_payload({"backend": "api", "posts": [
                {"channel": "usertwo", "message_id": 1, "text": "đã thu thập"}]}, tool="test", source="test")
        with self.app.read_db(None) as conn:
            newest = self.app.search_results(conn, 10)
        self.assertEqual({item["username"] for item in newest["items"]}, {"chanone"})
        with self.app.read_db(None) as conn:
            older = self.app.search_results(conn, 10, run_id=result["run_id"], exclude_collected=False)
        self.assertEqual({item["username"] for item in older["items"]}, {"chanone", "usertwo"})
        with self.app.read_db(None) as conn:
            filtered = self.app.search_results(conn, 10, run_id=result["run_id"])
        self.assertEqual({item["username"] for item in filtered["items"]}, {"chanone"})

    def test_linked_groups_job_only_discovers_sources(self):
        (self.root / "sessions" / "tg_session_test.session").write_bytes(b"not read")
        (self.root / ".venv-api" / "bin").mkdir(parents=True)
        (self.root / ".venv-api" / "bin" / "python").write_text("fake")
        argv, params, _ = self.app.build_job("linked_groups", None,
            {"channels": "@chanone, -1001234567890", "session": "tg_session_test"}, "id")
        self.assertIn("api", argv[:3])
        self.assertIn("--linked-groups-only", argv)
        self.assertIn("--channel", argv)
        self.assertIn("chanone", argv)
        self.assertIn("-1001234567890", argv)
        self.assertIn("--session", argv)
        self.assertNotIn("--limit", argv)
        self.assertNotIn("--jev", argv)
        self.assertIn("tg_session_test", params["session"])

    def test_similar_channels_job_was_removed_from_dashboard(self):
        # Tìm kênh tương tự đã bỏ khỏi dashboard; CLI `api --similar-channels-only` vẫn còn.
        self.telegram_session("tg_session_test")
        with self.assertRaises(ds.DashboardError):
            self.app.build_job("similar_channels", None, {"channels": "chanone"}, "id")
        argv, _, _ = self.app.build_job("linked_groups", None, {"channels": "@chanone, -1001234567890"}, "id")
        self.assertIn("--linked-groups-only", argv)
        self.assertNotIn("--similar-channels-only", argv)
        self.assertEqual([argv[i + 1] for i, value in enumerate(argv) if value == "--channel"],
                         ["chanone", "-1001234567890"])

    def test_author_messages_job_builds_api_argv(self):
        self.telegram_session("tg_session_test")
        for name in ("@alice", "123456789"):
            with self.subTest(name=name):
                argv, params, db = self.app.build_job("author_messages", None,
                    {"author_user": name, "session": "tg_session_test"}, "id")
                self.assertEqual(argv, [str(self.root / ".venv-api" / "bin" / "python"),
                    str(self.root / "main.py"), "api", "--db", str(db), "--out",
                    str(self.root / "json_folder" / "dashboard_id.json"), "--no-photo", "--no-report",
                    "--author-messages-only", "--author-user", name.lstrip("@"),
                    "--author-limit", "100", "--session", "tg_session_test"])
                self.assertEqual(params["author_user"], name.lstrip("@"))
                self.assertEqual(params["author_limit"], 100)
                self.assertNotIn("--author-source", argv)
        argv, _, _ = self.app.build_job("author_messages", None,
            {"author_user": "alice", "author_limit": 500, "session": "tg_session_test"}, "id")
        self.assertEqual(argv[argv.index("--author-limit") + 1], "500")

    def test_author_messages_job_accepts_optional_sources(self):
        self.telegram_session("tg_session_test")
        for text, expected in (("@a, b", ["a", "b"]), ("@a\nb, @a, -100123", ["a", "b", "-100123"]),
                               ("", []), (" \n ", [])):
            with self.subTest(text=text):
                argv, _, _ = self.app.build_job("author_messages", None,
                    {"author_user": "alice", "author_sources": text, "session": "tg_session_test"}, "id")
                self.assertEqual([argv[i + 1] for i, value in enumerate(argv) if value == "--author-source"],
                                 expected)

    def test_author_messages_job_rejects_invalid_sources(self):
        self.telegram_session("tg_session_test")
        for sources in (",".join(f"source{i}" for i in range(21)), "bad name", "a;whoami", "https://t.me/a",
                        "a" * 2001, ["a"], None):
            with self.subTest(sources=sources), self.assertRaises(ds.DashboardError):
                self.app.build_job("author_messages", None,
                    {"author_user": "alice", "author_sources": sources, "session": "tg_session_test"}, "id")

    def test_author_messages_job_rejects_missing_user_and_invalid_limits(self):
        for params in ({}, {"author_user": ""}, {"author_user": "alice,bob"},
                       {"author_user": "bad name"}, {"author_user": "alice", "unexpected": True},
                       *({"author_user": "alice", "author_limit": limit}
                         for limit in (0, -1, 501, True, 1.5))):
            with self.subTest(params=params), self.assertRaises(ds.DashboardError):
                self.app.build_job("author_messages", None, params, "id")

    def test_author_message_filter_matches_pages_and_ids_with_and_without_fts(self):
        with Database(":memory:") as db:
            db.save_payload({"posts": [
                {"channel": "group", "message_id": 1, "text": "Cảnh báo", "author": "An Nguyễn"},
                {"channel": "group", "message_id": 2, "text": "Cảnh báo", "author": "Bình"},
            ]})
            for fallback in (False, True):
                with self.subTest(fallback=fallback), patch.object(self.app, "_messages_fts_available",
                        return_value=not fallback and self.app._messages_fts_available(db.conn)):
                    for query in ("", "Cảnh", "nh"):
                        result = self.app.messages(db.conn, author="an nguy", query=query)
                        self.assertEqual(result["total"], 1)
                        self.assertEqual(result["items"][0]["sender"], "An Nguyễn")
                        self.assertEqual(self.app.message_ids(db.conn, author="an nguy", query=query)["ids"],
                                         [result["items"][0]["id"]])
                        self.assertEqual(self.app.messages(db.conn, author="không khớp", query=query)["total"], 0)
                        self.assertEqual(self.app.message_ids(db.conn, author="không khớp", query=query)["ids"], [])

    def test_author_message_filter_http_pages_and_selection(self):
        with Database(self.dbpath) as db:
            db.save_payload({"posts": [{"channel": "publicone", "message_id": 8,
                "text": "Tin của An", "author": "An Nguyễn"}]})
        with patch.object(ds, "lan_addresses", return_value=set()), \
                patch.object(ds.ThreadingHTTPServer, "__init__", autospec=True, return_value=None) as init:
            server = self.app.create_server(0)
        server.server_port = 8765
        handler_type = init.call_args.args[2]
        for selection in (False, True):
            for author, total in (("an+nguy", 1), ("khongkhop", 0)):
                with self.subTest(selection=selection, author=author):
                    handler = handler_type.__new__(handler_type)
                    handler.command, handler.server = "GET", server
                    handler.path = f"/api/messages?author={author}" + ("&ids_only=1" if selection else "")
                    handler.client_address = ("127.0.0.1", 1234)
                    handler.connection = Mock()
                    handler.headers = Message()
                    handler.headers["Host"] = "127.0.0.1:8765"
                    handler.rfile, handler.wfile = io.BytesIO(), io.BytesIO()
                    handler.send_response, handler.send_header, handler.end_headers = Mock(), Mock(), Mock()
                    handler.do_GET()
                    self.assertEqual(handler.send_response.call_args.args[0], 200)
                    result = json.loads(handler.wfile.getvalue())
                    self.assertEqual(result["total"], total)
                    self.assertEqual(len(result["ids" if selection else "items"]), total)

    def test_linked_groups_job_rejects_bad_names_and_extra_params(self):
        self.telegram_session()
        for channels in ("", "bad name", "https://t.me/chan", "../chan", "chan;id", "a" * 33,
                         ",".join(f"chan{i}" for i in range(21))):
            with self.subTest(channels=channels), self.assertRaises(ds.DashboardError):
                self.app.build_job("linked_groups", None, {"channels": channels}, "id")
        for extra in ({"limit": 10}, {"jev": True}, {"linked_groups": True}, {"unexpected": "value"}):
            with self.subTest(extra=extra), self.assertRaises(ds.DashboardError):
                self.app.build_job("linked_groups", None, {"channels": "chan", **extra}, "id")

    def test_collect_can_include_linked_discussion_groups(self):
        (self.root / "sessions" / "tg_session_test.session").write_bytes(b"not read")
        (self.root / ".venv-api" / "bin").mkdir(parents=True)
        (self.root / ".venv-api" / "bin" / "python").write_text("fake")
        argv, params, _ = self.app.build_job("collect", None,
            {"channels": "@group, -1001234567890", "session": "tg_session_test", "limit": 7, "linked_groups": True}, "id")
        self.assertIn("--include-linked-groups", argv)
        self.assertIn("--channel", argv)
        self.assertIn("-1001234567890", argv)
        self.assertTrue(params["linked_groups"])
        argv, params, _ = self.app.build_job("collect", None,
            {"channels": "@group", "session": "tg_session_test", "limit": 7}, "id")
        self.assertNotIn("--include-linked-groups", argv)
        self.assertFalse(params["linked_groups"])

    def test_vision_settings_validation_and_job_consent(self):
        self.image_fixture()
        clip = self.root / "media" / "clip.mp4"
        clip.write_bytes(b"fixture")
        (self.root / ".venv-video" / "bin").mkdir(parents=True)
        (self.root / ".venv-video" / "bin" / "python").write_text("fixture, never executed")
        with patch.dict(os.environ, {}, clear=True):
            # Nothing configured: vision jobs are refused, OCR-only jobs still build.
            with self.assertRaises(ds.DashboardError) as missing:
                self.app.build_job("image_analyze", None, {"path": "poster.png", "vision": True}, "fixture")
            self.assertEqual(missing.exception.code, "configuration")
            argv, _, _ = self.app.build_job("image_analyze", None, {"path": "poster.png"}, "fixture")
            self.assertNotIn("--vision", argv)
            self.assertFalse(self.app.config()["vision_configured"])

            # Incomplete or contradictory configurations are rejected before any state changes.
            for payload in (
                {"vision_provider": "gemini", "vision_model": "gemini-2.5-flash"},
                {"vision_provider": "openai", "vision_model": "qwen2.5vl:3b"},
                {"vision_provider": "openai", "vision_model": "qwen2.5vl:3b", "vision_url": "https://api.example/v1", "vision_key": ""},
                {"vision_provider": "other", "vision_model": "m", "vision_key": "k"},
                {"vision_provider": "openai", "vision_model": "m", "vision_url": "http://8.8.8.8/v1"},
                {"vision_provider": "openai", "vision_model": "m", "vision_url": "http://127.0.0.1:1/v1?key=secret"},
                {"vision_provider": "openai", "vision_model": "m", "vision_url": "http://user:pw@127.0.0.1:1/v1"},
                {"vision_model": "m", "jev_key": "k"},
                {"clear_vision": "yes"},
            ):
                with self.subTest(payload=payload), self.assertRaises(ds.DashboardError):
                    self.app.settings(payload)
            self.assertFalse(self.app.config()["vision_configured"])

            # Gemini: model + key; remote by definition and the key never leaves memory.
            self.app.settings({"vision_provider": "gemini", "vision_model": "gemini-2.5-flash", "vision_key": "gemini-memory-key"})
            config = self.app.config()
            self.assertTrue(config["vision_configured"])
            self.assertEqual(config["vision_provider"], "gemini")
            self.assertEqual(config["vision_model"], "gemini-2.5-flash")
            self.assertTrue(config["vision_remote"])
            self.assertTrue(config["vision_key_set"])
            self.assertNotIn("gemini-memory-key", json.dumps(self.app.config()))
            self.assertNotIn("gemini-memory-key", json.dumps(self.app.bootstrap("token")))
            with self.assertRaises(ds.DashboardError) as consent:
                self.app.build_job("image_analyze", None, {"path": "poster.png", "vision": True}, "fixture")
            self.assertEqual(consent.exception.code, "consent_required")
            argv, params, _ = self.app.build_job("image_analyze", None,
                                                 {"path": "poster.png", "vision": True, "allow_remote": True}, "fixture")
            for flag, value in (("--vision-provider", "gemini"), ("--vision-model", "gemini-2.5-flash")):
                self.assertEqual(argv[argv.index(flag) + 1], value)
            self.assertIn("--vision", argv)
            self.assertIn("--allow-remote", argv)
            self.assertEqual(argv.count("--allow-remote"), 1)
            self.assertNotIn("gemini-memory-key", " ".join(argv))
            self.assertTrue(params["allow_remote"])
            with self.assertRaises(ds.DashboardError):  # consent is a real boolean, not truthy text
                self.app.build_job("image_analyze", None, {"path": "poster.png", "vision": True, "allow_remote": "yes"}, "fixture")
            # Video: the single "use vision model" toggle is the per-job consent.
            argv, params, _ = self.app.build_job("video_analyze", None,
                                                 {"path": "clip.mp4", "vision": True, "interval": 2.5, "ocr": False}, "fixture")
            self.assertNotIn("--skip-vision", argv)
            self.assertIn("--allow-remote", argv)
            self.assertEqual(argv[argv.index("--interval") + 1], "2.5")
            self.assertTrue(params["vision"])
            self.assertNotIn("--vision", argv, "video analyze must not receive the ambiguous --vision flag")
            self.assertIn("--vision-provider", argv)
            argv, _, _ = self.app.build_job("video_analyze", None, {"path": "clip.mp4", "vision": False}, "fixture")
            self.assertIn("--skip-vision", argv)
            self.assertNotIn("--allow-remote", argv)
            self.assertEqual(argv[argv.index("--interval") + 1], "5")
            for bad in ("0", "61", "abc"):
                with self.assertRaises(ds.DashboardError):
                    self.app.build_job("video_analyze", None, {"path": "clip.mp4", "interval": bad}, "fixture")

            # Local OpenAI-compatible endpoint: loopback HTTP is allowed without a key or consent.
            self.app.settings({"clear_vision": True})
            self.assertFalse(self.app.config()["vision_configured"])
            self.app.settings({"vision_provider": "openai", "vision_model": "qwen2.5vl:3b",
                               "vision_url": "http://127.0.0.1:11434/v1/chat/completions"})
            config = self.app.config()
            self.assertTrue(config["vision_configured"])
            self.assertFalse(config["vision_remote"])
            self.assertFalse(config["vision_key_set"])
            argv, _, _ = self.app.build_job("image_analyze", None, {"path": "poster.png", "vision": True}, "fixture")
            self.assertEqual(argv[argv.index("--vision-url") + 1], "http://127.0.0.1:11434/v1/chat/completions")
            self.assertEqual(argv[argv.index("--vision-provider") + 1], "openai")
            self.assertNotIn("--allow-remote", argv)

            # Switching provider drops a stale OpenAI-compatible URL instead of failing on it.
            self.app.settings({"vision_provider": "gemini", "vision_model": "gemini-2.5-flash", "vision_key": "gemini-second-key"})
            config = self.app.config()
            self.assertTrue(config["vision_configured"])
            self.assertTrue(config["vision_remote"])
            self.assertFalse(config["vision_endpoint_set"])

            # Remote OpenAI-compatible provider: key required, consent still per job, key never in argv.
            self.app.settings({"vision_provider": "openai", "vision_model": "gpt-4o-mini",
                               "vision_url": "https://api.example.com/v1/chat/completions", "vision_key": "openai-remote-key"})
            self.assertTrue(self.app.config()["vision_remote"])
            with self.assertRaises(ds.DashboardError) as remote_consent:
                self.app.build_job("image_analyze", None, {"path": "poster.png", "vision": True}, "fixture")
            self.assertEqual(remote_consent.exception.code, "consent_required")
            argv, _, _ = self.app.build_job("image_analyze", None,
                                            {"path": "poster.png", "vision": True, "allow_remote": True}, "fixture")
            self.assertIn("--allow-remote", argv)
            self.assertEqual(argv[argv.index("--vision-url") + 1], "https://api.example.com/v1/chat/completions")
            self.assertNotIn("openai-remote-key", " ".join(argv))

    def test_deepseek_vision_settings_argv_and_child_env(self):
        class FakeProcess:
            pid = 999999998
            def __init__(self, *args, **kwargs):
                self.stdout = io.BufferedReader(io.BytesIO(b"ok\n"))
                self.returncode = None
            def wait(self, timeout=None):
                self.returncode = 0
                return 0
            def poll(self):
                return self.returncode
        self.image_fixture()
        with patch.dict(os.environ, {}, clear=True):
            self.app.settings({"vision_provider": "gemini", "vision_model": "gemini-2.5-flash", "vision_key": "gemini-only-key"})
            # Switching provider without a new key must not reuse the Gemini key for DeepSeek.
            with self.assertRaises(ds.DashboardError):
                self.app.settings({"vision_provider": "deepseek", "vision_model": "deepseek-flash"})
            self.assertEqual(self.app.config()["vision_provider"], "gemini")
            # A custom URL is ignored: DeepSeek uses its official endpoint only.
            self.app.settings({"vision_provider": "deepseek", "vision_model": "deepseek-flash",
                               "vision_key": "deepseek-child-key", "vision_url": "https://evil.example/v1"})
            config = self.app.config()
            self.assertEqual((config["vision_provider"], config["vision_model"]), ("deepseek", "deepseek-flash"))
            self.assertTrue(config["vision_configured"] and config["vision_remote"])
            secrets = json.loads(ds._secrets_path().read_text())
            self.assertEqual(secrets["vision"]["provider"], "deepseek")
            self.assertNotIn("url", secrets["vision"])
            argv = self.app._vision_argv(True)
            self.assertEqual(argv[argv.index("--vision-provider") + 1], "deepseek")
            self.assertNotIn("--vision-url", argv)
            self.assertIn("--allow-remote", argv)
            with self.assertRaises(ds.DashboardError):
                self.app._vision_argv(False)
            with patch.object(ds.subprocess, "Popen", side_effect=[FakeProcess()]) as popen:
                job = self.app.submit({"kind": "image_analyze",
                                       "params": {"path": "poster.png", "vision": True, "allow_remote": True}})
                self.app._queues["short"].join()
            self.assertEqual(self.app.job(job["id"])["status"], "succeeded")
            env = popen.call_args.kwargs["env"]
            self.assertEqual(env["DEEPSEEK_API_KEY"], "deepseek-child-key")
            self.assertNotIn("GEMINI_API_KEY", env)
            self.assertNotIn("VISION_API_KEY", env)
            self.assertNotIn("deepseek-child-key", " ".join(popen.call_args.args[0]))
            self.assertNotIn("deepseek-child-key", json.dumps(self.app.job(job["id"])))
        with patch.dict(os.environ, {"VISION_PROVIDER": "deepseek", "VISION_MODEL": "deepseek-flash",
                                     "DEEPSEEK_API_KEY": "env-deepseek"}, clear=True):
            fresh = ds.DashboardApp(self.dbpath)
            fresh._vision_provider = fresh._vision_model = fresh._vision_key = fresh._vision_url = None
            state = fresh._vision()
            self.assertEqual((state["provider"], state["key"], state["ready"]), ("deepseek", "env-deepseek", True))

    def test_worker_injects_vision_key_only_into_child_environment(self):
        class FakeProcess:
            pid = 999999999
            def __init__(self, *args, **kwargs):
                self.stdout = io.BufferedReader(io.BytesIO(b"ok\n"))
                self.returncode = None
            def wait(self, timeout=None):
                self.returncode = 0
                return 0
            def poll(self):
                return self.returncode
        self.image_fixture()
        with patch.dict(os.environ, {}, clear=True):
            self.app.settings({"vision_provider": "gemini", "vision_model": "gemini-2.5-flash", "vision_key": "gemini-child-key"})
            with patch.object(ds.subprocess, "Popen", side_effect=[FakeProcess()]) as popen:
                job = self.app.submit({"kind": "image_analyze",
                                       "params": {"path": "poster.png", "vision": True, "allow_remote": True}})
                self.app._queues["short"].join()
            self.assertEqual(self.app.job(job["id"])["status"], "succeeded")
            kwargs = popen.call_args.kwargs
            self.assertEqual(kwargs["env"]["GEMINI_API_KEY"], "gemini-child-key")
            self.assertNotIn("VISION_API_KEY", kwargs["env"])
            self.assertNotIn("gemini-child-key", " ".join(kwargs.get("args") or popen.call_args.args[0]))
            self.assertNotIn("gemini-child-key", json.dumps(self.app.jobs()))
            self.assertNotIn("gemini-child-key", json.dumps(self.app.job(job["id"])))
            self.assertIn("gemini-child-key", self.app._redactions)
            self.assertEqual(self.app._sanitize("key=gemini-child-key"), "key=[đã ẩn]")

    def test_entered_keys_persist_privately_across_restart(self):
        secrets_file = self.root / "json_folder" / "dashboard_secrets.json"
        self.app.settings({"jev_key": "jev-persist-key"})
        self.app.settings({"vision_provider": "gemini", "vision_model": "gemini-2.5-flash", "vision_key": "gemini-persist-key"})
        self.assertTrue(secrets_file.is_file())
        self.assertEqual(stat.S_IMODE(secrets_file.stat().st_mode), 0o600)
        self.assertEqual(secrets_file.stat().st_size, len(secrets_file.read_bytes()))
        stored = secrets_file.read_text(encoding="utf-8")
        self.assertIn("gemini-persist-key", stored)  # plaintext by design, mode 0600
        self.assertEqual([p.name for p in secrets_file.parent.iterdir()], ["dashboard_secrets.json"])
        for payload in (self.app.config(), self.app.bootstrap("token")):
            self.assertNotIn("gemini-persist-key", json.dumps(payload))
            self.assertNotIn("jev-persist-key", json.dumps(payload))

        self.image_fixture()
        restarted = ds.DashboardApp(self.dbpath)
        try:
            config = restarted.config()
            self.assertEqual(config["vision_provider"], "gemini")
            self.assertEqual(config["vision_model"], "gemini-2.5-flash")
            self.assertTrue(config["vision_configured"])
            self.assertTrue(config["vision_key_set"])
            self.assertTrue(config["jev_configured"])
            argv, _, _ = restarted.build_job("image_analyze", None,
                                             {"path": "poster.png", "vision": True, "allow_remote": True}, "fixture")
            self.assertNotIn("gemini-persist-key", " ".join(argv))
        finally:
            restarted.close()

        # Clearing vision keeps the Jev key; clearing both removes the file entirely.
        restarted = ds.DashboardApp(self.dbpath)
        try:
            restarted.settings({"clear_vision": True})
            self.assertFalse(restarted.config()["vision_configured"])
            self.assertTrue(restarted.config()["jev_configured"])
            restarted.settings({"clear_jev": True})
        finally:
            restarted.close()
        self.assertFalse(secrets_file.exists())

        # A corrupt file is ignored, not deleted, and the dashboard still starts.
        secrets_file.write_text("{not json", encoding="utf-8")
        broken = ds.DashboardApp(self.dbpath)
        try:
            self.assertFalse(broken.config()["vision_configured"])
        finally:
            broken.close()
        self.assertTrue(secrets_file.exists())

    def test_worker_mocked_child_redaction_bounded_logs_failure_drain_and_backup(self):
        class FakeProcess:
            pid = 999999999
            def __init__(self, *args, **kwargs):
                self.stdout = io.BufferedReader(io.BytesIO(("memory-key\n" + "row\n" * 120).encode()))
                self.returncode = None
            def wait(self, timeout=None):
                self.returncode = 0
                return 0
            def poll(self):
                return self.returncode
        self.app.settings({"jev_key": "memory-key"})
        with patch.object(ds.subprocess, "Popen", side_effect=[OSError("memory-key"), FakeProcess()]) as popen:
            first = self.app.submit({"kind": "collect", "params": {"demo": True}})
            second = self.app.submit({"kind": "collect", "params": {"demo": True}})
            self.app._queues["short"].join()
            self.assertEqual(self.app.job(first["id"])["status"], "failed")
            result = self.app.job(second["id"])
            self.assertEqual(result["status"], "succeeded")
            self.assertEqual(len(result["logs"]), 100)
            self.assertNotIn("memory-key", json.dumps(self.app.jobs()))
            args, kwargs = popen.call_args
            self.assertEqual(kwargs["env"]["TYPESAFE_API_KEY"], "memory-key")
            self.assertEqual(kwargs["stdin"], ds.subprocess.DEVNULL)
            self.assertTrue(kwargs["start_new_session"])
            self.assertNotIn("shell", kwargs)
            self.assertEqual(kwargs["cwd"], str(self.root))
        self.assertEqual(self.app._sanitize("key=memory-key API_HASH=abcdef"), "key=[đã ẩn] API_HASH=[đã ẩn]")
        result = self.app.submit({"kind": "db_backup", "params": {}})
        self.app._queues["short"].join()
        self.assertEqual(self.app.job(result["id"])["status"], "succeeded")
        backups = list((self.root / "data").glob("dashboard-backup_*.sqlite3"))
        self.assertEqual(len(backups), 1)
        with closing(sqlite3.connect(backups[0])) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0], 3)
        self.assertNotIn(backups[0].name, self.app.databases())


if __name__ == "__main__":
    unittest.main()
