#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""

Công cụ dùng: **Telethon** (thư viện chuẩn thức của Telegram cho Python) + tuỳ chọn
OCR cục bộ dùng **Tesseract** + **FFmpeg/FFprobe** và dữ liệu ngôn ngữ vie+eng
đã cài trên máy; không tự tải model hay chuyển sang dịch vụ bên ngoài.

Chuẩn bị (một lần)
-----------------
1. Vào https://my.telegram.org → API development tools → lấy `api_id` và `api_hash`.
2. Cài thư viện và đăng nhập:
       pip install telethon
       python3 main.py api --login
   (nhập số điện thoại + mã OTP Telegram gửi về app; phiên được lưu vào tg_session.session)

Cách dùng
---------
    python3 main.py api --demo                      # offline, không cần credential
    python3 main.py api --channel durov --limit 30  # kênh công khai, qua API
    python3 main.py api --channel @tennhom --limit 100   # group kín (bạn đã tham gia)
    python3 main.py api --user durov --user @tennhom      # tra cứu username/ID
    python3 main.py api --search "đầu tư lợi nhuận" --limit 50
    python3 main.py api --channel kenh --media-dir media --ocr
    python3 main.py api --report posts_api.json
    python3 main.py api --login --session tk-phu    # phiên riêng: tg_session_tk-phu.session

Chế độ BOT (không cần số điện thoại, chỉ cần token từ @BotFather)
-----------------------------------------------------------------
    python3 main.py api --setup-bot <token>          # kiểm tra token + liệt kê group bot đang ở
    python3 main.py api --login-bot --bot-token <token>
    python3 main.py api --bot-token <token> --watch @tennhom --watch-once
    python3 main.py api --bot-token <token> --watch @tennhom --interval 30 --cycles 10

Bot **chỉ nhận tin nhắn mới** kể từ khi được thêm vào nhóm, **không đọc được lịch sử
cũ** và **không dùng được tìm kiếm toàn cục** (`--search`) — script sẽ tự cảnh báo.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import signal
import sqlite3
import sys
from datetime import datetime, timezone

# Bộ từ điển + chấm điểm dùng chung cho cả hai backend (chi tiết: analyzer.py)
from ..analyzer import (NOUN_API, NOUN_WEB, RE_HASHTAG, USERNAME_RE, analysis_category_vi, analysis_score, analyze,
                      clean_text, group_summary as group_summary, json_path, json_payload, make_profile,
                      print_group_section as print_group_section, print_history, print_profile, print_report,
                      print_username_payload, print_username_section, resolve_json,
                      username_payload, write_json)
from ..analyzer import demo_posts as demo_posts_shared
from ..private_io import write_private_json
from ..storage import Database, add_storage_arguments, configure_storage, persist_payload
from ..time_range import as_utc, in_range, older_than, parse_range, trim_range

# ---------------------------------------------------------------------------
# 0. Import Telethon (báo lỗi rõ ràng nếu chưa cài)
# ---------------------------------------------------------------------------

try:
    from telethon import TelegramClient, events, functions, utils as tl_utils
    from telethon.tl.types import (MessageMediaPhoto, MessageMediaDocument, Channel, User,
                                   PeerChannel, PeerChat)
except ImportError:                                        # pragma: no cover
    TelegramClient = None

    def _missing():
        print("[!] Chưa cài Telethon. Cài bằng:\n"
              "      pip install telethon\n"
              "    Hoặc chạy bản không cần API: python3 main.py web --demo",
              file=sys.stderr)
        return 111
else:
    def _missing():
        return None

from ..paths import PROFILE_PHOTOS_DIR, SESSIONS_DIR

SESSION_DIR = str(SESSIONS_DIR)
DEFAULT_SESSION = "tg_session"          # phiên tài khoản người dùng
BOT_SESSION_PREFIX = "tg_bot"           # phiên bot
API_CONFIG_PATH = json_path("tg_api.json")   # json_folder/tg_api.json
WATCH_FLUSH_INTERVAL_SECONDS = 5
WATCH_FLUSH_MESSAGES = 50


def session_path(name: str = "", bot: bool = False) -> str:
    """Đường dẫn phiên (không kèm đuôi .session).

    * rỗng            -> tg_session / tg_bot_session
    * "tk-phu"        -> tg_session_tk-phu / tg_bot_tk-phu
    * "tg_session_tk-phu" (tên đầy đủ) -> dùng nguyên tên, không ghép thêm tiền tố
    * "phu/x.session" -> dùng nguyên đường dẫn người dùng đưa
    """
    name = (name or "").strip()
    if name.endswith(".session"):
        name = name[: -len(".session")]
    if name and (os.sep in name or "/" in name):
        return name
    if not name:
        return os.path.join(SESSION_DIR, "tg_bot_session" if bot else DEFAULT_SESSION)
    full_default = "tg_bot_session" if bot else DEFAULT_SESSION
    if name in (full_default, BOT_SESSION_PREFIX) or name.startswith(f"{BOT_SESSION_PREFIX}_") \
            or name.startswith(f"{DEFAULT_SESSION}_"):
        return os.path.join(SESSION_DIR, name)
    return os.path.join(SESSION_DIR, f"{BOT_SESSION_PREFIX if bot else DEFAULT_SESSION}_{name}")


def session_kind(path: str) -> str:
    """Đoán loại phiên theo tên file: 'BOT' hay 'TÀI KHOẢN NGƯỜI DÙNG'."""
    return "BOT" if os.path.basename(path).startswith(BOT_SESSION_PREFIX) else "TÀI KHOẢN NGƯỜI DÙNG"

# ---------------------------------------------------------------------------
# 1. Bộ từ điển + chấm điểm  ->  nay nằm ở analyzer.py (dùng chung 2 backend)
# ---------------------------------------------------------------------------
#
# Trước đây khối này bị COPY nguyên vào cả demo_telegram.py và
# demo_telegram_api.py, nên hai bản dễ lệch nhau. Nay chỉ còn một nguồn duy
# nhất là analyzer.py (import ở đầu file):
#   * SCAM_GROUPS / ACTION_SIGNALS / THRESHOLD_* / RE_*  — từ điển + ngưỡng
#   * normalize() / no_accent() / extract_entities()     — chuẩn hoá + thực thể
#   * analyze(post, ocr_text="")                         — điểm 0-100 cho 1 bài
#   * group_summary(records, noun=...)                   — điểm rủi ro theo group
#   * print_group_section(groups, noun=...)              — in mục [5] của báo cáo
# Giải thích chi tiết: xem docs/USAGE.md.


# ---------------------------------------------------------------------------
# 2. OCR (tuỳ chọn) — đọc chữ trong ảnh để tìm SĐT / STK / link
# ---------------------------------------------------------------------------

_OCR_ENGINE = None


def _ocr_engine():
    """Load the shared, local-only OCR implementation only when requested."""
    global _OCR_ENGINE
    if _OCR_ENGINE is None:
        from ..image_ocr import LocalOCR
        _OCR_ENGINE = LocalOCR()
    return _OCR_ENGINE


def _ocr_error_code(exc: Exception) -> str:
    from ..image_ocr import OCRError
    code = exc.code if isinstance(exc, OCRError) else "ocr_error"
    return re.sub(r"[^a-z0-9_]", "_", str(code).lower())[:64] or "ocr_error"


def ocr_available() -> bool:
    """Check executables AND requested local language data, without downloads."""
    try:
        _ocr_engine().preflight()
        return True
    except Exception:
        return False


def ocr_image(path: str) -> str:
    """Compatibility wrapper: raw OCR text, with typed shared OCR failures."""
    return _ocr_engine().recognize(path)["text"]


def apply_ocr_record(rec: dict, path: str) -> None:
    from ..record_ocr import apply_ocr_record as apply
    apply(rec, path, engine=_ocr_engine())


# ---------------------------------------------------------------------------
# 3. Credential + kết nối
# ---------------------------------------------------------------------------

def load_credentials(args) -> tuple[int, str]:
    """Lấy api_id/api_hash từ: tham số dòng lệnh → biến môi trường → file tg_api.json."""
    api_id = args.api_id or os.environ.get("TG_API_ID")
    api_hash = args.api_hash or os.environ.get("TG_API_HASH")
    if (not api_id or not api_hash) and os.path.exists(API_CONFIG_PATH):
        data = _read_api_config()
        api_id = api_id or data.get("api_id")
        api_hash = api_hash or data.get("api_hash")
    return int(api_id or 0), (api_hash or "")


def load_bot_token(args) -> str:
    """Token bot: tham số dòng lệnh → biến môi trường TG_BOT_TOKEN → tg_api.json."""
    token = getattr(args, "bot_token", None) or os.environ.get("TG_BOT_TOKEN")
    if not token and os.path.exists(API_CONFIG_PATH):
        token = _read_api_config().get("bot_token")
    return (token or "").strip()


def _read_api_config() -> dict:
    try:
        with open(API_CONFIG_PATH, encoding="utf-8") as fh:
            return json.load(fh) or {}
    except (OSError, json.JSONDecodeError):
        return {}


def save_credentials(api_id: int, api_hash: str, bot_token: str = "") -> None:
    """Ghi api_id/api_hash (+ token bot nếu có) vào tg_api.json với quyền 600.

    Nhờ vậy các lần chạy sau không phải nhập lại; file chứa api_hash nên phải
    **không cho người khác đọc** (chmod 600) và không commit lên git.
    """
    data = _read_api_config()
    data.update({"api_id": api_id, "api_hash": api_hash})
    if bot_token:
        data["bot_token"] = bot_token
    try:
        write_private_json(API_CONFIG_PATH, data, indent=2)
        print(f"[i] Đã lưu credential vào {API_CONFIG_PATH} (quyền 600)")
    except OSError as exc:
        print(f"    ! Không ghi được {API_CONFIG_PATH}: {type(exc).__name__}: {exc}")


def credentials_help() -> str:
    return (
        "Chưa có api_id / api_hash. Cách lấy (miễn phí, 2 phút):\n"
        "  1. Mở https://my.telegram.org  → đăng nhập bằng số điện thoại Telegram\n"
        "  2. Vào 'API development tools' → tạo app → copy api_id và api_hash\n"
        "  3. Truyền vào chương trình theo một trong ba cách:\n"
        "       python3 main.py api --login --api-id 123456 --api-hash abcdef...\n"
        "       export TG_API_ID=123456 TG_API_HASH=abcdef...\n"
        "       hoặc tạo file tg_api.json: {\"api_id\": 123456, \"api_hash\": \"abcdef...\"}\n"
        "  Lần đầu chạy sẽ hỏi số điện thoại + mã OTP; phiên được lưu vào tg_session.session.\n"
        "  Không có số điện thoại? Dùng bot: --setup-bot <token> (token từ @BotFather).\n"
        "  Không muốn dùng API? Chạy bản web: python3 main.py web --channel <kênh>"
    )


async def open_client(api_id: int, api_hash: str, interactive: bool = True,
                      session: str = "", bot: bool = False):
    """Mở client. Trả (client, None) nếu OK, (None, thông báo lỗi) nếu không."""
    path = session_path(session, bot=bot)
    if not interactive and not os.path.isfile(path + ".session"):
        return None, "Phiên chưa có. Đăng nhập bằng CLI trước; chế độ không tương tác không tạo phiên mới."
    if os.path.exists(path + ".session"):
        # Tái sử dụng phiên cũ: nói rõ loại phiên để tránh nhầm bot/người dùng.
        print(f"[i] Dùng lại phiên {os.path.basename(path)}.session "
              f"(loại: {session_kind(path)})")
    if os.path.abspath(os.path.dirname(path)) == SESSION_DIR:
        SESSIONS_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    client = TelegramClient(path, api_id, api_hash)
    try:
        await client.connect()
    except Exception as exc:
        if _session_locked(exc):
            return None, session_busy_message(os.path.basename(path))
        return None, f"Không kết nối được tới Telegram: {type(exc).__name__}: {exc}"
    if not await client.is_user_authorized():
        if not interactive:
            await client.disconnect()
            return None, ("Phiên chưa đăng nhập. Chạy trước:  "
                          "python3 main.py api --login")
        try:
            print("[i] Chưa đăng nhập — bắt đầu đăng nhập (một lần)...")
            await client.start()
        except Exception as exc:
            await client.disconnect()
            return None, f"Đăng nhập thất bại: {type(exc).__name__}: {exc}"
    return client, None


SESSION_BUSY = "Phiên Telegram đang bận"


def _session_locked(exc: BaseException) -> bool:
    """File .session (SQLite của Telethon) đang bị tiến trình khác giữ khoá ghi."""
    return isinstance(exc, sqlite3.OperationalError) and "locked" in str(exc).lower()


def session_busy_message(name: str) -> str:
    return (f"{SESSION_BUSY}: {name}.session đang được tiến trình khác dùng — thường là "
            "lượt theo dõi dài hạn trên dashboard dùng cùng phiên. Tạm dừng các lượt theo dõi "
            "dùng phiên này, chờ chúng dừng hẳn rồi chạy lại, hoặc chọn một phiên đăng nhập khác.")


async def open_bot_client(api_id: int, api_hash: str, token: str, session: str = ""):
    """Mở client bằng **token bot** (không cần số điện thoại, không cần OTP)."""
    path = session_path(session, bot=True)
    if os.path.exists(path + ".session"):
        print(f"[i] Dùng lại phiên bot {os.path.basename(path)}.session")
    if os.path.abspath(os.path.dirname(path)) == SESSION_DIR:
        SESSIONS_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    client = TelegramClient(path, api_id, api_hash)
    try:
        await client.start(bot_token=token)
    except Exception as exc:
        try:
            await client.disconnect()
        except Exception:
            pass
        return None, (f"Đăng nhập bot thất bại: {type(exc).__name__}: {exc}\n"
                      "      Kiểm tra token (dạng 123456789:AAH...) và api_id/api_hash.")
    return client, None


# ---------------------------------------------------------------------------
# 4. Chuyển message của Telethon -> record thống nhất
# ---------------------------------------------------------------------------

def media_kind(msg) -> tuple[bool, list[str], str]:
    """Trả (có media?, loại media, tên file gợi ý)."""
    if not msg.media:
        return False, [], ""
    if isinstance(msg.media, MessageMediaPhoto):
        return True, ["photo"], "photo.jpg"
    if isinstance(msg.media, MessageMediaDocument):
        doc = msg.media.document
        mime = getattr(doc, "mime_type", "") or ""
        if mime.startswith("video"):
            return True, ["video"], "video.mp4"
        if mime.startswith("audio"):
            return True, ["audio"], "audio.mp3"
        if mime.startswith("image"):
            return True, ["photo"], "image.jpg"
        return True, ["document"], "document.bin"
    return True, ["other"], "media.bin"


def extract_link_preview(msg) -> str:
    try:
        for ent in (msg.entities or []):
            if type(ent).__name__ == "MessageEntityTextUrl":
                return ent.url
        if getattr(msg, "web_preview", None) is not None:
            return getattr(msg.web_preview, "url", "") or ""
    except Exception:
        pass
    return ""


def _peer_type(entity) -> str:
    """Keep basic chats distinct from channels, even when their numeric IDs match."""
    name = type(entity).__name__
    if name in ("User", "UserEmpty"):
        return "user"
    if name in ("Chat", "ChatEmpty", "ChatForbidden"):
        return "chat"
    if name in ("Channel", "ChannelForbidden"):
        return "channel"
    return ""


def to_record(msg, entity) -> dict:
    from ..propagation import forward_fields
    text = clean_text(msg.message or "")
    edited = as_utc(getattr(msg, "edit_date", None))
    has_media, kinds, _ = media_kind(msg)
    forwarded = forward_fields(msg)
    username = getattr(entity, "username", None) or ""
    title = getattr(entity, "title", None) or username or str(getattr(entity, "id", ""))
    author = getattr(msg, "post_author", None) or ""
    if not author:
        person = getattr(msg, "sender", None)
        if person is not None and getattr(person, "id", None) != getattr(entity, "id", None):
            author = (" ".join(part for part in (getattr(person, "first_name", None),
                                                getattr(person, "last_name", None)) if part)
                      or getattr(person, "title", None) or getattr(person, "username", None) or "")
    if not author and getattr(entity, "broadcast", False):
        author = title  # Kênh đăng bài dưới tên chính nó.
    peer_type = _peer_type(entity)
    identity = {"chat_id": getattr(entity, "id", None)}
    if peer_type:
        identity["peer_type"] = peer_type
        identity["entity_kind"] = ("bot" if getattr(entity, "bot", False) else "user"
                                   if peer_type == "user" else "channel"
                                   if getattr(entity, "broadcast", False) else "group")
    return {
        **identity,
        **forwarded,
        "message_id": str(msg.id),
        "url": f"https://t.me/{username}/{msg.id}" if username else "",
        "channel": username or str(getattr(entity, "id", "")),
        "channel_title": title,
        "text": text,
        "hashtags": list(dict.fromkeys(h.lower() for h in RE_HASHTAG.findall(text))),
        "posted_at": msg.date.replace(tzinfo=timezone.utc).isoformat() if msg.date else None,
        "edited_at": edited.isoformat() if edited else None,
        "views": getattr(msg, "views", 0) or 0,
        "forwards": getattr(msg, "forwards", 0) or 0,
        "replies": (getattr(msg.replies, "replies", 0) if getattr(msg, "replies", None) else 0),
        "author": author,
        "forwarded_from": forwarded.get("forwarded_from"),
        "has_media": has_media,
        "media_types": kinds,
        "media_count": len(kinds),
        "link_preview": extract_link_preview(msg),
        "source": "telegram-api",
        "collected_at": datetime.now(timezone.utc).isoformat(),
        "pipeline_status": {"collected": True, "downloaded": False, "audio_extracted": False,
                            "transcribed": False, "frames_extracted": False, "ocr_done": False},
        "_msg_ref": msg,            # giữ để tải media; bị loại bỏ trước khi ghi JSON
    }


# ---------------------------------------------------------------------------
# 5. Các chế độ thu thập
# ---------------------------------------------------------------------------

async def fetch_history(client, target: str | int, limit: int, progress=print,
                        prefer_username: str = "", since=None, until=None, from_user=None) -> list[dict]:
    """Lấy `limit` bài mới nhất của một kênh/nhóm (kể cả group kín nếu đã tham gia).

    Có `until` thì bắt đầu từ mốc đó (loại trừ) thay vì tin mới nhất; có `since`
    thì dừng khi gặp tin cũ hơn mốc. `limit` vẫn là số tin tối đa thu được.
    """
    if isinstance(target, str) and re.fullmatch(r"-?\d{1,19}", target.strip()):
        target = int(target.strip())       # ID số, không phải username
    try:
        entity = await client.get_entity(target)
    except Exception as exc:
        raise RuntimeError(
            f"Không truy cập được '{target}' ({type(exc).__name__}: {exc}).\n"
            "      Kiểm tra: tên/ID đúng chưa, tài khoản đã tham gia nhóm đó chưa, "
            "và đã --login chưa."
        )
    title = getattr(entity, "title", None) or getattr(entity, "username", target)
    print(f"  [history] {title}  (id={getattr(entity, 'id', '?')}, "
          f"loại={type(entity).__name__})")
    records = []
    kwargs = {"limit": limit}
    if from_user is not None:
        kwargs["from_user"] = from_user
    if until is not None:
        kwargs["offset_date"] = until
    async for msg in client.iter_messages(entity, **kwargs):
        if not msg or msg.action:            # bỏ thông báo hệ thống (join, pin...)
            continue
        posted = getattr(msg, "date", None)
        if since is not None and older_than(posted, since):
            break
        if not in_range(posted, since, until):
            continue
        records.append(to_record(msg, entity))
    records.sort(key=lambda r: r["posted_at"] or "")
    # Đối tượng "min" từ get_entity() có thể thiếu username -> dùng username đã
    # tra được ở --user để nhãn kênh/link trong báo cáo vẫn đẹp.
    if prefer_username:
        for rec in records:
            rec["channel"] = prefer_username
            rec["url"] = f"https://t.me/{prefer_username}/{rec['message_id']}"
    print(f"    lấy được {len(records)} tin nhắn")
    return records


async def collect_author_messages(client, args) -> list[dict]:
    """Tìm tin của một người trong nhóm đã thu thập và nguồn công khai bổ sung."""
    author = str(getattr(args, "author_user", "") or "").strip().lstrip("@")
    if not author:
        raise ValueError("Cần --author-user để nhập username hoặc ID người cần tra.")
    limit = max(1, min(500, getattr(args, "author_limit", 100)))
    with Database(args.db) as db:
        groups = db.conn.execute("""SELECT username,telegram_id,peer_type FROM entities e
            WHERE kind='group' AND namespace='telegram'
            AND EXISTS(SELECT 1 FROM messages m WHERE m.entity_id=e.id) ORDER BY e.id""").fetchall()
    groups = [dict(group) for group in groups]
    raw_sources = getattr(args, "author_source", None) or []
    if isinstance(raw_sources, str):
        raw_sources = [raw_sources]
    sources = list(dict.fromkeys(source.strip().lstrip("@") for raw in raw_sources
        for source in re.split(r"[,\n]", raw) if source.strip().lstrip("@")))
    if len(sources) > 20:
        raise ValueError("Nguồn bổ sung: nhập tối đa 20 username hoặc ID số.")
    args.author_username = author
    args.author_group_count = 0
    if not groups and not sources:
        print("[i] Chưa có nhóm nào đã thu thập. Bạn thu thập nhóm trước rồi thử lại.")
        return []
    person = await client.get_entity(int(author) if re.fullmatch(r"-?\d{1,19}", author) else author)
    if not isinstance(person, User):
        raise ValueError("Username/ID này là kênh hoặc nhóm. Với kênh, bạn dùng thu thập bình thường.")
    args.author_username = getattr(person, "username", None) or str(person.id)
    seen = {(group["peer_type"], str(group["telegram_id"])) for group in groups}
    for source in sources:
        try:
            entity = await client.get_entity(int(source) if re.fullmatch(r"-?\d{1,19}", source) else source)
        except Exception as exc:
            print(f"[!] không truy cập được nguồn @{source} ({type(exc).__name__}: {exc})")
            continue
        key = (_peer_type(entity), str(entity.id))
        if key in seen:
            continue
        seen.add(key)
        groups.append({"username": getattr(entity, "username", None), "telegram_id": entity.id,
                       "peer_type": key[0], "entity": entity})
    args.author_group_count = len(groups)
    records = []
    for index, group in enumerate(groups, 1):
        label = f"@{group['username']}" if group["username"] else str(group["telegram_id"])
        try:
            target = group["username"] or (PeerChat(int(group["telegram_id"]))
                if group["peer_type"] == "chat" else PeerChannel(int(group["telegram_id"])))
            entity = group.get("entity") or await client.get_entity(target)
            try:
                found = await fetch_history(client, entity, limit, from_user=person.id)
            except Exception:
                # Nhóm chat thường có thể không hỗ trợ tìm theo người gửi.
                if group["peer_type"] != "chat":
                    raise
                found = []
                async for msg in client.iter_messages(entity, limit=limit * 4):
                    if msg and not msg.action and msg.sender_id == person.id:
                        found.append(to_record(msg, entity))
                        if len(found) >= limit:
                            break
            for record in found:
                # Giữ tên hiển thị và cả username/ID để mở lại đúng bộ lọc từ job.
                name = record.get("author") or " ".join(filter(None, (
                    getattr(person, "first_name", None), getattr(person, "last_name", None))))
                record["author"] = f"{name} (@{args.author_username}, ID {person.id})".strip()
            records.extend(found)
            print(f"[i] ({index}/{len(groups)}) quét nhóm {label}: thấy {len(found)} tin")
        except Exception as exc:
            print(f"[!] ({index}/{len(groups)}) quét nhóm {label}: bỏ qua ({type(exc).__name__}: {exc})")
    return records


def _usernames_of(entity) -> list[str]:
    """Mọi username của một thực thể (Telegram cho phép nhiều username phụ)."""
    out: list[str] = []
    main = getattr(entity, "username", None)
    if main:
        out.append(main)
    for item in getattr(entity, "usernames", None) or []:
        name = getattr(item, "username", None) or str(item)
        if name and name.lower() not in {u.lower() for u in out}:
            out.append(name)
    return out


def _chat_row(chat) -> dict:
    """Một dòng mô tả nhóm/kênh (dùng cho danh sách nhóm chung)."""
    row = {
        "title": getattr(chat, "title", "") or "",
        "username": getattr(chat, "username", None) or "",
        "kind": "channel" if getattr(chat, "broadcast", False) else "group",
        "id": getattr(chat, "id", None),
    }
    peer_type = _peer_type(chat)
    if peer_type:
        row["peer_type"] = peer_type
    count = getattr(chat, "participants_count", None)
    if count:
        row["members"] = count
    return row


def _status_line(entity) -> str:
    """Trạng thái hoạt động của người dùng, diễn giải sang tiếng Việt."""
    status = getattr(entity, "status", None)
    if status is None:
        return ""
    name = type(status).__name__
    if name == "UserStatusOnline":
        return "đang online"
    if name == "UserStatusOffline":
        was = getattr(status, "was_online", None)
        return f"truy cập lần cuối {was:%d/%m/%Y %H:%M} UTC" if was else "offline"
    return {
        "UserStatusRecently": "truy cập gần đây",
        "UserStatusLastWeek": "truy cập trong tuần qua",
        "UserStatusLastMonth": "truy cập trong tháng qua",
        "UserStatusEmpty": "không công khai",
    }.get(name, "không rõ")


async def lookup_entity(client, target: str | int, limit: int = 0, photo_dir: str = "",
                        common_limit: int = 20, save_photo: bool = True,
                        sensitive_profile: bool = False
                        ) -> tuple[dict, list[dict]]:
    """Tra cứu thông tin một username/ID qua API (kể cả group kín đã tham gia).

    Trả về `(profile, records)`. `records` là các tin gần đây của kênh/nhóm
    (rỗng với người dùng/bot, hoặc khi `limit=0`).

    `photo_dir` khác rỗng thì tải ảnh đại diện về thư mục đó. Chỉ khi
    `sensitive_profile=True` mới đọc số điện thoại/trạng thái hoạt động và
    liệt kê nhóm/kênh dùng chung (`common_limit > 0`, chỉ với người dùng).
    """
    if isinstance(target, str) and re.fullmatch(r"-?\d{1,19}", target.strip()):
        target = int(target.strip())
    try:
        entity = await client.get_entity(target)
    except Exception as exc:
        raise RuntimeError(
            f"Không tra được '{target}' ({type(exc).__name__}: {exc}).\n"
            "      Kiểm tra username/ID, hoặc tài khoản chưa từng tương tác với "
            "đối tượng này."
        )
    if isinstance(entity, User):
        kind = "bot" if getattr(entity, "bot", False) else "user"
    elif getattr(entity, "broadcast", False):
        kind = "channel"
    else:
        kind = "group"

    title = tl_utils.get_display_name(entity) or getattr(entity, "title", "") or ""
    about = None
    subscribers = members = None
    verified = bool(getattr(entity, "verified", False))
    full_username = None
    extras: dict = {}
    if sensitive_profile:
        extras.update(phone="", common_chats_count=None, common_groups=[], last_seen="")
    peer_type = _peer_type(entity)
    if peer_type:
        extras["peer_type"] = peer_type
    try:
        if isinstance(entity, User):
            full = await client(functions.users.GetFullUserRequest(id=entity))
            fu = full.full_user
            about = getattr(fu, "about", None)
            verified = verified or bool(getattr(fu, "verified", False))
            full_username = getattr(fu, "username", None)
            if sensitive_profile:
                # Telegram chỉ trả số điện thoại khi là danh bạ hoặc họ để công khai.
                extras["phone"] = getattr(entity, "phone", None) or getattr(fu, "phone", None)
                extras["common_chats_count"] = getattr(fu, "common_chats_count", None)
            extras["bot_commands"] = [
                {"command": getattr(c, "command", "") or "",
                 "description": getattr(c, "description", "") or ""}
                for c in (getattr(getattr(fu, "bot_info", None), "commands", None) or [])
                if getattr(c, "command", "")
            ]
            if sensitive_profile and common_limit:
                try:
                    common = await client(functions.messages.GetCommonChatsRequest(
                        user_id=entity.id, max_id=0, limit=common_limit))
                    extras["common_groups"] = [_chat_row(c) for c in common.chats]
                except Exception as exc:
                    print(f"    ! Không lấy được nhóm chung: {type(exc).__name__}: {exc}")
        elif isinstance(entity, Channel):
            full = await client(functions.channels.GetFullChannelRequest(channel=entity))
            chat = full.full_chat
            about = getattr(chat, "about", None)
            verified = verified or bool(getattr(chat, "verified", False))
            full_username = getattr(chat, "username", None)
            count = getattr(chat, "participants_count", None)
            if kind == "channel":
                subscribers = count
            else:
                members = count
        else:                                   # Chat: group cơ bản
            full = await client(functions.messages.GetFullChatRequest(chat_id=entity.id))
            chat = full.full_chat
            about = getattr(chat, "about", None)
            members = getattr(chat, "participants_count", None)
    except Exception as exc:
        print(f"    ! Không lấy được thông tin mở rộng: {type(exc).__name__}: {exc}")

    created = getattr(entity, "date", None)
    extras["created_at"] = created.strftime("%Y-%m-%d") if hasattr(created, "strftime") else None
    if sensitive_profile:
        extras["last_seen"] = _status_line(entity)
    extras["usernames"] = _usernames_of(entity)
    extras["lang_code"] = getattr(entity, "lang_code", None)
    for key, attr in (("premium", "premium"), ("scam", "scam"), ("fake", "fake"),
                      ("restricted", "restricted"), ("mutual_contact", "mutual_contact"),
                      ("is_contact", "contact")):
        if getattr(entity, attr, None):
            extras[key] = True

    # `get_entity()` có thể trả về đối tượng "min" (chỉ có id), nên phải lấy
    # username từ full info hoặc từ chính tham số người dùng nhập.
    raw = str(target or "").lstrip("@").strip()
    username = (getattr(entity, "username", None) or full_username
                or (raw if USERNAME_RE.match(raw) else None)
                or str(getattr(entity, "id", target)))
    has_photo = bool(getattr(entity, "photo", None))
    extras["has_photo"] = has_photo
    if save_photo and photo_dir and has_photo:
        try:
            os.makedirs(photo_dir, exist_ok=True)
            path = await client.download_profile_photo(
                entity, file=os.path.join(photo_dir, f"{username}.jpg"))
            if path:
                extras["photo_path"] = path
        except Exception as exc:
            print(f"    ! Không tải được ảnh đại diện: {type(exc).__name__}: {exc}")

    profile = make_profile(
        username,
        kind, source="telethon", title=title, about=about, subscribers=subscribers,
        members=members, account_id=getattr(entity, "id", None), verified=verified,
        is_bot=(kind == "bot"), **extras,
    )
    print(f"  [user] @{profile['username']} — {profile['kind_vi']} (id={profile['account_id']})")

    records: list[dict] = []
    if limit and kind in ("channel", "group"):
        prefer = profile["username"] if USERNAME_RE.match(profile["username"]) else ""
        records = await fetch_history(client, target, limit, prefer_username=prefer)
    return profile, records


async def discover_linked_groups(client, targets) -> list[dict]:
    """Dò group thảo luận của từng kênh/nhóm; trả về các dòng nguồn kiểu `usernames`."""
    rows, seen = [], set()
    for target in targets:
        try:
            entity = await client.get_entity(
                int(target) if isinstance(target, str) and re.fullmatch(r"-?\d{1,19}", target.strip()) else target)
        except Exception as exc:
            print(f"    ! {target}: không truy cập được ({type(exc).__name__})")
            continue
        group = await linked_group_entity(client, entity)
        if group is None:
            print(f"    - {target}: không có group thảo luận công khai")
            continue
        username = (getattr(group, "username", None) or "").lstrip("@")
        key = username.lower() or f"id:{getattr(group, 'id', '')}"
        if key in seen:
            continue
        seen.add(key)
        rows.append({"username": username, "name": getattr(group, "title", "") or username,
                     "kind": "group", "telegram_id": getattr(group, "id", None),
                     "peer_type": "channel", "linked_group_of": str(target),
                     "keywords": [f"group của {str(target).lstrip('@')}"]})
    return rows


async def recommend_channels(client, targets) -> list[dict]:
    """Lấy nguồn tương tự do Telegram gợi ý, không tham gia hay thu tin."""
    rows, seen = [], {}
    for target in targets:
        try:
            entity = await client.get_entity(
                int(target) if isinstance(target, str) and re.fullmatch(r"-?\d{1,19}", target.strip()) else target)
            if not isinstance(entity, Channel) or not getattr(entity, "broadcast", False):
                print(f"    - {target}: không phải kênh, bỏ qua")
                continue
            result = await client(functions.channels.GetChannelRecommendationsRequest(channel=entity))
        except Exception as exc:
            print(f"    ! {target}: không lấy được kênh tương tự ({type(exc).__name__})")
            continue
        target_label = str(target).lstrip("@")
        for chat in result.chats:
            if not isinstance(chat, Channel) or chat.id == entity.id:
                continue
            username = (getattr(chat, "username", None) or "").lstrip("@")
            key = username.lower() or f"id:{chat.id}"
            if key in seen:
                row = seen[key]
                if target_label not in row["similar_to"]:
                    row["similar_to"].append(target_label)
                    row["keywords"].append(f"tương tự {target_label}")
                continue
            row = {"username": username, "name": getattr(chat, "title", "") or username,
                   "kind": "channel" if getattr(chat, "broadcast", False) else "group",
                   "telegram_id": chat.id, "peer_type": "channel",
                   "subscribers": getattr(chat, "participants_count", None) or None,
                   "similar_to": [target_label], "keywords": [f"tương tự {target_label}"]}
            rows.append(row)
            seen[key] = row
    return rows


async def linked_group_entity(client, entity):
    """Group thảo luận gắn với một kênh (linked chat), nếu có và tài khoản truy cập được."""
    if not isinstance(entity, Channel):
        return None
    try:
        full = await client(functions.channels.GetFullChannelRequest(channel=entity))
    except Exception as exc:
        print(f"    [group] không đọc được full info ({type(exc).__name__})")
        return None
    linked = getattr(full.full_chat, "linked_chat_id", None)
    if not linked:
        return None
    try:
        return await client.get_entity(PeerChannel(linked))
    except Exception as exc:
        print(f"    [group] không mở được group liên kết {linked} ({type(exc).__name__})")
        return None


async def fetch_linked_group(client, target, limit: int, parent_label: str,
                             since=None, until=None) -> list[dict]:
    """Lấy tin của group thảo luận thuộc kênh `target`; gắn nhãn để biết group của kênh nào."""
    try:
        entity = await client.get_entity(
            int(target) if isinstance(target, str) and re.fullmatch(r"-?\d{1,19}", target.strip()) else target)
    except Exception:
        return []
    group = await linked_group_entity(client, entity)
    if group is None:
        return []
    try:
        records = await fetch_history(client, group, limit, since=since, until=until)
    except RuntimeError as exc:
        print(f"    ! group của {parent_label}: {exc}")
        return []
    username = getattr(group, "username", None)
    label = username or getattr(group, "title", None) or str(getattr(group, "id", "group"))
    for rec in records:
        rec["channel"] = label
        rec["linked_group_of"] = parent_label
        if username:
            rec["url"] = f"https://t.me/{username}/{rec['message_id']}"
    print(f"    [group] {label}: {len(records)} tin từ group thảo luận của {parent_label}")
    return records


async def search_global(client, keyword: str, limit: int, per_chat: int = 20) -> list[dict]:
    """Tìm kiếm toàn cục theo từ khóa (chỉ trong các chat tài khoản tham gia)."""
    print(f"  [search] toàn cục: '{keyword}'")
    try:
        found = await client(functions.contacts.SearchRequest(q=keyword, limit=limit))
    except Exception as exc:
        raise RuntimeError(
            f"Tìm kiếm thất bại ({type(exc).__name__}: {exc}).\n"
            "      Lưu ý: contacts.Search chỉ tìm trong các chat bạn đã tham gia, "
            "và cần phiên đã đăng nhập."
        )
    chat_names = [getattr(c, "title", None) or getattr(c, "username", "?") for c in found.chats]
    print(f"    tìm thấy {len(chat_names)} chat: {', '.join(chat_names[:8])}"
          f"{' ...' if len(chat_names) > 8 else ''}")
    records: list[dict] = []
    for chat in found.chats:
        if len(records) >= limit:
            break
        try:
            entity = await client.get_entity(chat)
            async for msg in client.iter_messages(entity, limit=per_chat, search=keyword):
                if not msg or msg.action:
                    continue
                records.append(to_record(msg, entity))
        except Exception as exc:
            print(f"    ! bỏ qua {getattr(chat, 'title', chat)}: {type(exc).__name__}")
    # Lưu ý: KHÔNG sắp xếp ở đây — lúc này record chưa có khóa "analysis" nên bản
    # cũ sắp xếp theo scam_score luôn là no-op. Việc sắp xếp được làm trong
    # run_async() SAU khi đã chấm điểm.
    return records[:limit]


async def search_chats(client, keyword: str, limit: int = 20) -> list[dict]:
    """Tìm kênh/nhóm theo từ khoá, trả về username để đưa vào mục [6]."""
    try:
        found = await client(functions.contacts.SearchRequest(q=keyword, limit=limit))
    except Exception as exc:
        print(f"    ! Tìm chat theo từ khoá thất bại: {type(exc).__name__}: {exc}")
        return []
    out: list[dict] = []
    seen: set[str] = set()

    def add(username, name: str, kind: str, count=None, unit: str = "") -> None:
        """Thêm một kết quả; `kind` dùng lại mã của `analyzer.PROFILE_KIND_VI`."""
        username = str(username).strip() if username else None
        if not username or username.lower() in seen:
            return
        seen.add(username.lower())
        out.append({"username": username, "keywords": [keyword], "title": name or "",
                    "name": name or "", "kind": kind,
                    "scale": f"{count} {unit}" if count else ""})

    for chat in found.chats:                    # kênh / nhóm
        add(getattr(chat, "username", None), getattr(chat, "title", "") or "",
            "channel" if getattr(chat, "broadcast", False) else "group",
            getattr(chat, "participants_count", None),
            "người đăng ký" if getattr(chat, "broadcast", False) else "thành viên")
    for user in found.users:                    # người dùng / bot (contacts.Search trả ở đây)
        name = " ".join(x for x in (getattr(user, "first_name", None),
                                    getattr(user, "last_name", None)) if x)
        add(getattr(user, "username", None), name,
            "bot" if getattr(user, "bot", False) else "user")
    print(f"    tìm chat theo '{keyword}': {len(out)} username")
    return out


async def download_media(client, records: list[dict], media_dir: str, do_ocr: bool) -> None:
    """Tải ảnh/video của các bài về máy, tuỳ chọn OCR ảnh."""
    os.makedirs(media_dir, exist_ok=True)
    ok = fail = 0
    for rec in records:
        msg = rec.get("_msg_ref")
        if not msg or not rec["has_media"]:
            continue
        try:
            path = await client.download_media(msg, file=os.path.join(media_dir, rec["message_id"]))
        except Exception as exc:
            fail += 1
            print(f"    ! tải media {rec['message_id']} lỗi: {type(exc).__name__}")
            continue
        if not path:
            continue
        ok += 1
        rec["media_path"] = path
        rec["pipeline_status"]["downloaded"] = True
        print(f"    ↓ {os.path.basename(path)}")
        if do_ocr and path.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
            # Sequential batch processing bounds both workers and local subprocesses.
            await asyncio.to_thread(apply_ocr_record, rec, path)
    print(f"  [media] tải được {ok} file, lỗi {fail} → {media_dir}")






# ---------------------------------------------------------------------------
# Dữ liệu mẫu offline cho --demo  ->  nay nằm ở analyzer.py (dùng chung 2 bản)
# ---------------------------------------------------------------------------
# analyzer.DEMO_ITEMS: 17 bài của 6 kênh (3 kênh kêu gọi/đe doạ + 3 kênh tin tức, cảnh báo).
# Bản API thêm `forwards`/`replies`; bản web (t.me/s) thì không có 2 khóa này.

def demo_posts(limit: int) -> list[dict]:
    return demo_posts_shared(limit, dialect="api")


# ---------------------------------------------------------------------------
# 7. Báo cáo  (phần in dùng chung: analyzer.print_report)
# ---------------------------------------------------------------------------

def report(records: list[dict], sources: list[str] | None = None) -> None:
    """In báo cáo [1]-[5] cho bản API (backend Telethon)."""
    print_report(records, sources,
                 title="BÁO CÁO THU THẬP TELEGRAM QUA API (Telethon)", noun=NOUN_API)


# ---------------------------------------------------------------------------
# 8. Chế độ BOT (--setup-bot / --login-bot) và theo dõi tin nhắn mới (--watch)
# ---------------------------------------------------------------------------

def bot_mode(args) -> bool:
    """Có chạy bằng phiên BOT hay không.

    Dùng phiên bot khi có token bot (tham số `--bot-token`, biến môi trường
    `TG_BOT_TOKEN`, hoặc token đã lưu trong tg_api.json — nhờ vậy sau
    `--setup-bot` chỉ cần `--watch @nhom`), TRỪ KHI người dùng ép phiên người
    dùng bằng `--login` hoặc `--session <tên>` (tên không bắt đầu bằng tg_bot).
    """
    explicit = bool(getattr(args, "bot_token", None) or os.environ.get("TG_BOT_TOKEN"))
    if not (explicit or _read_api_config().get("bot_token")):
        return False
    if getattr(args, "login", False):
        return False
    name = (getattr(args, "session", "") or "").strip()
    if name and not os.path.basename(name).startswith(BOT_SESSION_PREFIX):
        return False
    return True


async def run_setup_bot(api_id: int, api_hash: str, token: str, session: str = "") -> int:
    """--setup-bot: kiểm tra token bot và liệt kê các nhóm/kênh bot đang tham gia."""
    client, err = await open_bot_client(api_id, api_hash, token, session)
    if err:
        print(f"[!] {err}", file=sys.stderr)
        return 2
    me = await client.get_me()
    print(f"[i] Token hợp lệ — bot @{getattr(me, 'username', '') or me.id} (id={me.id})")
    print("    ! Bot CHỈ nhận tin nhắn MỚI kể từ khi được thêm vào nhóm:")
    print("      không đọc được lịch sử cũ và không dùng được --search.")
    print("    ! Thêm bot vào nhóm: mở nhóm → Add members → tìm @username của bot.")
    count = 0
    async for dialog in client.iter_dialogs():
        if dialog.is_group or dialog.is_channel:
            count += 1
            kind = "nhóm" if dialog.is_group else "kênh"
            print(f"    - [{kind}] {dialog.name}  (id={dialog.id})")
    print(f"[i] Bot đang ở {count} nhóm/kênh.")
    if not count:
        print("    Chưa có nhóm nào — thêm bot vào nhóm rồi chạy lại lệnh này.")
    save_credentials(api_id, api_hash, token)      # lưu token để lần sau khỏi nhập
    await client.disconnect()
    return 0


async def run_bot_mode(args) -> int:
    """Nhánh chỉ dùng token bot: --setup-bot <token> và --login-bot --bot-token <token>."""
    missing = _missing()
    if missing:
        return missing
    api_id, api_hash = load_credentials(args)
    if not api_id or not api_hash:
        print("[!] " + credentials_help(), file=sys.stderr)
        return 2
    token = (args.setup_bot or "").strip() or load_bot_token(args)
    if not token:
        print("[!] Thiếu token bot. Dùng: --setup-bot <token> hoặc --bot-token <token>\n"
              "    (token lấy từ @BotFather, dạng 123456789:AAH...).", file=sys.stderr)
        return 2

    if args.setup_bot is not None:
        return await run_setup_bot(api_id, api_hash, token, args.session)

    client, err = await open_bot_client(api_id, api_hash, token, args.session)
    if err:
        print(f"[!] {err}", file=sys.stderr)
        return 2
    me = await client.get_me()
    path = session_path(args.session, bot=True)
    print(f"[i] Đăng nhập bot thành công: @{getattr(me, 'username', '') or me.id}")
    print(f"[i] Phiên lưu tại: {path}.session (loại: {session_kind(path)})")
    save_credentials(api_id, api_hash, token)
    await client.disconnect()
    return 0


def _flush_watch(path, records, backend, pending):
    """Atomically replace the session JSON; commit only the new SQLite batch.

    This also covers records queued behind slow Jev inference. Collection is
    committed without classification, so flushing never makes another paid call.
    """
    payload = json_payload(records, backend, noun=NOUN_API)
    persist_payload(json_payload(pending, backend, noun=NOUN_API),
                    source="watch-flush", classify=False)
    write_private_json(path, payload)


async def run_watch(args, api_id: int, api_hash: str, bot: bool = False) -> int:
    """Treat SIGTERM and SIGINT as one graceful watch cancellation."""
    if (not bot and getattr(args, "watch", None)
            and not any(getattr(args, name, False) for name in
                        ("watch_once", "cycles", "media_dir", "ocr", "jev"))):
        import shlex
        target = shlex.quote(str(args.watch[0]))
        print(f"[i] Để theo dõi bền vững qua lần khởi động lại, dùng: "
              f"python3 main.py watch add {target} --since now && python3 main.py watch run")
    loop = asyncio.get_running_loop()
    previous = {}
    stopped = asyncio.Event()

    try:
        for sig in (signal.SIGINT, signal.SIGTERM):
            handler = signal.getsignal(sig)
            try:
                loop.add_signal_handler(sig, stopped.set)
            except (NotImplementedError, RuntimeError, ValueError):
                # Embedded loops outside the main thread cannot own signals.
                continue
            previous[sig] = handler
        return await _run_watch(args, api_id, api_hash, bot, stopped=stopped)
    finally:
        for sig, handler in previous.items():
            loop.remove_signal_handler(sig)
            signal.signal(sig, handler)


async def _run_watch(args, api_id: int, api_hash: str, bot: bool = False, *, stopped) -> int:
    """--watch: theo dõi tin nhắn MỚI và chấm điểm ngay khi nhận được."""
    if getattr(args, "non_interactive", False):
        client, err = await open_client(api_id, api_hash, interactive=False,
                                      session=args.session, bot=bot)
    elif bot:
        token = load_bot_token(args)
        if not token:
            print("[!] Chế độ bot cần token: --bot-token <token> (hoặc TG_BOT_TOKEN).",
                  file=sys.stderr)
            return 2
        client, err = await open_bot_client(api_id, api_hash, token, args.session)
    else:
        client, err = await open_client(api_id, api_hash, interactive=True,
                                        session=args.session, bot=False)
    if err:
        print(f"[!] {err}", file=sys.stderr)
        return 2

    if args.media_dir:
        os.makedirs(args.media_dir, exist_ok=True)
    collected: list[dict] = []
    targets = list(args.watch or [])
    incremental = bool(getattr(args, "jev", False))
    queue = asyncio.Queue(maxsize=64) if incremental else None
    watch_errors: list[str] = []
    handlers: set[asyncio.Task] = set()
    ocr_slots = asyncio.Semaphore(2)    # per invocation, shared by all event callbacks
    accepting = True
    backend = "telethon-bot" if bot else "telethon-watch"
    flushed = 0
    flush_lock = asyncio.Lock()
    flush_stop = asyncio.Event()

    async def flush():
        nonlocal flushed
        async with flush_lock:
            snapshot = list(collected)
            if len(snapshot) == flushed:
                return
            writing = asyncio.create_task(asyncio.to_thread(
                _flush_watch, args.out, snapshot, backend, snapshot[flushed:]))
            try:
                # Never leave an atomic rewrite racing the final snapshot.
                try:
                    await asyncio.shield(writing)
                except asyncio.CancelledError:
                    await writing
                    raise
                flushed = len(snapshot)
            except Exception:
                if not watch_errors:
                    watch_errors.append("Không hoàn tất lưu định kỳ trong watch")
                    print("[!] Lưu watch có lỗi; sẽ thử lại ở lần lưu tiếp theo.", file=sys.stderr)

    async def flush_periodically():
        while not flush_stop.is_set():
            try:
                await asyncio.wait_for(flush_stop.wait(), WATCH_FLUSH_INTERVAL_SECONDS)
            except asyncio.TimeoutError:
                await flush()

    flusher = asyncio.create_task(flush_periodically())

    async def _consume():
        # One sequential writer/inference worker. HTTP runs off the event loop;
        # queue backpressure and a shared invocation budget bound pending work.
        while True:
            rec = await queue.get()
            try:
                if rec is None:
                    return
                try:
                    payload = json_payload([rec], "telethon-bot" if bot else "telethon-watch",
                                           noun=NOUN_API, extra={"watch_incremental": True})
                    await asyncio.to_thread(persist_payload, payload, source="watch-event",
                                            classify=not watch_errors)
                except Exception:
                    if not watch_errors:
                        watch_errors.append("Không hoàn tất lưu/phân loại Jev trong watch")
                        print("[!] Watch/Jev có lỗi; ngừng gọi Jev, vẫn lưu các tin tiếp theo.",
                              file=sys.stderr)
            finally:
                queue.task_done()

    worker = asyncio.create_task(_consume()) if incremental else None

    async def _process_new(event):
        msg = event.message
        try:
            rec = to_record(msg, event.chat)
        except Exception as exc:
            print(f"    ! bỏ qua tin {getattr(msg, 'id', '?')}: {type(exc).__name__}")
            return
        if args.media_dir and rec["has_media"]:
            path = None
            try:
                path = await client.download_media(
                    msg, file=os.path.join(args.media_dir, rec["message_id"]))
            except Exception as exc:
                print(f"    ! tải media lỗi: {type(exc).__name__}")
            if path:
                rec["media_path"] = path
                rec["pipeline_status"]["downloaded"] = True
                if args.ocr and path.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
                    async with ocr_slots:
                        task = asyncio.create_task(asyncio.to_thread(apply_ocr_record, rec, path))
                        try:
                            await asyncio.shield(task)
                        except asyncio.CancelledError:
                            # Cancelling an await cannot stop a running thread.
                            # Keep its slot until completion, including shutdown.
                            await task
                            raise
        rec["analysis"] = analyze(rec, ocr_text=rec.get("ocr_text", ""))
        collected.append(rec)
        if queue is not None and not worker.done():
            await queue.put(rec)
        elif queue is not None and not watch_errors:
            watch_errors.append("Worker watch/Jev đã dừng bất thường")
        if len(collected) - flushed >= WATCH_FLUSH_MESSAGES:
            await flush()
        a = rec["analysis"]
        print(f"  [{analysis_score(a):>3}/100 | {a['level']:<10}] "
              f"@{rec['channel']}/{rec['message_id']}  {analysis_category_vi(a) or '—'}")
        snippet = " ".join((rec.get("text") or "").split())[:120]
        if snippet:
            print(f"        {snippet}")
        if args.cycles and len(collected) >= args.cycles:
            print(f"[i] Đã nhận đủ {args.cycles} tin — dừng theo --cycles.")
            asyncio.ensure_future(client.disconnect())

    @client.on(events.NewMessage(chats=targets or None))
    async def _on_new(event):
        if not accepting:
            return
        task = asyncio.current_task()
        handlers.add(task)
        try:
            await _process_new(event)
        finally:
            handlers.discard(task)

    print(f"[i] Chế độ: {'BOT' if bot else 'TÀI KHOẢN NGƯỜI DÙNG'}"
          f"{' | phiên ' + os.path.basename(session_path(args.session, bot=bot)) if args.session else ''}")
    if targets:
        print(f"[i] Đang theo dõi: {', '.join(targets)}")
    else:
        print("[i] Không truyền --watch → theo dõi MỌI hội thoại mà tài khoản/bot thấy.")
    if bot:
        print("[!] Bot chỉ nhận tin MỚI trong nhóm bot đã được thêm; không đọc được lịch sử cũ.")
    interrupted = False

    async def wait_disconnected():
        try:
            await client.run_until_disconnected()
        except KeyboardInterrupt:
            # Keep an interrupt inside the monitored task from escaping the loop
            # before the watch can run its own flush and cleanup.
            raise asyncio.CancelledError() from None

    disconnected = asyncio.create_task(wait_disconnected())
    stop_requested = asyncio.create_task(stopped.wait())
    try:
        if args.watch_once:
            print(f"[i] Chờ tối đa {args.interval}s rồi thoát (--watch-once).")
        else:
            print("[i] Theo dõi liên tục — nhấn Ctrl+C để dừng.")
        done, _ = await asyncio.wait((disconnected, stop_requested),
                                    timeout=args.interval if args.watch_once else None,
                                    return_when=asyncio.FIRST_COMPLETED)
        if stop_requested in done:
            raise asyncio.CancelledError()
        if disconnected in done:
            await disconnected
        else:
            print("[i] Hết thời gian chờ.")
    except (KeyboardInterrupt, asyncio.CancelledError):
        interrupted = True
        print("\n[i] Đã dừng theo dõi; đang lưu nốt các tin đã nhận.")
    finally:
        accepting = False
        disconnected.cancel()
        stop_requested.cancel()
        await asyncio.gather(disconnected, stop_requested, return_exceptions=True)
        if interrupted:
            # Save accepted messages before waiting for media/inference cleanup;
            # that work can outlast the dashboard's cancellation grace period.
            await flush()
        try:
            await client.disconnect()
        except Exception:
            pass
        if worker is not None:
            # Finish accepted callbacks before the sentinel, otherwise a full
            # queue could strand an event behind an already stopped worker.
            pending = [task for task in handlers if not task.done()]
            if pending:
                callbacks = asyncio.gather(*pending, return_exceptions=True)
                done, _ = await asyncio.wait((callbacks, worker),
                                             return_when=asyncio.FIRST_COMPLETED)
                if worker in done and not callbacks.done():
                    callbacks.cancel()
                await asyncio.gather(callbacks, return_exceptions=True)
            drain = asyncio.create_task(queue.join())
            done, _ = await asyncio.wait((drain, worker), return_when=asyncio.FIRST_COMPLETED)
            if worker in done:
                if not watch_errors:
                    watch_errors.append("Worker watch/Jev đã dừng bất thường")
                drain.cancel()
                await asyncio.gather(drain, return_exceptions=True)
                # Preserve all collected records in the final snapshot even if
                # a cancelled/dead worker left queued items unprocessed.
                while not queue.empty():
                    queue.get_nowait()
                    queue.task_done()
            else:
                await drain
                await queue.put(None)
            result = (await asyncio.gather(worker, return_exceptions=True))[0]
            if isinstance(result, BaseException) and not watch_errors:
                watch_errors.append("Worker watch/Jev đã dừng bất thường")
        else:
            # OCR callbacks may still be finishing after the Telegram disconnect.
            pending = [task for task in handlers if not task.done()]
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
        flush_stop.set()
        await flusher

    if not collected:
        print("[i] Không nhận được tin nhắn mới nào.")
        return 130 if interrupted else 0
    out = write_json(args.out, collected, "telethon-bot" if bot else "telethon-watch",
                     noun=NOUN_API, classify=not incremental)
    if args.no_report:
        print_history(out)
    else:
        report(out, [f"theo dõi {', '.join(targets) or 'mọi hội thoại'}"])
    if watch_errors:
        print(f"[!] {watch_errors[0]}; JSON/SQLite đã lưu vẫn giữ nguyên.", file=sys.stderr)
        return 130 if interrupted else 1
    return 130 if interrupted else 0


# ---------------------------------------------------------------------------
# 9. main
# ---------------------------------------------------------------------------

async def run_async(args) -> int:
    missing = _missing()
    if missing:
        return missing

    api_id, api_hash = load_credentials(args)
    if not api_id or not api_hash:
        print("[!] " + credentials_help(), file=sys.stderr)
        return 2

    is_bot = bot_mode(args)

    if args.watch:
        return await run_watch(args, api_id, api_hash, bot=is_bot)

    if getattr(args, "non_interactive", False):
        client, err = await open_client(api_id, api_hash, interactive=False,
                                      session=args.session, bot=is_bot)
    elif is_bot:
        token = load_bot_token(args)
        if not token:
            print("[!] Chế độ bot cần --bot-token <token>.", file=sys.stderr)
            return 2
        client, err = await open_bot_client(api_id, api_hash, token, args.session)
    else:
        client, err = await open_client(api_id, api_hash, interactive=True,
                                        session=args.session, bot=False)
    if err:
        print(f"[!] {err}", file=sys.stderr)
        if not err.startswith(SESSION_BUSY):
            print("     (Thiếu api_id/api_hash? Chạy --login trước.)", file=sys.stderr)
        return 2

    if getattr(args, "linked_groups_only", False):
        try:
            rows = await discover_linked_groups(client, args.channel or [])
        finally:
            await client.disconnect()
        write_json(args.out, [], "telethon", noun="nguồn",
                   extra={"usernames": rows, "source": "linked-groups"})
        print(f"[i] Tìm thấy {len(rows)} group thảo luận từ {len(args.channel or [])} kênh/nhóm.")
        return 0

    if getattr(args, "similar_channels_only", False):
        try:
            rows = await recommend_channels(client, args.channel or [])
        finally:
            await client.disconnect()
        write_json(args.out, [], "telethon", noun="nguồn",
                   extra={"usernames": rows, "source": "similar-channels"})
        print(f"[i] Telegram gợi ý {len(rows)} kênh tương tự từ {len(args.channel or [])} kênh.")
        return 0

    records: list[dict] = []
    profiles: list[dict] = []
    sources: list[str] = []
    author_mode = getattr(args, "author_messages_only", False)
    author_extra = {}
    if author_mode:
        try:
            records = await collect_author_messages(client, args)
        except Exception as exc:
            print(f"[!] {exc}", file=sys.stderr)
            await client.disconnect()
            return 2
        sources.append(f"tin của @{args.author_username} trong {args.author_group_count} nhóm")
        author_extra = {"source": "author-messages", "author": f"@{args.author_username}"}

    me = await client.get_me() if not author_mode else None
    kind = "BOT" if is_bot else "TÀI KHOẢN NGƯỜI DÙNG"
    if not author_mode:
        print(f"[i] Đăng nhập: {getattr(me, 'first_name', '') or 'bot'} "
              f"(@{getattr(me, 'username', '') or getattr(me, 'id', '')})  — loại phiên: {kind}")

    if not author_mode and (args.login or args.login_bot):
        path = session_path(args.session, bot=is_bot)
        print(f"[i] Phiên đã sẵn sàng: {path}.session (loại: {session_kind(path)})")
        if is_bot:
            save_credentials(api_id, api_hash, load_bot_token(args))
        else:
            save_credentials(api_id, api_hash)
        await client.disconnect()
        return 0

    since, until = getattr(args, "since_dt", None), getattr(args, "until_dt", None)
    if args.media_dir:
        os.makedirs(args.media_dir, exist_ok=True)

    for target in (args.user or []) if not author_mode else []:
        try:
            profile, found = await lookup_entity(
                client, target, args.limit,
                photo_dir="" if getattr(args, "no_photo", False) else getattr(args, "photo_dir", str(PROFILE_PHOTOS_DIR)),
                common_limit=getattr(args, "common_limit", 20),
                sensitive_profile=getattr(args, "sensitive_profile", False))
        except RuntimeError as exc:
            print(f"    ! {exc}")
            continue
        profiles.append(profile)
        sources.append(f"tra cứu @{profile['username']}")
        records += found

    for target in (args.channel or []) if not author_mode else []:
        sources.append(f"kênh/nhóm {target}")
        try:
            records += await fetch_history(client, target, args.limit, since=since, until=until)
            if not getattr(args, "no_source_profile", False):
                try:
                    profile, _ = await lookup_entity(client, target, 0, photo_dir="", save_photo=False)
                    profiles.append({**profile, "source_profile": True})
                except Exception as exc:
                    print(f"    ! {target}: không lấy được mô tả nguồn ({type(exc).__name__}: {exc})")
            if getattr(args, "include_linked_groups", False):
                extra = await fetch_linked_group(client, target, args.limit, str(target),
                                                 since=since, until=until)
                if extra:
                    sources.append(f"group của {target}")
                    records += extra
        except RuntimeError as exc:
            print(f"    ! {exc}")

    if is_bot and args.search:
        print("    ! Bot không dùng được tìm kiếm toàn cục (--search) — bỏ qua.")
    else:
        for kw in (args.search or []) if not author_mode else []:
            sources.append(f"tìm kiếm '{kw}'")
            try:
                records += await search_global(client, kw, args.limit)
            except RuntimeError as exc:
                print(f"    ! {exc}")

    extra_usernames: list[dict] = []
    for kw in (args.keyword or []) if not author_mode else []:
        sources.append(f"từ khoá '{kw}'")
        if is_bot:
            print("    ! Bot không dùng được tìm chat theo từ khoá — chỉ xét các bài đã lấy.")
        else:
            extra_usernames += await search_chats(client, kw, args.limit)

    records = trim_range(records, since, until)

    # Message IDs are scoped to a typed Telegram peer, not just its raw ID.
    unique: dict[tuple, dict] = {}
    for rec in records:
        key = (("peer", rec["peer_type"], str(rec["chat_id"]), str(rec["message_id"]))
               if rec.get("peer_type") and rec.get("chat_id") is not None
               else ("username", str(rec["channel"]).lower(), str(rec["message_id"])))
        unique.setdefault(key, rec)
    records = list(unique.values())

    for rec in records:                       # chấm điểm (chưa có OCR)
        rec["analysis"] = analyze(rec)

    if args.media_dir:
        await download_media(client, records, args.media_dir, args.ocr)

    await client.disconnect()

    for profile in profiles:                  # in lại kèm thống kê điểm
        if not profile.get("source_profile"):
            print_profile(profile, records, noun=NOUN_API)

    kw_payload = (username_payload(records, args.keyword, extra_usernames=extra_usernames)
                  if args.keyword else None)
    extra = {**({"profiles": profiles} if profiles else {}), **(kw_payload or {}), **author_extra}

    if not records:
        if profiles or extra_usernames or author_mode:
            if kw_payload:
                print_username_payload(kw_payload, noun=NOUN_API)
            write_json(args.out, [], "telethon-bot" if is_bot else "telethon",
                       noun=NOUN_API, extra=extra)
            return 0
        print("[!] Không thu thập được bài đăng nào.")
        return 1

    # Sắp xếp SAU khi đã chấm điểm: bản cũ sắp xếp trong search_global() lúc
    # record còn chưa có khóa "analysis" nên thực chất không sắp xếp gì cả.
    records.sort(key=lambda r: -analysis_score(r.get("analysis") or {}))
    out = write_json(args.out, records, "telethon-bot" if is_bot else "telethon",
                     noun=NOUN_API, extra=extra or None)
    if args.no_report:
        print_history(out, sources)
    else:
        report(out, sources)
    if kw_payload:
        print_username_payload(kw_payload, noun=NOUN_API)
    return 0


def _main() -> int:
    p = argparse.ArgumentParser(
        description="Demo thu thập bài đăng Telegram qua API (Telethon) + chấm mức kêu gọi hành vi phạm pháp.",
        formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    p.add_argument("--demo", action="store_true",
                   help="chạy dữ liệu mẫu offline (không cần api_id/api_hash)")
    p.add_argument("--login", action="store_true",
                   help="đăng nhập một lần bằng số điện thoại rồi lưu phiên")
    p.add_argument("--login-bot", action="store_true",
                   help="đăng nhập bằng token bot rồi lưu phiên (không cần số điện thoại)")
    p.add_argument("--setup-bot", nargs="?", const="", metavar="TOKEN",
                   help="kiểm tra token bot + liệt kê nhóm/kênh bot đang ở (bỏ trống TOKEN "
                        "thì lấy token đã lưu)")
    p.add_argument("--bot-token", metavar="TOKEN",
                   help="token bot từ @BotFather (hoặc đặt biến môi trường TG_BOT_TOKEN)")
    p.add_argument("--session", metavar="TÊN",
                   help="chọn phiên: bỏ trống → tg_session.session; 'tk-phu' → "
                        "tg_session_tk-phu.session; với bot → tg_bot_<tên>.session")
    p.add_argument("--non-interactive", action="store_true",
                   help="chỉ dùng phiên đã đăng nhập; không hỏi OTP hay tạo đăng nhập mới")
    p.add_argument("--api-id", type=int, help="api_id lấy từ my.telegram.org")
    p.add_argument("--api-hash", help="api_hash lấy từ my.telegram.org")
    p.add_argument("--channel", action="append", metavar="@KENH",
                   help="kênh công khai / group kín / ID (lặp lại được)")
    p.add_argument("--include-linked-groups", action="store_true",
                   help="lấy thêm tin của group thảo luận gắn với từng --channel (nếu có và truy cập được)")
    p.add_argument("--no-source-profile", action="store_true",
                   help="không lưu mô tả kênh/nhóm khi thu thập bài đăng")
    discovery = p.add_mutually_exclusive_group()
    discovery.add_argument("--linked-groups-only", action="store_true",
                   help="chỉ dò group thảo luận của các --channel rồi ghi danh sách nguồn (không lấy tin)")
    discovery.add_argument("--similar-channels-only", action="store_true",
                   help="Chỉ lấy danh sách kênh tương tự do Telegram gợi ý cho các --channel "
                        "(không thu tin, không tham gia)")
    discovery.add_argument("--author-messages-only", action="store_true",
                   help="tìm tin của một người trong các nhóm đã thu thập vào DB")
    p.add_argument("--author-user", help="username hoặc ID số của người cần tra tin")
    p.add_argument("--author-limit", type=int, default=100,
                   help="số tin mỗi nhóm khi tìm theo người gửi (1..500, mặc định 100)")
    p.add_argument("--author-source", action="append", metavar="SOURCE",
                   help="username hoặc ID nguồn công khai cần quét thêm, không cần tham gia "
                        "(lặp lại hoặc phân cách dấu phẩy, tối đa 20 nguồn)")
    p.add_argument("--user", action="append", metavar="USERNAME",
                   help="tra cứu thông tin một tài khoản/kênh/nhóm theo username hoặc ID "
                        "(lặp lại được); kênh/nhóm còn được lấy luôn tin gần đây")
    p.add_argument("--search", action="append", metavar="TUKHOA",
                   help="tìm kiếm toàn cục theo từ khóa (trong các chat đã tham gia)")
    p.add_argument("--keyword", action="append", metavar="TUKHOA",
                   help="nhập từ khoá rồi liệt kê username có thể liên quan (mục [6]); "
                        "với tài khoản người dùng còn tìm chat theo từ khoá đó (lặp lại được)")
    p.add_argument("--media-dir", metavar="DIR",
                   help="tải ảnh/video về thư mục này")
    p.add_argument("--ocr", action="store_true",
                   help="OCR cục bộ ảnh đã tải (cần --media-dir, Tesseract vie+eng và "
                        "FFmpeg/FFprobe); không tự tải model, chấm lại điểm")
    p.add_argument("--watch", action="append", metavar="@KENH/NHOM",
                   help="theo dõi trực tiếp/ngắn hạn tin MỚI; dài hạn dùng main.py watch (lặp lại được)")
    p.add_argument("--watch-once", action="store_true",
                   help="chờ tối đa --interval giây rồi thoát, không theo dõi mãi")
    p.add_argument("--interval", type=int, default=60,
                   help="số giây chờ ở chế độ --watch-once (mặc định 60)")
    p.add_argument("--cycles", type=int, default=0,
                   help="dừng sau khi nhận đủ N tin nhắn mới (0 = chạy mãi)")
    p.add_argument("--limit", type=int, default=30, help="số bài tối đa mỗi nguồn (mặc định 30)")
    p.add_argument("--since", metavar="NGÀY",
                   help="chỉ lấy tin từ mốc này: YYYY-MM-DD (đầu ngày, giờ địa phương) "
                        "hoặc mốc ISO 8601; bỏ trống = lấy tin mới nhất")
    p.add_argument("--until", metavar="NGÀY",
                   help="chỉ lấy tin trước mốc này: YYYY-MM-DD (hết ngày, giờ địa phương) "
                        "hoặc mốc ISO 8601 (loại trừ)")
    p.add_argument("--out", default=json_path("posts_api.json"),
                   help="file JSON kết quả (tên trần ⇒ nằm trong json_folder/)")
    p.add_argument("--photo-dir", default=str(PROFILE_PHOTOS_DIR), metavar="DIR",
                   help="thư mục lưu ảnh đại diện tải về khi tra --user (mặc định "
                        "media/profile_photos; dùng --no-photo để không tải)")
    p.add_argument("--no-photo", action="store_true", help="không tải ảnh đại diện")
    p.add_argument("--sensitive-profile", action="store_true",
                   help="thu thập số điện thoại, nhóm chung và trạng thái truy cập lần cuối; "
                        "cần có cơ sở pháp lý (mặc định tắt)")
    p.add_argument("--common-limit", type=int, default=20, metavar="N",
                   help="số nhóm/kênh dùng chung tối đa khi có --sensitive-profile (0 = bỏ qua)")
    p.add_argument("--no-report", action="store_true",
                   help="chỉ IN DANH SÁCH tin nhắn đã crawl, không in báo cáo thống kê")
    p.add_argument("--report", metavar="JSON", help="chỉ in báo cáo từ file JSON đã lưu")
    add_storage_arguments(p, collection=True)
    args = p.parse_args()
    if args.report and (args.since or args.until):
        p.error("--since/--until chỉ dùng khi thu thập, không dùng với --report")
    try:
        args.since_dt, args.until_dt = parse_range(args.since, args.until)
    except ValueError as exc:
        p.error(str(exc))
    if args.non_interactive and (args.login or args.login_bot or args.setup_bot is not None):
        p.error("--non-interactive không đi cùng --login, --login-bot hay --setup-bot")
    if args.ocr:
        if not args.media_dir:
            p.error("--ocr cần --media-dir để OCR ảnh đã tải")
        if args.demo or args.report or args.login or args.login_bot or args.setup_bot is not None:
            p.error("--ocr không đi cùng --demo, --report, --login, --login-bot hay --setup-bot")
        if not any((args.channel, args.user, args.search, args.watch)):
            p.error("--ocr cần nguồn tin nhắn: --channel, --user, --search hoặc --watch")
        try:
            _ocr_engine().preflight()
        except Exception as exc:
            print(f"[!] OCR cục bộ chưa sẵn sàng ({_ocr_error_code(exc)}). "
                  "Cần Tesseract, dữ liệu vie+eng và FFmpeg/FFprobe đã cài trên máy; "
                  "không tự tải hay dùng OCR thay thế.", file=sys.stderr)
            return 2
    configure_storage(args, tool="demo_telegram_api")
    # Mọi file .json đi vào json_folder/ (trừ khi người dùng ghi đường dẫn có '/')
    args.out = json_path(args.out)

    if args.report:
        args.report = resolve_json(args.report)
        try:
            with open(args.report, encoding="utf-8") as fh:
                payload = json.load(fh)
        except OSError as exc:
            print(f"[!] Không đọc được {args.report}: {exc}", file=sys.stderr)
            return 2
        records = payload.get("posts", []) if isinstance(payload, dict) else payload
        profiles = (payload.get("profiles") or []) if isinstance(payload, dict) else []
        for profile in profiles:
            if not profile.get("source_profile"):
                print_profile(profile, records, noun=NOUN_API)
        stored_usernames = payload.get("usernames") if isinstance(payload, dict) else None
        if args.keyword:
            print_username_payload(username_payload(records, args.keyword), noun=NOUN_API)
        elif stored_usernames:
            print_username_section(stored_usernames, payload.get("keywords"),
                                   payload.get("invite_links"), noun=NOUN_API)
        if not records:
            if profiles or stored_usernames or args.keyword:
                return 0
            print(f"[!] Không có bài đăng nào trong {args.report}", file=sys.stderr)
            return 1
        report(records, [args.report])
        return 0

    if args.setup_bot is not None or args.login_bot:
        return asyncio.run(run_bot_mode(args))

    if not any([args.demo, args.channel, args.search, args.login, args.watch, args.user,
                args.keyword, args.author_messages_only]):
        args.demo = True      # không chọn nguồn nào -> chạy dữ liệu mẫu offline

    if args.demo:
        records = trim_range(demo_posts(args.limit), getattr(args, "since_dt", None),
                             getattr(args, "until_dt", None))
        for rec in records:
            rec["analysis"] = analyze(rec)
        kw_payload = username_payload(records, args.keyword) if args.keyword else None
        out = write_json(args.out, records, "demo (offline)", noun=NOUN_WEB, extra=kw_payload)
        if args.no_report:
            print_history(out, ["dữ liệu mẫu offline (không cần API)"])
        else:
            report(out, ["dữ liệu mẫu offline (không cần API)"])
        if kw_payload:
            print_username_payload(kw_payload, noun=NOUN_WEB)
        return 0

    return asyncio.run(run_async(args))


def main() -> int:
    try:
        return _main()
    except RuntimeError as exc:
        print(f"[!] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
