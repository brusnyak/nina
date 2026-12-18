from __future__ import annotations

import json
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from nina.core.llm import LLM, LLMError


def serve(responses: list[tuple[int, dict]]):
    seen: list[dict] = []

    class H(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append(body)
            code, payload = responses[min(len(seen) - 1, len(responses) - 1)]
            raw = json.dumps(payload).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *a):  # silence
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, seen


def ok(content=None, calls=None, tokens=12):
    msg = {"role": "assistant", "content": content}
    if calls:
        msg["tool_calls"] = calls
    return 200, {"choices": [{"message": msg}], "usage": {"total_tokens": tokens}}


class TestLLM(unittest.TestCase):
    def _llm(self, srv, **kw):
        return LLM(f"http://127.0.0.1:{srv.server_port}/v1", "m", "k", sleep=lambda s: None, **kw)

    def test_parses_tool_call_and_usage(self) -> None:
        call = {"id": "c1", "type": "function", "function": {"name": "fs_read", "arguments": '{"path":"a.py"}'}}
        srv, seen = serve([ok(calls=[call], tokens=42)])
        r = self._llm(srv).chat([{"role": "user", "content": "x"}], tools=[{"type": "function"}])
        self.assertEqual((r.tool_calls[0].name, r.tool_calls[0].args), ("fs_read", {"path": "a.py"}))
        self.assertEqual(r.usage["total_tokens"], 42)
        self.assertEqual(seen[0]["tools"], [{"type": "function"}])

    def test_malformed_arguments_set_args_error_not_raise(self) -> None:
        call = {"id": "c1", "type": "function", "function": {"name": "fs_read", "arguments": '{"path": '}}
        srv, _ = serve([ok(calls=[call])])
        r = self._llm(srv).chat([{"role": "user", "content": "x"}], tools=None)
        self.assertEqual(r.tool_calls[0].args, {})
        self.assertTrue(r.tool_calls[0].args_error)

    def test_retries_429_then_succeeds(self) -> None:
        srv, seen = serve([(429, {"error": "slow"}), (429, {"error": "slow"}), ok("hello")])
        r = self._llm(srv).chat([{"role": "user", "content": "x"}], tools=None)
        self.assertEqual((r.text, len(seen)), ("hello", 3))

    def test_gives_up_after_retries_with_clear_error(self) -> None:
        srv, seen = serve([(503, {"error": "down"})])
        with self.assertRaises(LLMError) as cm:
            self._llm(srv).chat([{"role": "user", "content": "x"}], tools=None)
        self.assertIn("503", str(cm.exception))
        self.assertEqual(len(seen), 3)

    def test_hard_4xx_is_not_retried(self) -> None:
        srv, seen = serve([(401, {"error": "bad key"})])
        with self.assertRaises(LLMError):
            self._llm(srv).chat([{"role": "user", "content": "x"}], tools=None)
        self.assertEqual(len(seen), 1)

    def test_error_text_never_contains_the_key(self) -> None:
        srv, _ = serve([(401, {"error": "bad key k"})])
        with self.assertRaises(LLMError) as cm:
            LLM(f"http://127.0.0.1:{srv.server_port}/v1", "m", "SECRETKEY123", sleep=lambda s: None).chat([], tools=None)
        self.assertNotIn("SECRETKEY123", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
