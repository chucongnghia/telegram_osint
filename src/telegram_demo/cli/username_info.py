#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""username_info.py — CHỨC NĂNG 2: nhập username -> trả về **thông tin của tài khoản đó**.

Khác với `demo_telegram.py` (thu thập + chấm điểm + báo cáo), file này chỉ tập trung
vào một việc: **username vào, hồ sơ công khai ra**.

    username  ->  mở hồ sơ công khai  ->  loại tài khoản (Kênh / Nhóm / Bot / Người dùng),
                                          tên hiển thị, giới thiệu, quy mô, ID, xác minh,
                                          ảnh đại diện (tải về), số điện thoại (*),
                                          nhóm/kênh dùng chung (*), trạng thái hoạt động (*),
                                          và thống kê bài đăng gần đây (nếu là kênh/nhóm)

    (*) chỉ thu thập khi có --api --sensitive-profile (mặc định tắt, cần cơ sở pháp lý).
        Số điện thoại chỉ hiện khi là danh bạ hoặc họ để công khai.

Hai chế độ:
    (mặc định)  đọc trang công khai `https://t.me/<username>` — **chỉ thư viện chuẩn**,
                không cần đăng nhập, nhưng không thấy được group kín và không có ID.
    --api       dùng Telegram API (Telethon) — thêm **ID, verified, is_bot**, số thành viên,
                ngày tạo, và tra được cả
                **group kín** mà tài khoản đã tham gia (cần `--login` trước).

Ví dụ
-----
    python3 main.py profile durov
    python3 main.py profile durov @BotFather pythonchat vitalikbuterin
    python3 main.py profile durov --limit 25 --out profile.json     # kèm thống kê bài đăng
    .venv-api/bin/python main.py profile durov --api                # thêm ID/verified
    .venv-api/bin/python main.py profile hathanh --api --photo-dir anh  # tải ảnh đại diện
    python3 main.py profile --from-json usernames.json              # lấy username từ chức năng 1
"""

from __future__ import annotations

import argparse
import json
import re
import sys

from ..analyzer import (NOUN_API, NOUN_WEB, analyze, json_path, json_payload, print_profile,
                      resolve_json, write_json)
from ..storage import add_storage_arguments, configure_storage, persist_payload
from ..paths import PROFILE_PHOTOS_DIR


# ---------------------------------------------------------------------------
# 1. Nguồn danh sách username
# ---------------------------------------------------------------------------

def target_of(name: str):
    """Chuẩn hoá một mục cần tra: username -> str, ID Telegram (số) -> int.

    Username Telegram luôn bắt đầu bằng chữ cái, nên chuỗi chỉ gồm chữ số (hoặc
    dạng marked ID `-100...`) là ID. Dùng int để Telethon phân giải đúng người
    dùng/kênh, kể cả khi tài khoản không có username công khai.
    """
    text = (name or "").strip().lstrip("@").strip()
    if re.fullmatch(r"-?\d{1,19}", text):
        return int(text)
    return text


def usernames_from_json(path: str) -> list[str]:
    """Lấy danh sách username từ JSON (kết quả `--out` của keyword_usernames.py)."""
    with open(path, encoding="utf-8") as fh:
        payload = json.load(fh)
    raw = payload.get("usernames", []) if isinstance(payload, dict) else payload
    out: list[str] = []
    for item in raw:
        name = item.get("username") if isinstance(item, dict) else item
        name = (name or "").lstrip("@").strip()
        if name and name not in out:
            out.append(name)
    return out


# ---------------------------------------------------------------------------
# 2. Tra cứu: bản web (mặc định)
# ---------------------------------------------------------------------------

def lookup_web(name: str, limit: int, photo_dir: str = "", save_photo: bool = True
               ) -> tuple[dict, list[dict]]:
    """Tra một username qua trang công khai; kênh thì lấy thêm bài gần đây."""
    from . import demo_telegram as web
    profile = web.lookup_user(name, photo_dir=photo_dir, save=save_photo)
    records: list[dict] = []
    if limit > 0 and profile.get("kind") == "channel" and profile.get("exists"):
        try:
            records, _info = web.scrape_channel(profile.get("username") or name, limit)
        except RuntimeError as exc:
            print(f"    ! Không lấy được bài đăng gần đây: {exc}", file=sys.stderr)
        for rec in records:
            rec["analysis"] = analyze(rec)
    return profile, records


# ---------------------------------------------------------------------------
# 3. Tra cứu: bản Telegram API (--api)
# ---------------------------------------------------------------------------

async def _lookup_api(names: list[str], args) -> tuple[list[dict], list[dict], int]:
    """Tra lần lượt qua API. Trả `(profiles, records, exit_code)`."""
    try:
        from . import demo_telegram_api as api
    except ImportError as exc:                       # pragma: no cover
        print(f"[!] Không nạp được demo_telegram_api.py: {exc}", file=sys.stderr)
        return [], [], 111
    if api.TelegramClient is None:                   # pragma: no cover
        api._missing()
        return [], [], 111

    photo_dir = getattr(args, "photo_dir", "")

    creds = argparse.Namespace(api_id=args.api_id, api_hash=args.api_hash)
    api_id, api_hash = api.load_credentials(creds)
    if not api_id or not api_hash:
        print(api.credentials_help(), file=sys.stderr)
        return [], [], 1

    client, err = await api.open_client(api_id, api_hash, interactive=False,
                                        session=args.session)
    if client is None:
        print(f"[!] {err}", file=sys.stderr)
        return [], [], 1

    profiles: list[dict] = []
    records: list[dict] = []
    try:
        for name in names:
            try:
                profile, found = await api.lookup_entity(
                    client, target_of(name), args.limit, photo_dir=photo_dir,
                    common_limit=args.common_limit,
                    sensitive_profile=getattr(args, "sensitive_profile", False))
            except RuntimeError as exc:
                print(f"[!] {exc}", file=sys.stderr)
                continue
            for rec in found:
                rec["analysis"] = analyze(rec)
            profiles.append(profile)
            records += found
    finally:
        await client.disconnect()
    return profiles, records, 0


# ---------------------------------------------------------------------------
# 4. Chạy
# ---------------------------------------------------------------------------

def run(args) -> int:
    if getattr(args, "no_photo", False):
        args.photo_dir = ""
    names: list[str] = []
    for name in list(args.usernames) + list(args.user or []):
        name = (name or "").strip()
        if name and name not in names:
            names.append(name)
    if args.from_json:
        args.from_json = resolve_json(args.from_json)
        for name in usernames_from_json(args.from_json):
            if name not in names:
                names.append(name)

    if not names:
        print("[!] Chưa nhập username nào.\n"
              "    Ví dụ: python3 main.py profile durov @BotFather\n"
              "           python3 main.py profile --from-json usernames.json",
              file=sys.stderr)
        return 1

    print("=" * 100)
    print("THÔNG TIN TÀI KHOẢN THEO USERNAME / ID".center(100))
    print("=" * 100)

    noun = NOUN_API if args.api else NOUN_WEB
    profiles: list[dict] = []
    records: list[dict] = []

    if args.api:
        import asyncio
        profiles, records, code = asyncio.run(_lookup_api(names, args))
        if code and not profiles:
            return code
        for profile in profiles:
            own = [r for r in records
                   if (r.get("channel") or "").lower() == (profile.get("username") or "").lower()]
            print_profile(profile, own or None, noun=noun, common_limit=args.common_limit)
    else:
        for name in names:
            target = target_of(name)
            if isinstance(target, int):
                print(f"[!] {name}: trang web t.me không tra được bằng ID; thêm --api.",
                      file=sys.stderr)
                continue
            try:
                profile, found = lookup_web(target, args.limit,
                                            photo_dir=args.photo_dir, save_photo=True)
            except RuntimeError as exc:
                print(f"[!] {name}: {exc}", file=sys.stderr)
                continue
            profiles.append(profile)
            records += found
            print_profile(profile, found or None, noun=noun, common_limit=0)

    if not profiles:
        return 1

    backend = "telethon" if args.api else "web (t.me)"
    if args.out:
        args.out = json_path(args.out)
        write_json(args.out, records, backend=backend,
                   noun=noun, extra={"profiles": profiles})
        print(f"[i] Đã lưu thông tin {len(profiles)} tài khoản vào {args.out}")
    else:
        persist_payload(json_payload(records, backend, noun=noun,
                                     extra={"profiles": profiles}), source="username_info")
    return 0


def main() -> int:
    p = argparse.ArgumentParser(
        description="Nhập username -> in thông tin công khai của tài khoản (chức năng 2).",
        formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    p.add_argument("usernames", nargs="*", metavar="USERNAME|ID",
                   help="username (@username, t.me/username) hoặc ID số Telegram cần tra; "
                        "ID chỉ dùng được với --api; nhiều mục OK")
    p.add_argument("--user", action="append", metavar="USERNAME",
                   help="cách nhập khác, lặp lại được")
    p.add_argument("--from-json", metavar="FILE",
                   help="đọc danh sách username từ JSON do keyword_usernames.py tạo")
    p.add_argument("--limit", type=int, default=0,
                   help="số bài gần đây lấy kèm để thống kê (mặc định 0 = chỉ thông tin)")
    p.add_argument("--api", action="store_true",
                   help="dùng Telegram API (Telethon): có ID/verified, tra được group kín đã tham gia")
    p.add_argument("--sensitive-profile", action="store_true",
                   help="với --api, thu thập số điện thoại, nhóm chung và trạng thái truy cập lần cuối; "
                        "cần có cơ sở pháp lý (mặc định tắt)")
    p.add_argument("--photo-dir", default=str(PROFILE_PHOTOS_DIR), metavar="DIR",
                   help="thư mục lưu ảnh đại diện tải về (mặc định media/profile_photos; "
                        "dùng --no-photo để không tải)")
    p.add_argument("--no-photo", action="store_true", help="không tải ảnh đại diện")
    p.add_argument("--common-limit", type=int, default=20, metavar="N",
                   help="số nhóm/kênh dùng chung tối đa khi có --api --sensitive-profile (0 = bỏ qua)")
    p.add_argument("--session", default="", metavar="TEN",
                   help="tên phiên API (mặc định tg_session; ví dụ tk-phu)")
    p.add_argument("--api-id", help="api_id (mặc định: TG_API_ID hoặc tg_api.json)")
    p.add_argument("--api-hash", help="api_hash (mặc định: TG_API_HASH hoặc tg_api.json)")
    p.add_argument("--out", metavar="FILE",
                   help="ghi kết quả ra JSON (tên trần ⇒ nằm trong json_folder/)")
    add_storage_arguments(p, collection=True)
    args = p.parse_args()
    try:
        configure_storage(args, tool="username_info")
        return run(args)
    except RuntimeError as exc:
        print(f"[!] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
