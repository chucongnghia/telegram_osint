"""Dashboard-only media search index, derived from the displayed message parts."""
from __future__ import annotations

import json

from .message_parts import attach_message_parts
from .vision_translations import frames_of, has_text, merge


def media_text_for(conn, message_row_id, caption="") -> str:
    # Keep storage's migration hook free of circular imports.
    from .storage import search_text

    row = {"id": message_row_id, "text": caption}
    attach_message_parts(conn, [row])
    chunks = []
    for part in row.get("parts", []):
        if part.get("kind") in ("image", "video"):
            content = part.get("content") or ""
            if content.strip():
                chunks.append(search_text(content))
            if part.get('analysis_id') is not None:
                kind = part['kind']
                analysis = conn.execute(f"SELECT vision_json FROM {kind}_analyses WHERE id=?",
                                        (part['analysis_id'],)).fetchone()
                try:
                    vision = json.loads(analysis[0]) if analysis else {}
                except (ValueError, TypeError):
                    vision = {}
                merge(conn, kind, part['analysis_id'], vision)
                for frame in frames_of(vision):
                    if isinstance(frame, dict) and has_text(frame.get('description_vi')):
                        chunks.append(search_text(frame['description_vi']))
    return " ".join(chunks).strip()


def reindex_message(conn, message_row_id):
    caption = conn.execute("SELECT text FROM messages WHERE id=?", (message_row_id,)).fetchone()
    if caption is None:
        return
    value = media_text_for(conn, message_row_id, caption[0] or "")
    conn.execute("UPDATE messages SET media_search_text=? WHERE id=?", (value, message_row_id))


def reindex_messages(conn, ids):
    for mid in ids:
        reindex_message(conn, mid)


def backfill(conn):
    """Index linked analyses without touching caption search or historical evidence."""
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    ids = set()
    for table in ("image_analyses", "video_analyses"):
        if table in tables:
            ids.update(r[0] for r in conn.execute(
                f"SELECT DISTINCT message_row_id FROM {table} WHERE message_row_id IS NOT NULL"))
    reindex_messages(conn, sorted(ids))
