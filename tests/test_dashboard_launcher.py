"""Offline launcher and static UI contracts; never launch Chrome, Telegram, or a model."""
from __future__ import annotations

from contextlib import redirect_stdout, redirect_stderr
import io
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
from telegram_demo.cli import dashboard
from telegram_demo import dashboard_service as ds


class DashboardLauncherTests(unittest.TestCase):
    def setUp(self):
        # Programmatic server tests must never replace the test runner process.
        handoff = patch.object(dashboard, "_maybe_reexec_with_api_python")
        handoff.start()
        self.addCleanup(handoff.stop)

    def test_help_is_safe_from_foreign_cwd(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = Path(tmp) / "not-created.sqlite3"
            result = subprocess.run(
                [sys.executable, "-B", str(ROOT / "main.py"), "dashboard", "--help"],
                cwd=tmp, env={**os.environ, "TELEGRAM_DB_PATH": str(database)},
                text=True, capture_output=True, timeout=20,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("--port", result.stdout)
            self.assertIn("--db", result.stdout)
            self.assertFalse(database.exists())
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_port_invalid_is_rejected_before_server(self):
        for port in ("0", "65536", "-1", "abc"):
            with self.subTest(port=port), redirect_stderr(io.StringIO()):
                with patch("telegram_demo.dashboard_service.serve_dashboard") as serve:
                    with self.assertRaises(SystemExit) as exc:
                        dashboard.main(["--port", port])
                    self.assertEqual(exc.exception.code, 2)
                    serve.assert_not_called()

    def test_launch_forwards_only_supported_options(self):
        with patch("telegram_demo.dashboard_service.serve_dashboard") as serve:
            self.assertEqual(dashboard.main(["--db", "data/custom.sqlite3", "--port", "8766", "--open"]), 0)
            serve.assert_called_once_with(db_path=Path("data/custom.sqlite3"), port=8766, open_browser=True,
                                          host="127.0.0.1", share_key=None, show_key=False)

    def test_launch_sharing_shows_only_generated_keys(self):
        for args, host in ((["--share"], "0.0.0.0"), (["--host", "192.168.1.2"], "192.168.1.2")):
            with self.subTest(args=args), \
                    patch.object(ds, "serve_dashboard") as serve, \
                    patch.object(dashboard.secrets, "token_urlsafe", return_value="generated-key") as generate:
                self.assertEqual(dashboard.main(args), 0)
                generate.assert_called_once_with(9)
                self.assertEqual(serve.call_args.kwargs["share_key"], "generated-key")
                self.assertTrue(serve.call_args.kwargs["show_key"])
                self.assertEqual(serve.call_args.kwargs["host"], host)
        with patch.object(ds, "serve_dashboard") as serve, \
                patch.object(dashboard.secrets, "token_urlsafe") as generate:
            self.assertEqual(dashboard.main(["--share-key", "custom-key"]), 0)
            generate.assert_not_called()
            self.assertEqual(serve.call_args.kwargs["share_key"], "custom-key")
            self.assertFalse(serve.call_args.kwargs["show_key"])

    def test_serve_output_and_browser_never_put_keys_in_urls(self):
        for share_key, show_key in (("generated-key", True), ("custom-key", False), (None, False)):
            for open_browser in (False, True):
                with self.subTest(share_key=share_key, open_browser=open_browser), \
                        patch.object(ds, "DashboardApp") as application, \
                        patch('telegram_demo.maintenance.MaintenanceWorker') as maintenance_worker, \
                        patch.object(ds, "lan_addresses", return_value={"192.168.1.2", "192.168.1.3"}), \
                        patch.object(ds, "is_wsl", return_value=True), \
                        patch.object(ds.webbrowser, "open") as browser, \
                        redirect_stdout(io.StringIO()) as output:
                    server = application.return_value.create_server.return_value
                    server.server_port = 8765
                    server.serve_forever.side_effect = KeyboardInterrupt
                    kwargs = {"show_key": True} if show_key else {}  # Exercise the safe default.
                    ds.serve_dashboard(open_browser=open_browser, share_key=share_key, **kwargs)
                    printed = output.getvalue()
                    self.assertNotIn("?key=", printed)
                    if share_key:
                        for address in ("192.168.1.2", "192.168.1.3"):
                            self.assertIn(f"http://{address}:8765/", printed)
                        if show_key:
                            self.assertEqual(printed.count(share_key), 1)
                            self.assertIn(f"Khóa truy cập: {share_key}", printed.splitlines())
                        else:
                            self.assertNotIn(share_key, printed)
                            self.assertIn("khóa truy cập tùy chỉnh", printed)
                    if open_browser:
                        browser.assert_called_once_with("http://127.0.0.1:8765")
                    else:
                        browser.assert_not_called()
                    server.serve_forever.assert_called_once_with(poll_interval=0.3)
                    server.server_close.assert_called_once_with()
                    maintenance_worker.return_value.close.assert_called_once_with()

    def test_server_failure_is_nonzero(self):
        with patch("telegram_demo.dashboard_service.serve_dashboard", side_effect=OSError("Address already in use")):
            with redirect_stdout(io.StringIO()) as output:
                self.assertEqual(dashboard.main([]), 1)
            self.assertIn("Không mở được dashboard", output.getvalue())
        with patch("telegram_demo.dashboard_service.serve_dashboard", side_effect=KeyboardInterrupt):
            self.assertEqual(dashboard.main([]), 130)

    @unittest.skipUnless(shutil.which("node"), "Node is optional and only needed for isolated client contract tests")
    def test_isolated_javascript_client_contract(self):
        result = subprocess.run(
            [shutil.which("node"), str(ROOT / "tests" / "test_dashboard_client.mjs")],
            cwd=ROOT, text=True, capture_output=True, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("All dashboard client contract tests passed.", result.stdout)

    def test_root_shell_has_single_named_controls_and_local_assets(self):
        static = ROOT / "src" / "telegram_demo" / "dashboard"
        html = (static / "index.html").read_text(encoding="utf-8")
        ids = re.findall(r'\bid="([^"]+)"', html)
        self.assertEqual(len(ids), len(set(ids)))
        for name in ("sidebar-toggle", "mobile-menu", "view-root", "page-action", "drawer", "drawer-content"):
            self.assertIn(name, ids)
        for name in ("global-query", "database-select", "refresh-button"):
            self.assertNotIn(name, ids)
        self.assertNotIn('href="#classify"', html)
        self.assertNotIn('data-view="classify"', html)
        for view in ("collection", "image", "video"):
            self.assertIn(f'data-view="{view}"', html)
        self.assertIn('lang="vi"', html)
        self.assertIn('data-enter', html)
        self.assertIn('id="page-action" type="button"', html)
        self.assertNotIn("https://fonts.googleapis.com", html)
        for path in re.findall(r'(?:src|href)="(/[^"?#]*)"', html):
            self.assertTrue((static / path.lstrip("/")).is_file(), path)


class DashboardRuntimeHandoffTests(unittest.TestCase):
    def setUp(self):
        from telegram_demo import dashboard_service

        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "project with spaces"
        self.root.mkdir()
        self.api_python = self.root / ".venv-api" / "bin" / "python"
        self.api_python.parent.mkdir(parents=True)
        # Exercise the real-world same-base-executable symlink case.
        self.api_python.symlink_to(sys.executable)
        self._patch(dashboard, "_PROJECT_ROOT", self.root)
        self._patch(sys, "prefix", str(self.root / "system-prefix"))
        self.find_dependency = self._patch(dashboard.importlib.util, "find_spec", return_value=None)
        self.probe = self._patch(dashboard.subprocess, "run",
                                return_value=subprocess.CompletedProcess([], 0))
        self.execute = self._patch(dashboard.os, "execv", side_effect=SystemExit(0))
        self.serve = self._patch(dashboard_service, "serve_dashboard")

    def _patch(self, target, name, *args, **kwargs):
        mocked = patch.object(target, name, *args, **kwargs)
        result = mocked.start()
        self.addCleanup(mocked.stop)
        return result

    def test_missing_current_available_target_hands_off(self):
        with self.assertRaises(SystemExit) as exit_result:
            dashboard.main([])
        self.assertEqual(exit_result.exception.code, 0)
        self.find_dependency.assert_called_once_with("telethon")
        self.probe.assert_called_once_with(
            [str(self.api_python), "-B", "-c", "import telethon"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, timeout=5, check=False,
        )
        self.execute.assert_called_once_with(
            str(self.api_python), [str(self.api_python), str(self.root / "main.py"), "dashboard"],
        )
        self.serve.assert_not_called()

    def test_no_api_venv_keeps_read_only_dashboard_usable(self):
        self._patch(dashboard, "_PROJECT_ROOT", self.root / "without-venv")
        self.assertEqual(dashboard.main([]), 0)
        self.probe.assert_not_called()
        self.execute.assert_not_called()
        self.serve.assert_called_once()

    def test_unavailable_target_keeps_read_only_dashboard_usable(self):
        self.probe.return_value = subprocess.CompletedProcess([], 1)
        self.assertEqual(dashboard.main([]), 0)
        self.execute.assert_not_called()
        self.serve.assert_called_once()

    def test_failed_or_timed_out_probe_keeps_read_only_dashboard_usable(self):
        for failure in (OSError("not executable"), subprocess.TimeoutExpired("python", 5)):
            with self.subTest(failure=type(failure).__name__):
                self.probe.side_effect = failure
                self.assertEqual(dashboard.main([]), 0)
        self.execute.assert_not_called()
        self.assertEqual(self.serve.call_count, 2)

    def test_failed_exec_keeps_read_only_dashboard_usable(self):
        self.execute.side_effect = OSError("exec unavailable")
        self.assertEqual(dashboard.main([]), 0)
        self.serve.assert_called_once()

    def test_current_dependency_available_does_not_probe_or_exec(self):
        self.find_dependency.return_value = object()
        self.assertEqual(dashboard.main([]), 0)
        self.probe.assert_not_called()
        self.execute.assert_not_called()
        self.serve.assert_called_once()

    def test_already_api_prefix_without_dependency_does_not_loop(self):
        self._patch(sys, "prefix", str(self.root / ".venv-api"))
        self.assertEqual(dashboard.main([]), 0)
        self.find_dependency.assert_not_called()
        self.probe.assert_not_called()
        self.execute.assert_not_called()
        self.serve.assert_called_once()

    def test_exec_preserves_exact_argv_cwd_env_and_private_values(self):
        foreign = self.root / "foreign cwd"
        foreign.mkdir()
        previous_cwd = Path.cwd()
        self.addCleanup(os.chdir, previous_cwd)
        os.chdir(foreign)
        argv = ["--db", "relative db/my data.sqlite3", "--port", "8899", "--host", "0.0.0.0",
                "--share-key", "private key with spaces", "--open", "--share"]
        for explicit_argv in (True, False):
            with self.subTest(explicit_argv=explicit_argv), patch.dict(os.environ, {"HANDOFF_TEST": "private env value"}):
                before_env = dict(os.environ)
                with patch.object(sys, "argv", ["foreign launcher", *argv]), redirect_stdout(io.StringIO()) as output:
                    with redirect_stderr(io.StringIO()) as errors, self.assertRaises(SystemExit):
                        dashboard.main(argv if explicit_argv else None)
                self.execute.assert_called_with(
                    str(self.api_python),
                    [str(self.api_python), str(self.root / "main.py"), "dashboard", *argv],
                )
                self.assertEqual(Path.cwd(), foreign)
                self.assertEqual(dict(os.environ), before_env)
                self.assertEqual(output.getvalue() + errors.getvalue(), "")
        self.serve.assert_not_called()

    def test_help_and_invalid_args_never_probe_or_exec(self):
        cases = [(["--help"], 0), (["--port", "0"], 2), (["--port", "abc"], 2),
                 (["--share-key", "short"], 2), (["--share", "--host", "localhost"], 2),
                 (["--unknown-option"], 2)]
        for argv, status in cases:
            with self.subTest(argv=argv), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as exit_result:
                    dashboard.main(argv)
                self.assertEqual(exit_result.exception.code, status)
        self.find_dependency.assert_not_called()
        self.probe.assert_not_called()
        self.execute.assert_not_called()
        self.serve.assert_not_called()


if __name__ == "__main__":
    unittest.main()
