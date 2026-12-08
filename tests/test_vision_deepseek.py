"""DeepSeek vision provider: official endpoint only, OpenAI-shaped request, own key."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import urllib.error

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from telegram_demo import video_models as vm
from telegram_demo.video_models import VideoModelError, VisionClient
from test_video_models import ErrorAssertions, Response, payload, png


class DeepSeekVisionTests(ErrorAssertions, unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {"DEEPSEEK_API_KEY": "private-api-secret"}, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        image = Path(tmp.name) / "frame.png"
        image.write_bytes(png())
        self.frames = [{"path": image, "timestamp": 0}]
        self.opener = Mock()
        patcher = patch.object(vm.urllib.request, "build_opener", return_value=self.opener)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.opener.open.return_value = Response(json.dumps(payload(model="deepseek-flash")).encode())

    def client(self, **kwargs):
        options = {"provider": "deepseek", "model": "deepseek-flash", "allow_remote": True}
        options.update(kwargs)
        return VisionClient(**options)

    def test_request_shape_official_endpoint_and_env_key(self):
        result = self.client().describe(self.frames)
        self.assertEqual(result["frames"][0]["description"], "A red image.")
        self.assertEqual(result["resolved_model"], "deepseek-flash")
        request = self.opener.open.call_args.args[0]
        self.assertEqual(request.full_url, "https://api.deepseek.com/chat/completions")
        self.assertEqual(request.get_header("Authorization"), "Bearer private-api-secret")
        body = json.loads(request.data)
        self.assertEqual(body["model"], "deepseek-flash")
        self.assertEqual(body["response_format"], {"type": "json_object"})
        image_part = body["messages"][1]["content"][1]
        self.assertEqual(image_part["type"], "image_url")
        self.assertTrue(image_part["image_url"]["url"].startswith("data:image/png;base64,"))

    def test_provenance_has_no_key(self):
        client = self.client()
        self.assertEqual(client.provenance, {"provider": "deepseek", "model": "deepseek-flash",
                                             "endpoint": "https://api.deepseek.com/chat/completions"})
        self.assertNotIn("private-api-secret", json.dumps(client.provenance) + client.backend_key)

    def test_custom_endpoint_refused_so_key_never_leaves_for_other_hosts(self):
        self.error("configuration", lambda: self.client(endpoint="https://evil.example/chat/completions").describe(self.frames))
        self.opener.open.assert_not_called()

    def test_remote_requires_consent_and_own_key(self):
        self.error("remote_disabled", lambda: self.client(allow_remote=False).describe(self.frames))
        with patch.dict(os.environ, {"GEMINI_API_KEY": "gemini-only", "VISION_API_KEY": "openai-only"}, clear=True):
            # Another provider's key is never borrowed for DeepSeek.
            self.error("configuration", lambda: self.client().describe(self.frames))
        self.opener.open.assert_not_called()

    def test_blank_or_non_json_content_is_invalid_response_without_retry(self):
        blank = {"model": "deepseek-flash", "choices": [{"finish_reason": "stop", "message": {"content": "   "}}]}
        self.opener.open.return_value = Response(json.dumps(blank).encode())
        client = self.client(sleep=lambda seconds: None)
        self.error("invalid_response", lambda: client.describe(self.frames))
        self.assertEqual(self.opener.open.call_count, 1)

    def test_overload_retried_then_success(self):
        error = urllib.error.HTTPError("https://api.deepseek.com/chat/completions", 503, "busy", {}, None)
        self.opener.open.side_effect = [error, Response(json.dumps(payload()).encode())]
        waits = []
        result = self.client(sleep=waits.append, random=lambda: 0).describe(self.frames)
        self.assertEqual(result["frames"][0]["ocr_text"], "")
        self.assertEqual(self.opener.open.call_count, 2)
        self.assertEqual(len(waits), 1)

    def test_invalid_model_identifier(self):
        self.error("configuration", lambda: self.client(model="deepseek flash/../x").describe(self.frames))


class _Parsed(Exception):
    pass


class DeepSeekCliTests(unittest.TestCase):
    def test_cli_accepts_deepseek_provider(self):
        """Parse with the real CLI parsers; stop right after parsing (no DB, no network)."""
        import argparse
        from telegram_demo.cli import image as image_cli
        from telegram_demo.cli import video as video_cli
        original = argparse.ArgumentParser.parse_args
        seen = []

        def capture(parser, *args, **kwargs):
            namespace = original(parser, *args, **kwargs)
            seen.append(namespace)
            raise _Parsed()

        cases = ((image_cli, ["analyze", "x.png", "--vision", "--vision-provider", "deepseek",
                              "--vision-model", "deepseek-flash", "--allow-remote"]),
                 (image_cli, ["reanalyze", "7", "--vision", "--vision-provider", "deepseek",
                              "--vision-model", "deepseek-flash", "--allow-remote"]),
                 (video_cli, ["analyze", "x.mp4", "--vision-provider", "deepseek",
                              "--vision-model", "deepseek-flash", "--allow-remote"]))
        with patch.object(argparse.ArgumentParser, "parse_args", capture):
            for module, argv in cases:
                with self.assertRaises(_Parsed):
                    module.main(argv)
        self.assertEqual([args.vision_provider for args in seen], ["deepseek"] * 3)

if __name__ == "__main__":
    unittest.main()
