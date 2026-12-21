"""Download the photo/video of one Telegram post (optionally its album), using an existing user session."""
from __future__ import annotations

import argparse
import asyncio
from dataclasses import dataclass
import mimetypes
import os
from pathlib import Path
import re
import stat
import sys
from urllib.parse import parse_qsl, urlsplit

from ..paths import MEDIA_DIR


class DownloadError(ValueError):
    """An actionable error safe to display without Telegram credential values."""


@dataclass(frozen=True)
class MessageLink:
    peer: str | int
    message_id: int


def _positive(value: str, maximum: int = 2147483647) -> int:
    if not re.fullmatch(r"[1-9][0-9]*", value) or len(value) > 13:
        raise DownloadError("ID trong link phải là số nguyên dương.")
    number = int(value)
    if number > maximum:
        raise DownloadError("ID trong link vượt giới hạn Telegram.")
    return number


def parse_message_link(url: str) -> MessageLink:
    """Accept post links, never profile/invite/comment links or arbitrary URLs."""
    if not isinstance(url, str) or not url or url != url.strip():
        raise DownloadError("Cần link bài đăng Telegram hợp lệ.")
    if any(c.isspace() or ord(c) < 32 for c in url) or "%" in url or "\\" in url or "#" in url:
        raise DownloadError("Link Telegram có ký tự không được hỗ trợ.")
    if "://" not in url:
        url = "https://" + url
    try:
        parts = urlsplit(url)
        if (parts.scheme not in ("http", "https")
                or parts.netloc.lower() not in ("t.me", "www.t.me", "telegram.me", "www.telegram.me")
                or parts.fragment or parts.username is not None or parts.password is not None):
            raise ValueError
        # 'comment' refers to a different discussion post: never silently fetch the parent.
        query = parse_qsl(parts.query, keep_blank_values=True, strict_parsing=False)
        if any(key not in ("single", "t") for key, _ in query):
            raise DownloadError("Chỉ hỗ trợ link bài đăng; bỏ tham số comment/thread hoặc link thảo luận.")
        segments = parts.path.removeprefix("/").removesuffix("/").split("/")
        preview = segments[0] == "s"
        if preview:
            segments = segments[1:]
            if not segments or segments[0] == "c":
                raise ValueError
        if segments and segments[0] == "c":
            if len(segments) not in (3, 4):
                raise ValueError
            channel = _positive(segments[1], 9999999999)
            if len(segments) == 4:
                _positive(segments[2])
            # Telethon marked channel IDs use an offset, NOT string concatenation.
            return MessageLink(-(1000000000000 + channel), _positive(segments[-1]))
        if len(segments) not in (2, 3):
            raise ValueError
        username = segments[0]
        if username in ("c", "s", "joinchat") or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,31}", username):
            raise ValueError
        if len(segments) == 3:
            _positive(segments[1])
        return MessageLink(username, _positive(segments[-1]))
    except (ValueError, IndexError) as exc:
        if isinstance(exc, DownloadError):
            raise
        raise DownloadError("Dùng link dạng https://t.me/kenh/123 hoặc https://t.me/c/123456/789.") from None


VIDEO_EXTENSIONS = {".mp4", ".m4v", ".mkv", ".webm", ".mov", ".avi", ".mpeg", ".mpg",
                    ".ogv", ".3gp", ".3g2", ".ts", ".mts", ".m2ts", ".wmv", ".flv", ".vob", ".asf"}
IMAGE_MIME_EXTENSIONS = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "image/gif": ".gif"}
ALBUM_LIMIT = 10  # Telegram albums hold at most 10 items.


def _extension(message) -> str:
    extension = getattr(getattr(message, "file", None), "ext", None)
    if isinstance(extension, str) and extension.lower() in VIDEO_EXTENSIONS:
        return extension.lower()
    mime = getattr(message.document, "mime_type", "")
    guessed = mimetypes.guess_extension(mime) if isinstance(mime, str) else None
    return guessed if guessed in VIDEO_EXTENSIONS else ".mp4"


def media_kind(message):
    """Return (kind, extension, expected_size) for a direct photo/image/video, else raise."""
    if (getattr(message, "action", None) is not None
            or getattr(message, "web_preview", None) is not None
            or getattr(getattr(message, "media", None), "webpage", None) is not None):
        raise DownloadError("Bài đăng không có ảnh/video trực tiếp; không tải service message/link preview.")
    document = getattr(message, "document", None)
    if document is not None:
        mime = getattr(document, "mime_type", "")
        mime = mime.lower() if isinstance(mime, str) else ""
        size = getattr(document, "size", None)
        if getattr(message, "video", None) or mime.startswith("video/"):
            return "video", _extension(message), size
        if mime in IMAGE_MIME_EXTENSIONS:
            return "image", IMAGE_MIME_EXTENSIONS[mime], size
        raise DownloadError("Bài đăng có file nhưng không phải ảnh/video (không tải tài liệu khác).")
    if getattr(message, "photo", None) is not None:
        size = getattr(getattr(message, "file", None), "size", None)
        return "image", ".jpg", size
    raise DownloadError("Bài đăng này không có ảnh hoặc video trực tiếp.")


def _remove_own_partial(path: Path, identity: tuple[int, int]) -> None:
    """Remove only the exact regular file this invocation exclusively created."""
    try:
        info = path.lstat()
        if stat.S_ISREG(info.st_mode) and (info.st_dev, info.st_ino) == identity:
            path.unlink()
    except OSError:
        pass


def _protected(message) -> bool:
    return bool(getattr(message, "noforwards", False)
                or getattr(getattr(message, "chat", None), "noforwards", False))


async def _save(client, message, destination: Path, expected) -> None:
    try:
        descriptor = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise DownloadError("File đích đã tồn tại; không ghi đè. Chọn --output-dir khác.") from None
    info = os.fstat(descriptor)
    identity = (info.st_dev, info.st_ino)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            await client.download_media(message, file=stream)
            stream.flush()
            size = os.fstat(stream.fileno()).st_size
        if size <= 0 or type(expected) is int and expected > 0 and size != expected:
            raise DownloadError("File tải không đầy đủ; đã bỏ file chưa hoàn tất, hãy thử lại.")
    except BaseException:
        _remove_own_partial(destination, identity)
        raise


def _output(output_dir: Path, target: MessageLink) -> Path:
    directory = Path(output_dir).expanduser().resolve()
    # parse_message_link restricts public usernames, but keep the helper safe independently.
    if not re.fullmatch(r"[A-Za-z0-9_-]+", str(target.peer)):
        raise DownloadError("Peer không hợp lệ cho tên file đầu ra.")
    return directory


def _destination(directory: Path, target: MessageLink, message_id: int, extension: str) -> Path:
    destination = directory / f"telegram_{target.peer}_{message_id}{extension}"
    assert destination.parent == directory
    return destination


async def download_one(client, target: MessageLink, output_dir: Path) -> Path:
    # One exact message; never scan history, albums, comments or neighbouring posts.
    message = await client.get_messages(target.peer, ids=target.message_id)
    if not message or getattr(message, "id", None) != target.message_id:
        raise DownloadError("Không tìm thấy bài đăng hoặc tài khoản không có quyền xem.")
    media_kind(message)  # Validate before touching protection metadata or the filesystem.
    if _protected(message):
        raise DownloadError("Bài đăng được bảo vệ nội dung; không tải bằng lệnh này.")
    chat = await client.get_entity(target.peer)
    if getattr(chat, "noforwards", False):
        raise DownloadError("Kênh/nhóm được bảo vệ nội dung; không tải bằng lệnh này.")
    _, extension, expected = media_kind(message)
    directory = _output(output_dir, target)
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    destination = _destination(directory, target, target.message_id, extension)
    await _save(client, message, destination, expected)
    return destination


async def download_post(client, target: MessageLink, output_dir: Path, *, album: bool = False):
    """Download one post; with album=True also the other items of the same album (max 10).

    Returns (saved_paths, notes). Album siblings that are unsupported, protected or
    already downloaded are skipped with a note instead of failing the whole post.
    """
    if not album:
        return [await download_one(client, target, output_dir)], []
    message = await client.get_messages(target.peer, ids=target.message_id)
    if not message or getattr(message, "id", None) != target.message_id:
        raise DownloadError("Không tìm thấy bài đăng hoặc tài khoản không có quyền xem.")
    group = getattr(message, "grouped_id", None)
    if not group:
        return [await download_one(client, target, output_dir)], []
    chat = await client.get_entity(target.peer)
    if getattr(chat, "noforwards", False):
        raise DownloadError("Kênh/nhóm được bảo vệ nội dung; không tải bằng lệnh này.")
    # An album is a run of at most 10 consecutive IDs that contains the linked post.
    first = max(1, target.message_id - (ALBUM_LIMIT - 1))
    ids = list(range(first, target.message_id + ALBUM_LIMIT))
    fetched = await client.get_messages(target.peer, ids=ids)
    items = sorted((item for item in (fetched or []) if item is not None
                    and getattr(item, "grouped_id", None) == group), key=lambda item: item.id)[:ALBUM_LIMIT]
    if not any(getattr(item, "id", None) == target.message_id for item in items):
        items = [message]
    directory = _output(output_dir, target)
    saved, notes = [], []
    for item in items:
        try:
            _, extension, expected = media_kind(item)
        except DownloadError:
            notes.append(f"#{item.id}: không phải ảnh/video, bỏ qua")
            continue
        if _protected(item):
            notes.append(f"#{item.id}: được bảo vệ nội dung, bỏ qua")
            continue
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        destination = _destination(directory, target, item.id, extension)
        if os.path.lexists(destination):
            notes.append(f"#{item.id}: đã có {destination.name}, không ghi đè")
            continue
        await _save(client, item, destination, expected)
        saved.append(destination)
    if not saved and not notes:
        raise DownloadError("Album không có ảnh/video trực tiếp để tải.")
    return saved, notes


async def _run(args):
    target = parse_message_link(args.url)
    from . import demo_telegram_api as api
    if api.TelegramClient is None:
        raise DownloadError("Cần Telethon; chạy bằng .venv-api/bin/python main.py download ...")
    api_id, api_hash = api.load_credentials(args)
    if not api_id or not api_hash:
        raise DownloadError("Thiếu Telegram api_id/api_hash; chạy main.py api --login để cấu hình.")
    session = api.session_path(args.session)
    if not Path(session + ".session").is_file():
        raise DownloadError("Chưa có phiên Telegram. Chạy main.py api --login (cùng --session nếu có).")
    client = api.TelegramClient(session, api_id, api_hash)
    try:
        await client.connect()
        if not await client.is_user_authorized():
            raise DownloadError("Phiên hết hạn/chưa đăng nhập; chạy main.py api --login trước.")
        return await download_post(client, target, args.output_dir, album=args.album)
    finally:
        try:
            await client.disconnect()
        except Exception:
            print("[!] Không xác nhận được ngắt kết nối Telegram.", file=sys.stderr)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Tải ảnh/video của một bài đăng Telegram theo link; không quét lịch sử.")
    parser.add_argument("url", help="https://t.me/kenh/123 hoặc https://t.me/c/123456/789")
    parser.add_argument("--output-dir", type=Path, default=MEDIA_DIR / "telegram_downloads",
                        help="thư mục lưu file (mặc định media/telegram_downloads)")
    parser.add_argument("--album", action="store_true",
                        help="tải cả album chứa bài đăng (tối đa 10 ảnh/video)")
    parser.add_argument("--session", default="", help="phiên Telegram đã đăng nhập, ví dụ tk-phu")
    parser.add_argument("--api-id", type=int, help="Telegram api_id; mặc định env/config hiện có")
    parser.add_argument("--api-hash", help="Telegram api_hash; mặc định env/config hiện có")
    args = parser.parse_args(argv)
    try:
        saved, notes = asyncio.run(_run(args))
        for note in notes:
            print(f"[i] {note}")
        for path in saved:
            print(f"[i] Đã tải: {path}")
        print(f"[i] Đã tải {len(saved)} file ảnh/video.")
        return 0
    except DownloadError as exc:
        print(f"[!] {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("[!] Đã dừng tải; file chưa hoàn tất được dọn dẹp.", file=sys.stderr)
        return 130
    except Exception as exc:
        print(f"[!] Không tải được media ({type(exc).__name__}); kiểm tra link, quyền xem, phiên và kết nối.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
