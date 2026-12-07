"""Shared dashboard constants, errors, and value validation."""
from __future__ import annotations

import json
import math
import re
from datetime import datetime, timezone
from urllib.parse import urlsplit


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

TERMINAL = {"succeeded", "failed", "cancelled"}

LONG_JOB_KINDS = {"watch"}

LANE_WORKERS = {"short": 1, "long": 2}

CANCEL_GRACE_SECONDS = 3

WATCH_CANCEL_GRACE_SECONDS = 20

TERMINATE_GRACE_SECONDS = 2

KILL_GRACE_SECONDS = 2

WORKER_POLL_SECONDS = 0.5

CSP = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self'; img-src 'self'; media-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"

_LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost"}


class DashboardError(ValueError):
    def __init__(self, message, code="invalid_input", status=400):
        super().__init__(message)
        self.code, self.status = code, status


def _now():
    return datetime.now(timezone.utc).isoformat()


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
