"""Offline regression checks for duplicate definitions and seed-file handling."""
from __future__ import annotations

import ast
import asyncio
import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from telegram_demo.cli import demo_telegram_api as api
from telegram_demo.cli import find_private_groups as groups


class TestSeedFiles(unittest.TestCase):
    def test_seed_file_option_is_repeatable(self):
        args = groups.build_parser().parse_args(
            ["--seed-file", "a.txt", "--seed-file", "b.txt"])
        self.assertEqual(args.seed_file, ["a.txt", "b.txt"])

    def test_read_seed_files_strips_comments_and_whitespace(self):
        with tempfile.TemporaryDirectory() as tmp:
            first = Path(tmp) / "a.txt"
            second = Path(tmp) / "b.txt"
            first.write_text(
                "  # comment\n\n  @first  \n\t\n @second # inline comment\n",
                encoding="utf-8")
            second.write_text(" # another comment\n https://t.me/third \n",
                              encoding="utf-8")
            self.assertEqual(groups.read_seed_files([str(first), str(second)]),
                             ["@first", "@second", "https://t.me/third"])
        self.assertEqual(groups.read_seed_files([]), [])

    def test_run_combines_channels_and_seed_targets_before_connecting(self):
        with tempfile.TemporaryDirectory() as tmp:
            seed = Path(tmp) / "channels.txt"
            seed.write_text("@first\n@second\n", encoding="utf-8")
            args = groups.build_parser().parse_args(
                ["--discover", "--channel", "@explicit", "--seed-file", str(seed)])
            client = SimpleNamespace(disconnect=AsyncMock())
            with patch.object(groups, "TelegramClient"), \
                 patch.object(groups, "load_credentials", return_value=(123, "test-hash")), \
                 patch.object(groups, "session_path", return_value="unused-session"), \
                 patch.object(groups, "open_client", new_callable=AsyncMock,
                              return_value=(client, "AUTH_NEEDED")) as open_client, \
                 contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(asyncio.run(groups.run(args)), 2)
            self.assertEqual(args.channel, ["@explicit", "@first", "@second"])
            open_client.assert_awaited_once()
            client.disconnect.assert_awaited_once()

    def test_missing_seed_file_exits_before_any_telegram_call(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = str(Path(tmp) / "missing.txt")
            valid = Path(tmp) / "valid.txt"
            valid.write_text("@first\n", encoding="utf-8")
            for paths in ([missing], [str(valid), missing]):
                with self.subTest(paths=paths):
                    argv = ["groups", "--discover"]
                    for path in paths:
                        argv.extend(["--seed-file", path])
                    stderr = io.StringIO()
                    with patch.object(sys, "argv", argv), \
                         patch.object(groups, "configure_storage"), \
                         patch.object(groups, "load_credentials") as credentials, \
                         patch.object(groups, "TelegramClient") as telegram_client, \
                         patch.object(groups, "open_client", new_callable=AsyncMock) as open_client, \
                         contextlib.redirect_stderr(stderr):
                        self.assertEqual(groups.main(), 2)
                    self.assertIn("seed file", stderr.getvalue())
                    self.assertIn(missing, stderr.getvalue())
                    credentials.assert_not_called()
                    telegram_client.assert_not_called()
                    open_client.assert_not_awaited()


class TestApiDefinitions(unittest.TestCase):
    def test_api_imports_and_entry_functions_are_defined_once(self):
        tree = ast.parse(Path(api.__file__).read_text(encoding="utf-8"))
        definitions = [node.name for node in tree.body
                       if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]
        for name in ("run_bot_mode", "run_watch", "run_async"):
            with self.subTest(name=name):
                self.assertTrue(callable(getattr(api, name)))
                self.assertEqual(definitions.count(name), 1)


if __name__ == "__main__":
    unittest.main()
