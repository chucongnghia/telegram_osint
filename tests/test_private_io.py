"""Private JSON permissions, byte compatibility, and atomic failure handling."""
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from telegram_demo import analyzer, dashboard_service, private_io
from telegram_demo.private_io import write_private_json


class PrivateJSONTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.path = self.root / "collected.json"
        self.payload = {"text": "Tin nhắn tiếng Việt: Đầu tư", "username": "người_dùng"}

    def assert_private(self, path):
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

    def test_new_file_is_private_and_creates_parents(self):
        path = self.root / "nested" / "directory" / "collected.json"
        write_private_json(str(path), self.payload)
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), self.payload)
        self.assert_private(path)

    def test_existing_public_file_becomes_private(self):
        self.path.write_text("old", encoding="utf-8")
        self.path.chmod(0o644)
        write_private_json(self.path, self.payload)
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8")), self.payload)
        self.assert_private(self.path)

    def test_vietnamese_output_matches_json_dumps_without_trailing_newline(self):
        write_private_json(self.path, self.payload)
        expected = json.dumps(self.payload, ensure_ascii=False, indent=2)
        self.assertEqual(self.path.read_bytes(), expected.encode("utf-8"))

    def test_compact_output_matches_secret_store_format(self):
        write_private_json(self.path, self.payload, indent=None)
        expected = json.dumps(self.payload, ensure_ascii=False)
        self.assertEqual(self.path.read_bytes(), expected.encode("utf-8"))

    def test_serialization_failure_preserves_original_and_cleans_temporary(self):
        original = b'{"original": true}'
        self.path.write_bytes(original)
        with self.assertRaises(TypeError):
            write_private_json(self.path, {"text": "ghi một phần", "invalid": object()})
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(list(self.root.iterdir()), [self.path])

    def test_io_failures_preserve_original_and_clean_temporary(self):
        original = b'{"original": true}'
        self.path.write_bytes(original)
        for operation in ("fsync", "replace"):
            with self.subTest(operation=operation):
                with patch.object(private_io.os, operation, side_effect=OSError("write failed")):
                    with self.assertRaises(OSError):
                        write_private_json(self.path, self.payload)
                self.assertEqual(self.path.read_bytes(), original)
                self.assertEqual(list(self.root.iterdir()), [self.path])

    @unittest.skipUnless(os.name == "posix", "POSIX symlink semantics")
    def test_target_symlink_is_replaced_without_writing_its_referent(self):
        referent = self.root / "elsewhere.json"
        referent.write_bytes(b"do not change")
        self.path.symlink_to(referent)
        write_private_json(self.path, self.payload)
        self.assertFalse(self.path.is_symlink())
        self.assertEqual(referent.read_bytes(), b"do not change")
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8")), self.payload)
        self.assert_private(self.path)

    def test_fixed_temporary_name_is_not_reused(self):
        stale = self.path.with_name(self.path.name + ".tmp")
        stale.write_bytes(b"stale public temp")
        stale.chmod(0o644)
        write_private_json(self.path, self.payload)
        self.assertEqual(stale.read_bytes(), b"stale public temp")
        self.assert_private(self.path)
        self.assertEqual(set(self.root.iterdir()), {self.path, stale})

    def test_analyzer_public_writer_is_private(self):
        with patch.object(analyzer, "persist_payload"), redirect_stdout(io.StringIO()):
            self.assertEqual(analyzer.write_json(str(self.path), [], "test"), [])
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8"))["posts"], [])
        self.assert_private(self.path)

    def test_dashboard_preserves_error_wrapping(self):
        with patch.object(dashboard_service, "write_private_json", side_effect=OSError("write failed")):
            with self.assertRaises(dashboard_service.DashboardError):
                dashboard_service._write_private_json(self.path, self.payload)


if __name__ == "__main__":
    unittest.main()
