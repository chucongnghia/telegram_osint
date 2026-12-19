"""Offline dashboard media search, caption isolation, and additive migration tests."""
from contextlib import closing
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from telegram_demo import search_index, storage
from telegram_demo.dashboard_core.queries import QueriesMixin
from telegram_demo.image_pipeline import ImageStore
from telegram_demo.storage import Database
from telegram_demo.text_classifier import ClassifierStore
from telegram_demo.video_pipeline import VideoStore


class MessageMediaSearchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "media.sqlite3"
        self.db = Database(self.path)
        self.addCleanup(lambda: self.db.close())
        self.queries = QueriesMixin()
        self.image_post = {"channel": "media_source", "message_id": "1",
                           "text": "alphacap", "media_types": ["photo"]}
        self.video_post = {"channel": "media_source", "message_id": "2",
                           "text": "gammacap", "media_types": ["video"]}
        self.db.save_payload({"backend": "web", "posts": [self.image_post, self.video_post]})
        self.image_id, self.video_id = [row[0] for row in self.db.conn.execute(
            "SELECT id FROM messages ORDER BY id")]
        self.save_image(self.image_id)
        self.save_video(self.video_id)

    def save_image(self, mid, text="betaocr ĐẦU  TƯ\nảnh", status="success"):
        media = {"path": "/fixture/image.png", "original_path": "/fixture/image.png",
                 "artifact_dir": "/fixture", "sha256": "a" * 64, "size": 100,
                 "width": 10, "height": 10, "format": "PNG"}
        return ImageStore(self.db).save_analysis(
            media, ocr={"status": status, "text": text},
            vision={"status": "success", "frames": [
                {"timestamp": 0, "description": "imagevisionexcluded"}]},
            status="ready" if status == "success" else "error", options={}, message_row_id=mid)

    def save_video(self, mid, description="deltavision CHUYỂN  TIỀN", status="success"):
        extraction = {"media": {"path": "/fixture/video.mp4", "sha256": "b" * 64,
                                "duration": 2, "has_audio": True},
                      "artifact_dir": "/fixture", "frames": [{"timestamp": 0}],
                      "sampling": {"coverage": "sampled"},
                      "local_ocr": {"frames": [{"timestamp": 0, "text": "frameocrexcluded"}]}}
        return VideoStore(self.db).save_analysis(
            extraction, transcript={"status": "success", "text": "asrexcluded"},
            vision={"status": status, "frames": [
                {"timestamp": 0, "description": description, "ocr_text": "frameocrexcluded"}]},
            status="ready" if status == "success" else "error", options={}, message_row_id=mid)

    def assert_search(self, keyword, expected, conn=None, **filters):
        conn = self.db.conn if conn is None else conn
        page = self.queries.messages(conn, query=keyword, **filters)
        selected = self.queries.message_ids(conn, query=keyword, **filters)
        self.assertEqual({row["id"] for row in page["items"]}, set(expected))
        self.assertEqual(set(selected["ids"]), set(expected))
        self.assertEqual(page["total"], len(expected))
        self.assertEqual(selected["total"], len(expected))

    def test_dashboard_caption_and_media_search_with_fts_and_literal_fallback(self):
        cases = (("betaocr", [self.image_id]), ("deltavision", [self.video_id]),
                 ("alphacap", [self.image_id]), ("gammacap", [self.video_id]),
                 ("ĐẦU TƯ ẢNH", [self.image_id]), ("chuyen tien", [self.video_id]),
                 ("be", [self.image_id]), ("de", [self.video_id]),
                 ("asrexcluded", []), ("frameocrexcluded", []),
                 ("imagevisionexcluded", []), ("' OR 1=1 --", []))
        for keyword, expected in cases:
            with self.subTest(keyword=keyword):
                self.assert_search(keyword, expected)
                with patch.object(self.queries, "_messages_fts_available", return_value=False):
                    self.assert_search(keyword, expected)

    def test_schema_and_caption_consumers_remain_caption_only(self):
        column = next(row for row in self.db.conn.execute("PRAGMA table_info(messages)")
                      if row[1] == "media_search_text")
        self.assertEqual((column[2], column[3], column[4]), ("TEXT", 1, "''"))
        rows = self.db.conn.execute(
            "SELECT search_text,media_search_text FROM messages ORDER BY id").fetchall()
        self.assertEqual([tuple(row) for row in rows], [
            ("alphacap", "betaocr dau tu anh"), ("gammacap", "[0s] deltavision chuyen tien")])
        store = ClassifierStore(self.db)
        for keyword in ("betaocr", "deltavision"):
            self.assertEqual(self.db.messages(keyword=keyword), [])
            self.assertEqual(store.candidates(backend_key="fixture", keyword=keyword), [])
        self.assertEqual(len(self.db.messages(keyword="alphacap")), 1)
        self.assertEqual(len(store.candidates(backend_key="fixture", keyword="gammacap")), 1)
        if self.queries._messages_fts_available(self.db.conn):
            self.assertEqual(self.db.conn.execute(
                "SELECT rowid FROM messages_fts WHERE messages_fts MATCH ?", ('"betaocr"',)
            ).fetchall(), [])
            self.assertEqual([row[0] for row in self.db.conn.execute(
                "SELECT rowid FROM messages_fts WHERE messages_fts MATCH ?", ('"alphacap"',)
            )], [self.image_id])

    def test_recollection_keeps_media_index(self):
        self.db.save_payload({"backend": "web", "posts": [
            {**self.image_post, "text": "updatedcaption"},
            {**self.video_post, "text": "newvideocaption"}]})
        self.assert_search("betaocr", [self.image_id])
        self.assert_search("deltavision", [self.video_id])
        self.assert_search("alphacap", [])
        self.assert_search("updatedcaption", [self.image_id])

    def test_media_match_still_respects_other_filters(self):
        self.assert_search("betaocr", [], kind="video")
        self.assert_search("deltavision", [], kind="image")
        self.assert_search("betaocr", [], username="another_source")
        self.assert_search("betaocr", [], ids=str(self.video_id))
        self.assert_search("betaocr", [], level="missing")
        self.assert_search("betaocr", [], label="criticism")
        self.assert_search("betaocr", [], telegram_status="deleted")
        self.assert_search("betaocr", [self.image_id], kind="image", username="media_source")

    def test_latest_analysis_replaces_or_clears_stale_media_text(self):
        for mid, save, original in ((self.image_id, self.save_image, "betaocr"),
                                    (self.video_id, self.save_video, "deltavision")):
            with self.subTest(mid=mid):
                save(mid, "replacement")
                self.assert_search(original, [])
                self.assert_search("replacement", [mid])
                save(mid, "staleerrorcontent", status="error")
                self.assert_search("replacement", [])
                self.assert_search("staleerrorcontent", [])

    def test_image_and_video_parts_are_combined_without_caption(self):
        self.db.save_payload({"posts": [{**self.image_post, "media_types": ["photo", "video"]}]})
        self.save_video(self.image_id, "mixedvision")
        self.assert_search("betaocr", [self.image_id])
        self.assert_search("mixedvision", [self.image_id])
        value = self.db.conn.execute("SELECT media_search_text FROM messages WHERE id=?",
                                     (self.image_id,)).fetchone()[0]
        self.assertEqual(value, "betaocr dau tu anh [0s] mixedvision")

    def test_v12_readonly_fallback_then_migration_backfills_without_rewriting_history(self):
        tables = ("runs", "image_analyses", "video_analyses")
        history = {table: [tuple(row) for row in self.db.conn.execute(f"SELECT * FROM {table}")]
                   for table in tables}
        fts_schema = [tuple(row) for row in self.db.conn.execute(
            "SELECT name,sql FROM sqlite_master WHERE name LIKE 'messages_fts%' ORDER BY name")]
        self.db.conn.executescript("""ALTER TABLE messages DROP COLUMN media_search_text;
            PRAGMA user_version=12;""")
        self.db.close()
        with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)) as conn:
            conn.row_factory = sqlite3.Row
            for keyword, expected in (("alphacap", [self.image_id]), ("ga", [self.video_id]),
                                      ("betaocr", []), ("de", [])):
                self.assert_search(keyword, expected, conn)
                with patch.object(self.queries, "_messages_fts_available", return_value=False):
                    self.assert_search(keyword, expected, conn)
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 12)
            self.assertFalse(self.queries._messages_has_media_search(conn))
        self.db = Database(self.path)
        self.assertEqual(self.db.conn.execute("PRAGMA user_version").fetchone()[0], storage.SCHEMA_VERSION)
        self.assert_search("betaocr", [self.image_id])
        self.assert_search("deltavision", [self.video_id])
        self.assertEqual({table: [tuple(row) for row in self.db.conn.execute(f"SELECT * FROM {table}")]
                          for table in tables}, history)
        self.assertEqual([tuple(row) for row in self.db.conn.execute(
            "SELECT name,sql FROM sqlite_master WHERE name LIKE 'messages_fts%' ORDER BY name")],
            fts_schema)
        self.db.close()
        self.db = Database(self.path)
        self.assert_search("betaocr", [self.image_id])

    def test_migration_backfills_existing_column_and_leaves_caption_only_rows_empty(self):
        self.db.save_payload({"posts": [{"channel": "media_source", "message_id": "3",
                                          "text": "plaincaption"}]})
        self.db.conn.executescript("""UPDATE messages SET media_search_text='';
            PRAGMA user_version=12;""")
        self.db.close()
        self.db = Database(self.path)
        self.assert_search("betaocr", [self.image_id])
        self.assert_search("deltavision", [self.video_id])
        self.assertEqual(self.db.conn.execute(
            "SELECT media_search_text FROM messages WHERE message_id='3'").fetchone()[0], "")

    def test_analysis_and_index_update_roll_back_together(self):
        for kind, save, mid, keyword in (("image", self.save_image, self.image_id, "betaocr"),
                                         ("video", self.save_video, self.video_id, "deltavision")):
            with self.subTest(kind=kind):
                before = self.db.conn.execute(f"SELECT COUNT(*) FROM {kind}_analyses").fetchone()[0]
                with patch.object(search_index, "reindex_message", side_effect=RuntimeError("fixture")):
                    with self.assertRaisesRegex(RuntimeError, "fixture"):
                        save(mid, "replacement")
                self.assertEqual(self.db.conn.execute(
                    f"SELECT COUNT(*) FROM {kind}_analyses").fetchone()[0], before)
                self.assert_search(keyword, [mid])

    def test_backfill_tolerates_missing_optional_analysis_tables(self):
        with closing(sqlite3.connect(":memory:")) as conn:
            conn.execute("CREATE TABLE messages(id INTEGER PRIMARY KEY, text TEXT, "
                         "record_json TEXT, media_search_text TEXT NOT NULL DEFAULT '')")
            conn.execute("INSERT INTO messages(id,text,record_json) VALUES(1,'caption','{}')")
            search_index.backfill(conn)
            search_index.reindex_messages(conn, [1, 999])
            self.assertEqual(conn.execute("SELECT media_search_text FROM messages").fetchone()[0], "")


if __name__ == "__main__":
    unittest.main()
