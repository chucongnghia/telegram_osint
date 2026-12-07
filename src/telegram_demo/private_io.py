"""Atomic, private JSON output using only the standard library."""
from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile


def write_private_json(path: str | os.PathLike[str], payload, *, indent=2) -> None:
    """Write UTF-8 JSON without a trailing newline, atomically with mode 0600.

    The temporary file is unique and in the target directory. Replacing a target
    symlink replaces the link itself; its referent is never opened for writing.
    """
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
            json.dump(payload, stream, ensure_ascii=False, indent=indent)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise
