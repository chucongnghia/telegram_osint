"""Case API operations; authenticated identity owns every mutation."""
from __future__ import annotations

import getpass
from pathlib import Path
import sqlite3

from .. import cases
from ..evidence import build_evidence_package
from ..storage import Database
from .common import DashboardError


class CasesMixin:
    @staticmethod
    def cases_read(conn, case_id=None, status=None):
        if 'cases' not in {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}:
            raise DashboardError('Cần nâng cấp database bằng CLI để dùng hồ sơ.', 'upgrade_required', 409)
        try:
            return cases.get_case(conn, case_id) if case_id is not None else {'items': cases.list_cases(conn, status)}
        except LookupError as exc:
            raise DashboardError(str(exc), 'not_found', 404) from None
        except ValueError as exc:
            raise DashboardError(str(exc)) from None

    def case_mutation(self, case_id, action, data, request):
        from .. import dashboard_service as ds
        user = getattr(request, 'dashboard_user', None)
        if self.accounts_enabled and not user:
            raise DashboardError('Cần đăng nhập.', 'unauthorized', 401)
        if user and user['role'] not in (('admin',) if action == 'delete' else ('reviewer', 'admin')):
            raise DashboardError('Tài khoản không đủ quyền.', 'forbidden', 403)
        actor = user['username'] if user else getpass.getuser()
        fields = {'create': ({'title'}, {'description'}), 'update': (set(), {'title', 'description'}),
                  'status': ({'status'}, set()), 'add-item': (set(), {'message_row_id', 'message_row_ids', 'entity_id', 'note'}),
                  'remove-item': (set(), {'message_row_id', 'item_id'}), 'note': ({'body'}, set()),
                  'export': (set(), set()), 'delete': (set(), set())}
        required, optional = fields[action]
        if not isinstance(data, dict) or not (required | {'db'}) <= data.keys() or data.keys() - required - optional - {'db'}:
            raise DashboardError('Thông tin hồ sơ không hợp lệ.')
        args = {k: v for k, v in data.items() if k != 'db'}
        if action == 'update' and not args:
            raise DashboardError('Cần tiêu đề hoặc mô tả.')
        if action in ('update', 'status') and any(value is None for value in args.values()):
            raise DashboardError('Thông tin hồ sơ không được là null.')
        try:
            with Database(self.database_path(data['db'])) as db:
                if action == 'create':
                    result = db.create_case(**args, actor=actor)
                    case_id = result['id']
                elif action in ('update', 'status'):
                    result = db.update_case(case_id, **args, actor=actor)
                elif action == 'add-item':
                    if 'message_row_ids' in args:
                        if set(args) - {'message_row_ids', 'note'}:
                            raise ValueError('Chỉ nhận message_row_ids và note khi thêm cả cụm')
                        result = {'items': db.add_case_items(case_id, **args, actor=actor)}
                    else:
                        result = db.add_case_item(case_id, **args, actor=actor)
                elif action == 'remove-item':
                    db.remove_case_item(case_id, **args, actor=actor)
                    result = {'id': case_id}
                elif action == 'note':
                    result = db.add_case_note(case_id, args['body'], actor=actor)
                elif action == 'delete':
                    result = db.delete_case(case_id, actor=actor)
                else:
                    result = build_evidence_package(db, case_id, actor=actor, out_dir=ds.JSON_DIR / 'exports')
                    result = {'sha256': result['sha256'], 'download_url': '/api/cases/download/' + Path(result['path']).name}
        except LookupError as exc:
            raise DashboardError(str(exc), 'not_found', 404) from None
        except (ValueError, TypeError) as exc:
            raise DashboardError(str(exc)) from None
        except (OSError, sqlite3.Error):
            raise DashboardError('Không lưu hoặc xuất được hồ sơ.', 'case_failed', 409) from None
        detail = {k: data[k] for k in ('message_row_id', 'entity_id', 'item_id') if data.get(k) is not None}
        if action == 'export':
            detail['sha256'] = result['sha256']
        if action == 'delete':
            detail['item_count'] = result['item_count']  # never the title: audit stays free of case text
        self._audit(request, 'case_' + action.replace('-', '_'), case_id, detail)
        return result
