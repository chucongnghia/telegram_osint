"""Khoảng thời gian thu thập: đổi mốc, lọc tin, và dừng phân trang lịch sử."""
from __future__ import annotations

import importlib.util
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from telegram_demo.time_range import in_range, older_than, parse_boundary, parse_range, trim_range

HAS_TELETHON = importlib.util.find_spec("telethon") is not None

if HAS_TELETHON:
    from telegram_demo.cli import demo_telegram_api as api


def utc(year, month, day, hour=0):
    return datetime(year, month, day, hour, tzinfo=timezone.utc)


class BoundaryTests(unittest.TestCase):
    def test_iso_instant_keeps_its_offset(self):
        self.assertEqual(parse_boundary("2026-12-01T00:00:00+07:00"), utc(2026, 11, 30, 17))
        self.assertEqual(parse_boundary("2026-12-01T00:00:00Z"), utc(2026, 12, 1))

    def test_date_only_uses_local_midnight_and_end_is_exclusive(self):
        since = parse_boundary("2026-12-01")
        until = parse_boundary("2026-12-01", end_of_day=True)
        self.assertEqual(until - since, timedelta(days=1))
        local = since.astimezone()
        self.assertEqual((local.hour, local.minute, local.second), (0, 0, 0))

    def test_empty_and_invalid_values(self):
        self.assertIsNone(parse_boundary(""))
        self.assertIsNone(parse_boundary(None))
        with self.assertRaises(ValueError):
            parse_boundary("2026-02-31")
        with self.assertRaises(ValueError):
            parse_boundary("hôm qua")

    def test_range_requires_start_before_end(self):
        since, until = parse_range("2026-12-01", "2026-12-01")
        self.assertLess(since, until, "ngày cuối tính hết ngày nên vẫn hợp lệ")
        with self.assertRaises(ValueError):
            parse_range("2026-12-02", "2026-12-01")
        with self.assertRaises(ValueError):
            parse_range("2026-12-01T10:00:00Z", "2026-12-01T10:00:00Z")


class FilterTests(unittest.TestCase):
    def test_in_range_is_half_open(self):
        since, until = utc(2026, 12, 1), utc(2026, 12, 2)
        self.assertTrue(in_range("2026-12-01T00:00:00Z", since, until))
        self.assertTrue(in_range("2026-12-01T23:59:59Z", since, until))
        self.assertFalse(in_range("2026-12-02T00:00:00Z", since, until))
        self.assertFalse(in_range("2026-11-30T23:59:59Z", since, until))
        self.assertTrue(in_range("2026-11-30T23:59:59Z", None, None))

    def test_unknown_time_is_dropped_only_with_bounds(self):
        since, until = utc(2026, 12, 1), utc(2026, 12, 2)
        self.assertFalse(in_range(None, since, until))
        self.assertFalse(in_range("không phải giờ", since, None))
        self.assertTrue(in_range(None, None, None))

    def test_trim_and_older_than(self):
        records = [{"posted_at": "2026-12-02T00:00:00Z"}, {"posted_at": "2026-12-01T10:00:00Z"},
                   {"posted_at": None}]
        kept = trim_range(records, utc(2026, 12, 1), utc(2026, 12, 2))
        self.assertEqual(kept, [records[1]])
        self.assertIs(trim_range(records, None, None), records)
        self.assertTrue(older_than("2026-11-30T10:00:00Z", utc(2026, 12, 1)))
        self.assertFalse(older_than("2026-12-01T10:00:00Z", utc(2026, 12, 1)))
        self.assertFalse(older_than("2026-12-01T10:00:00Z", None))


@unittest.skipUnless(HAS_TELETHON, "cần telethon")
class FetchHistoryRangeTests(unittest.IsolatedAsyncioTestCase):
    @staticmethod
    def message(moment, message_id):
        return SimpleNamespace(id=message_id, action=None, message="", date=moment, media=None,
                               views=0, forwards=0, replies=None, entities=[], forward=None)

    async def test_until_offsets_history_and_since_stops_paging(self):
        seen = []

        class FakeClient:
            def iter_messages(self, entity, **kwargs):
                seen.append(kwargs)

                async def gen():
                    yield FetchHistoryRangeTests.message(utc(2026, 12, 3, 10), 30)   # sau mốc until
                    yield FetchHistoryRangeTests.message(utc(2026, 12, 2, 10), 20)   # trong khoảng
                    yield FetchHistoryRangeTests.message(utc(2026, 12, 1, 10), 10)   # trong khoảng
                    yield FetchHistoryRangeTests.message(utc(2026, 11, 30, 10), 0)   # cũ hơn since

                return gen()

            async def get_entity(self, target):
                return SimpleNamespace(id=42, title="Kênh", username="kenh")

        since, until = parse_range("2026-12-01", "2026-12-02")
        records = await api.fetch_history(FakeClient(), "kenh", 10, progress=lambda *_: None,
                                          since=since, until=until)
        self.assertEqual([rec["message_id"] for rec in records], ["10", "20"])  # xếp theo giờ tăng dần
        self.assertEqual(seen[0]["offset_date"], until)
        self.assertEqual(seen[0]["limit"], 10)

    async def test_without_bounds_history_uses_latest_limit_only(self):
        seen = []

        class FakeClient:
            def iter_messages(self, entity, **kwargs):
                seen.append(kwargs)

                async def gen():
                    yield FetchHistoryRangeTests.message(utc(2026, 12, 3, 10), 30)

                return gen()

            async def get_entity(self, target):
                return SimpleNamespace(id=42, title="Kênh", username="kenh")

        records = await api.fetch_history(FakeClient(), "kenh", 5, progress=lambda *_: None)
        self.assertEqual(len(records), 1)
        self.assertEqual(seen[0], {"limit": 5})


if __name__ == "__main__":
    unittest.main()
