"""Loopback-only, read-only browsing and explicitly submitted local CLI jobs.

No Telegram/model modules are imported while browsing. Only this module owns its
child processes; database browsing deliberately does not use storage.Database,
whose constructor migrates schemas. The web UI is not a remote administration API.
"""
from __future__ import annotations

from collections import deque
from contextlib import closing, contextmanager, suppress
from datetime import date, datetime, timedelta, timezone
import hashlib
import importlib.util
import ipaddress
import json
import mimetypes
import math
import os
from pathlib import Path
import queue
import re
import secrets
import signal
import shutil
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, unquote, urlsplit
import uuid
import webbrowser

from .message_parts import attach_message_parts, message_kinds
from .incitement import FLAGGED_LABELS, LABELS_VI, THRESHOLD_SUSPICIOUS
from .time_range import parse_boundary
from .paths import DATA_DIR, JSON_DIR, MEDIA_DIR, PROJECT_ROOT, SESSIONS_DIR
from .private_io import write_private_json
from .storage import APPLICATION_ID, DEFAULT_DB, Database, search_text

STATIC_DIR = Path(__file__).with_name("dashboard")
MAX_BODY = 65536
IMAGE_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp", ".gif": "image/gif"}
VIDEO_TYPES = {".mp4": "video/mp4", ".m4v": "video/mp4", ".webm": "video/webm", ".mov": "video/quicktime", ".mkv": "video/x-matroska", ".avi": "video/x-msvideo", ".mpeg": "video/mpeg", ".mpg": "video/mpeg", ".3gp": "video/3gpp", ".ts": "video/mp2t"}
IMAGE_OCR_TYPES = {ext: IMAGE_TYPES[ext] for ext in (".jpg", ".jpeg", ".png", ".webp")}
MEDIA_TYPES = {**IMAGE_TYPES, **VIDEO_TYPES}

# entities also holds search candidates, profiles and relationship metadata.
# A source belongs to the collected list only once collection data exists.
_COLLECTED_SOURCE_SQL = """(
    EXISTS (SELECT 1 FROM messages collected WHERE collected.entity_id=e.id)
    OR EXISTS (SELECT 1 FROM group_summaries collected_summary WHERE collected_summary.entity_id=e.id)
)"""

def preview_dir() -> Path:
    return MEDIA_DIR / "previews"
_CDN_VIDEO = re.compile(r'<video[^>]+src="(https://cdn\d?\.telesco\.pe/[^"]+\.mp4[^"]*)"')
_CDN_IMAGE = re.compile(r'(https://cdn\d?\.telesco\.pe/file/[^"\'\s<>()]+\.(?:jpg|jpeg|png)[^"\'\s<>()]*)')
_PHOTO_ELEMENT = re.compile(r'<(?:a|div)\b[^>]*\bclass=["\'][^"\']*\btgme_widget_message_photo_wrap\b[^"\']*["\'][^>]*>', re.I)


def _preview_name(url: str, suffix: str) -> str:
    return hashlib.sha256(url.encode("utf-8")).hexdigest()[:32] + suffix
TERMINAL = {"succeeded", "failed", "cancelled"}
LONG_JOB_KINDS = {"watch"}
LANE_WORKERS = {"short": 1, "long": 2}
CANCEL_GRACE_SECONDS = 3
WATCH_CANCEL_GRACE_SECONDS = 20
TERMINATE_GRACE_SECONDS = 2
KILL_GRACE_SECONDS = 2
WORKER_POLL_SECONDS = 0.5
CSP = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self'; img-src 'self'; media-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"


class DashboardError(ValueError):
    def __init__(self, message, code="invalid_input", status=400):
        super().__init__(message)
        self.code, self.status = code, status


def _now():
    return datetime.now(timezone.utc).isoformat()


def is_wsl() -> bool:
    try:
        return "microsoft" in Path("/proc/version").read_text(encoding="utf-8", errors="ignore").lower()
    except OSError:
        return False


def loopback_client(address: str) -> bool:
    """True khi kết nối đến từ chính máy này — local vẫn mở như bản gốc, không cần khóa."""
    try:
        return ipaddress.ip_address(str(address)).is_loopback
    except ValueError:
        return False


def lan_addresses() -> set[str]:
    """IPv4 không-loopback dùng để in link LAN và cho phép Host header."""
    addresses: set[str] = set()
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(("8.8.8.8", 80))       # chỉ chọn tuyến, không gửi gói
        addresses.add(probe.getsockname()[0])
    except OSError:
        pass
    finally:
        probe.close()
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            addresses.add(info[4][0])
    except OSError:
        pass
    return {address for address in addresses if not address.startswith("127.")}




class JobStore:
    """Lưu lịch sử tác vụ dashboard trong một SQLite riêng (bền qua lần chạy server)."""

    SCHEMA = """
    CREATE TABLE IF NOT EXISTS dashboard_jobs (
        id TEXT PRIMARY KEY, kind TEXT NOT NULL, status TEXT NOT NULL,
        created_at TEXT NOT NULL, started_at TEXT, ended_at TEXT,
        exit_code INTEGER, params_json TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS dashboard_job_logs (
        job_id TEXT NOT NULL REFERENCES dashboard_jobs(id) ON DELETE CASCADE,
        seq INTEGER NOT NULL, at TEXT NOT NULL, line TEXT NOT NULL,
        PRIMARY KEY(job_id, seq)
    );
    CREATE INDEX IF NOT EXISTS idx_dashboard_jobs_created ON dashboard_jobs(created_at);
    """

    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path = path
        self._lock = threading.Lock()
        self.conn = sqlite3.connect(path, timeout=10, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        with self._lock:
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.execute("PRAGMA synchronous=NORMAL")
            self.conn.executescript(self.SCHEMA)
            self.conn.commit()
        os.chmod(path, 0o600)

    def record(self, job: dict) -> None:
        with self._lock:
            self.conn.execute(
                "INSERT OR REPLACE INTO dashboard_jobs VALUES(?,?,?,?,?,?,?,?)",
                (job["id"], job["kind"], job["status"], job["created_at"], job["started_at"],
                 job["ended_at"], job["exit_code"], json.dumps(job["params"], ensure_ascii=False)))
            self.conn.commit()

    def update(self, job: dict) -> None:
        with self._lock:
            self.conn.execute(
                "UPDATE dashboard_jobs SET status=?, started_at=?, ended_at=?, exit_code=? WHERE id=?",
                (job["status"], job["started_at"], job["ended_at"], job["exit_code"], job["id"]))
            self.conn.commit()

    def append(self, job_id: str, line: str) -> None:
        with self._lock:
            row = self.conn.execute("SELECT COALESCE(MAX(seq),0)+1 FROM dashboard_job_logs WHERE job_id=?",
                                    (job_id,)).fetchone()
            self.conn.execute("INSERT INTO dashboard_job_logs VALUES(?,?,?,?)",
                              (job_id, row[0], _now(), line[:4000]))
            self.conn.commit()

    def logs(self, job_id: str, limit: int = 500) -> list[str]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT line FROM dashboard_job_logs WHERE job_id=? ORDER BY seq DESC LIMIT ?",
                (job_id, max(1, min(int(limit), 5000)))).fetchall()
        return [row[0] for row in reversed(rows)]

    def recent(self, limit: int = 40, log_limit: int = 100) -> list[dict]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM dashboard_jobs ORDER BY created_at DESC LIMIT ?",
                (max(1, min(int(limit), 200)),)).fetchall()
        jobs = []
        for row in rows:
            try:
                params = json.loads(row["params_json"])
            except (TypeError, ValueError):
                params = {}
            jobs.append({"id": row["id"], "kind": row["kind"], "status": row["status"],
                         "created_at": row["created_at"], "started_at": row["started_at"],
                         "ended_at": row["ended_at"], "exit_code": row["exit_code"],
                         "params": params if isinstance(params, dict) else {},
                         "logs": self.logs(row["id"], log_limit)})
        return jobs

    def prune(self, keep: int = 500) -> None:
        with self._lock:
            self.conn.execute(
                "DELETE FROM dashboard_jobs WHERE id NOT IN (SELECT id FROM dashboard_jobs ORDER BY created_at DESC LIMIT ?)",
                (max(1, int(keep)),))
            self.conn.commit()

    def close(self) -> None:
        with self._lock:
            try:
                self.conn.close()
            except sqlite3.Error:
                pass



def _text(value, name, maximum=256, required=False):
    if not isinstance(value, str) or len(value) > maximum or any(ord(c) < 32 and c not in "\n\r\t" for c in value):
        raise DashboardError(f"{name}: chuỗi không hợp lệ hoặc quá dài.")
    value = value.strip()
    if required and not value:
        raise DashboardError(f"Cần nhập {name}.")
    return value


def _number_text(value: float) -> str:
    """Số thực gọn cho argv: 5 thay vì 5.0, 2.5 giữ nguyên."""
    return str(int(value)) if float(value).is_integer() else str(value)


def _integer(value, name, low, high):
    if type(value) is not int or not low <= value <= high:
        raise DashboardError(f"{name} phải là số nguyên từ {low} đến {high}.")
    return value


def _boolean(value, name):
    if type(value) is not bool:
        raise DashboardError(f"{name} phải là boolean.")
    return value


_LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost"}


def _is_loopback_host(host):
    host = (host or "").lower().strip("[]")
    return host in _LOOPBACK_HOSTS or host.startswith("127.")


def _vision_endpoint(raw):
    text = _text(raw, "vision endpoint", 400, True)
    parsed = urlsplit(text)
    if (parsed.scheme not in ("http", "https") or not parsed.hostname
            or parsed.username or parsed.password or parsed.query or parsed.fragment):
        raise DashboardError("Endpoint thị giác phải là http(s)://host/đường-dẫn, không kèm userinfo, query hay fragment.")
    if parsed.scheme == "http" and not _is_loopback_host(parsed.hostname):
        raise DashboardError("Chỉ dùng HTTP cho endpoint loopback; endpoint thị giác từ xa phải dùng HTTPS.")
    return text


def _vision_model_name(raw):
    text = _text(raw, "vision model", 200, True)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,199}", text):
        raise DashboardError("Tên model thị giác chứa ký tự không hợp lệ.")
    return text


def _secret_key(raw, name):
    key = _text(raw, name, 512, True)
    if any(not 33 <= ord(c) <= 126 for c in key):
        raise DashboardError(f"{name} chỉ nhận ký tự ASCII hiển thị.")
    return key


def _json(raw, fallback=None):
    if not isinstance(raw, str) or len(raw) > 2 * 1024 * 1024:
        return fallback
    try:
        return json.loads(raw)
    except (ValueError, TypeError, RecursionError):
        return fallback


def _safe_url(value):
    if not isinstance(value, str) or len(value) > 2048:
        return None
    try:
        p = urlsplit(value)
        return value if p.scheme in ("http", "https") and p.hostname in ("t.me", "telegram.me", "www.t.me") and not p.username and not p.password else None
    except ValueError:
        return None


def _public_value(value, depth=0):
    """Bound public model evidence; never serialize arbitrary source/options JSON."""
    if depth > 8:
        return None
    if isinstance(value, str):
        return value[:16000]
    if type(value) is float and not math.isfinite(value):
        return None
    if value is None or type(value) in (bool, int, float):
        return value
    if isinstance(value, list):
        return [_public_value(v, depth + 1) for v in value[:200]]
    if isinstance(value, dict):
        return {str(k)[:80]: _public_value(v, depth + 1) for k, v in list(value.items())[:100]
                if not re.search(r"key|token|credential|authorization|secret|password|path|source_json|options", str(k), re.I)}
    return None


def _secrets_path():
    """Private local file holding dashboard-entered keys (0600, git-ignored, plaintext)."""
    return JSON_DIR / "dashboard_secrets.json"



def _write_private_json(path: Path, payload: dict) -> None:
    """Ghi JSON nguyên tử, mode 0600, không theo symlink (cùng kiểu dashboard_secrets.json)."""
    try:
        write_private_json(path, payload, indent=2)
    except OSError as exc:
        raise DashboardError(f"Không ghi được file cấu hình cục bộ: {exc.strerror or 'lỗi IO'}") from None


def _api_config_path() -> Path:
    return JSON_DIR / "tg_api.json"


def _api_credentials() -> tuple[int | None, str | None]:
    """api_id/api_hash từ file CLI dùng chung (json_folder/tg_api.json) hoặc biến môi trường."""
    api_id = os.environ.get("TG_API_ID")
    api_hash = os.environ.get("TG_API_HASH")
    path = _api_config_path()
    try:
        if path.is_file() and not path.is_symlink():
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                api_id = api_id or data.get("api_id")
                api_hash = api_hash or data.get("api_hash")
    except (OSError, ValueError):
        pass
    try:
        identifier = int(api_id)
    except (TypeError, ValueError):
        identifier = None
    if identifier is not None and not 1 <= identifier <= 2_147_483_647:
        identifier = None
    digest = api_hash.strip().lower() if isinstance(api_hash, str) else None
    if not digest or not re.fullmatch(r"[0-9a-f]{32}", digest):
        digest = None
    if identifier is None or digest is None:
        return None, None
    return identifier, digest


class DashboardApp:
    def __init__(self, db_path=DEFAULT_DB, share_key=None):
        self.db_path = Path(db_path).expanduser().absolute()
        self._share_key = share_key
        self._access_token = secrets.token_urlsafe(32) if share_key else None
        self._login_failures = {}
        self._login_lock = threading.RLock()
        self._jobs = {}
        self._queues = {lane: queue.Queue(maxsize=8) for lane in LANE_WORKERS}
        self._lock = threading.RLock()
        self._workers = {lane: [] for lane in LANE_WORKERS}
        self._closed = False
        self._jev_key = None
        self._vision_key = None
        self._vision_model = None
        self._vision_provider = None
        self._vision_url = None
        self._redactions = set()
        self._processes = {}
        self._cancelled = set()
        self._store = None
        self._watches = None  # Loaded on first watch request; browsing never starts collection.
        self._open_store()
        self._load_secrets()

    def _open_store(self):
        """Mở kho nhật ký tác vụ bền; lỗi kho không được làm hỏng dashboard."""
        try:
            store = JobStore(DATA_DIR / "dashboard.sqlite3")
            store.prune(500)
            for record in reversed(store.recent(40, log_limit=200)):
                job = dict(record)
                job["logs"] = deque(job.get("logs") or [], maxlen=200)
                job["_argv"] = None
                job["_db"] = None
                job["_drained"] = True
                self._jobs[job["id"]] = job
            self._store = store
        except (sqlite3.Error, OSError) as exc:
            self._store = None
            print(f"[!] Không mở được kho nhật ký tác vụ: {exc}", file=sys.stderr)

    def _load_secrets(self):
        """Restore keys saved by `settings`; a malformed file is ignored, never deleted."""
        try:
            data = json.loads(_secrets_path().read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeDecodeError):
            return
        if not isinstance(data, dict):
            return
        try:
            self._jev_key = _secret_key(data.get("jev_key"), "jev")
        except DashboardError:
            pass
        vision = data.get("vision")
        if not isinstance(vision, dict):
            return
        if vision.get("provider") in ("gemini", "openai"):
            self._vision_provider = vision["provider"]
        try:
            self._vision_model = _vision_model_name(vision["model"])
        except (KeyError, DashboardError):
            pass
        if self._vision_provider != "gemini":
            try:
                self._vision_url = _vision_endpoint(vision["url"])
            except (KeyError, DashboardError):
                pass
        try:
            key = _secret_key(vision["key"], "Khóa thị giác")
        except (KeyError, DashboardError):
            key = None
        if key:
            self._vision_key = key
            self._redactions.add(key)

    def _save_secrets(self):
        """Persist the current keys so restarting the dashboard keeps them.

        The file is plaintext, mode 0600, inside `json_folder/` (git-ignored) — same
        practical model as `json_folder/tg_api.json`, not encryption at rest.
        """
        payload = {}
        if self._jev_key:
            payload["jev_key"] = self._jev_key
        vision = {"provider": self._vision_provider, "model": self._vision_model,
                  "url": None if self._vision_provider == "gemini" else self._vision_url,
                  "key": self._vision_key}
        vision = {name: value for name, value in vision.items() if value}
        if vision:
            payload["vision"] = vision
        path = _secrets_path()
        if not payload:
            try:
                path.unlink()
            except FileNotFoundError:
                pass
            except OSError as exc:
                raise DashboardError(f"Không xoá được file cấu hình cục bộ: {exc.strerror or 'lỗi IO'}") from None
            return
        try:
            write_private_json(path, payload, indent=None)
        except OSError as exc:
            raise DashboardError(f"Không ghi được file cấu hình cục bộ: {exc.strerror or 'lỗi IO'}") from None

    @staticmethod
    def _is_database(path):
        try:
            if path.is_symlink() or not path.is_file():
                return False
            with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as conn:
                return conn.execute("PRAGMA application_id").fetchone()[0] == APPLICATION_ID
        except (OSError, sqlite3.Error):
            return False

    def databases(self):
        candidates = {}
        if DATA_DIR.is_dir() and not DATA_DIR.is_symlink():
            for path in sorted(DATA_DIR.glob("*.sqlite3"))[:200]:
                if "backup" not in path.name.lower() and path.resolve().parent == DATA_DIR.resolve() and self._is_database(path):
                    candidates[path.name] = path
        # An explicitly supplied test/custom DB is the only exception to DATA_DIR.
        if ("backup" not in self.db_path.name.lower() and self.db_path.suffix == ".sqlite3"
                and not (self.db_path.parent == DATA_DIR and DATA_DIR.is_symlink()) and self._is_database(self.db_path)):
            candidates[self.db_path.name] = self.db_path
        return candidates

    def database_path(self, name=None):
        name = self.db_path.name if not name else _text(name, "database", 160, True)
        if Path(name).name != name or "/" in name or "\\" in name or not name.endswith(".sqlite3") or "backup" in name.lower():
            raise DashboardError("Chỉ chọn tên database ứng dụng trong danh sách.", "invalid_database")
        path = self.databases().get(name)
        if path is None:
            if name == self.db_path.name and not self.db_path.exists():
                raise DashboardError("Database chưa tồn tại. Hãy khởi tạo bằng CLI hoặc chọn database đã có; dashboard không tự tạo dữ liệu.", "database_missing", 409)
            raise DashboardError("Database không hợp lệ hoặc không thuộc ứng dụng.", "invalid_database", 404)
        return path

    @contextmanager
    def read_db(self, name=None):
        path = self.database_path(name)
        conn = None
        try:
            conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=3)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA query_only=ON")
            if conn.execute("PRAGMA application_id").fetchone()[0] != APPLICATION_ID:
                raise DashboardError("Database không thuộc ứng dụng.", "invalid_database", 409)
            yield conn
        except sqlite3.Error:
            raise DashboardError("Không đọc được database hoặc schema chưa được hỗ trợ. Hãy kiểm tra bằng CLI.", "database_unavailable", 409) from None
        finally:
            if conn is not None:
                conn.close()

    @staticmethod
    def _tables(conn):
        return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}

    @staticmethod
    def _messages_fts_available(conn):
        if "messages_fts" not in DashboardApp._tables(conn):
            return False
        try:
            # Preparing the query also checks that this reader's SQLite can
            # load FTS5/trigram. Never migrate or write through the dashboard.
            conn.execute("SELECT rowid FROM messages_fts WHERE messages_fts MATCH ? LIMIT 0", ('"probe"',))
        except sqlite3.OperationalError:
            return False
        return True

    @staticmethod
    def _message_select(conn):
        tables = DashboardApp._tables(conn)
        # Schema v7's (message_id, run_id) index makes the correlated MAX a
        # covering index lookup; retain this query for older read-only schemas.
        classification = "NULL AS label,NULL AS classification_model,NULL AS classification_status,0 AS classification_stale"
        join = ""
        if "message_classifications" in tables:
            classification = "c.label,c.model AS classification_model,c.status AS classification_status,CASE WHEN c.id IS NOT NULL AND c.input_text<>m.text THEN 1 ELSE 0 END AS classification_stale"
            join = " LEFT JOIN message_classifications c ON c.id=(SELECT MAX(c2.id) FROM message_classifications c2 WHERE c2.message_row_id=m.id)"
        return """SELECT m.id,COALESCE(NULLIF(e.title,''),e.username,'') AS channel,e.username,
            substr(m.text,1,16000) AS text,m.message_id,m.posted_at,m.collected_at,
            a.score,a.level,a.category AS heuristic_category,""" + classification + """,
            CASE WHEN instr(m.record_json,'"video"')>0 THEN 1 ELSE 0 END AS has_video,
            CASE WHEN instr(m.record_json,'"photo"')>0 OR instr(m.record_json,'"image"')>0 THEN 1 ELSE 0 END AS has_photo,
            m.url,e.namespace,e.kind AS entity_kind,
            CASE WHEN json_valid(m.record_json) THEN NULLIF(json_extract(m.record_json,'$.author'),'') END AS message_author
            FROM messages m JOIN entities e ON e.id=m.entity_id
            LEFT JOIN analyses a ON a.message_id=m.id AND a.run_id=(SELECT MAX(a2.run_id) FROM analyses a2 WHERE a2.message_id=m.id)""" + join

    @staticmethod
    def _message_id_select(conn):
        """Same joins as the page query but only the message id, for select-all."""
        tables = DashboardApp._tables(conn)
        join = ""
        if "message_classifications" in tables:
            join = " LEFT JOIN message_classifications c ON c.id=(SELECT MAX(c2.id) FROM message_classifications c2 WHERE c2.message_row_id=m.id)"
        return """SELECT m.id FROM messages m JOIN entities e ON e.id=m.entity_id
            LEFT JOIN analyses a ON a.message_id=m.id AND a.run_id=(SELECT MAX(a2.run_id) FROM analyses a2 WHERE a2.message_id=m.id)""" + join

    def _message_filters(self, conn, query="", label="", level="", username="", ids="", source="", base=None, kind=""):
        """Build the shared WHERE clause so page rows and selection ids never drift."""
        query = _text(query, "từ khoá", 256)
        label = _text(label, "nhãn", 80)
        level = _text(level, "mức độ", 80)
        base = base or self._message_select(conn)
        folded = search_text(query)
        where, args = [], []
        # NUL terminates FTS5's query parser even inside a quoted phrase. Keep
        # controls on the literal substring path, preserving legacy semantics.
        if (len(folded) >= 3 and not any(unicodedata.category(c) == "Cc" for c in folded)
                and self._messages_fts_available(conn)):
            where.append("""m.id IN (SELECT rowid FROM messages_fts WHERE messages_fts MATCH ?
                UNION SELECT id FROM messages WHERE instr(search_text,char(0))>0)""")
            # FTS folds some Unicode characters beyond Python's lower() (e.g.
            # final sigma). Check only the indexed candidates for exact parity.
            where.append("instr(m.search_text,?)>0")
            args.extend(['"' + folded.replace('"', '""') + '"', folded])
        elif folded:
            where.append("instr(m.search_text,?)>0")
            args.append(folded)
        username = _text(username, "nguồn", 256).lstrip("@")
        if username:
            where.append("(e.username=? COLLATE NOCASE OR e.title=? COLLATE NOCASE)")
            args.extend([username, username])
        source = _text(source, "nguồn", 20).strip()
        if source:
            if not re.fullmatch(r"[1-9][0-9]{0,12}", source):
                raise DashboardError("Nguồn phải là ID số nguyên dương.")
            where.append("e.id=?")
            args.append(int(source))
        if label:
            if "message_classifications" not in self._tables(conn):
                where.append("1=1" if label == "unclassified" else "1=0")
            elif label == "unclassified":
                where.append("(c.id IS NULL OR c.status!='success' OR c.input_text<>m.text)")
            elif label in ("error", "skipped"):
                where.append("c.status=?")
                args.append(label)
            else:
                where.append("c.label=? AND c.status='success' AND c.input_text=m.text")
                args.append(label)
        if level:
            where.append("a.level=?")
            args.append(level)
        kind = _text(kind, "loại tin nhắn", 10).strip()
        if kind:
            if kind == "text":
                where.append("trim(coalesce(m.text,''))<>''")
            elif kind == "image":
                where.append("(instr(m.record_json,'\"photo\"')>0 OR instr(m.record_json,'\"image\"')>0)")
            elif kind == "video":
                where.append("instr(m.record_json,'\"video\"')>0")
            else:
                raise DashboardError("Loại tin nhắn phải là text, image hoặc video.")
        if ids:
            wanted = []
            for token in str(ids).split(","):
                token = token.strip()
                if not token:
                    continue
                if not re.fullmatch(r"[1-9][0-9]{0,12}", token):
                    raise DashboardError("ids chỉ nhận danh sách ID số nguyên dương, phân cách dấu phẩy.")
                wanted.append(int(token))
            if not wanted or len(wanted) > 100:
                raise DashboardError("ids cần từ 1 đến 100 ID.")
            where.append("m.id IN (" + ",".join("?" * len(wanted)) + ")")
            args.extend(wanted)
        return base + (" WHERE " + " AND ".join(where) if where else ""), args

    def messages(self, conn, query="", label="", level="", limit=20, offset=0, username="", ids="", source="", kind=""):
        _integer(limit, "limit", 1, 100)
        _integer(offset, "offset", 0, 10000000)
        sql, args = self._message_filters(conn, query, label, level, username, ids, source, kind=kind)
        total = conn.execute("SELECT COUNT(*) FROM (" + sql + ")", args).fetchone()[0]
        rows = [dict(r) for r in conn.execute(sql + " ORDER BY m.posted_at DESC,m.id DESC LIMIT ? OFFSET ?", [*args, limit, offset])]
        for row in rows:
            row["url"] = _safe_url(row["url"])
            row["classification_stale"] = bool(row["classification_stale"])
            author = row.pop("message_author", "") or ""
            entity_kind = row.pop("entity_kind", "") or ""
            # Channels post as themselves; groups need a real sender or nothing.
            row["sender"] = author or (row["channel"] if entity_kind in ("channel", "bot") else "")
        attach_message_parts(conn, rows)
        sources = [dict(r) for r in conn.execute(
            """SELECT e.id,COALESCE(NULLIF(e.title,''),e.username,'') AS title,e.username,e.kind
               FROM entities e WHERE EXISTS(SELECT 1 FROM messages m WHERE m.entity_id=e.id)
               ORDER BY title COLLATE NOCASE,e.id LIMIT 1001""")]
        return {"items": rows, "total": total, "limit": limit, "offset": offset,
                "sources": sources[:1000], "sources_truncated": len(sources) > 1000}

    def message_ids(self, conn, query="", label="", level="", username="", ids="", source="", limit=5000, kind=""):
        """Select every message matching the filters, capped so one click stays bounded."""
        sql, args = self._message_filters(conn, query, label, level, username, ids, source, self._message_id_select(conn), kind)
        total = conn.execute("SELECT COUNT(*) FROM (" + sql + ")", args).fetchone()[0]
        rows = conn.execute(sql + " ORDER BY m.posted_at DESC,m.id DESC LIMIT ?", [*args, limit + 1]).fetchall()
        wanted = [int(row[0]) for row in rows[:limit]]
        return {"ids": wanted, "total": total, "truncated": len(rows) > limit}

    @staticmethod
    def _message_attachment(conn, message_id, kind=None):
        _integer(message_id, "message_id", 1, 2**62)
        if kind is not None and kind not in ("image", "video"):
            raise DashboardError("part_type chỉ nhận image hoặc video.")
        row = conn.execute("SELECT url,record_json FROM messages WHERE id=?", (message_id,)).fetchone()
        if row is None:
            raise DashboardError("Không tìm thấy tin nhắn.", "not_found", 404)
        kinds = message_kinds(_json(row["record_json"], {}))
        if not kinds or (kind is not None and kind not in kinds):
            raise DashboardError("Tin nhắn không khai báo phần ảnh/video đã chọn.", "no_media", 404)
        selected = kind or ("video" if "video" in kinds else "image")
        page = _safe_url(row["url"])
        parsed = urlsplit(page) if page else None
        if not parsed or not re.fullmatch(r"/[A-Za-z][A-Za-z0-9_]{0,31}/[1-9][0-9]*/?", parsed.path):
            raise DashboardError("Chỉ trích xuất bài Telegram công khai có liên kết tới đúng tin nhắn.", "media_unavailable", 404)
        page = "https://t.me" + parsed.path.rstrip("/")
        return selected, page

    def _message_preview_path(self, page, kind):
        target = preview_dir() / _preview_name(page, ".mp4" if kind == "video" else ".jpg")
        # Validate parents even before the cache file exists; never download through
        # a symlinked preview directory or replace a cached symlink silently.
        try:
            self.media_path(target.relative_to(MEDIA_DIR).as_posix(), VIDEO_TYPES if kind == "video" else IMAGE_OCR_TYPES)
        except DashboardError as exc:
            if exc.code != "not_found":
                raise
        return target

    def message_media(self, conn, message_id: int, kind=None):
        """Ảnh/video công khai của một tin: tải qua trang embed t.me và cache lại.

        Chỉ nhận URL CDN của Telegram (telesco.pe). Không có file cục bộ thì trả
        404 để giao diện hiện nhãn thay vì bịa nội dung.
        """
        requested = kind
        kind, page = self._message_attachment(conn, message_id, kind)
        target = self._message_preview_path(page, kind)
        result_kind = "photo" if requested is None and kind == "image" else kind
        ref = self._media_ref(target.relative_to(MEDIA_DIR).as_posix(), VIDEO_TYPES if kind == "video" else IMAGE_TYPES)
        if target.is_file() and ref:
            return {"kind": result_kind, "url": ref, "cached": True}
        try:
            html = self._fetch_text(page + "?embed=1", limit=2 * 1024 * 1024, timeout=15)
            source = None
            if kind == "video":
                match = _CDN_VIDEO.search(html)
                source = match.group(1) if match else None
            else:
                # Mixed embeds expose video posters and avatars before photos.
                # Never feed those unrelated images into the image part's OCR.
                for photo in _PHOTO_ELEMENT.finditer(html):
                    match = _CDN_IMAGE.search(photo.group(0))
                    if match:
                        source = match.group(1)
                        break
            if not source:
                raise DashboardError("Không thấy ảnh/video công khai trong bài viết.", "media_unavailable", 404)
            self._download_preview(source, target)
        except DashboardError:
            raise
        except (urllib.error.URLError, OSError, ValueError):
            raise DashboardError("Không tải được ảnh/video từ Telegram.", "media_unavailable", 404) from None
        ref = self._media_ref(target.relative_to(MEDIA_DIR).as_posix(), VIDEO_TYPES if kind == "video" else IMAGE_TYPES)
        if not ref:
            raise DashboardError("Không tải được ảnh/video từ Telegram.", "media_unavailable", 404)
        return {"kind": result_kind, "url": ref, "cached": False}

    @staticmethod
    def _fetch_text(url: str, *, limit: int, timeout: int) -> str:
        request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 Telegram OSINT dashboard"})
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read(limit).decode("utf-8", "replace")

    @staticmethod
    def _download_preview(source: str, target: Path) -> None:
        parsed = urllib.parse.urlparse(source)
        if parsed.scheme != "https" or not parsed.hostname or not parsed.hostname.endswith(".telesco.pe"):
            raise ValueError("unexpected media host")
        suffix = target.suffix.lower()
        limit = 40 * 1024 * 1024 if suffix == ".mp4" else 12 * 1024 * 1024
        preview_dir().mkdir(parents=True, exist_ok=True, mode=0o700)
        request = urllib.request.Request(source, headers={"User-Agent": "Mozilla/5.0 Telegram OSINT dashboard"})
        with urllib.request.urlopen(request, timeout=20) as response:
            data = response.read(limit + 1)
        if not data or len(data) > limit:
            raise ValueError("media too large")
        if suffix == ".mp4":
            if b"ftyp" not in data[:64]:
                raise ValueError("not an mp4")
        elif not (data.startswith(b"\xff\xd8") or data.startswith(b"\x89PNG")):
            raise ValueError("not an image")
        temporary = target.with_name(target.name + ".part")
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, target)
        except BaseException:
            with suppress(OSError):
                os.unlink(temporary)
            raise

    def message_detail(self, conn, message_id):
        row = conn.execute(self._message_select(conn) + " WHERE m.id=?", (message_id,)).fetchone()
        if row is None:
            raise DashboardError("Không tìm thấy tin nhắn.", "not_found", 404)
        message = dict(row)
        message["versions_count"] = conn.execute("SELECT COUNT(*) FROM message_versions WHERE message_id=?", (message_id,)).fetchone()[0] if "message_versions" in self._tables(conn) else 0
        message["url"] = _safe_url(message["url"])
        message["classification_stale"] = bool(message["classification_stale"])
        attach_message_parts(conn, [message])
        entity = dict(conn.execute("SELECT e.id,e.username,e.title,e.kind,e.namespace,e.peer_type,e.telegram_id,e.first_seen,e.last_seen FROM entities e JOIN messages m ON e.id=m.entity_id WHERE m.id=?", (message_id,)).fetchone())
        analyses = []
        for raw in conn.execute(
                "SELECT run_id,score,level,category,analyzer_version,analysis_json FROM analyses "
                "WHERE message_id=? ORDER BY run_id DESC LIMIT 100", (message_id,)):
            item = {key: raw[key] for key in ("run_id", "score", "level", "category", "analyzer_version")}
            try:
                detail = json.loads(raw["analysis_json"] or "{}")
            except (TypeError, ValueError):
                detail = {}
            if not isinstance(detail, dict):
                detail = {}
            item["summary"] = str(detail.get("summary") or "")[:400]
            item["context"] = str(detail.get("context") or "")[:40]
            item["requires_review"] = bool(detail.get("requires_review"))
            item["rubric_version"] = str(detail.get("rubric_version") or "")[:80]
            item["category_vi"] = str(
                detail.get("incitement_category_vi") or detail.get("scam_category_vi") or ""
            )[:80]
            signals = []
            for signal in detail.get("signals") or []:
                if not isinstance(signal, dict):
                    continue
                points = signal.get("points")
                matched = [str(term)[:80] for term in signal.get("matched") or [] if isinstance(term, str)]
                signals.append({
                    "label": str(signal.get("label_vi") or signal.get("label") or "")[:80],
                    "points": points if isinstance(points, (int, float)) and not isinstance(points, bool) else None,
                    "matched": matched[:6],
                })
            item["signals"] = signals[:10]
            analyses.append(item)
        classifications = []
        if "message_classifications" in self._tables(conn):
            current = conn.execute("SELECT text FROM messages WHERE id=?", (message_id,)).fetchone()[0]
            for r in conn.execute("SELECT id,created_at,model,provider,status,label,error_code,substr(input_text,1,16000) AS input_text,input_sha256 FROM message_classifications WHERE message_row_id=? ORDER BY id DESC LIMIT 100", (message_id,)):
                item = dict(r)
                item["stale"] = item["input_sha256"] != hashlib.sha256(current.encode()).hexdigest()
                classifications.append(item)
        return {"message": message, "analyses": analyses, "classifications": classifications, "entity": entity}

    def sources(self, conn):
        # storage saves scam_category_vi in analyses.category (legacy key name).
        categories = tuple(LABELS_VI[label] for label in sorted(FLAGGED_LABELS))
        placeholders = ",".join("?" for _ in categories)
        return [dict(r) for r in conn.execute(f"""SELECT e.id,e.username,e.title,e.kind,e.namespace,COUNT(m.id) AS message_count,
            COALESCE(SUM(CASE WHEN a.score>=? AND a.category IN ({placeholders}) THEN 1 ELSE 0 END),0) AS flagged
            FROM entities e LEFT JOIN messages m ON m.entity_id=e.id
            LEFT JOIN analyses a ON a.message_id=m.id AND a.run_id=(SELECT MAX(a2.run_id) FROM analyses a2 WHERE a2.message_id=m.id)
            WHERE {_COLLECTED_SOURCE_SQL}
            GROUP BY e.id ORDER BY message_count DESC,e.id DESC LIMIT 500""",
            (THRESHOLD_SUSPICIOUS, *categories))]

    @staticmethod
    def _watch_source_rows(conn, source_id=None):
        # Profiles/search candidates are not collected sources. Legacy web rows
        # may have kind=unknown but still carry the channel peer type.
        sql = f"""SELECT e.* FROM entities e WHERE {_COLLECTED_SOURCE_SQL}
            AND e.namespace='telegram'
            AND lower(COALESCE(e.kind,'')) NOT IN ('user','bot')
            AND e.peer_type IN ('channel','chat')"""
        args = ()
        if source_id is not None:
            sql += " AND e.id=?"
            args = (source_id,)
        return [dict(row) for row in conn.execute(sql + " ORDER BY e.title COLLATE NOCASE,e.id", args)]

    def _watch_source(self, name, source_id):
        _integer(source_id, "source_id", 1, 2**62)
        with self.read_db(name) as conn:
            rows = self._watch_source_rows(conn, source_id)
        if not rows:
            raise DashboardError("Nguồn không còn trong danh sách thu thập hoặc không hỗ trợ theo dõi.", "invalid_source", 404)
        return rows[0]

    @staticmethod
    def _watch_view(snapshot):
        # The engine owns its private database/session fields; the API has an
        # explicit projection so later engine additions cannot leak local paths.
        fields = ("id", "db", "database_name", "source_id", "source_title", "source_username",
                  "since", "status", "phase", "started_at", "updated_at", "last_message_at",
                  "last_message_id", "last_text", "collected_count", "cursor", "error", "retry_at", "retry_count")
        return {key: snapshot[key] for key in fields if key in snapshot}

    def _watch_call(self, operation, *args):
        try:
            with self._lock:
                if self._closed:
                    raise RuntimeError("closed")
                if self._watches is None:
                    from .longterm_watch import WatchManager
                    self._watches = WatchManager(DATA_DIR / "dashboard.sqlite3", auto_resume=True)
                manager = self._watches
            return getattr(manager, operation)(*args)
        except LookupError:
            raise DashboardError("Không tìm thấy lượt theo dõi trong database đã chọn.", "not_found", 404) from None
        except ValueError:
            raise DashboardError("Thông tin theo dõi không hợp lệ.", "invalid_watch", 400) from None
        except (RuntimeError, OSError, sqlite3.Error):
            raise DashboardError("Chưa thể xử lý lượt theo dõi. Hãy thử lại sau.", "watch_unavailable", 409) from None

    def watches(self, name):
        name = _text(name, "database", 160, True)
        with self.read_db(name) as conn:
            sources = [{key: row[key] for key in ("id", "title", "username", "kind")}
                       for row in self._watch_source_rows(conn)]
        return {"items": [self._watch_view(row) for row in self._watch_call("list", name)],
                "sources": sources, "now": _now()}

    def create_watch(self, data):
        if not isinstance(data, dict) or set(data) != {"db", "source_id", "since"}:
            raise DashboardError("Theo dõi cần đúng db, source_id và since.")
        name = _text(data["db"], "database", 160, True)
        database = self.database_path(name)
        source = self._watch_source(name, data["source_id"])
        since = _text(data["since"], "since", 40, True)
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?(?:Z|[+-]\d{2}:\d{2})", since):
            raise DashboardError("since phải là thời điểm ISO có múi giờ rõ ràng.", "invalid_since")
        if not since.endswith("Z") and (int(since[-5:-3]) > 23 or int(since[-2:]) > 59):
            raise DashboardError("Múi giờ của thời điểm bắt đầu không hợp lệ.", "invalid_since")
        try:
            boundary = datetime.fromisoformat(since.replace("Z", "+00:00")).astimezone(timezone.utc)
        except (ValueError, OverflowError):
            raise DashboardError("Thời điểm bắt đầu không hợp lệ.", "invalid_since") from None
        if boundary > datetime.now(timezone.utc):
            raise DashboardError("Thời điểm bắt đầu không được nằm trong tương lai.", "invalid_since")
        session = self._session("")
        normalized = boundary.isoformat().replace("+00:00", "Z")
        return {"watch": self._watch_view(self._watch_call("create", database, name, source, normalized, session))}

    def change_watch(self, watch_id, action, data):
        if not re.fullmatch(r"[a-f0-9]{32}", watch_id) or action not in ("pause", "resume", "delete"):
            raise DashboardError("Không tìm thấy lượt theo dõi.", "not_found", 404)
        if not isinstance(data, dict) or set(data) != {"db"}:
            raise DashboardError("Thao tác theo dõi cần đúng db.")
        name = _text(data["db"], "database", 160, True)
        self.database_path(name)
        if action == "resume":
            snapshot = next((row for row in self._watch_call("list", name) if row.get("id") == watch_id), None)
            if snapshot is None:
                raise DashboardError("Không tìm thấy lượt theo dõi trong database đã chọn.", "not_found", 404)
            # Never let a paused watch recreate a source deleted since creation.
            self._watch_source(name, snapshot.get("source_id"))
        if action == "delete":
            self._watch_call("delete", watch_id, name)
            return {"deleted": True, "id": watch_id}
        return {"watch": self._watch_view(self._watch_call(action, watch_id, name))}

    def delete_source(self, data):
        """Xóa nguồn; trả nguyên số lượng, cảnh báo và khuyến nghị VACUUM."""
        if not isinstance(data, dict) or set(data) != {"db", "entity_id"}:
            raise DashboardError("Xóa nguồn cần đúng db và entity_id.")
        name = data.get("db")
        entity_id = _integer(data.get("entity_id"), "entity_id", 1, 2**62)
        try:
            with Database(self.database_path(name)) as store:
                result = store.delete_source(entity_id=entity_id)
                stats = store.stats()
        except LookupError as exc:
            raise DashboardError(str(exc), "not_found", 404) from None
        except (sqlite3.Error, OSError, ValueError) as exc:
            raise DashboardError(f"Không xóa được nguồn: {exc}", "delete_failed", 409) from None
        return {"deleted": result, "stats": stats}

    def delete_message(self, data):
        """Xóa tin; trả nguyên kết quả dọn dẹp, không tự chạy VACUUM."""
        if not isinstance(data, dict) or set(data) != {"db", "id"}:
            raise DashboardError("Xóa tin nhắn cần đúng db và id.")
        name = data.get("db")
        message_id = _integer(data.get("id"), "id", 1, 2**62)
        try:
            with Database(self.database_path(name)) as store:
                result = store.delete_message(message_id)
                stats = store.stats()
        except LookupError as exc:
            raise DashboardError(str(exc), "not_found", 404) from None
        except (sqlite3.Error, OSError, ValueError) as exc:
            raise DashboardError(f"Không xóa được tin nhắn: {exc}", "delete_failed", 409) from None
        return {"deleted": result, "stats": stats}

    def runs(self, conn, limit=200):
        return [dict(r) for r in conn.execute("""SELECT r.id,r.created_at,r.tool,r.source,r.backend,COUNT(rm.message_id) AS total
            FROM runs r LEFT JOIN run_messages rm ON rm.run_id=r.id GROUP BY r.id ORDER BY r.id DESC LIMIT ?""", (limit,))]

    def overview(self, conn):
        tables = self._tables(conn)
        counts = {name: conn.execute("SELECT COUNT(*) FROM " + name).fetchone()[0] for name in ("messages", "runs")}
        counts["entities"] = conn.execute(f"SELECT COUNT(*) FROM entities e WHERE {_COLLECTED_SOURCE_SQL}").fetchone()[0]
        labels = []
        source_labels = {}
        if "message_classifications" in tables:
            # Choose the latest attempt before checking validity: a newer error or
            # stale input must never resurrect an older successful judgment.
            current = """ FROM message_classifications c JOIN messages m ON m.id=c.message_row_id
                WHERE c.status='success' AND c.input_text=m.text AND c.id=(SELECT MAX(c2.id) FROM message_classifications c2 WHERE c2.message_row_id=c.message_row_id)
                AND c.message_row_id IS NOT NULL"""
            labels = [dict(r) for r in conn.execute("SELECT c.label,COUNT(*) AS count" + current + " GROUP BY c.label ORDER BY count DESC,c.label")]
            # One grouped query for all entities, never a query per source or a
            # username/title join that could merge different namespaces/entities.
            for row in conn.execute("SELECT m.entity_id,c.label,COUNT(*) AS count" + current + " GROUP BY m.entity_id,c.label ORDER BY count DESC,c.label"):
                source_labels.setdefault(row["entity_id"], []).append({"label": row["label"], "count": row["count"]})
        counts["classified"] = sum(r["count"] for r in labels)
        counts["flagged"] = sum(r["count"] for r in labels if r["label"] in FLAGGED_LABELS)
        sources = self.sources(conn)
        for source in sources:
            source["labels"] = source_labels.get(source["id"], [])
            source["classified_count"] = sum(r["count"] for r in source["labels"])
            source["flagged_count"] = sum(r["count"] for r in source["labels"] if r["label"] in FLAGGED_LABELS)
        counts["image_analyses"] = conn.execute("SELECT COUNT(*) FROM image_analyses").fetchone()[0] if "image_analyses" in tables else 0
        counts["video_analyses"] = conn.execute("SELECT COUNT(*) FROM video_analyses").fetchone()[0] if "video_analyses" in tables else 0
        daily_rows = conn.execute("SELECT date(COALESCE(posted_at,collected_at)) AS day,COUNT(*) AS count FROM messages WHERE date(COALESCE(posted_at,collected_at)) IS NOT NULL GROUP BY day ORDER BY day DESC LIMIT 14").fetchall()
        daily = []
        if daily_rows:
            end = date.fromisoformat(daily_rows[0]["day"])
            start = end - timedelta(days=13)
            values = {r["day"]: r["count"] for r in daily_rows}
            daily = [{"day": (start + timedelta(days=i)).isoformat(), "count": values.get((start + timedelta(days=i)).isoformat(), 0)} for i in range(14)]
        return {"counts": counts, "labels": labels, "daily": daily, "sources": sources,
                "recent_runs": self.runs(conn, 10), "recent_messages": self.messages(conn, limit=10)["items"]}

    def media_path(self, relative, allowed=None):
        relative = _text(relative, "đường dẫn media", 500, True)
        p = Path(relative)
        if p.is_absolute() or ".." in p.parts or "\\" in relative:
            raise DashboardError("Đường dẫn media không hợp lệ.", "invalid_media", 403)
        target = MEDIA_DIR / p
        try:
            if MEDIA_DIR.is_symlink():
                raise DashboardError("Không cho phép thư mục media là liên kết.", "invalid_media", 403)
            root = MEDIA_DIR.resolve()
            if not target.resolve().is_relative_to(root) or any(x.is_symlink() for x in [target, *target.parents] if x != root and x.is_relative_to(MEDIA_DIR)):
                raise DashboardError("Không cho phép media liên kết ra ngoài.", "invalid_media", 403)
            if not target.is_file() or target.suffix.lower() not in (allowed or MEDIA_TYPES):
                raise DashboardError("Không tìm thấy media được phép.", "not_found", 404)
        except OSError:
            raise DashboardError("Không đọc được media.", "not_found", 404) from None
        return target

    def _media_ref(self, raw, allowed=None):
        if not isinstance(raw, str):
            return None
        try:
            path = Path(raw)
            if path.is_absolute():
                raw = path.relative_to(MEDIA_DIR).as_posix()
            elif raw.startswith("media/"):
                raw = raw[6:]
            target = self.media_path(raw, allowed)
            return "/api/media?path=" + quote(target.relative_to(MEDIA_DIR).as_posix(), safe="")
        except (ValueError, DashboardError):
            return None

    def profiles(self, conn, query=""):
        query = _text(query, "từ khoá", 256).lower()
        rows = conn.execute("""SELECT p.profile_json,e.username,e.title,e.kind,e.namespace FROM profile_snapshots p
            JOIN entities e ON p.entity_id=e.id WHERE p.run_id=(SELECT MAX(p2.run_id) FROM profile_snapshots p2 WHERE p2.entity_id=p.entity_id)
            AND (instr(lower(COALESCE(e.username,'')),?)>0 OR instr(lower(e.title),?)>0) ORDER BY p.run_id DESC LIMIT 200""", (query, query))
        items = []
        for r in rows:
            raw = _json(r["profile_json"], {})
            if not isinstance(raw, dict):
                raw = {}
            item = {k: r[k] for k in ("username", "title", "kind", "namespace")}
            for key in ("phone", "has_photo"):
                if key in raw:
                    item[key] = _public_value(raw[key])
            item["bio"] = _public_value(raw.get("bio") or raw.get("about") or "")
            item["participants_count"] = _public_value(raw.get("participants_count") if raw.get("participants_count") is not None else raw.get("members") if raw.get("members") is not None else raw.get("subscribers"))
            item["common_groups"] = [{k: _public_value(g[k]) for k in ("id", "username", "title", "kind") if k in g}
                                     for g in raw.get("common_groups", [])[:100] if isinstance(g, dict)] if isinstance(raw.get("common_groups", []), list) else []
            item["photo_url"] = self._media_ref(raw.get("photo_path"), IMAGE_TYPES)
            items.append(item)
        return {"items": items, "total": len(items)}

    def _media_files(self, allowed):
        files = []
        if MEDIA_DIR.is_dir() and not MEDIA_DIR.is_symlink():
            # At most 200 examined entries, including directories/non-media files;
            # unlike os.walk/sorted(glob), this never materializes an unbounded directory.
            pending, preferred, inspected = [MEDIA_DIR], deque(), 0
            while (preferred or pending) and inspected < 200:
                # Original attachment trees get the bounded page before derived
                # OCR/frame artifacts. Names affect traversal, never attribution.
                directory = preferred.popleft() if preferred else pending.pop()
                try:
                    with os.scandir(directory) as entries:
                        for entry in entries:
                            if inspected >= 200:
                                break
                            inspected += 1
                            if entry.is_symlink():
                                continue
                            if entry.is_dir(follow_symlinks=False):
                                child = Path(entry.path)
                                if child.relative_to(MEDIA_DIR).parts[0] in ("previews", "telegram_downloads"):
                                    preferred.append(child)
                                else:
                                    pending.append(child)
                                continue
                            p = Path(entry.path)
                            if p.suffix.lower() not in allowed:
                                continue
                            try:
                                relative = p.relative_to(MEDIA_DIR).as_posix()
                                valid = self.media_path(relative, allowed)
                                st = valid.stat()
                                files.append({"path": relative, "name": p.name, "size": st.st_size, "modified": datetime.fromtimestamp(st.st_mtime, timezone.utc).isoformat()})
                            except (OSError, DashboardError):
                                continue
                except OSError:
                    continue
        return sorted(files, key=lambda item: item["path"])

    def search_results(self, conn, limit=100, run_id=None, exclude_collected=True):
        """Nguồn **mới** tìm được theo từ khoá.

        * mặc định chỉ đọc lượt tìm gần nhất (không trộn các lượt cũ),
        * bỏ nguồn đã có tin nhắn hoặc bản tổng kết thu thập trong DB,
        * `run_id` và `exclude_collected` cho phép ghi đè khi cần xem lịch sử.
        """
        limit = max(1, min(int(limit), 200))
        if "search_results" not in self._tables(conn):
            return {"items": [], "total": 0, "run_id": None}
        if run_id is None:
            row = conn.execute("SELECT MAX(run_id) FROM search_results").fetchone()
            run_id = row[0] if row else None
        if run_id is None:
            return {"items": [], "total": 0, "run_id": None}
        query = ("SELECT s.run_id, e.username, e.title, e.peer_type, e.telegram_id, s.keywords_json "
                 "FROM search_results s JOIN entities e ON e.id = s.entity_id WHERE s.run_id = ?")
        if exclude_collected:
            query += f" AND NOT {_COLLECTED_SOURCE_SQL}"
        query += " ORDER BY e.username LIMIT ?"
        rows = conn.execute(query, (run_id, limit)).fetchall()
        count_query = ("SELECT COUNT(*) FROM search_results s JOIN entities e ON e.id = s.entity_id "
                       "WHERE s.run_id = ?")
        if exclude_collected:
            count_query += f" AND NOT {_COLLECTED_SOURCE_SQL}"
        total = conn.execute(count_query, (run_id,)).fetchone()[0]
        items = []
        for row in rows:
            username = row["username"] or ""
            items.append({"run_id": row["run_id"], "username": username,
                          "title": row["title"] or username,
                          "kind": row["peer_type"] or "unknown",
                          "telegram_id": row["telegram_id"],
                          "keywords": _json(row["keywords_json"], [])})
        return {"items": items, "total": total, "run_id": run_id}

    @staticmethod
    def _media_columns(conn, kind):
        """Inspect optional/legacy schemas without migrating the browsing DB."""
        names = ("entities", "messages", f"{kind}_analyses", f"{kind}_classifications")
        columns = {}
        for row in conn.execute("""SELECT s.name AS table_name,p.name AS column_name
                FROM sqlite_master s JOIN pragma_table_info(s.name) p
                WHERE s.type='table' AND s.name IN (?,?,?,?)""", names):
            columns.setdefault(row["table_name"], set()).add(row["column_name"])
        return columns

    @staticmethod
    def _library_relative_path(raw):
        """Normalize only supported path spellings, never search by basename.

        The scanner's allowlist is the authority: this does not resolve arbitrary
        DB paths, inspect extra files, or allow symlink/traversal aliases.
        """
        if not isinstance(raw, str) or not raw or "\\" in raw or any(ord(c) < 32 for c in raw):
            return None
        path = Path(raw)
        if ".." in path.parts:
            return None
        try:
            if path.is_absolute():
                path = path.relative_to(MEDIA_DIR)
            elif path.parts and path.parts[0] == "media":
                path = Path(*path.parts[1:])
        except ValueError:
            return None
        return path.as_posix()

    def _media_library_sources(self, conn, files, kind, columns):
        """Attribute returned files using exact stored paths and entity PKs only.

        History paging is deliberately independent: older linked analyses still
        establish provenance. Queries are batched, not issued once per file.
        The collector's record_json.media_path is its exact downloaded attachment;
        profile photos, derived frames and guessed message/cache names are not.
        """
        linked = {item["path"]: set() for item in files}
        for item in files:
            item["source_ids"] = []
        if (not files or "id" not in columns.get("entities", set())
                or not {"id", "entity_id"} <= columns.get("messages", set())):
            return []
        entity_columns = columns["entities"]
        fields = ["e.id"] + [f"e.{key}" if key in entity_columns else
            ("'unknown' AS kind" if key == "kind" else f"NULL AS {key}")
            for key in ("title", "username", "kind", "telegram_id")]
        projection = ",".join(fields)
        sources = {}

        def attach(raw_path, row):
            path = self._library_relative_path(raw_path)
            if path in linked:
                source = {key: row[key] for key in ("id", "title", "username", "kind", "telegram_id")}
                linked[path].add(source["id"])
                sources[source["id"]] = source

        # One parameter per scanned file (at most 200), not per spelling, keeps
        # even older SQLite variable limits safe. Only candidate rows cross the
        # SQLite/Python boundary; no unrelated message bodies are materialized.
        paths = sorted(linked)
        candidates = """WITH library_paths(path) AS (VALUES """ + ",".join("(?)" for _ in paths) + """),
            candidate_paths(path) AS (
                SELECT path FROM library_paths
                UNION ALL SELECT 'media/' || path FROM library_paths
                UNION ALL SELECT ? || path FROM library_paths
                UNION ALL SELECT './' || path FROM library_paths
                UNION ALL SELECT './media/' || path FROM library_paths) """
        args = [*paths, str(MEDIA_DIR) + "/"]
        table = f"{kind}_analyses"
        if {"source_path", "message_row_id"} <= columns.get(table, set()):
            for row in conn.execute(candidates + f"""SELECT DISTINCT a.source_path,{projection}
                    FROM {table} a JOIN messages m ON m.id=a.message_row_id
                    JOIN entities e ON e.id=m.entity_id
                    WHERE a.source_path IN (SELECT path FROM candidate_paths)""", args):
                attach(row["source_path"], row)
        if "record_json" in columns["messages"]:
            # CASE is lazy: malformed JSON never reaches json_type/json_extract.
            # Old SQLite builds without JSON functions can still use analyses.
            try:
                rows = conn.execute(candidates + f""", attachment_paths AS (
                    SELECT entity_id,CASE WHEN json_valid(record_json) THEN
                        CASE WHEN json_type(record_json,'$.media_path')='text'
                             THEN json_extract(record_json,'$.media_path') END
                        END AS source_path FROM messages)
                    SELECT DISTINCT a.source_path,{projection}
                    FROM attachment_paths a JOIN entities e ON e.id=a.entity_id
                    WHERE a.source_path IN (SELECT path FROM candidate_paths)""", args)
            except sqlite3.OperationalError as exc:
                if not str(exc).startswith("no such function: json_"):
                    raise
            else:
                for row in rows:
                    attach(row["source_path"], row)
        for item in files:
            item["source_ids"] = sorted(linked[item["path"]])
        return [sources[key] for key in sorted(sources)]

    def images(self, conn):
        files = self._media_files(IMAGE_OCR_TYPES)
        analyses, classifications = [], []
        columns = self._media_columns(conn, "image")
        if {"id", "status", "source_path", "image_sha256", "created_at", "error_code",
                "media_json", "ocr_json", "vision_json", "evidence_json"} <= columns.get("image_analyses", set()):
            for row in conn.execute("SELECT id,status,source_path,image_sha256,created_at,error_code,media_json,ocr_json,vision_json,evidence_json FROM image_analyses ORDER BY id DESC LIMIT 20"):
                raw = dict(row)
                source_ref = self._media_ref(raw["source_path"], IMAGE_TYPES)
                item = {key: raw[key] for key in ("id", "status", "created_at", "error_code")}
                item.update(source_path=unquote(source_ref.split("path=", 1)[1]) if source_ref else None,
                            source_url=source_ref, source_sha256=raw["image_sha256"],
                            media=_public_value(_json(raw["media_json"], {})),
                            ocr=_public_value(_json(raw["ocr_json"], {})),
                            vision=_public_value(_json(raw["vision_json"], {})),
                            evidence=_public_value(_json(raw["evidence_json"], {})))
                analyses.append(item)
        if {"id", "image_analysis_id", "status", "label", "model", "error_code"} <= columns.get("image_classifications", set()):
            classifications = [dict(row) for row in conn.execute("SELECT id,image_analysis_id,status,label,model,error_code FROM image_classifications ORDER BY id DESC LIMIT 100")]
        sources = self._media_library_sources(conn, files, "image", columns)
        return {"files": files, "analyses": analyses, "classifications": classifications, "sources": sources}

    def videos(self, conn):
        files = self._media_files(VIDEO_TYPES)
        columns = self._media_columns(conn, "video")
        analyses, classifications = [], []
        if {"id", "status", "source_path", "video_sha256", "created_at", "error_code",
                "transcript_json", "vision_json", "evidence_json", "media_json"} <= columns.get("video_analyses", set()):
            for row in conn.execute("SELECT id,status,source_path,video_sha256,created_at,error_code,transcript_json,vision_json,evidence_json,media_json FROM video_analyses ORDER BY id DESC LIMIT 20"):
                raw = dict(row)
                media = _json(raw["media_json"], {})
                evidence = _json(raw["evidence_json"], {})
                source_ref = self._media_ref(raw["source_path"], VIDEO_TYPES)
                source_path = unquote(source_ref.split("path=", 1)[1]) if source_ref else None
                item = {k: raw[k] for k in ("id", "status", "created_at", "error_code")}
                item.update(source_path=source_path, source_sha256=raw["video_sha256"], transcript=_public_value(_json(raw["transcript_json"], {})),
                            vision=_public_value(_json(raw["vision_json"], {})), evidence=_public_value(evidence),
                            sampling=_public_value(evidence.get("sampling")) if isinstance(evidence, dict) else None, frames=[])
                item["local_ocr"] = _public_value(media.get("local_ocr")) if isinstance(media, dict) else None
                if isinstance(media, dict) and isinstance(media.get("frames"), list):
                    for frame in media["frames"][:60]:
                        if isinstance(frame, dict):
                            url = self._media_ref(frame.get("path"), IMAGE_TYPES)
                            if url:
                                item["frames"].append({"url": url, "timestamp": frame.get("timestamp")})
                analyses.append(item)
        if {"id", "video_analysis_id", "status", "label", "model", "error_code"} <= columns.get("video_classifications", set()):
            classifications = [dict(r) for r in conn.execute("SELECT id,video_analysis_id,status,label,model,error_code FROM video_classifications ORDER BY id DESC LIMIT 100")]
        sources = self._media_library_sources(conn, files, "video", columns)
        return {"files": files, "analyses": analyses, "classifications": classifications, "sources": sources}

    def _vision(self):
        """Merged, non-secret view of vision configuration; the key stays in memory."""
        provider = self._vision_provider or os.environ.get("VISION_PROVIDER") or "gemini"
        model = self._vision_model or os.environ.get("VISION_MODEL")
        url = self._vision_url or os.environ.get("VISION_API_URL")
        key = self._vision_key or os.environ.get("GEMINI_API_KEY") or os.environ.get("VISION_API_KEY")
        remote = provider == "gemini" or bool(url and not _is_loopback_host(urlsplit(url).hostname))
        if provider == "gemini":
            ready = bool(model) and bool(key)
        else:
            ready = bool(model and url) and (bool(key) or not remote)
        return {"provider": provider, "model": model, "url": url, "key": key, "remote": remote, "ready": ready}

    def _vision_argv(self, consent, *, needs_flag=True):
        """Vision flags for a child job, or a clear refusal; never a silent downgrade.

        `image analyze` cần cờ `--vision` để bật bước thị giác; `video analyze` bật sẵn
        (chỉ tắt bằng `--skip-vision`), nên không truyền `--vision` vì argparse sẽ coi
        đó là tiền tố mơ hồ của `--vision-provider`/`--vision-model`/`--vision-url`.
        """
        state = self._vision()
        if not state["ready"]:
            raise DashboardError(
                "Chưa cấu hình thị giác. Mở Cài đặt để nhập key Gemini và tên model, "
                "hoặc chọn bỏ qua thị giác (kết quả sẽ thiếu một phần).", "configuration", 409)
        if state["remote"] and not consent:
            raise DashboardError(
                "Mô hình thị giác từ xa sẽ gửi ảnh/khung hình ra ngoài và có thể tính phí. "
                "Cần tự xác nhận đồng ý trước khi chạy.", "consent_required", 409)
        args = (["--vision"] if needs_flag else []) + ["--vision-provider", state["provider"], "--vision-model", state["model"]]
        if state["url"]:
            args += ["--vision-url", state["url"]]
        if state["remote"]:
            args.append("--allow-remote")
        return args

    def config(self):
        sessions = []
        if SESSIONS_DIR.is_dir():
            sessions = sorted(p.stem for p in SESSIONS_DIR.glob("*.session") if p.is_file() and not p.is_symlink() and re.fullmatch(r"[A-Za-z0-9_-]{1,100}", p.stem))[:100]
        whisper = importlib.util.find_spec("faster_whisper") is not None
        if not whisper:
            whisper = any((PROJECT_ROOT / ".venv-video" / "lib").glob("python*/site-packages/faster_whisper/__init__.py"))
        vision = self._vision()
        api_id, _ = _api_credentials()
        return {"jev_configured": bool(self._jev_key or os.environ.get("TYPESAFE_API_KEY")),
                "vision_configured": vision["ready"],
                "vision_provider": vision["provider"],
                "vision_model": vision["model"],
                "vision_remote": vision["remote"],
                "vision_key_set": bool(vision["key"]),
                "vision_endpoint_set": bool(vision["url"]),
                "whisper_available": whisper, "tesseract_available": bool(shutil.which("tesseract")), "sessions": sessions,
                "api_configured": api_id is not None, "api_id": api_id}

    def bootstrap(self, token):
        return {"token": token, "databases": [{"name": name, "label": name} for name in self.databases()],
                "active_database": self.db_path.name, "config": self.config(), "version": "1.0", "jobs": self.jobs()}

    def settings(self, data):
        if not isinstance(data, dict) or not data:
            raise DashboardError("Thiếu cấu hình cần lưu.")
        if set(data) & {"api_id", "api_hash"}:
            if set(data) != {"api_id", "api_hash"}:
                raise DashboardError("Gửi riêng api_id và api_hash trong một lần.")
            try:
                identifier = int(data["api_id"])
            except (TypeError, ValueError):
                raise DashboardError("api_id phải là số nguyên Telegram cấp cho ứng dụng.") from None
            if not 1 <= identifier <= 2_147_483_647:
                raise DashboardError("api_id nằm ngoài khoảng Telegram cho phép.")
            digest = str(data["api_hash"]).strip().lower()
            if not re.fullmatch(r"[0-9a-f]{32}", digest):
                raise DashboardError("api_hash phải là 32 ký tự hex (0-9, a-f).")
            merged = {}
            path = _api_config_path()
            try:
                if path.is_file() and not path.is_symlink():
                    existing = json.loads(path.read_text(encoding="utf-8"))
                    if isinstance(existing, dict):
                        merged = {k: v for k, v in existing.items() if isinstance(k, str)}
            except (OSError, ValueError):
                merged = {}
            merged.update({"api_id": identifier, "api_hash": digest})
            _write_private_json(path, merged)
            self._redactions.add(digest)
            return {"config": self.config()}
        jev = set(data) & {"jev_key", "clear_jev"}
        vision_fields = set(data) & {"vision_key", "vision_model", "vision_provider", "vision_url", "clear_vision"}
        if jev and vision_fields:
            raise DashboardError("Gửi riêng cấu hình Jev hoặc thị giác trong mỗi lần.")
        if jev:
            if set(data) - {"jev_key", "clear_jev"} or len(data) != 1:
                raise DashboardError("Chỉ gửi jev_key hoặc clear_jev.")
            with self._lock:
                if "jev_key" in data:
                    key = _secret_key(data["jev_key"], "Jev key")
                    if len(self._redactions) >= 40:
                        raise DashboardError("Đã thay key nhiều lần; hãy khởi động lại dashboard.", "settings_limit", 409)
                    self._jev_key = key
                    self._redactions.add(key)
                elif data["clear_jev"] is True:
                    self._jev_key = None
                else:
                    raise DashboardError("clear_jev phải là true.")
                self._save_secrets()
            return {"config": self.config()}
        if set(data) - vision_fields:
            raise DashboardError("Chỉ nhận vision_key, vision_model, vision_provider, vision_url hoặc clear_vision.")
        if "clear_vision" in data:
            if set(data) != {"clear_vision"} or data["clear_vision"] is not True:
                raise DashboardError("clear_vision phải là true và gửi riêng.")
            with self._lock:
                self._vision_key = None
                self._vision_model = None
                self._vision_provider = None
                self._vision_url = None
                self._save_secrets()
            return {"config": self.config()}
        # Validate the whole prospective configuration before changing anything.
        with self._lock:
            provider = _text(data["vision_provider"], "vision provider", 20, True) if "vision_provider" in data else self._vision_provider
            provider = provider or (os.environ.get("VISION_PROVIDER") or "gemini")
            if provider not in ("gemini", "openai"):
                raise DashboardError("vision_provider chỉ nhận gemini hoặc openai.")
            model = _vision_model_name(data["vision_model"]) if "vision_model" in data else self._vision_model
            model = model or os.environ.get("VISION_MODEL")
            url = _vision_endpoint(data["vision_url"]) if "vision_url" in data else self._vision_url
            url = url or os.environ.get("VISION_API_URL")
            key = _secret_key(data["vision_key"], "Khóa thị giác") if "vision_key" in data else None
            key = key or self._vision_key or os.environ.get("GEMINI_API_KEY") or os.environ.get("VISION_API_KEY")
            if provider == "gemini":
                # Gemini uses its official endpoint; never keep a stale OpenAI-compatible URL.
                url = None
            if provider == "openai" and not url:
                raise DashboardError("Với provider openai cần URL endpoint (loopback cho Qwen-VL cục bộ, hoặc HTTPS từ xa).")
            remote = provider == "gemini" or bool(url and not _is_loopback_host(urlsplit(url).hostname))
            ready = (bool(model) and bool(key)) if provider == "gemini" else bool(model and url) and (bool(key) or not remote)
            if not ready:
                raise DashboardError(
                    "Cần đủ model và API key" + ("" if provider == "gemini" else " (endpoint từ xa cũng cần key)")
                    + " để bật thị giác; nếu chưa có, hãy để trống và chọn bỏ qua thị giác.",
                    "configuration", 409)
            if key and len(self._redactions) >= 40:
                raise DashboardError("Đã thay key nhiều lần; hãy khởi động lại dashboard.", "settings_limit", 409)
            if "vision_provider" in data:
                self._vision_provider = provider
            if "vision_model" in data:
                self._vision_model = model
            self._vision_url = url
            if key:
                self._vision_key = key
                self._redactions.add(key)
            self._save_secrets()
        return {"config": self.config()}

    def _session(self, raw):
        raw = _text(raw, "session", 100)
        sessions = self.config()["sessions"]
        if not raw:
            # Prefer the CLI default, then the most recently used user session.
            # Inspect only auth-key presence, never return or log key material.
            candidates = []
            for name in sessions:
                if name == "tg_session" or name.startswith("tg_session_"):
                    path = SESSIONS_DIR / f"{name}.session"
                    try:
                        if path.is_file() and not path.is_symlink():
                            candidates.append((name, path, path.stat().st_mtime_ns))
                    except OSError:
                        continue
            candidates.sort(key=lambda item: (item[0] != "tg_session", -item[2], item[0]))
            for name, path, _ in candidates:
                try:
                    with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True, timeout=1)) as conn:
                        authenticated = conn.execute(
                            "SELECT 1 FROM sessions WHERE auth_key IS NOT NULL AND length(auth_key)>0 LIMIT 1"
                        ).fetchone()
                    if authenticated:
                        return name
                except (sqlite3.Error, OSError):
                    continue
            raise DashboardError(
                "Chưa có phiên Telegram đã đăng nhập. Chạy main.py api --login bằng CLI rồi thử lại.",
                "session_required", 409)
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", raw) or raw not in sessions:
            raise DashboardError("Phiên Telegram không tồn tại; đăng nhập lại bằng CLI rồi thử lại.", "session_required", 409)
        if not (raw == "tg_session" or raw.startswith("tg_session_")):
            # Existing CLI prepends tg_session_ to arbitrary names.
            raise DashboardError("Tên phiên chưa được CLI hỗ trợ trực tiếp; cần dùng phiên tg_session*.", "session_required", 409)
        return raw

    @staticmethod
    def _names(raw, field="channels"):
        text = _text(raw, field, 2000, True)
        names = [x.strip().lstrip("@") for x in re.split(r"[,\n]", text) if x.strip()]
        if not 1 <= len(names) <= 20 or any(not (re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,31}", n)
                                                  or re.fullmatch(r"-?\d{1,19}", n)) for n in names):
            raise DashboardError(f"{field}: nhập tối đa 20 username hoặc ID số, phân cách dấu phẩy hoặc xuống dòng.")
        return list(dict.fromkeys(names))

    def build_job(self, kind, database, params, job_id):
        if not isinstance(params, dict):
            raise DashboardError("params phải là object.")
        supported = {
            "collect": {"backend", "channels", "limit", "session", "jev", "jev_limit", "demo",
                        "linked_groups", "since", "until"},
            "linked_groups": {"channels", "session", "backend"},
            "watch": {"channels", "session", "jev", "jev_limit", "minutes", "cycles", "once"},
            "classify": {"limit", "query", "username", "include_demo", "recheck", "message_ids"},
            "lookup": {"username", "limit", "backend", "session"},
            "search": {"keyword", "limit", "backend", "session"},
            "download": {"url", "session"},
            "video_analyze": {"path", "vision", "language", "model", "interval", "ocr", "ocr_language"},
            "image_analyze": {"path", "ocr_language", "vision", "allow_remote"},
            "message_extract": {"message_id", "part_type", "vision", "language", "model", "interval",
                                "ocr", "ocr_language", "allow_remote"},
            "collect_analyze": {"backend", "channels", "limit", "session", "jev", "jev_limit", "demo",
                                "linked_groups", "since", "until",
                                "analyze_limit", "image", "image_ocr_language", "image_vision",
                                "image_allow_remote", "video", "video_language", "video_model", "video_interval",
                                "video_ocr", "video_ocr_language", "video_vision", "video_allow_remote"},
            "image_classify": {"image_id", "allow_partial", "recheck"},
            "video_classify": {"analysis_id", "allow_partial", "recheck"},
            "db_backup": set(),
        }
        if kind not in supported:
            raise DashboardError("Tác vụ chưa được dashboard hỗ trợ; không có thao tác tham gia nhóm.", "unsupported")
        if set(params) - supported[kind]:
            raise DashboardError("params chứa tuỳ chọn không được hỗ trợ.")
        db = self.database_path(database)
        p = dict(params)
        argv, interpreter = [], sys.executable
        output = str(JSON_DIR / f"dashboard_{job_id}.json")
        dbflag = ["--db", str(db)]
        if kind in ("collect", "collect_analyze", "watch", "lookup", "search"):
            demo = _boolean(p.setdefault("demo", False), "demo") if kind in ("collect", "collect_analyze") else False
            backend = p.setdefault("backend", "web" if demo else "api")
            if backend not in ("api", "web"):
                raise DashboardError("backend chỉ nhận web hoặc api.")
            if kind == "search" and backend == "web":
                raise DashboardError("Tìm kiếm cần Telegram API và phiên đã đăng nhập.", "unsupported")
            if backend == "api" and not demo:
                p["session"] = self._session(p.get("session", ""))
                candidate = PROJECT_ROOT / ".venv-api" / "bin" / "python"
                if not candidate.is_file():
                    raise DashboardError("Thiếu Python .venv-api; cấu hình môi trường bằng CLI trước.", "dependency", 409)
                interpreter = str(candidate)
            elif p.get("session"):
                _text(p["session"], "session", 100)
            if kind in ("collect", "collect_analyze", "watch"):
                p["channels"] = _text(p.get("channels", ""), "channels", 2000, not demo)
                names = self._names(p["channels"]) if p["channels"] else []
                argv = ["api" if backend == "api" else "web", *dbflag, "--out", output, "--no-photo", "--no-report"]
                for name in names:
                    argv += ["--watch" if kind == "watch" else "--channel", name]
                if kind in ("collect", "collect_analyze"):
                    p["limit"] = _integer(p.get("limit", 20), "limit", 1, 1000)
                    p["linked_groups"] = _boolean(p.get("linked_groups", False), "linked_groups")
                    argv += ["--limit", str(p["limit"])]
                    bounds = {}
                    for field in ("since", "until"):
                        raw = p.get(field)
                        if not raw:
                            continue
                        text = _text(raw, field, 40, True)
                        try:
                            bounds[field] = parse_boundary(text, end_of_day=field == "until")
                        except ValueError:
                            raise DashboardError(f"{field}: nhập ngày YYYY-MM-DD hoặc mốc ISO 8601.")
                    if len(bounds) == 2 and bounds["since"] >= bounds["until"]:
                        raise DashboardError("Ngày bắt đầu phải trước ngày kết thúc.")
                    for field, moment in bounds.items():
                        p[field] = moment.isoformat().replace("+00:00", "Z")
                        argv += [f"--{field}", p[field]]
                    if p["linked_groups"]:
                        argv += ["--include-linked-groups"]
                    if demo:
                        argv += ["--demo"]
                else:
                    p["cycles"] = _integer(p.get("cycles", 0), "cycles", 0, 1000)
                    p["once"] = _boolean(p.get("once", True), "once")
                    argv += ["--cycles", str(p["cycles"])]
                    if p["once"]:
                        minutes = _integer(p.get("minutes", 5), "minutes", 1, 1440)
                        p["minutes"] = minutes
                        argv += ["--watch-once", "--interval", str(minutes * 60)]
                p["jev"] = _boolean(p.get("jev", False), "jev")
                p["jev_limit"] = _integer(p.get("jev_limit", 10), "jev_limit", 1, 1000)
                if p["jev"]:
                    self._require_jev()
                    argv += ["--jev", "--jev-limit", str(p["jev_limit"])]
                    if demo:
                        argv += ["--jev-include-demo"]
                if kind == "collect_analyze":
                    self._collect_analyze_options(p)
            elif kind == "lookup":
                names = self._names(p.get("username", ""), "username")
                p["limit"] = _integer(p.get("limit", 0), "limit", 0, 100)
                if backend != "api" and any(re.fullmatch(r"-?\d{1,19}", n) for n in names):
                    raise DashboardError("ID số chỉ tra được bằng Telegram API; chọn backend API cho mục này.",
                                         "unsupported")
                argv = ["profile", *names, *dbflag, "--limit", str(p["limit"]), "--no-photo", "--out", output]
                if backend == "api":
                    argv += ["--api"]
            else:
                keyword = _text(p.get("keyword", ""), "keyword", 256, True)
                p["limit"] = _integer(p.get("limit", 20), "limit", 1, 100)
                argv = ["search", *dbflag, "--api", "--keyword", keyword, "--limit", str(p["limit"]), "--api-search-limit", str(p["limit"]), "--out", output]
            if backend == "api" and not demo:
                argv += ["--session", p["session"]]
        elif kind == "linked_groups":
            p["channels"] = _text(p.get("channels", ""), "channels", 2000, True)
            names = self._names(p["channels"])
            p["session"] = self._session(p.get("session", ""))
            candidate = PROJECT_ROOT / ".venv-api" / "bin" / "python"
            if not candidate.is_file():
                raise DashboardError("Thiếu Python .venv-api; cấu hình môi trường bằng CLI trước.", "dependency", 409)
            interpreter = str(candidate)
            argv = ["api", *dbflag, "--out", output, "--no-photo", "--no-report", "--linked-groups-only"]
            for name in names:
                argv += ["--channel", name]
            argv += ["--session", p["session"]]
        elif kind == "classify":
            self._require_jev()
            ids = p.get("message_ids", [])
            if not isinstance(ids, list) or len(ids) > 5000:
                raise DashboardError("message_ids phải là danh sách tối đa 5000 ID số.")
            clean_ids = []
            for value in ids:
                if not isinstance(value, int) or isinstance(value, bool) or value < 1:
                    raise DashboardError("message_ids chỉ nhận ID số nguyên dương.")
                clean_ids.append(value)
            # Chọn tin nhắn giới hạn số lượng ở giao diện, nên danh sách ID
            # tường minh không bị cắt thêm bởi hạn mức mặc định 100.
            p["limit"] = len(clean_ids) if clean_ids else _integer(p.get("limit", 10), "limit", 1, 100)
            argv = ["classify", *dbflag, "run", "--limit", str(p["limit"])]
            for mid in clean_ids:
                argv += ["--message-id", str(mid)]
            for key, flag in (("query", "--keyword"), ("username", "--username")):
                p[key] = _text(p.get(key, ""), key, 256)
                if p[key]:
                    argv += [flag, p[key]]
            for key in ("include_demo", "recheck"):
                p[key] = _boolean(p.get(key, False), key)
                if p[key] and not clean_ids:
                    argv += ["--" + key.replace("_", "-")]
        elif kind == "download":
            from .cli.telegram_download import parse_message_link, DownloadError
            p["url"] = _text(p.get("url", ""), "url", 2048, True)
            try:
                parse_message_link(p["url"])
            except DownloadError:
                raise DashboardError("Cần link đúng một bài Telegram, không phải link mời/hồ sơ.") from None
            p["session"] = self._session(p.get("session", ""))
            interpreter = str(PROJECT_ROOT / ".venv-api" / "bin" / "python")
            if not Path(interpreter).is_file():
                raise DashboardError("Thiếu Python .venv-api.", "dependency", 409)
            argv = ["download", p["url"], "--session", p["session"], "--output-dir", str(MEDIA_DIR / "telegram_downloads")]
        elif kind == "message_extract":
            p["message_id"] = _integer(p.get("message_id"), "message_id", 1, 2**62)
            if p.get("part_type") not in ("image", "video"):
                raise DashboardError("part_type chỉ nhận image hoặc video.")
            p["allow_remote"] = _boolean(p.get("allow_remote", False), "allow_remote")
            p["ocr_language"] = self._ocr_language(p.get("ocr_language", "vie+eng"))
            configured = "vision" in p
            if configured:
                p["vision"] = _boolean(p["vision"], "vision")
                if p["part_type"] == "video":
                    p["language"] = p.get("language", "vi")
                    p["model"] = p.get("model", "tiny")
                    if p["language"] not in ("vi", "en", "auto") or p["model"] not in ("tiny", "base"):
                        raise DashboardError("Chỉ hỗ trợ ngôn ngữ vi/en/auto và Whisper tiny/base.")
                    try:
                        if isinstance(p.get("interval"), bool):
                            raise ValueError
                        interval = float(p.get("interval", 5))
                    except (TypeError, ValueError, OverflowError):
                        raise DashboardError("interval phải là số giây.") from None
                    if not 0.5 <= interval <= 60:
                        raise DashboardError("interval phải trong khoảng 0.5–60 giây.")
                    p["interval"] = interval
                    p["ocr"] = _boolean(p.get("ocr", True), "ocr")
            with self.read_db(db.name) as conn:
                part_type, page = self._message_attachment(conn, p["message_id"], p["part_type"])
            path = self._message_preview_path(page, part_type)
            # This only builds argv. The explicitly submitted worker prepares the
            # selected attachment later; browsing and validation never fetch media.
            argv = [part_type, *dbflag, "analyze", str(path), "--message-id", str(p["message_id"])]
            if part_type == "image":
                # image_ocr is stdlib-only and discovers Tesseract/FFmpeg lazily;
                # the dashboard's current Python needs no video/Pillow environment.
                argv += ["--ocr-language", p["ocr_language"], "--timeout", "30"]
                if configured and p["vision"]:
                    argv += self._vision_argv(p["allow_remote"])
            else:
                # Missing vision keeps the legacy semantic-only extraction contract.
                # Explicit settings enable ASR/OCR and never imply remote consent.
                vision_args = (self._vision_argv(p["allow_remote"], needs_flag=False)
                               if not configured or p["vision"] else ["--skip-vision"])
                candidate = PROJECT_ROOT / ".venv-video" / "bin" / "python"
                if not candidate.is_file():
                    raise DashboardError("Thiếu Python .venv-video.", "dependency", 409)
                interpreter = str(candidate)
                argv += ["--max-frames", "12", "--max-duration", "600", *vision_args]
                if configured:
                    argv += ["--whisper-model", p["model"], "--language", p["language"],
                             "--interval", _number_text(p["interval"])]
                    if p["ocr"]:
                        argv += ["--ocr", "--ocr-language", p["ocr_language"]]
                    # No --allow-model-download: only already installed weights.
                else:
                    argv += ["--skip-transcript", "--interval", "5"]
        elif kind == "image_analyze":
            path = self.media_path(p.get("path", ""), IMAGE_OCR_TYPES)
            p["ocr_language"] = self._ocr_language(p.get("ocr_language", "vie+eng"))
            p["vision"] = _boolean(p.get("vision", False), "vision")
            p["allow_remote"] = _boolean(p.get("allow_remote", False), "allow_remote")
            argv = ["image", *dbflag, "analyze", str(path), "--ocr-language", p["ocr_language"], "--timeout", "30"]
            if p["vision"]:
                argv += self._vision_argv(p["allow_remote"])
        elif kind == "image_classify":
            self._require_jev()
            p["image_id"] = _integer(p.get("image_id"), "image_id", 1, 2147483647)
            with self.read_db(db.name) as conn:
                if "image_analyses" not in self._tables(conn) or not conn.execute("SELECT 1 FROM image_analyses WHERE id=?", (p["image_id"],)).fetchone():
                    raise DashboardError("Không tìm thấy phân tích ảnh.", "not_found", 404)
            argv = ["image", *dbflag, "classify", str(p["image_id"])]
            for key in ("allow_partial", "recheck"):
                p[key] = _boolean(p.get(key, False), key)
                if p[key]:
                    argv += ["--" + key.replace("_", "-")]
        elif kind == "video_analyze":
            path = self.media_path(p.get("path", ""), VIDEO_TYPES)
            p["language"] = p.get("language", "vi")
            p["model"] = p.get("model", "tiny")
            if p["language"] not in ("vi", "en", "auto") or p["model"] not in ("tiny", "base"):
                raise DashboardError("Chỉ hỗ trợ ngôn ngữ vi/en/auto và Whisper tiny/base.")
            try:
                interval = float(p.get("interval", 5))
            except (TypeError, ValueError):
                raise DashboardError("interval phải là số giây.") from None
            if not 0.5 <= interval <= 60:
                raise DashboardError("interval phải trong khoảng 0.5–60 giây.")
            p["interval"] = interval
            p["vision"] = _boolean(p.get("vision", self.config()["vision_configured"]), "vision")
            candidate = PROJECT_ROOT / ".venv-video" / "bin" / "python"
            if not candidate.is_file():
                raise DashboardError("Thiếu Python .venv-video.", "dependency", 409)
            interpreter = str(candidate)
            argv = ["video", *dbflag, "analyze", str(path), "--whisper-model", p["model"], "--language", p["language"], "--interval", _number_text(interval)]
            if p["vision"]:
                argv += self._vision_argv(True, needs_flag=False)
            else:
                argv += ["--skip-vision"]
            p["ocr"] = _boolean(p.get("ocr", True), "ocr")
            p["ocr_language"] = self._ocr_language(p.get("ocr_language", "vie+eng"))
            if p["ocr"]:
                argv += ["--ocr", "--ocr-language", p["ocr_language"]]
            # No --allow-model-download: whisper weights are never fetched implicitly.
        elif kind == "video_classify":
            self._require_jev()
            p["analysis_id"] = _integer(p.get("analysis_id"), "analysis_id", 1, 2147483647)
            with self.read_db(db.name) as conn:
                if "video_analyses" not in self._tables(conn) or not conn.execute("SELECT 1 FROM video_analyses WHERE id=?", (p["analysis_id"],)).fetchone():
                    raise DashboardError("Không tìm thấy phân tích video.", "not_found", 404)
            argv = ["video", *dbflag, "classify", str(p["analysis_id"])]
            for key in ("allow_partial", "recheck"):
                p[key] = _boolean(p.get(key, False), key)
                if p[key]:
                    argv += ["--" + key.replace("_", "-")]
        if kind in ("collect", "collect_analyze", "watch") and p["backend"] == "api":
            argv += ["--non-interactive"]
        return ([interpreter, str(PROJECT_ROOT / "main.py"), *argv] if kind != "db_backup" else None), p, db

    def _collect_analyze_options(self, p):
        """Validate the analysis stage of a collect_analyze job before queueing it."""
        p["image"] = _boolean(p.get("image", False), "image")
        p["video"] = _boolean(p.get("video", False), "video")
        if not p["image"] and not p["video"]:
            raise DashboardError("Chọn ít nhất một loại cần phân tích: ảnh hoặc video.")
        try:
            p["analyze_limit"] = int(p.get("analyze_limit", 20))
        except (TypeError, ValueError):
            raise DashboardError("analyze_limit phải là số nguyên.") from None
        if not 1 <= p["analyze_limit"] <= 200:
            raise DashboardError("Số phần phân tích mỗi loại phải trong khoảng 1–200.")
        p["image_ocr_language"] = self._ocr_language(p.get("image_ocr_language", "vie+eng"))
        p["image_vision"] = _boolean(p.get("image_vision", False), "image_vision")
        p["image_allow_remote"] = _boolean(p.get("image_allow_remote", False), "image_allow_remote")
        if p["image"] and p["image_vision"]:
            self._vision_argv(p["image_allow_remote"])
        elif not p["image"]:
            p["image_allow_remote"] = False
        p["video_language"] = p.get("video_language", "vi")
        p["video_model"] = p.get("video_model", "tiny")
        if p["video_language"] not in ("vi", "en", "auto") or p["video_model"] not in ("tiny", "base"):
            raise DashboardError("Chỉ hỗ trợ ngôn ngữ vi/en/auto và Whisper tiny/base.")
        try:
            interval = float(p.get("video_interval", 5))
        except (TypeError, ValueError):
            raise DashboardError("video_interval phải là số giây.") from None
        if not 0.5 <= interval <= 60:
            raise DashboardError("video_interval phải trong khoảng 0.5–60 giây.")
        p["video_interval"] = interval
        p["video_ocr"] = _boolean(p.get("video_ocr", True), "video_ocr")
        p["video_ocr_language"] = self._ocr_language(p.get("video_ocr_language", "vie+eng"))
        p["video_vision"] = _boolean(p.get("video_vision", False), "video_vision")
        p["video_allow_remote"] = _boolean(p.get("video_allow_remote", False), "video_allow_remote")
        if p["video"] and p["video_vision"]:
            self._vision_argv(p["video_allow_remote"], needs_flag=False)
            if not (PROJECT_ROOT / ".venv-video" / "bin" / "python").is_file():
                raise DashboardError("Thiếu Python .venv-video.", "dependency", 409)
        if not p["video"]:
            p["video_allow_remote"] = False

    @staticmethod
    def _ocr_language(value):
        if value not in ("vie+eng", "eng", "vie"):
            raise DashboardError("OCR chỉ hỗ trợ vie+eng, eng hoặc vie.")
        return value

    def _require_jev(self):
        if not self.config()["jev_configured"]:
            raise DashboardError("Chưa cấu hình Jev key. Thêm key trong bộ nhớ hoặc môi trường trước khi gửi tác vụ.", "jev_required", 409)

    def _job_view(self, job):
        return {k: (list(v) if k == "logs" else dict(v) if k == "params" else v) for k, v in job.items() if not k.startswith("_")}

    def jobs(self):
        with self._lock:
            return [self._job_view(job) for job in reversed(list(self._jobs.values()))]

    def job(self, job_id):
        with self._lock:
            job = self._jobs.get(job_id)
            if job is not None:
                return self._job_view(job)
        if self._store is not None:
            for record in self._store.recent(500, log_limit=500):
                if record["id"] == job_id:
                    return {k: (list(v) if k == "logs" else v) for k, v in record.items()}
        raise DashboardError("Không tìm thấy tác vụ.", "not_found", 404)

    def submit(self, data):
        if not isinstance(data, dict) or set(data) - {"kind", "db", "params"}:
            raise DashboardError("Tác vụ phải gồm kind, db và params.")
        kind = _text(data.get("kind", ""), "kind", 40, True)
        lane = "long" if kind in LONG_JOB_KINDS else "short"
        job_queue = self._queues[lane]
        job_id = uuid.uuid4().hex
        argv, params, db = self.build_job(kind, data.get("db"), data.get("params", {}), job_id)
        job = {"id": job_id, "kind": kind, "status": "queued", "created_at": _now(), "started_at": None,
               "ended_at": None, "exit_code": None, "params": {"db": db.name, **params}, "logs": deque(maxlen=100),
               "_argv": argv, "_db": db, "_drained": False}
        with self._lock:
            if self._closed:
                raise DashboardError("Dashboard đang đóng.", "closed", 409)
            if kind == "message_extract" and any(
                    current["kind"] == kind and current["status"] not in TERMINAL
                    and all(current["params"].get(key) == job["params"].get(key)
                            for key in ("db", "message_id", "part_type"))
                    for current in self._jobs.values()):
                raise DashboardError("Phần này đang có tác vụ trích xuất; hãy chờ kết quả.", "job_active", 409)
            if len(self._jobs) >= 40:
                completed = next((key for key, value in self._jobs.items() if value["status"] in TERMINAL and value["_drained"]), None)
                if completed is None:
                    raise DashboardError("Đã đạt giới hạn 40 tác vụ.", "queue_full", 409)
                del self._jobs[completed]
                self._cancelled.discard(completed)
            if job_queue.full():
                raise DashboardError(f"Hàng đợi {'theo dõi' if lane == 'long' else 'tác vụ ngắn'} đầy, hãy chờ tác vụ hiện tại.", "queue_full", 409)
            self._jobs[job_id] = job
            if self._store is not None:
                try:
                    self._store.record(self._job_view(job))
                except sqlite3.Error as exc:
                    self._log(job, f"Không lưu được nhật ký vào SQLite: {exc}")
            job_queue.put_nowait(job_id)
            workers = [worker for worker in self._workers[lane] if worker.is_alive()]
            self._workers[lane] = workers
            while len(workers) < LANE_WORKERS[lane]:
                worker = threading.Thread(target=self._work, args=(lane,),
                                          name=f"dashboard-{lane}-{len(workers) + 1}", daemon=True)
                workers.append(worker)
                worker.start()
            return self._job_view(job)

    def _sanitize(self, line):
        line = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", line)
        line = "".join(c for c in line if c == "\t" or 32 <= ord(c) != 127)
        with self._lock:
            values = set(self._redactions)
        values.update(v for k, v in os.environ.items() if v and re.search(r"KEY|TOKEN|SECRET|PASSWORD|API_HASH", k, re.I))
        for value in sorted(values, key=len, reverse=True):
            line = line.replace(value, "[đã ẩn]")
        line = re.sub(r"(?i)((?:api[_ -]?(?:key|hash|id)|auth[_ -]?key|bot[_ -]?token|authorization|password|secret)\s*[:=]\s*)\S+", r"\1[đã ẩn]", line)
        return line[:4000]

    def _log(self, job, line):
        line = self._sanitize(line)
        if line:
            with self._lock:
                job["logs"].append(line)
                if self._store is not None:
                    try:
                        self._store.append(job["id"], line)
                    except sqlite3.Error:
                        pass

    def _persist(self, job):
        if self._store is None:
            return
        try:
            self._store.update(job)
        except sqlite3.Error:
            pass

    def _backup(self, job):
        # The backup exception is explicit and runs only after a CSRF-protected submission.
        directory = DATA_DIR
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        target = directory / ("dashboard-backup_" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ") + "_" + job["id"][:8] + ".sqlite3")
        fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(fd)
        with self.read_db(job["_db"].name) as source:
            with closing(sqlite3.connect(target)) as destination:
                source.backup(destination, pages=100, progress=lambda *_: self._backup_progress(job))
        self._log(job, "Đã tạo bản sao SQLite: " + target.name)
        return 0

    def _backup_progress(self, job):
        if job["id"] in self._cancelled:
            raise DashboardError("Đã huỷ sao lưu.", "cancelled", 409)

    def _work(self, lane):
        job_queue = self._queues[lane]
        while True:
            try:
                job_id = job_queue.get(timeout=WORKER_POLL_SECONDS)
            except queue.Empty:
                if self._closed:
                    return
                continue
            job = self._jobs[job_id]
            try:
                with self._lock:
                    if self._closed or job_id in self._cancelled:
                        self._cancelled.add(job_id)
                        continue
                    job["status"], job["started_at"] = "running", _now()
                    self._persist(job)
                if job["kind"] == "db_backup":
                    code = self._backup(job)
                elif job["kind"] == "collect_analyze":
                    code = self._collect_analyze(job)
                else:
                    if job["kind"] == "message_extract":
                        with self._lock:
                            if job_id in self._cancelled:
                                continue
                        with self.read_db(job["_db"].name) as conn:
                            media = self.message_media(conn, job["params"]["message_id"], kind=job["params"]["part_type"])
                        # Revalidate the prepared reference and use the current DB
                        # URL's path if the original message changed while queued.
                        relative = parse_qs(urlsplit(media["url"]).query).get("path", [""])[0]
                        path = self.media_path(relative, IMAGE_OCR_TYPES if job["params"]["part_type"] == "image" else VIDEO_TYPES)
                        job["_argv"][job["_argv"].index("analyze") + 1] = str(path)
                    code = self._run_child(job, job["_argv"])
                with self._lock:
                    job["exit_code"] = code
                    job["status"] = "cancelled" if job_id in self._cancelled else "succeeded" if code == 0 else "failed"
                    self._persist(job)
            except DashboardError as exc:
                self._log(job, f"{exc.code}: {exc}")
                with self._lock:
                    job["status"] = "cancelled" if job_id in self._cancelled else "failed"
                    self._persist(job)
            except Exception:
                self._log(job, "Không hoàn tất tác vụ; kiểm tra môi trường/phiên bằng CLI. Chi tiết riêng tư đã được ẩn.")
                with self._lock:
                    job["status"] = "cancelled" if job_id in self._cancelled else "failed"
                    self._persist(job)
            finally:
                # Queue accounting must survive cleanup failure as well as CLI failure.
                with self._lock:
                    self._processes.pop(job_id, None)
                    if job_id in self._cancelled:
                        job["status"] = "cancelled"
                    job["ended_at"] = _now()
                    job["_drained"] = True
                    self._persist(job)
                job_queue.task_done()

    def _run_child(self, job, argv):
        """Run one CLI child and return its exit code; the worker owns the process group."""
        job_id = job["id"]
        with self._lock:
            if job_id in self._cancelled:
                return 130
        env = os.environ.copy()
        with self._lock:
            if self._jev_key:
                env["TYPESAFE_API_KEY"] = self._jev_key
            vision = self._vision()
        if vision["key"]:
            # Keys travel only in the child environment, never in argv or logs.
            env["GEMINI_API_KEY" if vision["provider"] == "gemini" else "VISION_API_KEY"] = vision["key"]
        env["PYTHONUNBUFFERED"] = "1"
        process = subprocess.Popen(argv, cwd=str(PROJECT_ROOT), env=env, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            with self._lock:
                self._processes[job_id] = process
                cancelled = job_id in self._cancelled
            if cancelled:
                self._signal_process(process, signal.SIGINT)
                threading.Thread(target=self._finish_cancel, args=(job_id, process), daemon=True).start()
            pending, discarding = b"", False
            while True:
                chunk = process.stdout.read1(4096)
                if not chunk:
                    break
                pending += chunk
                while b"\n" in pending:
                    line, pending = pending.split(b"\n", 1)
                    if not discarding and len(line) <= 8192:
                        self._log(job, line.decode("utf-8", "replace"))
                    else:
                        self._log(job, "[Dòng log quá dài đã được ẩn]")
                    discarding = False
                if len(pending) > 8192:
                    pending, discarding = b"", True
            if pending and not discarding:
                self._log(job, pending.decode("utf-8", "replace"))
            return process.wait()
        finally:
            try:
                if process.poll() is None:
                    self._signal_process(process, signal.SIGTERM)
                    try:
                        process.wait(timeout=TERMINATE_GRACE_SECONDS)
                    except subprocess.TimeoutExpired:
                        self._signal_process(process, signal.SIGKILL)
                        process.wait(timeout=KILL_GRACE_SECONDS)
            except Exception:
                pass
            finally:
                if process.stdout:
                    try:
                        process.stdout.close()
                    except Exception:
                        pass
                with self._lock:
                    self._processes.pop(job_id, None)

    def _collect_analyze(self, job):
        job_id = job["id"]
        baseline = self._latest_run_id(job["_db"])
        code = self._run_child(job, job["_argv"])
        if code != 0:
            return code
        with self._lock:
            if job_id in self._cancelled:
                return 130
        self._log(job, "Thu thập xong; bắt đầu phân tích các phần ảnh/video của tin mới.")
        try:
            parts = self._new_media_parts(job, baseline)
        except sqlite3.Error:
            self._log(job, "Không đọc được danh sách tin mới; chưa phân tích phần nào.")
            return 1
        if not parts:
            self._log(job, "Không có phần ảnh/video mới cần phân tích.")
            return 0
        failures = 0
        for index, part in enumerate(parts, 1):
            with self._lock:
                if job_id in self._cancelled:
                    return 130
            label = "ảnh" if part["kind"] == "image" else "video"
            self._log(job, f"Phân tích {label} của tin #{part['id']} ({index}/{len(parts)}).")
            try:
                with self.read_db(job["_db"].name) as conn:
                    media = self.message_media(conn, part["id"], kind=part["kind"])
                relative = parse_qs(urlsplit(media["url"]).query).get("path", [""])[0]
                path = self.media_path(relative, IMAGE_OCR_TYPES if part["kind"] == "image" else VIDEO_TYPES)
                argv = self._media_analyze_argv(job, part["kind"], path, part["id"])
            except DashboardError as exc:
                failures += 1
                self._log(job, f"Bỏ qua tin #{part['id']}: {exc.code}: {exc}")
                continue
            if self._run_child(job, argv) != 0:
                failures += 1
        if not failures:
            self._log(job, f"Đã phân tích xong {len(parts)} phần.")
            return 0
        self._log(job, f"Có {failures}/{len(parts)} phần chưa phân tích được; tin đã thu thập vẫn được giữ.")
        return 1

    def _latest_run_id(self, db):
        try:
            with self.read_db(db.name) as conn:
                if "runs" not in self._tables(conn):
                    return 0
                return int(conn.execute("SELECT COALESCE(MAX(id),0) FROM runs").fetchone()[0])
        except sqlite3.Error:
            return 0

    def _new_media_parts(self, job, baseline):
        """Return the pending image/video parts of messages written by this collect run."""
        params = job["params"]
        wanted = [kind for kind in ("image", "video") if params.get(kind)]
        if not wanted:
            return []
        found = []
        with self.read_db(job["_db"].name) as conn:
            if not {"runs", "run_messages", "messages"} <= self._tables(conn):
                return []
            cursor = conn.execute(
                "SELECT DISTINCT m.id, m.text FROM messages m JOIN run_messages rm ON rm.message_id=m.id"
                " WHERE rm.run_id>? ORDER BY m.id", (baseline,))
            for row in cursor.fetchall():
                message = {"id": row["id"], "text": row["text"]}
                attach_message_parts(conn, [message])
                for part in message.get("parts") or []:
                    if part["kind"] in wanted and part["status"] == "pending":
                        found.append({"id": message["id"], "kind": part["kind"]})
        # A bounded amount of paid extraction per run keeps one collect from
        # spending on hundreds of media parts; the rest stays pending for later.
        limit = int(params.get("analyze_limit", 20))
        kept, counts = [], {}
        for part in found:
            counts[part["kind"]] = counts.get(part["kind"], 0) + 1
            if counts[part["kind"]] <= limit:
                kept.append(part)
        return kept

    def _media_analyze_argv(self, job, kind, path, message_id):
        p = job["params"]
        dbflag = ["--db", str(job["_db"])]
        main = str(PROJECT_ROOT / "main.py")
        if kind == "image":
            argv = [sys.executable, main, "image", *dbflag, "analyze", str(path),
                    "--message-id", str(message_id), "--ocr-language", p["image_ocr_language"], "--timeout", "30"]
            if p.get("image_vision"):
                argv += self._vision_argv(p.get("image_allow_remote", False))
            return argv
        candidate = PROJECT_ROOT / ".venv-video" / "bin" / "python"
        if not candidate.is_file():
            raise DashboardError("Thiếu Python .venv-video.", "dependency", 409)
        argv = [str(candidate), main, "video", *dbflag, "analyze", str(path), "--message-id", str(message_id),
                "--whisper-model", p["video_model"], "--language", p["video_language"],
                "--interval", _number_text(p["video_interval"]), "--max-frames", "12", "--max-duration", "600"]
        if p.get("video_vision"):
            argv += self._vision_argv(p.get("video_allow_remote", False), needs_flag=False)
        else:
            argv += ["--skip-vision"]
        if p.get("video_ocr"):
            argv += ["--ocr", "--ocr-language", p["video_ocr_language"]]
        return argv

    @staticmethod
    def _signal_process(process, sig):
        try:
            if process.poll() is None:
                # start_new_session makes the child PID its own owned process group.
                os.killpg(process.pid, sig)
        except (ProcessLookupError, PermissionError, OSError):
            pass

    def _finish_cancel(self, job_id, process):
        with self._lock:
            grace = (WATCH_CANCEL_GRACE_SECONDS if self._jobs.get(job_id, {}).get("kind") == "watch"
                     else CANCEL_GRACE_SECONDS)
        for sig, timeout in ((None, grace), (signal.SIGTERM, TERMINATE_GRACE_SECONDS),
                             (signal.SIGKILL, KILL_GRACE_SECONDS)):
            with self._lock:
                if self._processes.get(job_id) is not process:
                    return
            if sig is not None:
                self._signal_process(process, sig)
            try:
                process.wait(timeout=timeout)
                return
            except subprocess.TimeoutExpired:
                continue

    def cancel(self, job_id):
        with self._lock:
            if job_id not in self._jobs:
                raise DashboardError("Không tìm thấy tác vụ.", "not_found", 404)
            job = self._jobs[job_id]
            if job["status"] in TERMINAL:
                return self._job_view(job)
            self._cancelled.add(job_id)
            process = self._processes.get(job_id)
            job["status"] = "cancelling" if job["started_at"] else "cancelled"
            if not job["started_at"]:
                job["ended_at"] = _now()
            self._persist(job)
            if process is not None:
                self._signal_process(process, signal.SIGINT)
                threading.Thread(target=self._finish_cancel, args=(job_id, process), daemon=True).start()
            return self._job_view(job)

    def close(self):
        with self._lock:
            self._closed = True
            ids = [j["id"] for j in self._jobs.values() if j["status"] not in TERMINAL]
        for job_id in ids:
            self.cancel(job_id)
        deadline = time.monotonic() + max(WATCH_CANCEL_GRACE_SECONDS, CANCEL_GRACE_SECONDS) + \
            TERMINATE_GRACE_SECONDS + KILL_GRACE_SECONDS + WORKER_POLL_SECONDS + 1
        for workers in self._workers.values():
            for worker in workers:
                worker.join(timeout=max(0, deadline - time.monotonic()))
        with self._lock:
            store, self._store = self._store, None
            watches, self._watches = self._watches, None
            self._jev_key = None
            self._vision_key = None
            self._vision_model = None
            self._vision_provider = None
            self._vision_url = None
            self._redactions.clear()
        try:
            if watches is not None:
                watches.close()
        finally:
            if store is not None:
                store.close()

    def create_server(self, port=8765, host="127.0.0.1"):
        _integer(port, "port", 0, 65535)
        host = str(host or "127.0.0.1")
        app = self
        allowed_hosts = {"127.0.0.1", "localhost", "::1"}
        if host not in ("0.0.0.0", "::", ""):
            allowed_hosts.add(host)
        allowed_hosts.update(lan_addresses())

        class Handler(BaseHTTPRequestHandler):
            server_version = "Dashboard/1.0"
            sys_version = ""

            def log_message(self, *_):
                pass  # Do not log requests, tokens, URLs, or submitted values.

            def _headers(self, status, mime, length, extra=None):
                self.send_response(status)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(length))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Security-Policy", CSP)
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Referrer-Policy", "no-referrer")
                for key, value in (extra or {}).items():
                    self.send_header(key, value)
                self.end_headers()

            def _reply(self, data, status=200):
                raw = json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8")
                self._headers(status, "application/json; charset=utf-8", len(raw))
                if self.command != "HEAD":
                    self.wfile.write(raw)

            def _guard(self, mutation=False):
                port = self.server.server_port
                names = set(self.server.allowed_hosts)
                hosts = {f"{name}:{port}" for name in names if name}
                values = self.headers.get_all("Host", [])
                if len(values) != 1:
                    raise DashboardError("Host không thuộc dashboard.", "forbidden_host", 403)
                value = values[0].lower()
                name = value.rsplit(":", 1)[0] if value.count(":") == 1 else value.strip("[]")
                try:
                    ipaddress.ip_address(name)
                    ip_literal = True
                except ValueError:
                    ip_literal = False
                # Sharing over LAN may arrive via another interface (WSL portproxy); an IP Host
                # literal is accepted, while a domain name still needs the allowlist.
                if value not in hosts and not (app._share_key and ip_literal):
                    raise DashboardError("Host không thuộc dashboard.", "forbidden_host", 403)
                if self.path.startswith("/api"):
                    origins = self.headers.get_all("Origin", [])
                    if len(origins) > 1 or origins and origins[0].lower() not in {"http://" + host for host in hosts}:
                        raise DashboardError("Origin không được phép.", "forbidden_origin", 403)
                    if self.headers.get("Sec-Fetch-Site") == "cross-site":
                        raise DashboardError("Không cho phép yêu cầu cross-site.", "forbidden_origin", 403)
                    if mutation:
                        tokens = self.headers.get_all("X-Dashboard-Token", [])
                        if len(tokens) != 1 or not secrets.compare_digest(tokens[0], self.server.dashboard_token):
                            raise DashboardError("Thiếu token dashboard hợp lệ.", "csrf", 403)

            def _query(self):
                if len(self.path) > 4096:
                    raise DashboardError("URL quá dài.")
                parsed = urlsplit(self.path)
                if parsed.scheme or parsed.netloc:
                    raise DashboardError("Chỉ nhận đường dẫn cục bộ.", "invalid_path", 403)
                query = parse_qs(parsed.query, keep_blank_values=True, max_num_fields=20)
                if any(len(v) != 1 for v in query.values()):
                    raise DashboardError("Tham số bị lặp.")
                return parsed.path, {k: v[0] for k, v in query.items()}

            def _media(self, query):
                if set(query) != {"path"}:
                    raise DashboardError("Cần path media tương đối.")
                path = app.media_path(query["path"])
                with path.open("rb") as stream:
                    size = os.fstat(stream.fileno()).st_size
                    start, end, status, extra = 0, size - 1, 200, {}
                    if path.suffix.lower() in VIDEO_TYPES:
                        extra["Accept-Ranges"] = "bytes"
                        requested = self.headers.get("Range")
                        if requested:
                            match = re.fullmatch(r"bytes=(\d*)-(\d*)", requested)
                            if not match or not any(match.groups()) or len(requested) > 80:
                                raise DashboardError("Range video không hợp lệ.", "invalid_range", 400)
                            left, right = match.groups()
                            if not left:
                                length = int(right)
                                start = max(0, size - length)
                            else:
                                start = int(left)
                                end = min(int(right), size - 1) if right else size - 1
                            if start > end or start >= size or (not left and int(right) == 0):
                                self._headers(416, "application/json", 0, {"Content-Range": f"bytes */{size}"})
                                return
                            status = 206
                            extra["Content-Range"] = f"bytes {start}-{end}/{size}"
                    length = max(0, end - start + 1)
                    self._headers(status, MEDIA_TYPES[path.suffix.lower()], length, extra)
                    if self.command != "HEAD":
                        stream.seek(start)
                        remaining = length
                        while remaining:
                            chunk = stream.read(min(65536, remaining))
                            if not chunk:
                                break
                            self.wfile.write(chunk)
                            remaining -= len(chunk)

            def _get(self):
                self._guard()
                route, q = self._query()
                if route == "/api/bootstrap":
                    self._reply(app.bootstrap(self.server.dashboard_token))
                elif route == "/api/watches":
                    if set(q) != {"db"}:
                        raise DashboardError("Theo dõi chỉ nhận tên database.")
                    self._reply(app.watches(q["db"]))
                elif route == "/api/jobs":
                    self._reply({"items": app.jobs()})
                elif re.fullmatch(r"/api/jobs/[a-f0-9]{32}", route):
                    self._reply(app.job(route.rsplit("/", 1)[1]))
                elif route == "/api/media":
                    self._media(q)
                elif route == "/api/message-media":
                    if set(q) - {"db", "id", "kind"} or not re.fullmatch(r"[1-9][0-9]{0,18}", q.get("id", "")):
                        raise DashboardError("Cần ID tin nhắn hợp lệ và kind image/video nếu chọn phần.")
                    with app.read_db(q.get("db")) as conn:
                        result = app.message_media(conn, int(q["id"]), kind=q.get("kind"))
                    self._reply(result)
                elif route.startswith("/api/"):
                    with app.read_db(q.pop("db", None)) as conn:
                        if route == "/api/overview":
                            result = app.overview(conn)
                        elif route == "/api/messages":
                            if q.pop("ids_only", "") == "1":
                                result = app.message_ids(conn, q.get("query", ""), q.get("label", ""), q.get("level", ""), q.get("username", ""), q.get("ids", ""), q.get("source", ""), kind=q.get("kind", ""))
                            else:
                                try:
                                    limit, offset = int(q.get("limit", "20")), int(q.get("offset", "0"))
                                except ValueError:
                                    raise DashboardError("limit/offset phải là số nguyên.") from None
                                result = app.messages(conn, q.get("query", ""), q.get("label", ""), q.get("level", ""), limit, offset, q.get("username", ""), q.get("ids", ""), q.get("source", ""), q.get("kind", ""))
                        elif re.fullmatch(r"/api/messages/[1-9][0-9]{0,12}", route):
                            result = app.message_detail(conn, int(route.rsplit("/", 1)[1]))
                        elif route == "/api/sources":
                            items = app.sources(conn)
                            result = {"items": items, "total": conn.execute("SELECT COUNT(*) FROM entities").fetchone()[0]}
                        elif route == "/api/search-results":
                            try:
                                limit = int(q.get("limit", "100"))
                            except ValueError:
                                raise DashboardError("limit phải là số nguyên.") from None
                            run_id = q.get("run_id")
                            if run_id is not None:
                                try:
                                    run_id = int(run_id)
                                except ValueError:
                                    raise DashboardError("run_id phải là số nguyên.") from None
                            exclude = q.get("exclude_collected", "1") not in ("0", "false", "False")
                            result = app.search_results(conn, limit, run_id, exclude)
                        elif route == "/api/runs":
                            result = {"items": app.runs(conn), "total": conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0]}
                        elif route == "/api/profiles":
                            result = app.profiles(conn, q.get("query", ""))
                        elif route == "/api/images":
                            if q:
                                raise DashboardError("Ảnh chỉ nhận tên cơ sở dữ liệu; quét và bản ghi luôn có giới hạn.")
                            result = app.images(conn)
                        elif route == "/api/videos":
                            result = app.videos(conn)
                        else:
                            raise DashboardError("Không tìm thấy API.", "not_found", 404)
                    self._reply(result)
                else:
                    # Only whitelisted asset types in the dedicated package directory.
                    name = "index.html" if route == "/" else unquote(route).lstrip("/")
                    path = STATIC_DIR / name
                    allowed = {".html", ".css", ".js", ".woff", ".woff2", ".png", ".jpg", ".jpeg", ".webp", ".svg", ".ico"}
                    if Path(name).is_absolute() or ".." in Path(name).parts or "\\" in name or path.suffix.lower() not in allowed or not path.resolve().is_relative_to(STATIC_DIR.resolve()) or path.is_symlink() or not path.is_file():
                        raise DashboardError("Không tìm thấy tài nguyên.", "not_found", 404)
                    if path.stat().st_size > 10 * 1024 * 1024:
                        raise DashboardError("Tài nguyên quá lớn.", "not_found", 404)
                    raw = path.read_bytes()
                    self._headers(200, mimetypes.guess_type(path.name)[0] or "application/octet-stream", len(raw))
                    if self.command != "HEAD":
                        self.wfile.write(raw)

            def _post(self):
                self._guard(mutation=True)
                route, q = self._query()
                if q or self.headers.get("Transfer-Encoding") or self.headers.get_content_type() != "application/json":
                    raise DashboardError("Cần JSON, không nhận query hoặc transfer encoding.")
                lengths = self.headers.get_all("Content-Length", [])
                if len(lengths) != 1 or not lengths[0].isdigit() or not 0 < int(lengths[0]) <= MAX_BODY:
                    raise DashboardError("JSON phải có Content-Length từ 1 đến 65536.")
                raw = self.rfile.read(int(lengths[0]))
                try:
                    def pairs(values):
                        result = {}
                        for k, v in values:
                            if k in result:
                                raise ValueError()
                            result[k] = v
                        return result
                    data = json.loads(raw, object_pairs_hook=pairs, parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
                except (ValueError, UnicodeError, RecursionError):
                    raise DashboardError("JSON không hợp lệ.") from None
                if route == "/api/settings":
                    self._reply(app.settings(data))
                elif route == "/api/watches":
                    self._reply(app.create_watch(data))
                elif re.fullmatch(r"/api/watches/[a-f0-9]{32}/(?:pause|resume|delete)", route):
                    self._reply(app.change_watch(route.split("/")[3], route.rsplit("/", 1)[1], data))
                elif route == "/api/jobs":
                    self._reply({"job": app.submit(data)}, 200)
                elif route == "/api/delete-source":
                    self._reply(app.delete_source(data))
                elif route == "/api/delete-message":
                    self._reply(app.delete_message(data))
                elif re.fullmatch(r"/api/jobs/[a-f0-9]{32}/cancel", route):
                    if data != {}:
                        raise DashboardError("Huỷ tác vụ nhận object rỗng.")
                    self._reply(app.cancel(route.split("/")[3]))
                else:
                    raise DashboardError("Không tìm thấy API.", "not_found", 404)

            def _run(self, action):
                self.connection.settimeout(10)
                try:
                    action()
                except DashboardError as exc:
                    self._reply({"error": str(exc), "code": exc.code}, exc.status)
                except (BrokenPipeError, ConnectionResetError, TimeoutError):
                    pass
                except (ValueError, TypeError, OSError, sqlite3.Error):
                    self._reply({"error": "Không xử lý được yêu cầu; dữ liệu hoặc đường dẫn không hợp lệ.", "code": "invalid_input"}, 400)

            def _share_gate(self):
                if app._share_key is None or loopback_client(self.client_address[0]):
                    return True
                decision = app._access(self)
                if decision is None:
                    return True
                status, body = _login_page(401)
                self._headers(status, "text/html; charset=utf-8", len(body))
                if self.command != "HEAD":
                    self.wfile.write(body)
                return False

            def _login(self):
                parsed = urlsplit(self.path)
                if parsed.path != "/login":
                    return self._share_gate() and self._run(self._post)
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    length = 0
                if length <= 0 or length > 2048:
                    status, page = _login_page(400)
                    self._headers(status, "text/html; charset=utf-8", len(page))
                    self.wfile.write(page)
                    return
                form = parse_qs(self.rfile.read(length).decode("utf-8", "replace"), keep_blank_values=True)
                supplied = (form.get("key") or [""])[0]
                address = self.client_address[0]
                # Check and update atomically so concurrent requests cannot bypass the limit.
                with app._login_lock:
                    if not app._allow_login_attempt(address):
                        status = 429
                    elif secrets.compare_digest(supplied, app._share_key or ""):
                        app._login_failures.pop(address, None)
                        status = 302
                    else:
                        app._login_failures.setdefault(address, []).append(time.monotonic())
                        status = 401
                if status == 429:
                    body = "Quá nhiều lần thử; chờ vài phút rồi thử lại.".encode()
                    self._headers(429, "text/plain; charset=utf-8", len(body))
                    self.wfile.write(body)
                    return
                if status == 302:
                    self.send_response(302)
                    self.send_header("Location", "/")
                    self.send_header("Set-Cookie", f"dashboard_access={app._access_token}; Path=/; HttpOnly; SameSite=Lax; Max-Age=604800")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                status, page = _login_page(401)
                self._headers(status, "text/html; charset=utf-8", len(page))
                self.wfile.write(page)

            def do_GET(self):
                if not self._share_gate():
                    return
                self._run(self._get)

            def do_HEAD(self):
                if not self._share_gate():
                    return
                self._run(self._get)

            def do_POST(self):
                if (app._share_key is not None and not loopback_client(self.client_address[0])
                        and urlsplit(self.path).path == "/login"):
                    return self._login()
                if not self._share_gate():
                    return
                self._run(self._post)

            def do_OPTIONS(self):
                self._run(lambda: (_ for _ in ()).throw(DashboardError("Không bật CORS.", "forbidden", 403)))

        class Server(ThreadingHTTPServer):
            daemon_threads = True
            request_queue_size = 16

            def __init__(self, address, handler):
                super().__init__(address, handler)
                self.allowed_hosts = allowed_hosts

            def server_close(self):
                super().server_close()
                app.close()

        server = Server((host, port), Handler)
        server.dashboard_token = secrets.token_urlsafe(32)
        return server

    def _allow_login_attempt(self, address: str) -> bool:
        """Check the failure limit, removing expired failures for every client."""
        now = time.monotonic()
        with self._login_lock:
            for client, failures in list(self._login_failures.items()):
                attempts = [stamp for stamp in failures if now - stamp < 600]
                if attempts:
                    self._login_failures[client] = attempts
                else:
                    del self._login_failures[client]
            return len(self._login_failures.get(address, [])) < 10

    def _access(self, handler):
        """Allow the access cookie or static assets; otherwise request login."""
        key = self._share_key
        if not key:
            return None
        token = self._access_token or ""
        cookie = handler.headers.get("Cookie", "")
        for part in cookie.split(";"):
            name, _, value = part.strip().partition("=")
            if name == "dashboard_access" and secrets.compare_digest(value, token):
                return None
        parsed = urlsplit(handler.path)
        if parsed.path.startswith("/assets/") or parsed.path in ("/style.css", "/logo.svg", "/favicon.ico"):
            return None
        return ("login", 401)


def _login_page(status=401):
    body = (
        "<!doctype html><html lang=\"vi\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
        "<title>Đăng nhập dashboard</title><link rel=\"stylesheet\" href=\"/style.css\"></head>"
        "<body class=\"auth-body\"><main class=\"auth-card\">"
        "<h1>Telegram OSINT System</h1>"
        "<p>Dashboard này được chia sẻ trong mạng LAN. Nhập khóa truy cập để tiếp tục.</p>"
        "<form method=\"post\" action=\"/login\"><label for=\"key\">Khóa truy cập</label>"
        "<input id=\"key\" name=\"key\" type=\"password\" autocomplete=\"current-password\" required>"
        "<button type=\"submit\">Mở dashboard</button></form>"
        "<p class=\"muted\">Chỉ chia sẻ khóa với người bạn tin cậy; dashboard dùng được phiên Telegram của bạn.</p>"
        "</main></body></html>"
    ).encode("utf-8")
    return status, body


def serve_dashboard(db_path=DEFAULT_DB, port=8765, open_browser=False, host="127.0.0.1", share_key=None, *, show_key=False):
    """Run the dashboard; loopback by default, LAN only with an explicit share key."""
    app = DashboardApp(db_path, share_key=share_key)
    server = app.create_server(port, host)
    url = f"http://127.0.0.1:{server.server_port}"
    if share_key:
        for name in sorted(lan_addresses()):
            print(f"Dashboard trong LAN: http://{name}:{server.server_port}/")
        if show_key:
            print(f"Khóa truy cập: {share_key}")
        else:
            print("Đang dùng khóa truy cập tùy chỉnh.")
        print("Chỉ chia sẻ với người tin cậy; dashboard dùng phiên Telegram và có thể phát sinh chi phí model.")
        if is_wsl():
            print("[i] WSL2: cần mở cổng từ Windows (portproxy/firewall) hoặc bật networkingMode=mirrored; xem docs/DASHBOARD.md.")
    else:
        print(f"Dashboard cục bộ: {url}")
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever(poll_interval=0.3)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
