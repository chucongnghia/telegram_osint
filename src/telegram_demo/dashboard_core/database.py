"""Database discovery, read-only connections, and explicit deletion endpoints."""
from __future__ import annotations

import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

from ..storage import APPLICATION_ID, Database
from .. import reviews

from .common import DashboardError, _integer, _text


def _reviewer_for(request, body):
    """Authenticated accounts always own their review identity."""
    user = getattr(request, 'dashboard_user', None)
    if user:
        return user['username']
    return reviews.validate_review(status='confirmed', reviewer=body.get('reviewer'))


class DatabaseMixin:
    def add_review(self, data, request=None):
        required = {'db', 'message_id', 'status'}
        if self.accounts_enabled and not getattr(request, 'dashboard_user', None):
            raise DashboardError('Cần đăng nhập để duyệt tin.', 'unauthorized', 401)
        if not self.accounts_enabled:
            required.add('reviewer')
        if (not isinstance(data, dict) or not required <= set(data) or
                set(data) - (required | {'reviewer', 'label', 'flag', 'note'})):
            raise DashboardError('Duyệt tin cần db, message_id, status, reviewer; chỉ nhận thêm label, flag, note.')
        name = _text(data['db'], 'database', 160, True)
        message_id = _integer(data['message_id'], 'message_id', 1, 2**62)
        try:
            reviewer = _reviewer_for(request, data)
            fields = {key: data[key] for key in ('status', 'label', 'flag', 'note') if key in data}
            reviews.validate_review(**fields, reviewer=reviewer)
        except ValueError as exc:
            raise DashboardError(str(exc)) from None
        try:
            with Database(self.database_path(name)) as store:
                review = store.add_review(message_id, **fields, reviewer=reviewer)
                stats = store.review_stats()
        except DashboardError:
            raise
        except ValueError as exc:
            raise DashboardError(str(exc)) from None
        except (sqlite3.Error, OSError) as exc:
            raise DashboardError(f'Không lưu được phiếu duyệt: {exc}', 'review_failed', 409) from None
        return {'review': review, 'review_stats': stats, 'reviews_supported': True}

    @staticmethod
    def _is_database(path):
        try:
            if path.is_symlink() or not path.is_file():
                return False
            with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as conn:
                return conn.execute("PRAGMA application_id").fetchone()[0] == APPLICATION_ID
        except (OSError, sqlite3.Error):
            return False

    def databases(self):
        from .. import dashboard_service as ds

        candidates = {}
        if ds.DATA_DIR.is_dir() and not ds.DATA_DIR.is_symlink():
            for path in sorted(ds.DATA_DIR.glob("*.sqlite3"))[:200]:
                if "backup" not in path.name.lower() and path.resolve().parent == ds.DATA_DIR.resolve() and self._is_database(path):
                    candidates[path.name] = path
        # An explicitly supplied test/custom DB is the only exception to DATA_DIR.
        if ("backup" not in self.db_path.name.lower() and self.db_path.suffix == ".sqlite3"
                and not (self.db_path.parent == ds.DATA_DIR and ds.DATA_DIR.is_symlink()) and self._is_database(self.db_path)):
            candidates[self.db_path.name] = self.db_path
        return candidates

    def database_path(self, name=None):
        name = self.db_path.name if not name else _text(name, "database", 160, True)
        if Path(name).name != name or "/" in name or "\\" in name or not name.endswith(".sqlite3") or "backup" in name.lower():
            raise DashboardError("Chỉ chọn tên database ứng dụng trong danh sách.", "invalid_database")
        path = self.databases().get(name)
        if path is None:
            if name == self.db_path.name and not self.db_path.exists():
                raise DashboardError("Database chưa tồn tại. Hãy khởi tạo bằng CLI hoặc chọn database đã có; dashboard không tự tạo dữ liệu.", "database_missing", 409)
            raise DashboardError("Database không hợp lệ hoặc không thuộc ứng dụng.", "invalid_database", 404)
        return path

    @contextmanager
    def read_db(self, name=None):
        path = self.database_path(name)
        conn = None
        try:
            conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=3)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA query_only=ON")
            if conn.execute("PRAGMA application_id").fetchone()[0] != APPLICATION_ID:
                raise DashboardError("Database không thuộc ứng dụng.", "invalid_database", 409)
            yield conn
        except sqlite3.Error:
            raise DashboardError("Không đọc được database hoặc schema chưa được hỗ trợ. Hãy kiểm tra bằng CLI.", "database_unavailable", 409) from None
        finally:
            if conn is not None:
                conn.close()

    def delete_source(self, data):
        """Xóa nguồn; trả nguyên số lượng, cảnh báo và khuyến nghị VACUUM."""
        if not isinstance(data, dict) or set(data) != {"db", "entity_id"}:
            raise DashboardError("Xóa nguồn cần đúng db và entity_id.")
        name = data.get("db")
        entity_id = _integer(data.get("entity_id"), "entity_id", 1, 2**62)
        try:
            with Database(self.database_path(name)) as store:
                result = store.delete_source(entity_id=entity_id)
                stats = store.stats()
        except LookupError as exc:
            raise DashboardError(str(exc), "not_found", 404) from None
        except (sqlite3.Error, OSError, ValueError) as exc:
            raise DashboardError(f"Không xóa được nguồn: {exc}", "delete_failed", 409) from None
        return {"deleted": result, "stats": stats}

    def delete_message(self, data):
        """Xóa tin; trả nguyên kết quả dọn dẹp, không tự chạy VACUUM."""
        if not isinstance(data, dict) or set(data) != {"db", "id"}:
            raise DashboardError("Xóa tin nhắn cần đúng db và id.")
        name = data.get("db")
        message_id = _integer(data.get("id"), "id", 1, 2**62)
        try:
            with Database(self.database_path(name)) as store:
                result = store.delete_message(message_id)
                stats = store.stats()
        except LookupError as exc:
            raise DashboardError(str(exc), "not_found", 404) from None
        except (sqlite3.Error, OSError, ValueError) as exc:
            raise DashboardError(f"Không xóa được tin nhắn: {exc}", "delete_failed", 409) from None
        return {"deleted": result, "stats": stats}
