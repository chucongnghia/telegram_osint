"""HTTP request handling, server construction, and shared-access login."""
from __future__ import annotations

import ipaddress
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
                if self.path.startswith("/api"):
                    origins = self.headers.get_all("Origin", [])
                    if len(origins) > 1 or origins and origins[0].lower() not in {"http://" + host for host in hosts}:
                        raise DashboardError("Origin không được phép.", "forbidden_origin", 403)
                    if self.headers.get("Sec-Fetch-Site") == "cross-site":
                        raise DashboardError("Không cho phép yêu cầu cross-site.", "forbidden_origin", 403)
                    if mutation:
                        tokens = self.headers.get_all("X-Dashboard-Token", [])
                        if len(tokens) != 1 or not secrets.compare_digest(tokens[0], self.server.dashboard_token):
                            raise DashboardError("Thiếu token dashboard hợp lệ.", "csrf", 403)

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
                if route == "/api/bootstrap":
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
                    self._reply(result)
                elif route.startswith("/api/"):
                    with app.read_db(q.pop("db", None)) as conn:
                        if route == "/api/overview":
                            result = app.overview(conn)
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
                        elif route == "/api/messages":
                            if q.pop("ids_only", "") == "1":
                                result = app.message_ids(conn, q.get("query", ""), q.get("label", ""), q.get("level", ""), q.get("username", ""), q.get("ids", ""), q.get("source", ""), kind=q.get("kind", ""))
                            else:
                                try:
                                    limit, offset = int(q.get("limit", "20")), int(q.get("offset", "0"))
                                except ValueError:
                                    raise DashboardError("limit/offset phải là số nguyên.") from None
                                result = app.messages(conn, q.get("query", ""), q.get("label", ""), q.get("level", ""), limit, offset, q.get("username", ""), q.get("ids", ""), q.get("source", ""), q.get("kind", ""))
                        elif re.fullmatch(r"/api/messages/[1-9][0-9]{0,12}", route):
                            result = app.message_detail(conn, int(route.rsplit("/", 1)[1]))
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
                            if q:
                                raise DashboardError("Ảnh chỉ nhận tên cơ sở dữ liệu; quét và bản ghi luôn có giới hạn.")
                            result = app.images(conn)
                        elif route == "/api/videos":
                            result = app.videos(conn)
                        else:
                            raise DashboardError("Không tìm thấy API.", "not_found", 404)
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
                if route == "/api/settings":
                    self._reply(app.settings(data))
                elif route == "/api/watches":
                    self._reply(app.create_watch(data))
                elif re.fullmatch(r"/api/watches/[a-f0-9]{32}/(?:pause|resume|delete)", route):
                    self._reply(app.change_watch(route.split("/")[3], route.rsplit("/", 1)[1], data))
                elif route == "/api/jobs":
                    self._reply({"job": app.submit(data)}, 200)
                elif route == "/api/delete-source":
                    self._reply(app.delete_source(data))
                elif route == "/api/delete-message":
                    self._reply(app.delete_message(data))
                elif route == '/api/review':
                    self._reply(app.add_review(data, request=self))
                elif re.fullmatch(r"/api/jobs/[a-f0-9]{32}/cancel", route):
                    if data != {}:
                        raise DashboardError("Huỷ tác vụ nhận object rỗng.")
                    self._reply(app.cancel(route.split("/")[3]))
                else:
                    raise DashboardError("Không tìm thấy API.", "not_found", 404)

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

            def do_GET(self):
                if not self._share_gate():
                    return
                self._run(self._get)

            def do_HEAD(self):
                if not self._share_gate():
                    return
                self._run(self._get)

            def do_POST(self):
                if (app._share_key is not None and not ds.loopback_client(self.client_address[0])
                        and urlsplit(self.path).path == "/login"):
                    return self._login()
                if not self._share_gate():
                    return
                self._run(self._post)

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


def _login_page(status=401):
    body = (
        "<!doctype html><html lang=\"vi\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
        "<title>Đăng nhập dashboard</title><link rel=\"stylesheet\" href=\"/style.css\"></head>"
        "<body class=\"auth-body\"><main class=\"auth-card\">"
        "<h1>Telegram OSINT System</h1>"
        "<p>Dashboard này được chia sẻ trong mạng LAN. Nhập khóa truy cập để tiếp tục.</p>"
        "<form method=\"post\" action=\"/login\"><label for=\"key\">Khóa truy cập</label>"
        "<input id=\"key\" name=\"key\" type=\"password\" autocomplete=\"current-password\" required>"
        "<button type=\"submit\">Mở dashboard</button></form>"
        "<p class=\"muted\">Chỉ chia sẻ khóa với người bạn tin cậy; dashboard dùng được phiên Telegram của bạn.</p>"
        "</main></body></html>"
    ).encode("utf-8")
    return status, body
