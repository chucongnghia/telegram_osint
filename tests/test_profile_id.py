"""Tra cứu hồ sơ bằng ID số (không chỉ username).

Kiểm tra lớp phân loại đầu vào của `profile` và việc ID được truyền nguyên dạng
số nguyên xuống Telethon (`get_entity` phân giải ID khác username).
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
from datetime import datetime, timezone
import importlib.util
import io
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from telegram_demo.analyzer import make_profile, print_profile  # noqa: E402
from telegram_demo.cli import username_info as ui         # noqa: E402
from telegram_demo.cli import demo_telegram_api as api     # noqa: E402
from telegram_demo.storage import Database                # noqa: E402

HAS_TELETHON = importlib.util.find_spec("telethon") is not None


class FakeClient:
    def __init__(self, entity=None, full_user=None):
        self.entity = entity
        self.full_user = full_user
        self.requests = []

    async def disconnect(self):
        return None

    async def get_entity(self, target):
        return self.entity

    async def get_me(self):
        return self.entity

    async def __call__(self, request):
        self.requests.append(request.kind)
        if request.kind == "full_user":
            return SimpleNamespace(full_user=self.full_user)
        if request.kind == "common_chats":
            return SimpleNamespace(chats=[SimpleNamespace(
                id=42, username="fixture_group", title="Fixture group", broadcast=False)])
        raise AssertionError(f"Unexpected request: {request}")


class TargetParsingTests(unittest.TestCase):
    def test_username_forms_stay_strings(self):
        for raw in ("durov", " @durov ", "t.me/durov", "BotFather"):
            self.assertIsInstance(ui.target_of(raw), str)
        self.assertEqual(ui.target_of(" @durov "), "durov")

    def test_decimal_ids_become_integers(self):
        self.assertEqual(ui.target_of("123456789"), 123456789)
        self.assertEqual(ui.target_of(" 9876543210 "), 9876543210)
        self.assertEqual(ui.target_of("@123456789"), 123456789)

    def test_marked_channel_and_basic_chat_ids(self):
        self.assertEqual(ui.target_of("-1001234567890"), -1001234567890)
        self.assertEqual(ui.target_of("-42"), -42)

    def test_mixed_or_overlong_values_are_username_like(self):
        for raw in ("12a34", "12345abc", "1" * 20, "", "user-123"):
            self.assertIsInstance(ui.target_of(raw), str)


class WebModeIdTests(unittest.TestCase):
    def test_web_mode_refuses_numeric_id_with_clear_message(self):
        args = argparse.Namespace(usernames=["123456789"], user=None, from_json="", api=False,
                                  limit=0, photo_dir="", no_photo=True, out="", common_limit=0)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = ui.run(args)
        self.assertEqual(code, 1)
        self.assertIn("t.me", err.getvalue())
        self.assertIn("--api", err.getvalue())
        self.assertIn("123456789", err.getvalue())
        self.assertIn("THÔNG TIN TÀI KHOẢN", out.getvalue())


@unittest.skipUnless(HAS_TELETHON, "cần telethon cho nhánh API")
class ApiModeIdTests(unittest.TestCase):
    def test_numeric_id_reaches_lookup_entity_as_integer(self):
        from telegram_demo.cli import demo_telegram_api as api

        seen: list[object] = []

        async def fake_lookup(client, target, limit=0, photo_dir="", common_limit=0,
                              save_photo=True, sensitive_profile=False):
            seen.append(target)
            return make_profile("", "user", source="telethon"), []

        async def fake_open_client(*args, **kwargs):
            return FakeClient(), ""

        saved = (api.lookup_entity, api.open_client, api.load_credentials)
        api.lookup_entity, api.open_client = fake_lookup, fake_open_client
        api.load_credentials = lambda creds: (1, "hash")
        try:
            args = argparse.Namespace(usernames=["123456789", "durov"], user=None, from_json="",
                                      api=True, limit=0, photo_dir="", no_photo=True, out="",
                                      common_limit=0, session="", api_id=None, api_hash=None)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = ui.run(args)
        finally:
            api.lookup_entity, api.open_client, api.load_credentials = saved
        self.assertEqual(code, 0)
        self.assertEqual(seen, [123456789, "durov"])


class SensitiveProfileTests(unittest.TestCase):
    sensitive_keys = {"phone", "common_groups", "common_chats_count", "last_seen"}

    def setUp(self):
        # Track reads as well as output: lookup_entity catches extended-info errors,
        # so merely raising on forbidden access would not prove minimisation.
        class TracedValue(SimpleNamespace):
            def __getattribute__(self, name):
                if name in ("phone", "status", "common_chats_count"):
                    self.sensitive_reads.append(name)
                return super().__getattribute__(name)

        user_type = type("User", (TracedValue,), {})
        status = type("UserStatusOffline", (), {
            "was_online": datetime(2026, 1, 2, 3, 4, tzinfo=timezone.utc)})()
        self.user = user_type(id=123, username="fixture", first_name="Fixture", bot=False,
                              phone="+84123456789", status=status, sensitive_reads=[])
        self.full_user = TracedValue(about="Public bio", phone="+84999999999",
                                     common_chats_count=1, sensitive_reads=[])
        self.common_request = Mock(side_effect=lambda **kw: SimpleNamespace(kind="common_chats", **kw))
        functions = SimpleNamespace(
            users=SimpleNamespace(GetFullUserRequest=lambda **kw: SimpleNamespace(kind="full_user", **kw)),
            messages=SimpleNamespace(GetCommonChatsRequest=self.common_request))
        for name, value in (("User", user_type), ("functions", functions),
                            ("tl_utils", SimpleNamespace(get_display_name=lambda entity: "Fixture"))):
            patcher = patch.object(api, name, value, create=True)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.client = FakeClient(self.user, self.full_user)

    def lookup(self, **kwargs):
        with contextlib.redirect_stdout(io.StringIO()):
            profile, records = asyncio.run(api.lookup_entity(self.client, "fixture", **kwargs))
        self.assertEqual(records, [])
        self.assertEqual(profile["about"], "Public bio")
        return profile

    def test_default_omits_sensitive_keys_without_reading_or_requesting_them(self):
        profile = self.lookup()
        self.assertTrue(self.sensitive_keys.isdisjoint(profile))
        self.assertEqual(self.user.sensitive_reads, [])
        self.assertEqual(self.full_user.sensitive_reads, [])
        self.common_request.assert_not_called()
        self.assertEqual(self.client.requests, ["full_user"])
        # Actual persistence must preserve absence in both snapshots and run JSON.
        with tempfile.TemporaryDirectory() as tmp, Database(Path(tmp) / "profiles.sqlite3") as db:
            rid = db.save_payload({"backend": "telethon", "profiles": [profile]})
            self.assertEqual(db.stats()["common_groups"], 0)
            self.assertTrue(self.sensitive_keys.isdisjoint(db.profiles("fixture")[0]))
            self.assertTrue(self.sensitive_keys.isdisjoint(db.payload(rid)["profiles"][0]))
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            print_profile(profile)
        for text in ("Số điện thoại", "Hoạt động", "Nhóm chung", "None"):
            self.assertNotIn(text, buf.getvalue())

    def test_opt_in_preserves_sensitive_fields(self):
        profile = self.lookup(sensitive_profile=True)
        self.assertTrue(self.sensitive_keys.issubset(profile))
        self.assertEqual(profile["phone"], "+84123456789")
        self.assertEqual(profile["common_chats_count"], 1)
        self.assertEqual(profile["common_groups"][0]["username"], "fixture_group")
        self.assertEqual(profile["last_seen"], "truy cập lần cuối 02/01/2026 03:04 UTC")
        self.common_request.assert_called_once_with(user_id=123, max_id=0, limit=20)
        self.assertEqual(self.client.requests, ["full_user", "common_chats"])

    def test_common_limit_does_not_enable_sensitive_collection(self):
        self.assertTrue(self.sensitive_keys.isdisjoint(self.lookup(common_limit=3)))
        self.common_request.assert_not_called()

    def test_opt_in_with_zero_limit_skips_common_chats_request(self):
        profile = self.lookup(sensitive_profile=True, common_limit=0)
        self.assertTrue(self.sensitive_keys.issubset(profile))
        self.assertEqual(profile["common_groups"], [])
        self.common_request.assert_not_called()

    def test_launcher_routes_flag_to_both_lookup_commands(self):
        from tests.test_layout import load_launcher
        launcher = load_launcher()
        for command, module, target in (("profile", ui, ["fixture", "--api"]),
                                         ("api", api, ["--user", "fixture"])):
            for sensitive in (False, True):
                with self.subTest(command=command, sensitive=sensitive):
                    argv = [command, *target, "--no-db", "--no-photo"]
                    if sensitive:
                        argv.append("--sensitive-profile")
                    boundary = "run" if command == "profile" else "run_async"
                    callback = Mock(return_value=0) if command == "profile" else AsyncMock(return_value=0)
                    with patch.object(module, boundary, callback), \
                            patch.object(module, "configure_storage"), \
                            contextlib.redirect_stdout(io.StringIO()):
                        self.assertEqual(launcher.main(argv), 0)
                    args = callback.call_args.args[0]
                    self.assertEqual(args.sensitive_profile, sensitive)
                    client = FakeClient(self.user, self.full_user)
                    self.user.sensitive_reads.clear()
                    self.full_user.sensitive_reads.clear()
                    with patch.object(api, "TelegramClient", object()), \
                            patch.object(api, "_missing", return_value=None), \
                            patch.object(api, "load_credentials", return_value=(1, "offline")), \
                            patch.object(api, "open_client", new=AsyncMock(return_value=(client, ""))), \
                            patch.object(api, "write_json") as write_json, \
                            contextlib.redirect_stdout(io.StringIO()):
                        if command == "profile":
                            profiles, _, code = asyncio.run(ui._lookup_api(["fixture"], args))
                        else:
                            code = asyncio.run(api.run_async(args))
                            profiles = write_json.call_args.kwargs["extra"]["profiles"]
                    self.assertEqual(code, 0)
                    self.assertEqual(self.sensitive_keys.intersection(profiles[0]),
                                     self.sensitive_keys if sensitive else set())
                    self.assertEqual(client.requests,
                                     ["full_user", "common_chats"] if sensitive else ["full_user"])
                    if not sensitive:
                        self.assertEqual(self.user.sensitive_reads, [])
                        self.assertEqual(self.full_user.sensitive_reads, [])


if __name__ == "__main__":
    unittest.main()
