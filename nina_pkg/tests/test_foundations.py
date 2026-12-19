from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nina.agent.runner import run_headless_turn
from nina.cli import cmd_eval
from nina.config import NinaConfig, load_config, save_config
from nina.daemon import _fetch_watcher_snapshot
from nina.gateway import dispatch_slash_command
from nina.providers import _http_sse_chat, chat_completion
from nina.vault import NinaVault


class _FakeSSEResp:
    def __init__(self, lines: list[bytes], content_type: str = "text/event-stream") -> None:
        self._lines = lines
        self.headers = {"Content-Type": content_type}

    def __enter__(self) -> "_FakeSSEResp":
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def __iter__(self):
        return iter(self._lines)

    def read(self) -> bytes:
        return b"".join(self._lines)


class TestFoundations(unittest.TestCase):
    def test_save_config_preserves_extra_sections_and_approval_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            old_home = os.environ.get("NINA_HOME")
            os.environ["NINA_HOME"] = tmp
            try:
                cfg = NinaConfig(
                    provider="nim",
                    model="meta/llama-3.1-8b-instruct",
                    approval_mode="prompt",
                    extra={
                        "fallback_order": ["nim", "openrouter"],
                        "os_sandbox": {"enabled": True, "backend": "auto"},
                        "hooks": {"pre_tool": ["echo pre"], "stop": ["echo stop"]},
                        "mcp_servers": {"github": {"command": "npx"}},
                    },
                )
                save_config(cfg)
                reloaded = load_config()
                self.assertEqual(reloaded.approval_mode, "prompt")
                self.assertEqual(reloaded.extra.get("fallback_order"), ["nim", "openrouter"])
                self.assertEqual(reloaded.extra.get("os_sandbox", {}).get("enabled"), True)
                self.assertEqual(reloaded.extra.get("hooks", {}).get("pre_tool"), ["echo pre"])
                self.assertIn("github", reloaded.extra.get("mcp_servers", {}))
            finally:
                if old_home is None:
                    os.environ.pop("NINA_HOME", None)
                else:
                    os.environ["NINA_HOME"] = old_home

    def test_sse_streaming_tokens_reasoning_tool_calls_and_cancel(self) -> None:
        chunks = [
            b'data: {"model":"m1","choices":[{"delta":{"reasoning_content":"Think "}}]}\n\n',
            b'data: {"choices":[{"delta":{"content":"Hel"}}]}\n\n',
            b'data: {"choices":[{"delta":{"content":"lo"}}]}\n\n',
            b'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"c1","function":{"name":"fs_read","arguments":"{\\"path\\":\\""}}]}}]}\n\n',
            b'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"function":{"arguments":"README.md\\"}"}}]}}]}\n\n',
            b'data: {"usage":{"total_tokens":42}}\n\n',
            b"data: [DONE]\n\n",
        ]
        tokens: list[str] = []
        reasonings: list[str] = []
        with patch("nina.providers.urllib.request.urlopen", return_value=_FakeSSEResp(chunks)):
            parsed = _http_sse_chat(
                "openai_compatible",
                "m1",
                "https://example.com/v1/chat/completions",
                headers={"Authorization": "Bearer k"},
                payload={"model": "m1", "messages": []},
                on_token=tokens.append,
                on_reasoning_token=reasonings.append,
            )

        self.assertEqual("".join(tokens), "Hello")
        self.assertEqual("".join(reasonings), "Think ")
        self.assertEqual(parsed["content"], "Hello")
        self.assertEqual(parsed["reasoning_content"], "Think ")
        self.assertEqual(parsed["tool_calls"][0]["name"], "fs_read")
        self.assertEqual(parsed["tool_calls"][0]["arguments"], {"path": "README.md"})
        self.assertEqual(parsed["usage"]["total_tokens"], 42)

        json_fallback = json.dumps(
            {
                "model": "m1",
                "choices": [{"message": {"role": "assistant", "content": "Fallback ok"}}],
                "usage": {"total_tokens": 9},
            }
        ).encode("utf-8")
        fb_tokens: list[str] = []
        with patch(
            "nina.providers.urllib.request.urlopen",
            return_value=_FakeSSEResp([json_fallback], content_type="application/json"),
        ):
            fb_parsed = _http_sse_chat(
                "openai_compatible",
                "m1",
                "https://example.com/v1/chat/completions",
                headers={"Authorization": "Bearer k"},
                payload={"model": "m1", "messages": []},
                on_token=fb_tokens.append,
            )
        self.assertEqual(fb_tokens, ["Fallback ok"])
        self.assertEqual(fb_parsed["content"], "Fallback ok")

        cancel_ev = threading.Event()
        partial_chunks = [
            b'data: {"choices":[{"delta":{"content":"first"}}]}\n\n',
            b'data: {"choices":[{"delta":{"content":"second"}}]}\n\n',
        ]

        def cancel_on_first(tok: str) -> None:
            if tok == "first":
                cancel_ev.set()

        cfg = NinaConfig(provider="openai_compatible", base_url="https://example.com/v1", model="m1")
        with (
            patch.dict(os.environ, {"OPENAI_COMPATIBLE_API_KEY": "test-key"}),
            patch("nina.providers.urllib.request.urlopen", return_value=_FakeSSEResp(partial_chunks)),
        ):
            with self.assertRaises(KeyboardInterrupt):
                chat_completion(
                    cfg,
                    [{"role": "user", "content": "hi"}],
                    stream=True,
                    on_token=cancel_on_first,
                    cancel_event=cancel_ev,
                )

    def test_core_plan_mode_blocks_edits_and_auto_mode_verifies(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".nina").mkdir()
            (root / ".nina" / "checks").write_text("python3 --version\n", encoding="utf-8")
            target_file = root / "note.txt"
            target_file.write_text("initial\n", encoding="utf-8")
            vault = NinaVault(root / "vault.db")
            vault.upsert_fact("note", "convention", "Keep note lowercase", source_surface="cli")

            tool_reply = {
                "provider": "nim",
                "model": "nvidia/nemotron-3.5-lightning-30b-a3b",
                "content": "",
                "reasoning_content": "",
                "tool_calls": [
                    {"id": "c1", "name": "fs_write", "arguments": {"path": "note.txt", "content": "mutated"}}
                ],
                "usage": {"total_tokens": 10},
                "raw_message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "c1",
                            "type": "function",
                            "function": {"name": "fs_write", "arguments": '{"path":"note.txt","content":"mutated"}'},
                        }
                    ],
                },
            }
            done_reply = {
                "provider": "nim",
                "model": "nvidia/nemotron-3.5-lightning-30b-a3b",
                "content": "Updated note.txt cleanly.",
                "reasoning_content": "",
                "tool_calls": [],
                "usage": {"total_tokens": 8},
                "raw_message": {"role": "assistant", "content": "Updated note.txt cleanly."},
            }

            seen_systems: list[str] = []

            def fake_plan(_cfg, msgs, **_kwargs):
                if msgs and msgs[0].get("role") == "system":
                    seen_systems.append(msgs[0]["content"])
                return [tool_reply, done_reply].pop(0) if not getattr(fake_plan, "n", 0) else done_reply

            # Plan mode blocks fs_write before writing
            seq_plan = [tool_reply, done_reply]
            with patch("nina.providers.chat_completion", side_effect=lambda _c, msgs, **kw: (seen_systems.append(msgs[0]["content"]), seq_plan.pop(0))[1]):
                cfg_plan = NinaConfig(provider="nim", model="nvidia/nemotron-3.5-lightning-30b-a3b", workdir=tmp, approval_mode="plan")
                res_plan = run_headless_turn("Update note.txt", cfg=cfg_plan, vault=vault, workdir=root, home=root, session_id="t_plan", plan=False)

            self.assertEqual(target_file.read_text(encoding="utf-8"), "initial\n")
            self.assertEqual(res_plan.approval_mode, "plan")
            self.assertTrue(any("Keep note lowercase" in s for s in seen_systems))

            # Auto mode allows write, runs auto_check, and records verified=True episode
            seq_auto = [tool_reply, done_reply]
            with patch("nina.providers.chat_completion", side_effect=lambda _c, _m, **kw: seq_auto.pop(0)):
                cfg_auto = NinaConfig(provider="nim", model="nvidia/nemotron-3.5-lightning-30b-a3b", workdir=tmp, approval_mode="auto")
                res_auto = run_headless_turn("Update note.txt", cfg=cfg_auto, vault=vault, workdir=root, home=root, session_id="t_auto", plan=False)

            self.assertEqual(target_file.read_text(encoding="utf-8"), "mutated")
            self.assertTrue(res_auto.verified)
            self.assertEqual(res_auto.eval_score, 1.0)

    def test_eval_scoring_drift_watcher_gateway_and_cli(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            old_home = os.environ.get("NINA_HOME")
            old_workdir = os.environ.get("NINA_WORKDIR")
            os.environ["NINA_HOME"] = tmp
            os.environ["NINA_WORKDIR"] = str(Path(__file__).resolve().parents[1])
            try:
                vault = NinaVault()
                vault.add_episode(
                    goal="failing turn 1",
                    surface="cli",
                    voc_tier="LOW",
                    voc_score=0.2,
                    steps_count=1,
                    verified=False,
                    summary="failed",
                    tools_used=[],
                    eval_score=0.3,
                    eval_flags=["UNVERIFIED_EDIT"],
                )
                vault.add_episode(
                    goal="failing turn 2",
                    surface="cli",
                    voc_tier="LOW",
                    voc_score=0.2,
                    steps_count=1,
                    verified=False,
                    summary="failed",
                    tools_used=[],
                    eval_score=0.2,
                    eval_flags=["ROLLED_BACK"],
                )
                ev = vault.eval_summary(limit=10)
                self.assertEqual(ev["consecutive_failures"], 2)

                snap = _fetch_watcher_snapshot(
                    {"id": "w_daily_checkin", "kind": "daily_checkin", "target": "checkin"},
                    Path(tmp),
                    vault=vault,
                )
                self.assertIsNotNone(snap)
                digest, _url, urgent = snap
                self.assertIn("2 consecutive low-score/unverified turns", digest)
                self.assertTrue(urgent)

                cfg = load_config()
                r_app = dispatch_slash_command("/approve prompt", cfg=cfg, vault=vault, surface="cli")
                self.assertTrue(r_app.ok)
                self.assertEqual(r_app.data.get("approval_mode"), "prompt")
                self.assertEqual(load_config().approval_mode, "prompt")

                r_eval = dispatch_slash_command("/eval 10", cfg=load_config(), vault=vault, surface="cli")
                self.assertTrue(r_eval.handled)
                self.assertIn("Avg score", r_eval.text)

                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = cmd_eval(limit=10, json_out=True, strict=True)
                self.assertEqual(rc, 1)
                parsed = json.loads(buf.getvalue())
                self.assertEqual(parsed["eval_summary"]["consecutive_failures"], 2)
            finally:
                if old_home is None:
                    os.environ.pop("NINA_HOME", None)
                else:
                    os.environ["NINA_HOME"] = old_home
                if old_workdir is None:
                    os.environ.pop("NINA_WORKDIR", None)
                else:
                    os.environ["NINA_WORKDIR"] = old_workdir


if __name__ == "__main__":
    unittest.main()
