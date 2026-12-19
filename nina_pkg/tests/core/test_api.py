from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from nina.agent.api import api_call  # noqa: E402
from nina.core.types import ToolCtx  # noqa: E402

SEEN: list[dict] = []


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _go(self):
        n = int(self.headers.get("Content-Length") or 0)
        SEEN.append({"m": self.command, "p": self.path, "auth": self.headers.get("Authorization"), "body": self.rfile.read(n).decode()})
        if self.path == "/redir":
            self.send_response(302); self.send_header("Location", "http://127.0.0.1:1/x"); self.end_headers(); return
        if self.path == "/big":
            data, ct = b"x" * 50000, "text/plain"
        elif self.path == "/err":
            self.send_response(500); self.send_header("Content-Type", "application/json"); self.end_headers()
            self.wfile.write(b'{"error":"boom"}'); return
        else:
            data, ct = json.dumps({"hello": "world", "echo": SEEN[-1]["body"]}).encode(), "application/json"
        self.send_response(200); self.send_header("Content-Type", ct); self.end_headers(); self.wfile.write(data)

    do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = _go


class TestApi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = HTTPServer(("127.0.0.1", 0), H)
        cls.hostport = f"127.0.0.1:{cls.srv.server_port}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def setUp(self):
        SEEN.clear()
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"NINA_HOME": self.tmp.name, "NINA_API_HOSTS": self.hostport, "TEST_SERVICE_TOKEN": "tok-secret-12345678"})
        self.env.start()
        self.ctx = ToolCtx(workdir=Path(self.tmp.name), loaded=set(), emit=lambda e: None)

    def tearDown(self):
        self.env.stop(); self.tmp.cleanup()

    def url(self, p):
        return f"http://{self.hostport}{p}"

    def test_get_json(self):
        r = api_call(self.ctx, {"url": self.url("/v1/status")})
        self.assertTrue(r["ok"]); self.assertEqual(r["json"]["hello"], "world")

    def test_post_json_body_and_bearer_from_env_name(self):
        r = api_call(self.ctx, {"method": "post", "url": self.url("/v1/terms"), "json": {"term": "Nina"}, "auth_env": "TEST_SERVICE_TOKEN"})
        self.assertTrue(r["ok"])
        self.assertEqual(SEEN[0]["m"], "POST"); self.assertEqual(json.loads(SEEN[0]["body"]), {"term": "Nina"})
        self.assertEqual(SEEN[0]["auth"], "Bearer tok-secret-12345678")

    def test_secret_never_returned(self):
        SEEN.clear()
        r = api_call(self.ctx, {"method": "POST", "url": self.url("/x"), "json": {"leak": "tok-secret-12345678"}, "auth_env": "TEST_SERVICE_TOKEN"})
        self.assertNotIn("tok-secret-12345678", json.dumps(r))

    def test_unlisted_host_refused_even_loopback(self):
        with mock.patch.dict(os.environ, {"NINA_API_HOSTS": ""}):
            r = api_call(self.ctx, {"url": self.url("/")})
        self.assertFalse(r["ok"]); self.assertIn("allowlisted", r["error"]); self.assertEqual(SEEN, [])

    def test_allowlist_file(self):
        (Path(self.tmp.name) / "api_hosts.json").write_text(json.dumps([self.hostport]))
        with mock.patch.dict(os.environ, {"NINA_API_HOSTS": ""}):
            self.assertTrue(api_call(self.ctx, {"url": self.url("/")})["ok"])

    def test_credential_headers_and_bad_env_name_refused(self):
        self.assertFalse(api_call(self.ctx, {"url": self.url("/"), "headers": {"Authorization": "x"}})["ok"])
        self.assertFalse(api_call(self.ctx, {"url": self.url("/"), "auth_env": "HOME"})["ok"])
        self.assertFalse(api_call(self.ctx, {"url": self.url("/"), "auth_env": "MISSING_API_KEY"})["ok"])
        self.assertEqual(SEEN, [])

    def test_bad_method_and_scheme(self):
        self.assertFalse(api_call(self.ctx, {"method": "TRACE", "url": self.url("/")})["ok"])
        self.assertFalse(api_call(self.ctx, {"url": "file:///etc/passwd"})["ok"])

    def test_http_error_is_structured_and_redirect_not_followed(self):
        r = api_call(self.ctx, {"url": self.url("/err")})
        self.assertEqual((r["ok"], r["status"], r["json"]["error"]), (False, 500, "boom"))
        r = api_call(self.ctx, {"url": self.url("/redir"), "auth_env": "TEST_SERVICE_TOKEN"})
        self.assertEqual(r["status"], 302)
        self.assertEqual(len(SEEN), 2)

    def test_response_is_capped(self):
        r = api_call(self.ctx, {"url": self.url("/big")})
        self.assertTrue(r["truncated"]); self.assertLessEqual(len(r["body"]), 20000)

    def test_connection_refused_is_an_error_not_a_crash(self):
        with mock.patch.dict(os.environ, {"NINA_API_HOSTS": "127.0.0.1:1"}):
            r = api_call(self.ctx, {"url": "http://127.0.0.1:1/", "timeout": 2})
        self.assertFalse(r["ok"])


if __name__ == "__main__":
    unittest.main()
