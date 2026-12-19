from __future__ import annotations

import json
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from unittest.mock import patch

from nina.core.llm import LLM, LLMError, llm_from_env


def serve(responses: list[tuple[int, dict]], auths: list[str] | None = None):
    seen: list[dict] = []

    class H(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append(body)
            if auths is not None:
                auths.append(self.headers.get("Authorization", ""))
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
        now = [0.0]

        def sleep(s: float) -> None:
            now[0] += s

        return LLM(f"http://127.0.0.1:{srv.server_port}/v1", "m", "k", sleep=sleep, clock=lambda: now[0], **kw)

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

    def test_429_rotates_to_the_next_key_immediately(self) -> None:
        auths: list[str] = []
        srv, seen = serve([(429, {"error": "slow"}), ok("hi")], auths)
        sleeps: list[float] = []
        llm = LLM(f"http://127.0.0.1:{srv.server_port}/v1", "m", keys=["k1", "k2"], start=0, sleep=sleeps.append)
        r = llm.chat([{"role": "user", "content": "x"}], tools=None)
        self.assertEqual((r.text, len(seen)), ("hi", 2))
        self.assertEqual(auths, ["Bearer k1", "Bearer k2"])
        self.assertEqual(sleeps, [])

    def test_429_keeps_key_in_cooldown_across_calls(self) -> None:
        auths: list[str] = []
        srv, _ = serve([(429, {"error": "slow"}), ok("a"), ok("b"), ok("c")], auths)
        now = [0.0]
        llm = LLM(f"http://127.0.0.1:{srv.server_port}/v1", "m", keys=["k1", "k2"], start=0, cooldown_s=30,
                  clock=lambda: now[0], sleep=lambda s: None)
        llm.chat([{"role": "user", "content": "x"}], tools=None)  # k1 429 -> k2
        llm.chat([{"role": "user", "content": "x"}], tools=None)  # k1 still cooling -> k2
        now[0] = 31.0
        llm.chat([{"role": "user", "content": "x"}], tools=None)  # k1 cooled down -> k1
        self.assertEqual(auths, ["Bearer k1", "Bearer k2", "Bearer k2", "Bearer k1"])

    def test_all_keys_cooling_waits_for_the_earliest_and_never_reuses_early(self) -> None:
        auths: list[str] = []
        srv, seen = serve([(429, {"error": "slow"}), (429, {"error": "slow"}), ok("back")], auths)
        now = [0.0]
        sleeps: list[float] = []

        def sleep(s: float) -> None:
            sleeps.append(s)
            now[0] += s

        llm = LLM(f"http://127.0.0.1:{srv.server_port}/v1", "m", keys=["k1", "k2"], retries=2, cooldown_s=20,
                  clock=lambda: now[0], sleep=sleep, start=0)
        r = llm.chat([{"role": "user", "content": "x"}], tools=None)
        self.assertEqual((r.text, len(seen)), ("back", 3))
        self.assertEqual(auths, ["Bearer k1", "Bearer k2", "Bearer k1"])
        self.assertGreaterEqual(sum(sleeps), 19.0)  # waited out k1's cooldown, did not clear it

    def test_gives_up_when_keys_stay_rate_limited_past_the_wait_limit(self) -> None:
        srv, _ = serve([(429, {"error": "slow"})])
        now = [0.0]

        def sleep(s: float) -> None:
            now[0] += s

        llm = LLM(f"http://127.0.0.1:{srv.server_port}/v1", "m", keys=["k1"], retries=5, cooldown_s=500,
                  clock=lambda: now[0], sleep=sleep, start=0)
        with self.assertRaises(LLMError) as cm:
            llm.chat([{"role": "user", "content": "x"}], tools=None)
        self.assertIn("rate-limited", str(cm.exception))

    def test_llm_from_env_collects_all_nim_keys_in_order(self) -> None:
        with patch.dict("os.environ", {"NIM_1": "a", "NIM_3": "c", "NIM_2": "b"}, clear=True):
            llm = llm_from_env()
        self.assertEqual(llm._pool.keys, ["a", "b", "c"])
        self.assertEqual(llm.model, "nvidia/nemotron-3.5-super-vl-120b-a12b")
        with patch.dict("os.environ", {"NVIDIA_API_KEY": "x", "NIM_1": "a", "NIM_2": "x"}, clear=True):
            llm = llm_from_env()
        self.assertEqual(llm._pool.keys, ["x", "a"])

    def test_llm_from_env_missing_key_names_the_env_vars(self) -> None:
        with patch.dict("os.environ", {}, clear=True):
            with self.assertRaises(LLMError) as cm:
                llm_from_env()
        self.assertIn("NVIDIA_API_KEY", str(cm.exception))
        self.assertIn("NIM_1", str(cm.exception))


if __name__ == "__main__":
    unittest.main()


class TestKeyPoolRotation(unittest.TestCase):
    def test_retry_after_sets_the_cooldown(self) -> None:
        from nina.core.llm import KeyPool
        now = [0.0]
        p = KeyPool(["a", "b"], cooldown_s=30, clock=lambda: now[0], start=0)
        p.penalize(0, 5)
        now[0] = 6.0
        self.assertEqual(p.acquire(), (0, "a"))
        p.penalize(1, 9999)  # capped
        self.assertLessEqual(p.wait_s(), 120.0)

    def test_pools_do_not_all_start_on_the_same_key(self) -> None:
        from nina.core.llm import KeyPool
        firsts = {KeyPool(["a", "b", "c", "d", "e", "f"]).acquire()[0] for _ in range(60)}
        self.assertGreater(len(firsts), 1)


class _FakeStreamResponse:
    """Fake urllib response: context manager, iterable of SSE byte lines, read() -> joined bytes."""

    def __init__(self, lines: list[bytes]) -> None:
        self._lines = list(lines)
        self._body = b"".join(self._lines)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def __iter__(self):
        return iter(self._lines)

    def read(self):
        return self._body


class TestStreamingChat(unittest.TestCase):
    def _llm(self):
        return LLM("http://127.0.0.1:9/v1", "m", keys=["k"], sleep=lambda s: None)

    def test_streams_content_deltas_in_order_and_captures_usage(self):
        lines = [
            b'data: {"choices":[{"delta":{"content":"Hel"}}]}\n',
            b'data: {"choices":[{"delta":{"content":"lo"}}]}\n',
            b'data: {"choices":[{"delta":{}}], "usage":{"total_tokens":9}}\n',
            b"data: [DONE]\n",
        ]
        with patch("nina.core.llm.urllib.request.urlopen") as mock:
            mock.return_value = _FakeStreamResponse(lines)
            received = []
            r = self._llm().chat([{"role": "user", "content": "hi"}], tools=None, on_text=received.append)
            body = json.loads(mock.call_args.args[0].data)
        self.assertEqual(received, ["Hel", "lo"])
        self.assertEqual(r.text, "Hello")
        self.assertEqual(r.usage, {"total_tokens": 9})
        self.assertTrue(body["stream"])

    def test_streams_tool_call_fragments_into_tool_calls(self):
        chunk1 = {
            "choices": [{
                "delta": {
                    "tool_calls": [{
                        "index": 0,
                        "id": "t1",
                        "function": {"name": "fs_read", "arguments": '{"path": "'}
                    }]
                }
            }]
        }
        chunk2 = {
            "choices": [{
                "delta": {
                    "tool_calls": [{
                        "index": 0,
                        "function": {"arguments": 'a.py"}'}
                    }]
                }
            }]
        }
        lines = [b"data: " + json.dumps(c).encode() + b"\n" for c in (chunk1, chunk2)] + [b"data: [DONE]\n"]
        with patch("nina.core.llm.urllib.request.urlopen") as mock:
            mock.return_value = _FakeStreamResponse(lines)
            r = self._llm().chat([{"role": "user", "content": "hi"}], tools=None, on_text=lambda d: None)
        self.assertEqual([(tc.id, tc.name, tc.args) for tc in r.tool_calls], [("t1", "fs_read", {"path": "a.py"})])

    def test_plain_json_response_still_yields_reply(self):
        payload = {"choices": [{"message": {"role": "assistant", "content": "plain answer"}}], "usage": {"total_tokens": 3}}
        lines = [json.dumps(payload).encode()]
        with patch("nina.core.llm.urllib.request.urlopen") as mock:
            mock.return_value = _FakeStreamResponse(lines)
            r = self._llm().chat([{"role": "user", "content": "hi"}], tools=None, on_text=lambda d: None)
        self.assertEqual(r.text, "plain answer")
        self.assertEqual(r.usage, {"total_tokens": 3})
        self.assertEqual(r.reasoning, "")

    def test_reasoning_content_deltas_land_in_reasoning(self):
        lines = [
            b'data: {"choices":[{"delta":{"reasoning_content":"think"}}]}\n',
            b'data: {"choices":[{"delta":{"reasoning_content":"ing"}}]}\n',
            b'data: {"choices":[{"delta":{"content":"answer"}}]}\n',
            b"data: [DONE]\n",
        ]
        with patch("nina.core.llm.urllib.request.urlopen") as mock:
            mock.return_value = _FakeStreamResponse(lines)
            received = []
            r = self._llm().chat([{"role": "user", "content": "hi"}], tools=None, on_text=received.append)
        self.assertEqual(received, ["answer"])
        self.assertEqual(r.text, "answer")
        self.assertEqual(r.reasoning, "thinking")
