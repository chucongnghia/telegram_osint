"""Shared watch Jev ledger and settings; reading these never starts a runner."""
from contextlib import contextmanager
from datetime import datetime, timezone
import os
from pathlib import Path
import sqlite3


SCHEMA = """
CREATE TABLE IF NOT EXISTS jev_usage (day TEXT PRIMARY KEY, classified INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS watch_settings (key TEXT PRIMARY KEY, value INTEGER NOT NULL);
"""


def usage(store, clock=None):
    now = clock() if clock else datetime.now(timezone.utc)
    day = now.astimezone(timezone.utc).date().isoformat()
    row = store.execute("SELECT classified FROM jev_usage WHERE day=?", (day,)).fetchone()
    setting = store.execute("SELECT value FROM watch_settings WHERE key='jev_daily_limit'").fetchone()
    return {"day": day, "classified": row[0] if row else 0, "limit": setting[0] if setting else 200}


def set_limit(store, limit):
    if type(limit) is not int or not 0 <= limit <= 1_000_000:
        raise ValueError("jev_daily_limit must be an integer from 0 to 1000000")
    with store:
        store.execute("INSERT INTO watch_settings(key,value) VALUES('jev_daily_limit',?) "
                      "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (limit,))


@contextmanager
def open_budget(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        os.fchmod(fd, 0o600)
    finally:
        os.close(fd)
    store = sqlite3.connect(path, timeout=10)
    try:
        store.executescript(SCHEMA)
        yield store
    finally:
        store.close()
