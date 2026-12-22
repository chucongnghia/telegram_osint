"""HTTP request handling, server construction, and shared-access login."""
from __future__ import annotations

import ipaddress
import hashlib
import json
import mimetypes
import os
import re
import secrets
import sqlite3
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from .common import CSP, DashboardError, MAX_BODY, MEDIA_TYPES, VIDEO_TYPES, _integer
from .accounts import ROLES, verify_password


# One authorization table for all HTTP routes. Unlisted routes require admin.
# HEAD has exactly the same permission as GET.
ROUTE_ROLES = (
    ("GET", r"/healthz", "viewer"),
    ("GET", r"/api/(?:health|maintenance)", "admin"),
    ("POST", r"/api/maintenance/(?:policy|run)", "admin"),
    ("GET", r"/", "viewer"),
    ("GET", r"/(?:index\.html|style\.css|logo\.svg|favicon\.ico|app\.js|shell\.js|entrance\.js|js/[^?]+|assets/[^?]+)", "viewer"),
    ("GET", r"/api/(?:bootstrap|me|watches|jobs|media|message-media|overview|trends|reviews|message|messages|sources|reach|search-results|runs|profiles|images|videos)", "viewer"),
    ("GET", r"/api/spread/(?:graph|clusters|operators|searches(?:/[1-9][0-9]*)?)", "viewer"),
    ("GET", r"/api/jobs/[a-f0-9]{32}", "viewer"),
    ("GET", r"/api/messages/[1-9][0-9]{0,12}", "viewer"),
    ("GET", r"/api/(?:audit|users)", "admin"),
    ("POST", r"/logout", "viewer"),
    ("GET", r"/api/cases(?:/[1-9][0-9]*)?", "viewer"),
    ("GET", r"/api/cases/download/[^/]+", "reviewer"),
    ("POST", r"/api/cases(?:/[1-9][0-9]*/(?:update|status|add-item|remove-item|note|export))?", "reviewer"),
    ("POST", r"/api/review", "reviewer"),
    ("POST", r"/api/(?:settings|watches|jobs|delete-source|delete-message|users)", "admin"),
    ("POST", r"/api/watches/[a-f0-9]{32}/(?:pause|resume|delete|options)", "admin"),
    ("POST", r"/api/jobs/[a-f0-9]{32}/cancel", "admin"),
    ("POST", r"/api/users/[1-9][0-9]*/(?:set-role|disable|enable|reset-password)", "admin"),
)


def _login_asset(route):
    """Public presentation assets only; application scripts still require a session."""
    return (route in ("/style.css", "/logo.svg", "/assets/fonts/fonts.css", "/assets/fonts/inter.css")
            or re.fullmatch(r"/assets/fonts/[A-Za-z0-9_.-]+\.woff2?", route) is not None)


def minimum_role(method, route):
    method = "GET" if method == "HEAD" else method
    return next((role for verb, pattern, role in ROUTE_ROLES
                 if method == verb and re.fullmatch(pattern, route)), "admin")


class HttpMixin:
    def create_server(self, port=8765, host="127.0.0.1"):
        from .. import dashboard_service as ds

        _integer(port, "port", 0, 65535)
        host = str(host or "127.0.0.1")
        app = self
        allowed_hosts = {"127.0.0.1", "localhost", "::1"}
        if host not in ("0.0.0.0", "::", ""):
            allowed_hosts.add(host)
        allowed_hosts.update(ds.lan_addresses())

        class Handler(BaseHTTPRequestHandler):
            server_version = "Dashboard/1.0"
            sys_version = ""

            def log_message(self, *_):
                pass  # Do not log requests, tokens, URLs, or submitted values.

            def _headers(self, status, mime, length, extra=None):
                self.send_response(status)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(length))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Security-Policy", CSP)
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Referrer-Policy", "no-referrer")
                for key, value in (extra or {}).items():
                    self.send_header(key, value)
                self.end_headers()

            def _reply(self, data, status=200):
                raw = json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8")
                self._headers(status, "application/json; charset=utf-8", len(raw))
                if self.command != "HEAD":
                    self.wfile.write(raw)

            def _guard(self, mutation=False):
                port = self.server.server_port
                names = set(self.server.allowed_hosts)
                hosts = {f"{name}:{port}" for name in names if name}
                values = self.headers.get_all("Host", [])
                if len(values) != 1:
                    raise DashboardError("Host không thuộc dashboard.", "forbidden_host", 403)
                value = values[0].lower()
                name = value.rsplit(":", 1)[0] if value.count(":") == 1 else value.strip("[]")
                try:
                    ipaddress.ip_address(name)
                    ip_literal = True
                except ValueError:
                    ip_literal = False
                # Sharing over LAN may arrive via another interface (WSL portproxy); an IP Host
                # literal is accepted, while a domain name still needs the allowlist.
                if value not in hosts and not (app._share_key and ip_literal):
                    raise DashboardError("Host không thuộc dashboard.", "forbidden_host", 403)
                if self.path.startswith("/api") or urlsplit(self.path).path in ("/login", "/logout"):
                    origins = self.headers.get_all("Origin", [])
                    if len(origins) > 1 or origins and origins[0].lower() not in {"http://" + host for host in hosts}:
                        raise DashboardError("Origin không được phép.", "forbidden_origin", 403)
                    if self.headers.get("Sec-Fetch-Site") == "cross-site":
                        raise DashboardError("Không cho phép yêu cầu cross-site.", "forbidden_origin", 403)
                    if mutation:
                        tokens = self.headers.get_all("X-Dashboard-Token", [])
                        if len(tokens) != 1 or not secrets.compare_digest(tokens[0], self.server.dashboard_token):
                            raise DashboardError("Thiếu token dashboard hợp lệ.", "csrf", 403)

            def _authorize(self, route):
                if app.accounts_enabled:
                    if self.command in ("GET", "HEAD") and _login_asset(route):
                        return
                    user = getattr(self, "dashboard_user", None)
                    if not user:
                        raise DashboardError("Cần đăng nhập.", "unauthorized", 401)
                    if ROLES[user["role"]] < ROLES[minimum_role(self.command, route)]:
                        raise DashboardError("Tài khoản không đủ quyền.", "forbidden", 403)

            def _cookie(self, name):
                values = [part.strip().partition("=")[2] for part in self.headers.get("Cookie", "").split(";")
                          if part.strip().partition("=")[0] == name]
                return values[0] if len(values) == 1 else ""

            def _audited_reply(self, result, action, target="", detail=None):
                app._audit(self, action, target, detail)
                self._reply(result)

            def _query(self):
                if len(self.path) > 4096:
                    raise DashboardError("URL quá dài.")
                parsed = urlsplit(self.path)
                if parsed.scheme or parsed.netloc:
                    raise DashboardError("Chỉ nhận đường dẫn cục bộ.", "invalid_path", 403)
                query = parse_qs(parsed.query, keep_blank_values=True, max_num_fields=20)
                if any(len(v) != 1 for v in query.values()):
                    raise DashboardError("Tham số bị lặp.")
                return parsed.path, {k: v[0] for k, v in query.items()}

            def _media(self, query):
                if set(query) != {"path"}:
                    raise DashboardError("Cần path media tương đối.")
                path = app.media_path(query["path"])
                with path.open("rb") as stream:
                    # Raw media paths may contain private names; use an opaque ID.
                    app._audit(self, "media_access", hashlib.sha256(query["path"].encode()).hexdigest(),
                               {"kind": "video" if path.suffix.lower() in VIDEO_TYPES else "image"})
                    size = os.fstat(stream.fileno()).st_size
                    start, end, status, extra = 0, size - 1, 200, {}
                    if path.suffix.lower() in VIDEO_TYPES:
                        extra["Accept-Ranges"] = "bytes"
                        requested = self.headers.get("Range")
                        if requested:
                            match = re.fullmatch(r"bytes=(\d*)-(\d*)", requested)
                            if not match or not any(match.groups()) or len(requested) > 80:
                                raise DashboardError("Range video không hợp lệ.", "invalid_range", 400)
                            left, right = match.groups()
                            if not left:
                                length = int(right)
                                start = max(0, size - length)
                            else:
                                start = int(left)
                                end = min(int(right), size - 1) if right else size - 1
                            if start > end or start >= size or (not left and int(right) == 0):
                                self._headers(416, "application/json", 0, {"Content-Range": f"bytes */{size}"})
                                return
                            status = 206
                            extra["Content-Range"] = f"bytes {start}-{end}/{size}"
                    length = max(0, end - start + 1)
                    self._headers(status, MEDIA_TYPES[path.suffix.lower()], length, extra)
                    if self.command != "HEAD":
                        stream.seek(start)
                        remaining = length
                        while remaining:
                            chunk = stream.read(min(65536, remaining))
                            if not chunk:
                                break
                            self.wfile.write(chunk)
                            remaining -= len(chunk)

            def _get(self):
                self._guard()
                route, q = self._query()
                self._authorize(route)
                if route in ('/api/health', '/healthz'):
                    if q:
                        raise DashboardError('Tình trạng hệ thống không nhận tham số.')
                    result = app.health()
                    self._reply({'ok': result['status'] == 'ok'} if route == '/healthz' else result)
                elif route == '/api/maintenance':
                    if q:
                        raise DashboardError('Bảo trì không nhận tham số.')
                    self._reply(app.maintenance())
                elif route == "/api/me":
                    user = getattr(self, "dashboard_user", None) or {}
                    self._reply({"username": user.get("username"), "role": user.get("role", "admin"),
                                 "accounts_enabled": app.accounts_enabled})
                elif route == "/api/users":
                    if q:
                        raise DashboardError("Danh sách tài khoản không nhận tham số.")
                    self._reply({"items": app._accounts.users()})
                elif route == "/api/audit":
                    if set(q) - {"limit", "offset", "username", "action"}:
                        raise DashboardError("Tham số audit không hợp lệ.")
                    self._reply({"items": app._accounts.audit_rows(int(q.get("limit", 100)), int(q.get("offset", 0)),
                                                                  q.get("username"), q.get("action"))})
                elif route == "/api/bootstrap":
                    self._reply(app.bootstrap(self.server.dashboard_token))
                elif route == "/api/watches":
                    if set(q) != {"db"}:
                        raise DashboardError("Theo dõi chỉ nhận tên database.")
                    self._reply(app.watches(q["db"]))
                elif route == "/api/jobs":
                    self._reply({"items": app.jobs()})
                elif re.fullmatch(r"/api/jobs/[a-f0-9]{32}", route):
                    self._reply(app.job(route.rsplit("/", 1)[1]))
                elif route == "/api/media":
                    self._media(q)
                elif route == "/api/message-media":
                    if set(q) - {"db", "id", "kind"} or not re.fullmatch(r"[1-9][0-9]{0,18}", q.get("id", "")):
                        raise DashboardError("Cần ID tin nhắn hợp lệ và kind image/video nếu chọn phần.")
                    with app.read_db(q.get("db")) as conn:
                        result = app.message_media(conn, int(q["id"]), kind=q.get("kind"))
                    self._audited_reply(result, "media_access", q["id"], {"kind": result["kind"]})
                elif route.startswith('/api/cases/download/'):
                    from ..evidence import EXPORT_PATTERN
                    from ..private_io import private_directory
                    import stat
                    name = route.rsplit('/', 1)[1]
                    if q or not EXPORT_PATTERN.fullmatch(name):
                        raise DashboardError('Tên gói không hợp lệ.', 'not_found', 404)
                    try:
                        with private_directory(ds.JSON_DIR / 'exports') as fd:
                            descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
                            with os.fdopen(descriptor, 'rb') as stream:
                                info = os.fstat(stream.fileno())
                                if not stat.S_ISREG(info.st_mode):
                                    raise DashboardError('Không tìm thấy gói.', 'not_found', 404)
                                self._headers(200, 'application/zip', info.st_size,
                                    {'Content-Disposition': f'attachment; filename="{name}"'})
                                if self.command != 'HEAD':
                                    while chunk := stream.read(65536):
                                        self.wfile.write(chunk)
                    except OSError:
                        raise DashboardError('Không tìm thấy gói.', 'not_found', 404) from None
                elif route.startswith("/api/"):
                    with app.read_db(q.pop("db", None)) as conn:
                        if route == '/api/cases':
                            if set(q) - {'status'}:
                                raise DashboardError('Chỉ nhận bộ lọc trạng thái.')
                            result = app.cases_read(conn, status=q.get('status'))
                        elif re.fullmatch(r'/api/cases/[1-9][0-9]*', route):
                            if q:
                                raise DashboardError('Chi tiết hồ sơ không nhận bộ lọc.')
                            result = app.cases_read(conn, int(route.rsplit('/', 1)[1]))
                        elif route == '/api/spread/searches' or re.fullmatch(r'/api/spread/searches/[1-9][0-9]*', route):
                            result = app.content_searches(conn, q, int(route.rsplit('/', 1)[1]) if route != '/api/spread/searches' else None)
                        elif route in ('/api/spread/graph', '/api/spread/clusters', '/api/spread/operators'):
                            result = app.spread(conn, route.rsplit('/', 1)[1], q)
                        elif route == "/api/overview":
                            result = app.overview(conn)
                        elif route == '/api/trends':
                            # All aggregates see one snapshot while watch writes.
                            conn.execute('BEGIN')
                            result = app.trends(conn, q)
                        elif route == '/api/reviews':
                            if set(q) - {'status', 'source', 'min_score', 'order', 'limit', 'offset'}:
                                raise DashboardError('Tham số hàng đợi duyệt không hợp lệ.')
                            try:
                                limit, offset = int(q.get('limit', '20')), int(q.get('offset', '0'))
                                min_score = int(q['min_score']) if 'min_score' in q else None
                            except ValueError:
                                raise DashboardError('limit/offset/min_score phải là số nguyên.') from None
                            result = app.review_queue(conn, status=q.get('status', 'pending'),
                                source=q.get('source', ''), min_score=min_score, order=q.get('order', 'score'),
                                limit=limit, offset=offset)
                        elif route == '/api/message':
                            if set(q) != {'id'} or not re.fullmatch(r'[1-9][0-9]{0,12}', q.get('id', '')):
                                raise DashboardError('Cần ID tin nhắn hợp lệ.')
                            result = app.message_detail(conn, int(q['id']))
                            app._audit(self, "message_view", q['id'])
                        elif route == "/api/messages":
                            if q.pop("ids_only", "") == "1":
                                result = app.message_ids(conn, q.get("query", ""), q.get("label", ""), q.get("level", ""), q.get("username", ""), q.get("ids", ""), q.get("source", ""), kind=q.get("kind", ""), telegram_status=q.get("telegram_status", ""), author=q.get("author", ""))
                            else:
                                try:
                                    limit, offset = int(q.get("limit", "20")), int(q.get("offset", "0"))
                                except ValueError:
                                    raise DashboardError("limit/offset phải là số nguyên.") from None
                                result = app.messages(conn, q.get("query", ""), q.get("label", ""), q.get("level", ""), limit, offset, q.get("username", ""), q.get("ids", ""), q.get("source", ""), q.get("kind", ""), q.get("telegram_status", ""), author=q.get("author", ""))
                        elif re.fullmatch(r"/api/messages/[1-9][0-9]{0,12}", route):
                            result = app.message_detail(conn, int(route.rsplit("/", 1)[1]))
                            app._audit(self, "message_view", route.rsplit("/", 1)[1])
                        elif route == "/api/reach":
                            result = app.reach(conn, q)
                        elif route == "/api/sources":
                            items = app.sources(conn)
                            result = {"items": items, "total": conn.execute("SELECT COUNT(*) FROM entities").fetchone()[0]}
                        elif route == "/api/search-results":
                            try:
                                limit = int(q.get("limit", "100"))
                            except ValueError:
                                raise DashboardError("limit phải là số nguyên.") from None
                            run_id = q.get("run_id")
                            if run_id is not None:
                                try:
                                    run_id = int(run_id)
                                except ValueError:
                                    raise DashboardError("run_id phải là số nguyên.") from None
                            exclude = q.get("exclude_collected", "1") not in ("0", "false", "False")
                            result = app.search_results(conn, limit, run_id, exclude)
                        elif route == "/api/runs":
                            result = {"items": app.runs(conn), "total": conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0]}
                        elif route == "/api/profiles":
                            result = app.profiles(conn, q.get("query", ""))
                        elif route == "/api/images":
                            if set(q) - {'analysis'}:
                                raise DashboardError("Ảnh chỉ nhận tên cơ sở dữ liệu và analysis; quét và bản ghi luôn có giới hạn.")
                            selected = q.get('analysis')
                            if selected is not None and not re.fullmatch(r'[1-9][0-9]{0,9}', selected):
                                raise DashboardError("analysis phải là ID số dương.")
                            result = app.images(conn, int(selected) if selected is not None else None)
                        elif route == "/api/videos":
                            result = app.videos(conn)
                        else:
                            raise DashboardError("Không tìm thấy API.", "unknown_api", 404)
                    self._reply(result)
                else:
                    # Only whitelisted asset types in the dedicated package directory.
                    name = "index.html" if route == "/" else unquote(route).lstrip("/")
                    path = ds.STATIC_DIR / name
                    allowed = {".html", ".css", ".js", ".woff", ".woff2", ".png", ".jpg", ".jpeg", ".webp", ".svg", ".ico"}
                    if Path(name).is_absolute() or ".." in Path(name).parts or "\\" in name or path.suffix.lower() not in allowed or not path.resolve().is_relative_to(ds.STATIC_DIR.resolve()) or path.is_symlink() or not path.is_file():
                        raise DashboardError("Không tìm thấy tài nguyên.", "not_found", 404)
                    if path.stat().st_size > 10 * 1024 * 1024:
                        raise DashboardError("Tài nguyên quá lớn.", "not_found", 404)
                    raw = path.read_bytes()
                    self._headers(200, mimetypes.guess_type(path.name)[0] or "application/octet-stream", len(raw))
                    if self.command != "HEAD":
                        self.wfile.write(raw)

            def _post(self):
                self._guard(mutation=True)
                route, q = self._query()
                self._authorize(route)
                if route == "/logout":
                    app._accounts.logout(self._cookie("dashboard_session"))
                    app._audit(self, "logout")
                    self._headers(200, "application/json", 2, {"Set-Cookie": "dashboard_session=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0"})
                    self.wfile.write(b"{}")
                    return
                if q or self.headers.get("Transfer-Encoding") or self.headers.get_content_type() != "application/json":
                    raise DashboardError("Cần JSON, không nhận query hoặc transfer encoding.")
                lengths = self.headers.get_all("Content-Length", [])
                if len(lengths) != 1 or not lengths[0].isdigit() or not 0 < int(lengths[0]) <= MAX_BODY:
                    raise DashboardError("JSON phải có Content-Length từ 1 đến 65536.")
                raw = self.rfile.read(int(lengths[0]))
                try:
                    def pairs(values):
                        result = {}
                        for k, v in values:
                            if k in result:
                                raise ValueError()
                            result[k] = v
                        return result
                    data = json.loads(raw, object_pairs_hook=pairs, parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
                except (ValueError, UnicodeError, RecursionError):
                    raise DashboardError("JSON không hợp lệ.") from None
                if route == '/api/maintenance/policy':
                    self._audited_reply(app.maintenance(data), 'maintenance_policy_change',
                                        detail={'keys': sorted(data)})
                elif route == '/api/maintenance/run':
                    if data != {}:
                        raise DashboardError('Chạy bảo trì không nhận tham số.')
                    self._audited_reply(app.maintenance(run=True), 'maintenance_run')
                elif route == '/api/cases':
                    self._reply(app.case_mutation(None, 'create', data, self))
                elif re.fullmatch(r'/api/cases/[1-9][0-9]*/(?:update|status|add-item|remove-item|note|export|delete)', route):
                    self._reply(app.case_mutation(int(route.split('/')[3]), route.rsplit('/', 1)[1], data, self))
                elif route == "/api/settings":
                    self._audited_reply(app.settings(data),
                                        "alert_config_change" if isinstance(data, dict) and set(data) == {"alerts"} else "settings_change",
                                        "", {"keys": sorted(data["alerts"]) if isinstance(data, dict) and isinstance(data.get("alerts"), dict) else sorted(data)})
                elif route == "/api/alerts/test":
                    if data != {}:
                        raise DashboardError("Cảnh báo thử không nhận tham số.")
                    self._audited_reply(app.alert_test(), "alert_test")
                elif route == "/api/watches":
                    result = app.create_watch(data)
                    self._audited_reply(result, "watch_create", result["watch"]["id"])
                elif re.fullmatch(r"/api/watches/[a-f0-9]{32}/(?:pause|resume|delete|options)", route):
                    watch_id, action = route.split("/")[3], route.rsplit("/", 1)[1]
                    self._audited_reply(app.change_watch(watch_id, action, data),
                                        "watch_options_change" if action == "options" else "watch_" + action, watch_id)
                elif route == "/api/jobs":
                    job = app.submit(data)
                    detail = {"kind": job["kind"], "db": job["params"]["db"]}
                    app._audit(self, "job_submit", job["id"], detail)
                    if job["kind"] in ("db_backup", "db_export"):
                        app._audit(self, "backup" if job["kind"] == "db_backup" else "export", job["id"], detail)
                    self._reply({"job": job})
                elif route == "/api/delete-source":
                    self._audited_reply(app.delete_source(data), "delete_source", data["entity_id"])
                elif route == "/api/delete-message":
                    self._audited_reply(app.delete_message(data), "delete_message", data["id"])
                elif route == '/api/review':
                    self._audited_reply(app.add_review(data, request=self), "review", data["message_id"], {"status": data["status"]})
                elif route == "/api/users":
                    if not isinstance(data, dict) or set(data) != {"username", "password", "role"}:
                        raise DashboardError("Tạo tài khoản cần username, password, role.")
                    self._reply({"user": app._accounts.add(data["username"], data["password"], data["role"],
                                actor=getattr(self, "dashboard_user", None), client=self.client_address[0])})
                elif re.fullmatch(r"/api/users/[1-9][0-9]*/(?:set-role|disable|enable|reset-password)", route):
                    user_id, action = int(route.split("/")[3]), route.rsplit("/", 1)[1]
                    field = {"set-role": "role", "reset-password": "password"}.get(action)
                    if not isinstance(data, dict) or set(data) != ({field} if field else set()):
                        raise DashboardError("Thông tin thay đổi tài khoản không hợp lệ.")
                    user = next((u for u in app._accounts.users() if u["id"] == user_id), None)
                    if not user:
                        raise DashboardError("Không tìm thấy tài khoản.", "not_found", 404)
                    self._reply({"user": app._accounts.change(user["username"], action, data.get(field),
                                actor=getattr(self, "dashboard_user", None), client=self.client_address[0])})
                elif re.fullmatch(r"/api/jobs/[a-f0-9]{32}/cancel", route):
                    if data != {}:
                        raise DashboardError("Huỷ tác vụ nhận object rỗng.")
                    self._audited_reply(app.cancel(route.split("/")[3]), "job_cancel", route.split("/")[3])
                else:
                    raise DashboardError("Không tìm thấy API.", "unknown_api", 404)

            def _run(self, action):
                self.connection.settimeout(10)
                try:
                    action()
                except DashboardError as exc:
                    self._reply({"error": str(exc), "code": exc.code}, exc.status)
                except (BrokenPipeError, ConnectionResetError, TimeoutError):
                    pass
                except (ValueError, TypeError, OSError, sqlite3.Error):
                    self._reply({"error": "Không xử lý được yêu cầu; dữ liệu hoặc đường dẫn không hợp lệ.", "code": "invalid_input"}, 400)

            def _share_gate(self):
                if app.accounts_enabled:
                    self._guard()
                    route = urlsplit(self.path).path
                    if self.command in ("GET", "HEAD") and _login_asset(route):
                        return True
                    self.dashboard_user = app._accounts.session(self._cookie("dashboard_session"))
                    if self.dashboard_user:
                        return True
                    if self.command in ("GET", "HEAD") and not route.startswith("/api/") and route != '/healthz':
                        self._headers(302, "text/plain", 0, {"Location": "/login"})
                    else:
                        self._reply({"error": "Cần đăng nhập.", "code": "unauthorized"}, 401)
                    return False
                if app._share_key is None or ds.loopback_client(self.client_address[0]):
                    return True
                decision = app._access(self)
                if decision is None:
                    return True
                status, body = _login_page(401)
                self._headers(status, "text/html; charset=utf-8", len(body))
                if self.command != "HEAD":
                    self.wfile.write(body)
                return False

            def _login(self):
                if app.accounts_enabled:
                    return self._account_login()
                parsed = urlsplit(self.path)
                if parsed.path != "/login":
                    return self._share_gate() and self._run(self._post)
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    length = 0
                if length <= 0 or length > 2048:
                    status, page = _login_page(400)
                    self._headers(status, "text/html; charset=utf-8", len(page))
                    self.wfile.write(page)
                    return
                form = parse_qs(self.rfile.read(length).decode("utf-8", "replace"), keep_blank_values=True)
                supplied = (form.get("key") or [""])[0]
                address = self.client_address[0]
                # Check and update atomically so concurrent requests cannot bypass the limit.
                with app._login_lock:
                    if not app._allow_login_attempt(address):
                        status = 429
                    elif secrets.compare_digest(supplied, app._share_key or ""):
                        app._login_failures.pop(address, None)
                        status = 302
                    else:
                        app._login_failures.setdefault(address, []).append(time.monotonic())
                        status = 401
                self.dashboard_user = {"username": "unknown", "role": ""}
                app._audit(self, "login_ok" if status == 302 else "login_failed")
                if status == 429:
                    body = "Quá nhiều lần thử; chờ vài phút rồi thử lại.".encode()
                    self._headers(429, "text/plain; charset=utf-8", len(body))
                    self.wfile.write(body)
                    return
                if status == 302:
                    self.send_response(302)
                    self.send_header("Location", "/")
                    self.send_header("Set-Cookie", f"dashboard_access={app._access_token}; Path=/; HttpOnly; SameSite=Lax; Max-Age=604800")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                status, page = _login_page(401)
                self._headers(status, "text/html; charset=utf-8", len(page))
                self.wfile.write(page)

            def _account_login(self):
                self._guard()
                route, q = self._query()
                if route != "/login" or q or self.headers.get("Transfer-Encoding") or self.headers.get_content_type() != "application/x-www-form-urlencoded":
                    raise DashboardError("Cần form đăng nhập hợp lệ.")
                lengths = self.headers.get_all("Content-Length", [])
                if len(lengths) != 1 or not lengths[0].isdigit() or not 0 < int(lengths[0]) <= 2048:
                    raise DashboardError("Form đăng nhập quá lớn hoặc không hợp lệ.")
                form = parse_qs(self.rfile.read(int(lengths[0])).decode("utf-8", "replace"), keep_blank_values=True, max_num_fields=4)
                if set(form) != {"username", "password"} or any(len(v) != 1 for v in form.values()):
                    raise DashboardError("Cần username và password.")
                username, password = form["username"][0], form["password"][0]
                address, normalized = self.client_address[0], username.lower()
                with app._login_lock:
                    allowed = app._allow_login_attempt(address)
                    now = ds.time.monotonic()
                    for name, failures in list(app._username_login_failures.items()):
                        failures = [at for at in failures if now - at < 600]
                        if failures:
                            app._username_login_failures[name] = failures
                        else:
                            del app._username_login_failures[name]
                    allowed = allowed and len(app._username_login_failures.get(normalized, [])) < 10
                    user = app._accounts.user(username)
                    status = 429 if not allowed else 401
                    token = None
                    if allowed:
                        # A dummy scrypt also runs for unknown users; errors stay generic.
                        encoded = user["password_hash"] if user else app._dummy_password_hash
                        valid = verify_password(password, encoded)
                        if valid and user and not user["disabled"]:
                            try:
                                token = app._accounts.new_session(user)
                            except DashboardError:
                                pass  # A concurrent disable/reset invalidated the credentials.
                        if token:
                            app._login_failures.pop(address, None)
                            app._username_login_failures.pop(normalized, None)
                            status = 302
                        else:
                            app._login_failures.setdefault(address, []).append(now)
                            app._username_login_failures.setdefault(normalized, []).append(now)
                    self.dashboard_user = {"username": user["username"], "role": user["role"]} if user else {"username": "unknown", "role": ""}
                    app._audit(self, "login_ok" if token else "login_failed")
                if token:
                    self._headers(302, "text/plain", 0, {"Location": "/", "Set-Cookie":
                                  f"dashboard_session={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age=604800"})
                else:
                    status, page = _login_page(status, accounts=True, login_failed=True)
                    self._headers(status, "text/html; charset=utf-8", len(page))
                    self.wfile.write(page)

            def do_GET(self):
                def get():
                    if host in ('127.0.0.1', '::1', 'localhost') and urlsplit(self.path).path == '/healthz':
                        self._guard()
                        if urlsplit(self.path).query:
                            raise DashboardError('healthz không nhận tham số.')
                        self._reply({'ok': app.health()['status'] == 'ok'})
                    elif app.accounts_enabled and urlsplit(self.path).path == "/login":
                        self._guard()
                        status, page = _login_page(200, accounts=True)
                        self._headers(status, "text/html; charset=utf-8", len(page))
                        if self.command != "HEAD":
                            self.wfile.write(page)
                    elif self._share_gate():
                        self._get()
                self._run(get)

            def do_HEAD(self):
                self.do_GET()

            def do_POST(self):
                if app.accounts_enabled and urlsplit(self.path).path == "/login":
                    return self._run(self._account_login)
                if (app._share_key is not None and not ds.loopback_client(self.client_address[0])
                        and urlsplit(self.path).path == "/login"):
                    return self._login()
                self._run(lambda: self._share_gate() and self._post())

            def do_OPTIONS(self):
                self._run(lambda: (_ for _ in ()).throw(DashboardError("Không bật CORS.", "forbidden", 403)))

        class Server(ThreadingHTTPServer):
            daemon_threads = True
            request_queue_size = 16

            def __init__(self, address, handler):
                super().__init__(address, handler)
                self.allowed_hosts = allowed_hosts

            def server_close(self):
                super().server_close()
                app.close()

        server = Server((host, port), Handler)
        server.dashboard_token = secrets.token_urlsafe(32)
        return server

    def _allow_login_attempt(self, address: str) -> bool:
        """Check the failure limit, removing expired failures for every client."""
        now = time.monotonic()
        with self._login_lock:
            for client, failures in list(self._login_failures.items()):
                attempts = [stamp for stamp in failures if now - stamp < 600]
                if attempts:
                    self._login_failures[client] = attempts
                else:
                    del self._login_failures[client]
            return len(self._login_failures.get(address, [])) < 10

    def _access(self, handler):
        """Allow the access cookie or static assets; otherwise request login."""
        key = self._share_key
        if not key:
            return None
        token = self._access_token or ""
        cookie = handler.headers.get("Cookie", "")
        for part in cookie.split(";"):
            name, _, value = part.strip().partition("=")
            if name == "dashboard_access" and secrets.compare_digest(value, token):
                return None
        parsed = urlsplit(handler.path)
        if parsed.path.startswith("/assets/") or parsed.path in ("/style.css", "/logo.svg", "/favicon.ico"):
            return None
        return ("login", 401)


def _login_page(status=401, accounts=False, *, login_failed=False):
    body = (
        "<!doctype html><html lang=\"vi\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
        "<title>Đăng nhập dashboard</title><link rel=\"stylesheet\" href=\"/style.css\"></head>"
        "<body class=\"auth-body\"><main class=\"auth-card\">"
        "<img class=\"auth-logo\" src=\"/logo.svg\" width=\"88\" height=\"88\" alt=\"\">"
        "<h1>Telegram OSINT System</h1>"
        "<p>Dashboard này được chia sẻ trong mạng LAN. Nhập khóa truy cập để tiếp tục.</p>"
        "<form method=\"post\" action=\"/login\" novalidate><label for=\"key\">Khóa truy cập</label>"
        "<input id=\"key\" name=\"key\" type=\"password\" autocomplete=\"current-password\" required>"
        "<button type=\"submit\">Mở dashboard</button></form>"
        "<p class=\"muted\">Chỉ chia sẻ khóa với người bạn tin cậy; dashboard dùng được phiên Telegram của bạn.</p>"
        "</main></body></html>"
    ).encode("utf-8")
    if accounts:
        message = ("Đã thử đăng nhập quá nhiều lần. Vui lòng thử lại sau." if status == 429 else
                   "Thông tin đăng nhập không hợp lệ.") if login_failed else ""
        body = ("<!doctype html><html lang=\"vi\"><head><meta charset=\"utf-8\">"
                "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
                "<title>Đăng nhập dashboard</title><link rel=\"stylesheet\" href=\"/style.css\">"
                "<link rel=\"stylesheet\" href=\"/assets/fonts/fonts.css\">"
                "<link rel=\"stylesheet\" href=\"/assets/fonts/inter.css\"></head><body class=\"auth-body\"><main class=\"auth-card\"><img class=\"auth-logo\" src=\"/logo.svg\" width=\"88\" height=\"88\" alt=\"\"><h1>Telegram OSINT System</h1>"
                "<p>Đăng nhập tài khoản để mở dashboard.</p>"
                + (f'<p class="field-error" role="alert">{message}</p>' if message else "")
                + '<form method="post" action="/login" novalidate><label for="username">Tên tài khoản</label>'
                '<input id="username" name="username" autocomplete="username" required maxlength="64" autofocus>'
                '<label for="password">Mật khẩu</label>'
                '<input id="password" name="password" type="password" autocomplete="current-password" required>'
                '<button class="btn btn--primary" type="submit">Đăng nhập</button></form></main></body></html>').encode()
    return status, body
