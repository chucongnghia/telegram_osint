"""Atomic, private JSON output using only the standard library."""
from __future__ import annotations

import json
import os
from contextlib import contextmanager
from pathlib import Path
import tempfile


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
