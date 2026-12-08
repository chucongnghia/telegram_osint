"""Conservative retention plans; scanning never creates directories or databases."""
from __future__ import annotations

from contextlib import closing, contextmanager
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import tempfile
import time

from .private_io import private_directory, private_regular_files, unlink_private_file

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
    """Inspect a stable private copy, including committed WAL frames.

    Even mode=ro SQLite can create WAL/SHM beside a closed source database and
    change shared-memory read marks. Copy without opening source SQLite, retry
    concurrent changes, and let SQLite recover its WAL index only in temp space.
    """
    path = Path(path).expanduser().absolute()
    with tempfile.TemporaryDirectory(prefix="tg-retention-") as temporary:
        target = Path(temporary) / "snapshot.sqlite3"
        for attempt in range(3):
            signatures = {}
            with private_directory(path.parent) as directory:
                for suffix in ("", "-wal"):
                    name = path.name + suffix
                    try:
                        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=directory)
                    except FileNotFoundError:
                        if not suffix:
                            raise
                        signatures[name] = None
                        Path(str(target) + suffix).unlink(missing_ok=True)
                        continue
                    with os.fdopen(fd, "rb") as source:
                        info = os.fstat(source.fileno())
                        if not stat.S_ISREG(info.st_mode):
                            raise ValueError("Database/WAL phải là file thường")
                        signatures[name] = info
                        dest = Path(str(target) + suffix)
                        with dest.open("wb") as stream:
                            os.chmod(dest, 0o600)
                            shutil.copyfileobj(source, stream)

                def signature(info):
                    return None if info is None else (info.st_dev, info.st_ino, info.st_size,
                                                      info.st_mtime_ns, info.st_ctime_ns)

                stable = True
                for name, before in signatures.items():
                    try:
                        after = os.stat(name, dir_fd=directory, follow_symlinks=False)
                    except FileNotFoundError:
                        after = None
                    stable &= signature(before) == signature(after)
                if stable:
                    break
        else:
            raise ValueError("Database đang thay đổi; hãy thử xem trước lại sau")
        with closing(sqlite3.connect(target.as_uri() + "?mode=ro", uri=True)) as conn:
            conn.row_factory = sqlite3.Row
            yield conn


@contextmanager
def dashboard_state(data_dir):
    """Read existing state only, rejecting symlink ancestors and database files."""
    try:
        with private_directory(data_dir) as directory:
            fd = os.open("dashboard.sqlite3", os.O_RDONLY | os.O_NOFOLLOW, dir_fd=directory)
    except FileNotFoundError:
        yield None, False
        return
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            live = False
        except BlockingIOError:
            live = True
        target = Path(data_dir).absolute() / "dashboard.sqlite3"
        with readonly_snapshot(target) as conn:
            yield conn, live
    finally:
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
