"""Offline in-memory fixture tests for read-only message part projections."""
import json
from pathlib import Path
import sqlite3
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from telegram_demo.image_schema import IMAGE_SCHEMA
from telegram_demo.video_schema import VIDEO_SCHEMA
from telegram_demo.message_parts import attach_message_parts, message_kinds


PART_KEYS = {"id", "kind", "content", "status", "analysis_id", "analysis_status",
             "label", "classification_model", "classification_status",
             "classification_stale", "error_code", "provider", "content_truncated"}


class MessagePartsTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.addCleanup(self.conn.close)
        self.conn.executescript("""CREATE TABLE messages (
            id INTEGER PRIMARY KEY, text TEXT, record_json TEXT);
            """ + IMAGE_SCHEMA + VIDEO_SCHEMA)

    def message(self, mid=1, *, text="caption only", record=None):
        if record is None:
            record = {"media_types": ["photo", "video"]}
        self.conn.execute("INSERT INTO messages VALUES(?,?,?)",
                          (mid, text, json.dumps(record)))
        return {"id": mid, "text": text, "label": "caption-label",
                "classification_model": "caption-model", "classification_status": "success",
                "classification_stale": True, "has_photo": False, "has_video": False}

    def analysis(self, kind, mid=1, *, source=None, status="ready", error=None):
        if source is None:
            source = ({"status": "success", "provider": "local-ocr", "text": "OCR only"}
                      if kind == "image" else {"status": "success", "provider": "semantic-vision",
                      "frames": [{"timestamp": 1.5, "description": "A person enters a room.",
                                  "ocr_text": "NOT DESCRIPTION"}]})
        values = {"created_at": "fixture", "pipeline_version": "fixture", "message_row_id": mid,
                  "source_path": "/private/path", f"{kind}_sha256": "a" * 64,
                  "status": status, "artifact_dir": "/private/artifacts", "options_json": "{}",
                  "media_json": json.dumps({"local_ocr": {"text": "PRIVATE LOCAL OCR"}}),
                  "vision_json": "{}", "evidence_json": "{}", "error_code": error}
        if kind == "image":
            values["ocr_json"] = json.dumps(source)
        else:
            values["vision_json"] = json.dumps(source)
            values["transcript_json"] = json.dumps({"status": "success", "text": "PRIVATE ASR"})
        keys = ",".join(values)
        return self.conn.execute(f"INSERT INTO {kind}_analyses ({keys}) VALUES "
                                 f"({','.join('?' for _ in values)})", list(values.values())).lastrowid

    def classify(self, kind, aid, *, label="media-label", status="success", model="media-model"):
        values = {f"{kind}_analysis_id": aid, "created_at": "fixture", "batch_id": "fixture",
                  "provider": "judge", "model": model, "backend_key": "fixture",
                  "rubric_version": "fixture", "rubric_json": "{}", "evidence_sha256": "a" * 64,
                  "evidence_json": "{}", "source_json": "{}", "status": status,
                  "label": label if status == "success" else None, "error_code": None}
        return self.conn.execute(f"INSERT INTO {kind}_classifications ({','.join(values)}) "
                                 f"VALUES ({','.join('?' for _ in values)})", list(values.values())).lastrowid

    def parts(self, row):
        result = attach_message_parts(self.conn, [row])
        self.assertIs(result[0], row)
        for part in row["parts"]:
            self.assertEqual(set(part), PART_KEYS)
        return {part["kind"]: part for part in row["parts"]}

    def test_mixed_message_has_three_independent_parts(self):
        row = self.message()
        image = self.analysis("image")
        video = self.analysis("video")
        self.classify("image", image, label="image-label")
        self.classify("video", video, label="video-label")
        parts = self.parts(row)
        self.assertEqual(list(parts), ["text", "image", "video"])
        self.assertEqual([part["id"] for part in parts.values()], ["1:text", "1:image", "1:video"])
        self.assertEqual(parts["text"]["content"], "caption only")
        self.assertEqual(parts["image"]["content"], "OCR only")
        self.assertEqual(parts["video"]["content"], "[1.5s] A person enters a room.")
        self.assertEqual(parts["text"]["label"], "caption-label")
        self.assertEqual(parts["image"]["label"], "image-label")
        self.assertEqual(parts["video"]["label"], "video-label")
        self.assertTrue(row["has_photo"] and row["has_video"])
        self.assertNotIn("record_json", row)
        self.assertNotIn("PRIVATE", json.dumps(parts))

    def test_image_only_ocr_never_caption_or_image_vision(self):
        row = self.message(record={"media_types": ["photo"]})
        aid = self.analysis("image")
        self.conn.execute("UPDATE image_analyses SET vision_json=? WHERE id=?",
                          (json.dumps({"status": "success", "frames": [{"description": "NOT OCR"}]}), aid))
        part = self.parts(row)["image"]
        self.assertEqual(part["content"], "OCR only")
        self.assertEqual(part["provider"], "local-ocr")

    def test_image_success_empty_is_not_pending_or_legacy_fallback(self):
        row = self.message(record={"media_types": ["photo"], "ocr_text": "STALE LEGACY"})
        self.analysis("image", source={"status": "success", "text": ""})
        part = self.parts(row)["image"]
        self.assertEqual((part["content"], part["status"]), ("", "empty"))

    def test_image_failure_does_not_reuse_partial_text_or_legacy(self):
        row = self.message(record={"media_types": ["photo"], "ocr_text": "STALE LEGACY"})
        self.analysis("image", status="error", error="ocr_failed",
                      source={"status": "error", "reason": "ocr_failed", "text": "UNFINISHED"})
        part = self.parts(row)["image"]
        self.assertEqual((part["content"], part["status"], part["error_code"]), ("", "error", "ocr_failed"))

    def test_collection_ocr_fallback_only_when_no_linked_analysis(self):
        row = self.message(record={"media_types": ["image"], "ocr": {
            "status": "success", "provider": "collection-ocr", "text": "collection evidence"}})
        part = self.parts(row)["image"]
        self.assertEqual((part["content"], part["status"], part["analysis_id"]),
                          ("collection evidence", "ready", None))
        self.analysis("image", source={"status": "skipped"}, status="partial")
        part = self.parts(row)["image"]
        self.assertEqual((part["content"], part["status"]), ("", "pending"))

    def test_collection_ocr_empty_error_skipped_and_missing(self):
        cases = [({"ocr": {"status": "success", "text": ""}}, "empty"),
                 ({"ocr": {"status": "error", "error_code": "failed"}, "ocr_text": "stale"}, "error"),
                 ({"ocr": {"status": "skipped"}, "ocr_text": "stale"}, "pending"),
                 ({"ocr": {"text": "unproven"}}, "pending"),
                 ({"ocr": ["bad"]}, "error"), ({}, "pending"),
                 ({"ocr_text": "legacy"}, "ready"), ({"ocr_text": ""}, "empty")]
        for mid, (evidence, expected) in enumerate(cases, 1):
            with self.subTest(evidence=evidence):
                row = self.message(mid, record={"media_types": ["photo"], **evidence})
                self.assertEqual(self.parts(row)["image"]["status"], expected)

    def test_video_semantics_only_no_transcript_or_local_ocr(self):
        row = self.message(record={"media_types": ["video"]})
        self.analysis("video", source={"status": "success", "frames": [
            {"timestamp": 0, "description": "A street.", "ocr_text": "PRIVATE OCR"},
            {"timestamp": 2.5, "description": "A car stops."}]})
        part = self.parts(row)["video"]
        self.assertEqual(part["content"], "[0s] A street.\n[2.5s] A car stops.")
        self.assertNotIn("PRIVATE", json.dumps(part))

    def test_video_pending_for_skipped_or_missing_vision_despite_asr(self):
        for mid, source in enumerate(({}, {"status": "skipped"}), 1):
            row = self.message(mid, record={"media_types": ["video"]})
            self.analysis("video", mid, source=source, status="partial")
            part = self.parts(row)["video"]
            self.assertEqual((part["content"], part["status"]), ("", "pending"))

    def test_video_vision_error_is_explicit_and_no_partial_frame_fallback(self):
        row = self.message(record={"media_types": ["video"]})
        self.analysis("video", status="error", error="vision_failed", source={
            "status": "error", "frames": [{"timestamp": 0, "description": "uncompleted"}]})
        part = self.parts(row)["video"]
        self.assertEqual((part["status"], part["content"], part["error_code"]), ("error", "", "vision_failed"))

    def test_latest_analysis_failure_wins_over_earlier_success(self):
        row = self.message()
        for kind in ("image", "video"):
            old = self.analysis(kind)
            self.classify(kind, old)
            newest = self.analysis(kind, status="error", error="latest_failure", source={"status": "error"})
            part = self.parts(row)[kind]
            self.assertEqual(part["analysis_id"], newest)
            self.assertEqual(part["analysis_status"], "error")
            self.assertEqual(part["status"], "error")
            self.assertEqual(part["content"], "")
            self.assertIsNone(part["label"])

    def test_classification_is_latest_exact_analysis_never_caption(self):
        row = self.message()
        old = self.analysis("image")
        self.classify("image", old, label="old-analysis-label")
        new = self.analysis("image")
        parts = self.parts(row)
        self.assertIsNone(parts["image"]["label"])
        self.assertIsNone(parts["video"]["classification_status"])
        self.assertFalse(parts["image"]["classification_stale"])
        self.classify("image", new, label="first-label")
        self.classify("image", new, status="error", model="new-judge")
        part = self.parts(row)["image"]
        self.assertIsNone(part["label"])
        self.assertEqual(part["classification_status"], "error")
        self.assertEqual(part["classification_model"], "new-judge")
        self.assertEqual(parts["text"]["label"], "caption-label")
        self.assertTrue(parts["text"]["classification_stale"])

    def test_absent_media_schemas_stay_pending_and_no_migration(self):
        conn = sqlite3.connect(":memory:")
        self.addCleanup(conn.close)
        conn.execute("CREATE TABLE messages(id INTEGER PRIMARY KEY,text TEXT,record_json TEXT)")
        conn.execute("INSERT INTO messages VALUES(1,'',?)", (json.dumps({"media_types": ["photo", "video"]}),))
        conn.execute("PRAGMA query_only=ON")
        rows = [{"id": 1, "text": ""}]
        attach_message_parts(conn, rows)
        self.assertEqual([part["kind"] for part in rows[0]["parts"]], ["image", "video"])
        self.assertTrue(all(part["status"] == "pending" for part in rows[0]["parts"]))
        self.assertEqual(conn.execute("SELECT count(*) FROM sqlite_master WHERE type='table'").fetchone()[0], 1)

    def test_absent_classification_tables_keep_analysis_results(self):
        row = self.message()
        self.analysis("image")
        self.analysis("video")
        self.conn.executescript("DROP TABLE image_classifications; DROP TABLE video_classifications;")
        parts = self.parts(row)
        self.assertEqual(parts["image"]["status"], "ready")
        self.assertIsNone(parts["image"]["classification_status"])
        self.assertEqual(parts["video"]["status"], "ready")

    def test_malformed_records_do_not_infer_kinds_from_caption_or_flags(self):
        for mid, raw in enumerate(("{", "null", "[]", '"photo"',
                                   '{"media_types":{"photo":true}}',
                                   '{"caption":"photo video","media_types":[{},1,null]}'), 1):
            row = self.message(mid, text='caption says "photo" and "video"', record={})
            row.update(has_photo=True, has_video=True)
            self.conn.execute("UPDATE messages SET record_json=? WHERE id=?", (raw, mid))
            parts = self.parts(row)
            self.assertEqual(list(parts), ["text"])
            self.assertFalse(row["has_photo"] or row["has_video"])

    def test_exact_media_types_tolerate_malformed_values(self):
        self.assertEqual(message_kinds({"media_types": ["video", "PHOTO", "image", None, {}, "photo"]}),
                          ["image", "video"])
        self.assertEqual(message_kinds({"media_types": "photo"}), ["image"])
        for record in (None, [], "photo", {"media_types": 7}, {"media_types": True},
                       {"media_types": ["photograph", "video/mp4", "not-video"]}):
            self.assertEqual(message_kinds(record), [])

    def test_malformed_analysis_json_is_explicit_and_never_legacy_fallback(self):
        row = self.message(record={"media_types": ["image", "video"], "ocr_text": "stale"})
        self.analysis("image")
        self.analysis("video")
        for kind, column in (("image", "ocr_json"), ("video", "vision_json")):
            for raw in ("{", "null", "[]", "42"):
                with self.subTest(kind=kind, raw=raw):
                    self.conn.execute(f"UPDATE {kind}_analyses SET {column}=?", (raw,))
                    part = self.parts(row)[kind]
                    self.assertEqual((part["content"], part["status"]), ("", "error"))
                    self.assertIsNotNone(part["error_code"])

    def test_malformed_semantic_frames_do_not_substitute_ocr(self):
        row = self.message(record={"media_types": ["video"]})
        self.analysis("video", source={"status": "success", "frames": [None,
            {"timestamp": 0, "ocr_text": "not description"},
            {"timestamp": "bad", "description": "bad timestamp"},
            {"timestamp": 10 ** 500, "description": "overflow timestamp"},
            {"timestamp": float("nan"), "description": "nonfinite timestamp"},
            {"timestamp": True, "description": "boolean timestamp"},
            {"timestamp": 1, "description": "A valid frame."}]})
        part = self.parts(row)["video"]
        self.assertEqual(part["content"], "[1s] A valid frame.")
        self.assertEqual((part["status"], part["error_code"]), ("partial", "invalid_vision_frames"))

    def test_text_placeholder_only_without_media(self):
        empty = self.message(1, text="", record={})
        self.assertEqual(self.parts(empty)["text"]["status"], "empty")
        media = self.message(2, text=" \n ", record={"media_types": ["photo"]})
        self.assertEqual(list(self.parts(media)), ["image"])

    def test_all_content_is_bounded_with_explicit_truncation(self):
        row = self.message(text="c" * 16001)
        self.analysis("image", source={"status": "success", "text": "o" * 16001})
        self.analysis("video", source={"status": "success", "frames": [
            {"timestamp": 0, "description": "v" * 16001}]})
        for part in self.parts(row).values():
            self.assertEqual(len(part["content"]), 16000)
            self.assertTrue(part["content_truncated"])
        # Existing dashboard SQL truncates captions before this projection runs.
        row["text"] = row["text"][:16000]
        self.assertTrue(self.parts(row)["text"]["content_truncated"])

    def test_successful_ocr_retained_but_latest_analysis_error_not_hidden(self):
        row = self.message(record={"media_types": ["photo"]})
        self.analysis("image", status="error", error="optional_vision_failed")
        part = self.parts(row)["image"]
        self.assertEqual((part["status"], part["analysis_status"], part["content"]),
                          ("partial", "error", "OCR only"))
        self.assertEqual(part["error_code"], "optional_vision_failed")

    def test_query_count_is_constant_read_only_and_no_row_factory_requirement(self):
        rows = []
        for mid in range(1, 101):
            rows.append(self.message(mid))
            for kind in ("image", "video"):
                self.classify(kind, self.analysis(kind, mid))
        counts = []
        self.conn.execute("PRAGMA query_only=ON")
        for selected in (rows[:1], rows):
            queries = []
            self.conn.set_trace_callback(queries.append)
            attach_message_parts(self.conn, selected)
            self.conn.set_trace_callback(None)
            counts.append(len(queries))
            self.assertTrue(all(query.lstrip().upper().startswith("SELECT") for query in queries))
        self.assertEqual(counts, [6, 6])
        self.conn.row_factory = sqlite3.Row
        self.assertEqual(self.parts(rows[0])["image"]["status"], "ready")
        empty = []
        self.assertIs(attach_message_parts(self.conn, empty), empty)


if __name__ == "__main__":
    unittest.main()
