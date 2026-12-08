"""Long-term source watch endpoints and lazy engine access."""
from __future__ import annotations

import os
import re
import sqlite3
from datetime import datetime, timezone

from ..storage import watch_source_rows

from .common import DashboardError, _integer, _now, _text


class WatchesMixin:
    _watch_source_rows = staticmethod(watch_source_rows)

    def _watch_config(self, operation, *args):
        # Settings/bootstrap must not recover or start collection workers.
        from .. import dashboard_service as ds
        from .. import watch_budget
        try:
            with watch_budget.open_budget(ds.DATA_DIR / "dashboard.sqlite3") as store:
                if operation == "set_jev_daily_limit":
                    watch_budget.set_limit(store, *args)
                return watch_budget.usage(store)
        except ValueError:
            raise DashboardError("Ngân sách Jev cần là số nguyên từ 0 đến 1000000.") from None
        except (OSError, sqlite3.Error):
            raise DashboardError("Chưa đọc được ngân sách Jev.", "watch_unavailable", 409) from None

    def _watch_source(self, name, source_id):
        _integer(source_id, "source_id", 1, 2**62)
        with self.read_db(name) as conn:
            rows = self._watch_source_rows(conn, source_id)
        if not rows:
            raise DashboardError("Nguồn không còn trong danh sách thu thập hoặc không hỗ trợ theo dõi.", "invalid_source", 404)
        return rows[0]

    @staticmethod
    def _watch_view(snapshot):
        # The engine owns its private database/session fields; the API has an
        # explicit projection so later engine additions cannot leak local paths.
        fields = ("id", "db", "database_name", "source_id", "source_title", "source_username",
                  "since", "status", "phase", "started_at", "updated_at", "last_message_at",
                  "last_message_id", "last_text", "collected_count", "cursor", "error", "retry_at", "retry_count", "options", "jev_usage")
        return {key: snapshot[key] for key in fields if key in snapshot}

    def _watch_call(self, operation, *args):
        from .. import dashboard_service as ds

        try:
            with self._lock:
                if self._closed:
                    raise RuntimeError("closed")
                if self._watches is None:
                    from ..longterm_watch import WatchManager
                    self._watches = WatchManager(ds.DATA_DIR / "dashboard.sqlite3", auto_resume=True,
                                                 maintenance_db_path=self.db_path,
                                                 alert_databases=lambda: self.databases().values(),
                                                 alert_config_path=ds._secrets_path(),
                                                 jev_key_provider=lambda: self._jev_key or os.environ.get("TYPESAFE_API_KEY"))
                manager = self._watches
            return getattr(manager, operation)(*args)
        except LookupError:
            raise DashboardError("Không tìm thấy lượt theo dõi trong database đã chọn.", "not_found", 404) from None
        except ValueError:
            raise DashboardError("Thông tin theo dõi không hợp lệ.", "invalid_watch", 400) from None
        except (RuntimeError, OSError, sqlite3.Error):
            raise DashboardError("Chưa thể xử lý lượt theo dõi. Hãy thử lại sau.", "watch_unavailable", 409) from None

    def watches(self, name):
        name = _text(name, "database", 160, True)
        with self.read_db(name) as conn:
            sources = [{key: row[key] for key in ("id", "title", "username", "kind")}
                       for row in self._watch_source_rows(conn)]
        return {"items": [self._watch_view(row) for row in self._watch_call("list", name)],
                "sources": sources, "now": _now(), "jev_usage": self._watch_config("jev_usage")}

    def create_watch(self, data):
        if not isinstance(data, dict) or set(data) - {"db", "source_id", "since", "options"} or not {"db", "source_id", "since"} <= set(data):
            raise DashboardError("Theo dõi cần đúng db, source_id và since.")
        if "options" in data and not isinstance(data["options"], dict):
            raise DashboardError("options cần là các giá trị boolean ocr và jev.")
        name = _text(data["db"], "database", 160, True)
        database = self.database_path(name)
        source = self._watch_source(name, data["source_id"])
        since = _text(data["since"], "since", 40, True)
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?(?:Z|[+-]\d{2}:\d{2})", since):
            raise DashboardError("since phải là thời điểm ISO có múi giờ rõ ràng.", "invalid_since")
        if not since.endswith("Z") and (int(since[-5:-3]) > 23 or int(since[-2:]) > 59):
            raise DashboardError("Múi giờ của thời điểm bắt đầu không hợp lệ.", "invalid_since")
        try:
            boundary = datetime.fromisoformat(since.replace("Z", "+00:00")).astimezone(timezone.utc)
        except (ValueError, OverflowError):
            raise DashboardError("Thời điểm bắt đầu không hợp lệ.", "invalid_since") from None
        if boundary > datetime.now(timezone.utc):
            raise DashboardError("Thời điểm bắt đầu không được nằm trong tương lai.", "invalid_since")
        session = self._session("")
        normalized = boundary.isoformat().replace("+00:00", "Z")
        args = (database, name, source, normalized, session)
        if "options" in data:
            args += (data["options"],)
        return {"watch": self._watch_view(self._watch_call("create", *args))}

    def change_watch(self, watch_id, action, data):
        if not re.fullmatch(r"[a-f0-9]{32}", watch_id) or action not in ("pause", "resume", "delete", "options"):
            raise DashboardError("Không tìm thấy lượt theo dõi.", "not_found", 404)
        if not isinstance(data, dict) or set(data) != ({"db", "options"} if action == "options" else {"db"}):
            raise DashboardError("Thao tác theo dõi cần đúng db.")
        name = _text(data["db"], "database", 160, True)
        self.database_path(name)
        if action == "options":
            return {"watch": self._watch_view(self._watch_call("set_options", watch_id, name, data["options"]))}
        if action == "resume":
            snapshot = next((row for row in self._watch_call("list", name) if row.get("id") == watch_id), None)
            if snapshot is None:
                raise DashboardError("Không tìm thấy lượt theo dõi trong database đã chọn.", "not_found", 404)
            # Never let a paused watch recreate a source deleted since creation.
            self._watch_source(name, snapshot.get("source_id"))
        if action == "delete":
            self._watch_call("delete", watch_id, name)
            return {"deleted": True, "id": watch_id}
        return {"watch": self._watch_view(self._watch_call(action, watch_id, name))}
