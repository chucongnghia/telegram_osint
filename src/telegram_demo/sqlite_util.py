"""Shared SQLite connection setup."""
from contextlib import closing, contextmanager
from pathlib import Path
import sqlite3
import time

from .private_io import check_regular_db_file, private_directory


@contextmanager
def readonly_connection(path):
    """Open through SQLite so its VFS coordinates descriptors and POSIX locks.

    Always use mode=ro, including for WAL databases: immutable=1 can silently
    ignore committed WAL frames and is unsafe with concurrent writers. SQLite
    may create WAL/SHM sidecars for a closed WAL database; those are intentional
    coordination files, and no application data or schema is changed.
    """
    path = Path(path).expanduser().absolute()
    with private_directory(path.parent) as directory:
        check_regular_db_file(path.name, dir_fd=directory)
        for suffix in ('-wal', '-shm', '-journal'):
            try:
                check_regular_db_file(path.name + suffix, dir_fd=directory)
            except FileNotFoundError:
                pass
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as conn:
            yield conn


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
