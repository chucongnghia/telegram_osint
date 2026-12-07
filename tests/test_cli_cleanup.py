"""Offline regression checks for duplicate definitions and seed-file handling."""
from __future__ import annotations

import ast
import asyncio
import contextlib
from datetime import datetime, timezone
import hashlib
import html
import io
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from telegram_demo.cli import demo_telegram_api as api
from telegram_demo.cli import demo_telegram as web
from telegram_demo.cli import find_private_groups as groups
from telegram_demo.cli import database
from telegram_demo.collection_jev import CollectionJev
from telegram_demo.longterm_watch import WatchManager
from telegram_demo.storage import Database
from telegram_demo.text import clean_text
from telegram_demo.text_classifier import ClassifierStore, text_hash


class TestCollectorText(unittest.TestCase):
    RAW = "\ufeff  Xin cha\u0300o\u200b\u200c\u200d\u2060\ufeff\u00ad  Việt\tNam & Bạn\r\n\r\n  Dòng 2\rCuối  \ufeff"
    CLEAN = "Xin chào  Việt\tNam & Bạn\n\n  Dòng 2\nCuối"

    def message(self):
        return SimpleNamespace(id=100, message=self.RAW, media=None,
                               date=datetime(2026, 1, 1, tzinfo=timezone.utc))

    def entity(self):
        entity = type("Channel", (), {})()
        entity.id, entity.username, entity.title = 10, "fixture", "Fixture"
        return entity

    def test_to_record_preserves_case_layout_and_removes_invisibles(self):
        record = api.to_record(self.message(), self.entity())
        self.assertEqual(record["text"], self.CLEAN)
        self.assertEqual(clean_text(record["text"]), self.CLEAN)

    def test_web_text_preserves_case_spacing_and_html_line_breaks(self):
        self.assertEqual(web._text_of("<b>Xin chào</b>  Việt\tNam<br/><br>  Dòng 2"),
                         "Xin chào  Việt\tNam\n\n  Dòng 2")

    def test_private_invites_match_mixed_case_and_preserve_hash(self):
        link = "HTTPS://T.ME/JOINCHAT/AbCdEf123"
        self.assertEqual(groups.extract_invites(link), [link])

    def test_three_collectors_store_identical_text_and_reuse_jev_cache(self):
        message, entity = self.message(), self.entity()
        record = api.to_record(message, entity)
        record.pop("_msg_ref")
        page = ('<div class="tgme_widget_message" data-post="fixture/100">'
                '<div class="tgme_widget_message_text">' +
                html.escape(self.RAW).replace("\r\n", "<br/>").replace("\r", "<br/>") +
                '</div></div>')
        web_record = web.parse_messages(page, {"channel": "fixture", "channel_title": "Fixture",
                                               "subscribers": 0})[0]
        with tempfile.TemporaryDirectory() as tmp:
            database = Path(tmp) / "collection.sqlite3"
            with Database(database) as db:
                run_id = db.save_payload({"backend": "telethon", "posts": [record]})
                store = ClassifierStore(db)
                jev = CollectionJev(dry_run=True)
                item = store.candidates(backend_key=jev.client.backend_key)[0]
                self.assertEqual(item["input_sha256"], hashlib.sha256(self.CLEAN.encode()).hexdigest())
                self.assertEqual(store.candidates(backend_key=jev.client.backend_key,
                                                  keyword="CHAO VIET NAM")[0]["input_sha256"],
                                 item["input_sha256"])
                store.save(item, batch_id="verbatim", provider="test", model="test",
                           backend_key=jev.client.backend_key, status="success", label="criticism")
                texts = [db.messages()[0]["text"]]
                run_id = db.save_payload({"backend": "web", "posts": [web_record]})
                texts.append(db.messages()[0]["text"])
                self.assertEqual(store.candidates(backend_key=jev.client.backend_key), [])
                self.assertEqual(jev._candidates(db, store, run_id), [])
                source = dict(db.conn.execute("SELECT * FROM entities WHERE telegram_id='10'").fetchone())
                manager = WatchManager(Path(tmp) / "watch.sqlite3")
                try:
                    # Exercise the synchronous save path without a worker/network.
                    with patch.object(manager, "_start"):
                        watch = manager.create(database, "collection", source, message.date.isoformat())
                    row = manager._row(watch["id"], "collection")
                    watch_record = manager._record(row, source, entity, message, message.date, "")
                    manager._save(row, source, [watch_record], db, row["cursor"])
                    texts.append(db.messages()[0]["text"])
                    self.assertEqual(manager.list("collection")[0]["last_text"], self.CLEAN)
                    self.assertEqual(store.candidates(backend_key=jev.client.backend_key), [])
                    watch_run = db.conn.execute("SELECT MAX(id) FROM runs").fetchone()[0]
                    self.assertEqual(jev._candidates(db, store, watch_run), [])
                finally:
                    manager.close()
                self.assertEqual(texts, [self.CLEAN] * 3)
                self.assertEqual(len({text_hash(text) for text in texts}), 1)
                self.assertEqual(db.stats()["messages"], 1)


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


class TestPrivateGroupConfirmation(unittest.TestCase):
    def test_join_requires_flag_and_confirmation(self):
        async def discover(client, args, found):
            found.add("https://t.me/+OfflineHash123", "fixture", "", None)

        for join_flag, response, expected_calls in ((False, "yes", 0), (True, "no", 0),
                                                   (True, EOFError(), 0), (True, "yes", 1)):
            with self.subTest(join_flag=join_flag, response=response):
                args = groups.build_parser().parse_args(
                    ["--discover", "--out", "unused.json"] + (["--join"] if join_flag else []))
                client = SimpleNamespace(disconnect=AsyncMock())
                prompt = Mock(side_effect=response) if isinstance(response, Exception) else Mock(return_value=response)
                with patch.object(groups, "TelegramClient", object()), \
                     patch.object(groups, "load_credentials", return_value=(123, "test-hash")), \
                     patch.object(groups, "open_client", new=AsyncMock(return_value=(client, ""))), \
                     patch.object(groups, "discover", side_effect=discover), \
                     patch.object(groups, "join_invites", new_callable=AsyncMock) as join, \
                     patch.object(groups, "write_private_json"), \
                     patch.object(groups, "persist_payload"), \
                     patch("builtins.input", prompt), \
                     contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(asyncio.run(groups.run(args)), 0)
                self.assertEqual(join.await_count, expected_calls)
                self.assertEqual(prompt.call_count, int(join_flag))
                client.disconnect.assert_awaited_once()


class TestApiDefinitions(unittest.TestCase):
    def test_api_imports_and_entry_functions_are_defined_once(self):
        tree = ast.parse(Path(api.__file__).read_text(encoding="utf-8"))
        definitions = [node.name for node in tree.body
                       if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]
        for name in ("run_bot_mode", "run_watch", "run_async"):
            with self.subTest(name=name):
                self.assertTrue(callable(getattr(api, name)))
                self.assertEqual(definitions.count(name), 1)


class TestDeleteVacuum(unittest.TestCase):
    def test_vacuum_is_only_called_for_confirmed_deletion_with_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "delete.sqlite3"
            for command in ("delete-message", "delete-source"):
                for flag, confirmed in ((False, True), (True, False), (True, True)):
                    with self.subTest(command=command, flag=flag, confirmed=confirmed):
                        with Database(path) as db:
                            db.save_payload({"posts": [{"channel": "offline", "message_id": "1", "text": "delete"}]})
                            mid = db.conn.execute("SELECT id FROM messages").fetchone()[0]
                        argv = ["--db", str(path), command]
                        argv += [str(mid)] if command == "delete-message" else ["--username", "offline"]
                        if flag:
                            argv.append("--vacuum")
                        if confirmed:
                            argv.append("--yes")
                        original = Database.vacuum
                        with patch.object(Database, "vacuum", autospec=True, side_effect=original) as vacuum, \
                                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                            self.assertEqual(database.main(argv), 0 if confirmed else 1)
                            self.assertEqual(vacuum.call_count, int(flag and confirmed))


if __name__ == "__main__":
    unittest.main()
