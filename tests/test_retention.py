"""Retention integration tests: every input, database and cleanup root is temporary."""
from contextlib import closing, redirect_stdout, redirect_stderr
from datetime import datetime, timezone
import io
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src")) if str(ROOT / "src") not in sys.path else None

from telegram_demo import dashboard_service as ds, paths
from telegram_demo.cli import database
from telegram_demo.retention import job_file_plan
from telegram_demo.storage import Database
from telegram_demo.text_classifier import ClassifierStore


class RetentionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        for name in ("data", "json_folder", "media", "sessions"):
            (self.root / name).mkdir()
        self.data = self.root / "data"
        self.json = self.root / "json_folder"
        self.path = self.data / "active.sqlite3"
        for module, values in (
                (paths, dict(DATA_DIR=self.data, JSON_DIR=self.json, MEDIA_DIR=self.root / "media",
                             IMAGE_ARTIFACT_DIR=self.root / "media/images", VIDEO_ARTIFACT_DIR=self.root / "media/video")),
                (database, dict(DATA_DIR=self.data, JSON_DIR=self.json)),
                (ds, dict(PROJECT_ROOT=self.root, DATA_DIR=self.data, JSON_DIR=self.json,
                          MEDIA_DIR=self.root / "media", SESSIONS_DIR=self.root / "sessions"))):
            patcher = patch.multiple(module, **values)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.env = patch.dict(os.environ, {"TG_DASHBOARD_KEEP_JOB_JSON": "0"})
        self.env.start()
        self.addCleanup(self.env.stop)
        with Database(self.path):
            pass

    def cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            result = database.main(["--db", str(self.path), "prune", *args])
        return result, out.getvalue(), err.getvalue()

    def old_file(self, directory, name, age=3600):
        path = directory / name
        path.write_text("private data")
        os.utime(path, (time.time() - age,) * 2)
        return path

    def test_worker_cleans_json_on_every_terminal_outcome_and_opt_in(self):
        app = ds.DashboardApp(self.path)
        self.addCleanup(app.close)
        unrelated = self.json / "dashboard_secrets.json"
        unrelated.write_text("keep")
        for mode in ("succeeded", "failed", "exception", "cancelled", "keep"):
            with self.subTest(mode=mode):
                outputs = []

                def child(job, argv):
                    target = Path(argv[argv.index("--out") + 1])
                    target.write_text("duplicate data")
                    outputs.append(target)
                    if mode == "exception":
                        raise RuntimeError("fake failure after write")
                    if mode == "cancelled":
                        app._cancelled.add(job["id"])
                    return 1 if mode == "failed" else 0

                with patch.dict(os.environ, {"TG_DASHBOARD_KEEP_JOB_JSON": "1" if mode == "keep" else "0"}), \
                        patch.object(app, "_run_child", side_effect=child):
                    job = app.submit({"kind": "collect", "params": {"demo": True}})
                    app._queues["short"].join()
                self.assertEqual(outputs[0].exists(), mode == "keep")
                expected = "succeeded" if mode == "keep" else "failed" if mode == "exception" else mode
                self.assertEqual(app.job(job["id"])["status"], expected)
                self.assertEqual(app.job(job["id"])["logs"], list(app._jobs[job["id"]]["logs"]))
        self.assertEqual(unrelated.read_text(), "keep")

    def test_worker_cleanup_requires_db_output_exact_id_and_no_symlinks(self):
        app = ds.DashboardApp(self.path)
        self.addCleanup(app.close)
        external = self.root / "external.json"
        external.write_text("keep external")
        for job_id, use_db, symlink in (("bad", True, False), ("a" * 32, False, False),
                                       ("b" * 32, True, True)):
            target = self.json / f"dashboard_{job_id}.json"
            target.symlink_to(external) if symlink else target.write_text("keep")
            argv = ["--out", str(target)] + (["--db", str(self.path)] if use_db else [])
            app._cleanup_job_json({"id": job_id, "_argv": argv})
            self.assertTrue(target.exists())
            self.assertEqual(target.is_symlink(), symlink)
        self.assertEqual(external.read_text(), "keep external")

    def test_job_files_dry_run_strict_names_age_live_jobs_and_interrupted_jobs(self):
        stale = self.old_file(self.json, "dashboard_" + "a" * 32 + ".json", 3 * 86400)
        newer = self.old_file(self.json, "dashboard_" + "b" * 32 + ".json")
        recent = self.old_file(self.json, "dashboard_" + "c" * 32 + ".json", 60)
        unrelated = [self.old_file(self.json, name) for name in
                     ("dashboard_secrets.json", "dashboard_abc.json", "dashboard_" + "A" * 32 + ".json",
                      "dashboard_" + "d" * 32 + ".json.bak")]
        link = self.json / ("dashboard_" + "e" * 32 + ".json")
        link.symlink_to(stale)
        directory = self.json / ("dashboard_" + "f" * 32 + ".json")
        directory.mkdir()
        self.assertEqual(self.cli("--job-files")[0], 1)
        self.assertTrue(stale.exists())
        self.assertEqual(self.cli("--job-files", "--older-than", "2", "--yes")[0], 0)
        self.assertFalse(stale.exists())
        self.assertTrue(newer.exists())
        app = ds.DashboardApp(self.path)
        try:
            app._store.conn.execute("INSERT INTO dashboard_jobs VALUES(?,?,?,?,?,?,?,?)",
                                    ("b" * 32, "collect", "running", "now", "now", None, None, "{}"))
            app._store.conn.commit()
            self.assertEqual(job_file_plan(self.json, self.data), {})
            self.assertEqual(self.cli("--job-files", "--yes")[0], 0)
            self.assertTrue(newer.exists())
        finally:
            app.close()
        result, out, _ = self.cli("--job-files", "--yes")
        self.assertEqual(result, 0, out)
        self.assertFalse(newer.exists())
        self.assertTrue(recent.exists())
        self.assertTrue(link.is_symlink())
        self.assertTrue(directory.is_dir())
        self.assertTrue(all(p.exists() for p in unrelated))
        # A restart must not turn interrupted history into a live-job exemption.
        interrupted = self.old_file(self.json, "dashboard_" + "1" * 32 + ".json")
        with closing(sqlite3.connect(self.data / "dashboard.sqlite3")) as state:
            state.execute("INSERT INTO dashboard_jobs VALUES(?,?,?,?,?,?,?,?)",
                          ("1" * 32, "collect", "running", "now", "now", None, None, "{}"))
            state.commit()
        restarted = ds.DashboardApp(self.path)
        try:
            self.assertEqual(restarted.job("1" * 32)["status"], "failed")
            self.assertEqual(self.cli("--job-files", "--yes")[0], 0)
            self.assertFalse(interrupted.exists())
        finally:
            restarted.close()

    def test_job_files_reject_symlink_directory(self):
        outside = self.root / "outside"
        outside.mkdir()
        target = self.old_file(outside, "dashboard_" + "a" * 32 + ".json")
        alias = self.json / "alias"
        alias.symlink_to(outside, target_is_directory=True)
        with patch.object(database, "JSON_DIR", alias):
            self.assertEqual(self.cli("--job-files", "--yes")[0], 2)
        self.assertTrue(target.exists())

    def test_backups_keep_newest_siblings_protect_active_and_regular_only(self):
        target = self.data / "active-backup.sqlite3"
        self.path.rename(target)
        self.path = target
        backups = [self.old_file(self.data, f"test-backup-{i}.sqlite3", (4 - i) * 3600) for i in range(4)]
        siblings = []
        for target in backups:
            siblings.append([self.old_file(self.data, target.name + suffix) for suffix in ("-wal", "-shm")])
        ordinary = self.old_file(self.data, "ordinary.sqlite3")
        orphan = self.old_file(self.data, "orphan-backup.sqlite3-wal")
        link = self.data / "symlink-backup.sqlite3"
        link.symlink_to(ordinary)
        active_siblings = [Path(str(self.path) + suffix) for suffix in ("-wal", "-shm")]
        for p in active_siblings:
            p.write_bytes(b"")
        before = {p.name: p.read_bytes() for p in self.data.iterdir() if p.is_file()}
        result, out, _ = self.cli("--backups", "--keep", "2")
        self.assertEqual(result, 1)
        self.assertIn(str(backups[0]), out)
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.data.iterdir() if p.is_file()})
        self.assertEqual(self.cli("--backups", "--keep", "2", "--yes")[0], 0)
        for i, target in enumerate(backups):
            self.assertEqual(target.exists(), i >= 2)
            self.assertTrue(all(p.exists() == (i >= 2) for p in siblings[i]))
        self.assertTrue(self.path.exists())
        self.assertTrue(all(p.exists() for p in active_siblings))
        self.assertTrue(ordinary.exists())
        self.assertTrue(orphan.exists())
        self.assertTrue(link.is_symlink())
        # --keep 0 still cannot delete the active backup-named database.
        self.assertEqual(self.cli("--backups", "--keep", "0", "--yes")[0], 0)
        self.assertTrue(self.path.exists())

    def test_messages_batch_boundary_thorough_erasure_and_watched_entities(self):
        cutoff = datetime(2026, 1, 1, tzinfo=timezone.utc)
        marker = "☃☂☄"
        media = self.root / "media" / "attachment.jpg"
        media.write_text("private")
        post = dict(channel="oldsource", chat_id=42, message_id="1", text=marker * 1000,
                    posted_at="2025-12-31T23:59:59Z", media_path=str(media), analysis={"score": 1})
        with Database(self.path) as db:
            run = db.save_payload({"posts": [post]})
            db.save_payload({"posts": [{**post, "text": "current deleted version"}]})
            mid = db.conn.execute("SELECT id FROM messages").fetchone()[0]
            for channel, tid, date in (("boundary", 43, "2026-01-01T00:00:00Z"),
                                       ("offset_boundary", 44, "2026-01-01T07:00:00+07:00"),
                                       ("undated", 45, None), ("invalid", 46, "invalid")):
                db.save_payload({"posts": [{**post, "channel": channel, "chat_id": tid,
                                            "text": "keep", "posted_at": date, "media_path": ""}]})
            # Two old messages of another source exercise the batch selection.
            db.save_payload({"posts": [{**post, "channel": "second", "chat_id": 47,
                                        "message_id": str(i), "media_path": ""} for i in (1, 2)]})
            eid = db.resolve_entity(telegram_id=42)["id"]
            ClassifierStore(db).save({"message_row_id": mid, "input_sha256": "hash",
                                      "state": {"text": "private"}, "source": {}},
                                     batch_id="test", provider="test", model="test", backend_key="test",
                                     status="success", label="criticism")
            for kind in ("image", "video"):
                artifact = self.root / "media" / kind / "analysis"
                artifact.mkdir(parents=True)
                (artifact / "evidence.txt").write_text("private")
                values = {"created_at": "now", "pipeline_version": "test", "message_row_id": mid,
                          "source_path": str(media), f"{kind}_sha256": "hash", "status": "ready",
                          "artifact_dir": str(artifact), "options_json": "{}", "media_json": "{}",
                          "ocr_json" if kind == "image" else "transcript_json": "{}",
                          "vision_json": "{}", "evidence_json": "private"}
                aid = db.conn.execute(f"INSERT INTO {kind}_analyses ({','.join(values)}) VALUES ({','.join('?' for _ in values)})",
                                      list(values.values())).lastrowid
                db.conn.execute(f"INSERT INTO {kind}_classifications ({kind}_analysis_id,created_at,batch_id,provider,model,"
                                "backend_key,rubric_version,rubric_json,evidence_sha256,evidence_json,source_json,status,label) "
                                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                                (aid, "now", "batch", "test", "test", "key", "v1", "{}", "hash", "private", "{}", "success", "threat"))
            # A watch is external to the collection DB. Remove alias audit here
            # so the watch itself is the reason this empty entity must survive.
            db.conn.execute("DELETE FROM entity_alias_history WHERE entity_id=?", (eid,))
            orphan = db.conn.execute("INSERT INTO entities(namespace,title,first_seen,last_seen) VALUES('telegram','orphan','now','now')").lastrowid
            db.conn.commit()
            with closing(sqlite3.connect(self.data / "dashboard.sqlite3")) as state:
                state.execute("CREATE TABLE longterm_watches(database_path TEXT,source_json TEXT)")
                state.execute("INSERT INTO longterm_watches VALUES (?,?)", (str(self.path), json.dumps({"id": eid})))
                state.commit()
            db.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            before = self.path.read_bytes()
            self.assertIn(marker.encode(), before)
            with patch.object(database, "datetime") as clock:
                clock.now.return_value = cutoff
                result, out, _ = self.cli("--messages-older-than", "0", "--vacuum")
            self.assertEqual(result, 1, out)
            self.assertIn("3 tin", out)
            self.assertEqual(self.path.read_bytes(), before)
            self.assertTrue(media.exists())
            with patch.object(database, "datetime") as clock, patch.object(Database, "vacuum", autospec=True, side_effect=Database.vacuum) as vacuum:
                clock.now.return_value = cutoff
                result, out, err = self.cli("--messages-older-than", "0", "--vacuum", "--yes")
                self.assertEqual(result, 0, out + err)
                self.assertEqual(vacuum.call_count, 1)
            self.assertEqual(db.conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0], 4)
            self.assertEqual(db.payload(run)["posts"], [])
            self.assertTrue(db.conn.execute("SELECT 1 FROM entities WHERE id=?", (eid,)).fetchone())
            self.assertTrue(db.conn.execute("SELECT 1 FROM entities WHERE id=?", (orphan,)).fetchone())
            self.assertTrue(db.alias_history("second"))
            for table in ("message_versions", "message_classifications", "image_analyses", "video_analyses",
                          "image_classifications", "video_classifications"):
                self.assertEqual(db.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], 0, table)
            self.assertFalse(db.conn.execute("SELECT 1 FROM analyses WHERE message_id=?", (mid,)).fetchone())
            self.assertEqual(db.conn.execute("PRAGMA foreign_key_check").fetchall(), [])
            if db._has_table("messages_fts"):
                self.assertEqual(db.conn.execute("SELECT rowid FROM messages_fts WHERE messages_fts MATCH ?", (marker,)).fetchall(), [])
                db.conn.execute("INSERT INTO messages_fts(messages_fts,rank) VALUES('integrity-check',1)")
            for path in (self.path, Path(str(self.path) + "-wal")):
                if path.exists():
                    self.assertNotIn(marker.encode(), path.read_bytes())
        self.assertFalse(media.exists())
        self.assertFalse((self.root / "media/image/analysis").exists())
        self.assertFalse((self.root / "media/video/analysis").exists())

    def test_messages_purge_removes_only_entities_emptied_by_this_purge(self):
        with Database(self.path) as db:
            preexisting_empty = db.conn.execute(
                "INSERT INTO entities(namespace,title,first_seen,last_seen) "
                "VALUES('telegram','collect later','now','now')").lastrowid
            db.save_payload({"posts": [{"channel": "purged", "message_id": "1", "text": "old",
                                        "posted_at": "2020-01-01T00:00:00Z"}]})
            emptied = db.resolve_entity(username="purged")["id"]
            db.conn.execute("DELETE FROM entity_aliases WHERE entity_id=?", (emptied,))
            db.conn.execute("DELETE FROM entity_alias_history WHERE entity_id=?", (emptied,))
            db.conn.commit()

            result = db.purge_messages_before("2026-01-01T00:00:00Z", dry_run=False)

            self.assertEqual(result["messages"], 1)
            self.assertEqual(result["entities"], 1)
            self.assertTrue(db.conn.execute("SELECT 1 FROM entities WHERE id=?", (preexisting_empty,)).fetchone())
            self.assertIsNone(db.conn.execute("SELECT 1 FROM entities WHERE id=?", (emptied,)).fetchone())

    def test_messages_batch_erases_bytes_without_vacuum_and_discovery_snapshots(self):
        marker = "unique_prune_discovery_4ca7"
        with Database(self.path) as db:
            found = {"invite": "https://t.me/+offline", "chat_id": 17,
                     "history": [{"message_id": "1", "text": marker * 100,
                                  "posted_at": "2020-01-01T00:00:00Z"},
                                 {"message_id": "2", "text": "keep", "posted_at": "2030-01-01T00:00:00Z"}]}
            run = db.save_payload({"found": [found]})
            db.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            result = db.purge_messages_before("2026-01-01T00:00:00Z")
            self.assertEqual(result["messages"], 1)
            self.assertEqual(result["warnings"], [])
            kept = {**found, "history": found["history"][1:]}
            self.assertEqual(db.payload(run)["found"], [kept])
            self.assertEqual(json.loads(db.conn.execute("SELECT record_json FROM invite_links").fetchone()[0]), kept)
            for path in (self.path, Path(str(self.path) + "-wal")):
                if path.exists():
                    self.assertNotIn(marker.encode(), path.read_bytes())

    def test_large_batch_uses_one_checkpoint_and_rolls_back_before_file_cleanup(self):
        media = self.root / "media" / "owned.jpg"
        media.write_text("keep until commit")
        with Database(self.path) as db:
            db.save_payload({"posts": [{"channel": "batch", "message_id": str(i), "text": "old",
                                        "posted_at": "2020-01-01T00:00:00Z", "media_path": str(media)}
                                       for i in range(1001)]})
            with patch.object(db, "_purge_deleted_fts", side_effect=sqlite3.OperationalError("fake failure")):
                with self.assertRaises(sqlite3.OperationalError):
                    db.purge_messages_before("2026-01-01T00:00:00Z")
            self.assertEqual(db.conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0], 1001)
            self.assertTrue(media.exists())
            with patch.object(db, "delete_message", side_effect=AssertionError("must batch")), \
                    patch.object(db, "_finish_delete", wraps=db._finish_delete) as finish:
                result = db.purge_messages_before("2026-01-01T00:00:00Z")
                self.assertEqual(finish.call_count, 1)
            self.assertEqual(result["messages"], 1001)
            self.assertFalse(media.exists())

    def test_dry_run_leaves_closed_databases_unchanged_and_reads_live_wal(self):
        app = ds.DashboardApp(self.path)
        app.close()
        # SQLite-native readers may create/update WAL coordination sidecars.
        before = {p.name: p.read_bytes() for p in self.data.iterdir()
                  if not p.name.endswith(('-wal', '-shm'))}
        self.assertEqual(self.cli("--job-files", "--messages-older-than", "180")[0], 1)
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.data.iterdir()
                                  if not p.name.endswith(('-wal', '-shm'))})
        with Database(self.path) as db:
            db.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            db.save_payload({"posts": [{"channel": "wal", "message_id": "1", "text": "in live WAL",
                                        "posted_at": "2020-01-01T00:00:00Z"}]})
            self.assertGreater(Path(str(self.path) + "-wal").stat().st_size, 0)
            result, out, err = self.cli("--messages-older-than", "180")
            self.assertEqual(result, 1, out + err)
            self.assertIn("1 tin", out)
            self.assertEqual(db.conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0], 1)

    def test_empty_entities_keep_alias_history_merge_audit_and_profiles(self):
        with Database(self.path) as db:
            db.save_payload({"profiles": [{"username": "profile", "account_id": 123, "bio": "keep"}]})
            db.save_payload({"posts": [{"channel": "renamed", "message_id": "1", "text": "old",
                                        "posted_at": "2020-01-01T00:00:00Z"}]})
            # Resolving provisional identity creates merge audit whose new entity
            # must survive even when the final message ages out.
            db.save_payload({"profiles": [{"username": "renamed", "account_id": 456}]})
            merged = db.resolve_entity(telegram_id=456)["id"]
            db.conn.execute("DELETE FROM profile_snapshots WHERE entity_id=?", (merged,))
            db.conn.execute("DELETE FROM entity_alias_history WHERE entity_id=?", (merged,))
            db.conn.commit()
            result = db.purge_messages_before("2026-01-01T00:00:00Z")
            self.assertEqual(result["messages"], 1)
            self.assertEqual(result["entities"], 0)
            self.assertEqual(len(db.merge_log()), 1)
            self.assertTrue(db.profiles("profile"))
            self.assertTrue(db.conn.execute("SELECT 1 FROM entities WHERE id=?", (merged,)).fetchone())


if __name__ == "__main__":
    unittest.main()
