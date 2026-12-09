"""Shared SQLite connection setup."""
import sqlite3
import time


def enable_wal(conn: sqlite3.Connection, *, timeout: float) -> str:
    """Enable WAL, retrying lock upgrades that bypass SQLite's busy timeout."""
    if conn.in_transaction:
        raise sqlite3.ProgrammingError("Cannot enable WAL inside a transaction")
    deadline = time.monotonic() + timeout
    delay = 0.005
    while True:
        try:
            return conn.execute("PRAGMA journal_mode=WAL").fetchone()[0].lower()
        except sqlite3.OperationalError as exc:
            if not any(word in str(exc).lower() for word in ("locked", "busy")):
                raise
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise
            time.sleep(min(delay, remaining))
            delay = min(delay * 2, 0.1)
