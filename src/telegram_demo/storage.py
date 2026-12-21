"""SQLite persistence for Telegram tools (stdlib only).

SQLite is canonical; JSON files are per-run exports of collected evidence.
Each successful collection retains its JSON payload, subject to explicit deletion.
Normalized tables support deduplication and queries; snapshots preserve old scores.
No Telegram credentials or session keys belong in this database.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import stat
import unicodedata
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING

from . import paths, versions
from .paths import DATA_DIR
from .sqlite_util import enable_wal
from .private_io import ensure_private_db_file
from .video_schema import VIDEO_SCHEMA
from .image_schema import IMAGE_SCHEMA
from .vision_translations import SCHEMA as VISION_TRANSLATIONS_SCHEMA
from . import reviews, propagation, content_search
from .cases import CASE_SCHEMA, CasesMixin

if TYPE_CHECKING:
    from .collection_jev import CollectionJev


@dataclass(frozen=True)
class StorageConfig:
    path: str | None
    tool: str
    jev: CollectionJev | None


SCHEMA_VERSION = 14
APPLICATION_ID = 0x54475343  # TGSC; never mistake a Telethon session for app data
DEFAULT_DB = DATA_DIR / "telegram.sqlite3"
_config: StorageConfig | None = None

CLASSIFICATION_SCHEMA = """
CREATE TABLE IF NOT EXISTS message_classifications (
    id INTEGER PRIMARY KEY,
    message_row_id INTEGER REFERENCES messages(id) ON DELETE SET NULL,
    batch_id TEXT NOT NULL, created_at TEXT NOT NULL,
    provider TEXT NOT NULL, model TEXT NOT NULL, backend_key TEXT NOT NULL,
    rubric_version TEXT NOT NULL, rubric_json TEXT NOT NULL,
    input_sha256 TEXT NOT NULL, input_text TEXT NOT NULL,
    source_json TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('success','error','skipped')),
    label TEXT, probabilities_json TEXT, response_json TEXT, error_code TEXT,
    CHECK((status='success' AND label IS NOT NULL) OR
          (status!='success' AND label IS NULL))
);
CREATE INDEX IF NOT EXISTS idx_classifications_cache
    ON message_classifications(message_row_id,input_sha256,rubric_version,backend_key,status);
CREATE INDEX IF NOT EXISTS idx_classifications_label ON message_classifications(label);
"""

IDENTITY_AUDIT_SCHEMA = """
CREATE TABLE IF NOT EXISTS entity_alias_history (
    id INTEGER PRIMARY KEY,
    namespace TEXT NOT NULL, username TEXT NOT NULL COLLATE NOCASE,
    entity_id INTEGER NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    telegram_id TEXT, first_seen TEXT NOT NULL, last_seen TEXT NOT NULL,
    run_id INTEGER
);
CREATE INDEX IF NOT EXISTS idx_alias_history_binding
    ON entity_alias_history(namespace, username, id);
CREATE INDEX IF NOT EXISTS idx_alias_history_entity ON entity_alias_history(entity_id);
CREATE TABLE IF NOT EXISTS entity_merges (
    id INTEGER PRIMARY KEY, merged_at TEXT NOT NULL, run_id INTEGER,
    namespace TEXT NOT NULL, username TEXT NOT NULL COLLATE NOCASE,
    old_entity_id INTEGER NOT NULL,
    new_entity_id INTEGER NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    new_telegram_id TEXT, messages_moved INTEGER NOT NULL,
    messages_merged INTEGER NOT NULL, details_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_merges_new_entity ON entity_merges(new_entity_id);
CREATE INDEX IF NOT EXISTS idx_merges_old_entity ON entity_merges(old_entity_id);
"""

MESSAGE_VERSIONS_SCHEMA = """
CREATE TABLE IF NOT EXISTS message_versions (
    id INTEGER PRIMARY KEY,
    message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    captured_at TEXT NOT NULL, run_id INTEGER NULL,
    text TEXT NOT NULL, record_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_message_versions_message ON message_versions(message_id);
"""

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, tool TEXT NOT NULL,
    backend TEXT NOT NULL, source TEXT NOT NULL, namespace TEXT NOT NULL,
    import_key TEXT UNIQUE, payload_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS entities (
    id INTEGER PRIMARY KEY, namespace TEXT NOT NULL, peer_type TEXT,
    telegram_id TEXT, username TEXT, title TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT 'unknown', first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    UNIQUE(namespace, peer_type, telegram_id)
);
CREATE TABLE IF NOT EXISTS entity_aliases (
    namespace TEXT NOT NULL, username TEXT NOT NULL COLLATE NOCASE,
    entity_id INTEGER NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    PRIMARY KEY(namespace, username)
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY,
    entity_id INTEGER NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    message_id TEXT NOT NULL, text TEXT NOT NULL DEFAULT '',
    search_text TEXT NOT NULL DEFAULT '', media_search_text TEXT NOT NULL DEFAULT '',
    posted_at TEXT, url TEXT,
    collected_at TEXT, record_json TEXT NOT NULL,
    deleted_at TEXT, edited_at TEXT,
    UNIQUE(entity_id, message_id)
);
CREATE TABLE IF NOT EXISTS run_messages (
    run_id INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    PRIMARY KEY(run_id, message_id)
);
CREATE TABLE IF NOT EXISTS analyses (
    run_id INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    score INTEGER, level TEXT, category TEXT, analyzer_version TEXT,
    analysis_json TEXT NOT NULL, PRIMARY KEY(run_id, message_id)
);
CREATE TABLE IF NOT EXISTS profile_snapshots (
    run_id INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    entity_id INTEGER NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    fetched_at TEXT, profile_json TEXT NOT NULL,
    PRIMARY KEY(run_id, entity_id)
);
CREATE TABLE IF NOT EXISTS common_groups (
    run_id INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    owner_id INTEGER NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    group_id INTEGER NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    observer TEXT NOT NULL DEFAULT '', group_json TEXT NOT NULL,
    PRIMARY KEY(run_id, owner_id, group_id)
);
CREATE TABLE IF NOT EXISTS group_summaries (
    run_id INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    entity_id INTEGER NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    score INTEGER, level TEXT, summary_json TEXT NOT NULL,
    PRIMARY KEY(run_id, entity_id)
);
CREATE TABLE IF NOT EXISTS search_results (
    run_id INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    entity_id INTEGER NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    keywords_json TEXT NOT NULL, result_json TEXT NOT NULL,
    PRIMARY KEY(run_id, entity_id)
);
CREATE TABLE IF NOT EXISTS invite_links (
    run_id INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    invite TEXT NOT NULL, record_json TEXT NOT NULL,
    PRIMARY KEY(run_id, invite)
);
CREATE INDEX IF NOT EXISTS idx_messages_time ON messages(posted_at);
CREATE INDEX IF NOT EXISTS idx_analyses_score ON analyses(score);
CREATE INDEX IF NOT EXISTS idx_entities_username ON entities(username COLLATE NOCASE);
""" + CLASSIFICATION_SCHEMA + VIDEO_SCHEMA + IMAGE_SCHEMA + IDENTITY_AUDIT_SCHEMA + MESSAGE_VERSIONS_SCHEMA + reviews.REVIEW_SCHEMA + CASE_SCHEMA + propagation.SCHEMA + content_search.SCHEMA + VISION_TRANSLATIONS_SCHEMA


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def search_text(text: str) -> str:
    """Fold search input independently of the verbatim stored message/layout."""
    text = unicodedata.normalize("NFD", text.lower().replace("đ", "d"))
    text = "".join(c for c in text if unicodedata.category(c) != "Mn")
    return " ".join(text.split())


# Shared by collected-source browsing and durable watch eligibility.
COLLECTED_SOURCE_SQL = """(
    EXISTS (SELECT 1 FROM messages collected WHERE collected.entity_id=e.id)
    OR EXISTS (SELECT 1 FROM group_summaries collected_summary WHERE collected_summary.entity_id=e.id)
)"""


def watch_source_rows(conn, source_id=None):
    """Collected Telegram chats/channels, including legacy web channel rows."""
    sql = f"""SELECT e.* FROM entities e WHERE {COLLECTED_SOURCE_SQL}
        AND e.namespace='telegram'
        AND lower(COALESCE(e.kind,'')) NOT IN ('user','bot')
        AND e.peer_type IN ('channel','chat')"""
    args = ()
    if source_id is not None:
        sql += " AND e.id=?"
        args = (source_id,)
    return [dict(row) for row in conn.execute(sql + " ORDER BY e.title COLLATE NOCASE,e.id", args)]


def add_storage_arguments(parser, *, collection: bool = False) -> None:
    parser.add_argument("--db", default=os.environ.get("TELEGRAM_DB_PATH") or str(DEFAULT_DB),
                        metavar="FILE", help="SQLite database (mặc định data/telegram.sqlite3)")
    parser.add_argument("--no-db", action="store_true", help="không lưu SQLite trong lần chạy này")
    if collection:
        from .collection_jev import add_collection_jev_arguments
        add_collection_jev_arguments(parser)


def reset_storage() -> None:
    """Clear the installed invocation configuration (also used by tests)."""
    global _config
    _config = None


def configure_storage(args, tool: str) -> StorageConfig:
    global _config
    # Clear previous in-process CLI state before validating a new invocation.
    reset_storage()
    jev = None
    if getattr(args, "jev", False) and any(
        getattr(args, name, False) for name in ("report", "login", "login_bot")
    ):
        raise RuntimeError("--jev chỉ dùng khi thu thập tin, không dùng với --report/--login")
    if getattr(args, "jev", False) and getattr(args, "setup_bot", None) is not None:
        raise RuntimeError("--jev không dùng với --setup-bot")
    if hasattr(args, "jev"):
        from .collection_jev import CollectionJev
        try:
            jev = CollectionJev.from_args(args)
        except ValueError as exc:
            raise RuntimeError(str(exc)) from None
    _config = StorageConfig(
        path=None if getattr(args, "no_db", False) else str(args.db), tool=tool, jev=jev)
    return _config


def classify_run(run_id: int | None) -> None:
    """Classify an already committed run, optionally after its JSON export."""
    config = _config
    if run_id is not None and config is not None and config.path is not None and config.jev is not None:
        config.jev.process_run(config.path, run_id)


def persist_payload(payload: dict | list, source: str = "", *, classify: bool = True) -> int | None:
    config = _config
    if config is None or config.path is None:
        return None
    try:
        with Database(config.path) as db:
            run_id = db.save_payload(payload, tool=config.tool, source=source,
                                     analyzer_version=versions.ANALYZER_VERSION)
    except (sqlite3.Error, OSError, ValueError, TypeError) as exc:
        raise RuntimeError(f"Không lưu được SQLite '{config.path}': {exc}") from exc
    print(f"[i] SQLite: run #{run_id} → {config.path}")
    # Commit collection first, then release its connection before any paid call.
    # A Jev failure must never roll back original collection/heuristic evidence.
    if classify:
        classify_run(run_id)
    return run_id


class Database(CasesMixin):
    def __init__(self, path: str | Path = DEFAULT_DB, *, readonly: bool = False):
        self.path = str(path)
        self.conn: sqlite3.Connection | None = None
        try:
            if readonly:
                from .retention import readonly_snapshot

                target = Path(self.path).expanduser().absolute()
                self.path = str(target)
                self._readonly_context = readonly_snapshot(target)
                self.conn = self._readonly_context.__enter__()
                if (self.conn.execute("PRAGMA application_id").fetchone()[0] != APPLICATION_ID
                        or self.conn.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION):
                    raise ValueError("Database cần được khởi tạo/nâng cấp trước khi xem trước dọn dữ liệu")
                return
            if self.path != ":memory:":
                target = Path(self.path).expanduser().absolute()
                target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                # Create with restrictive permissions before SQLite opens it.
                ensure_private_db_file(target)
                self.path = str(target)
            self.conn = sqlite3.connect(self.path, timeout=30)
            self.conn.row_factory = sqlite3.Row
            self.conn.execute("PRAGMA foreign_keys=ON")
            self.conn.execute("BEGIN")
            try:
                version = self.conn.execute("PRAGMA user_version").fetchone()[0]
                app_id = self.conn.execute("PRAGMA application_id").fetchone()[0]
                if version not in (0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, SCHEMA_VERSION):
                    raise ValueError(f"Schema version {version} chưa được hỗ trợ (cần {SCHEMA_VERSION})")
                if version != 0 and app_id != APPLICATION_ID:
                    raise ValueError("Database không thuộc ứng dụng Telegram scanner")
                if version == 0:
                    existing = self.conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                    ).fetchall()
                    if existing:
                        raise ValueError("Không khởi tạo trên database không thuộc ứng dụng (ví dụ session Telethon)")
            finally:
                self.conn.rollback()
            if version == 0:
                self.conn.executescript("BEGIN IMMEDIATE;\n" + SCHEMA)
            if version in (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13):
                # Additive migration: no historical runs/scores/evidence are rewritten.
                additions = (((CLASSIFICATION_SCHEMA if version == 1 else "") +
                              (VIDEO_SCHEMA if version < 3 else "") +
                              (IMAGE_SCHEMA if version < 4 else "") +
                              IDENTITY_AUDIT_SCHEMA + MESSAGE_VERSIONS_SCHEMA)
                             if version < 7 else "") + reviews.REVIEW_SCHEMA + CASE_SCHEMA + propagation.SCHEMA + content_search.SCHEMA + VISION_TRANSLATIONS_SCHEMA
                backfill = """
                    INSERT INTO entity_alias_history
                        (namespace,username,entity_id,telegram_id,first_seen,last_seen)
                    SELECT a.namespace,a.username,e.id,e.telegram_id,e.first_seen,e.last_seen
                    FROM entity_aliases a JOIN entities e ON e.id=a.entity_id
                    WHERE NOT EXISTS (SELECT 1 FROM entity_alias_history h
                        WHERE h.namespace=a.namespace AND h.username=a.username);
                """
                self.conn.executescript("BEGIN IMMEDIATE;\n" + additions + (backfill if version < 7 else ""))
            if 0 < version < 9:
                if not self.conn.in_transaction:
                    self.conn.execute("BEGIN IMMEDIATE")
                columns = {r[1] for r in self.conn.execute("PRAGMA table_info(messages)")}
                for column in ("deleted_at", "edited_at"):
                    if column not in columns:
                        self.conn.execute(f"ALTER TABLE messages ADD COLUMN {column} TEXT")
            if 0 < version < 11:
                propagation.backfill(self.conn)
            if version < SCHEMA_VERSION:
                from . import search_index

                if not self.conn.in_transaction:
                    self.conn.execute("BEGIN IMMEDIATE")
                columns = {r[1] for r in self.conn.execute("PRAGMA table_info(messages)")}
                if "media_search_text" not in columns:
                    self.conn.execute("ALTER TABLE messages ADD COLUMN media_search_text TEXT NOT NULL DEFAULT ''")
                search_index.backfill(self.conn)
                self.conn.execute("CREATE INDEX IF NOT EXISTS idx_messages_deleted ON messages(deleted_at) WHERE deleted_at IS NOT NULL")
                self._create_message_indexes()
                self.conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
                self.conn.execute(f"PRAGMA application_id={APPLICATION_ID}")
                self.conn.commit()
            enable_wal(self.conn, timeout=30)
            self.conn.execute("PRAGMA synchronous=NORMAL")
        except Exception:
            self.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self) -> None:
        if self.conn is not None:
            self.conn.close()
            self.conn = None
        context = getattr(self, "_readonly_context", None)
        if context is not None:
            self._readonly_context = None
            context.__exit__(None, None, None)

    @contextmanager
    def transaction(self):
        with self.conn:
            yield

    def add_review(self, message_row_id, *, status, label=None, flag=None, note='', reviewer) -> dict:
        """Append a judgement with a consistent snapshot of the reviewed evidence."""
        reviews.positive_id(message_row_id)
        reviewer = reviews.validate_review(status=status, label=label, flag=flag, note=note, reviewer=reviewer)
        with self.conn:
            if not self.conn.in_transaction:
                self.conn.execute('BEGIN IMMEDIATE')
            message = self.conn.execute('SELECT text FROM messages WHERE id=?', (message_row_id,)).fetchone()
            if message is None:
                raise ValueError('Không tìm thấy tin nhắn cần duyệt')
            analysis = self.conn.execute(
                'SELECT score,category,analyzer_version FROM analyses WHERE message_id=? ORDER BY run_id DESC LIMIT 1',
                (message_row_id,)).fetchone()
            classification = self.conn.execute(
                'SELECT label FROM message_classifications WHERE message_row_id=? ORDER BY id DESC LIMIT 1',
                (message_row_id,)).fetchone()
            cursor = self.conn.execute("""INSERT INTO message_reviews
                (message_row_id,status,label,flag,note,reviewer,created_at,heuristic_score,
                 heuristic_category,analyzer_version,jev_label,text_sha256)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                (message_row_id, status, label, None if flag is None else int(flag), note, reviewer, now(),
                 analysis['score'] if analysis else None, analysis['category'] if analysis else None,
                 analysis['analyzer_version'] if analysis else None,
                 classification['label'] if classification else None,
                 hashlib.sha256(message['text'].encode('utf-8')).hexdigest()))
            result = dict(self.conn.execute('SELECT * FROM message_reviews WHERE id=?', (cursor.lastrowid,)).fetchone())
        return result

    def review_history(self, message_row_id) -> list:
        """Newest review first; old judgements are never overwritten."""
        return reviews.history(self.conn, message_row_id)

    def review_queue(self, *, status='pending', entity_id=None, min_score=None,
                     order='score', limit=20, offset=0) -> list:
        reviews.pagination(limit, offset)
        ordering = reviews.queue_order(order)
        selected, args = reviews.queue_query(self.conn, status=status, entity_id=entity_id, min_score=min_score)
        joins, _ = reviews._joins(self.conn)
        rows = [dict(row) for row in self.conn.execute(
            'SELECT m.*,a.score,a.level,a.category AS heuristic_category,c.label AS jev_label' + joins +
            ' WHERE m.id IN (' + selected + ') ORDER BY ' + ordering + ' LIMIT ? OFFSET ?',
            [*args, limit, offset])]
        current = reviews.current_reviews(self.conn, [row['id'] for row in rows])
        for row in rows:
            row['review'] = current.get(row['id'])
        return rows

    def review_stats(self) -> dict:
        """Counts by latest status (messages, rather than historical votes)."""
        return reviews.stats(self.conn)

    def _create_message_indexes(self):
        # The analyses PK starts with run_id; MAX(run_id) for one message needs
        # the opposite order. Respect equivalent indexes in existing databases.
        covered = False
        for index in self.conn.execute("PRAGMA index_list(analyses)").fetchall():
            name = index["name"].replace('"', '""')
            columns = [r["name"] for r in self.conn.execute(f'PRAGMA index_info("{name}")')]
            if not index["partial"] and columns[:2] == ["message_id", "run_id"]:
                covered = True
                break
        if not covered:
            self.conn.execute("CREATE INDEX IF NOT EXISTS idx_analyses_message_run ON analyses(message_id, run_id)")
        if self.conn.execute("SELECT 1 FROM sqlite_master WHERE name='messages_fts'").fetchone():
            return
        # Probe the actual SQLite build, not compile_options: trigram may be
        # missing even when FTS5 is available. Roll back only the optional index.
        self.conn.execute("SAVEPOINT message_fts")
        try:
            self.conn.execute("""CREATE VIRTUAL TABLE messages_fts USING fts5(
                search_text, content='messages', content_rowid='id', tokenize='trigram')""")
            # FTS5 stops tokenizing at embedded NUL. Keep the rare affected
            # rowids available for a literal fallback without scanning messages.
            self.conn.execute("""CREATE INDEX IF NOT EXISTS idx_messages_search_nul ON messages(id)
                WHERE instr(search_text,char(0))>0""")
            self.conn.execute("""CREATE TRIGGER messages_fts_insert AFTER INSERT ON messages BEGIN
                INSERT INTO messages_fts(rowid,search_text) VALUES(new.id,new.search_text);
            END""")
            self.conn.execute("""CREATE TRIGGER messages_fts_update AFTER UPDATE OF search_text ON messages BEGIN
                INSERT INTO messages_fts(messages_fts,rowid,search_text) VALUES('delete',old.id,old.search_text);
                INSERT INTO messages_fts(rowid,search_text) VALUES(new.id,new.search_text);
            END""")
            self.conn.execute("""CREATE TRIGGER messages_fts_delete AFTER DELETE ON messages BEGIN
                INSERT INTO messages_fts(messages_fts,rowid,search_text) VALUES('delete',old.id,old.search_text);
            END""")
            self.conn.execute("INSERT INTO messages_fts(messages_fts) VALUES('rebuild')")
        except sqlite3.OperationalError as exc:
            self.conn.execute("ROLLBACK TO message_fts")
            if not any(reason in str(exc).lower() for reason in
                       ("no such module: fts5", "no such tokenizer: trigram")):
                raise
        finally:
            self.conn.execute("RELEASE message_fts")

    def _purge_deleted_fts(self):
        # FTS deletes append tombstones; secure_delete alone cannot erase terms
        # in live index segments. Merge them inside the deletion transaction,
        # while secure_delete=ON, before the existing WAL checkpoint.
        if self.conn.execute("SELECT 1 FROM sqlite_master WHERE name='messages_fts'").fetchone():
            self.conn.execute("INSERT INTO messages_fts(messages_fts) VALUES('optimize')")

    def _log_entity_merge(self, old: int, new: int, *, namespace: str,
                          username: str, telegram_id: str, run_id: int | None,
                          moved: int = 0, merged: int = 0, details: dict) -> None:
        self.conn.execute("""INSERT INTO entity_merges
            (merged_at,run_id,namespace,username,old_entity_id,new_entity_id,
             new_telegram_id,messages_moved,messages_merged,details_json)
            VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (now(), run_id, namespace, username, old, new, telegram_id,
             moved, merged, dumps(details)))

    def _merge_provisional(self, old: int, new: int, *, namespace: str,
                           username: str, run_id: int | None = None) -> None:
        """Attach web observations unless dated evidence suggests an earlier owner.

        This conservative guard compares post dates with observations of OTHER
        resolved owners, not Telegram ownership dates (which we cannot know).
        Missing/invalid dates or absent owner history cannot prove a conflict;
        retain the legacy merge behavior and record that uncertainty in the log.
        """
        target = self.conn.execute("SELECT telegram_id FROM entities WHERE id=?", (new,)).fetchone()
        owners = self.conn.execute("""
            SELECT MAX(julianday(first_seen)) AS latest, COUNT(*) AS total,
                   COUNT(julianday(first_seen)) AS dated FROM entity_alias_history
            WHERE namespace=? AND username=? AND entity_id!=? AND telegram_id IS NOT NULL
        """, (namespace, username, new)).fetchone()
        dates = self.conn.execute(
            "SELECT MIN(julianday(posted_at)) AS earliest, COUNT(*) AS total, "
            "COUNT(julianday(posted_at)) AS dated FROM messages WHERE entity_id=?", (old,)).fetchone()
        conflict = (dates["earliest"] is not None and owners["latest"] is not None and
                    dates["earliest"] < owners["latest"])
        details = {"guard": "insufficient_data" if not owners["dated"] or not dates["dated"] or
                   dates["dated"] < dates["total"] or owners["dated"] < owners["total"]
                   else "no_conflict"}

        def log(moved, merged, details):
            self._log_entity_merge(old, new, namespace=namespace, username=username,
                                   telegram_id=target["telegram_id"], run_id=run_id,
                                   moved=moved, merged=merged, details=details)

        if conflict:
            log(0, 0, {"skipped": "username_owner_changed"})
            return
        # Preserve provisional metadata when merging into an existing identity.
        original = self.conn.execute("SELECT * FROM entities WHERE id=?", (old,)).fetchone()
        self.conn.execute("""UPDATE entities SET first_seen=MIN(first_seen,?),
            last_seen=MAX(last_seen,?), title=COALESCE(NULLIF(title,''),?),
            kind=CASE WHEN kind='unknown' THEN ? ELSE kind END WHERE id=?""",
            (original["first_seen"], original["last_seen"], original["title"], original["kind"], new))
        moved = merged = 0
        for msg in self.conn.execute("SELECT * FROM messages WHERE entity_id=?", (old,)).fetchall():
            duplicate = self.conn.execute(
                "SELECT * FROM messages WHERE entity_id=? AND message_id=?", (new, msg["message_id"])
            ).fetchone()
            if duplicate is None:
                self.conn.execute("UPDATE messages SET entity_id=? WHERE id=?", (new, msg["id"]))
                moved += 1
                continue
            merged += 1
            dest = duplicate["id"]
            old_run = self.conn.execute("SELECT MAX(run_id) FROM run_messages WHERE message_id=?", (msg["id"],)).fetchone()[0] or 0
            dest_run = self.conn.execute("SELECT MAX(run_id) FROM run_messages WHERE message_id=?", (dest,)).fetchone()[0] or 0
            if old_run > dest_run:
                self._capture_message_version(duplicate, msg["text"], run_id)
                self.conn.execute("UPDATE messages SET text=?,search_text=?,posted_at=?,url=?,collected_at=?,record_json=?,edited_at=?,deleted_at=? WHERE id=?",
                                  (msg["text"], msg["search_text"], msg["posted_at"], msg["url"], msg["collected_at"], msg["record_json"], msg["edited_at"], msg["deleted_at"], dest))
                propagation.save_derived(self.conn, dest, msg["text"], json.loads(msg["record_json"]), namespace)
            self.conn.execute("INSERT OR IGNORE INTO run_messages SELECT run_id, ? FROM run_messages WHERE message_id=?",
                              (dest, msg["id"]))
            self.conn.execute("INSERT OR IGNORE INTO analyses SELECT run_id, ?, score, level, category, analyzer_version, analysis_json FROM analyses WHERE message_id=?",
                              (dest, msg["id"]))
            # Keep AI judgments linked through identity promotion, with their
            # immutable original text/source even if the canonical message changed.
            self.conn.execute("UPDATE message_classifications SET message_row_id=? WHERE message_row_id=?",
                              (dest, msg["id"]))
            self.conn.execute("UPDATE video_analyses SET message_row_id=? WHERE message_row_id=?",
                              (dest, msg["id"]))
            self.conn.execute("UPDATE image_analyses SET message_row_id=? WHERE message_row_id=?",
                              (dest, msg["id"]))
            self.conn.execute("UPDATE message_versions SET message_id=? WHERE message_id=?",
                              (dest, msg["id"]))
            self.conn.execute("UPDATE message_reviews SET message_row_id=? WHERE message_row_id=?",
                              (dest, msg["id"]))
            # Identity promotion keeps case links live. If both canonical and
            # provisional rows are already in one case, retain the second item's
            # note as a tombstone rather than violating its message uniqueness.
            self.conn.execute("""UPDATE case_items SET message_row_id=? WHERE message_row_id=?
                AND case_id NOT IN (SELECT case_id FROM case_items WHERE message_row_id=?)""",
                (dest, msg["id"], dest))
            self.conn.execute("DELETE FROM messages WHERE id=?", (msg["id"],))
        for table, fields in (
            ("profile_snapshots", "fetched_at, profile_json"),
            ("group_summaries", "score, level, summary_json"),
            ("search_results", "keywords_json, result_json"),
        ):
            self.conn.execute(f"INSERT OR IGNORE INTO {table} SELECT run_id, ?, {fields} FROM {table} WHERE entity_id=?", (new, old))
        self.conn.execute("INSERT OR IGNORE INTO common_groups SELECT run_id, CASE WHEN owner_id=? THEN ? ELSE owner_id END, CASE WHEN group_id=? THEN ? ELSE group_id END, observer, group_json FROM common_groups WHERE owner_id=? OR group_id=?",
                          (old, new, old, new, old, old))
        self.conn.execute("UPDATE entity_aliases SET entity_id=? WHERE entity_id=?", (new, old))
        # Identity resolution preserves the provisional observation span rather
        # than inventing an ownership change. Actual resolved rebindings below
        # retain distinct spans, including A -> B -> A.
        self.conn.execute("UPDATE entity_alias_history SET entity_id=?,telegram_id=? WHERE entity_id=?",
                          (new, target["telegram_id"], old))
        self.conn.execute("UPDATE entity_merges SET new_entity_id=? WHERE new_entity_id=?", (new, old))
        self.conn.execute("UPDATE case_items SET entity_id=? WHERE entity_id=?", (new, old))
        log(moved, merged, details)
        self.conn.execute("DELETE FROM entities WHERE id=?", (old,))

    def _bind_alias(self, namespace: str, username: str, eid: int,
                    run_id: int | None = None, *, skip_provisional_merge: bool = False) -> None:
        previous = self.conn.execute(
            "SELECT e.id,e.telegram_id FROM entity_aliases a JOIN entities e ON a.entity_id=e.id WHERE a.namespace=? AND a.username=?",
            (namespace, username)).fetchone()
        if (not skip_provisional_merge and previous is not None and
                previous["id"] != eid and previous["telegram_id"] is None):
            self._merge_provisional(previous["id"], eid, namespace=namespace,
                                    username=username, run_id=run_id)
        self.conn.execute(
            "INSERT INTO entity_aliases VALUES(?,?,?) ON CONFLICT(namespace,username) DO UPDATE SET entity_id=excluded.entity_id",
            (namespace, username, eid))
        span = self.conn.execute("""SELECT id,entity_id FROM entity_alias_history
            WHERE namespace=? AND username=? ORDER BY id DESC LIMIT 1""",
            (namespace, username)).fetchone()
        if span is not None and span["entity_id"] == eid:
            self.conn.execute("UPDATE entity_alias_history SET last_seen=? WHERE id=?", (now(), span["id"]))
        else:
            self.conn.execute("""INSERT INTO entity_alias_history
                (namespace,username,entity_id,telegram_id,first_seen,last_seen,run_id)
                SELECT ?,?,id,telegram_id,?,?,? FROM entities WHERE id=?""",
                (namespace, username, now(), now(), run_id, eid))

    def _entity(self, namespace: str, username="", telegram_id=None, kind="unknown",
                title="", peer_type="", run_id: int | None = None) -> int:
        username = str(username or "").strip().lstrip("@")
        # Numeric labels from legacy collectors are not public usernames.
        if username.lstrip("-").isdigit():
            if telegram_id is None:
                telegram_id = username
            username = ""
        peer_type = peer_type or ("user" if kind in ("user", "bot") else "channel")
        tid = str(telegram_id) if telegram_id is not None else None
        alias = self.conn.execute(
            "SELECT e.* FROM entity_aliases a JOIN entities e ON e.id=a.entity_id WHERE a.namespace=? AND a.username=?",
            (namespace, username)).fetchone() if username else None
        entity = self.conn.execute(
            "SELECT * FROM entities WHERE namespace=? AND peer_type=? AND telegram_id=?",
            (namespace, peer_type, tid)).fetchone() if tid is not None else None
        promoted = owner_changed = False
        if entity is None and alias is not None and (tid is None or alias["telegram_id"] is None):
            if tid is not None:
                # A known earlier owner makes the provisional identity ambiguous,
                # regardless of its message dates. Keep that row intact.
                owner_changed = self.conn.execute("""SELECT 1 FROM entity_alias_history
                    WHERE namespace=? AND username=? AND telegram_id!=? LIMIT 1""",
                    (namespace, username, tid)).fetchone() is not None
                promoted = not owner_changed
            if not owner_changed:
                entity = alias
        if entity is None:
            cur = self.conn.execute(
                "INSERT INTO entities(namespace,peer_type,telegram_id,username,title,kind,first_seen,last_seen) VALUES(?,?,?,?,?,?,?,?)",
                (namespace, peer_type, tid, username or None, title or "", kind or "unknown", now(), now()))
            eid = cur.lastrowid
        else:
            eid = entity["id"]
            self.conn.execute(
                "UPDATE entities SET peer_type=CASE WHEN ? IS NOT NULL THEN ? ELSE peer_type END, telegram_id=COALESCE(?,telegram_id), username=COALESCE(NULLIF(?,''),username), title=COALESCE(NULLIF(?,''),title), kind=CASE WHEN ?!='unknown' THEN ? ELSE kind END, last_seen=? WHERE id=?",
                (tid, peer_type, tid, username, title or "", kind or "unknown", kind or "unknown", now(), eid))
        if promoted:
            self.conn.execute("UPDATE entity_alias_history SET telegram_id=? WHERE entity_id=?",
                              (tid, eid))
            self._log_entity_merge(eid, eid, namespace=namespace, username=username,
                                   telegram_id=tid, run_id=run_id, details={"promoted": True})
        elif owner_changed:
            self._log_entity_merge(alias["id"], eid, namespace=namespace, username=username,
                                   telegram_id=tid, run_id=run_id,
                                   details={"skipped": "username_owner_changed"})
        if username:
            self._bind_alias(namespace, username, eid, run_id=run_id,
                             skip_provisional_merge=owner_changed)
        if tid is not None and peer_type in ('channel', 'chat'):
            self.conn.execute("""UPDATE message_forwards SET origin_entity_id=?
                WHERE origin_entity_id IS NULL AND origin_peer_type=? AND origin_telegram_id=?
                AND EXISTS (SELECT 1 FROM messages m JOIN entities e ON e.id=m.entity_id
                    WHERE m.id=message_forwards.message_row_id AND e.namespace=?)""", (eid, peer_type, tid, namespace))
        if namespace == 'telegram' and tid is not None and peer_type in ('channel', 'chat'):
            self.conn.execute('''UPDATE content_search_hits SET entity_id=? WHERE entity_id IS NULL
                AND peer_type=? AND telegram_id=?''', (eid, peer_type, tid))
        return eid

    def save_payload(self, payload: dict | list, tool: str = "import", source: str = "",
                     import_key: str | None = None, analyzer_version: str = "unversioned") -> int:
        """Atomic run + normalized data. Never recompute historical analysis."""
        # analyzer also uses storage to persist reports; import lazily to avoid a cycle.
        from .analyzer import analysis_category_vi, analysis_score

        original_payload = payload
        if isinstance(payload, list):
            payload = {"posts": payload}
        if not isinstance(payload, dict):
            raise ValueError("Payload phải là object hoặc danh sách bài đăng")
        if any(k in payload for k in ("api_id", "api_hash", "bot_token", "auth_key")):
            raise ValueError("Từ chối nhập credential/session vào database")
        if not any(k in payload for k in ("posts", "profiles", "usernames", "found", "invite_links")):
            raise ValueError("JSON không có dữ liệu được hỗ trợ (posts/profiles/usernames/found)")
        for key in ("posts", "profiles", "usernames", "groups", "found", "invite_links"):
            values = payload.get(key, [])
            if not isinstance(values, list) or any(not isinstance(v, dict) and not (key == "usernames" and isinstance(v, str)) for v in values):
                raise ValueError(f"'{key}' phải là danh sách object")
        encoded = dumps(original_payload)
        posts = list(payload.get("posts", []))
        # Older discovery exports nest actual messages under found[].history.
        # Index them without changing the original snapshot or inventing scores.
        if not posts:
            for group in payload.get("found", []):
                for item in group.get("history") or []:
                    if not isinstance(item, dict):
                        raise ValueError("found[].history phải là danh sách object")
                    record = dict(item)
                    record.setdefault("channel", group.get("channel") or str(group.get("chat_id") or group.get("invite") or ""))
                    record.setdefault("channel_title", group.get("title") or "")
                    record.setdefault("source", "telegram-api")
                    for key in ("chat_id", "peer_type"):
                        if group.get(key) is not None:
                            record.setdefault(key, group[key])
                    posts.append(record)
        backend = str(payload.get("backend") or "legacy-json")
        fallback_namespace = "demo" if "demo" in backend.lower() else "telegram"

        def record_namespace(record):
            source = record.get("source")
            return ("demo" if source == "demo" else "telegram") if source else fallback_namespace

        namespaces = {record_namespace(r) for r in posts + payload.get("profiles", [])}
        namespace = next(iter(namespaces)) if len(namespaces) == 1 else "mixed" if namespaces else fallback_namespace
        channel_namespaces = {}
        for record in posts:
            channel_namespaces.setdefault(str(record.get("channel") or "").lower(), set()).add(record_namespace(record))
        with self.transaction():
            if import_key:
                previous = self.conn.execute("SELECT id FROM runs WHERE import_key=?", (import_key,)).fetchone()
                if previous:
                    return previous[0]
            cur = self.conn.execute(
                "INSERT INTO runs(created_at,tool,backend,source,namespace,import_key,payload_json) VALUES(?,?,?,?,?,?,?)",
                (now(), tool, backend, source, namespace, import_key, encoded))
            rid = cur.lastrowid
            for profile in payload.get("profiles", []):
                profile_namespace = record_namespace(profile)
                eid = self._entity(profile_namespace, profile.get("username"), profile.get("account_id"),
                                   profile.get("kind", "unknown"), profile.get("title"), profile.get("peer_type", ""), run_id=rid)
                for alias in profile.get("usernames", []):
                    if isinstance(alias, str) and alias:
                        self._bind_alias(profile_namespace, alias.lstrip("@"), eid, run_id=rid)
                self.conn.execute("INSERT OR REPLACE INTO profile_snapshots VALUES(?,?,?,?)",
                                  (rid, eid, profile.get("fetched_at"), dumps(profile)))
                for group in profile.get("common_groups", []):
                    gid = self._entity(profile_namespace, group.get("username"), group.get("id"),
                                       group.get("kind", "group"), group.get("title"), group.get("peer_type", ""), run_id=rid)
                    self.conn.execute("INSERT OR REPLACE INTO common_groups VALUES(?,?,?,?,?)",
                                      (rid, eid, gid, str(payload.get("observer") or ""), dumps(group)))
            for post in posts:
                if post.get("message_id") is None or not (post.get("channel") or post.get("chat_id")):
                    raise ValueError("Bài đăng cần channel/chat_id và message_id để chống trùng")
                eid = self._entity(record_namespace(post), post.get("channel"), post.get("chat_id"),
                                   post.get("entity_kind", "unknown"), post.get("channel_title"), post.get("peer_type", ""), run_id=rid)
                record = {k: v for k, v in post.items() if k != "_msg_ref"}
                previous = self.conn.execute(
                    "SELECT id,text,record_json FROM messages WHERE entity_id=? AND message_id=?",
                    (eid, str(post["message_id"]))).fetchone()
                self._capture_message_version(previous, post.get("text") or "", rid)
                self.conn.execute(
                    "INSERT INTO messages(entity_id,message_id,text,search_text,posted_at,url,collected_at,record_json,edited_at) VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(entity_id,message_id) DO UPDATE SET text=excluded.text,search_text=excluded.search_text,posted_at=excluded.posted_at,url=excluded.url,collected_at=excluded.collected_at,record_json=excluded.record_json,edited_at=excluded.edited_at",
                    (eid, str(post["message_id"]), post.get("text") or "", search_text(post.get("text") or ""), post.get("posted_at"), post.get("url"), post.get("collected_at"), dumps(record), post.get("edited_at")))
                mid = self.conn.execute("SELECT id FROM messages WHERE entity_id=? AND message_id=?", (eid, str(post["message_id"]))).fetchone()[0]
                if record_namespace(post) == 'telegram':
                    self.conn.execute('''UPDATE content_search_hits SET saved_message_row_id=?
                        WHERE entity_id=? AND message_id=? AND saved_message_row_id IS NULL''',
                        (mid, eid, str(post['message_id'])))
                propagation.save_derived(self.conn, mid, post.get("text") or "", record, record_namespace(post))
                self.conn.execute("INSERT OR IGNORE INTO run_messages VALUES(?,?)", (rid, mid))
                analysis = post.get("analysis")
                if isinstance(analysis, dict):
                    self.conn.execute("INSERT OR REPLACE INTO analyses VALUES(?,?,?,?,?,?,?)",
                                      (rid, mid, analysis_score(analysis), analysis.get("level"), analysis_category_vi(analysis),
                                       analysis.get("analyzer_version") or payload.get("analyzer_version") or analyzer_version, dumps(analysis)))
            for group in payload.get("groups", []):
                candidates = channel_namespaces.get(str(group.get("channel") or "").lower(), set())
                group_namespace = next(iter(candidates)) if len(candidates) == 1 else namespace
                eid = self._entity(group_namespace, group.get("channel"), title=group.get("channel_title"), run_id=rid)
                self.conn.execute("INSERT OR REPLACE INTO group_summaries VALUES(?,?,?,?,?)",
                                  (rid, eid, group.get("group_score"), group.get("group_level"), dumps(group)))
            for row in payload.get("usernames", []):
                row = {"username": row} if isinstance(row, str) else row
                identity = {}
                if (type(row.get("telegram_id")) is int and row["telegram_id"] > 0
                        and row.get("peer_type") in ("channel", "chat")):
                    identity = {"telegram_id": row["telegram_id"], "peer_type": row["peer_type"]}
                eid = self._entity(namespace, row.get("username"), **identity,
                                   kind=row.get("kind", "unknown"), title=row.get("name") or row.get("title"), run_id=rid)
                self.conn.execute("INSERT OR REPLACE INTO search_results VALUES(?,?,?,?)",
                                  (rid, eid, dumps(row.get("keywords", payload.get("keywords", []))), dumps(row)))
            for invite in payload.get("found", []) + payload.get("invite_links", []):
                link = invite.get("invite") or invite.get("link")
                if link:
                    self.conn.execute("INSERT OR REPLACE INTO invite_links VALUES(?,?,?)", (rid, link, dumps(invite)))
            return rid

    def import_json(self, path: str | Path) -> int:
        path = Path(path).resolve()
        if path.name.lower() == "tg_api.json":
            raise ValueError("Từ chối nhập tg_api.json (credential)")
        with path.open(encoding="utf-8") as fh:
            payload = json.load(fh)
        digest = hashlib.sha256(dumps(payload).encode()).hexdigest()
        return self.save_payload(payload, tool="import-json", source=str(path), import_key=digest)

    def stats(self) -> dict:
        tables = ("runs", "entities", "messages", "analyses", "profile_snapshots", "common_groups",
                  "group_summaries", "search_results", "invite_links", "message_classifications",
                  "video_analyses", "video_classifications", "image_analyses", "image_classifications")
        return {t: self.conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in tables}

    def runs(self, limit: int = 20) -> list[dict]:
        return [dict(r) for r in self.conn.execute(
            "SELECT id,created_at,tool,backend,namespace,source FROM runs ORDER BY id DESC LIMIT ?", (limit,))]

    def rescore_heuristic(self, *, dry_run: bool = True, sample: int = 10) -> dict:
        """Chấm lại heuristic cho tin có điểm mới nhất từ phiên bản analyzer khác.

        Không sửa hàng `analyses` cũ: điểm mới nằm trong một run `rescore` mới, và
        mọi truy vấn "điểm mới nhất" (MAX(run_id)) sẽ tự dùng nó. Chấm ngoài
        transaction rồi ghi một lần; tin vừa được chấm lại bởi tiến trình khác trong
        lúc đó (run_id mới nhất đã đổi) thì bỏ qua. Chạy lại không tạo thêm gì.
        """
        from .analyzer import analysis_category_vi, analysis_score, analyze
        from .incitement import FLAGGED_LABELS

        version = versions.ANALYZER_VERSION
        rows = self.conn.execute("""SELECT m.id,m.text,m.record_json,a.run_id,a.score,a.analysis_json,
                a.analyzer_version FROM messages m
            LEFT JOIN analyses a ON a.message_id=m.id
                AND a.run_id=(SELECT MAX(a2.run_id) FROM analyses a2 WHERE a2.message_id=m.id)
            ORDER BY m.id""").fetchall()

        def flagged(analysis: dict | None) -> bool:
            if not analysis:
                return False
            category = analysis.get("incitement_category") or analysis.get("scam_category")
            return bool(analysis.get("requires_review")) and category in FLAGGED_LABELS

        summary = {"analyzer_version": version, "messages": len(rows), "current": 0, "rescored": 0,
                   "score_changed": 0, "newly_flagged": 0, "unflagged": 0, "categories": {},
                   "examples": [], "run_id": None, "skipped_concurrent": 0}
        pending = []
        for row in rows:
            if row["analyzer_version"] == version:
                summary["current"] += 1
                continue
            try:
                record = json.loads(row["record_json"] or "{}")
            except ValueError:
                record = {}
            if not isinstance(record, dict):
                record = {}
            record["text"] = row["text"] or ""
            analysis = analyze(record, ocr_text=str(record.get("ocr_text") or ""))
            analysis["analyzer_version"] = version
            old = json.loads(row["analysis_json"]) if row["analysis_json"] else None
            before, after = flagged(old), flagged(analysis)
            summary["rescored"] += 1
            if analysis_score(analysis) != (row["score"] or 0):
                summary["score_changed"] += 1
            if after and not before:
                summary["newly_flagged"] += 1
                category = analysis["incitement_category"]
                summary["categories"][category] = summary["categories"].get(category, 0) + 1
                if len(summary["examples"]) < sample:
                    summary["examples"].append({
                        "message_id": row["id"], "score": analysis_score(analysis), "category": category,
                        "text": " ".join((row["text"] or "").split())[:100]})
            elif before and not after:
                summary["unflagged"] += 1
            pending.append((row["id"], row["run_id"], analysis))
        if dry_run or not pending:
            return summary
        with self.conn:
            if not self.conn.in_transaction:
                self.conn.execute("BEGIN IMMEDIATE")
            payload = {"rescore": {key: summary[key] for key in
                                   ("analyzer_version", "rescored", "score_changed", "newly_flagged", "unflagged")}}
            rid = self.conn.execute(
                "INSERT INTO runs(created_at,tool,backend,source,namespace,import_key,payload_json) VALUES(?,?,?,?,?,?,?)",
                (now(), "rescore", "heuristic", version, "mixed", None, dumps(payload))).lastrowid
            for message_id, previous_run, analysis in pending:
                latest = self.conn.execute("SELECT MAX(run_id) FROM analyses WHERE message_id=?",
                                           (message_id,)).fetchone()[0]
                if latest != previous_run:
                    summary["skipped_concurrent"] += 1
                    continue
                self.conn.execute("INSERT INTO analyses VALUES(?,?,?,?,?,?,?)",
                                  (rid, message_id, analysis_score(analysis), analysis.get("level"),
                                   analysis_category_vi(analysis), version, dumps(analysis)))
        summary["run_id"] = rid
        return summary

    def payload(self, run_id: int) -> dict | list:
        row = self.conn.execute("SELECT payload_json FROM runs WHERE id=?", (run_id,)).fetchone()
        if row is None:
            raise ValueError(f"Không có run #{run_id}")
        return json.loads(row[0])

    def alias_history(self, username: str, namespace: str | None = None) -> list[dict]:
        """Observed ownership spans, oldest first; dates are collection times."""
        sql = "SELECT * FROM entity_alias_history WHERE username=?"
        params = [username.strip().lstrip("@")]
        if namespace is not None:
            sql += " AND namespace=?"
            params.append(namespace)
        return [dict(r) for r in self.conn.execute(sql + " ORDER BY id", params)]

    def merge_log(self, limit: int = 50) -> list[dict]:
        """Recent identity merges and skipped attempts; details_json stays JSON."""
        return [dict(r) for r in self.conn.execute(
            "SELECT * FROM entity_merges ORDER BY id DESC LIMIT ?", (limit,))]

    def _capture_message_version(self, previous, text: str, run_id: int | None) -> None:
        # Legacy collectors lowercased and collapsed whitespace; restoring the
        # verbatim text (or any formatting-only change) is not an edit.
        if previous is not None and " ".join(previous["text"].casefold().split()) != " ".join(text.casefold().split()):
            self.conn.execute("""INSERT INTO message_versions
                (message_id,captured_at,run_id,text,record_json) VALUES(?,?,?,?,?)""",
                (previous["id"], now(), run_id, previous["text"], previous["record_json"]))

    def message_versions(self, message_id: int) -> list[dict]:
        """Previous exact texts, newest capture first; record_json stays JSON."""
        return [dict(row) for row in self.conn.execute(
            "SELECT * FROM message_versions WHERE message_id=? ORDER BY id DESC", (message_id,))]

    def messages(self, keyword: str = "", username: str = "", limit: int = 20) -> list[dict]:
        """Query the current alias owner, including all observations of that ID.

        Historical ownership is available separately via alias_history().
        """
        # INSTR treats %, _ and quotes literally; every user value is bound.
        sql = "SELECT m.record_json FROM messages m JOIN entities e ON e.id=m.entity_id WHERE instr(m.search_text,?)>0"
        params = [search_text(keyword)]
        if username:
            sql += " AND e.id IN (SELECT entity_id FROM entity_aliases WHERE username=? COLLATE NOCASE)"
            params.append(username.lstrip("@"))
        sql += " ORDER BY m.posted_at DESC,m.id DESC LIMIT ?"
        params.append(limit)
        return [json.loads(r[0]) for r in self.conn.execute(sql, params)]

    def profiles(self, username: str, limit: int = 20) -> list[dict]:
        return [json.loads(r[0]) for r in self.conn.execute(
            "SELECT p.profile_json FROM profile_snapshots p WHERE p.entity_id IN (SELECT entity_id FROM entity_aliases WHERE username=? COLLATE NOCASE) ORDER BY p.run_id DESC LIMIT ?", (username.lstrip("@"), limit))]

    def _has_table(self, name: str) -> bool:
        return self.conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
        ).fetchone() is not None

    def resolve_entity(self, entity_id: int | None = None, username: str = "",
                       telegram_id: int | None = None) -> dict:
        """Tìm nguồn theo ID nội bộ, username (kèm bí danh) hoặc ID Telegram."""
        if entity_id is not None:
            row = self.conn.execute(
                "SELECT id,username,title,kind,telegram_id FROM entities WHERE id=?",
                (int(entity_id),)).fetchone()
        elif username.strip():
            name = username.strip().lstrip("@")
            row = self.conn.execute(
                "SELECT id,username,title,kind,telegram_id FROM entities WHERE username=? COLLATE NOCASE",
                (name,)).fetchone()
            if row is None:
                row = self.conn.execute(
                    """SELECT e.id,e.username,e.title,e.kind,e.telegram_id FROM entities e
                       JOIN entity_aliases a ON a.entity_id=e.id
                       WHERE a.username=? COLLATE NOCASE ORDER BY a.entity_id LIMIT 1""",
                    (name,)).fetchone()
        elif telegram_id is not None:
            row = self.conn.execute(
                "SELECT id,username,title,kind,telegram_id FROM entities WHERE CAST(telegram_id AS INTEGER)=?",
                (int(telegram_id),)).fetchone()
        else:
            raise ValueError("Cần entity_id, username hoặc telegram_id")
        if row is None:
            raise LookupError("Không tìm thấy nguồn cần xóa")
        return dict(row)

    def _payload_pruner(self, entity, message_ids, whole_source):
        """Match the identities used by save_payload, including old discovery history."""
        aliases = {str(entity["username"] or "").lower()}
        aliases.update(r[0].lower() for r in self.conn.execute(
            "SELECT username FROM entity_aliases WHERE entity_id=? UNION "
            "SELECT username FROM entity_alias_history WHERE entity_id=?",
            (entity["id"], entity["id"])))
        aliases.discard("")

        def prune(payload):
            data = {"posts": payload} if isinstance(payload, list) else payload
            fallback = "demo" if "demo" in str(data.get("backend") or "").lower() else "telegram"

            def namespace(row):
                source = row.get("source")
                return ("demo" if source == "demo" else "telegram") if source else fallback

            def history_post(item, group):
                record = dict(item)
                record.setdefault("channel", group.get("channel") or str(group.get("chat_id") or group.get("invite") or ""))
                record.setdefault("source", "telegram-api")
                for key in ("chat_id", "peer_type"):
                    if group.get(key) is not None:
                        record.setdefault(key, group[key])
                return record

            posts = data.get("posts", []) or [history_post(item, group)
                for group in data.get("found", []) for item in group.get("history") or []]
            namespaces = {namespace(row) for row in posts + data.get("profiles", [])}
            run_namespace = next(iter(namespaces)) if len(namespaces) == 1 else "mixed" if namespaces else fallback

            def matches(row, kind="post"):
                if isinstance(row, str):
                    row = {"username": row}
                name = str(row.get("channel" if kind in ("post", "group") else "username") or "").strip().lstrip("@")
                tid = row.get("chat_id" if kind in ("post", "group") else "account_id")
                if name.lstrip("-").isdigit():
                    if tid is None:
                        tid = name
                    name = ""
                ns = namespace(row)
                if kind == "group":
                    candidates = {namespace(p) for p in posts
                                  if str(p.get("channel") or "").lower() == str(row.get("channel") or "").lower()}
                    ns = next(iter(candidates)) if len(candidates) == 1 else run_namespace
                elif kind == "username":
                    ns = run_namespace
                peer = row.get("peer_type") or ("user" if row.get("entity_kind", row.get("kind")) in ("user", "bot") else "channel")
                if ns != entity["namespace"]:
                    return False
                if tid is not None and entity["telegram_id"] is not None:
                    return peer == entity["peer_type"] and str(tid) == entity["telegram_id"]
                # _entity resolves username-only records through the alias even
                # when their inferred kind/peer_type differs from the known peer.
                return name.lower() in aliases

            def drop_post(row):
                return matches(row) and (whole_source or str(row.get("message_id")) in message_ids)

            result = dict(data)
            if "posts" in data:
                result["posts"] = [p for p in data["posts"] if not drop_post(p)]
            if whole_source:
                for key, kind in (("groups", "group"), ("usernames", "username"), ("profiles", "profile")):
                    if key in data:
                        result[key] = [row for row in data[key] if not matches(row, kind)]
                if "profiles" in result:
                    result["profiles"] = [dict(row, common_groups=[g for g in row["common_groups"]
                        if not matches({**g, "account_id": g.get("id")}, "profile")])
                        if "common_groups" in row else row for row in result["profiles"]]
            for key in ("found", "invite_links"):
                if key not in data:
                    continue
                result[key] = []
                for group in data[key]:
                    identity = history_post({}, group)
                    if whole_source and matches(identity):
                        continue
                    group = dict(group)
                    if "history" in group and isinstance(group["history"], list):
                        group["history"] = [p for p in group["history"] if not drop_post(history_post(p, group))]
                    result[key].append(group)
            return result["posts"] if isinstance(payload, list) else result
        return prune

    @staticmethod
    def _record_files(record):
        """Collectors store the downloaded attachment as media_path."""
        path = record.get("media_path")
        return {(path, False)} if isinstance(path, str) and path else set()

    @classmethod
    def _payload_files(cls, payload):
        data = {"posts": payload} if isinstance(payload, list) else payload
        records = list(data.get("posts", []))
        for group in data.get("found", []) + data.get("invite_links", []):
            records.extend(group.get("history") or [])
        return {item for record in records for item in cls._record_files(record)}

    def _delete_related(self, entity_id, column, value, *, whole_source=False):
        # column is an internal constant, never caller-supplied SQL.
        selected = f"SELECT id FROM messages WHERE {column}=?"
        rows = self.conn.execute(f"SELECT * FROM messages WHERE {column}=?", (value,)).fetchall()
        entity = self.conn.execute("SELECT * FROM entities WHERE id=?", (entity_id,)).fetchone()
        prune = self._payload_pruner(entity, {r["message_id"] for r in rows}, whole_source)
        return self._delete_selected(selected, (value,), prune, whole_source=whole_source)

    def _delete_selected(self, selected, parameters, prune, *, whole_source=False):
        """Shared thorough deletion for a single message/source or a retention batch."""
        rows = self.conn.execute(f"SELECT * FROM messages WHERE id IN ({selected})", parameters).fetchall()
        # Queries/snippets are text derivatives too; remove the whole search when
        # deleting any of its saved evidence, before FK cascades drop the links.
        self.conn.execute(f"""DELETE FROM content_searches WHERE id IN
            (SELECT search_id FROM content_search_hits WHERE saved_message_row_id IN ({selected}))""", parameters)
        files = set()
        for row in rows:
            files.update(self._record_files(json.loads(row["record_json"])))
        result = {"runs_rewritten": 0, "image_analyses": 0, "video_analyses": 0,
                  "classifications": 0, "files_deleted": 0, "warnings": [], "vacuum_recommended": True}
        # Read run_messages before the message cascade. Source-only runs (e.g.
        # search results / summaries) may have no run_messages at all.
        runs = self.conn.execute("SELECT id,payload_json FROM runs" if whole_source else
            f"SELECT id,payload_json FROM runs WHERE id IN (SELECT run_id FROM run_messages WHERE message_id IN ({selected}))",
            () if whole_source else parameters).fetchall()
        for run in runs:
            payload = json.loads(run["payload_json"])
            pruned = prune(payload)
            if pruned != payload:
                self.conn.execute("UPDATE runs SET payload_json=? WHERE id=?", (dumps(pruned), run["id"]))
                result["runs_rewritten"] += 1
                # Earlier runs can reference different downloads of the same post.
                files.update(self._payload_files(payload) - self._payload_files(pruned))
            # Discovery snapshots also exist verbatim in this normalized table.
            for invite in self.conn.execute("SELECT invite,record_json FROM invite_links WHERE run_id=?", (run["id"],)).fetchall():
                record = json.loads(invite["record_json"])
                kept = prune({"backend": payload.get("backend", "") if isinstance(payload, dict) else "",
                              "found": [record]})["found"]
                if not kept:
                    self.conn.execute("DELETE FROM invite_links WHERE run_id=? AND invite=?", (run["id"], invite["invite"]))
                elif kept[0] != record:
                    self.conn.execute("UPDATE invite_links SET record_json=? WHERE run_id=? AND invite=?",
                                      (dumps(kept[0]), run["id"], invite["invite"]))
        result["classifications"] = self.conn.execute(
            f"DELETE FROM message_classifications WHERE message_row_id IN ({selected})", parameters).rowcount
        for kind in ("image", "video"):
            table = f"{kind}_analyses"
            for analysis in self.conn.execute(
                    f"SELECT artifact_dir,source_path FROM {table} WHERE message_row_id IN ({selected})", parameters):
                if analysis["artifact_dir"]:
                    files.add((analysis["artifact_dir"], True))
                if analysis["source_path"]:
                    files.add((analysis["source_path"], False))
            self.conn.execute(f"DELETE FROM {kind}_classifications WHERE {kind}_analysis_id IN "
                              f"(SELECT id FROM {table} WHERE message_row_id IN ({selected}))", parameters)
            self.conn.execute(f"DELETE FROM vision_translations WHERE kind=? AND analysis_id IN "
                              f"(SELECT id FROM {table} WHERE message_row_id IN ({selected}))", (kind, *parameters))
            result[table] = self.conn.execute(
                f"DELETE FROM {table} WHERE message_row_id IN ({selected})", parameters).rowcount
        return result, files

    def _finish_delete(self, result, files):
        """Best-effort cleanup after commit; all traversal stays below owned roots."""
        try:
            checkpoint = self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
            if checkpoint[0]:
                result["warnings"].append("WAL checkpoint is busy; retry after other readers close.")
        except sqlite3.Error as exc:
            result["warnings"].append(f"WAL checkpoint failed: {exc}")
        # Image/video artifact directories live beneath MEDIA_DIR. DATA_DIR also
        # supports project-owned downloads; JSON exports are intentionally excluded.
        roots = (paths.DATA_DIR.absolute(), paths.MEDIA_DIR.absolute())
        root_dirs = (*roots, paths.IMAGE_ARTIFACT_DIR.absolute(), paths.VIDEO_ARTIFACT_DIR.absolute())
        protected = {Path(self.path).resolve(), Path(self.path + "-wal").resolve(), Path(self.path + "-shm").resolve()}

        def remove_at(parent_fd, name, directory):
            if directory:
                fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent_fd)
                try:
                    for child in os.listdir(fd):
                        mode = os.stat(child, dir_fd=fd, follow_symlinks=False).st_mode
                        remove_at(fd, child, stat.S_ISDIR(mode))
                finally:
                    os.close(fd)
                os.rmdir(name, dir_fd=parent_fd)
            else:
                os.unlink(name, dir_fd=parent_fd)
                result["files_deleted"] += 1

        for raw, directory in sorted(files):
            fd = None
            try:
                target = Path(os.path.abspath(Path(raw).expanduser()))
                resolved = target.resolve()
                root = next((r for r in roots if target.is_relative_to(r) and resolved.is_relative_to(r)), None)
                if root is None or target in root_dirs or resolved in root_dirs or any(
                        p == resolved or (directory and p.is_relative_to(resolved)) for p in protected):
                    raise ValueError("path is outside allowed cleanup roots or is protected")
                # Open every component without following symlinks, including the
                # root's ancestors. dir_fd traversal also closes rename/symlink races.
                fd = os.open(target.anchor, os.O_RDONLY | os.O_DIRECTORY)
                for part in target.parts[1:-1]:
                    child_fd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                    os.close(fd)
                    fd = child_fd
                mode = os.stat(target.name, dir_fd=fd, follow_symlinks=False).st_mode
                if stat.S_ISLNK(mode):
                    raise ValueError("refusing a symlink cleanup target")
                if directory != stat.S_ISDIR(mode):
                    raise ValueError("cleanup target has unexpected file type")
                remove_at(fd, target.name, directory)
            except FileNotFoundError:
                pass  # Duplicate references and previously removed downloads are normal.
            except (OSError, ValueError, RuntimeError) as exc:
                result["warnings"].append(f"Could not delete {raw}: {exc}")
            finally:
                if fd is not None:
                    os.close(fd)
        return result

    def delete_message(self, message_id: int) -> dict:
        """Delete stored content atomically, then remove owned files after commit."""
        message_id = int(message_id)
        self.conn.execute("PRAGMA secure_delete=ON")
        with self.conn:
            if not self.conn.in_transaction:
                self.conn.execute("BEGIN IMMEDIATE")
            row = self.conn.execute("SELECT entity_id FROM messages WHERE id=?", (message_id,)).fetchone()
            if row is None:
                raise LookupError("Không tìm thấy tin nhắn cần xóa")
            result, files = self._delete_related(row["entity_id"], "id", message_id)
            self.conn.execute("DELETE FROM messages WHERE id=?", (message_id,))
            self._purge_deleted_fts()
            result.update(message_id=message_id, entity_id=row["entity_id"], messages=1)
        return self._finish_delete(result, files)

    def _retention_entities(self, entity_ids):
        from .retention import watched_entity_ids

        candidates = list(entity_ids)
        if not candidates:
            return []
        protected = watched_entity_ids(paths.DATA_DIR, self.path)
        # Identity audit and profile/discovery references are evidence independent
        # of message age. Never cascade them as a side effect of retention.
        sql = """SELECT e.id FROM entities e WHERE
            NOT EXISTS (SELECT 1 FROM messages WHERE entity_id=e.id)
            AND NOT EXISTS (SELECT 1 FROM entity_alias_history WHERE entity_id=e.id)
            AND NOT EXISTS (SELECT 1 FROM entity_merges WHERE old_entity_id=e.id OR new_entity_id=e.id)
            AND NOT EXISTS (SELECT 1 FROM profile_snapshots WHERE entity_id=e.id)
            AND NOT EXISTS (SELECT 1 FROM common_groups WHERE owner_id=e.id OR group_id=e.id)
            AND NOT EXISTS (SELECT 1 FROM group_summaries WHERE entity_id=e.id)
            AND NOT EXISTS (SELECT 1 FROM search_results WHERE entity_id=e.id)"""
        entities = []
        # Only consider sources whose messages this purge deleted; bound each
        # query so large purges stay within SQLite's variable limit.
        for offset in range(0, len(candidates), 900):
            batch = candidates[offset:offset + 900]
            placeholders = ",".join("?" for _ in batch)
            entities.extend(row[0] for row in self.conn.execute(
                sql + f" AND e.id IN ({placeholders})", batch) if row[0] not in protected)
        return entities

    def purge_messages_before(self, cutoff, *, dry_run=False) -> dict:
        """Purge Telegram posted_at strictly before cutoff in one transaction.

        Invalid/absent posted times survive. Retain run/profile evidence; only
        message content is pruned from snapshots. Temporary selection avoids
        SQLite variable limits, N transactions, N checkpoints and N FTS merges.
        """
        if isinstance(cutoff, datetime):
            cutoff = cutoff.astimezone(timezone.utc).isoformat()
        if self.conn.execute("SELECT julianday(?)", (cutoff,)).fetchone()[0] is None:
            raise ValueError("Mốc thời gian không hợp lệ")
        predicate = "julianday(posted_at) < julianday(?)"
        if dry_run:
            return {"messages": self.conn.execute(
                f"SELECT COUNT(*) FROM messages WHERE {predicate}", (cutoff,)).fetchone()[0]}
        self.conn.execute("PRAGMA secure_delete=ON")
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            self.conn.execute("CREATE TEMP TABLE retention_messages(id INTEGER PRIMARY KEY)")
            try:
                self.conn.execute(f"INSERT INTO retention_messages SELECT id FROM messages WHERE {predicate}", (cutoff,))
                selected = "SELECT id FROM retention_messages"
                ids_by_entity = {}
                for row in self.conn.execute(f"SELECT entity_id,message_id FROM messages WHERE id IN ({selected})"):
                    ids_by_entity.setdefault(row["entity_id"], set()).add(row["message_id"])
                pruners = {eid: self._payload_pruner(self.conn.execute(
                    "SELECT * FROM entities WHERE id=?", (eid,)).fetchone(), ids, False)
                    for eid, ids in ids_by_entity.items()}

                def prune(payload):
                    for pruner in pruners.values():
                        payload = pruner(payload)
                    return payload

                result, files = self._delete_selected(selected, (), prune)
                result["messages"] = self.conn.execute(f"DELETE FROM messages WHERE id IN ({selected})").rowcount
                entities = self._retention_entities(ids_by_entity.keys())
                self.conn.executemany("DELETE FROM entities WHERE id=?", ((eid,) for eid in entities))
                result["entities"] = len(entities)
                self._purge_deleted_fts()
            finally:
                self.conn.execute("DROP TABLE retention_messages")
        return self._finish_delete(result, files)

    def delete_source(self, entity_id: int | None = None, *, username: str = "",
                      telegram_id: int | None = None) -> dict:
        """Delete a source and its content, retaining pruned run rows."""
        self.conn.execute("PRAGMA secure_delete=ON")
        with self.conn:
            if not self.conn.in_transaction:
                self.conn.execute("BEGIN IMMEDIATE")
            entity = self.resolve_entity(entity_id, username=username, telegram_id=telegram_id)
            count = self.conn.execute("SELECT COUNT(*) FROM messages WHERE entity_id=?", (entity["id"],)).fetchone()[0]
            self.conn.execute("DELETE FROM content_searches WHERE id IN (SELECT search_id FROM content_search_hits WHERE entity_id=?)", (entity["id"],))
            result, files = self._delete_related(entity["id"], "entity_id", entity["id"], whole_source=True)
            # Skipped merges still reference a live provisional source through
            # old_entity_id, which intentionally has no foreign key. Successful
            # merges deleted that row; SQLite may have reused its ID since.
            self.conn.execute("DELETE FROM entity_merges WHERE old_entity_id=? AND details_json=?",
                              (entity["id"], dumps({"skipped": "username_owner_changed"})))
            self.conn.execute("DELETE FROM entities WHERE id=?", (entity["id"],))
            self._purge_deleted_fts()
            result.update(entity=entity, messages=count)
        return self._finish_delete(result, files)

    def vacuum(self) -> None:
        """Explicit, potentially slow compaction; never part of dashboard deletion."""
        self.conn.execute("VACUUM")
        self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")

    def backup(self, target: str | Path) -> None:
        dest = Path(target).expanduser().resolve()
        if dest == Path(self.path).resolve() or dest.exists():
            raise ValueError("File backup phải là đường dẫn mới, khác database nguồn")
        dest.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(dest, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
        os.close(fd)
        with closing(sqlite3.connect(dest)) as other:
            self.conn.backup(other)
