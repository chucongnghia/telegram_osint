"""Dashboard identities and append-only audit, independent of the job lease."""
from __future__ import annotations

import base64
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sqlite3

from ..sqlite_util import enable_wal
from .common import DashboardError

ROLES = {"viewer": 0, "reviewer": 1, "admin": 2}
IDLE_SECONDS = 12 * 3600
ABSOLUTE_SECONDS = 7 * 86400
PUBLIC_USER = "id,username,role,disabled,created_at,updated_at"
SCHEMA = """
CREATE TABLE IF NOT EXISTS dashboard_users (
 id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL COLLATE NOCASE,
 password_hash TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('viewer','reviewer','admin')),
 disabled INTEGER NOT NULL DEFAULT 0, created_at TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS dashboard_sessions (
 token_sha256 TEXT PRIMARY KEY, user_id INTEGER REFERENCES dashboard_users(id) ON DELETE CASCADE,
 created_at REAL, last_seen_at REAL, expires_at REAL
);
CREATE TABLE IF NOT EXISTS dashboard_audit (
 id INTEGER PRIMARY KEY, at TEXT, username TEXT, role TEXT, action TEXT,
 target TEXT, detail_json TEXT, client TEXT
);
CREATE INDEX IF NOT EXISTS dashboard_sessions_user ON dashboard_sessions(user_id);
CREATE INDEX IF NOT EXISTS dashboard_audit_at ON dashboard_audit(at);
"""


def _ds():
    from .. import dashboard_service
    return dashboard_service


def hash_password(password):
    if not isinstance(password, str) or len(password) < 10:
        raise DashboardError("Mật khẩu phải có ít nhất 10 ký tự.")
    ds = _ds()
    salt = ds.secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return "scrypt$16384$8$1$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(digest).decode()


def verify_password(password, encoded):
    try:
        algorithm, n, r, p, salt, expected = encoded.split("$")
        if (algorithm, n, r, p) != ("scrypt", "16384", "8", "1"):
            return False
        salt, expected = base64.b64decode(salt, validate=True), base64.b64decode(expected, validate=True)
        if len(salt) != 16 or len(expected) != 32:
            return False
        digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)
        return _ds().secrets.compare_digest(digest, expected)
    except (ValueError, TypeError, AttributeError):
        return False


def _stamp():
    return datetime.fromtimestamp(_ds().time.time(), timezone.utc).isoformat()


class AccountStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        # Create privately before SQLite opens it; do not follow a final symlink.
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            os.fchmod(fd, 0o600)
        finally:
            os.close(fd)
        with self.connect() as conn:
            enable_wal(conn, timeout=5)
            conn.executescript(SCHEMA)

    @contextmanager
    def connect(self, write=False):
        conn = sqlite3.connect(self.path, timeout=5)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA foreign_keys=ON")
            if write:
                conn.execute("BEGIN IMMEDIATE")
            with conn:
                yield conn
        finally:
            conn.close()

    def enabled(self):
        with self.connect() as conn:
            return conn.execute("SELECT 1 FROM dashboard_users WHERE role='admin' AND disabled=0 LIMIT 1").fetchone() is not None

    def user(self, username):
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM dashboard_users WHERE username=?", (username,)).fetchone()
            return dict(row) if row else None

    def users(self):
        with self.connect() as conn:
            return [dict(row) for row in conn.execute(f"SELECT {PUBLIC_USER} FROM dashboard_users ORDER BY username")]

    @staticmethod
    def _audit_row(conn, actor, action, target, detail, client):
        conn.execute("INSERT INTO dashboard_audit(at,username,role,action,target,detail_json,client) VALUES(?,?,?,?,?,?,?)",
                     (_stamp(), actor.get("username", "unknown"), actor.get("role", ""), action,
                      str(target), json.dumps(detail, ensure_ascii=False, allow_nan=False), client))

    def audit(self, actor, action, target="", detail=None, client=""):
        with self.connect(write=True) as conn:
            self._audit_row(conn, actor, action, target, detail or {}, client)

    def audit_rows(self, limit=100, offset=0, username=None, action=None):
        if not 1 <= limit <= 1000 or offset < 0:
            raise DashboardError("limit phải từ 1 đến 1000; offset không âm.")
        where, params = [], []
        for column, value in (("username", username), ("action", action)):
            if value is not None:
                where.append(column + "=? COLLATE NOCASE")
                params.append(value)
        clause = " WHERE " + " AND ".join(where) if where else ""
        with self.connect() as conn:
            return [dict(row) for row in conn.execute("SELECT * FROM dashboard_audit" + clause +
                    " ORDER BY id DESC LIMIT ? OFFSET ?", (*params, limit, offset))]

    def add(self, username, password, role="viewer", *, actor=None, client="cli"):
        if (not isinstance(username, str) or not username.strip() or len(username) > 64
                or username != username.strip() or any(ord(c) < 32 or ord(c) == 127 for c in username)):
            raise DashboardError("Tên tài khoản cần 1–64 ký tự, không chứa ký tự điều khiển hay khoảng trắng ở hai đầu.")
        if role not in ROLES:
            raise DashboardError("Vai trò phải là viewer, reviewer hoặc admin.")
        encoded = hash_password(password)
        with self.connect(write=True) as conn:
            try:
                cursor = conn.execute("INSERT INTO dashboard_users(username,password_hash,role,created_at,updated_at) VALUES(?,?,?,?,?)",
                                      (username, encoded, role, _stamp(), _stamp()))
            except sqlite3.IntegrityError:
                raise DashboardError("Tên tài khoản đã tồn tại.") from None
            self._audit_row(conn, actor or {"username": "cli", "role": "admin"}, "user_add", username, {"role": role}, client)
            return dict(conn.execute(f"SELECT {PUBLIC_USER} FROM dashboard_users WHERE id=?", (cursor.lastrowid,)).fetchone())

    def change(self, username, action, value=None, *, actor=None, client="cli"):
        if action not in ("set-role", "disable", "enable", "reset-password"):
            raise DashboardError("Thao tác tài khoản không hợp lệ.")
        if action == "set-role" and value not in ROLES:
            raise DashboardError("Vai trò phải là viewer, reviewer hoặc admin.")
        encoded = hash_password(value) if action == "reset-password" else None
        with self.connect(write=True) as conn:
            user = conn.execute("SELECT * FROM dashboard_users WHERE username=?", (username,)).fetchone()
            if user is None:
                raise DashboardError("Không tìm thấy tài khoản.", "not_found", 404)
            if (user["role"] == "admin" and not user["disabled"]
                    and (action == "disable" or action == "set-role" and value != "admin")
                    and conn.execute("SELECT COUNT(*) FROM dashboard_users WHERE role='admin' AND disabled=0").fetchone()[0] <= 1):
                raise DashboardError("Không thể vô hiệu hóa hoặc hạ quyền admin hoạt động cuối cùng.", "last_admin", 409)
            column, changed = {"set-role": ("role", value), "disable": ("disabled", 1),
                               "enable": ("disabled", 0), "reset-password": ("password_hash", encoded)}[action]
            conn.execute(f"UPDATE dashboard_users SET {column}=?,updated_at=? WHERE id=?", (changed, _stamp(), user["id"]))
            if action in ("disable", "reset-password"):
                conn.execute("DELETE FROM dashboard_sessions WHERE user_id=?", (user["id"],))
            self._audit_row(conn, actor or {"username": "cli", "role": "admin"}, "user_" + action.replace("-", "_"),
                            user["username"], {"role": value} if action == "set-role" else {}, client)
            return dict(conn.execute(f"SELECT {PUBLIC_USER} FROM dashboard_users WHERE id=?", (user["id"],)).fetchone())

    def new_session(self, user):
        token = _ds().secrets.token_urlsafe(32)
        now = _ds().time.time()
        with self.connect(write=True) as conn:
            # Recheck credentials under the write lock: a concurrent reset/disable
            # must not leave a new usable session from old credentials.
            current = conn.execute("SELECT password_hash,disabled FROM dashboard_users WHERE id=?", (user["id"],)).fetchone()
            if not current or current["disabled"] or current["password_hash"] != user["password_hash"]:
                raise DashboardError("Thông tin đăng nhập không hợp lệ.", "unauthorized", 401)
            conn.execute("INSERT INTO dashboard_sessions VALUES(?,?,?,?,?)",
                         (hashlib.sha256(token.encode()).hexdigest(), user["id"], now, now, now + ABSOLUTE_SECONDS))
        return token

    def session(self, token):
        if not token or len(token) > 128:
            return None
        digest = hashlib.sha256(token.encode()).hexdigest()
        now = _ds().time.time()
        with self.connect(write=True) as conn:
            row = conn.execute("SELECT u.id,u.username,u.role,u.disabled,s.created_at,s.last_seen_at,s.expires_at "
                               "FROM dashboard_sessions s JOIN dashboard_users u ON u.id=s.user_id WHERE token_sha256=?", (digest,)).fetchone()
            if row is None:
                return None
            if row["disabled"] or now >= row["expires_at"] or now - row["created_at"] >= ABSOLUTE_SECONDS or now - row["last_seen_at"] >= IDLE_SECONDS:
                conn.execute("DELETE FROM dashboard_sessions WHERE token_sha256=?", (digest,))
                return None
            conn.execute("UPDATE dashboard_sessions SET last_seen_at=? WHERE token_sha256=?", (now, digest))
            return {key: row[key] for key in ("id", "username", "role")}

    def logout(self, token):
        with self.connect(write=True) as conn:
            conn.execute("DELETE FROM dashboard_sessions WHERE token_sha256=?", (hashlib.sha256(token.encode()).hexdigest(),))


class AccountsMixin:
    @property
    def accounts_enabled(self):
        return self._accounts.enabled()

    def _audit(self, request, action, target="", detail=None):
        actor = getattr(request, "dashboard_user", None) or {"username": "legacy", "role": "admin"}
        self._accounts.audit(actor, action, target, detail, request.client_address[0])
