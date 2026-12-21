"""Atomic, private JSON output using only the standard library."""
from __future__ import annotations

import json
import errno
import os
import stat
from contextlib import contextmanager
from pathlib import Path
import tempfile


def check_regular_db_file(path, *, dir_fd=None):
    """Validate a DB entry without opening an fd that could drop SQLite locks."""
    info = os.lstat(path, dir_fd=dir_fd)
    if stat.S_ISLNK(info.st_mode):
        raise OSError(errno.ELOOP, os.strerror(errno.ELOOP), os.fspath(path))
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("Database/WAL phải là file thường")
    return info


def ensure_private_db_file(path, *, dir_fd=None):
    """Create privately or chmod an existing DB, never opening an existing inode.

    Closing *any* raw descriptor for an existing DB drops this process's SQLite
    fcntl locks. O_EXCL makes closing the newly created descriptor safe. Callers
    using private_directory can retain their ancestor protection via dir_fd.
    """
    while True:
        try:
            info = check_regular_db_file(path, dir_fd=dir_fd)
        except FileNotFoundError:
            try:
                fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW,
                             0o600, dir_fd=dir_fd)
            except FileExistsError:
                continue
            os.close(fd)
            return
        if stat.S_IMODE(info.st_mode) != 0o600:
            os.chmod(path, 0o600, dir_fd=dir_fd, follow_symlinks=False)
        return


@contextmanager
def private_directory(path):
    """Open a directory through symlink-free components for bounded cleanup."""
    path = Path(os.path.abspath(path))
    fd = os.open(path.anchor, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in path.parts[1:]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def private_regular_files(directory, pattern):
    """Return direct, strictly matching regular files, without following links."""
    result = {}
    try:
        with private_directory(directory) as fd:
            for name in os.listdir(fd):
                if not pattern.fullmatch(name):
                    continue
                try:
                    info = os.stat(name, dir_fd=fd, follow_symlinks=False)
                except FileNotFoundError:
                    continue
                if stat.S_ISREG(info.st_mode):
                    result[name] = info
    except FileNotFoundError:
        pass
    return result


def unlink_private_file(directory, name, pattern, *, expected=None):
    """Unlink only a matching regular entry; optionally require its scan identity.

    unlink never follows the final component, including a concurrent replacement
    by a symlink. Directory descriptors prevent ancestor replacement races.
    """
    if not pattern.fullmatch(name):
        return False
    try:
        with private_directory(directory) as fd:
            info = os.stat(name, dir_fd=fd, follow_symlinks=False)
            if not stat.S_ISREG(info.st_mode):
                return False
            if expected is not None and (info.st_dev, info.st_ino, info.st_mtime_ns) != (
                    expected.st_dev, expected.st_ino, expected.st_mtime_ns):
                return False
            os.unlink(name, dir_fd=fd)
            return True
    except FileNotFoundError:
        return False


def write_private_json(path: str | os.PathLike[str], payload, *, indent=2) -> None:
    """Write UTF-8 JSON without a trailing newline, atomically with mode 0600.

    The temporary file is unique and in the target directory. Replacing a target
    symlink replaces the link itself; its referent is never opened for writing.
    """
    with _private_text(path) as stream:
        json.dump(payload, stream, ensure_ascii=False, indent=indent)


def write_private_jsonl(path: str | os.PathLike[str], rows) -> None:
    """Atomically write UTF-8 JSONL (including an empty iterable), mode 0600."""
    with _private_text(path) as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")


@contextmanager
def _private_text(path):
    """Share the private, atomic replacement contract for JSON and JSONL."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(
        dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        try:
            stream = os.fdopen(descriptor, "w", encoding="utf-8")
        except BaseException:
            os.close(descriptor)
            raise
        with stream:
            yield stream
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise
