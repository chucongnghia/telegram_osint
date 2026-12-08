"""Shared version for the heuristic rubric and its implementation."""
from __future__ import annotations

import hashlib
from collections.abc import Iterable
from pathlib import Path

from . import incitement

APP_VERSION = '0.1.0'
DASHBOARD_VERSION = '1.0'


def compute_analyzer_version(
    paths: Iterable[str | Path] = (
        Path(__file__).with_name("analyzer.py"),
        Path(__file__).with_name("incitement.py"),
    ),
) -> str:
    """Hash file bytes in the supplied order (analyzer, then incitement by default)."""
    digest = hashlib.sha256()
    for path in paths:
        digest.update(Path(path).read_bytes())
    return f"{incitement.RUBRIC_VERSION}+sha256:{digest.hexdigest()[:16]}"


ANALYZER_VERSION = compute_analyzer_version()
