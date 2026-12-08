"""Loopback-only, read-only browsing and explicitly submitted local CLI jobs.

No Telegram/model modules are imported while browsing. Dashboard workers own their
child processes; database browsing deliberately does not use storage.Database,
whose constructor migrates schemas. The web UI is not a remote administration API.
"""
from __future__ import annotations

from collections import deque as deque
from contextlib import closing as closing, contextmanager as contextmanager, suppress as suppress
from datetime import date as date, datetime as datetime, timedelta as timedelta, timezone as timezone
import hashlib as hashlib
import importlib.util  # noqa: F401 - public compatibility import
import ipaddress as ipaddress
import json as json
import mimetypes as mimetypes
import math as math
import os as os
from pathlib import Path as Path
import queue as queue
import re as re
import secrets as secrets
import signal as signal
import shutil as shutil
import socket as socket
import sqlite3 as sqlite3
import subprocess as subprocess
import sys as sys
import threading as threading
import time as time
import unicodedata as unicodedata
import urllib.error  # noqa: F401 - public compatibility import
import urllib.parse  # noqa: F401 - public compatibility import
import urllib.request  # noqa: F401 - public compatibility import
from http.server import BaseHTTPRequestHandler as BaseHTTPRequestHandler, ThreadingHTTPServer as ThreadingHTTPServer
from urllib.parse import parse_qs as parse_qs, quote as quote, unquote as unquote, urlsplit as urlsplit
import uuid as uuid
import webbrowser as webbrowser
from .analyzer import analysis_category_vi as analysis_category_vi
from .message_parts import attach_message_parts as attach_message_parts, message_kinds as message_kinds
from .incitement import (
    FLAGGED_LABELS as FLAGGED_LABELS,
    LABELS_VI as LABELS_VI,
    THRESHOLD_SUSPICIOUS as THRESHOLD_SUSPICIOUS,
)
from .time_range import parse_boundary as parse_boundary
from .paths import (
    DATA_DIR as DATA_DIR,
    JSON_DIR as JSON_DIR,
    MEDIA_DIR as MEDIA_DIR,
    PROJECT_ROOT as PROJECT_ROOT,
    SESSIONS_DIR as SESSIONS_DIR,
)
from .private_io import write_private_json as write_private_json
from .storage import (
    APPLICATION_ID as APPLICATION_ID,
    DEFAULT_DB as DEFAULT_DB,
    Database as Database,
    search_text as search_text,
)

# Compatibility exports: dashboard_service remains the public import path.
from .dashboard_core.common import (
    MAX_BODY as MAX_BODY,
    IMAGE_TYPES as IMAGE_TYPES,
    VIDEO_TYPES as VIDEO_TYPES,
    IMAGE_OCR_TYPES as IMAGE_OCR_TYPES,
    MEDIA_TYPES as MEDIA_TYPES,
    _COLLECTED_SOURCE_SQL as _COLLECTED_SOURCE_SQL,
    TERMINAL as TERMINAL,
    LONG_JOB_KINDS as LONG_JOB_KINDS,
    LANE_WORKERS as LANE_WORKERS,
    CANCEL_GRACE_SECONDS as CANCEL_GRACE_SECONDS,
    TERMINATE_GRACE_SECONDS as TERMINATE_GRACE_SECONDS,
    KILL_GRACE_SECONDS as KILL_GRACE_SECONDS,
    WORKER_POLL_SECONDS as WORKER_POLL_SECONDS,
    CSP as CSP,
    _LOOPBACK_HOSTS as _LOOPBACK_HOSTS,
    DashboardError as DashboardError,
    _now as _now,
    _text as _text,
    _number_text as _number_text,
    _integer as _integer,
    _boolean as _boolean,
    _is_loopback_host as _is_loopback_host,
    _vision_endpoint as _vision_endpoint,
    _vision_model_name as _vision_model_name,
    _secret_key as _secret_key,
    _json as _json,
    _safe_url as _safe_url,
    _public_value as _public_value,
)
from .dashboard_core.jobs import JobStore as JobStore, JobsMixin
from .dashboard_core.job_builder import JobBuilderMixin
from .dashboard_core.cases import CasesMixin
from .dashboard_core.database import DatabaseMixin
from .dashboard_core.queries import QueriesMixin
from .dashboard_core.media import (
    _CDN_VIDEO as _CDN_VIDEO,
    _CDN_IMAGE as _CDN_IMAGE,
    _PHOTO_ELEMENT as _PHOTO_ELEMENT,
    _preview_name as _preview_name,
    MediaMixin,
)
from .dashboard_core.watches import WatchesMixin
from .dashboard_core.settings import SettingsMixin
from .dashboard_core.http import HttpMixin, _login_page as _login_page
from .dashboard_core.accounts import (
    AccountStore, AccountsMixin, hash_password as hash_password, verify_password as verify_password,
)


STATIC_DIR = Path(__file__).with_name("dashboard")


def preview_dir() -> Path:
    return MEDIA_DIR / "previews"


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


class DashboardApp(JobsMixin, JobBuilderMixin, MediaMixin, QueriesMixin, AccountsMixin,
                   CasesMixin, DatabaseMixin, WatchesMixin, SettingsMixin, HttpMixin):
    def __init__(self, db_path=DEFAULT_DB, share_key=None):
        self.db_path = Path(db_path).expanduser().absolute()
        self._share_key = share_key
        self._access_token = secrets.token_urlsafe(32) if share_key else None
        self._login_failures = {}
        self._username_login_failures = {}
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
        # Authentication storage is mandatory: never fall back to open access on IO errors.
        self._accounts = AccountStore(DATA_DIR / "dashboard.sqlite3")
        self._dummy_password_hash = hash_password(secrets.token_urlsafe(32))
        self._open_store()
        self._load_secrets()
        # Explicitly enabled alerts need the engine even when no watches exist.
        from .alerts import load_config
        try:
            if load_config(_secrets_path())["enabled"]:
                self._watch_call("start")
        except (OSError, ValueError):
            pass


def serve_dashboard(db_path=DEFAULT_DB, port=8765, open_browser=False, host="127.0.0.1", share_key=None, *, show_key=False):
    """Run the dashboard; loopback by default, LAN only with an explicit share key."""
    app = DashboardApp(db_path, share_key=share_key)
    server = app.create_server(port, host)
    from .maintenance import MaintenanceWorker
    maintenance_worker = MaintenanceWorker(DATA_DIR / 'dashboard.sqlite3', app.db_path)
    url = f"http://127.0.0.1:{server.server_port}"
    if app.accounts_enabled is True:
        print(f"Dashboard: {url}")
        print("Tài khoản và phân quyền đang bật; tài khoản thay thế --share/--share-key: khóa chia sẻ không còn cấp quyền truy cập.")
        if share_key:
            for name in sorted(lan_addresses()):
                print(f"Dashboard trong LAN: http://{name}:{server.server_port}/")
    elif share_key:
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
        maintenance_worker.close()
        server.server_close()
