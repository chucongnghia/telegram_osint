"""Account/role/audit regressions using the real HTTP handler without sockets."""
from contextlib import closing
from email.message import Message
import hashlib
import io
import json
from pathlib import Path
import re
import sqlite3
import stat
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from telegram_demo import dashboard_service as ds
from telegram_demo.cli import users
from telegram_demo.dashboard_core.accounts import ABSOLUTE_SECONDS, IDLE_SECONDS, AccountStore
from telegram_demo.dashboard_core.http import minimum_role
from telegram_demo.storage import Database


class AccountsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for name in ("data", "media", "sessions", "json_folder", "static"):
            (self.root / name).mkdir()
        patcher = patch.multiple(ds, DATA_DIR=self.root / "data", MEDIA_DIR=self.root / "media",
                                 JSON_DIR=self.root / "json_folder", SESSIONS_DIR=self.root / "sessions",
                                 STATIC_DIR=self.root / "static", PROJECT_ROOT=self.root)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.db = self.root / "data/test.sqlite3"
        with Database(self.db) as db:
            db.save_payload({"backend": "web", "posts": [{"channel": "one", "message_id": 1,
                             "text": "PRIVATE_MESSAGE_MARKER", "posted_at": "2026-01-01T00:00:00Z"}]})
        self.app = ds.DashboardApp(self.db, share_key="PRIVATE_SHARE_MARKER")
        self.addCleanup(self.app.close)
        with patch.object(ds, "lan_addresses", return_value=set()), \
                patch.object(ds.ThreadingHTTPServer, "__init__", autospec=True, return_value=None) as init:
            self.app.create_server(0)
        self.handler = init.call_args.args[2]
        self.server = SimpleNamespace(server_port=8765, dashboard_token="CSRF_MARKER", allowed_hosts={"127.0.0.1", "localhost"})
        self.store = self.app._accounts

    def enable(self):
        for name in ("admin", "reviewer", "viewer"):
            self.store.add(name, "PRIVATE_PASSWORD_MARKER", name)

    def request(self, method, path, data=None, *, token=None, address="127.0.0.1", headers=None, form=False):
        handler = self.handler.__new__(self.handler)
        handler.command, handler.path = method, path
        handler.server = self.server
        handler.client_address = (address, 12345)
        handler.connection = Mock()
        handler.headers = Message()
        values = {"Host": "127.0.0.1:8765", **(headers or {})}
        if token:
            values["Cookie"] = f"dashboard_session={token}"
            values.setdefault("X-Dashboard-Token", self.server.dashboard_token)
        raw = b"" if data is None else (urlencode(data) if form else json.dumps(data)).encode()
        if data is not None:
            values.setdefault("Content-Type", "application/x-www-form-urlencoded" if form else "application/json")
            values.setdefault("Content-Length", str(len(raw)))
        for key, value in values.items():
            handler.headers[key] = value
        handler.rfile, handler.wfile = io.BytesIO(raw), io.BytesIO()
        handler.send_response, handler.send_header, handler.end_headers = Mock(), Mock(), Mock()
        getattr(handler, "do_" + method)()
        return (handler.send_response.call_args.args[0], dict(call.args for call in handler.send_header.call_args_list),
                handler.wfile.getvalue())

    def test_login_pages_and_public_login_assets(self):
        for accounts in (False, True):
            status, body = ds._login_page(200, accounts=accounts)
            text = body.decode()
            self.assertEqual(status, 200)
            self.assertIn('href="/style.css"', text)
            self.assertIn('class="auth-card"', text)
            self.assertNotIn('<style', text)
            self.assertNotIn('<script', text)
            self.assertNotIn('onclick', text)
            self.assertIn('autocomplete="current-password"', text)
            self.assertEqual('name="username"' in text, accounts)
            self.assertEqual('name="password"' in text, accounts)
            self.assertEqual('name="key"' in text, not accounts)
            if accounts:
                self.assertIn('autocomplete="username"', text)
                self.assertIn('href="/assets/fonts/inter.css"', text)
        for status in (200, 401, 429):
            self.assertNotIn('role="alert"', ds._login_page(status, accounts=True)[1].decode())
        invalid = ds._login_page(401, accounts=True, login_failed=True)[1].decode()
        limited = ds._login_page(429, accounts=True, login_failed=True)[1].decode()
        self.assertIn('Thông tin đăng nhập không hợp lệ.', invalid)
        self.assertIn('Đã thử đăng nhập quá nhiều lần.', limited)
        self.enable()
        (self.root / "static/style.css").write_text("body {}")
        fonts = self.root / "static/assets/fonts"
        fonts.mkdir(parents=True)
        (fonts / "test.woff2").write_bytes(b"FONT")
        (fonts / "test.woff").write_bytes(b"FONT")
        (fonts / "fonts.css").write_text("@font-face {}")
        (fonts / "inter.css").write_text("@font-face {}")
        for path in ("/style.css", "/assets/fonts/fonts.css", "/assets/fonts/inter.css",
                     "/assets/fonts/test.woff2", "/assets/fonts/test.woff"):
            for method in ("GET", "HEAD"):
                status, headers, body = self.request(method, path)
                self.assertEqual(status, 200)
                self.assertIn("script-src 'self'", headers["Content-Security-Policy"])
                if method == "HEAD":
                    self.assertEqual(body, b"")

    def test_first_visit_redirects_without_login_error_and_api_stays_unauthorized(self):
        self.enable()
        for method in ("GET", "HEAD"):
            for path in ("/", "/index.html", "/app.js", "/js/accounts.js", "/?next=/api/me"):
                with self.subTest(method=method, path=path):
                    status, headers, body = self.request(method, path)
                    self.assertEqual(status, 302)
                    self.assertEqual(headers["Location"], "/login")
                    self.assertEqual(body, b"")
            status, _, body = self.request(method, "/login")
            self.assertEqual(status, 200)
            self.assertNotIn('Thông tin đăng nhập không hợp lệ.', body.decode())
            self.assertNotIn(b'role="alert"', body)
            if method == "GET":
                self.assertIn(b'name="username"', body)
            for path in ("/api/me", "/api/bootstrap", "/api/unknown"):
                status, headers, body = self.request(method, path)
                self.assertEqual(status, 401)
                self.assertNotIn("Location", headers)
                self.assertEqual(headers["Content-Type"], "application/json; charset=utf-8")
                if method == "GET":
                    self.assertEqual(json.loads(body)["code"], "unauthorized")
                else:
                    self.assertEqual(body, b"")

    def test_login_font_stylesheets_and_their_fonts_are_public(self):
        self.enable()
        with patch.object(ds, "STATIC_DIR", ROOT / "src/telegram_demo/dashboard"):
            for stylesheet in ("fonts.css", "inter.css"):
                status, headers, raw = self.request("GET", "/assets/fonts/" + stylesheet)
                self.assertEqual(status, 200)
                self.assertTrue(headers["Content-Type"].startswith("text/css"))
                text = raw.decode()
                if stylesheet == "inter.css":
                    self.assertIn("font-family: 'Inter'", text)
                fonts = set(re.findall(r"url\(([^)]+)\)", text))
                self.assertTrue(fonts)
                for font in fonts:
                    for method in ("GET", "HEAD"):
                        status, headers, body = self.request(method, "/assets/fonts/" + font)
                        self.assertEqual(status, 200, font)
                        self.assertGreater(int(headers["Content-Length"]), 0)
                        self.assertEqual(bool(body), method == "GET")

    def test_public_fonts_keep_static_path_checks_and_require_auth_for_writes(self):
        self.enable()
        fonts = self.root / "static/assets/fonts"
        fonts.mkdir(parents=True)
        outside = self.root / "private.woff2"
        outside.write_bytes(b"PRIVATE_FONT_MARKER")
        (fonts / "linked.woff2").symlink_to(outside)
        (fonts / "script.js").write_text("PRIVATE_SCRIPT_MARKER")
        for path in ("/assets/fonts/linked.woff2", "/assets/fonts/../private.woff2",
                     "/assets/fonts/%2e%2e/private.woff2", "/assets/fonts/script.js",
                     "/assets/fonts/test.woff2%2f..%2f..%2fprivate.woff2"):
            for method in ("GET", "HEAD"):
                status, _, body = self.request(method, path)
                self.assertIn(status, (302, 404), path)
                self.assertNotIn(b"PRIVATE_", body)
        for path in ("/assets/fonts/inter.css", "/assets/fonts/test.woff2"):
            self.assertEqual(self.request("POST", path)[0], 401)

    def login(self, name="admin", password="PRIVATE_PASSWORD_MARKER", **kwargs):
        return self.request("POST", "/login", {"username": name, "password": password}, form=True, **kwargs)

    def token(self, name="admin"):
        status, headers, body = self.login(name)
        self.assertEqual(status, 302, body)
        cookie = headers["Set-Cookie"]
        self.assertIn("HttpOnly; SameSite=Strict", cookie)
        self.assertNotIn("Secure", cookie)
        return cookie.split(";", 1)[0].split("=", 1)[1]

    def test_hash_format_roundtrip_and_constant_time_compare(self):
        encoded = ds.hash_password("long password here")
        self.assertRegex(encoded, r"^scrypt\$16384\$8\$1\$[A-Za-z0-9+/]{22}==\$[A-Za-z0-9+/]{43}=$")
        with patch.object(ds.secrets, "compare_digest", wraps=ds.secrets.compare_digest) as compare:
            self.assertTrue(ds.verify_password("long password here", encoded))
            self.assertFalse(ds.verify_password("wrong password", encoded))
            self.assertEqual(compare.call_count, 2)
        self.assertNotEqual(encoded, ds.hash_password("long password here"))
        for bad in ("short", "123456789", None):
            with self.assertRaises(ds.DashboardError):
                ds.hash_password(bad)
        for bad in ("bad", encoded.replace("16384", "32768"), encoded + "$"):
            self.assertFalse(ds.verify_password("long password here", bad))

    def test_admin_activation_and_append_only_audit_across_job_pruning(self):
        self.store.add("reader", "PRIVATE_PASSWORD_MARKER", "viewer")
        self.assertFalse(self.app.accounts_enabled)
        self.assertEqual(self.request("GET", "/api/bootstrap")[0], 200)
        self.assertEqual(self.request("GET", "/api/bootstrap", address="192.168.1.50")[0], 401)
        self.store.add("admin", "PRIVATE_PASSWORD_MARKER", "admin")
        self.assertTrue(self.app.accounts_enabled)
        before = self.store.audit_rows()
        self.app._store.prune(1)
        AccountStore(self.store.path)
        self.assertEqual(self.store.audit_rows(), before)
        with self.store.connect(write=True) as conn:
            conn.execute("UPDATE dashboard_users SET disabled=1 WHERE username='admin'")
        self.assertFalse(self.app.accounts_enabled)

    def test_share_flags_print_accounts_notice_without_key(self):
        application = Mock(accounts_enabled=True)
        server = application.create_server.return_value
        server.server_port = 8765
        server.serve_forever.side_effect = KeyboardInterrupt
        output = io.StringIO()
        with patch.object(ds, "DashboardApp", return_value=application), \
                patch.object(ds, "lan_addresses", return_value={"192.168.1.2"}), patch("sys.stdout", output):
            ds.serve_dashboard(share_key="PRIVATE_SHARE_MARKER", show_key=True)
        self.assertIn("tài khoản thay thế --share/--share-key", output.getvalue())
        self.assertNotIn("PRIVATE_SHARE_MARKER", output.getvalue())
        self.assertIn("http://192.168.1.2:8765/", output.getvalue())

    def test_concurrent_last_admin_changes_cannot_remove_both(self):
        self.store.add("one", "PRIVATE_PASSWORD_MARKER", "admin")
        self.store.add("two", "PRIVATE_PASSWORD_MARKER", "admin")
        barrier, results = threading.Barrier(2), []

        def change(name):
            barrier.wait(timeout=5)
            try:
                self.store.change(name, "disable")
                results.append("disabled")
            except ds.DashboardError as exc:
                results.append(exc.code)

        threads = [threading.Thread(target=change, args=(name,)) for name in ("one", "two")]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
            self.assertFalse(thread.is_alive())
        self.assertCountEqual(results, ["disabled", "last_admin"])
        self.assertTrue(self.app.accounts_enabled)

    def test_modes_live_activation_me_login_logout_and_private_storage(self):
        self.assertFalse(self.app.bootstrap("csrf")["accounts_enabled"])
        self.assertEqual(self.request("GET", "/api/me")[0], 200)
        self.enable()
        self.assertEqual(self.request("GET", "/api/bootstrap")[0], 401)
        self.assertEqual(self.request("GET", "/api/me", headers={"Cookie": f"dashboard_access={self.app._access_token}"})[0], 401)
        self.assertEqual(self.request("GET", "/")[0], 302)
        self.assertIn(b'name="username"', self.request("GET", "/login")[2])
        token = self.token("ADMIN")
        me = json.loads(self.request("GET", "/api/me", token=token)[2])
        self.assertEqual(me, {"username": "admin", "role": "admin", "accounts_enabled": True})
        with self.store.connect() as conn:
            session = dict(conn.execute("SELECT * FROM dashboard_sessions").fetchone())
            self.assertEqual(session["token_sha256"], hashlib.sha256(token.encode()).hexdigest())
            self.assertNotIn(token, str(session))
        self.assertEqual(stat.S_IMODE(self.store.path.stat().st_mode), 0o600)
        status, headers, _ = self.request("POST", "/logout", token=token)
        self.assertEqual(status, 200)
        self.assertIn("Max-Age=0", headers["Set-Cookie"])
        self.assertEqual(self.request("GET", "/api/me", token=token)[0], 401)
        with self.store.connect() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM dashboard_sessions").fetchone()[0], 0)
        self.assertTrue({"login_ok", "logout"} <= {row["action"] for row in self.store.audit_rows()})

    def test_generic_failures_ip_limit_and_unknown_audit(self):
        self.enable()
        one = self.login("admin", "wrong")[2]
        two = self.login("does-not-exist", "wrong")[2]
        self.assertEqual(one, two)
        self.assertIn('Thông tin đăng nhập không hợp lệ.', one.decode())
        self.assertIn(b'role="alert"', one)
        for _ in range(8):
            self.assertEqual(self.login("admin", "wrong")[0], 401)
        with patch.object(ds.secrets, "compare_digest", wraps=ds.secrets.compare_digest) as compare:
            status, _, body = self.login()
            self.assertEqual(status, 429)
            self.assertIn('Đã thử đăng nhập quá nhiều lần.', body.decode())
            compare.assert_not_called()
        self.assertEqual(self.login(address="192.168.0.2")[0], 302)
        rows = self.store.audit_rows(action="login_failed")
        self.assertIn("unknown", {row["username"] for row in rows})
        self.assertNotIn("does-not-exist", {row["username"] for row in rows})
        self.assertTrue(all(row["detail_json"] == "{}" for row in rows))

    def test_username_limit_across_ips_case_insensitive_and_expiration(self):
        self.enable()
        with patch.object(ds.time, "monotonic", return_value=1000):
            for i in range(10):
                self.assertEqual(self.login("ADMIN" if i % 2 else "admin", "wrong", address=f"192.168.0.{i}")[0], 401)
            self.assertEqual(self.login(address="192.168.0.100")[0], 429)
        with patch.object(ds.time, "monotonic", return_value=1600):
            self.assertEqual(self.login(address="192.168.0.100")[0], 302)
        self.assertNotIn("admin", self.app._username_login_failures)

    def test_session_idle_absolute_and_reset_disable_role_refresh(self):
        self.enable()
        with patch.object(ds.time, "time", return_value=1000):
            token = self.token()
        with patch.object(ds.time, "time", return_value=1000 + IDLE_SECONDS):
            self.assertIsNone(self.store.session(token))
        with patch.object(ds.time, "time", return_value=1000):
            token = self.token()
        for delta in range(3600, ABSOLUTE_SECONDS, 3600):
            with patch.object(ds.time, "time", return_value=1000 + delta):
                self.assertIsNotNone(self.store.session(token))
        with patch.object(ds.time, "time", return_value=1000 + ABSOLUTE_SECONDS):
            self.assertIsNone(self.store.session(token))
        token = self.token("viewer")
        self.store.change("viewer", "set-role", "reviewer")
        self.assertEqual(self.store.session(token)["role"], "reviewer")
        self.store.change("viewer", "reset-password", "another long password")
        self.assertIsNone(self.store.session(token))
        token = self.token("reviewer")
        self.store.change("reviewer", "disable")
        self.assertIsNone(self.store.session(token))
        self.assertEqual(self.login("reviewer")[0], 401)
        self.store.change("reviewer", "enable")
        self.assertEqual(self.login("reviewer")[0], 302)

    def test_review_identity_and_message_media_audit_no_private_text(self):
        self.enable()
        token = self.token("reviewer")
        data = {"db": self.db.name, "message_id": 1, "status": "confirmed", "reviewer": "spoofed", "note": "PRIVATE_NOTE_MARKER"}
        status, _, raw = self.request("POST", "/api/review", data, token=token)
        self.assertEqual(status, 200, raw)
        self.assertEqual(json.loads(raw)["review"]["reviewer"], "reviewer")
        data.pop("reviewer")
        self.assertEqual(self.request("POST", "/api/review", data, token=token)[0], 200)
        self.assertEqual(self.request("GET", "/api/message?db=test.sqlite3&id=1", token=token)[0], 200)
        self.assertEqual(self.request("GET", "/api/messages/1?db=test.sqlite3", token=token)[0], 200)
        with patch.object(self.app, "message_media", return_value={"kind": "photo", "cached": True}):
            self.assertEqual(self.request("GET", "/api/message-media?db=test.sqlite3&id=1", token=token)[0], 200)
        (self.root / "media/test.jpg").write_bytes(b"image")
        self.assertEqual(self.request("GET", "/api/media?path=test.jpg", token=token)[0], 200)
        rows = self.store.audit_rows()
        self.assertTrue({"review", "message_view", "media_access"} <= {row["action"] for row in rows})
        self.assertTrue(all("PRIVATE_" not in row["detail_json"] for row in rows))
        review = self.store.audit_rows(action="review")[0]
        self.assertEqual((review["username"], review["target"], json.loads(review["detail_json"])), ("reviewer", "1", {"status": "confirmed"}))

    def test_all_post_routes_role_matrix_and_audit(self):
        self.enable()
        wid = "a" * 32
        uid = self.store.user("viewer")["id"]
        routes = [
            ("/api/settings", {"jev_key": "PRIVATE_KEY_MARKER"}, "settings", {"config": {}}),
            ("/api/watches", {"db": self.db.name}, "create_watch", {"watch": {"id": wid}}),
            *[(f"/api/watches/{wid}/{action}", {"db": self.db.name}, "change_watch", {}) for action in ("pause", "resume", "delete")],
            ("/api/jobs", {"kind": "db_backup", "params": {"private": "PRIVATE_PARAM_MARKER"}}, "submit", {"id": wid, "kind": "db_backup", "params": {"db": self.db.name}}),
            (f"/api/jobs/{wid}/cancel", {}, "cancel", {}),
            ("/api/delete-source", {"db": self.db.name, "entity_id": 1}, "delete_source", {}),
            ("/api/delete-message", {"db": self.db.name, "id": 1}, "delete_message", {}),
            ("/api/review", {"db": self.db.name, "message_id": 1, "status": "confirmed"}, "add_review", {}),
        ]
        for role in ("viewer", "reviewer", "admin"):
            token = self.token(role)
            for route, payload, operation, result in routes:
                allowed = role == "admin" or role == "reviewer" and operation == "add_review"
                with self.subTest(role=role, route=route), patch.object(self.app, operation, return_value=result) as call:
                    status = self.request("POST", route, payload, token=token)[0]
                    self.assertEqual(status, 200 if allowed else 403)
                    self.assertEqual(call.call_count, int(allowed))
            for route, payload, operation in [("/api/users", {"username": "new", "password": "PRIVATE_PASSWORD_MARKER", "role": "viewer"}, "add"),
                    *[(f"/api/users/{uid}/{action}", body, "change") for action, body in
                      (("set-role", {"role": "reviewer"}), ("disable", {}), ("enable", {}), ("reset-password", {"password": "PRIVATE_PASSWORD_MARKER"}))]]:
                with self.subTest(role=role, route=route), patch.object(self.store, operation, return_value={}) as call:
                    self.assertEqual(self.request("POST", route, payload, token=token)[0], 200 if role == "admin" else 403)
                    self.assertEqual(call.call_count, int(role == "admin"))
            self.assertEqual(self.request("POST", "/api/future-route", {}, token=token)[0], 404 if role == "admin" else 403)
            self.assertEqual(self.request("POST", "/logout", token=token)[0], 200)
        actions = {row["action"] for row in self.store.audit_rows()}
        self.assertTrue({"settings_change", "watch_create", "watch_pause", "watch_resume", "watch_delete", "job_submit", "job_cancel", "backup", "delete_source", "delete_message", "review"} <= actions)
        self.assertTrue(all("PRIVATE_" not in row["detail_json"] for row in self.store.audit_rows()))

    def test_get_routes_and_host_origin_csrf_guards(self):
        self.enable()
        for asset in ("app.js", "shell.js", "entrance.js", "js/api.js"):
            path = self.root / "static" / asset
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("/* fixture */")
        for role in ("viewer", "reviewer", "admin"):
            token = self.token(role)
            for route in ("/api/bootstrap", "/api/me", "/api/overview", "/api/messages", "/api/message?id=1", "/api/jobs", "/api/sources"):
                self.assertEqual(self.request("GET", route, token=token)[0], 200, (role, route))
            for route in ("/api/audit", "/api/users"):
                self.assertEqual(self.request("GET", route, token=token)[0], 200 if role == "admin" else 403)
            for asset in ("app.js", "shell.js", "entrance.js", "js/api.js"):
                self.assertEqual(self.request("GET", "/" + asset, token=token)[0], 200)
            self.assertEqual(self.request("GET", "/api/new-data", token=token)[0], 404 if role == "admin" else 403)
        token = self.token()
        for route, headers in (("/api/settings", {"X-Dashboard-Token": "wrong"}),
                               ("/logout", {"X-Dashboard-Token": "wrong"}),
                               ("/api/settings", {"Origin": "http://evil.invalid"}),
                               ("/api/settings", {"Host": "evil.invalid:8765"})):
            self.assertEqual(self.request("POST", route, {}, token=token, headers=headers)[0], 403)
        self.assertEqual(self.login(headers={"Origin": "http://evil.invalid"})[0], 403)
        self.assertEqual(self.request("GET", "/api/me", headers={"Host": "evil.invalid:8765"})[0], 403)
        self.assertEqual(self.request("HEAD", "/api/users", token=self.token("viewer"))[0], 403)
        self.assertEqual(minimum_role("POST", "/unknown"), "admin")

    def test_user_admin_real_routes_and_audit_filters(self):
        self.enable()
        token = self.token()
        status, _, raw = self.request("POST", "/api/users", {"username": "new", "password": "PRIVATE_PASSWORD_MARKER", "role": "viewer"}, token=token)
        self.assertEqual(status, 200, raw)
        uid = json.loads(raw)["user"]["id"]
        for action, data in (("set-role", {"role": "reviewer"}), ("disable", {}), ("enable", {}),
                             ("reset-password", {"password": "PRIVATE_RESET_MARKER"})):
            self.assertEqual(self.request("POST", f"/api/users/{uid}/{action}", data, token=token)[0], 200)
        admin_id = self.store.user("admin")["id"]
        for action, body in (("disable", {}), ("set-role", {"role": "viewer"})):
            self.assertEqual(self.request("POST", f"/api/users/{admin_id}/{action}", body, token=token)[0], 409)
        status, _, raw = self.request("GET", "/api/audit?limit=1&offset=0&username=admin&action=user_add", token=token)
        self.assertEqual(status, 200)
        self.assertEqual(len(json.loads(raw)["items"]), 1)
        self.assertNotIn(b"PRIVATE_", raw)
        self.assertNotIn(b"password_hash", self.request("GET", "/api/users", token=token)[2])
        for query in ("limit=0", "limit=x", "offset=-1", "password=x"):
            self.assertEqual(self.request("GET", "/api/audit?" + query, token=token)[0], 400)

    def test_cli_users_while_job_store_is_open_and_last_admin_guard(self):
        from telegram_demo import launcher
        self.assertEqual(launcher.COMMANDS["users"][0], "users")
        def cli(args, password=None):
            out, err = io.StringIO(), io.StringIO()
            with patch.object(users, "DATA_DIR", self.root / "data"), patch("sys.stdout", out), patch("sys.stderr", err), \
                    patch("sys.stdin", io.StringIO((password or "") + "\n")):
                code = users.main(args)
            self.assertNotIn("PRIVATE_", out.getvalue() + err.getvalue())
            return code, out.getvalue(), err.getvalue()
        self.assertEqual(cli(["add", "admin", "--role", "admin", "--password-stdin"], "PRIVATE_PASSWORD_MARKER")[0], 0)
        self.assertTrue(self.app.accounts_enabled)
        self.assertEqual(cli(["add", "ADMIN", "--password-stdin"], "PRIVATE_PASSWORD_MARKER")[0], 1)
        self.assertEqual(cli(["add", "reader", "--password-stdin"], "PRIVATE_PASSWORD_MARKER")[0], 0)
        self.assertIn("reader\tviewer\tenabled", cli(["list"])[1])
        for args in (["set-role", "reader", "reviewer"], ["disable", "reader"], ["enable", "reader"],
                     ["reset-password", "reader", "--password-stdin"]):
            self.assertEqual(cli(args, "PRIVATE_NEW_PASSWORD")[0], 0)
        for args in (["disable", "admin"], ["set-role", "admin", "viewer"]):
            code, _, err = cli(args)
            self.assertEqual(code, 1)
            self.assertIn("admin", err)
        self.assertIn('"action": "user_add"', cli(["audit", "--limit", "1", "--user", "cli", "--action", "user_add"])[1])
        with patch.object(users.getpass, "getpass", side_effect=["PRIVATE_PASSWORD_MARKER"] * 2) as prompt:
            self.assertEqual(cli(["add", "prompted"])[0], 0)
            self.assertEqual(prompt.call_count, 2)
        with patch.object(users.getpass, "getpass", side_effect=["PRIVATE_PASSWORD_MARKER", "mismatch"]):
            self.assertEqual(cli(["add", "mismatch"])[0], 1)
        self.assertEqual(cli(["add", "short", "--password-stdin"], "short")[0], 1)
        self.assertEqual(cli(["audit", "--limit", "-1"])[0], 1)
        # No CLI connection acquired the job lease or changed running job state.
        self.app._store.record({"id": "f" * 32, "kind": "collect", "status": "running", "created_at": "now",
                                "started_at": "now", "ended_at": None, "exit_code": None, "params": {}})
        AccountStore(self.store.path)
        with closing(sqlite3.connect(self.store.path)) as conn:
            self.assertEqual(conn.execute("SELECT status FROM dashboard_jobs WHERE id=?", ("f" * 32,)).fetchone()[0], "running")


if __name__ == "__main__":
    unittest.main()
