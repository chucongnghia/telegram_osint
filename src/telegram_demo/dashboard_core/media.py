"""Local media libraries and public Telegram attachment previews."""
from __future__ import annotations

import hashlib
import os
import re
import sqlite3
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from contextlib import suppress
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

from ..message_parts import message_kinds
from ..vision_translations import merge_analyses

from .common import (
    DashboardError,
    IMAGE_OCR_TYPES,
    IMAGE_TYPES,
    MEDIA_TYPES,
    VIDEO_TYPES,
    _integer,
    _public_value,
    _safe_url,
    _text,
)


_CDN_VIDEO = re.compile(r'<video[^>]+src="(https://cdn\d?\.telesco\.pe/[^"]+\.mp4[^"]*)"')

_CDN_IMAGE = re.compile(r'(https://cdn\d?\.telesco\.pe/file/[^"\'\s<>()]+\.(?:jpg|jpeg|png)[^"\'\s<>()]*)')

_PHOTO_ELEMENT = re.compile(r'<(?:a|div)\b[^>]*\bclass=["\'][^"\']*\btgme_widget_message_photo_wrap\b[^"\']*["\'][^>]*>', re.I)


def _preview_name(url: str, suffix: str) -> str:
    return hashlib.sha256(url.encode("utf-8")).hexdigest()[:32] + suffix


class MediaMixin:
    @staticmethod
    def _message_attachment(conn, message_id, kind=None):
        from .. import dashboard_service as ds

        _integer(message_id, "message_id", 1, 2**62)
        if kind is not None and kind not in ("image", "video"):
            raise DashboardError("part_type chỉ nhận image hoặc video.")
        row = conn.execute("SELECT url,record_json FROM messages WHERE id=?", (message_id,)).fetchone()
        if row is None:
            raise DashboardError("Không tìm thấy tin nhắn.", "not_found", 404)
        kinds = message_kinds(ds._json(row["record_json"], {}))
        if not kinds or (kind is not None and kind not in kinds):
            raise DashboardError("Tin nhắn không khai báo phần ảnh/video đã chọn.", "no_media", 404)
        selected = kind or ("video" if "video" in kinds else "image")
        page = _safe_url(row["url"])
        parsed = urlsplit(page) if page else None
        if not parsed or not re.fullmatch(r"/[A-Za-z][A-Za-z0-9_]{0,31}/[1-9][0-9]*/?", parsed.path):
            raise DashboardError("Chỉ trích xuất bài Telegram công khai có liên kết tới đúng tin nhắn.", "media_unavailable", 404)
        page = "https://t.me" + parsed.path.rstrip("/")
        return selected, page

    def _message_preview_path(self, page, kind):
        from .. import dashboard_service as ds

        target = ds.preview_dir() / _preview_name(page, ".mp4" if kind == "video" else ".jpg")
        # Validate parents even before the cache file exists; never download through
        # a symlinked preview directory or replace a cached symlink silently.
        try:
            self.media_path(target.relative_to(ds.MEDIA_DIR).as_posix(), VIDEO_TYPES if kind == "video" else IMAGE_OCR_TYPES)
        except DashboardError as exc:
            if exc.code != "not_found":
                raise
        return target

    def message_media(self, conn, message_id: int, kind=None):
        """Ảnh/video công khai của một tin: tải qua trang embed t.me và cache lại.

        Chỉ nhận URL CDN của Telegram (telesco.pe). Không có file cục bộ thì trả
        404 để giao diện hiện nhãn thay vì bịa nội dung.
        """
        from .. import dashboard_service as ds

        requested = kind
        kind, page = self._message_attachment(conn, message_id, kind)
        target = self._message_preview_path(page, kind)
        result_kind = "photo" if requested is None and kind == "image" else kind
        ref = self._media_ref(target.relative_to(ds.MEDIA_DIR).as_posix(), VIDEO_TYPES if kind == "video" else IMAGE_TYPES)
        if target.is_file() and ref:
            return {"kind": result_kind, "url": ref, "cached": True}
        try:
            html = self._fetch_text(page + "?embed=1", limit=2 * 1024 * 1024, timeout=15)
            source = None
            if kind == "video":
                match = _CDN_VIDEO.search(html)
                source = match.group(1) if match else None
            else:
                # Mixed embeds expose video posters and avatars before photos.
                # Never feed those unrelated images into the image part's OCR.
                for photo in _PHOTO_ELEMENT.finditer(html):
                    match = _CDN_IMAGE.search(photo.group(0))
                    if match:
                        source = match.group(1)
                        break
            if not source:
                raise DashboardError("Không thấy ảnh/video công khai trong bài viết.", "media_unavailable", 404)
            self._download_preview(source, target)
        except DashboardError:
            raise
        except (urllib.error.URLError, OSError, ValueError):
            raise DashboardError("Không tải được ảnh/video từ Telegram.", "media_unavailable", 404) from None
        ref = self._media_ref(target.relative_to(ds.MEDIA_DIR).as_posix(), VIDEO_TYPES if kind == "video" else IMAGE_TYPES)
        if not ref:
            raise DashboardError("Không tải được ảnh/video từ Telegram.", "media_unavailable", 404)
        return {"kind": result_kind, "url": ref, "cached": False}

    @staticmethod
    def _fetch_text(url: str, *, limit: int, timeout: int) -> str:
        request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 Telegram OSINT dashboard"})
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read(limit).decode("utf-8", "replace")

    @staticmethod
    def _download_preview(source: str, target: Path) -> None:
        from .. import dashboard_service as ds

        parsed = urllib.parse.urlparse(source)
        if parsed.scheme != "https" or not parsed.hostname or not parsed.hostname.endswith(".telesco.pe"):
            raise ValueError("unexpected media host")
        suffix = target.suffix.lower()
        limit = 40 * 1024 * 1024 if suffix == ".mp4" else 12 * 1024 * 1024
        ds.preview_dir().mkdir(parents=True, exist_ok=True, mode=0o700)
        request = urllib.request.Request(source, headers={"User-Agent": "Mozilla/5.0 Telegram OSINT dashboard"})
        with urllib.request.urlopen(request, timeout=20) as response:
            data = response.read(limit + 1)
        if not data or len(data) > limit:
            raise ValueError("media too large")
        if suffix == ".mp4":
            if b"ftyp" not in data[:64]:
                raise ValueError("not an mp4")
        elif not (data.startswith(b"\xff\xd8") or data.startswith(b"\x89PNG")):
            raise ValueError("not an image")
        temporary = target.with_name(target.name + ".part")
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, target)
        except BaseException:
            with suppress(OSError):
                os.unlink(temporary)
            raise

    def media_path(self, relative, allowed=None):
        from .. import dashboard_service as ds

        relative = _text(relative, "đường dẫn media", 500, True)
        p = Path(relative)
        if p.is_absolute() or ".." in p.parts or "\\" in relative:
            raise DashboardError("Đường dẫn media không hợp lệ.", "invalid_media", 403)
        target = ds.MEDIA_DIR / p
        try:
            if ds.MEDIA_DIR.is_symlink():
                raise DashboardError("Không cho phép thư mục media là liên kết.", "invalid_media", 403)
            root = ds.MEDIA_DIR.resolve()
            if not target.resolve().is_relative_to(root) or any(x.is_symlink() for x in [target, *target.parents] if x != root and x.is_relative_to(ds.MEDIA_DIR)):
                raise DashboardError("Không cho phép media liên kết ra ngoài.", "invalid_media", 403)
            if not target.is_file() or target.suffix.lower() not in (allowed or MEDIA_TYPES):
                raise DashboardError("Không tìm thấy media được phép.", "not_found", 404)
        except OSError:
            raise DashboardError("Không đọc được media.", "not_found", 404) from None
        return target

    def _media_ref(self, raw, allowed=None):
        from .. import dashboard_service as ds

        if not isinstance(raw, str):
            return None
        try:
            path = Path(raw)
            if path.is_absolute():
                raw = path.relative_to(ds.MEDIA_DIR).as_posix()
            elif raw.startswith("media/"):
                raw = raw[6:]
            target = self.media_path(raw, allowed)
            return "/api/media?path=" + quote(target.relative_to(ds.MEDIA_DIR).as_posix(), safe="")
        except (ValueError, DashboardError):
            return None

    def _media_files(self, allowed):
        from .. import dashboard_service as ds

        files = []
        if ds.MEDIA_DIR.is_dir() and not ds.MEDIA_DIR.is_symlink():
            # At most 200 examined entries, including directories/non-media files;
            # unlike os.walk/sorted(glob), this never materializes an unbounded directory.
            pending, preferred, inspected = [ds.MEDIA_DIR], deque(), 0
            while (preferred or pending) and inspected < 200:
                # Original attachment trees get the bounded page before derived
                # OCR/frame artifacts. Names affect traversal, never attribution.
                directory = preferred.popleft() if preferred else pending.pop()
                try:
                    with os.scandir(directory) as entries:
                        for entry in entries:
                            if inspected >= 200:
                                break
                            inspected += 1
                            if entry.is_symlink():
                                continue
                            if entry.is_dir(follow_symlinks=False):
                                child = Path(entry.path)
                                if child.relative_to(ds.MEDIA_DIR).parts[0] in ("previews", "telegram_downloads"):
                                    preferred.append(child)
                                else:
                                    pending.append(child)
                                continue
                            p = Path(entry.path)
                            if p.suffix.lower() not in allowed:
                                continue
                            try:
                                relative = p.relative_to(ds.MEDIA_DIR).as_posix()
                                valid = self.media_path(relative, allowed)
                                st = valid.stat()
                                files.append({"path": relative, "name": p.name, "size": st.st_size, "modified": datetime.fromtimestamp(st.st_mtime, timezone.utc).isoformat()})
                            except (OSError, DashboardError):
                                continue
                except OSError:
                    continue
        return sorted(files, key=lambda item: item["path"])

    @staticmethod
    def _media_columns(conn, kind):
        """Inspect optional/legacy schemas without migrating the browsing DB."""
        names = ("entities", "messages", f"{kind}_analyses", f"{kind}_classifications")
        columns = {}
        for row in conn.execute("""SELECT s.name AS table_name,p.name AS column_name
                FROM sqlite_master s JOIN pragma_table_info(s.name) p
                WHERE s.type='table' AND s.name IN (?,?,?,?)""", names):
            columns.setdefault(row["table_name"], set()).add(row["column_name"])
        return columns

    @staticmethod
    def _library_relative_path(raw):
        """Normalize only supported path spellings, never search by basename.

        The scanner's allowlist is the authority: this does not resolve arbitrary
        DB paths, inspect extra files, or allow symlink/traversal aliases.
        """
        from .. import dashboard_service as ds

        if not isinstance(raw, str) or not raw or "\\" in raw or any(ord(c) < 32 for c in raw):
            return None
        path = Path(raw)
        if ".." in path.parts:
            return None
        try:
            if path.is_absolute():
                path = path.relative_to(ds.MEDIA_DIR)
            elif path.parts and path.parts[0] == "media":
                path = Path(*path.parts[1:])
        except ValueError:
            return None
        return path.as_posix()

    def _media_library_sources(self, conn, files, kind, columns):
        """Attribute returned files using exact stored paths and entity PKs only.

        History paging is deliberately independent: older linked analyses still
        establish provenance. Queries are batched, not issued once per file.
        The collector's record_json.media_path is its exact downloaded attachment;
        profile photos, derived frames and guessed message/cache names are not.
        """
        from .. import dashboard_service as ds

        linked = {item["path"]: set() for item in files}
        for item in files:
            item["source_ids"] = []
        if (not files or "id" not in columns.get("entities", set())
                or not {"id", "entity_id"} <= columns.get("messages", set())):
            return []
        entity_columns = columns["entities"]
        fields = ["e.id"] + [f"e.{key}" if key in entity_columns else
            ("'unknown' AS kind" if key == "kind" else f"NULL AS {key}")
            for key in ("title", "username", "kind", "telegram_id")]
        projection = ",".join(fields)
        sources = {}

        def attach(raw_path, row):
            path = self._library_relative_path(raw_path)
            if path in linked:
                source = {key: row[key] for key in ("id", "title", "username", "kind", "telegram_id")}
                linked[path].add(source["id"])
                sources[source["id"]] = source

        # One parameter per scanned file (at most 200), not per spelling, keeps
        # even older SQLite variable limits safe. Only candidate rows cross the
        # SQLite/Python boundary; no unrelated message bodies are materialized.
        paths = sorted(linked)
        candidates = """WITH library_paths(path) AS (VALUES """ + ",".join("(?)" for _ in paths) + """),
            candidate_paths(path) AS (
                SELECT path FROM library_paths
                UNION ALL SELECT 'media/' || path FROM library_paths
                UNION ALL SELECT ? || path FROM library_paths
                UNION ALL SELECT './' || path FROM library_paths
                UNION ALL SELECT './media/' || path FROM library_paths) """
        args = [*paths, str(ds.MEDIA_DIR) + "/"]
        table = f"{kind}_analyses"
        if {"source_path", "message_row_id"} <= columns.get(table, set()):
            for row in conn.execute(candidates + f"""SELECT DISTINCT a.source_path,{projection}
                    FROM {table} a JOIN messages m ON m.id=a.message_row_id
                    JOIN entities e ON e.id=m.entity_id
                    WHERE a.source_path IN (SELECT path FROM candidate_paths)""", args):
                attach(row["source_path"], row)
        if "record_json" in columns["messages"]:
            # CASE is lazy: malformed JSON never reaches json_type/json_extract.
            # Old SQLite builds without JSON functions can still use analyses.
            try:
                rows = conn.execute(candidates + f""", attachment_paths AS (
                    SELECT entity_id,CASE WHEN json_valid(record_json) THEN
                        CASE WHEN json_type(record_json,'$.media_path')='text'
                             THEN json_extract(record_json,'$.media_path') END
                        END AS source_path FROM messages)
                    SELECT DISTINCT a.source_path,{projection}
                    FROM attachment_paths a JOIN entities e ON e.id=a.entity_id
                    WHERE a.source_path IN (SELECT path FROM candidate_paths)""", args)
            except sqlite3.OperationalError as exc:
                if not str(exc).startswith("no such function: json_"):
                    raise
            else:
                for row in rows:
                    attach(row["source_path"], row)
        for item in files:
            item["source_ids"] = sorted(linked[item["path"]])
        return [sources[key] for key in sorted(sources)]

    def images(self, conn, analysis_id=None):
        from .. import dashboard_service as ds

        files = self._media_files(IMAGE_OCR_TYPES)
        analyses, classifications = [], []
        columns = self._media_columns(conn, "image")
        if {"id", "status", "source_path", "image_sha256", "created_at", "error_code",
                "media_json", "ocr_json", "vision_json", "evidence_json"} <= columns.get("image_analyses", set()):
            # Include a deep-linked historical row without increasing the recent page.
            selected = _integer(analysis_id, "analysis", 1, 2147483647) if analysis_id is not None else None
            related = "n.image_sha256=a.image_sha256"
            if 'message_row_id' in columns['image_analyses']:
                related += " OR (a.message_row_id IS NOT NULL AND n.message_row_id=a.message_row_id)"
            query = f"""SELECT a.id,a.status,a.source_path,a.image_sha256,a.created_at,a.error_code,
                    a.media_json,a.ocr_json,a.vision_json,a.evidence_json,
                    (SELECT n.id FROM image_analyses n WHERE n.id>a.id AND ({related})
                     ORDER BY n.id DESC LIMIT 1) AS newer_analysis_id
                FROM image_analyses a WHERE a.id IN
                    (SELECT id FROM image_analyses ORDER BY id DESC LIMIT 20) OR a.id=?
                ORDER BY a.id DESC"""
            for row in conn.execute(query, (selected,)):
                raw = dict(row)
                source_ref = self._media_ref(raw["source_path"], IMAGE_TYPES)
                item = {key: raw[key] for key in ("id", "status", "created_at", "error_code")}
                item.update(source_path=unquote(source_ref.split("path=", 1)[1]) if source_ref else None,
                            source_url=source_ref, source_sha256=raw["image_sha256"],
                            media=_public_value(ds._json(raw["media_json"], {})),
                            ocr=_public_value(ds._json(raw["ocr_json"], {})),
                            vision=_public_value(ds._json(raw["vision_json"], {})),
                            evidence=_public_value(ds._json(raw["evidence_json"], {})))
                item['newer_analysis_id'] = raw['newer_analysis_id']
                # Prefer the retained original if the initial source disappeared.
                item['source_url'] = self._media_ref(ds._json(raw['media_json'], {}).get('original_path'), IMAGE_TYPES) or source_ref
                analyses.append(item)
        merge_analyses(conn, 'image', analyses)
        if {"id", "image_analysis_id", "status", "label", "model", "error_code"} <= columns.get("image_classifications", set()):
            classifications = [dict(row) for row in conn.execute("SELECT id,image_analysis_id,status,label,model,error_code FROM image_classifications ORDER BY id DESC LIMIT 100")]
        sources = self._media_library_sources(conn, files, "image", columns)
        from types import SimpleNamespace
        from ..image_pipeline import ImageStore, failed_reanalyses
        failed_count = 0
        if {'id', 'message_row_id', 'image_sha256', 'status', 'error_code', 'vision_json'} <= columns.get('image_analyses', set()):
            try:
                failed_count = len(failed_reanalyses(ImageStore(SimpleNamespace(conn=conn))))
            except sqlite3.OperationalError as exc:
                if not str(exc).startswith('no such function: json_'):
                    raise
                # Browsing remains available on old SQLite builds without JSON.
                failed_count = sum(item['vision'].get('status') == 'error' and not item['newer_analysis_id']
                                   for item in analyses)
        return {"files": files, "analyses": analyses, "classifications": classifications, "sources": sources, "failed_count": failed_count}

    def videos(self, conn):
        from .. import dashboard_service as ds

        files = self._media_files(VIDEO_TYPES)
        columns = self._media_columns(conn, "video")
        analyses, classifications = [], []
        if {"id", "status", "source_path", "video_sha256", "created_at", "error_code",
                "transcript_json", "vision_json", "evidence_json", "media_json"} <= columns.get("video_analyses", set()):
            for row in conn.execute("SELECT id,status,source_path,video_sha256,created_at,error_code,transcript_json,vision_json,evidence_json,media_json FROM video_analyses ORDER BY id DESC LIMIT 20"):
                raw = dict(row)
                media = ds._json(raw["media_json"], {})
                evidence = ds._json(raw["evidence_json"], {})
                source_ref = self._media_ref(raw["source_path"], VIDEO_TYPES)
                source_path = unquote(source_ref.split("path=", 1)[1]) if source_ref else None
                item = {k: raw[k] for k in ("id", "status", "created_at", "error_code")}
                item.update(source_path=source_path, source_sha256=raw["video_sha256"], transcript=_public_value(ds._json(raw["transcript_json"], {})),
                            vision=_public_value(ds._json(raw["vision_json"], {})), evidence=_public_value(evidence),
                            sampling=_public_value(evidence.get("sampling")) if isinstance(evidence, dict) else None, frames=[])
                item["local_ocr"] = _public_value(media.get("local_ocr")) if isinstance(media, dict) else None
                if isinstance(media, dict) and isinstance(media.get("frames"), list):
                    for frame in media["frames"][:60]:
                        if isinstance(frame, dict):
                            url = self._media_ref(frame.get("path"), IMAGE_TYPES)
                            if url:
                                item["frames"].append({"url": url, "timestamp": frame.get("timestamp")})
                analyses.append(item)
        merge_analyses(conn, 'video', analyses)
        if {"id", "video_analysis_id", "status", "label", "model", "error_code"} <= columns.get("video_classifications", set()):
            classifications = [dict(r) for r in conn.execute("SELECT id,video_analysis_id,status,label,model,error_code FROM video_classifications ORDER BY id DESC LIMIT 100")]
        sources = self._media_library_sources(conn, files, "video", columns)
        return {"files": files, "analyses": analyses, "classifications": classifications, "sources": sources}
