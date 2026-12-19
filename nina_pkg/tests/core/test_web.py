from __future__ import annotations

import os
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from nina.agent import web
from nina.core.types import ToolCtx

DDG = """<table>
<tr><td><a rel="nofollow" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fdocs.python.org%2F3%2Flibrary%2Fasyncio.html&amp;rut=abc" class='result-link'>asyncio &mdash; Async I/O</a></td></tr>
<tr><td class='result-snippet'><b>asyncio</b> is a library to write concurrent code.</td></tr>
<tr><td><a rel="nofollow" href="https://example.org/direct" class='result-link'>Direct</a></td></tr>
<tr><td class='result-snippet'>Second snippet</td></tr></table>"""

PAGE = b"<html><head><title>T</title><style>p{}</style><script>alert(1)</script></head><body><h1>Release</h1><p>Version is <b>7.42</b>.</p></body></html>"


class H(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/redir":
            self.send_response(302)
            self.send_header("Location", "http://127.0.0.1:1/x")
            self.end_headers()
            return
        ctype = "application/octet-stream" if self.path == "/bin" else "text/html; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.end_headers()
        self.wfile.write(PAGE)

    def log_message(self, *a):
        pass


def ctx() -> ToolCtx:
    return ToolCtx(workdir=Path("."), loaded=set(), emit=lambda e: None)


class TestParse(unittest.TestCase):
    def test_ddg_results_decode_redirect_and_pair_snippets(self) -> None:
        r = web.parse_ddg(DDG)
        self.assertEqual(r[0]["url"], "https://docs.python.org/3/library/asyncio.html")
        self.assertEqual(r[0]["title"], "asyncio — Async I/O")
        self.assertIn("concurrent code", r[0]["snippet"])
        self.assertEqual(r[1]["url"], "https://example.org/direct")

    def test_html_to_text_drops_script_style(self) -> None:
        t = web.html_to_text(PAGE.decode())
        self.assertIn("Version is 7.42", t)
        self.assertNotIn("alert", t)
        self.assertNotIn("p{}", t)


class TestGuard(unittest.TestCase):
    def test_refuses_bad_schemes_and_private_hosts(self) -> None:
        for url in ("file:///etc/passwd", "ftp://x.org/a", "http://127.0.0.1/", "http://localhost:8000/", "http://10.0.0.5/", "http://169.254.169.254/latest"):
            self.assertIsNotNone(web.check_url(url), url)

    def test_allows_public_literal(self) -> None:
        self.assertIsNone(web.check_url("http://93.184.216.34/"))

    def test_allow_private_env(self) -> None:
        with mock.patch.dict(os.environ, {"NINA_WEB_ALLOW_PRIVATE": "1"}):
            self.assertIsNone(web.check_url("http://127.0.0.1:9/"))


class TestFetch(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.srv = HTTPServer(("127.0.0.1", 0), H)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.srv.shutdown()

    def test_fetch_blocked_by_default(self) -> None:
        r = web.web_fetch(ctx(), {"url": f"http://127.0.0.1:{self.port}/"})
        self.assertFalse(r["ok"])

    def test_fetch_text(self) -> None:
        with mock.patch.dict(os.environ, {"NINA_WEB_ALLOW_PRIVATE": "1"}):
            r = web.web_fetch(ctx(), {"url": f"http://127.0.0.1:{self.port}/"})
        self.assertTrue(r["ok"])
        self.assertIn("7.42", r["text"])

    def test_binary_refused(self) -> None:
        with mock.patch.dict(os.environ, {"NINA_WEB_ALLOW_PRIVATE": "1"}):
            r = web.web_fetch(ctx(), {"url": f"http://127.0.0.1:{self.port}/bin"})
        self.assertFalse(r["ok"])

    def test_redirect_to_private_is_blocked(self) -> None:
        # first hop allowed by env only for the test server; redirect target re-checked without env
        real = web.check_url
        def only_first(url):
            return None if f":{self.port}/" in url else real(url)
        with mock.patch.object(web, "check_url", only_first):
            r = web.web_fetch(ctx(), {"url": f"http://127.0.0.1:{self.port}/redir"})
        self.assertFalse(r["ok"])
        self.assertIn("blocked", r["error"])


class TestSearch(unittest.TestCase):
    def test_search_uses_ddg_then_wikipedia_fallback(self) -> None:
        with mock.patch.object(web, "_get", side_effect=[DDG]):
            r = web.web_search(ctx(), {"query": "asyncio"})
        self.assertEqual(r["results"][0]["source"], "duckduckgo")
        wiki = '{"query":{"search":[{"title":"Async","snippet":"a <b>b</b>"}]}}'
        with mock.patch.object(web, "_get", side_effect=[OSError("down"), wiki]):
            r = web.web_search(ctx(), {"query": "asyncio"})
        self.assertEqual(r["results"][0]["source"], "wikipedia")

    def test_search_reports_failure_not_empty_success(self) -> None:
        with mock.patch.object(web, "_get", side_effect=OSError("down")):
            r = web.web_search(ctx(), {"query": "x"})
        self.assertFalse(r["ok"])

    def test_empty_query(self) -> None:
        self.assertFalse(web.web_search(ctx(), {"query": " "})["ok"])


if __name__ == "__main__":
    unittest.main()


class TestPinning(unittest.TestCase):
    def test_rebinding_between_check_and_connect_is_refused(self) -> None:
        """validation sees a public IP, the connect-time lookup returns loopback: must not connect."""
        answers = iter([[(2, 1, 6, "", ("93.184.216.34", 80))], [(2, 1, 6, "", ("127.0.0.1", 80))]])
        with mock.patch.object(web.socket, "getaddrinfo", side_effect=lambda *a, **k: next(answers)):
            self.assertIsNone(web.check_url("http://rebind.example/"))
            with self.assertRaises(OSError) as cm:
                web._connect_checked("rebind.example", 80, 1.0)
        self.assertIn("blocked", str(cm.exception))

    def test_truncation_flag_independent_of_char_limit(self) -> None:
        big = b"<html><body>" + b"x" * (web.MAX_BYTES + 50) + b"</body></html>"

        class Big(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(big)

            def log_message(self, *a):
                pass

        srv = HTTPServer(("127.0.0.1", 0), Big)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            with mock.patch.dict(os.environ, {"NINA_WEB_ALLOW_PRIVATE": "1"}):
                r = web.web_fetch(ctx(), {"url": f"http://127.0.0.1:{srv.server_address[1]}/", "max_chars": 20000})
        finally:
            srv.shutdown()
        self.assertTrue(r["ok"])
        self.assertTrue(r["truncated"])
        self.assertIn("beginning", r["note"])


class TestDeadline(unittest.TestCase):
    def test_trickling_https_server_cannot_hold_the_fetch(self) -> None:
        openssl = shutil.which("openssl")
        if openssl is None:
            self.skipTest("openssl CLI is required to generate a throwaway TLS certificate")

        stop = threading.Event()
        served = threading.Event()

        class SlowTLS(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/plain")
                self.end_headers()
                served.set()
                try:
                    for _ in range(40):
                        self.wfile.write(b"x")
                        self.wfile.flush()
                        if stop.wait(0.1):
                            break
                except OSError:
                    pass  # the deadline closes the client connection

            def log_message(self, *a):
                pass

        with tempfile.TemporaryDirectory() as tmp:
            cert, key = Path(tmp) / "cert.pem", Path(tmp) / "key.pem"
            subprocess.run(
                [openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                 "-keyout", str(key), "-out", str(cert), "-days", "1",
                 "-subj", "/CN=localhost"],
                check=True, capture_output=True, timeout=15,
            )
            server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            server_context.load_cert_chain(cert, key)
            client_context = ssl.create_default_context(cafile=str(cert))
            with HTTPServer(("127.0.0.1", 0), SlowTLS) as srv:
                srv.socket = server_context.wrap_socket(srv.socket, server_side=True)
                worker = threading.Thread(target=srv.serve_forever, daemon=True)
                worker.start()
                deadline = 0.75
                try:
                    with mock.patch.dict(os.environ, {"NINA_WEB_ALLOW_PRIVATE": "1"}), \
                            mock.patch.object(web, "TOTAL_SECONDS", deadline), \
                            mock.patch.object(ssl, "_create_default_https_context", return_value=client_context):
                        started = time.monotonic()
                        result = web.web_fetch(ctx(), {"url": f"https://localhost:{srv.server_port}/"})
                        elapsed = time.monotonic() - started
                finally:
                    stop.set()
                    srv.shutdown()
                    worker.join(timeout=2)
                self.assertTrue(served.is_set(), result)
                self.assertLess(elapsed, deadline + 1.0)
                self.assertTrue(result["ok"], result)
                self.assertTrue(result["truncated"], result)

    def test_trickling_server_cannot_hold_the_fetch(self) -> None:
        import time as _t

        class Slow(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/plain")
                self.end_headers()
                try:
                    for _ in range(100):
                        self.wfile.write(b"x")
                        self.wfile.flush()
                        _t.sleep(0.2)
                except OSError:
                    pass

            def log_message(self, *a):
                pass

        srv = HTTPServer(("127.0.0.1", 0), Slow)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        t0 = _t.monotonic()
        try:
            with mock.patch.dict(os.environ, {"NINA_WEB_ALLOW_PRIVATE": "1"}), mock.patch.object(web, "TOTAL_SECONDS", 1.0):
                r = web.web_fetch(ctx(), {"url": f"http://127.0.0.1:{srv.server_address[1]}/"})
        finally:
            srv.shutdown()
        self.assertLess(_t.monotonic() - t0, 5)
        self.assertTrue(r["ok"] and r["truncated"])


class TestDns(unittest.TestCase):
    def test_slow_dns_is_bounded(self) -> None:
        import time as _t
        with mock.patch.object(web.socket, "getaddrinfo", side_effect=lambda *a, **k: _t.sleep(3)), \
                mock.patch.object(web, "DNS_SECONDS", 0.3):
            t0 = _t.monotonic()
            why = web.check_url("http://slow.example/")
        self.assertLess(_t.monotonic() - t0, 2)
        self.assertIn("timed out", why)
