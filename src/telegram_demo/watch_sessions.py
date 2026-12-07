"""Read-only selection of existing user sessions for dashboard and watch CLI."""
from contextlib import closing
from pathlib import Path
import re
import sqlite3


def watch_session(directory: Path, raw: str = "") -> str:
    raw = raw.strip()
    sessions = sorted(p.stem for p in directory.glob("*.session")
                      if p.is_file() and not p.is_symlink()
                      and re.fullmatch(r"[A-Za-z0-9_-]{1,100}", p.stem))[:100]
    if not raw:
        # Prefer the CLI default, then the most recently used user session.
        # Inspect only auth-key presence, never return or log key material.
        candidates = []
        for name in sessions:
            if name == "tg_session" or name.startswith("tg_session_"):
                path = directory / f"{name}.session"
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
        raise ValueError(
            "Chưa có phiên Telegram đã đăng nhập. Chạy main.py api --login bằng CLI rồi thử lại.")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", raw) or raw not in sessions:
        raise ValueError("Phiên Telegram không tồn tại; đăng nhập lại bằng CLI rồi thử lại.")
    if not (raw == "tg_session" or raw.startswith("tg_session_")):
        # Existing CLI prepends tg_session_ to arbitrary names.
        raise ValueError("Tên phiên chưa được CLI hỗ trợ trực tiếp; cần dùng phiên tg_session*.")
    return raw
