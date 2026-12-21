"""Private dashboard settings, vision configuration, and session selection."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import shutil
from pathlib import Path
from urllib.parse import urlsplit

from ..incitement import LABELS_VI

from .common import (
    DashboardError,
    _is_loopback_host,
    _secret_key,
    _text,
    _vision_endpoint,
    _vision_model_name,
)


_PACKAGE_DIR = Path(__file__).resolve().parents[1]


def source_fingerprint() -> str:
    """Hash of the package's Python sources on disk (content, not mtime)."""
    digest = hashlib.sha256()
    for path in sorted(_PACKAGE_DIR.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        try:
            data = path.read_bytes()
        except OSError:
            data = b""
        digest.update(path.relative_to(_PACKAGE_DIR).as_posix().encode() + b"\0" + data + b"\0")
    return digest.hexdigest()


#: Captured when the server process imports this module. The browser always loads the
#: current JS from disk, so a server started before a code update can silently disagree
#: with it (e.g. a new filter returning nothing); bootstrap reports that mismatch.
STARTUP_SOURCE_FINGERPRINT = source_fingerprint()


VISION_PROVIDERS = ("gemini", "deepseek", "openai")
# Nhà cung cấp chỉ dùng endpoint chính thức (không nhận URL tự đặt).
OFFICIAL_PROVIDERS = ("gemini", "deepseek")
_VISION_KEY_ENV = {"gemini": "GEMINI_API_KEY", "deepseek": "DEEPSEEK_API_KEY", "openai": "VISION_API_KEY"}


def _env_vision_key(provider):
    """Only the selected provider's own environment key; never another provider's."""
    return os.environ.get(_VISION_KEY_ENV.get(provider, "VISION_API_KEY"))


class SettingsMixin:
    def health(self):
        from .. import dashboard_service as ds
        from ..health import collect_health
        return collect_health(self.db_path, ds.DATA_DIR / 'dashboard.sqlite3', data_dir=ds.DATA_DIR,
                              media_dirs=[ds.MEDIA_DIR], config_path=ds._secrets_path(),
                              jev_configured=bool(self._jev_key or os.environ.get('TYPESAFE_API_KEY')))

    def maintenance(self, changes=None, *, run=False):
        from .. import maintenance, dashboard_service as ds
        store = ds.DATA_DIR / 'dashboard.sqlite3'
        if run:
            return maintenance.run_due(store, self.db_path, force=True)
        if changes is not None:
            try:
                return maintenance.configure(store, changes)
            except ValueError as exc:
                raise DashboardError(str(exc)) from None
        return maintenance.status(store)

    def _load_secrets(self):
        """Restore keys saved by `settings`; a malformed file is ignored, never deleted."""
        from .. import dashboard_service as ds

        try:
            data = json.loads(ds._secrets_path().read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeDecodeError):
            return
        if not isinstance(data, dict):
            return
        try:
            self._jev_key = _secret_key(data.get("jev_key"), "jev")
        except DashboardError:
            pass
        alert_data = data.get("alerts", {})
        if isinstance(alert_data, dict):
            self._redactions.update(value for key in ("bot_token", "smtp_password")
                                    if isinstance((value := alert_data.get(key)), str) and value)
        vision = data.get("vision")
        if not isinstance(vision, dict):
            return
        if vision.get("provider") in VISION_PROVIDERS:
            self._vision_provider = vision["provider"]
        try:
            self._vision_model = _vision_model_name(vision["model"])
        except (KeyError, DashboardError):
            pass
        if self._vision_provider not in OFFICIAL_PROVIDERS:
            try:
                self._vision_url = _vision_endpoint(vision["url"])
            except (KeyError, DashboardError):
                pass
        try:
            key = _secret_key(vision["key"], "Khóa thị giác")
        except (KeyError, DashboardError):
            key = None
        if key:
            self._vision_key = key
            self._redactions.add(key)

    def _save_secrets(self):
        """Persist the current keys so restarting the dashboard keeps them.

        The file is plaintext, mode 0600, inside `json_folder/` (git-ignored) — same
        practical model as `json_folder/tg_api.json`, not encryption at rest.
        """
        from .. import dashboard_service as ds

        # Preserve alert configuration written by CLI or another dashboard.
        try:
            existing = json.loads(ds._secrets_path().read_text(encoding="utf-8"))
        except FileNotFoundError:
            existing = {}
        except (OSError, ValueError, UnicodeError):
            raise DashboardError("Không đọc được file cấu hình cục bộ.") from None
        payload = {"alerts": existing["alerts"]} if isinstance(existing, dict) and "alerts" in existing else {}
        if self._jev_key:
            payload["jev_key"] = self._jev_key
        vision = {"provider": self._vision_provider, "model": self._vision_model,
                  "url": None if self._vision_provider in OFFICIAL_PROVIDERS else self._vision_url,
                  "key": self._vision_key}
        vision = {name: value for name, value in vision.items() if value}
        if vision:
            payload["vision"] = vision
        path = ds._secrets_path()
        if not payload:
            try:
                path.unlink()
            except FileNotFoundError:
                pass
            except OSError as exc:
                raise DashboardError(f"Không xoá được file cấu hình cục bộ: {exc.strerror or 'lỗi IO'}") from None
            return
        try:
            ds.write_private_json(path, payload, indent=None)
        except OSError as exc:
            raise DashboardError(f"Không ghi được file cấu hình cục bộ: {exc.strerror or 'lỗi IO'}") from None

    def _vision(self):
        """Merged, non-secret view of vision configuration; the key stays in memory."""
        provider = self._vision_provider or os.environ.get("VISION_PROVIDER") or "gemini"
        if provider not in VISION_PROVIDERS:
            provider = "gemini"
        model = self._vision_model or os.environ.get("VISION_MODEL")
        url = None if provider in OFFICIAL_PROVIDERS else (self._vision_url or os.environ.get("VISION_API_URL"))
        key = self._vision_key or _env_vision_key(provider)
        remote = provider in OFFICIAL_PROVIDERS or bool(url and not _is_loopback_host(urlsplit(url).hostname))
        if provider in OFFICIAL_PROVIDERS:
            ready = bool(model) and bool(key)
        else:
            ready = bool(model and url) and (bool(key) or not remote)
        return {"provider": provider, "model": model, "url": url, "key": key, "remote": remote, "ready": ready}

    def _vision_argv(self, consent, *, needs_flag=True):
        """Vision flags for a child job, or a clear refusal; never a silent downgrade.

        `image analyze` cần cờ `--vision` để bật bước thị giác; `video analyze` bật sẵn
        (chỉ tắt bằng `--skip-vision`), nên không truyền `--vision` vì argparse sẽ coi
        đó là tiền tố mơ hồ của `--vision-provider`/`--vision-model`/`--vision-url`.
        """
        state = self._vision()
        if not state["ready"]:
            raise DashboardError(
                "Chưa cấu hình thị giác. Mở Cài đặt để nhập key (Gemini/DeepSeek/OpenAI-compatible) và tên model, "
                "hoặc chọn bỏ qua thị giác (kết quả sẽ thiếu một phần).", "configuration", 409)
        if state["remote"] and not consent:
            raise DashboardError(
                "Mô hình thị giác từ xa sẽ gửi ảnh/khung hình ra ngoài và có thể tính phí. "
                "Cần tự xác nhận đồng ý trước khi chạy.", "consent_required", 409)
        args = (["--vision"] if needs_flag else []) + ["--vision-timeout", "90", "--vision-provider", state["provider"], "--vision-model", state["model"]]
        if state["url"]:
            args += ["--vision-url", state["url"]]
        if state["remote"]:
            args.append("--allow-remote")
        return args

    def config(self):
        from .. import dashboard_service as ds

        sessions = []
        if ds.SESSIONS_DIR.is_dir():
            sessions = sorted(p.stem for p in ds.SESSIONS_DIR.glob("*.session") if p.is_file() and not p.is_symlink() and re.fullmatch(r"[A-Za-z0-9_-]{1,100}", p.stem))[:100]
        whisper = importlib.util.find_spec("faster_whisper") is not None
        if not whisper:
            whisper = any((ds.PROJECT_ROOT / ".venv-video" / "lib").glob("python*/site-packages/faster_whisper/__init__.py"))
        vision = self._vision()
        api_id, _ = ds._api_credentials()
        from ..alerts import load_config, public_config
        try:
            alert_config = public_config(load_config(ds._secrets_path()))
        except (OSError, ValueError, UnicodeError):
            alert_config = {"configuration_error": True}
        usage = self._watch_config("jev_usage")
        return {"alerts": alert_config, "jev_usage": usage, "jev_daily_limit": usage["limit"],
                "jev_configured": bool(self._jev_key or os.environ.get("TYPESAFE_API_KEY")),
                "vision_configured": vision["ready"],
                "vision_provider": vision["provider"],
                "vision_model": vision["model"],
                "vision_remote": vision["remote"],
                "vision_key_set": bool(vision["key"]),
                "vision_endpoint_set": bool(vision["url"]),
                "whisper_available": whisper, "tesseract_available": bool(shutil.which("tesseract")), "sessions": sessions,
                "api_configured": api_id is not None, "api_id": api_id}

    def bootstrap(self, token):
        return {"token": token, "accounts_enabled": self.accounts_enabled, "labels_vi": LABELS_VI, "databases": [{"name": name, "label": name} for name in self.databases()],
                "active_database": self.db_path.name, "config": self.config(), "version": "1.0", "jobs": self.jobs(),
                "server_stale": source_fingerprint() != STARTUP_SOURCE_FINGERPRINT}

    def settings(self, data):
        from .. import dashboard_service as ds

        if not isinstance(data, dict) or not data:
            raise DashboardError("Thiếu cấu hình cần lưu.")
        if set(data) == {"jev_daily_limit"}:
            self._watch_config("set_jev_daily_limit", data["jev_daily_limit"])
            return {"config": self.config()}
        if set(data) == {"alerts"}:
            from ..alerts import save_config
            try:
                with self._lock:
                    config = save_config(data["alerts"], ds._secrets_path())
                    self._redactions.update(config[k] for k in ("bot_token", "smtp_password") if config.get(k))
                if config["enabled"]:
                    self._watch_call("start")
            except (ValueError, OSError):
                raise DashboardError("Cấu hình cảnh báo không hợp lệ hoặc không ghi được file.") from None
            return {"config": self.config()}
        if set(data) & {"api_id", "api_hash"}:
            if set(data) != {"api_id", "api_hash"}:
                raise DashboardError("Gửi riêng api_id và api_hash trong một lần.")
            try:
                identifier = int(data["api_id"])
            except (TypeError, ValueError):
                raise DashboardError("api_id phải là số nguyên Telegram cấp cho ứng dụng.") from None
            if not 1 <= identifier <= 2_147_483_647:
                raise DashboardError("api_id nằm ngoài khoảng Telegram cho phép.")
            digest = str(data["api_hash"]).strip().lower()
            if not re.fullmatch(r"[0-9a-f]{32}", digest):
                raise DashboardError("api_hash phải là 32 ký tự hex (0-9, a-f).")
            merged = {}
            path = ds._api_config_path()
            try:
                if path.is_file() and not path.is_symlink():
                    existing = json.loads(path.read_text(encoding="utf-8"))
                    if isinstance(existing, dict):
                        merged = {k: v for k, v in existing.items() if isinstance(k, str)}
            except (OSError, ValueError):
                merged = {}
            merged.update({"api_id": identifier, "api_hash": digest})
            ds._write_private_json(path, merged)
            self._redactions.add(digest)
            return {"config": self.config()}
        jev = set(data) & {"jev_key", "clear_jev"}
        vision_fields = set(data) & {"vision_key", "vision_model", "vision_provider", "vision_url", "clear_vision"}
        if jev and vision_fields:
            raise DashboardError("Gửi riêng cấu hình Jev hoặc thị giác trong mỗi lần.")
        if jev:
            if set(data) - {"jev_key", "clear_jev"} or len(data) != 1:
                raise DashboardError("Chỉ gửi jev_key hoặc clear_jev.")
            with self._lock:
                if "jev_key" in data:
                    key = _secret_key(data["jev_key"], "Jev key")
                    if len(self._redactions) >= 40:
                        raise DashboardError("Đã thay key nhiều lần; hãy khởi động lại dashboard.", "settings_limit", 409)
                    self._jev_key = key
                    self._redactions.add(key)
                elif data["clear_jev"] is True:
                    self._jev_key = None
                else:
                    raise DashboardError("clear_jev phải là true.")
                self._save_secrets()
            return {"config": self.config()}
        if set(data) - vision_fields:
            raise DashboardError("Chỉ nhận vision_key, vision_model, vision_provider, vision_url hoặc clear_vision.")
        if "clear_vision" in data:
            if set(data) != {"clear_vision"} or data["clear_vision"] is not True:
                raise DashboardError("clear_vision phải là true và gửi riêng.")
            with self._lock:
                self._vision_key = None
                self._vision_model = None
                self._vision_provider = None
                self._vision_url = None
                self._save_secrets()
            return {"config": self.config()}
        # Validate the whole prospective configuration before changing anything.
        with self._lock:
            provider = _text(data["vision_provider"], "vision provider", 20, True) if "vision_provider" in data else self._vision_provider
            provider = provider or (os.environ.get("VISION_PROVIDER") or "gemini")
            if provider not in VISION_PROVIDERS:
                raise DashboardError("vision_provider chỉ nhận gemini, deepseek hoặc openai.")
            model = _vision_model_name(data["vision_model"]) if "vision_model" in data else self._vision_model
            model = model or os.environ.get("VISION_MODEL")
            url = _vision_endpoint(data["vision_url"]) if "vision_url" in data else self._vision_url
            url = url or os.environ.get("VISION_API_URL")
            key = _secret_key(data["vision_key"], "Khóa thị giác") if "vision_key" in data else None
            # Đổi nhà cung cấp mà không nhập key mới: không mang key của nhà cung cấp cũ
            # sang (ví dụ key Gemini không được gửi tới DeepSeek); chỉ dùng biến môi trường riêng.
            switched = provider != (self._vision_provider or os.environ.get("VISION_PROVIDER") or "gemini")
            key = key or (None if switched else self._vision_key) or _env_vision_key(provider)
            if provider in OFFICIAL_PROVIDERS:
                # Gemini/DeepSeek use their official endpoint; never keep a stale OpenAI-compatible URL.
                url = None
            if provider == "openai" and not url:
                raise DashboardError("Với provider openai cần URL endpoint (loopback cho Qwen-VL cục bộ, hoặc HTTPS từ xa).")
            remote = provider in OFFICIAL_PROVIDERS or bool(url and not _is_loopback_host(urlsplit(url).hostname))
            ready = (bool(model) and bool(key)) if provider in OFFICIAL_PROVIDERS else bool(model and url) and (bool(key) or not remote)
            if not ready:
                raise DashboardError(
                    "Cần đủ model và API key" + ("" if provider in OFFICIAL_PROVIDERS else " (endpoint từ xa cũng cần key)")
                    + " để bật thị giác; nếu chưa có, hãy để trống và chọn bỏ qua thị giác.",
                    "configuration", 409)
            if key and len(self._redactions) >= 40:
                raise DashboardError("Đã thay key nhiều lần; hãy khởi động lại dashboard.", "settings_limit", 409)
            if "vision_provider" in data:
                self._vision_provider = provider
            if "vision_model" in data:
                self._vision_model = model
            self._vision_url = url
            if key or switched:
                self._vision_key = key
            if key:
                self._redactions.add(key)
            self._save_secrets()
        return {"config": self.config()}

    def alert_test(self):
        from .. import alerts, dashboard_service as ds
        dispatcher = None
        try:
            dispatcher = alerts.AlertDispatcher(ds.DATA_DIR / "dashboard.sqlite3",
                                                alerts.load_config(ds._secrets_path()))
            return dispatcher.test()
        except (OSError, ValueError):
            raise DashboardError("Chưa thể gửi cảnh báo thử.", "alert_unavailable", 409) from None
        finally:
            if dispatcher is not None:
                dispatcher.close()

    def _session(self, raw):
        from .. import dashboard_service as ds
        from ..watch_sessions import watch_session

        raw = _text(raw, "session", 100)
        try:
            return watch_session(ds.SESSIONS_DIR, raw)
        except ValueError as exc:
            raise DashboardError(str(exc), "session_required", 409) from None
