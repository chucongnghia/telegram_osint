"""Offline SQLite tests; never use the production database or Telegram session."""
from __future__ import annotations

import copy
from dataclasses import FrozenInstanceError
from contextlib import closing
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from telegram_demo import analyzer, incitement, storage, versions
from telegram_demo.storage import Database


def post(channel="test_channel", mid="1", **fields):
    return {"channel": channel, "message_id": mid, "text": "Đầu tư 100%_ an toàn?",
            "analysis": {"scam_score": 42, "level": "Suspicious"}, **fields}


class TestAnalyzerVersion(unittest.TestCase):
    def test_shared_version_includes_rubric(self):
        self.assertEqual(analyzer.ANALYZER_VERSION, versions.ANALYZER_VERSION)
        self.assertTrue(versions.ANALYZER_VERSION.startswith(incitement.RUBRIC_VERSION + "+sha256:"))
        self.assertEqual(versions.ANALYZER_VERSION, versions.compute_analyzer_version())

    def test_version_is_stable_and_tracks_each_file_in_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = [Path(tmp) / "analyzer.py", Path(tmp) / "incitement.py"]
            for path, content in zip(paths, (b"analyzer", b"incitement")):
                path.write_bytes(content)
            version = versions.compute_analyzer_version(paths)
            self.assertEqual(version, versions.compute_analyzer_version(paths))
            self.assertNotEqual(version, versions.compute_analyzer_version(reversed(paths)))
            for path in paths:
                with self.subTest(path=path.name):
                    original = path.read_bytes()
                    path.write_bytes(original + b" changed")
                    self.assertNotEqual(version, versions.compute_analyzer_version(paths))
                    path.write_bytes(original)
                    self.assertEqual(version, versions.compute_analyzer_version(paths))


class TestDatabase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "data" / "test.sqlite3"
        self.db = Database(self.path)

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def test_schema_pragmas_and_permissions(self):
        self.assertEqual(self.db.conn.execute("PRAGMA user_version").fetchone()[0], storage.SCHEMA_VERSION)
        self.assertEqual(self.db.conn.execute("PRAGMA journal_mode").fetchone()[0], "wal")
        self.assertEqual(self.db.conn.execute("PRAGMA foreign_keys").fetchone()[0], 1)
        self.assertEqual(self.db.conn.execute("PRAGMA busy_timeout").fetchone()[0], 30000)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        with Database(self.path) as again:
            self.assertEqual(again.stats()["runs"], 0)

    def test_analysis_columns_accept_legacy_and_prefer_canonical_keys(self):
        legacy = {"scam_score": 42, "scam_category": "threat",
                  "scam_category_vi": "Đe doạ", "level": "Suspicious"}
        canonical = {"incitement_score": 60, "incitement_category": "call_to_violence",
                     "incitement_category_vi": "Kêu gọi bạo lực"}
        for detail, expected in (
            (legacy, (42, "Đe doạ")),
            (canonical, (60, "Kêu gọi bạo lực")),
            ({**legacy, **canonical}, (60, "Kêu gọi bạo lực")),
            ({**legacy, "incitement_score": 0, "incitement_category_vi": ""}, (0, "")),
        ):
            with self.subTest(detail=detail):
                run_id = self.db.save_payload({"posts": [post(analysis=detail)]})
                row = self.db.conn.execute(
                    "SELECT score,category,analysis_json FROM analyses WHERE run_id=?", (run_id,)).fetchone()
                self.assertEqual((row["score"], row["category"]), expected)
                self.assertEqual(json.loads(row["analysis_json"]), detail)
                self.assertEqual(self.db.payload(run_id)["posts"][0]["analysis"], detail)

    def test_concurrent_writer_waits_for_transaction_and_preserves_both_runs(self):
        ready, write, attempted, done = (threading.Event() for _ in range(4))
        errors = []

        def writer():
            try:
                with Database(self.path) as other:
                    ready.set()
                    if not write.wait(3):
                        raise AssertionError("Writer was never released")
                    attempted.set()
                    other.save_payload({"posts": [post(mid="2")]})
            except Exception as exc:
                errors.append(exc)
            finally:
                done.set()

        self.db.save_payload({"posts": [post(mid="1")]})
        worker = threading.Thread(target=writer, daemon=True)
        worker.start()
        try:
            self.assertTrue(ready.wait(3))
            self.db.conn.execute("BEGIN IMMEDIATE")
            write.set()
            self.assertTrue(attempted.wait(3))
            self.assertFalse(done.wait(0.05), "The second writer should wait for the held transaction")
        finally:
            self.db.conn.rollback()
            write.set()
            worker.join(3)
        self.assertFalse(worker.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(self.db.stats()["runs"], 2)
        self.assertEqual({row["message_id"] for row in self.db.messages()}, {"1", "2"})

    def test_roundtrip_unicode_and_unknown_fields(self):
        payload = {"posts": [post(extra={"x": "Tiếng Việt"})], "custom": [1, 2], "backend": "web"}
        rid = self.db.save_payload(payload)
        self.assertEqual(self.db.payload(rid), payload)
        self.assertEqual(self.db.messages()[0], payload["posts"][0])

    def test_search_folds_case_accents_and_layout_without_changing_text(self):
        record = post(text="Đầu  Tư\n\n  An\tToàn")
        self.db.save_payload({"posts": [record]})
        for query in ("đầu tư an toàn", "ĐẦU TƯ AN TOÀN", "DAU TU\nAN  TOAN"):
            with self.subTest(query=query):
                self.assertEqual(self.db.messages(keyword=query), [record])
        self.assertEqual(self.db.conn.execute("SELECT text FROM messages").fetchone()[0], record["text"])

    def require_fts(self):
        if not self.db.conn.execute("SELECT 1 FROM sqlite_master WHERE name='messages_fts'").fetchone():
            self.skipTest("SQLite FTS5/trigram unavailable")

    def downgrade_search_indexes(self):
        self.db.conn.executescript("""DROP TRIGGER IF EXISTS messages_fts_insert;
            DROP TRIGGER IF EXISTS messages_fts_update; DROP TRIGGER IF EXISTS messages_fts_delete;
            DROP TABLE IF EXISTS messages_fts; DROP INDEX IF EXISTS idx_messages_search_nul;
            DROP INDEX idx_analyses_message_run;
            PRAGMA user_version=6;""")

    def test_v8_to_v9_additive_migration_and_readonly_dashboard(self):
        from telegram_demo.dashboard_core.queries import QueriesMixin
        self.db.save_payload({"posts": [post(text="original v8 text")]})
        before = [tuple(r) for r in self.db.conn.execute("SELECT * FROM runs")]
        self.db.conn.executescript("""DROP INDEX idx_messages_deleted;
            ALTER TABLE messages DROP COLUMN deleted_at;
            ALTER TABLE messages DROP COLUMN edited_at;
            PRAGMA user_version=8;""")
        self.db.close()
        query = QueriesMixin()
        with closing(sqlite3.connect(self.path.as_uri() + '?mode=ro', uri=True)) as conn:
            conn.row_factory = sqlite3.Row
            row = dict(conn.execute(query._message_select(conn)).fetchone())
            self.assertIsNone(row['deleted_at'])
            self.assertIsNone(row['edited_at'])
            self.assertEqual(row['versions_count'], 0)
        self.db = Database(self.path)
        row = self.db.conn.execute('SELECT * FROM messages').fetchone()
        self.assertEqual(row['text'], 'original v8 text')
        self.assertIsNone(row['deleted_at'])
        self.assertIsNone(row['edited_at'])
        self.assertEqual([tuple(r) for r in self.db.conn.execute('SELECT * FROM runs')], before)
        self.assertEqual(self.db.conn.execute('PRAGMA user_version').fetchone()[0], storage.SCHEMA_VERSION)
        self.db.save_payload({'posts': [post(text='new v9 text', edited_at='2026-12-08T00:00:00+00:00')]})
        self.assertEqual(self.db.conn.execute('SELECT edited_at FROM messages').fetchone()[0], '2026-12-08T00:00:00+00:00')
        self.assertEqual(self.db.message_versions(row['id'])[0]['text'], 'original v8 text')

    def test_v6_migration_rebuilds_fts_and_preserves_data(self):
        self.require_fts()
        self.db.save_payload({"posts": [post(text="Đầu tư migration"), post(mid="2", text="other")]})
        self.db.save_payload({"posts": [post(text="Đầu tư migration", analysis={"scam_score": 99})]})
        self.downgrade_search_indexes()
        tables = [r[0] for r in self.db.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        before = {t: [tuple(r) for r in self.db.conn.execute(f'SELECT * FROM "{t}"')] for t in tables}
        self.db.close()
        self.db = Database(self.path)
        self.assertEqual(self.db.conn.execute("PRAGMA user_version").fetchone()[0], storage.SCHEMA_VERSION)
        self.assertEqual(before, {t: [tuple(r) for r in self.db.conn.execute(f'SELECT * FROM "{t}"')]
                                  for t in tables})
        self.assertEqual([r[0] for r in self.db.conn.execute(
            "SELECT rowid FROM messages_fts WHERE messages_fts MATCH ?", ('"dau tu"',))], [1])
        self.assertEqual([r["name"] for r in self.db.conn.execute(
            "PRAGMA index_info(idx_analyses_message_run)")], ["message_id", "run_id"])
        with Database(self.path) as again:
            # rank=1 also verifies agreement with the external content table.
            again.conn.execute("INSERT INTO messages_fts(messages_fts,rank) VALUES('integrity-check',1)")

    def test_v6_migration_respects_equivalent_analysis_index(self):
        self.downgrade_search_indexes()
        self.db.conn.execute("CREATE INDEX equivalent_lookup ON analyses(message_id,run_id,score)")
        self.db.conn.commit()
        self.db.close()
        self.db = Database(self.path)
        self.assertNotIn("idx_analyses_message_run",
                         {r["name"] for r in self.db.conn.execute("PRAGMA index_list(analyses)")})

    def test_fts_insert_update_delete_and_rollback(self):
        self.require_fts()
        self.db.save_payload({"posts": [post(text="originalneedle")]})
        def matches(query):
            return [r[0] for r in self.db.conn.execute(
                "SELECT rowid FROM messages_fts WHERE messages_fts MATCH ?", ('"' + query + '"',))]
        self.assertEqual(matches("iginal"), [1])
        self.db.save_payload({"posts": [post(text="replacementneedle")]})
        self.assertEqual(matches("iginal"), [])
        self.assertEqual(matches("acement"), [1])
        self.db.conn.execute("UPDATE messages SET search_text='rolledback' WHERE id=1")
        self.assertEqual(matches("rolledback"), [1])
        self.db.conn.rollback()
        self.assertEqual(matches("rolledback"), [])
        self.assertEqual(matches("acement"), [1])
        self.db.conn.execute("DELETE FROM messages WHERE id=1")
        self.assertEqual(matches("acement"), [])
        self.db.conn.execute("INSERT INTO messages_fts(messages_fts,rank) VALUES('integrity-check',1)")

    def test_fts_phrase_matches_literal_folded_substrings(self):
        self.require_fts()
        texts = ['Đầu TƯ an toàn', 'prefixMIDword suffix', 'literal "quote" AND OR NEAR * star',
                 'AND separate OR', 'spaces\n and\t tabs', 'dấu tiếng Việt', 'a_b 100% [test] foo-bar',
                 '☃☂☄ punctuation', 'unrelated']
        self.db.save_payload({"posts": [post(mid=str(i), text=text) for i, text in enumerate(texts)]})
        for query in ('ĐẦU TƯ', 'tu an', 'ixmidw', '"quote"', 'AND', 'OR NEAR', 'NEAR *',
                      '" AND OR', '* star', '"""', 'spaces AND', 'and\t tabs', 'tiếng việt',
                      'a_b', '100%', '[test]', 'foo-bar', '☃☂☄', 'missing'):
            folded = storage.search_text(query)
            with self.subTest(query=query):
                expected = [r[0] for r in self.db.conn.execute(
                    "SELECT id FROM messages WHERE instr(search_text,?)>0 ORDER BY id", (folded,))]
                actual = [r[0] for r in self.db.conn.execute(
                    "SELECT rowid FROM messages_fts WHERE messages_fts MATCH ? ORDER BY rowid",
                    ('"' + folded.replace('"', '""') + '"',))]
                self.assertEqual(actual, expected)

    def test_missing_fts_or_trigram_keeps_new_and_migrated_databases_usable(self):
        connect = sqlite3.connect
        for reason in ("no such module: fts5", "no such tokenizer: trigram"):
            class WithoutFts(sqlite3.Connection):
                def execute(self, sql, parameters=()):
                    if sql.startswith("CREATE VIRTUAL TABLE messages_fts"):
                        raise sqlite3.OperationalError(reason)
                    return super().execute(sql, parameters)
            for legacy in (False, True):
                with self.subTest(reason=reason, legacy=legacy):
                    if legacy:
                        self.downgrade_search_indexes()
                        self.db.close()
                    target = self.path if legacy else ":memory:"
                    with patch.object(storage.sqlite3, "connect", side_effect=lambda *a, **kw:
                                      connect(*a, **kw, factory=WithoutFts)), Database(target) as db:
                        self.assertEqual(db.conn.execute("PRAGMA user_version").fetchone()[0], storage.SCHEMA_VERSION)
                        self.assertIsNone(db.conn.execute(
                            "SELECT 1 FROM sqlite_master WHERE name LIKE 'messages_fts%'").fetchone())
                        db.save_payload({"posts": [post()]})
                        self.assertEqual(len(db.messages(keyword="đầu")), 1)
                    if legacy:
                        self.db = Database(self.path)

    def test_message_dedup_and_historical_analysis(self):
        payload = {"posts": [post()]}
        first = self.db.save_payload(payload)
        changed = copy.deepcopy(payload)
        changed["posts"][0]["analysis"]["scam_score"] = 99
        self.db.save_payload(changed, analyzer_version="test-v2")
        counts = self.db.stats()
        self.assertEqual((counts["runs"], counts["messages"], counts["analyses"]), (2, 1, 2))
        self.assertEqual(self.db.payload(first)["posts"][0]["analysis"]["scam_score"], 42)
        self.assertEqual(self.db.messages()[0]["analysis"]["scam_score"], 99)
        self.assertEqual(self.db.conn.execute("SELECT analyzer_version FROM analyses ORDER BY run_id DESC").fetchone()[0], "test-v2")

    def test_message_ids_scoped_by_chat(self):
        self.db.save_payload({"posts": [post("channel_one"), post("channel_two")]})
        self.assertEqual(self.db.stats()["messages"], 2)

    def test_edits_capture_old_exact_text_and_record_only_when_text_changes(self):
        original = post(text="Original\n  text", collected_at="first")
        self.db.save_payload({"posts": [original]})
        mid = self.db.conn.execute("SELECT id FROM messages").fetchone()[0]
        self.assertEqual(self.db.message_versions(mid), [])
        edited = post(text="Edited text", collected_at="second")
        run = self.db.save_payload({"posts": [edited]})
        version, = self.db.message_versions(mid)
        self.assertEqual(version["text"], original["text"])
        self.assertEqual(json.loads(version["record_json"]), original)
        self.assertEqual(version["run_id"], run)
        self.assertTrue(version["captured_at"])
        self.db.save_payload({"posts": [dict(edited, collected_at="third", author="new author")]})
        self.assertEqual(self.db.message_versions(mid), [version])
        # Formatting-only changes still update the row without a new version.
        self.db.save_payload({"posts": [post(text="Edited  text")]})
        self.assertEqual(self.db.message_versions(mid), [version])
        self.assertEqual(self.db.messages()[0]["text"], "Edited  text")

    def test_legacy_text_recollection_skips_formatting_version_but_captures_real_edit(self):
        legacy = post(text="xin chào straße bạn", collected_at="legacy")
        self.db.save_payload({"posts": [legacy]})
        mid = self.db.conn.execute("SELECT id FROM messages").fetchone()[0]
        verbatim = post(text="  Xin\tCHÀO\n\n  STRASSE\u00a0Bạn \r\n", collected_at="verbatim")
        self.db.save_payload({"posts": [verbatim]})
        self.assertEqual(self.db.message_versions(mid), [])
        self.assertEqual(self.db.messages()[0], verbatim)
        self.assertEqual(self.db.conn.execute("SELECT text FROM messages WHERE id=?", (mid,)).fetchone()[0],
                         verbatim["text"])

        edited = post(text="Xin CHÀO STRASSE Bạn!", collected_at="edited")
        run = self.db.save_payload({"posts": [edited]})
        version, = self.db.message_versions(mid)
        self.assertEqual(version["text"], verbatim["text"])
        self.assertEqual(json.loads(version["record_json"]), verbatim)
        self.assertEqual(version["run_id"], run)
        self.assertEqual(self.db.messages()[0], edited)

    def test_analyzer_version_precedence(self):
        for analysis_version, payload_version, expected in (
            ("analysis-v1", "payload-v1", "analysis-v1"),
            (None, "payload-v1", "payload-v1"),
            (None, None, "argument-v1"),
        ):
            with self.subTest(expected=expected):
                record = post()
                payload = {"posts": [record]}
                if analysis_version:
                    record["analysis"]["analyzer_version"] = analysis_version
                if payload_version:
                    payload["analyzer_version"] = payload_version
                rid = self.db.save_payload(payload, analyzer_version="argument-v1")
                self.assertEqual(self.db.conn.execute(
                    "SELECT analyzer_version FROM analyses WHERE run_id=?", (rid,)
                ).fetchone()[0], expected)

    def test_demo_isolated_from_live(self):
        self.db.save_payload({"posts": [post()], "backend": "demo (offline)"})
        self.db.save_payload({"posts": [post()], "backend": "telethon"})
        self.assertEqual(self.db.stats()["entities"], 2)
        self.assertEqual(self.db.stats()["messages"], 2)

    def test_mixed_demo_and_real_keep_separate_identities(self):
        rid = self.db.save_payload({"posts": [post(source="demo"), post(source="telegram-api")]})
        self.assertEqual(self.db.stats()["messages"], 2)
        self.assertEqual(self.db.stats()["entities"], 2)
        self.assertEqual(self.db.runs()[0]["namespace"], "mixed")
        self.assertEqual(len(self.db.payload(rid)["posts"]), 2)

    def test_username_rename_uses_stable_id(self):
        self.db.save_payload({"profiles": [{"username": "old_name", "account_id": 123, "kind": "user"}]})
        self.db.save_payload({"profiles": [{"username": "new_name", "account_id": 123, "kind": "user"}]})
        self.assertEqual(self.db.stats()["entities"], 1)
        self.assertEqual(len(self.db.profiles("@OLD_NAME")), 2)
        self.assertEqual(len(self.db.profiles("new_name")), 2)

    def test_same_numeric_id_different_peer_types(self):
        profiles = [{"username": "a_user", "account_id": 42, "kind": "user", "peer_type": "user"},
                    {"username": "a_chat", "account_id": 42, "kind": "group", "peer_type": "chat"},
                    {"username": "a_channel", "account_id": 42, "kind": "group", "peer_type": "channel"}]
        self.db.save_payload({"profiles": profiles})
        self.assertEqual(self.db.stats()["entities"], 3)

    def test_promote_web_identity_on_api_lookup(self):
        web_run = self.db.save_payload({"posts": [post("some_name", channel_title="Web title")]})
        provisional = self.db.alias_history("some_name")[0]
        first_seen = self.db.conn.execute("SELECT first_seen FROM entities").fetchone()[0]
        api_run = self.db.save_payload({"profiles": [{"username": "some_name", "account_id": 123, "kind": "channel"}],
                              "posts": [post("some_name", chat_id=123, peer_type="channel")]})
        self.assertEqual(self.db.stats()["entities"], 1)
        self.assertEqual(self.db.stats()["messages"], 1)
        entity = self.db.conn.execute("SELECT * FROM entities").fetchone()
        self.assertEqual(entity["id"], provisional["entity_id"])
        self.assertEqual(entity["telegram_id"], "123")
        self.assertEqual((entity["title"], entity["first_seen"]), ("Web title", first_seen))
        history = self.db.alias_history("@SOME_NAME", "telegram")
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["entity_id"], provisional["entity_id"])
        self.assertEqual(history[0]["telegram_id"], "123")
        self.assertEqual(history[0]["first_seen"], provisional["first_seen"])
        self.assertEqual(history[0]["run_id"], web_run)
        merges = self.db.merge_log()
        self.assertEqual(len(merges), 1)
        self.assertEqual((merges[0]["messages_moved"], merges[0]["messages_merged"]), (0, 0))
        self.assertEqual(merges[0]["run_id"], api_run)
        self.assertEqual(merges[0]["old_entity_id"], provisional["entity_id"])
        self.assertEqual(merges[0]["new_entity_id"], history[0]["entity_id"])
        self.assertEqual(merges[0]["new_telegram_id"], "123")
        self.assertEqual(json.loads(merges[0]["details_json"]), {"promoted": True})

    def test_merge_audit_counts_moved_and_duplicate_messages(self):
        self.db.save_payload({"posts": [post("old_name", chat_id=123)]})
        self.db.save_payload({"posts": [post("new_name"), post("new_name", mid="2")]})
        run = self.db.save_payload({"profiles": [{"username": "new_name", "account_id": 123}]})
        merge, = self.db.merge_log()
        self.assertEqual((merge["messages_moved"], merge["messages_merged"]), (1, 1))
        self.assertEqual(merge["run_id"], run)
        self.assertEqual(self.db.stats()["analyses"], 3)
        self.assertEqual(self.db.conn.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_merge_existing_id_with_provisional_history(self):
        self.db.save_payload({"posts": [post("old_name", chat_id=123, peer_type="channel")]})
        self.db.save_payload({"posts": [post("new_name")]})
        self.db.save_payload({"profiles": [{"username": "new_name", "account_id": 123, "kind": "channel"}]})
        self.assertEqual(self.db.stats()["entities"], 1)
        self.assertEqual(self.db.stats()["messages"], 1)
        self.assertEqual(self.db.stats()["analyses"], 2)
        self.assertEqual(self.db.conn.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_secondary_alias_merges_earlier_web_history(self):
        self.db.save_payload({"posts": [post("secondary", mid="1")]})
        self.db.save_payload({"profiles": [{"username": "primary", "usernames": ["primary", "secondary"],
                                           "account_id": 42, "kind": "channel"}]})
        self.db.save_payload({"posts": [post("primary", mid="2", chat_id=42, peer_type="channel")]})
        self.assertEqual(self.db.stats()["entities"], 1)
        self.assertEqual(len(self.db.messages(username="secondary")), 2)
        self.assertEqual(len(self.db.messages(username="primary")), 2)

    def test_merge_keeps_newest_observation_of_edited_message(self):
        self.db.save_payload({"posts": [post("old_name", chat_id=42, peer_type="channel", text="old text")]})
        self.db.save_payload({"posts": [post("new_name", text="new edited text")]})
        self.db.save_payload({"posts": [post("new_name", text="newest edited text")]})
        run = self.db.save_payload({"profiles": [{"username": "new_name", "account_id": 42, "kind": "channel"}]})
        self.assertEqual(self.db.messages()[0]["text"], "newest edited text")
        self.assertEqual(len(self.db.messages("edited")), 1)
        self.assertEqual(self.db.stats()["analyses"], 3)
        mid = self.db.conn.execute("SELECT id FROM messages").fetchone()[0]
        captured, transferred = self.db.message_versions(mid)
        self.assertEqual((captured["text"], captured["run_id"]), ("old text", run))
        self.assertEqual(transferred["text"], "new edited text")
        self.assertEqual(self.db.conn.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_reassigned_username_does_not_merge_known_accounts(self):
        self.db.save_payload({"profiles": [{"username": "reused", "account_id": 1, "kind": "user"}]})
        self.db.save_payload({"profiles": [{"username": "reused", "account_id": 2, "kind": "user"}]})
        self.assertEqual(self.db.stats()["entities"], 2)
        # Username lookups still follow the current binding, not all owners.
        self.assertEqual(self.db.profiles("reused")[0]["account_id"], 2)
        self.assertEqual([r["account_id"] for r in self.db.profiles("reused")], [2])
        self.assertEqual([r["telegram_id"] for r in self.db.alias_history("@REUSED")], ["1", "2"])
        self.assertEqual(self.db.merge_log(), [])

    def test_alias_spans_track_unchanged_binding_returning_owner_and_namespace(self):
        with patch.object(storage, "now", return_value="2026-01-01T00:00:00+00:00"):
            first_run = self.db.save_payload({"posts": [post("reused", chat_id=1)]})
        with patch.object(storage, "now", return_value="2026-02-01T00:00:00+00:00"):
            self.db.save_payload({"posts": [post("REUSED", chat_id=1)]})
        span, = self.db.alias_history("reused", "telegram")
        self.assertEqual(span["first_seen"], "2026-01-01T00:00:00+00:00")
        self.assertEqual(span["last_seen"], "2026-02-01T00:00:00+00:00")
        self.assertEqual(span["run_id"], first_run)
        self.db.save_payload({"posts": [post("reused", chat_id=2, text="new owner")]})
        self.assertEqual([r["text"] for r in self.db.messages(username="@reused")], ["new owner"])
        self.db.save_payload({"posts": [post("reused", chat_id=1)]})
        self.db.save_payload({"posts": [post("reused", source="demo")]})
        self.assertEqual([r["telegram_id"] for r in self.db.alias_history("reused", "telegram")], ["1", "2", "1"])
        self.assertEqual(len(self.db.alias_history("reused")), 4)
        self.assertEqual(self.db.alias_history("' OR 1=1 --"), [])
        self.assertEqual(self.db.merge_log(), [])

    def test_owner_changed_guard_retains_provisional_and_audits_all_resolution_paths(self):
        for mode in ("new_id", "existing_id", "secondary_alias"):
            with self.subTest(mode=mode), Database(":memory:") as db:
                with patch.object(storage, "now", return_value="2026-02-01T00:00:00+00:00"):
                    db.save_payload({"posts": [post("reused", chat_id=1)]})
                # Model an unbound username with legacy web-only observations.
                # Collection dates describe observations, not actual ownership.
                with db.transaction():
                    db.conn.execute("DELETE FROM entity_aliases WHERE username='reused'")
                if mode != "new_id":
                    db.save_payload({"posts": [post("new_owner", chat_id=2)]})
                db.save_payload({"posts": [post("reused", posted_at="2026-01-01T00:00:00Z")]})
                provisional = db.alias_history("reused")[-1]["entity_id"]
                profile = {"username": "new_owner" if mode == "secondary_alias" else "reused",
                           "account_id": 2, "usernames": ["reused"] if mode == "secondary_alias" else []}
                run = db.save_payload({"profiles": [profile]})
                merge, = db.merge_log()
                self.assertEqual(json.loads(merge["details_json"]), {"skipped": "username_owner_changed"})
                self.assertEqual((merge["messages_moved"], merge["messages_merged"]), (0, 0))
                self.assertEqual((merge["run_id"], merge["old_entity_id"], merge["new_telegram_id"]),
                                 (run, provisional, "2"))
                self.assertEqual(db.conn.execute("SELECT telegram_id FROM entities WHERE id=?", (provisional,)).fetchone()[0], None)
                self.assertEqual(db.conn.execute("SELECT COUNT(*) FROM messages WHERE entity_id=?", (provisional,)).fetchone()[0], 1)
                self.assertEqual([r["telegram_id"] for r in db.alias_history("reused")], ["1", None, "2"])
                self.assertEqual(db.conn.execute("PRAGMA foreign_key_check").fetchall(), [])
                # old_entity_id has no FK; deleting a skipped source must still
                # remove its merge attempts, leaving the resolved owner intact.
                db.delete_source(provisional)
                self.assertEqual(db.merge_log(), [])
                self.assertEqual([r["telegram_id"] for r in db.alias_history("reused")], ["1", "2"])

    def test_promotion_owner_guard_preserves_provisional_regardless_of_message_dates(self):
        for posted in (None, "invalid", "2026-02-02T00:00:00Z"):
            with self.subTest(posted=posted), Database(":memory:") as db:
                with patch.object(storage, "now", return_value="2026-02-01T00:00:00+00:00"):
                    db.save_payload({"posts": [post("reused", chat_id=1)]})
                with db.transaction():
                    db.conn.execute("DELETE FROM entity_aliases WHERE username='reused'")
                db.save_payload({"posts": [post("reused", posted_at=posted)]})
                provisional = dict(db.conn.execute("SELECT * FROM entities WHERE telegram_id IS NULL").fetchone())
                message = dict(db.conn.execute("SELECT * FROM messages WHERE entity_id=?", (provisional["id"],)).fetchone())
                run = db.save_payload({"profiles": [{"username": "REUSED", "account_id": 2}]})
                resolved = db.resolve_entity(telegram_id=2)
                self.assertNotEqual(resolved["id"], provisional["id"])
                self.assertEqual(dict(db.conn.execute("SELECT * FROM entities WHERE id=?", (provisional["id"],)).fetchone()), provisional)
                self.assertEqual(dict(db.conn.execute("SELECT * FROM messages WHERE id=?", (message["id"],)).fetchone()), message)
                merge, = db.merge_log()
                self.assertEqual((merge["old_entity_id"], merge["new_entity_id"], merge["new_telegram_id"], merge["run_id"]),
                                 (provisional["id"], resolved["id"], "2", run))
                self.assertEqual((merge["messages_moved"], merge["messages_merged"]), (0, 0))
                self.assertEqual(json.loads(merge["details_json"]), {"skipped": "username_owner_changed"})
                self.assertEqual([r["telegram_id"] for r in db.alias_history("reused")], ["1", None, "2"])
                self.assertEqual(db.conn.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_existing_id_owner_guard_merges_when_dates_are_missing_or_show_no_conflict(self):
        for posted, expected in ((None, "insufficient_data"), ("invalid", "insufficient_data"),
                                 ("2026-02-02T00:00:00Z", "no_conflict"),
                                 ("2026-02-01T01:00:00+01:00", "no_conflict")):
            with self.subTest(posted=posted), Database(":memory:") as db:
                with patch.object(storage, "now", return_value="2026-02-01T00:00:00+00:00"):
                    db.save_payload({"posts": [post("reused", chat_id=1)]})
                with db.transaction():
                    db.conn.execute("DELETE FROM entity_aliases WHERE username='reused'")
                db.save_payload({"profiles": [{"username": "new_owner", "account_id": 2}]})
                db.save_payload({"posts": [post("reused", posted_at=posted)]})
                db.save_payload({"profiles": [{"username": "reused", "account_id": 2}]})
                merge, = db.merge_log()
                self.assertEqual(json.loads(merge["details_json"]), {"guard": expected})
                self.assertEqual(merge["messages_moved"], 1)
                self.assertEqual(db.stats()["entities"], 2)

    def test_v4_migration_backfills_aliases_and_preserves_existing_data(self):
        run = self.db.save_payload({"posts": [post("first_alias", chat_id=123)]})
        self.db.save_payload({"posts": [post("second_alias", chat_id=123)]})
        entity = dict(self.db.conn.execute("SELECT * FROM entities").fetchone())
        self.db.conn.executescript("DROP TABLE entity_alias_history; DROP TABLE entity_merges; DROP TABLE message_versions; PRAGMA user_version=4;")
        tables = [r[0] for r in self.db.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        before = {t: [tuple(r) for r in self.db.conn.execute(f'SELECT * FROM "{t}"')] for t in tables}
        self.db.close()
        self.db = Database(self.path)
        after = {t: [tuple(r) for r in self.db.conn.execute(f'SELECT * FROM "{t}"')] for t in tables}
        self.assertEqual(before, after)
        self.assertEqual(self.db.conn.execute("PRAGMA user_version").fetchone()[0], storage.SCHEMA_VERSION)
        self.assertEqual(self.db.payload(run)["posts"][0]["channel"], "first_alias")
        for alias in ("first_alias", "second_alias"):
            span, = self.db.alias_history(alias)
            self.assertEqual((span["entity_id"], span["telegram_id"], span["first_seen"], span["last_seen"], span["run_id"]),
                             (entity["id"], "123", entity["first_seen"], entity["last_seen"], None))
        self.assertEqual(self.db.merge_log(), [])
        self.assertEqual(self.db.conn.execute("SELECT COUNT(*) FROM message_versions").fetchone()[0], 0)
        self.assertEqual(self.db.conn.execute("PRAGMA foreign_key_check").fetchall(), [])
        with Database(self.path) as reopened:
            self.assertEqual(len(reopened.alias_history("first_alias")), 1)

    def test_v5_migration_adds_versions_without_rewriting_data(self):
        run = self.db.save_payload({"posts": [post()]})
        self.db.conn.executescript("DROP TABLE message_versions; PRAGMA user_version=5;")
        self.db.close()
        self.db = Database(self.path)
        self.assertEqual(self.db.conn.execute("PRAGMA user_version").fetchone()[0], storage.SCHEMA_VERSION)
        self.assertEqual(self.db.payload(run), {"posts": [post()]})
        self.assertEqual(self.db.conn.execute("SELECT COUNT(*) FROM message_versions").fetchone()[0], 0)
        mid = self.db.conn.execute("SELECT id FROM messages").fetchone()[0]
        self.db.save_payload({"posts": [post(text="edited after migration")]})
        self.assertEqual(self.db.message_versions(mid)[0]["text"], post()["text"])

    def test_dashboard_reads_old_and_current_schemas_without_migrating(self):
        from telegram_demo import dashboard_service as ds

        for version in (4, 5, 6, storage.SCHEMA_VERSION):
            with self.subTest(version=version):
                path = Path(self.tmp.name) / f"dashboard-v{version}.sqlite3"
                with Database(path) as db:
                    db.save_payload({"posts": [post()]})
                    mid = db.conn.execute("SELECT id FROM messages").fetchone()[0]
                    db.save_payload({"posts": [post(text="edited for dashboard")]})
                    if version < 7:
                        db.conn.executescript("""DROP TRIGGER IF EXISTS messages_fts_insert;
                            DROP TRIGGER IF EXISTS messages_fts_update; DROP TRIGGER IF EXISTS messages_fts_delete;
                            DROP TABLE IF EXISTS messages_fts; DROP INDEX IF EXISTS idx_messages_search_nul;
                            DROP INDEX idx_analyses_message_run;""")
                    db.conn.execute(f"PRAGMA user_version={version}")
                    db.conn.commit()
                    if version < 6:
                        db.conn.executescript(f"DROP TABLE message_versions; PRAGMA user_version={version};")
                    if version == 4:
                        db.conn.executescript("DROP TABLE entity_alias_history; DROP TABLE entity_merges; PRAGMA user_version=4;")
                before = path.read_bytes()
                # read_db needs only the selected path. Avoid starting dashboard
                # workers or loading credentials for this read-only contract.
                app = ds.DashboardApp.__new__(ds.DashboardApp)
                app.db_path = path
                with patch.object(ds, "DATA_DIR", path.parent), app.read_db() as conn:
                    self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], version)
                    self.assertEqual(len(app.sources(conn)), 1)
                    self.assertEqual(app.message_detail(conn, mid)["message"]["versions_count"],
                                     1 if version >= 6 else 0)
                    self.assertEqual(app.messages(conn, query="dashboard")["total"], 1)
                    with self.assertRaises(sqlite3.OperationalError):
                        conn.execute("DELETE FROM entities")
                self.assertEqual(path.read_bytes(), before)

    def test_profiles_common_groups_searches_invites(self):
        payload = {"profiles": [{"username": "person", "account_id": 1, "kind": "user", "phone": "test-only",
                                 "common_groups": [{"id": 7, "username": "group_chat", "kind": "group", "title": "Nhóm"}]}],
                   "keywords": ["test"], "usernames": [{"username": "other_user", "keywords": ["test"], "name": "Tên"}],
                   "invite_links": [{"link": "https://t.me/+example"}],
                   "groups": [{"channel": "group_chat", "group_score": 20, "group_level": "Normal"}], "posts": []}
        rid = self.db.save_payload(payload)
        stats = self.db.stats()
        for key in ("profile_snapshots", "common_groups", "group_summaries", "search_results", "invite_links"):
            self.assertEqual(stats[key], 1)
        self.assertEqual(self.db.payload(rid), payload)
        self.assertEqual(self.db.profiles("person")[0]["phone"], "test-only")

    def test_common_groups_keep_typed_peer_ids(self):
        from telegram_demo.cli import demo_telegram_api as api
        basic = type("Chat", (), {"id": 50, "title": "Basic group"})()
        supergroup = type("Channel", (), {"id": 50, "title": "Supergroup", "broadcast": False})()
        profile = {"username": "person", "account_id": 12, "kind": "user",
                   "common_groups": [api._chat_row(basic), api._chat_row(supergroup)]}
        self.db.save_payload({"profiles": [profile]})
        self.assertEqual(self.db.stats()["common_groups"], 2)
        self.assertEqual(self.db.stats()["entities"], 3)

    def test_import_legacy_nested_history(self):
        payload = {"found": [{"invite": "https://t.me/+example", "title": "Nhóm", "chat_id": 123,
                              "peer_type": "chat", "history": [{"message_id": "9", "text": "Tin cũ"}]}]}
        rid = self.db.save_payload(payload)
        self.assertEqual(self.db.stats()["messages"], 1)
        self.assertEqual(self.db.stats()["analyses"], 0)
        self.assertEqual(self.db.messages("tin cu")[0]["message_id"], "9")
        self.assertEqual(self.db.payload(rid), payload)

    def test_list_payload_roundtrip_preserves_root_type(self):
        payload = [post()]
        rid = self.db.save_payload(payload)
        self.assertEqual(self.db.payload(rid), payload)
        self.assertEqual(self.db.stats()["messages"], 1)

    def test_search_literal_values_and_accent_folding(self):
        self.db.save_payload({"posts": [post()]})
        self.assertEqual(len(self.db.messages("dau tu", "@TEST_CHANNEL")), 1)
        self.assertEqual(len(self.db.messages("100%_")), 1)
        self.assertEqual(self.db.messages("' OR 1=1 --"), [])
        self.assertEqual(self.db.messages(username="' OR 1=1 --"), [])

    def test_transaction_rolls_back_partial_run(self):
        with self.assertRaises(ValueError):
            self.db.save_payload({"posts": [post(), {"text": "missing identifiers"}]})
        self.assertEqual(self.db.stats()["runs"], 0)
        self.assertEqual(self.db.stats()["messages"], 0)
        self.assertEqual(self.db.stats()["entities"], 0)
        self.assertEqual(self.db.alias_history("test_channel"), [])

    def test_failed_collection_rolls_back_identity_merge_and_audit(self):
        self.db.save_payload({"posts": [post("some_name")]})
        original = self.db.alias_history("some_name")
        mid = self.db.conn.execute("SELECT id FROM messages").fetchone()[0]
        with self.assertRaises(ValueError):
            self.db.save_payload({"posts": [post("some_name", chat_id=123, text="edit rolled back"), {"text": "missing identifiers"}]})
        self.assertEqual(self.db.message_versions(mid), [])
        self.assertEqual(self.db.messages()[0]["text"], post()["text"])
        self.assertEqual(self.db.merge_log(), [])
        self.assertEqual(self.db.alias_history("some_name"), original)
        self.assertEqual(self.db.stats()["entities"], 1)
        self.assertEqual(self.db.stats()["runs"], 1)
        self.assertIsNone(self.db.conn.execute("SELECT telegram_id FROM entities").fetchone()[0])

    def test_import_idempotent_and_preserves_historical_scores(self):
        fixture = ROOT / "json_folder" / "posts_tg.json"
        first = self.db.import_json(fixture)
        self.assertEqual(first, self.db.import_json(fixture))
        self.assertEqual(self.db.stats()["runs"], 1)
        self.assertEqual(self.db.stats()["messages"], 17)
        self.assertEqual(self.db.conn.execute("SELECT DISTINCT analyzer_version FROM analyses").fetchone()[0], "unversioned")
        self.assertEqual(self.db.payload(first), json.loads(fixture.read_text(encoding="utf-8")))

    def test_reject_credentials_and_unknown_json(self):
        for payload in ({"api_id": 1, "api_hash": "secret"}, {"unrelated": 1}, {"posts": "invalid"}):
            with self.assertRaises(ValueError):
                self.db.save_payload(payload)
        with self.assertRaises(ValueError):
            self.db.import_json(ROOT / "json_folder" / "tg_api.json")
        self.assertEqual(self.db.stats()["runs"], 0)

    def test_does_not_modify_foreign_sqlite_database(self):
        foreign = Path(self.tmp.name) / "session.sqlite3"
        with closing(sqlite3.connect(foreign)) as conn:
            conn.execute("CREATE TABLE sessions(id INTEGER)")
        with self.assertRaises(ValueError):
            Database(foreign)
        with closing(sqlite3.connect(foreign)) as conn:
            self.assertEqual(conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall(), [("sessions",)])

    def test_future_schema_rejected(self):
        self.db.conn.execute("PRAGMA user_version=999")
        with self.assertRaises(ValueError):
            Database(self.path)

    def test_backup_live_wal_consistent(self):
        self.db.save_payload({"posts": [post()]})
        target = Path(self.tmp.name) / "backup.sqlite3"
        self.db.backup(target)
        with Database(target) as backup:
            self.assertEqual(backup.stats(), self.db.stats())
            self.assertEqual(backup.conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        with self.assertRaises(ValueError):
            self.db.backup(target)
        self.assertEqual(target.stat().st_mode & 0o777, 0o600)

    def test_configured_persistence_and_disable(self):
        import argparse
        storage.reset_storage()
        try:
            storage.configure_storage(argparse.Namespace(db=str(self.path), no_db=False), "test")
            storage.persist_payload({"posts": [post()]})
            self.assertEqual(self.db.conn.execute(
                "SELECT analyzer_version FROM analyses"
            ).fetchone()[0], analyzer.ANALYZER_VERSION)
            storage.configure_storage(argparse.Namespace(db=str(self.path), no_db=True), "test")
            self.assertIsNone(storage.persist_payload({"posts": [post()]}))
            self.assertEqual(self.db.stats()["runs"], 1)
        finally:
            storage.reset_storage()


class TestStorageConfig(unittest.TestCase):
    def setUp(self):
        storage.reset_storage()
        self.addCleanup(storage.reset_storage)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "configured.sqlite3"

    def configure(self, *flags, tool="test"):
        import argparse
        parser = argparse.ArgumentParser()
        storage.add_storage_arguments(parser)
        return storage.configure_storage(parser.parse_args(["--db", str(self.path), *flags]), tool)

    def test_unconfigured_and_reset_persistence_are_disabled(self):
        self.assertIsNone(storage.persist_payload({"posts": [post()]}))
        storage.classify_run(None)
        self.configure()
        storage.reset_storage()
        storage.reset_storage()
        self.assertIsNone(storage.persist_payload({"posts": [post()]}))
        storage.classify_run(1)
        self.assertFalse(self.path.exists())

    def test_no_db_then_db_replaces_immutable_configuration(self):
        disabled = self.configure("--no-db", tool="disabled")
        self.assertEqual(disabled, storage.StorageConfig(None, "disabled", None))
        self.assertIsNone(storage.persist_payload({"posts": [post()]}))
        self.assertFalse(self.path.exists())
        enabled = self.configure(tool="enabled")
        self.assertEqual(enabled, storage.StorageConfig(str(self.path), "enabled", None))
        with self.assertRaises(FrozenInstanceError):
            enabled.path = None
        self.assertEqual(storage.persist_payload({"posts": [post()]}), 1)
        with Database(self.path) as db:
            self.assertEqual(db.conn.execute("SELECT tool FROM runs").fetchone()[0], "enabled")
        self.assertIsNone(disabled.path)

    def test_second_database_configuration_replaces_first_path_and_tool(self):
        first = self.configure(tool="first")
        self.path = self.path.with_name("second.sqlite3")
        second = self.configure(tool="second")
        self.assertNotEqual(first, second)
        storage.persist_payload({"posts": [post()]})
        self.assertFalse(Path(first.path).exists())
        with Database(second.path) as db:
            self.assertEqual(db.conn.execute("SELECT tool FROM runs").fetchone()[0], "second")


class TestSQLiteCLI(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dbpath = Path(self.tmp.name) / "app.sqlite3"
        self.env = {**os.environ, "TELEGRAM_DB_PATH": str(self.dbpath)}

    def tearDown(self):
        self.tmp.cleanup()

    def cli(self, script, *args):
        commands = {"database.py": "db", "demo_telegram.py": "web",
                    "demo_telegram_api.py": "api", "keyword_usernames.py": "search"}
        return subprocess.run([sys.executable, str(ROOT / "main.py"), commands[script],
                               *map(str, args)],
                              cwd=ROOT, env=self.env, capture_output=True, text=True, timeout=30)

    def test_init_import_query_export_and_backup(self):
        for args in (("init",), ("import-json", "posts_tg.json"), ("import-json", "posts_tg.json")):
            result = self.cli("database.py", *args)
            self.assertEqual(result.returncode, 0, result.stderr)
        stats = self.cli("database.py", "stats")
        self.assertEqual(json.loads(stats.stdout)["runs"], 1)
        rows = self.cli("database.py", "messages", "--keyword", "tru so")
        self.assertTrue(json.loads(rows.stdout))
        exported = Path(self.tmp.name) / "export.json"
        result = self.cli("database.py", "export", "1", "--out", exported)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(exported.read_text(encoding="utf-8"))["total"], 17)
        self.assertNotEqual(self.cli("database.py", "export", "1", "--out", exported).returncode, 0)
        self.assertEqual(self.cli("database.py", "backup", Path(self.tmp.name) / "backup.sqlite3").returncode, 0)

    def test_rescore_appends_new_analyses_and_keeps_history(self):
        gambling = "NHÀ CÁI MỚI - NẠP ĐẦU TẶNG 116%, nổ hũ bắn cá rút nhanh uy tín"
        old = {"scam_score": 0, "level": "Normal", "scam_category": None, "requires_review": False}
        with Database(self.dbpath) as db:
            db.save_payload({"posts": [post("ads", "1", text=gambling, analysis=old),
                                       post("ads", "2", text="Chào buổi sáng", analysis=old)]},
                            analyzer_version="incitement-v5:old")
            current = analyzer.analyze({"text": "đã chấm"})
            current["analyzer_version"] = versions.ANALYZER_VERSION
            db.save_payload({"posts": [post("ads", "3", text="đã chấm", analysis=current)]})
        preview = self.cli("database.py", "rescore")
        self.assertEqual(preview.returncode, 0, preview.stderr)
        self.assertIn("2 cần chấm lại", preview.stdout)
        self.assertIn("gambling: 1", preview.stdout)
        with closing(sqlite3.connect(self.dbpath)) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM analyses").fetchone()[0], 3)
        result = self.cli("database.py", "rescore", "--yes")
        self.assertEqual(result.returncode, 0, result.stderr)
        with closing(sqlite3.connect(self.dbpath)) as conn:
            run_id, tool = conn.execute("SELECT id,tool FROM runs ORDER BY id DESC LIMIT 1").fetchone()
            self.assertEqual(tool, "rescore")
            rows = conn.execute("""SELECT m.message_id,a.score,a.analyzer_version,a.analysis_json
                FROM analyses a JOIN messages m ON m.id=a.message_id WHERE a.run_id=? ORDER BY m.message_id""",
                                (run_id,)).fetchall()
            self.assertEqual([r[0] for r in rows], ["1", "2"])
            self.assertTrue(all(r[2] == versions.ANALYZER_VERSION for r in rows))
            self.assertGreaterEqual(rows[0][1], incitement.THRESHOLD_SUSPICIOUS)
            self.assertEqual(json.loads(rows[0][3])["incitement_category"], "gambling")
            # Old rows are history, not overwritten.
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM analyses WHERE analyzer_version='incitement-v5:old'")
                             .fetchone()[0], 2)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM run_messages WHERE run_id=?", (run_id,)).fetchone()[0], 0)
        again = self.cli("database.py", "rescore", "--yes")
        self.assertIn("Không có gì cần chấm lại", again.stdout)
        with closing(sqlite3.connect(self.dbpath)) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM runs WHERE tool='rescore'").fetchone()[0], 1)

    def test_rescore_skips_messages_rescored_concurrently(self):
        with Database(self.dbpath) as db:
            db.save_payload({"posts": [post("ads", "1")]}, analyzer_version="old")
            real_analyze = analyzer.analyze

            def racing(record, ocr_text=""):
                fresh = real_analyze(record, ocr_text)
                fresh["analyzer_version"] = versions.ANALYZER_VERSION
                with Database(self.dbpath) as other:
                    other.save_payload({"posts": [post("ads", "1", analysis=fresh)]})
                return real_analyze(record, ocr_text)

            with patch.object(analyzer, "analyze", racing):
                result = db.rescore_heuristic(dry_run=False)
        self.assertEqual(result["skipped_concurrent"], 1)
        with closing(sqlite3.connect(self.dbpath)) as conn:
            rescored = conn.execute("""SELECT COUNT(*) FROM analyses a JOIN runs r ON r.id=a.run_id
                WHERE r.tool='rescore'""").fetchone()[0]
        self.assertEqual(rescored, 0)

    def test_aliases_and_merges_commands(self):
        with Database(self.dbpath) as db:
            db.save_payload({"posts": [post("some_name")]})
            db.save_payload({"posts": [post("some_name", chat_id=123)]})
        aliases = self.cli("database.py", "aliases", "@SOME_NAME", "--namespace", "telegram")
        self.assertEqual(aliases.returncode, 0, aliases.stderr)
        self.assertEqual([r["telegram_id"] for r in json.loads(aliases.stdout)], ["123"])
        merges = self.cli("database.py", "merges", "--limit", "1")
        self.assertEqual(merges.returncode, 0, merges.stderr)
        merge, = json.loads(merges.stdout)
        self.assertEqual((merge["messages_moved"], merge["messages_merged"]), (0, 0))
        self.assertEqual(json.loads(merge["details_json"]), {"promoted": True})
        self.assertNotEqual(self.cli("database.py", "merges", "--limit", "0").returncode, 0)

    def test_offline_tools_save_with_and_without_json(self):
        output = Path(self.tmp.name) / "posts.json"
        for script in ("demo_telegram.py", "demo_telegram_api.py"):
            result = self.cli(script, "--demo", "--limit", "17", "--no-report", "--out", output)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        result = self.cli("keyword_usernames.py", "--demo", "--keyword", "đầu tư")
        self.assertEqual(result.returncode, 0, result.stderr)
        with Database(self.dbpath) as db:
            self.assertEqual(db.stats()["runs"], 3)
            self.assertEqual(db.stats()["messages"], 17)
            self.assertGreater(db.stats()["search_results"], 0)
            self.assertEqual(db.conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        result = self.cli("demo_telegram.py", "--demo", "--no-db", "--no-report", "--out", output)
        self.assertEqual(result.returncode, 0, result.stderr)
        with Database(self.dbpath) as db:
            self.assertEqual(db.stats()["runs"], 3)

    def test_profile_tool_saves_without_out_offline_mock(self):
        import argparse
        from telegram_demo.cli import username_info
        profile = {"username": "a_user", "kind": "user", "exists": True, "source": "test"}
        args = argparse.Namespace(usernames=["a_user"], user=None, from_json=None, api=False,
                                  no_photo=True, photo_dir="", limit=0, common_limit=0, out=None)
        storage.reset_storage()
        try:
            storage.configure_storage(argparse.Namespace(db=str(self.dbpath), no_db=False), "username_info")
            with patch.object(username_info, "lookup_web", return_value=(profile, [])), patch.object(username_info, "print_profile"):
                self.assertEqual(username_info.run(args), 0)
            with Database(self.dbpath) as db:
                self.assertEqual(db.stats()["profile_snapshots"], 1)
                self.assertEqual(db.profiles("a_user")[0], profile)
        finally:
            storage.reset_storage()

    def test_missing_and_bad_inputs_return_nonzero(self):
        self.assertNotEqual(self.cli("database.py", "stats").returncode, 0)
        self.assertFalse(self.dbpath.exists())
        self.assertNotEqual(self.cli("database.py", "import-json", "missing.json").returncode, 0)
        self.assertNotEqual(self.cli("database.py", "import-json", "tg_api.json").returncode, 0)
        self.assertNotEqual(self.cli("database.py", "messages", "--limit", "-1").returncode, 0)
        self.assertNotEqual(self.cli("database.py", "export", "999", "--out", Path(self.tmp.name) / "no.json").returncode, 0)
        self.assertFalse((Path(self.tmp.name) / "no.json").exists())

    def test_api_run_preserves_same_id_messages_from_different_peer_types(self):
        import argparse
        import asyncio
        import contextlib
        import io
        from unittest.mock import AsyncMock
        from telegram_demo.cli import demo_telegram_api as api

        output = Path(self.tmp.name) / "typed-peers.json"
        chat_post = post("42", chat_id=42, peer_type="chat", entity_kind="group",
                         text="Basic chat message")
        channel_post = post("42", chat_id=42, peer_type="channel", entity_kind="group",
                            text="Supergroup message")
        args = argparse.Namespace(limit=1, session=None, watch=None, login=False,
                                  login_bot=False, user=None, channel=["basic", "supergroup"],
                                  search=None, keyword=None, media_dir=None, no_report=True,
                                  out=str(output))
        client = argparse.Namespace(
            get_me=AsyncMock(return_value=argparse.Namespace(first_name="Offline", username="test")),
            disconnect=AsyncMock())
        storage.reset_storage()
        try:
            storage.configure_storage(argparse.Namespace(db=str(self.dbpath), no_db=False),
                                      "demo_telegram_api")
            with patch.object(api, "_missing", return_value=0), \
                    patch.object(api, "load_credentials", return_value=(1, "offline")), \
                    patch.object(api, "bot_mode", return_value=False), \
                    patch.object(api, "open_client", new=AsyncMock(return_value=(client, None))), \
                    patch.object(api, "fetch_history", new=AsyncMock(
                        side_effect=[[chat_post], [channel_post, dict(channel_post)]])), \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(asyncio.run(api.run_async(args)), 0)
            payload = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(len(payload["posts"]), 2)
            self.assertEqual(len(payload["groups"]), 2)
            self.assertEqual({row["peer_type"] for row in payload["groups"]}, {"chat", "channel"})
            self.assertEqual({row["peer_type"] for row in payload["posts"]}, {"chat", "channel"})
            with Database(self.dbpath) as db:
                self.assertEqual(db.stats()["messages"], 2)
                self.assertEqual({row["peer_type"] for row in db.messages()}, {"chat", "channel"})
            client.disconnect.assert_awaited_once()
        finally:
            storage.reset_storage()


class DeleteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "del.sqlite3"

    def tearDown(self):
        self.tmp.cleanup()

    def assert_marker_erased(self, marker):
        for path in (self.path, Path(str(self.path) + "-wal")):
            if path.exists():
                self.assertNotIn(marker.encode(), path.read_bytes(), str(path))

    def test_thorough_deletes_erase_fts_trigrams_including_old_segments(self):
        for whole_source in (False, True):
            with self.subTest(whole_source=whole_source), Database(self.path) as db:
                if not db.conn.execute("SELECT 1 FROM sqlite_master WHERE name='messages_fts'").fetchone():
                    self.skipTest("SQLite FTS5/trigram unavailable")
                # Three codepoints form one complete FTS term, so this checks
                # the shadow index itself as well as the original stored text.
                old_marker, marker = "☃☂☄", "☀☁☇"
                db.save_payload({"posts": [post("alpha", text=old_marker),
                                           post("beta", text="keep this message")]})
                db.save_payload({"posts": [post("alpha", text=marker)]})
                db.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                self.assertIn(old_marker.encode(), self.path.read_bytes())
                self.assertIn(marker.encode(), self.path.read_bytes())
                if whole_source:
                    db.delete_source(username="alpha")
                else:
                    mid = db.conn.execute("SELECT id FROM messages WHERE text=?", (marker,)).fetchone()[0]
                    db.delete_message(mid)
                self.assert_marker_erased(old_marker)
                self.assert_marker_erased(marker)
                db.conn.execute("INSERT INTO messages_fts(messages_fts,rank) VALUES('integrity-check',1)")
                self.assertEqual(len(db.messages(keyword="keep this")), 1)

    def test_thorough_deletes_erase_previous_message_versions(self):
        for whole_source in (False, True):
            with self.subTest(whole_source=whole_source), Database(self.path) as db:
                marker = f"unique_deleted_old_version_9ce7_{whole_source}"
                db.save_payload({"posts": [post("alpha", text=marker * 1000)]})
                db.save_payload({"posts": [post("alpha", text="current text")]})
                mid = db.conn.execute("SELECT id FROM messages").fetchone()[0]
                self.assertEqual(db.message_versions(mid)[0]["text"], marker * 1000)
                db.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                self.assertIn(marker.encode(), self.path.read_bytes())
                if whole_source:
                    db.delete_source(username="alpha")
                else:
                    db.delete_message(mid)
                self.assertEqual(db.message_versions(mid), [])
                self.assertEqual(db.conn.execute("PRAGMA foreign_key_check").fetchall(), [])
                self.assert_marker_erased(marker)

    def test_delete_source_removes_audit_and_prunes_historic_usernames(self):
        with Database(self.path) as db:
            old_run = db.save_payload({"posts": [post("historic_name")]})
            db.save_payload({"profiles": [{"username": "historic_name", "account_id": 123}]})
            db.save_payload({"profiles": [{"username": "current_name", "account_id": 123}]})
            entity = db.resolve_entity(telegram_id=123)
            other_run = db.save_payload({"posts": [post("historic_name", chat_id=456, text="keep other owner")]})
            self.assertEqual(len(db.alias_history("historic_name")), 2)
            self.assertEqual(len(db.merge_log()), 1)
            # The current aliases and primary name no longer mention the old
            # username. Only alias history can match this username-only payload.
            self.assertEqual([r[0] for r in db.conn.execute("SELECT username FROM entity_aliases WHERE entity_id=?", (entity["id"],))], ["current_name"])
            db.delete_source(entity["id"])
            self.assertEqual(db.payload(old_run), {"posts": []})
            self.assertEqual(db.payload(other_run)["posts"][0]["text"], "keep other owner")
            self.assertEqual(db.alias_history("current_name"), [])
            self.assertEqual([r["telegram_id"] for r in db.alias_history("historic_name")], ["456"])
            self.assertEqual(db.merge_log(), [])
            self.assertEqual(db.conn.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_delete_source_keeps_other_entity_merge_log_when_old_id_is_reused(self):
        with Database(self.path) as db:
            db.save_payload({"posts": [post("resolved", chat_id=123)]})
            db.save_payload({"posts": [post("provisional")]})
            db.save_payload({"profiles": [{"username": "provisional", "account_id": 123}]})
            merge, = db.merge_log()
            db.save_payload({"posts": [post("unrelated", chat_id=456)]})
            unrelated = db.resolve_entity(telegram_id=456)
            self.assertEqual(unrelated["id"], merge["old_entity_id"])
            db.delete_source(unrelated["id"])
            self.assertEqual(db.merge_log(), [merge])

    def test_delete_message_prunes_snapshots_and_erases_database_bytes(self):
        marker = "unique_deleted_message_7ac9e2"
        with Database(self.path) as db:
            target = post("alpha", text=marker * 1000)
            other = post("beta", text="Keep this other source with the same message ID")
            run = db.save_payload({"posts": [target, other]})
            list_run = db.save_payload([target, other])
            mid = db.conn.execute("SELECT id FROM messages WHERE text=?", (target["text"],)).fetchone()[0]
            review_marker = 'unique_deleted_review_note_6b5f'
            db.add_review(mid, status='dismissed', note=review_marker, reviewer='fixture')
            db.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            self.assertIn(marker.encode(), self.path.read_bytes())
            self.assertIn(review_marker.encode(), self.path.read_bytes())
            result = db.delete_message(mid)
            self.assertEqual(result["runs_rewritten"], 2)
            self.assertEqual(db.payload(run)["posts"], [other])
            self.assertEqual(db.payload(list_run), [other])
            self.assertTrue(result["vacuum_recommended"])
            self.assertEqual(result["warnings"], [])
            self.assertEqual(db.conn.execute("PRAGMA secure_delete").fetchone()[0], 1)
            self.assert_marker_erased(marker)
            self.assert_marker_erased(review_marker)
            self.assertEqual(db.review_history(mid), [])

    def test_delete_source_prunes_two_messages_and_source_only_runs(self):
        markers = ["unique_deleted_source_a019", "unique_deleted_source_b327"]
        with Database(self.path) as db:
            other = post("beta", text="Keep beta")
            run = db.save_payload({"posts": [post("alpha", str(i), text=m * 1000)
                                             for i, m in enumerate(markers)] + [other],
                                   "groups": [{"channel": "alpha"}, {"channel": "beta"}],
                                   "usernames": ["alpha", "beta"]})
            summary_run = db.save_payload({"posts": [], "groups": [{"channel": "ALPHA", "summary": markers[0]}],
                                           "usernames": [{"username": "alpha", "name": markers[1]}],
                                           "profiles": [{"username": "alpha", "kind": "user", "bio": markers[0]}]})
            mids = [row[0] for row in db.conn.execute("SELECT id FROM messages WHERE text != 'Keep beta'")]
            for kind, mid in zip(("image", "video"), mids):
                self.add_media_analysis(db, kind, mid, "")
            db.conn.commit()
            db.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            for marker in markers:
                self.assertIn(marker.encode(), self.path.read_bytes())
            result = db.delete_source(username="alpha")
            self.assertEqual(result["messages"], 2)
            self.assertEqual(result["runs_rewritten"], 2)
            self.assertEqual(result["image_analyses"], 1)
            self.assertEqual(result["video_analyses"], 1)
            self.assertEqual(db.stats()["image_classifications"], 0)
            self.assertEqual(db.stats()["video_classifications"], 0)
            self.assertEqual(db.payload(run), {"posts": [other], "groups": [{"channel": "beta"}],
                                               "usernames": ["beta"]})
            self.assertEqual(db.payload(summary_run), {"posts": [], "groups": [], "usernames": [], "profiles": []})
            self.assertEqual(db.stats()["runs"], 2)
            for marker in markers:
                self.assert_marker_erased(marker)

    def test_discovery_history_and_normalized_invites_are_pruned(self):
        marker = "unique_discovery_history_170f"
        for whole_source in (False, True):
            with self.subTest(whole_source=whole_source), Database(self.path) as db:
                found = {"invite": "https://t.me/+offline", "chat_id": 17,
                         "history": [{"message_id": "1", "text": marker},
                                     {"message_id": "2", "text": "keep history"}]}
                run = db.save_payload({"found": [found]})
                if whole_source:
                    db.delete_source(telegram_id=17)
                    self.assertEqual(db.payload(run), {"found": []})
                    self.assertEqual(db.stats()["invite_links"], 0)
                else:
                    mid = db.conn.execute("SELECT id FROM messages WHERE text=?", (marker,)).fetchone()[0]
                    db.delete_message(mid)
                    kept = {**found, "history": [found["history"][1]]}
                    self.assertEqual(db.payload(run), {"found": [kept]})
                    self.assertEqual(json.loads(db.conn.execute("SELECT record_json FROM invite_links WHERE run_id=?", (run,)).fetchone()[0]), kept)
                    db.delete_source(telegram_id=17)
                self.assert_marker_erased(marker)

    def test_identity_matching_preserves_other_namespaces_and_peer_types(self):
        with Database(self.path) as db:
            target = post("old_alias", chat_id=42, text="remove", source="telegram-api")
            others = [post("42", chat_id=42, peer_type="chat", text="basic chat", source="telegram-api"),
                      post("old_alias", chat_id=42, text="demo", source="demo")]
            run = db.save_payload({"posts": [target] + others})
            db.save_payload({"posts": [post("new_alias", chat_id=42, source="telegram-api")]})
            entity = db.conn.execute("SELECT id FROM entities WHERE namespace='telegram' AND peer_type='channel'").fetchone()[0]
            db.delete_source(entity)
            self.assertEqual(db.payload(run)["posts"], others)

    def add_media_analysis(self, db, kind, mid, artifact, source=""):
        fields = {"created_at": "now", "pipeline_version": "test", "message_row_id": mid,
                  "source_path": str(source), f"{kind}_sha256": "hash", "status": "ready",
                  "artifact_dir": str(artifact), "options_json": "{}", "media_json": "{}",
                  "ocr_json" if kind == "image" else "transcript_json": "{}",
                  "vision_json": "{}", "evidence_json": "unique_deleted_media_913e"}
        aid = db.conn.execute(f"INSERT INTO {kind}_analyses ({','.join(fields)}) VALUES ({','.join('?' for _ in fields)})",
                              list(fields.values())).lastrowid
        db.conn.execute(f"""INSERT INTO {kind}_classifications
            ({kind}_analysis_id,created_at,batch_id,provider,model,backend_key,rubric_version,rubric_json,
             evidence_sha256,evidence_json,source_json,status,label)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (aid, "now", "batch", "test", "test", "key", "v1", "{}", "hash",
             "unique_deleted_media_913e", "{}", "success", "threat"))

    def test_media_cleanup_is_bounded_and_removes_all_evidence(self):
        project = Path(self.tmp.name) / "project"
        media = project / "media"
        data = project / "data"
        artifact = media / "images" / "analysis"
        artifact.mkdir(parents=True)
        (artifact / "ocr.txt").write_text("OCR evidence")
        downloaded = media / "attachment.jpg"
        downloaded.write_bytes(b"download")
        historical = media / "older.jpg"
        historical.write_bytes(b"older download")
        outside = Path(self.tmp.name) / "outside"
        outside.mkdir()
        (outside / "keep.txt").write_text("outside evidence")
        # A symlink inside the artifact tree must never be traversed.
        (artifact / "external").symlink_to(outside, target_is_directory=True)
        with patch.multiple(storage.paths, DATA_DIR=data, MEDIA_DIR=media,
                            IMAGE_ARTIFACT_DIR=media / "images", VIDEO_ARTIFACT_DIR=media / "video"), Database(self.path) as db:
            db.save_payload({"posts": [post(media_path=str(historical))]})
            db.save_payload({"posts": [post(media_path=str(downloaded))]})
            mid = db.conn.execute("SELECT id FROM messages").fetchone()[0]
            self.add_media_analysis(db, "image", mid, artifact, downloaded)
            self.add_media_analysis(db, "video", mid, outside)
            db.conn.commit()
            result = db.delete_message(mid)
            self.assertEqual(result["image_analyses"], 1)
            self.assertEqual(result["video_analyses"], 1)
            self.assertEqual(result["files_deleted"], 4)  # OCR, symlink, two downloads
            self.assertEqual(len(result["warnings"]), 1)
            self.assertIn(str(outside), result["warnings"][0])
            self.assertTrue((outside / "keep.txt").exists())
            self.assertFalse(artifact.exists())
            self.assertFalse(downloaded.exists())
            self.assertFalse(historical.exists())
            for table in ("image_analyses", "video_analyses", "image_classifications", "video_classifications"):
                self.assertEqual(db.stats()[table], 0)
            self.assert_marker_erased("unique_deleted_media_913e")

    def test_symlink_escape_is_refused_and_file_failure_does_not_rollback(self):
        media = Path(self.tmp.name) / "media"
        media.mkdir()
        outside = Path(self.tmp.name) / "outside.jpg"
        outside.write_bytes(b"outside")
        (media / "escape.jpg").symlink_to(outside)
        owned = media / "owned.jpg"
        owned.write_bytes(b"owned")
        with patch.object(storage.paths, "MEDIA_DIR", media), Database(self.path) as db:
            for path in (media / "escape.jpg", owned):
                db.save_payload({"posts": [post(media_path=str(path))]})
                mid = db.conn.execute("SELECT id FROM messages").fetchone()[0]
                with patch.object(storage.os, "unlink", side_effect=PermissionError("test refusal")):
                    result = db.delete_message(mid)
                self.assertEqual(result["files_deleted"], 0)
                self.assertEqual(len(result["warnings"]), 1)
                self.assertEqual(db.stats()["messages"], 0)
        self.assertTrue(outside.exists())
        self.assertTrue(owned.exists())
        with Database(self.path) as db:
            self.assertEqual(db.stats()["messages"], 0)

    def test_database_failure_rolls_back_payload_and_evidence_before_file_cleanup(self):
        artifact = Path(self.tmp.name) / "artifact"
        artifact.mkdir()
        with Database(self.path) as db:
            original = {"posts": [post()]}
            run = db.save_payload(original)
            mid = db.conn.execute("SELECT id FROM messages").fetchone()[0]
            self.add_media_analysis(db, "image", mid, artifact)
            db.conn.execute("CREATE TRIGGER refuse_delete BEFORE DELETE ON messages BEGIN SELECT RAISE(ABORT, 'test refusal'); END")
            db.conn.commit()
            with self.assertRaises(sqlite3.IntegrityError):
                db.delete_message(mid)
            self.assertEqual(db.payload(run), original)
            self.assertEqual(db.stats()["image_analyses"], 1)
            self.assertEqual(db.stats()["image_classifications"], 1)
            self.assertTrue(artifact.exists())

    def test_delete_message_and_source_remove_dependants(self):
        with Database(self.path) as db:
            db.save_payload({"posts": [
                {"channel": "alpha", "message_id": "1", "text": "a", "url": "https://t.me/alpha/1"},
                {"channel": "alpha", "message_id": "2", "text": "b", "url": "https://t.me/alpha/2"},
                {"channel": "beta", "message_id": "1", "text": "c", "url": "https://t.me/beta/1"},
            ]}, tool="web", source="demo")
            alpha = db.resolve_entity(username="@alpha")
            message = db.conn.execute("SELECT id FROM messages WHERE entity_id=? ORDER BY id", (alpha["id"],)).fetchone()[0]
            db.conn.execute("""INSERT INTO message_classifications
                (message_row_id,batch_id,created_at,provider,model,backend_key,rubric_version,
                 rubric_json,input_sha256,input_text,source_json,status,label)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (message, "b", "2026-01-01T00:00:00+00:00", "dsh", "jev", "k", "r", "{}", "h", "a", "{}", "success", "threat"))
            db.conn.commit()
            removed = db.delete_message(message)
            self.assertEqual(removed["classifications"], 1)
            self.assertEqual(db.stats()["messages"], 2)
            self.assertEqual(db.stats()["message_classifications"], 0)
            removed = db.delete_source(username="alpha")
            self.assertEqual(removed["messages"], 1)
            self.assertEqual([r["username"] for r in db.conn.execute("SELECT username FROM entities")], ["beta"])
            self.assertEqual(db.stats()["messages"], 1)
            self.assertEqual(db.conn.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertRaises(LookupError, db.delete_message, 999999)
            self.assertRaises(LookupError, db.delete_source, username="missing")

    def test_cli_requires_yes_and_reports_preview(self):
        with Database(self.path) as db:
            db.save_payload({"posts": [{"channel": "alpha", "message_id": "1", "text": "a"}]},
                            tool="web", source="demo")
        env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
        command = [sys.executable, str(ROOT / "main.py"), "db", "--db", str(self.path),
                   "delete-source", "--username", "alpha"]
        preview = subprocess.run(command, capture_output=True, text=True, env=env)
        self.assertEqual(preview.returncode, 1)
        self.assertIn("Thêm --yes", preview.stderr)
        with Database(self.path) as db:
            self.assertEqual(db.stats()["entities"], 1)
        done = subprocess.run(command + ["--yes"], capture_output=True, text=True, env=env)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("Đã xóa nguồn alpha", done.stdout)
        with Database(self.path) as db:
            self.assertEqual(db.stats()["entities"], 0)
            self.assertEqual(db.stats()["messages"], 0)


if __name__ == "__main__":
    unittest.main()
