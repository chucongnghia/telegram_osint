"""Validation and CLI argument construction for submitted jobs."""
from __future__ import annotations

import re
import sys
from pathlib import Path

from ..time_range import parse_boundary

from .common import (
    DashboardError,
    IMAGE_OCR_TYPES,
    VIDEO_TYPES,
    _boolean,
    _integer,
    _number_text,
    _text,
)


class JobBuilderMixin:
    @staticmethod
    def _names(raw, field="channels"):
        text = _text(raw, field, 2000, True)
        names = [x.strip().lstrip("@") for x in re.split(r"[,\n]", text) if x.strip()]
        if not 1 <= len(names) <= 20 or any(not (re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,31}", n)
                                                  or re.fullmatch(r"-?\d{1,19}", n)) for n in names):
            raise DashboardError(f"{field}: nhập tối đa 20 username hoặc ID số, phân cách dấu phẩy hoặc xuống dòng.")
        return list(dict.fromkeys(names))

    def build_job(self, kind, database, params, job_id):
        from .. import dashboard_service as ds

        if kind == "watch":
            raise DashboardError("Dùng theo dõi dài hạn: Tạo lượt theo dõi hoặc main.py watch add / watch run.", "unsupported")
        if not isinstance(params, dict):
            raise DashboardError("params phải là object.")
        supported = {
            "collect": {"backend", "channels", "limit", "session", "jev", "jev_limit", "demo",
                        "linked_groups", "since", "until"},
            "linked_groups": {"channels", "session", "backend"},
            "similar_channels": {"channels", "session", "backend"},
            "author_messages": {"author_user", "author_limit", "author_sources", "session"},
            "classify": {"limit", "query", "username", "include_demo", "recheck", "message_ids"},
            "lookup": {"username", "limit", "backend", "session"},
            "search": {"keyword", "limit", "backend", "session"},
            "download": {"url", "session", "album", "library"},
            "video_analyze": {"path", "vision", "language", "model", "interval", "ocr", "ocr_language"},
            "image_analyze": {"path", "ocr_language", "vision", "allow_remote"},
            "message_extract": {"message_id", "part_type", "vision", "language", "model", "interval",
                                "ocr", "ocr_language", "allow_remote"},
            "collect_analyze": {"backend", "channels", "limit", "session", "jev", "jev_limit", "demo",
                                "linked_groups", "since", "until",
                                "analyze_limit", "image", "image_ocr_language", "image_vision",
                                "image_allow_remote", "video", "video_language", "video_model", "video_interval",
                                "video_ocr", "video_ocr_language", "video_vision", "video_allow_remote"},
            "image_translate": {"image_id", "allow_remote"},
            "video_translate": {"video_id", "allow_remote"},
            "image_reanalyze": {"image_id", "allow_remote"},
            "image_reanalyze_failed": {"limit", "allow_remote"},
            "image_classify": {"image_id", "allow_partial", "recheck"},
            "video_classify": {"analysis_id", "allow_partial", "recheck"},
            "content_search": {"message_id", "scopes", "limit", "save", "query", "session", "public_consent"},
            "forward_origins": {"session", "limit"},
            "db_backup": set(),
        }
        if kind not in supported:
            raise DashboardError("Tác vụ chưa được dashboard hỗ trợ; không có thao tác tham gia nhóm.", "unsupported")
        if set(params) - supported[kind]:
            raise DashboardError("params chứa tuỳ chọn không được hỗ trợ.")
        db = self.database_path(database)
        p = dict(params)
        argv, interpreter = [], sys.executable
        output = str(ds.JSON_DIR / f"dashboard_{job_id}.json")
        dbflag = ["--db", str(db)]
        if kind in ("collect", "collect_analyze", "lookup", "search"):
            demo = _boolean(p.setdefault("demo", False), "demo") if kind in ("collect", "collect_analyze") else False
            backend = p.setdefault("backend", "web" if demo else "api")
            if backend not in ("api", "web"):
                raise DashboardError("backend chỉ nhận web hoặc api.")
            if kind == "search" and backend == "web":
                raise DashboardError("Tìm kiếm cần Telegram API và phiên đã đăng nhập.", "unsupported")
            if backend == "api" and not demo:
                p["session"] = self._session(p.get("session", ""))
                candidate = ds.PROJECT_ROOT / ".venv-api" / "bin" / "python"
                if not candidate.is_file():
                    raise DashboardError("Thiếu Python .venv-api; cấu hình môi trường bằng CLI trước.", "dependency", 409)
                interpreter = str(candidate)
            elif p.get("session"):
                _text(p["session"], "session", 100)
            if kind in ("collect", "collect_analyze"):
                p["channels"] = _text(p.get("channels", ""), "channels", 2000, not demo)
                names = self._names(p["channels"]) if p["channels"] else []
                argv = ["api" if backend == "api" else "web", *dbflag, "--out", output, "--no-photo", "--no-report"]
                for name in names:
                    argv += ["--channel", name]
                p["limit"] = _integer(p.get("limit", 20), "limit", 1, 1000)
                p["linked_groups"] = _boolean(p.get("linked_groups", False), "linked_groups")
                argv += ["--limit", str(p["limit"])]
                bounds = {}
                for field in ("since", "until"):
                    raw = p.get(field)
                    if not raw:
                        continue
                    text = _text(raw, field, 40, True)
                    try:
                        bounds[field] = parse_boundary(text, end_of_day=field == "until")
                    except ValueError:
                        raise DashboardError(f"{field}: nhập ngày YYYY-MM-DD hoặc mốc ISO 8601.")
                if len(bounds) == 2 and bounds["since"] >= bounds["until"]:
                    raise DashboardError("Ngày bắt đầu phải trước ngày kết thúc.")
                for field, moment in bounds.items():
                    p[field] = moment.isoformat().replace("+00:00", "Z")
                    argv += [f"--{field}", p[field]]
                if p["linked_groups"]:
                    argv += ["--include-linked-groups"]
                if demo:
                    argv += ["--demo"]
                p["jev"] = _boolean(p.get("jev", False), "jev")
                p["jev_limit"] = _integer(p.get("jev_limit", 10), "jev_limit", 1, 1000)
                if p["jev"]:
                    self._require_jev()
                    argv += ["--jev", "--jev-limit", str(p["jev_limit"])]
                    if demo:
                        argv += ["--jev-include-demo"]
                if kind == "collect_analyze":
                    self._collect_analyze_options(p)
            elif kind == "lookup":
                names = self._names(p.get("username", ""), "username")
                p["limit"] = _integer(p.get("limit", 0), "limit", 0, 100)
                if backend != "api" and any(re.fullmatch(r"-?\d{1,19}", n) for n in names):
                    raise DashboardError("ID số chỉ tra được bằng Telegram API; chọn backend API cho mục này.",
                                         "unsupported")
                argv = ["profile", *names, *dbflag, "--limit", str(p["limit"]), "--no-photo", "--out", output]
                if backend == "api":
                    argv += ["--api"]
            else:
                keyword = _text(p.get("keyword", ""), "keyword", 256, True)
                p["limit"] = _integer(p.get("limit", 20), "limit", 1, 100)
                argv = ["search", *dbflag, "--api", "--keyword", keyword, "--limit", str(p["limit"]), "--api-search-limit", str(p["limit"]), "--out", output]
            if backend == "api" and not demo:
                argv += ["--session", p["session"]]
        elif kind == "forward_origins":
            p["limit"] = _integer(p.get("limit", 50), "limit", 1, 200)
            p["session"] = self._session(p.get("session", ""))
            candidate = ds.PROJECT_ROOT / ".venv-api" / "bin" / "python"
            if not candidate.is_file():
                raise DashboardError("Thiếu Python .venv-api; cấu hình môi trường bằng CLI trước.", "dependency", 409)
            interpreter = str(candidate)
            argv = ["spread", *dbflag, "origins", "--session", p["session"], "--limit", str(p["limit"])]
        elif kind == "content_search":
            from .. import content_search
            p["message_id"] = _integer(p.get("message_id"), "message_id", 1, 2**62)
            scopes = p.get("scopes", ["joined", "public"])
            if not isinstance(scopes, list) or not scopes or any(s not in ("joined", "public") for s in scopes):
                raise DashboardError("Chọn phạm vi joined hoặc public.")
            p["scopes"] = sorted(set(scopes))
            if "public" in scopes and p.get("public_consent") is not True:
                raise DashboardError("Cần đồng ý dùng lượt tìm công khai miễn phí mỗi ngày.", "consent_required", 409)
            if "public_consent" in p:
                _boolean(p["public_consent"], "public_consent")
            p["limit"] = _integer(p.get("limit", 50), "limit", 1, 200)
            p["save"] = _boolean(p.get("save", True), "save")
            if "query" in p:
                p["query"] = _text(p["query"], "query", 200, True)
            p["session"] = self._session(p.get("session", ""))
            candidate = ds.PROJECT_ROOT / ".venv-api" / "bin" / "python"
            if not candidate.is_file():
                raise DashboardError("Thiếu Python .venv-api; cấu hình môi trường bằng CLI trước.", "dependency", 409)
            interpreter = str(candidate)
            with self.read_db(db.name) as conn:
                try:
                    origin = content_search.load_origin(conn, p["message_id"])
                    content_search.search_options(origin["text"], scopes, p["limit"], p.get("query"))
                except ValueError as exc:
                    raise DashboardError(str(exc)) from None
            argv = ["spread", *dbflag, "search", "--message", str(p["message_id"]),
                    "--limit", str(p["limit"]), "--save" if p["save"] else "--no-save", "--session", p["session"]]
            for scope in p["scopes"]:
                argv += ["--scope", scope]
            if p.get("query"):
                argv += ["--query", p["query"]]
        elif kind == "author_messages":
            names = self._names(p.get("author_user", ""), "author_user")
            if len(names) != 1:
                raise DashboardError("author_user: nhập một username hoặc ID số.")
            p["author_user"] = names[0]
            p["author_limit"] = _integer(p.get("author_limit", 100), "author_limit", 1, 500)
            sources_text = _text(p.get("author_sources", ""), "author_sources", 2000)
            sources = self._names(sources_text, "author_sources") if sources_text else []
            p["session"] = self._session(p.get("session", ""))
            candidate = ds.PROJECT_ROOT / ".venv-api" / "bin" / "python"
            if not candidate.is_file():
                raise DashboardError("Thiếu Python .venv-api; cấu hình môi trường bằng CLI trước.", "dependency", 409)
            interpreter = str(candidate)
            argv = ["api", *dbflag, "--out", output, "--no-photo", "--no-report",
                    "--author-messages-only", "--author-user", p["author_user"],
                    "--author-limit", str(p["author_limit"]), "--session", p["session"]]
            for source in sources:
                argv += ["--author-source", source]
        elif kind in ("linked_groups", "similar_channels"):
            p["channels"] = _text(p.get("channels", ""), "channels", 2000, True)
            names = self._names(p["channels"])
            p["session"] = self._session(p.get("session", ""))
            candidate = ds.PROJECT_ROOT / ".venv-api" / "bin" / "python"
            if not candidate.is_file():
                raise DashboardError("Thiếu Python .venv-api; cấu hình môi trường bằng CLI trước.", "dependency", 409)
            interpreter = str(candidate)
            flag = "--linked-groups-only" if kind == "linked_groups" else "--similar-channels-only"
            argv = ["api", *dbflag, "--out", output, "--no-photo", "--no-report", flag]
            for name in names:
                argv += ["--channel", name]
            argv += ["--session", p["session"]]
        elif kind == "classify":
            self._require_jev()
            ids = p.get("message_ids", [])
            if not isinstance(ids, list) or len(ids) > 5000:
                raise DashboardError("message_ids phải là danh sách tối đa 5000 ID số.")
            clean_ids = []
            for value in ids:
                if not isinstance(value, int) or isinstance(value, bool) or value < 1:
                    raise DashboardError("message_ids chỉ nhận ID số nguyên dương.")
                clean_ids.append(value)
            # Chọn tin nhắn giới hạn số lượng ở giao diện, nên danh sách ID
            # tường minh không bị cắt thêm bởi hạn mức mặc định 100.
            p["limit"] = len(clean_ids) if clean_ids else _integer(p.get("limit", 10), "limit", 1, 100)
            argv = ["classify", *dbflag, "run", "--limit", str(p["limit"])]
            for mid in clean_ids:
                argv += ["--message-id", str(mid)]
            for key, flag in (("query", "--keyword"), ("username", "--username")):
                p[key] = _text(p.get(key, ""), key, 256)
                if p[key]:
                    argv += [flag, p[key]]
            for key in ("include_demo", "recheck"):
                p[key] = _boolean(p.get(key, False), key)
                if p[key] and not clean_ids:
                    argv += ["--" + key.replace("_", "-")]
        elif kind == "download":
            from ..cli.telegram_download import parse_message_link, DownloadError
            p["url"] = _text(p.get("url", ""), "url", 2048, True)
            try:
                parse_message_link(p["url"])
            except DownloadError:
                raise DashboardError("Cần link đúng một bài Telegram, không phải link mời/hồ sơ.") from None
            p["session"] = self._session(p.get("session", ""))
            interpreter = str(ds.PROJECT_ROOT / ".venv-api" / "bin" / "python")
            if not Path(interpreter).is_file():
                raise DashboardError("Thiếu Python .venv-api.", "dependency", 409)
            p["album"] = _boolean(p.get("album", False), "album")
            # library only routes the "view result" link in the UI; it never reaches argv.
            if p.setdefault("library", "video") not in ("image", "video"):
                raise DashboardError("library chỉ nhận image hoặc video.")
            argv = ["download", p["url"], "--session", p["session"], "--output-dir", str(ds.MEDIA_DIR / "telegram_downloads")]
            if p["album"]:
                argv.append("--album")
        elif kind == "message_extract":
            p["message_id"] = _integer(p.get("message_id"), "message_id", 1, 2**62)
            if p.get("part_type") not in ("image", "video"):
                raise DashboardError("part_type chỉ nhận image hoặc video.")
            p["allow_remote"] = _boolean(p.get("allow_remote", False), "allow_remote")
            p["ocr_language"] = self._ocr_language(p.get("ocr_language", "vie+eng"))
            configured = "vision" in p
            if configured:
                p["vision"] = _boolean(p["vision"], "vision")
                if p["part_type"] == "video":
                    p["language"] = p.get("language", "vi")
                    p["model"] = p.get("model", "tiny")
                    if p["language"] not in ("vi", "en", "auto") or p["model"] not in ("tiny", "base"):
                        raise DashboardError("Chỉ hỗ trợ ngôn ngữ vi/en/auto và Whisper tiny/base.")
                    try:
                        if isinstance(p.get("interval"), bool):
                            raise ValueError
                        interval = float(p.get("interval", 5))
                    except (TypeError, ValueError, OverflowError):
                        raise DashboardError("interval phải là số giây.") from None
                    if not 0.5 <= interval <= 60:
                        raise DashboardError("interval phải trong khoảng 0.5–60 giây.")
                    p["interval"] = interval
                    p["ocr"] = _boolean(p.get("ocr", True), "ocr")
            with self.read_db(db.name) as conn:
                part_type, page = self._message_attachment(conn, p["message_id"], p["part_type"])
            path = self._message_preview_path(page, part_type)
            # This only builds argv. The explicitly submitted worker prepares the
            # selected attachment later; browsing and validation never fetch media.
            argv = [part_type, *dbflag, "analyze", str(path), "--message-id", str(p["message_id"])]
            if part_type == "image":
                # image_ocr is stdlib-only and discovers Tesseract/FFmpeg lazily;
                # the dashboard's current Python needs no video/Pillow environment.
                argv += ["--ocr-language", p["ocr_language"], "--timeout", "30"]
                if configured and p["vision"]:
                    argv += self._vision_argv(p["allow_remote"])
            else:
                # Missing vision keeps the legacy semantic-only extraction contract.
                # Explicit settings enable ASR/OCR and never imply remote consent.
                vision_args = (self._vision_argv(p["allow_remote"], needs_flag=False)
                               if not configured or p["vision"] else ["--skip-vision"])
                candidate = ds.PROJECT_ROOT / ".venv-video" / "bin" / "python"
                if not candidate.is_file():
                    raise DashboardError("Thiếu Python .venv-video.", "dependency", 409)
                interpreter = str(candidate)
                argv += ["--max-frames", "12", "--max-duration", "600", *vision_args]
                if configured:
                    argv += ["--whisper-model", p["model"], "--language", p["language"],
                             "--interval", _number_text(p["interval"])]
                    if p["ocr"]:
                        argv += ["--ocr", "--ocr-language", p["ocr_language"]]
                    # No --allow-model-download: only already installed weights.
                else:
                    argv += ["--skip-transcript", "--interval", "5"]
        elif kind == "image_analyze":
            path = self.media_path(p.get("path", ""), IMAGE_OCR_TYPES)
            p["ocr_language"] = self._ocr_language(p.get("ocr_language", "vie+eng"))
            p["vision"] = _boolean(p.get("vision", False), "vision")
            p["allow_remote"] = _boolean(p.get("allow_remote", False), "allow_remote")
            argv = ["image", *dbflag, "analyze", str(path), "--ocr-language", p["ocr_language"], "--timeout", "30"]
            if p["vision"]:
                argv += self._vision_argv(p["allow_remote"])
        elif kind in ("image_reanalyze", "image_reanalyze_failed"):
            from types import SimpleNamespace
            from ..image_pipeline import ImageStore, failed_reanalyses, retained_original
            p["allow_remote"] = _boolean(p.get("allow_remote", False), "allow_remote")
            with self.read_db(db.name) as conn:
                if "image_analyses" not in self._tables(conn):
                    raise DashboardError("Không tìm thấy phân tích ảnh.", "not_found", 404)
                store = ImageStore(SimpleNamespace(conn=conn))
                if kind == "image_reanalyze":
                    p["image_id"] = _integer(p.get("image_id"), "image_id", 1, 2147483647)
                    try:
                        old = store.analysis(p["image_id"])
                        retained_original(old, [ds.MEDIA_DIR])
                    except ValueError as exc:
                        raise DashboardError(str(exc), "original_missing", 404) from None
                    rows = [old]
                    p["message_id"], p["part_type"] = old["message_row_id"], "image"
                    argv = ["image", *dbflag, "reanalyze", str(p["image_id"])]
                else:
                    p["limit"] = _integer(p.get("limit", 20), "limit", 1, 20)
                    rows = failed_reanalyses(store, p["limit"])
                    if not rows:
                        raise DashboardError("Không còn ảnh lỗi thị giác tạm thời cần phân tích lại.", "no_failed", 409)
                    argv = ["image", *dbflag, "reanalyze-failed", "--limit", str(p["limit"])]
                    for row in rows:
                        argv += ['--analysis-id', str(row['id'])]
                p["image_ids"] = [row["id"] for row in rows]
                p["message_ids"] = [row["message_row_id"] for row in rows if row["message_row_id"] is not None]
            argv += ["--media-root", str(ds.MEDIA_DIR), *self._vision_argv(p["allow_remote"])]
        elif kind in ("image_translate", "video_translate"):
            from ..vision_translations import frames_of, has_text
            media_kind = kind.split('_')[0]
            id_key = media_kind + '_id'
            noun = 'ảnh' if media_kind == 'image' else 'video'
            p[id_key] = _integer(p.get(id_key), id_key, 1, 2147483647)
            p['allow_remote'] = _boolean(p.get('allow_remote', False), 'allow_remote')
            with self.read_db(db.name) as conn:
                table = media_kind + '_analyses'
                row = conn.execute(f"SELECT vision_json FROM {table} WHERE id=?", (p[id_key],)).fetchone() if table in self._tables(conn) else None
                if row is None:
                    raise DashboardError(f"Không tìm thấy phân tích {noun}.", "not_found", 404)
                if not any(isinstance(frame, dict) and has_text(frame.get('description'))
                           for frame in frames_of(ds._json(row['vision_json'], {}))):
                    raise DashboardError("Bản phân tích chưa có mô tả thị giác để dịch.", "no_description", 409)
            argv = [media_kind, *dbflag, 'translate', str(p[id_key]),
                    *self._vision_argv(p['allow_remote'], needs_flag=False)]
        elif kind == "image_classify":
            self._require_jev()
            p["image_id"] = _integer(p.get("image_id"), "image_id", 1, 2147483647)
            with self.read_db(db.name) as conn:
                if "image_analyses" not in self._tables(conn) or not conn.execute("SELECT 1 FROM image_analyses WHERE id=?", (p["image_id"],)).fetchone():
                    raise DashboardError("Không tìm thấy phân tích ảnh.", "not_found", 404)
            argv = ["image", *dbflag, "classify", str(p["image_id"])]
            for key in ("allow_partial", "recheck"):
                p[key] = _boolean(p.get(key, False), key)
                if p[key]:
                    argv += ["--" + key.replace("_", "-")]
        elif kind == "video_analyze":
            path = self.media_path(p.get("path", ""), VIDEO_TYPES)
            p["language"] = p.get("language", "vi")
            p["model"] = p.get("model", "tiny")
            if p["language"] not in ("vi", "en", "auto") or p["model"] not in ("tiny", "base"):
                raise DashboardError("Chỉ hỗ trợ ngôn ngữ vi/en/auto và Whisper tiny/base.")
            try:
                interval = float(p.get("interval", 5))
            except (TypeError, ValueError):
                raise DashboardError("interval phải là số giây.") from None
            if not 0.5 <= interval <= 60:
                raise DashboardError("interval phải trong khoảng 0.5–60 giây.")
            p["interval"] = interval
            p["vision"] = _boolean(p.get("vision", self.config()["vision_configured"]), "vision")
            candidate = ds.PROJECT_ROOT / ".venv-video" / "bin" / "python"
            if not candidate.is_file():
                raise DashboardError("Thiếu Python .venv-video.", "dependency", 409)
            interpreter = str(candidate)
            argv = ["video", *dbflag, "analyze", str(path), "--whisper-model", p["model"], "--language", p["language"], "--interval", _number_text(interval)]
            if p["vision"]:
                argv += self._vision_argv(True, needs_flag=False)
            else:
                argv += ["--skip-vision"]
            p["ocr"] = _boolean(p.get("ocr", True), "ocr")
            p["ocr_language"] = self._ocr_language(p.get("ocr_language", "vie+eng"))
            if p["ocr"]:
                argv += ["--ocr", "--ocr-language", p["ocr_language"]]
            # No --allow-model-download: whisper weights are never fetched implicitly.
        elif kind == "video_classify":
            self._require_jev()
            p["analysis_id"] = _integer(p.get("analysis_id"), "analysis_id", 1, 2147483647)
            with self.read_db(db.name) as conn:
                if "video_analyses" not in self._tables(conn) or not conn.execute("SELECT 1 FROM video_analyses WHERE id=?", (p["analysis_id"],)).fetchone():
                    raise DashboardError("Không tìm thấy phân tích video.", "not_found", 404)
            argv = ["video", *dbflag, "classify", str(p["analysis_id"])]
            for key in ("allow_partial", "recheck"):
                p[key] = _boolean(p.get(key, False), key)
                if p[key]:
                    argv += ["--" + key.replace("_", "-")]
        if kind in ("collect", "collect_analyze") and p["backend"] == "api":
            argv += ["--non-interactive"]
        return ([interpreter, str(ds.PROJECT_ROOT / "main.py"), *argv] if kind != "db_backup" else None), p, db

    def _collect_analyze_options(self, p):
        """Validate the analysis stage of a collect_analyze job before queueing it."""
        from .. import dashboard_service as ds

        p["image"] = _boolean(p.get("image", False), "image")
        p["video"] = _boolean(p.get("video", False), "video")
        if not p["image"] and not p["video"]:
            raise DashboardError("Chọn ít nhất một loại cần phân tích: ảnh hoặc video.")
        try:
            p["analyze_limit"] = int(p.get("analyze_limit", 20))
        except (TypeError, ValueError):
            raise DashboardError("analyze_limit phải là số nguyên.") from None
        if not 1 <= p["analyze_limit"] <= 200:
            raise DashboardError("Số phần phân tích mỗi loại phải trong khoảng 1–200.")
        p["image_ocr_language"] = self._ocr_language(p.get("image_ocr_language", "vie+eng"))
        p["image_vision"] = _boolean(p.get("image_vision", False), "image_vision")
        p["image_allow_remote"] = _boolean(p.get("image_allow_remote", False), "image_allow_remote")
        if p["image"] and p["image_vision"]:
            self._vision_argv(p["image_allow_remote"])
        elif not p["image"]:
            p["image_allow_remote"] = False
        p["video_language"] = p.get("video_language", "vi")
        p["video_model"] = p.get("video_model", "tiny")
        if p["video_language"] not in ("vi", "en", "auto") or p["video_model"] not in ("tiny", "base"):
            raise DashboardError("Chỉ hỗ trợ ngôn ngữ vi/en/auto và Whisper tiny/base.")
        try:
            interval = float(p.get("video_interval", 5))
        except (TypeError, ValueError):
            raise DashboardError("video_interval phải là số giây.") from None
        if not 0.5 <= interval <= 60:
            raise DashboardError("video_interval phải trong khoảng 0.5–60 giây.")
        p["video_interval"] = interval
        p["video_ocr"] = _boolean(p.get("video_ocr", True), "video_ocr")
        p["video_ocr_language"] = self._ocr_language(p.get("video_ocr_language", "vie+eng"))
        p["video_vision"] = _boolean(p.get("video_vision", False), "video_vision")
        p["video_allow_remote"] = _boolean(p.get("video_allow_remote", False), "video_allow_remote")
        if p["video"] and p["video_vision"]:
            self._vision_argv(p["video_allow_remote"], needs_flag=False)
            if not (ds.PROJECT_ROOT / ".venv-video" / "bin" / "python").is_file():
                raise DashboardError("Thiếu Python .venv-video.", "dependency", 409)
        if not p["video"]:
            p["video_allow_remote"] = False

    @staticmethod
    def _ocr_language(value):
        if value not in ("vie+eng", "eng", "vie"):
            raise DashboardError("OCR chỉ hỗ trợ vie+eng, eng hoặc vie.")
        return value

    def _require_jev(self):
        if not self.config()["jev_configured"]:
            raise DashboardError("Chưa cấu hình Jev key. Thêm key trong bộ nhớ hoặc môi trường trước khi gửi tác vụ.", "jev_required", 409)
