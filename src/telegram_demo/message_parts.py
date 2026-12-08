"""Read-only, bounded message projections; never run OCR, vision, or migrations.

Only explicit collection media types establish parts. Image text is OCR evidence;
video text is timestamped semantic vision descriptions, never ASR or frame OCR.
The latest linked analysis (including failures) wins, independently per modality.
"""
from __future__ import annotations

import json
import math
import re
import sqlite3

MAX_CONTENT_CHARS = 16000
__all__ = ["message_kinds", "attach_message_parts"]


def _string(value):
    return value if isinstance(value, str) else None


def _object(value):
    if isinstance(value, dict):
        return value
    if isinstance(value, (str, bytes)):
        try:
            parsed = json.loads(value)
        except (ValueError, TypeError, RecursionError):
            return None
        return parsed if isinstance(parsed, dict) else None
    return None


def message_kinds(record) -> list[str]:
    """Return canonical image/video kinds from exact explicit media type tokens.

    A scalar token is tolerated for legacy records. Objects, nested containers,
    numbers, unknown tokens and caption substrings never establish a media kind.
    """
    if not isinstance(record, dict):
        return []
    values = record.get("media_types")
    if isinstance(values, str):
        values = [values]
    if not isinstance(values, (list, tuple)):
        return []
    tokens = {value.strip().lower() for value in values if isinstance(value, str)}
    return (["image"] if tokens & {"photo", "image"} else []) + (
        ["video"] if "video" in tokens else [])


def _fetch(conn, sql, args=()):
    """Work with both ordinary sqlite tuples and sqlite3.Row connections."""
    cursor = conn.execute(sql, args)
    names = [column[0] for column in cursor.description]
    return [dict(zip(names, row)) for row in cursor]


def _part(mid, kind):
    return {"id": f"{mid}:{kind}", "kind": kind, "content": "", "status": "pending",
            "analysis_id": None, "analysis_status": None, "label": None,
            "classification_model": None, "classification_status": None,
            "classification_stale": False, "error_code": None, "provider": None,
            "content_truncated": False}


def _content(part, value):
    part["content"] = value[:MAX_CONTENT_CHARS]
    part["content_truncated"] = len(value) > MAX_CONTENT_CHARS


def _error(part, source, default):
    part["status"] = "error"
    part["error_code"] = (_string(source.get("error_code"))
                          or _string(source.get("reason"))
                          or part["error_code"] or default)


def _ocr(part, source):
    if source is None:
        return
    if not isinstance(source, dict):
        _error(part, {}, "invalid_ocr_json")
        return
    part["provider"] = _string(source.get("provider"))
    status = source.get("status")
    if status == "error":
        _error(part, source, "ocr_error")
    elif status == "success":
        value = source.get("text")
        if not isinstance(value, str):
            _error(part, {}, "invalid_ocr_text")
        else:
            _content(part, value)
            part["status"] = "ready" if value.strip() else "empty"


def _vision(part, source):
    if source is None:
        return
    if not isinstance(source, dict):
        _error(part, {}, "invalid_vision_json")
        return
    part["provider"] = _string(source.get("provider"))
    if source.get("status") == "error":
        _error(part, source, "vision_error")
        return
    if source.get("status") != "success":
        return
    frames = source.get("frames")
    if not isinstance(frames, list):
        _error(part, {}, "invalid_vision_frames")
        return
    lines, invalid = [], False
    for frame in frames:
        if not isinstance(frame, dict) or not isinstance(frame.get("description"), str):
            invalid = True
            continue
        description = frame["description"].strip()
        if not description:
            continue
        timestamp = frame.get("timestamp")
        try:
            valid_time = (type(timestamp) in (int, float)
                          and math.isfinite(timestamp) and timestamp >= 0)
        except OverflowError:
            valid_time = False
        if not valid_time:
            invalid = True
            continue
        lines.append(f"[{timestamp:g}s] {description}")
    _content(part, "\n".join(lines))
    part["status"] = "ready" if lines else "empty"
    if invalid:
        part["status"] = "partial" if lines else "error"
        part["error_code"] = part["error_code"] or "invalid_vision_frames"


def _legacy_image(part, record):
    # Explicit structured failure/skipping wins over stale legacy ocr_text.
    source = record.get("ocr")
    if source is not None:
        _ocr(part, source)
    elif isinstance(record.get("ocr_text"), str):
        _ocr(part, {"status": "success", "text": record["ocr_text"]})


def _media_parts(conn, ids, tables, kind, image_vision=False):
    """At most two SELECTs per kind, regardless of the page's row count."""
    analysis_table, classification_table = f"{kind}_analyses", f"{kind}_classifications"
    if not ids or analysis_table not in tables:
        return {}, {}
    placeholders = ",".join("?" for _ in ids)
    evidence_column = "ocr_json" if kind == "image" else "vision_json"
    extra = ',vision_json' if kind == 'image' and image_vision else ''
    analyses = _fetch(conn, f"""SELECT id,message_row_id,status,error_code,{evidence_column}{extra}
        FROM {analysis_table} WHERE id IN (
            SELECT MAX(id) FROM {analysis_table}
            WHERE message_row_id IN ({placeholders}) GROUP BY message_row_id)""", ids)
    by_message = {item["message_row_id"]: item for item in analyses}
    if not analyses or classification_table not in tables:
        return by_message, {}
    analysis_ids = [item["id"] for item in analyses]
    placeholders = ",".join("?" for _ in analysis_ids)
    foreign_key = f"{kind}_analysis_id"
    classifications = _fetch(conn, f"""SELECT {foreign_key},status,label,model
        FROM {classification_table} WHERE id IN (
            SELECT MAX(id) FROM {classification_table}
            WHERE {foreign_key} IN ({placeholders}) GROUP BY {foreign_key})""", analysis_ids)
    return by_message, {item[foreign_key]: item for item in classifications}


def attach_message_parts(conn: sqlite3.Connection, rows: list[dict]) -> list[dict]:
    """Mutate and return rows with independent parts and exact media flags.

    Performs only SELECTs, at most six per nonempty page. Full records, paths,
    raw responses, transcripts and word boxes stay internal. Missing optional
    media tables yield pending parts, without creating or migrating anything.
    Classification provenance is bound to the chosen immutable analysis ID;
    classifications of older analyses or the caption never label a media part.
    """
    if not rows:
        return rows
    ids = list(dict.fromkeys(row.get("id") for row in rows
                            if type(row.get("id")) is int and row["id"] > 0))
    schema = _fetch(conn, "SELECT name,sql FROM sqlite_master WHERE type='table'")
    tables = {row['name'] for row in schema}
    image_vision = any(row['name'] == 'image_analyses' and re.search(r'\bvision_json\b', row['sql'] or '') for row in schema)
    records, text_lengths = {}, {}
    if ids and "messages" in tables:
        placeholders = ",".join("?" for _ in ids)
        for item in _fetch(conn, f"SELECT id,record_json,length(text) AS text_length "
                                f"FROM messages WHERE id IN ({placeholders})", ids):
            records[item["id"]] = _object(item["record_json"]) or {}
            text_lengths[item["id"]] = item["text_length"]
    media = {kind: _media_parts(conn, ids, tables, kind, image_vision) for kind in ("image", "video")}
    for row in rows:
        mid = row.get("id")
        record = records.get(mid, {})
        kinds = message_kinds(record)
        row["has_photo"], row["has_video"] = "image" in kinds, "video" in kinds
        parts = []
        text = _string(row.get("text")) or ""
        if text.strip() or not kinds:
            part = _part(mid, "text")
            _content(part, text)
            part["content_truncated"] |= (text_lengths.get(mid) or 0) > MAX_CONTENT_CHARS
            part["status"] = "ready" if text.strip() else "empty"
            for key in ("label", "classification_model", "classification_status"):
                part[key] = _string(row.get(key))
            part["classification_stale"] = bool(row.get("classification_stale", False))
            parts.append(part)
        for kind in kinds:
            part = _part(mid, kind)
            analyses, classifications = media[kind]
            analysis = analyses.get(mid)
            if analysis is None:
                if kind == "image":
                    _legacy_image(part, record)
            else:
                part["analysis_id"] = analysis["id"]
                part["analysis_status"] = _string(analysis["status"])
                part["error_code"] = _string(analysis["error_code"])
                column = "ocr_json" if kind == "image" else "vision_json"
                source = _object(analysis[column])
                if source is None and analysis[column] is not None:
                    _error(part, {}, "invalid_ocr_json" if kind == "image" else "invalid_vision_json")
                else:
                    (_ocr if kind == "image" else _vision)(part, source)
                if analysis["status"] == "error":
                    # A successful relevant stage remains visible but the latest
                    # failed analysis must never look like an unqualified success.
                    if part["status"] == "ready":
                        part["status"] = "partial"
                    else:
                        part["status"] = "error"
                    part["error_code"] = part["error_code"] or "analysis_error"
                visual = _object(analysis.get('vision_json')) or {}
                diagnostics = visual.get('diagnostics')
                if isinstance(diagnostics, dict):
                    safe = {key: diagnostics[key] for key in ('attempts', 'http_status')
                            if type(diagnostics.get(key)) is int}
                    if safe:
                        part['diagnostics'] = safe
                classification = classifications.get(analysis["id"])
                if classification is not None:
                    part["classification_status"] = _string(classification["status"])
                    part["classification_model"] = _string(classification["model"])
                    if classification["status"] == "success":
                        part["label"] = _string(classification["label"])
            parts.append(part)
        row["parts"] = parts
    return rows
