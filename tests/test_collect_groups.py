"""Thu thập thêm từ group thảo luận gắn với kênh (--include-linked-groups)."""
from __future__ import annotations

import importlib.util
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

HAS_TELETHON = importlib.util.find_spec("telethon") is not None

from telegram_demo.cli import demo_telegram_api as api
from telegram_demo.storage import Database, reset_storage

if HAS_TELETHON:
    from telethon.tl.types import Channel, PeerChannel, PeerChat, User


def make_channel(username="chan", channel_id=100):
    return Channel(id=channel_id, title="Kênh", username=username, photo=None, date=None,
                   broadcast=True, megagroup=False)


def make_group(username="grp", group_id=55):
    return Channel(id=group_id, title="Group thảo luận", username=username, photo=None, date=None,
                   broadcast=False, megagroup=True)


@unittest.skipUnless(HAS_TELETHON, "cần telethon")
class LinkedGroupTests(unittest.IsolatedAsyncioTestCase):

    async def test_linked_group_entity_resolves_peer(self):
        group = make_group()
        seen = []

        class FakeClient:
            async def __call__(self, request):
                self.request = request
                return SimpleNamespace(full_chat=SimpleNamespace(linked_chat_id=group.id))

            async def get_entity(self, peer):
                seen.append(peer)
                return group

        result = await api.linked_group_entity(FakeClient(), make_channel())
        self.assertIs(result, group)
        self.assertIsInstance(seen[0], PeerChannel)
        self.assertEqual(seen[0].channel_id, group.id)

    async def test_linked_group_entity_none_without_link(self):
        class FakeClient:
            async def __call__(self, request):
                return SimpleNamespace(full_chat=SimpleNamespace(linked_chat_id=None))

            async def get_entity(self, peer):  # pragma: no cover - không được gọi
                raise AssertionError("không nên mở group khi kênh không có link")

        self.assertIsNone(await api.linked_group_entity(FakeClient(), make_channel()))

    async def test_linked_group_entity_ignores_non_channel(self):
        self.assertIsNone(await api.linked_group_entity(SimpleNamespace(), SimpleNamespace(id=1)))

    async def test_fetch_linked_group_tags_records(self):
        group = make_group(username="discuss", group_id=77)
        original_group, original_fetch = api.linked_group_entity, api.fetch_history
        api.linked_group_entity = lambda client, entity: _async(group)

        async def fake_fetch(client, target, limit, **kwargs):
            self.assertEqual(target, group)
            return [{"message_id": 5, "url": "x", "channel": "cũ"}]

        api.fetch_history = fake_fetch

        class FakeClient:
            async def get_entity(self, target):
                return make_channel()

        try:
            records = await api.fetch_linked_group(FakeClient(), "@chan", 3, "@chan")
        finally:
            api.linked_group_entity, api.fetch_history = original_group, original_fetch
        self.assertEqual(records[0]["channel"], "discuss")
        self.assertEqual(records[0]["linked_group_of"], "@chan")
        self.assertEqual(records[0]["url"], "https://t.me/discuss/5")

    async def test_numeric_target_is_passed_to_telethon_as_integer(self):
        seen = []

        class FakeClient:
            async def get_entity(self, target):
                seen.append(target)
                return make_channel()

            def iter_messages(self, entity, limit=None):
                async def gen():
                    yield SimpleNamespace(id=1, action=None)
                return gen()

        original_record = api.to_record
        api.to_record = lambda msg, entity: {"message_id": msg.id, "posted_at": "2026-01-01"}
        try:
            records = await api.fetch_history(FakeClient(), "-1001234567890", 1, progress=lambda *_: None)
        finally:
            api.to_record = original_record
        self.assertEqual(seen, [-1001234567890])
        self.assertEqual(len(records), 1)


    async def test_discover_linked_groups_builds_source_rows(self):
        group = make_group(username="discuss", group_id=77)
        original = api.linked_group_entity
        api.linked_group_entity = lambda client, entity: _async(group if entity.username != "nochan" else None)

        class FakeClient:
            async def get_entity(self, target):
                return make_channel(username="nochan" if target == "nochan" else "chan")

        try:
            rows = await api.discover_linked_groups(FakeClient(), ["chan", "chan", "nochan"])
        finally:
            api.linked_group_entity = original
        self.assertEqual(len(rows), 1, "dedupes by username and skips channels without a group")
        row = rows[0]
        self.assertEqual(row["username"], "discuss")
        self.assertEqual(row["kind"], "group")
        self.assertEqual(row["linked_group_of"], "chan")
        self.assertEqual(row["keywords"], ["group của chan"])

    async def test_discover_linked_groups_accepts_numeric_target(self):
        seen = []

        class FakeClient:
            async def get_entity(self, target):
                seen.append(target)
                return make_channel(username="chan")

        original_linked, original_rows = api.linked_group_entity, api.discover_linked_groups
        api.linked_group_entity = lambda client, entity: _async(make_group())
        api.discover_linked_groups = original_rows
        try:
            await api.discover_linked_groups(FakeClient(), ["-1001234567890"])
        finally:
            api.linked_group_entity = original_linked
        self.assertEqual(seen, [-1001234567890])


class FakeChannel(SimpleNamespace):
    def __init__(self, channel_id, username=None, title=None, broadcast=True, participants_count=None):
        super().__init__(id=channel_id, username=username, title=title, broadcast=broadcast,
                         participants_count=participants_count)


class FakeRecommendationsRequest:
    def __init__(self, *, channel):
        self.channel = channel


class SimilarChannelTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        functions = SimpleNamespace(channels=SimpleNamespace(
            GetChannelRecommendationsRequest=FakeRecommendationsRequest))
        for name, value in (("Channel", FakeChannel), ("functions", functions)):
            patcher = patch.object(api, name, value, create=True)
            patcher.start()
            self.addCleanup(patcher.stop)

    async def test_recommend_channels_builds_rows_and_skips_self_and_non_channels(self):
        requests = []

        class FakeClient:
            async def get_entity(self, target):
                if target == "user":
                    return SimpleNamespace(id=2)
                return FakeChannel(1, broadcast=target != "group")

            async def __call__(self, request):
                requests.append(request)
                return SimpleNamespace(chats=[
                    FakeChannel(1), SimpleNamespace(id=3),
                    FakeChannel(4, "other", "Kênh khác", participants_count=123),
                    FakeChannel(5, "discussion", broadcast=False),
                    FakeChannel(6, title="Kênh riêng", participants_count=0),
                ])

        with redirect_stdout(io.StringIO()) as output:
            rows = await api.recommend_channels(FakeClient(), ["@chan", "user", "group"])
        self.assertEqual(len(requests), 1)
        self.assertIsInstance(requests[0], FakeRecommendationsRequest)
        self.assertEqual(rows, [
            {"username": "other", "name": "Kênh khác", "kind": "channel", "telegram_id": 4,
             "peer_type": "channel", "subscribers": 123, "similar_to": ["chan"], "keywords": ["tương tự chan"]},
            {"username": "discussion", "name": "discussion", "kind": "group", "telegram_id": 5,
             "peer_type": "channel", "subscribers": None, "similar_to": ["chan"], "keywords": ["tương tự chan"]},
            {"username": "", "name": "Kênh riêng", "kind": "channel", "telegram_id": 6,
             "peer_type": "channel", "subscribers": None, "similar_to": ["chan"], "keywords": ["tương tự chan"]},
        ])
        for target in ("user", "group"):
            self.assertIn(f"    - {target}: không phải kênh, bỏ qua", output.getvalue())

    async def test_recommend_channels_merges_duplicates_across_targets(self):
        class FakeClient:
            async def get_entity(self, target):
                return FakeChannel(1 if target == "@one" else 2)

            async def __call__(self, request):
                username = "Other" if request.channel.id == 1 else "other"
                return SimpleNamespace(chats=[FakeChannel(10, username), FakeChannel(11), FakeChannel(11)])

        rows = await api.recommend_channels(FakeClient(), ["@one", "two", "@one"])
        self.assertEqual(len(rows), 2)
        self.assertEqual([row["telegram_id"] for row in rows], [10, 11])
        self.assertEqual(rows[0]["username"], "Other")
        for row in rows:
            self.assertEqual(row["similar_to"], ["one", "two"])
            self.assertEqual(row["keywords"], ["tương tự one", "tương tự two"])

    async def test_recommend_channels_survives_errors_and_resolves_numeric_target(self):
        seen = []

        class FakeClient:
            async def get_entity(self, target):
                seen.append(target)
                if target == "missing":
                    raise ValueError("not found")
                return FakeChannel(1 if target == "broken" else 2)

            async def __call__(self, request):
                if request.channel.id == 1:
                    raise RuntimeError("unavailable")
                return SimpleNamespace(chats=[FakeChannel(10)])

        with redirect_stdout(io.StringIO()) as output:
            rows = await api.recommend_channels(FakeClient(), ["missing", "broken", "-1001234567890"])
        self.assertEqual(seen, ["missing", "broken", -1001234567890])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["similar_to"], ["-1001234567890"])
        for target, error in (("missing", "ValueError"), ("broken", "RuntimeError")):
            self.assertIn(f"    ! {target}: không lấy được kênh tương tự ({error})", output.getvalue())
        self.assertEqual(await api.recommend_channels(FakeClient(), []), [])

    async def test_discovery_modes_only_write_sources_and_always_disconnect(self):
        for mode, helper, source in (("linked_groups", "discover_linked_groups", "linked-groups"),
                                     ("similar_channels", "recommend_channels", "similar-channels")):
            for targets in (["@chan"], None):
                for fails in (False, True):
                    with self.subTest(mode=mode, targets=targets, fails=fails):
                        client = SimpleNamespace(disconnect=AsyncMock())
                        args = SimpleNamespace(watch=None, non_interactive=True, session="test", channel=targets,
                                               out="out.json", linked_groups_only=mode == "linked_groups",
                                               similar_channels_only=mode == "similar_channels")
                        rows = [{"username": "other"}] if targets else []
                        discover = AsyncMock(side_effect=RuntimeError("failed") if fails else None,
                                             return_value=rows)
                        with patch.object(api, "_missing", return_value=None), \
                                patch.object(api, "load_credentials", return_value=(123, "hash")), \
                                patch.object(api, "bot_mode", return_value=False), \
                                patch.object(api, "open_client", AsyncMock(return_value=(client, None))), \
                                patch.object(api, helper, discover), \
                                patch.object(api, "write_json") as write, redirect_stdout(io.StringIO()) as output:
                            if fails:
                                with self.assertRaises(RuntimeError):
                                    await api.run_async(args)
                                write.assert_not_called()
                            else:
                                self.assertEqual(await api.run_async(args), 0)
                                write.assert_called_once_with("out.json", [], "telethon", noun="nguồn",
                                                              extra={"usernames": rows, "source": source})
                                if mode == "similar_channels":
                                    self.assertIn(f"[i] Telegram gợi ý {len(rows)} kênh tương tự từ "
                                                  f"{len(targets or [])} kênh.", output.getvalue())
                        discover.assert_awaited_once_with(client, targets or [])
                        client.disconnect.assert_awaited_once_with()

    def test_discovery_flags_are_mutually_exclusive(self):
        with patch.object(sys, "argv", ["api", "--linked-groups-only", "--similar-channels-only"]), \
                redirect_stderr(io.StringIO()) as output, patch.object(api, "configure_storage") as storage:
            with self.assertRaises(SystemExit) as error:
                api._main()
        self.assertEqual(error.exception.code, 2)
        self.assertIn("--similar-channels-only", output.getvalue())
        self.assertIn("--linked-groups-only", output.getvalue())
        storage.assert_not_called()


@unittest.skipUnless(HAS_TELETHON, "cần telethon")
class AuthorMessagesTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.addCleanup(reset_storage)
        self.dbpath = Path(temp.name) / "author.sqlite3"
        self.out = Path(temp.name) / "author.json"
        self.person = User(id=42, first_name="An", last_name="Nguyễn", username="alice")
        self.args = SimpleNamespace(db=str(self.dbpath), author_user="@alice", author_limit=2)
        with Database(self.dbpath) as db:
            db.save_payload({"backend": "telethon", "posts": [
                {"channel": "group", "chat_id": 55, "peer_type": "chat", "entity_kind": "group",
                 "message_id": 99, "text": "đã thu thập"},
                {"channel": "channel", "chat_id": 66, "peer_type": "channel", "entity_kind": "channel",
                 "message_id": 99, "text": "kênh không quét"},
            ]})

    async def test_fetch_history_passes_author_to_telegram(self):
        client = SimpleNamespace(get_entity=AsyncMock(return_value=make_group()), iter_messages=MockMessages())
        await api.fetch_history(client, "group", 2, from_user=42)
        self.assertEqual(client.iter_messages.kwargs, {"limit": 2, "from_user": 42})

    async def test_collect_uses_collected_groups_and_clamps_limit(self):
        self.args.author_user, self.args.author_limit = "42", 1000
        with Database(self.dbpath) as db:
            db.conn.execute("UPDATE entities SET username=NULL WHERE kind='group'")
            db.conn.commit()
        client = SimpleNamespace(get_entity=AsyncMock(side_effect=[self.person, make_group()]))
        with patch.object(api, "fetch_history", AsyncMock(return_value=[{"author": "An Nguyễn"}])) as fetch:
            records = await api.collect_author_messages(client, self.args)
        self.assertEqual(client.get_entity.await_args_list[0].args, (42,))
        self.assertIsInstance(client.get_entity.await_args_list[1].args[0], PeerChat)
        self.assertEqual(fetch.await_args.args[2], 500)
        self.assertEqual(fetch.await_args.kwargs, {"from_user": 42})
        self.assertEqual(self.args.author_group_count, 1)
        self.assertIn("An Nguyễn", records[0]["author"])
        self.assertIn("@alice", records[0]["author"])
        self.assertIn("42", records[0]["author"])

    async def test_basic_chat_fallback_filters_sender_and_caps_results(self):
        client = SimpleNamespace(get_entity=AsyncMock(side_effect=[self.person, make_group()]),
                                 iter_messages=MockMessages(7, 42, 42, 42))
        with patch.object(api, "fetch_history", AsyncMock(side_effect=ValueError("SEARCH_FORBIDDEN"))), \
                patch.object(api, "to_record", side_effect=lambda msg, entity: {"message_id": msg.id}):
            records = await api.collect_author_messages(client, self.args)
        self.assertEqual(client.iter_messages.kwargs, {"limit": 8})
        self.assertEqual([record["message_id"] for record in records], [2, 3])

    async def test_extra_sources_scan_channels_and_groups_once_and_skip_resolve_errors(self):
        with Database(self.dbpath) as db:
            db.save_payload({"backend": "telethon", "posts": [{"channel": "saved", "chat_id": 77,
                "peer_type": "channel", "entity_kind": "group", "message_id": 1, "text": "saved"}]})
        channel, group, saved = make_channel("broadcast", 66), make_group("extra", 88), make_group("saved", 77)
        self.args.author_source = [" @broadcast, @extra\nmissing ", "@alias, @saved_alias, @extra, -1000000000066"]

        async def resolve(target):
            if target == "missing":
                raise ValueError("unavailable")
            return {"alice": self.person, "group": make_group(), "saved": saved, "broadcast": channel,
                    "extra": group, "alias": group, "saved_alias": saved, -1000000000066: channel}[target]

        client = SimpleNamespace(get_entity=AsyncMock(side_effect=resolve))
        async def history(client, entity, limit, **kwargs):
            return [] if entity.broadcast else [{"message_id": entity.id}]

        with patch.object(api, "fetch_history", AsyncMock(side_effect=history)) as fetch, \
                redirect_stdout(io.StringIO()) as output:
            records = await api.collect_author_messages(client, self.args)
        self.assertEqual([call.args[1].id for call in fetch.await_args_list], [55, 77, 66, 88])
        self.assertTrue(all(call.kwargs == {"from_user": 42} for call in fetch.await_args_list))
        self.assertEqual(len(records), 3)
        self.assertEqual(self.args.author_group_count, 4)
        self.assertIn("[!] không truy cập được nguồn @missing (ValueError: unavailable)", output.getvalue())
        self.assertEqual(sum(call.args == ("extra",) for call in client.get_entity.await_args_list), 1)

    async def test_extra_sources_work_without_collected_groups(self):
        with Database(self.dbpath) as db:
            db.conn.execute("DELETE FROM messages")
            db.conn.commit()
        self.args.author_source = " @public, @public "
        group = make_group("public", 88)
        client = SimpleNamespace(get_entity=AsyncMock(side_effect=[self.person, group]))
        with patch.object(api, "fetch_history", AsyncMock(return_value=[{"message_id": 1}])) as fetch:
            records = await api.collect_author_messages(client, self.args)
        self.assertEqual(len(records), 1)
        self.assertEqual(self.args.author_group_count, 1)
        fetch.assert_awaited_once_with(client, group, 2, from_user=42)

    async def test_extra_sources_require_valid_author_and_limit_twenty_sources(self):
        self.args.author_source = ["public"]
        client = SimpleNamespace(get_entity=AsyncMock(return_value=make_channel()))
        with self.assertRaises(ValueError):
            await api.collect_author_messages(client, self.args)
        client.get_entity.assert_awaited_once_with("alice")
        client.get_entity.reset_mock()
        self.args.author_user = ""
        with self.assertRaises(ValueError):
            await api.collect_author_messages(client, self.args)
        client.get_entity.assert_not_awaited()
        self.args.author_user = "alice"
        self.args.author_source = [",".join(f"source{i}" for i in range(21))]
        with self.assertRaisesRegex(ValueError, "tối đa 20"):
            await api.collect_author_messages(client, self.args)
        client.get_entity.assert_not_awaited()

    def test_cli_accepts_repeated_author_sources(self):
        run = AsyncMock(return_value=0)
        with patch.object(sys, "argv", ["api", "--author-messages-only", "--author-user", "alice",
                "--author-source", "@a, b", "--author-source", "c"]), \
                patch.object(api, "configure_storage"), patch.object(api, "run_async", run):
            self.assertEqual(api._main(), 0)
        self.assertEqual(run.await_args.args[0].author_source, ["@a, b", "c"])

    async def test_group_failure_does_not_abort_later_groups(self):
        with Database(self.dbpath) as db:
            db.save_payload({"backend": "telethon", "posts": [{"channel": "later", "chat_id": 77,
                "peer_type": "channel", "entity_kind": "group", "message_id": 1, "text": "saved"}]})
        client = SimpleNamespace(get_entity=AsyncMock(side_effect=[self.person, ValueError("unavailable"), make_group()]))
        with patch.object(api, "fetch_history", AsyncMock(return_value=[{"message_id": 2}])), \
                redirect_stdout(io.StringIO()) as output:
            records = await api.collect_author_messages(client, self.args)
        self.assertEqual(len(records), 1)
        self.assertIn("bỏ qua", output.getvalue())
        self.assertIn("(2/2)", output.getvalue())

    def test_cli_saves_scored_records_and_empty_results_via_shared_tail(self):
        for empty in (False, True):
            with self.subTest(empty=empty):
                if empty:
                    with Database(self.dbpath) as db:
                        db.conn.execute("DELETE FROM messages")
                        db.conn.commit()
                client = SimpleNamespace(get_entity=AsyncMock(side_effect=[self.person, make_group()]),
                                         get_me=AsyncMock(), disconnect=AsyncMock())
                record = {"channel": "group", "chat_id": 55, "peer_type": "chat", "entity_kind": "group",
                          "message_id": "1", "text": "Tin công khai", "posted_at": "2026-01-01"}
                with patch.object(sys, "argv", ["api", "--author-messages-only", "--author-user", "alice",
                        "--db", str(self.dbpath), "--out", str(self.out), "--no-photo", "--no-report"]), \
                        patch.object(api, "load_credentials", return_value=(123, "hash")), \
                        patch.object(api, "bot_mode", return_value=False), \
                        patch.object(api, "open_client", AsyncMock(return_value=(client, None))), \
                        patch.object(api, "fetch_history", AsyncMock(return_value=[record, dict(record)])), \
                        redirect_stdout(io.StringIO()):
                    self.assertEqual(api._main(), 0)
                payload = json.loads(self.out.read_text())
                self.assertEqual(payload["source"], "author-messages")
                self.assertEqual(payload["author"], "@alice")
                self.assertEqual(len(payload["posts"]), 0 if empty else 1)
                if not empty:
                    with Database(self.dbpath) as db:
                        self.assertEqual(db.conn.execute("SELECT COUNT(*) FROM analyses").fetchone()[0], 1)
                        saved = json.loads(db.conn.execute("SELECT record_json FROM messages WHERE message_id='1'").fetchone()[0])
                    self.assertIn("analysis", saved)
                client.get_me.assert_not_awaited()
                client.disconnect.assert_awaited_once()

    def test_missing_author_or_channel_returns_2_and_disconnects(self):
        for author in ("", "channel"):
            client = SimpleNamespace(get_entity=AsyncMock(return_value=make_channel()), disconnect=AsyncMock())
            with patch.object(sys, "argv", ["api", "--author-messages-only", "--author-user", author,
                    "--db", str(self.dbpath)]), patch.object(api, "configure_storage"), \
                    patch.object(api, "load_credentials", return_value=(123, "hash")), \
                    patch.object(api, "bot_mode", return_value=False), \
                    patch.object(api, "open_client", AsyncMock(return_value=(client, None))), \
                    patch.object(api, "write_json") as write, redirect_stderr(io.StringIO()) as output:
                self.assertEqual(api._main(), 2)
            self.assertIn("--author-user" if not author else "thu thập bình thường", output.getvalue())
            write.assert_not_called()
            client.disconnect.assert_awaited_once()


class MockMessages:
    def __init__(self, *senders):
        self.senders = senders

    def __call__(self, entity, **kwargs):
        self.kwargs = kwargs

        async def messages():
            for index, sender in enumerate(self.senders, 1):
                yield SimpleNamespace(id=index, sender_id=sender, action=None)
        return messages()


class SourceProfileTests(unittest.IsolatedAsyncioTestCase):
    async def collect(self, skip=False, failure=False, history_failure=False):
        client = SimpleNamespace(disconnect=AsyncMock(), get_me=AsyncMock(return_value=SimpleNamespace()))
        args = SimpleNamespace(watch=None, non_interactive=True, session='test', channel=['@chan'],
                               out='out.json', user=None, limit=1, media_dir=None, login=False,
                               login_bot=False, search=None, keyword=None, no_report=True,
                               no_source_profile=skip)
        lookup = AsyncMock(return_value=({'username': 'chan', 'about': '@sharedadmin'}, []),
                           side_effect=RuntimeError('unavailable') if failure else None)
        records = [{'channel': 'chan', 'message_id': '1', 'text': 'Tin mới', 'posted_at': '2026-12-01'}]
        history = AsyncMock(return_value=records, side_effect=RuntimeError('no history') if history_failure else None)
        with patch.object(api, '_missing', return_value=None), \
                patch.object(api, 'load_credentials', return_value=(123, 'hash')), \
                patch.object(api, 'bot_mode', return_value=False), \
                patch.object(api, 'open_client', AsyncMock(return_value=(client, None))), \
                patch.object(api, 'fetch_history', history), patch.object(api, 'lookup_entity', lookup), \
                patch.object(api, 'write_json', side_effect=lambda path, rows, *a, **kw: rows) as write, \
                patch.object(api, 'print_history'), patch.object(api, 'print_profile') as print_profile, \
                redirect_stdout(io.StringIO()) as output:
            status = await api.run_async(args)
        client.disconnect.assert_awaited_once_with()
        print_profile.assert_not_called()
        return status, lookup, write, output.getvalue()

    async def test_source_profile_saved_without_printing_full_profile(self):
        status, lookup, write, _ = await self.collect()
        self.assertEqual(status, 0)
        lookup.assert_awaited_once()
        self.assertEqual(lookup.await_args.args[1:], ('@chan', 0))
        self.assertEqual(lookup.await_args.kwargs, {'photo_dir': '', 'save_photo': False})
        self.assertTrue(write.call_args.kwargs['extra']['profiles'][0]['source_profile'])

    async def test_no_source_profile_skips_lookup(self):
        status, lookup, write, _ = await self.collect(skip=True)
        self.assertEqual(status, 0)
        lookup.assert_not_awaited()
        self.assertIsNone(write.call_args.kwargs['extra'])

    async def test_lookup_failure_does_not_abort_collection(self):
        status, lookup, write, output = await self.collect(failure=True)
        self.assertEqual(status, 0)
        lookup.assert_awaited_once()
        self.assertEqual(len(write.call_args.args[1]), 1)
        self.assertIn('không lấy được mô tả nguồn', output)

    async def test_failed_history_does_not_fetch_profile(self):
        status, lookup, write, _ = await self.collect(history_failure=True)
        self.assertEqual(status, 1)
        lookup.assert_not_awaited()
        write.assert_not_called()


class SourceProfileFlagTests(unittest.TestCase):
    def test_api_cli_accepts_no_source_profile(self):
        run = AsyncMock(return_value=0)
        with patch.object(sys, 'argv', ['api', '--channel', 'chan', '--no-source-profile']), \
                patch.object(api, 'configure_storage'), patch.object(api, 'run_async', run):
            self.assertEqual(api._main(), 0)
        self.assertTrue(run.await_args.args[0].no_source_profile)


def _async(value):
    async def run():
        return value
    return run()


if __name__ == "__main__":
    unittest.main()
