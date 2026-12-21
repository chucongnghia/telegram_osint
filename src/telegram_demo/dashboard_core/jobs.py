"""Job history, queues, workers, child processes, and cancellation."""
from __future__ import annotations

import json
import fcntl
import os
import queue
import re
import signal
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from collections import deque
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from ..message_parts import attach_message_parts
from ..private_io import ensure_private_db_file, private_directory, unlink_private_file
from ..retention import JOB_JSON_PATTERN, LIVE_LOCK_SUFFIX
from ..sqlite_util import enable_wal

from .common import (
    CANCEL_GRACE_SECONDS,
    DashboardError,
    IMAGE_OCR_TYPES,
    KILL_GRACE_SECONDS,
    LANE_WORKERS,
    LONG_JOB_KINDS,
    TERMINAL,
    TERMINATE_GRACE_SECONDS,
    VIDEO_TYPES,
    WORKER_POLL_SECONDS,
    _now,
    _number_text,
    _text,
)


class JobStore:
    """Lưu lịch sử tác vụ dashboard trong một SQLite riêng (bền qua lần chạy server)."""

    SCHEMA = """
    CREATE TABLE IF NOT EXISTS dashboard_jobs (
        id TEXT PRIMARY KEY, kind TEXT NOT NULL, status TEXT NOT NULL,
        created_at TEXT NOT NULL, started_at TEXT, ended_at TEXT,
        exit_code INTEGER, params_json TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS dashboard_job_logs (
        job_id TEXT NOT NULL REFERENCES dashboard_jobs(id) ON DELETE CASCADE,
        seq INTEGER NOT NULL, at TEXT NOT NULL, line TEXT NOT NULL,
        PRIMARY KEY(job_id, seq)
    );
    CREATE INDEX IF NOT EXISTS idx_dashboard_jobs_created ON dashboard_jobs(created_at);
    """

    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        ensure_private_db_file(path)
        self.path = path
        self._lock = threading.Lock()
        self.conn = sqlite3.connect(path, timeout=10, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        with self._lock:
            enable_wal(self.conn, timeout=10)
            self.conn.execute("PRAGMA synchronous=NORMAL")
            self.conn.executescript(self.SCHEMA)
            self.conn.commit()
        # A shared lease lets CLI cleanup distinguish a live dashboard from
        # interrupted jobs in durable history, without probing network sockets.
        with private_directory(path.parent) as directory:
            self._lease = os.open(path.name + LIVE_LOCK_SUFFIX,
                                  os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600, dir_fd=directory)
        os.fchmod(self._lease, 0o600)
        try:
            fcntl.flock(self._lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            pass  # Another dashboard still owns its recorded jobs.
        else:
            with self.conn:
                self.conn.execute("UPDATE dashboard_jobs SET status='failed',ended_at=? "
                                  "WHERE status NOT IN ('succeeded','failed','cancelled')", (_now(),))
        fcntl.flock(self._lease, fcntl.LOCK_SH)

    def record(self, job: dict) -> None:
        with self._lock:
            self.conn.execute(
                "INSERT OR REPLACE INTO dashboard_jobs VALUES(?,?,?,?,?,?,?,?)",
                (job["id"], job["kind"], job["status"], job["created_at"], job["started_at"],
                 job["ended_at"], job["exit_code"], json.dumps(job["params"], ensure_ascii=False)))
            self.conn.commit()

    def update(self, job: dict) -> None:
        with self._lock:
            self.conn.execute(
                "UPDATE dashboard_jobs SET status=?, started_at=?, ended_at=?, exit_code=? WHERE id=?",
                (job["status"], job["started_at"], job["ended_at"], job["exit_code"], job["id"]))
            self.conn.commit()

    def append(self, job_id: str, line: str) -> None:
        with self._lock:
            row = self.conn.execute("SELECT COALESCE(MAX(seq),0)+1 FROM dashboard_job_logs WHERE job_id=?",
                                    (job_id,)).fetchone()
            self.conn.execute("INSERT INTO dashboard_job_logs VALUES(?,?,?,?)",
                              (job_id, row[0], _now(), line[:4000]))
            self.conn.commit()

    def logs(self, job_id: str, limit: int = 500) -> list[str]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT line FROM dashboard_job_logs WHERE job_id=? ORDER BY seq DESC LIMIT ?",
                (job_id, max(1, min(int(limit), 5000)))).fetchall()
        return [row[0] for row in reversed(rows)]

    def recent(self, limit: int = 40, log_limit: int = 100) -> list[dict]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM dashboard_jobs ORDER BY created_at DESC LIMIT ?",
                (max(1, min(int(limit), 200)),)).fetchall()
        jobs = []
        for row in rows:
            try:
                params = json.loads(row["params_json"])
            except (TypeError, ValueError):
                params = {}
            jobs.append({"id": row["id"], "kind": row["kind"], "status": row["status"],
                         "created_at": row["created_at"], "started_at": row["started_at"],
                         "ended_at": row["ended_at"], "exit_code": row["exit_code"],
                         "params": params if isinstance(params, dict) else {},
                         "logs": self.logs(row["id"], log_limit)})
        return jobs

    def prune(self, keep: int = 500) -> None:
        with self._lock:
            self.conn.execute(
                "DELETE FROM dashboard_jobs WHERE id NOT IN (SELECT id FROM dashboard_jobs ORDER BY created_at DESC LIMIT ?)",
                (max(1, int(keep)),))
            self.conn.commit()

    def close(self) -> None:
        with self._lock:
            try:
                self.conn.close()
            except sqlite3.Error:
                pass
            if self._lease is not None:
                os.close(self._lease)
                self._lease = None


class JobsMixin:
    def _open_store(self):
        """Mở kho nhật ký tác vụ bền; lỗi kho không được làm hỏng dashboard."""
        from .. import dashboard_service as ds

        try:
            store = ds.JobStore(ds.DATA_DIR / "dashboard.sqlite3")
            store.prune(500)
            for record in reversed(store.recent(40, log_limit=200)):
                job = dict(record)
                job["logs"] = deque(job.get("logs") or [], maxlen=200)
                job["_argv"] = None
                job["_db"] = None
                job["_drained"] = True
                self._jobs[job["id"]] = job
            self._store = store
        except (sqlite3.Error, OSError) as exc:
            self._store = None
            print(f"[!] Không mở được kho nhật ký tác vụ: {exc}", file=sys.stderr)

    def _job_view(self, job):
        return {k: (list(v) if k == "logs" else dict(v) if k == "params" else v) for k, v in job.items() if not k.startswith("_")}

    def jobs(self):
        with self._lock:
            return [self._job_view(job) for job in reversed(list(self._jobs.values()))]

    def job(self, job_id):
        with self._lock:
            job = self._jobs.get(job_id)
            if job is not None:
                return self._job_view(job)
        if self._store is not None:
            for record in self._store.recent(500, log_limit=500):
                if record["id"] == job_id:
                    return {k: (list(v) if k == "logs" else v) for k, v in record.items()}
        raise DashboardError("Không tìm thấy tác vụ.", "not_found", 404)

    def submit(self, data):
        if not isinstance(data, dict) or set(data) - {"kind", "db", "params"}:
            raise DashboardError("Tác vụ phải gồm kind, db và params.")
        kind = _text(data.get("kind", ""), "kind", 40, True)
        lane = "long" if kind in LONG_JOB_KINDS else "short"
        job_queue = self._queues[lane]
        job_id = uuid.uuid4().hex
        argv, params, db = self.build_job(kind, data.get("db"), data.get("params", {}), job_id)
        job = {"id": job_id, "kind": kind, "status": "queued", "created_at": _now(), "started_at": None,
               "ended_at": None, "exit_code": None, "params": {"db": db.name, **params}, "logs": deque(maxlen=100),
               "_argv": argv, "_db": db, "_drained": False}
        with self._lock:
            if self._closed:
                raise DashboardError("Dashboard đang đóng.", "closed", 409)
            def guard_keys(item):
                p = item.get('params', {})
                keys = set()
                if item.get('kind') == 'content_search':
                    keys.add(('content_search', p.get('message_id')))
                if item.get('kind') == 'forward_origins':
                    keys.add(('forward_origins',))
                if item.get('kind') == 'message_extract':
                    keys.add(('part', p.get('message_id'), p.get('part_type')))
                if item.get('kind') in ('image_reanalyze', 'image_reanalyze_failed'):
                    keys.update(('image', aid) for aid in p.get('image_ids', []))
                    keys.update(('part', mid, 'image') for mid in p.get('message_ids', []))
                    if item.get('kind') == 'image_reanalyze_failed':
                        keys.add(('image_batch',))
                if item.get('kind') in ('image_translate', 'video_translate'):
                    media_kind = item['kind'].split('_')[0]
                    keys.add(('translate', media_kind, p.get(media_kind + '_id')))
                return keys
            keys = guard_keys(job)
            if keys and any(current['status'] not in TERMINAL
                   and current.get('params', {}).get('db') == job['params'].get('db')
                   and guard_keys(current) & keys for current in self._jobs.values()):
                message = ("Tin này đang có tác vụ tìm kiếm; hãy chờ kết quả." if kind == 'content_search'
                           else "Đang có tác vụ tra nguồn gốc chuyển tiếp; hãy chờ kết quả." if kind == 'forward_origins'
                           else "Bản phân tích này đang được dịch; hãy chờ kết quả." if kind in ('image_translate', 'video_translate')
                           else "Phần này đang có tác vụ trích xuất; hãy chờ kết quả.")
                raise DashboardError(message, "job_active", 409)
            if len(self._jobs) >= 40:
                completed = next((key for key, value in self._jobs.items() if value["status"] in TERMINAL and value["_drained"]), None)
                if completed is None:
                    raise DashboardError("Đã đạt giới hạn 40 tác vụ.", "queue_full", 409)
                del self._jobs[completed]
                self._cancelled.discard(completed)
            if job_queue.full():
                raise DashboardError(f"Hàng đợi {'theo dõi' if lane == 'long' else 'tác vụ ngắn'} đầy, hãy chờ tác vụ hiện tại.", "queue_full", 409)
            self._jobs[job_id] = job
            if self._store is not None:
                try:
                    self._store.record(self._job_view(job))
                except sqlite3.Error as exc:
                    self._log(job, f"Không lưu được nhật ký vào SQLite: {exc}")
            job_queue.put_nowait(job_id)
            workers = [worker for worker in self._workers[lane] if worker.is_alive()]
            self._workers[lane] = workers
            while len(workers) < LANE_WORKERS[lane]:
                worker = threading.Thread(target=self._work, args=(lane,),
                                          name=f"dashboard-{lane}-{len(workers) + 1}", daemon=True)
                workers.append(worker)
                worker.start()
            return self._job_view(job)

    def _sanitize(self, line):
        line = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", line)
        line = "".join(c for c in line if c == "\t" or 32 <= ord(c) != 127)
        with self._lock:
            values = set(self._redactions)
        values.update(v for k, v in os.environ.items() if v and re.search(r"KEY|TOKEN|SECRET|PASSWORD|API_HASH", k, re.I))
        for value in sorted(values, key=len, reverse=True):
            line = line.replace(value, "[đã ẩn]")
        line = re.sub(r"(?i)((?:api[_ -]?(?:key|hash|id)|auth[_ -]?key|bot[_ -]?token|authorization|password|secret)\s*[:=]\s*)\S+", r"\1[đã ẩn]", line)
        return line[:4000]

    def _log(self, job, line):
        line = self._sanitize(line)
        if line:
            with self._lock:
                job["logs"].append(line)
                if self._store is not None:
                    try:
                        self._store.append(job["id"], line)
                    except sqlite3.Error:
                        pass

    def _persist(self, job):
        if self._store is None:
            return
        try:
            self._store.update(job)
        except sqlite3.Error:
            pass

    def _backup(self, job):
        # The backup exception is explicit and runs only after a CSRF-protected submission.
        from .. import dashboard_service as ds

        directory = ds.DATA_DIR
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        target = directory / ("dashboard-backup_" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ") + "_" + job["id"][:8] + ".sqlite3")
        fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(fd)
        with self.read_db(job["_db"].name) as source:
            with closing(sqlite3.connect(target)) as destination:
                source.backup(destination, pages=100, progress=lambda *_: self._backup_progress(job))
        self._log(job, "Đã tạo bản sao SQLite: " + target.name)
        return 0

    def _backup_progress(self, job):
        if job["id"] in self._cancelled:
            raise DashboardError("Đã huỷ sao lưu.", "cancelled", 409)

    def _work(self, lane):
        job_queue = self._queues[lane]
        while True:
            try:
                job_id = job_queue.get(timeout=WORKER_POLL_SECONDS)
            except queue.Empty:
                if self._closed:
                    return
                continue
            job = self._jobs[job_id]
            try:
                with self._lock:
                    if self._closed or job_id in self._cancelled:
                        self._cancelled.add(job_id)
                        continue
                    job["status"], job["started_at"] = "running", _now()
                    self._persist(job)
                if job["kind"] == "db_backup":
                    code = self._backup(job)
                elif job["kind"] == "collect_analyze":
                    code = self._collect_analyze(job)
                else:
                    if job["kind"] == "message_extract":
                        with self._lock:
                            if job_id in self._cancelled:
                                continue
                        with self.read_db(job["_db"].name) as conn:
                            media = self.message_media(conn, job["params"]["message_id"], kind=job["params"]["part_type"])
                        # Revalidate the prepared reference and use the current DB
                        # URL's path if the original message changed while queued.
                        relative = parse_qs(urlsplit(media["url"]).query).get("path", [""])[0]
                        path = self.media_path(relative, IMAGE_OCR_TYPES if job["params"]["part_type"] == "image" else VIDEO_TYPES)
                        job["_argv"][job["_argv"].index("analyze") + 1] = str(path)
                    code = self._run_child(job, job["_argv"])
                with self._lock:
                    job["exit_code"] = code
                    job["status"] = "cancelled" if job_id in self._cancelled else "succeeded" if code == 0 else "failed"
                    self._persist(job)
            except DashboardError as exc:
                self._log(job, f"{exc.code}: {exc}")
                with self._lock:
                    job["status"] = "cancelled" if job_id in self._cancelled else "failed"
                    self._persist(job)
            except Exception:
                self._log(job, "Không hoàn tất tác vụ; kiểm tra môi trường/phiên bằng CLI. Chi tiết riêng tư đã được ẩn.")
                with self._lock:
                    job["status"] = "cancelled" if job_id in self._cancelled else "failed"
                    self._persist(job)
            finally:
                # Queue accounting must survive cleanup failure as well as CLI failure.
                try:
                    self._cleanup_job_json(job)
                except OSError as exc:
                    self._log(job, f"Không dọn được JSON tác vụ: {exc}")
                with self._lock:
                    self._processes.pop(job_id, None)
                    if job_id in self._cancelled:
                        job["status"] = "cancelled"
                    job["ended_at"] = _now()
                    job["_drained"] = True
                    self._persist(job)
                job_queue.task_done()

    def _cleanup_job_json(self, job):
        from .. import dashboard_service as ds

        argv = job.get("_argv") or []
        name = f"dashboard_{job['id']}.json"
        output = str(ds.JSON_DIR / name)
        if (os.environ.get("TG_DASHBOARD_KEEP_JOB_JSON") == "1" or "--db" not in argv
                or "--no-db" in argv or "--out" not in argv):
            return
        if argv[argv.index("--out") + 1] == output:
            unlink_private_file(ds.JSON_DIR, name, JOB_JSON_PATTERN)

    def _run_child(self, job, argv):
        """Run one CLI child and return its exit code; the worker owns the process group."""
        from .. import dashboard_service as ds

        job_id = job["id"]
        with self._lock:
            if job_id in self._cancelled:
                return 130
        env = os.environ.copy()
        with self._lock:
            if self._jev_key:
                env["TYPESAFE_API_KEY"] = self._jev_key
            vision = self._vision()
        if vision["key"]:
            # Keys travel only in the child environment, never in argv or logs.
            from .settings import _VISION_KEY_ENV
            env[_VISION_KEY_ENV.get(vision["provider"], "VISION_API_KEY")] = vision["key"]
        env["PYTHONUNBUFFERED"] = "1"
        process = subprocess.Popen(argv, cwd=str(ds.PROJECT_ROOT), env=env, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            with self._lock:
                self._processes[job_id] = process
                cancelled = job_id in self._cancelled
            if cancelled:
                self._signal_process(process, signal.SIGINT)
                threading.Thread(target=self._finish_cancel, args=(job_id, process), daemon=True).start()
            pending, discarding = b"", False
            while True:
                chunk = process.stdout.read1(4096)
                if not chunk:
                    break
                pending += chunk
                while b"\n" in pending:
                    line, pending = pending.split(b"\n", 1)
                    if not discarding and len(line) <= 8192:
                        self._log(job, line.decode("utf-8", "replace"))
                    else:
                        self._log(job, "[Dòng log quá dài đã được ẩn]")
                    discarding = False
                if len(pending) > 8192:
                    pending, discarding = b"", True
            if pending and not discarding:
                self._log(job, pending.decode("utf-8", "replace"))
            return process.wait()
        finally:
            try:
                if process.poll() is None:
                    self._signal_process(process, signal.SIGTERM)
                    try:
                        process.wait(timeout=TERMINATE_GRACE_SECONDS)
                    except subprocess.TimeoutExpired:
                        self._signal_process(process, signal.SIGKILL)
                        process.wait(timeout=KILL_GRACE_SECONDS)
            except Exception:
                pass
            finally:
                if process.stdout:
                    try:
                        process.stdout.close()
                    except Exception:
                        pass
                with self._lock:
                    self._processes.pop(job_id, None)

    def _collect_analyze(self, job):
        job_id = job["id"]
        baseline = self._latest_run_id(job["_db"])
        code = self._run_child(job, job["_argv"])
        if code != 0:
            return code
        with self._lock:
            if job_id in self._cancelled:
                return 130
        self._log(job, "Thu thập xong; bắt đầu phân tích các phần ảnh/video của tin mới.")
        try:
            parts = self._new_media_parts(job, baseline)
        except sqlite3.Error:
            self._log(job, "Không đọc được danh sách tin mới; chưa phân tích phần nào.")
            return 1
        if not parts:
            self._log(job, "Không có phần ảnh/video mới cần phân tích.")
            return 0
        failures = 0
        for index, part in enumerate(parts, 1):
            with self._lock:
                if job_id in self._cancelled:
                    return 130
            label = "ảnh" if part["kind"] == "image" else "video"
            self._log(job, f"Phân tích {label} của tin #{part['id']} ({index}/{len(parts)}).")
            try:
                with self.read_db(job["_db"].name) as conn:
                    media = self.message_media(conn, part["id"], kind=part["kind"])
                relative = parse_qs(urlsplit(media["url"]).query).get("path", [""])[0]
                path = self.media_path(relative, IMAGE_OCR_TYPES if part["kind"] == "image" else VIDEO_TYPES)
                argv = self._media_analyze_argv(job, part["kind"], path, part["id"])
            except DashboardError as exc:
                failures += 1
                self._log(job, f"Bỏ qua tin #{part['id']}: {exc.code}: {exc}")
                continue
            if self._run_child(job, argv) != 0:
                failures += 1
        if not failures:
            self._log(job, f"Đã phân tích xong {len(parts)} phần.")
            return 0
        self._log(job, f"Có {failures}/{len(parts)} phần chưa phân tích được; tin đã thu thập vẫn được giữ.")
        return 1

    def _latest_run_id(self, db):
        try:
            with self.read_db(db.name) as conn:
                if "runs" not in self._tables(conn):
                    return 0
                return int(conn.execute("SELECT COALESCE(MAX(id),0) FROM runs").fetchone()[0])
        except sqlite3.Error:
            return 0

    def _new_media_parts(self, job, baseline):
        """Return the pending image/video parts of messages written by this collect run."""
        params = job["params"]
        wanted = [kind for kind in ("image", "video") if params.get(kind)]
        if not wanted:
            return []
        found = []
        with self.read_db(job["_db"].name) as conn:
            if not {"runs", "run_messages", "messages"} <= self._tables(conn):
                return []
            cursor = conn.execute(
                "SELECT DISTINCT m.id, m.text FROM messages m JOIN run_messages rm ON rm.message_id=m.id"
                " WHERE rm.run_id>? ORDER BY m.id", (baseline,))
            for row in cursor.fetchall():
                message = {"id": row["id"], "text": row["text"]}
                attach_message_parts(conn, [message])
                for part in message.get("parts") or []:
                    if part["kind"] in wanted and part["status"] == "pending":
                        found.append({"id": message["id"], "kind": part["kind"]})
        # A bounded amount of paid extraction per run keeps one collect from
        # spending on hundreds of media parts; the rest stays pending for later.
        limit = int(params.get("analyze_limit", 20))
        kept, counts = [], {}
        for part in found:
            counts[part["kind"]] = counts.get(part["kind"], 0) + 1
            if counts[part["kind"]] <= limit:
                kept.append(part)
        return kept

    def _media_analyze_argv(self, job, kind, path, message_id):
        from .. import dashboard_service as ds

        p = job["params"]
        dbflag = ["--db", str(job["_db"])]
        main = str(ds.PROJECT_ROOT / "main.py")
        if kind == "image":
            argv = [sys.executable, main, "image", *dbflag, "analyze", str(path),
                    "--message-id", str(message_id), "--ocr-language", p["image_ocr_language"], "--timeout", "30"]
            if p.get("image_vision"):
                argv += self._vision_argv(p.get("image_allow_remote", False))
            return argv
        candidate = ds.PROJECT_ROOT / ".venv-video" / "bin" / "python"
        if not candidate.is_file():
            raise DashboardError("Thiếu Python .venv-video.", "dependency", 409)
        argv = [str(candidate), main, "video", *dbflag, "analyze", str(path), "--message-id", str(message_id),
                "--whisper-model", p["video_model"], "--language", p["video_language"],
                "--interval", _number_text(p["video_interval"]), "--max-frames", "12", "--max-duration", "600"]
        if p.get("video_vision"):
            argv += self._vision_argv(p.get("video_allow_remote", False), needs_flag=False)
        else:
            argv += ["--skip-vision"]
        if p.get("video_ocr"):
            argv += ["--ocr", "--ocr-language", p["video_ocr_language"]]
        return argv

    @staticmethod
    def _signal_process(process, sig):
        try:
            if process.poll() is None:
                # start_new_session makes the child PID its own owned process group.
                os.killpg(process.pid, sig)
        except (ProcessLookupError, PermissionError, OSError):
            pass

    def _finish_cancel(self, job_id, process):
        grace = CANCEL_GRACE_SECONDS
        for sig, timeout in ((None, grace), (signal.SIGTERM, TERMINATE_GRACE_SECONDS),
                             (signal.SIGKILL, KILL_GRACE_SECONDS)):
            with self._lock:
                if self._processes.get(job_id) is not process:
                    return
            if sig is not None:
                self._signal_process(process, sig)
            try:
                process.wait(timeout=timeout)
                return
            except subprocess.TimeoutExpired:
                continue

    def cancel(self, job_id):
        with self._lock:
            if job_id not in self._jobs:
                raise DashboardError("Không tìm thấy tác vụ.", "not_found", 404)
            job = self._jobs[job_id]
            if job["status"] in TERMINAL:
                return self._job_view(job)
            self._cancelled.add(job_id)
            process = self._processes.get(job_id)
            job["status"] = "cancelling" if job["started_at"] else "cancelled"
            if not job["started_at"]:
                job["ended_at"] = _now()
            self._persist(job)
            if process is not None:
                self._signal_process(process, signal.SIGINT)
                threading.Thread(target=self._finish_cancel, args=(job_id, process), daemon=True).start()
            return self._job_view(job)

    def close(self):
        with self._lock:
            self._closed = True
            ids = [j["id"] for j in self._jobs.values() if j["status"] not in TERMINAL]
        for job_id in ids:
            self.cancel(job_id)
        deadline = time.monotonic() + CANCEL_GRACE_SECONDS + \
            TERMINATE_GRACE_SECONDS + KILL_GRACE_SECONDS + WORKER_POLL_SECONDS + 1
        for workers in self._workers.values():
            for worker in workers:
                worker.join(timeout=max(0, deadline - time.monotonic()))
        with self._lock:
            store, self._store = self._store, None
            watches, self._watches = self._watches, None
            self._jev_key = None
            self._vision_key = None
            self._vision_model = None
            self._vision_provider = None
            self._vision_url = None
            self._redactions.clear()
        try:
            if watches is not None:
                watches.close()
        finally:
            if store is not None:
                store.close()
