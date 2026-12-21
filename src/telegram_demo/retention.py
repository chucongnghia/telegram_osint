"""Conservative retention plans; scanning never creates directories or databases."""
from __future__ import annotations

from contextlib import closing, contextmanager
import fcntl
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import time

from .private_io import (check_regular_db_file, ensure_private_db_file, private_directory,
                         private_regular_files, unlink_private_file)
from .sqlite_util import readonly_connection

LIVE_LOCK_SUFFIX = ".live-lock"

JOB_JSON_PATTERN = re.compile(r"dashboard_([0-9a-f]{32})\.json")
BACKUP_PATTERN = re.compile(r"[^/]*backup[^/]*\.sqlite3(?:\.enc)?")
BACKUP_FILE_PATTERN = re.compile(r"[^/]*backup[^/]*\.sqlite3(?:\.enc|-wal|-shm)?")


def prune_files(directory, pattern, plan):
    """Replan at deletion time and retain the original scan identity."""
    files = plan()
    current = plan()
    return sum(unlink_private_file(directory, name, pattern, expected=info)
               for name, info in files.items() if name in current)


@contextmanager
def readonly_snapshot(path):
    """Inspect a private SQLite backup, including committed WAL frames.

    SQLite owns all source descriptors and their locks. The read-only source
    connection may create WAL/SHM coordination files (see readonly_connection).
    Only the private copy is changed to DELETE journal mode.
    """
    with tempfile.TemporaryDirectory(prefix="tg-retention-") as temporary:
        target = Path(temporary) / "snapshot.sqlite3"
        ensure_private_db_file(target)
        with readonly_connection(path) as source:
            with closing(sqlite3.connect(target)) as dest:
                source.backup(dest)
                dest.execute("PRAGMA journal_mode=DELETE")
        with closing(sqlite3.connect(target.as_uri() + "?mode=ro", uri=True)) as conn:
            conn.row_factory = sqlite3.Row
            yield conn


@contextmanager
def dashboard_state(data_dir):
    """Read existing state and probe the same sidecar lease used by JobStore."""
    fd = None
    try:
        try:
            with private_directory(data_dir) as directory:
                check_regular_db_file("dashboard.sqlite3", dir_fd=directory)
                try:
                    check_regular_db_file("dashboard.sqlite3" + LIVE_LOCK_SUFFIX, dir_fd=directory)
                    fd = os.open("dashboard.sqlite3" + LIVE_LOCK_SUFFIX,
                                 os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
                except FileNotFoundError:
                    pass  # A scan must not create a missing lease file.
        except FileNotFoundError:
            yield None, False
            return
        live = False
        if fd is not None:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                live = True
        target = Path(data_dir).absolute() / "dashboard.sqlite3"
        with readonly_snapshot(target) as conn:
            yield conn, live
    finally:
        if fd is not None:
            os.close(fd)


def active_job_ids(data_dir):
    with dashboard_state(data_dir) as (conn, live):
        if not live or conn is None:
            return set()
        return {row[0] for row in conn.execute(
            "SELECT id FROM dashboard_jobs WHERE status NOT IN ('succeeded','failed','cancelled')")}


def watched_entity_ids(data_dir, database):
    # Retain paused watches too: they can be resumed with the same source ID.
    with dashboard_state(data_dir) as (conn, _):
        if conn is None or not conn.execute(
                "SELECT 1 FROM sqlite_master WHERE name='longterm_watches'").fetchone():
            return set()
        return {int(json.loads(row["source_json"])["id"]) for row in conn.execute(
            "SELECT database_path,source_json FROM longterm_watches")
            if Path(row["database_path"]).resolve() == Path(database).resolve()}


def job_file_plan(json_dir, data_dir, older_than=0, *, now=None):
    now = time.time() if now is None else now
    cutoff = now - max(600, older_than * 86400)
    active = active_job_ids(data_dir)
    return {name: info for name, info in private_regular_files(json_dir, JOB_JSON_PATTERN).items()
            if info.st_mtime < cutoff and JOB_JSON_PATTERN.fullmatch(name)[1] not in active}


def backup_plan(data_dir, active_db, keep):
    files = private_regular_files(data_dir, BACKUP_FILE_PATTERN)
    active = Path(active_db).expanduser().resolve()
    active_info = active.stat() if active.exists() else None

    def protected(name, info):
        return (Path(data_dir) / name).absolute() in {
            active, Path(str(active) + "-wal"), Path(str(active) + "-shm")
        } or (active_info is not None and (info.st_dev, info.st_ino) == (active_info.st_dev, active_info.st_ino))

    backups = sorted((name for name, info in files.items()
                      if BACKUP_PATTERN.fullmatch(name) and not protected(name, info)),
                     key=lambda name: (files[name].st_mtime_ns, name), reverse=True)
    selected = {}
    for name in backups[keep:]:
        for sibling in (name, name + "-wal", name + "-shm"):
            if sibling in files and not protected(sibling, files[sibling]):
                selected[sibling] = files[sibling]
    return selected
