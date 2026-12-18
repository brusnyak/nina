from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nina.cli import cmd_eval
from nina.config import NinaConfig, load_config, save_config
from nina.daemon import _fetch_watcher_snapshot
from nina.gateway import dispatch_slash_command
from nina.legacy.kernel import NinaKernel, _evaluate_turn_quality
from nina.legacy.providers import _http_sse_chat, chat_completion
from nina.legacy.tui import NinaTui
from nina.vault import NinaVault


class _FakeLoop:
    def is_running(self) -> bool:
        return True

    def call_soon_threadsafe(self, fn) -> None:
        fn()


class _FakeApp:
    def __init__(self) -> None:
        self.loop = _FakeLoop()
        self.invalidated = 0
        self.style = None

    def invalidate(self) -> None:
        self.invalidated += 1

    def exit(self) -> None:
        return None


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
        with patch("nina.legacy.providers.urllib.request.urlopen", return_value=_FakeSSEResp(chunks)):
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

        # application/json non-SSE fallback still emits tokens cleanly
        json_fallback = json.dumps(
            {
                "model": "m1",
                "choices": [{"message": {"role": "assistant", "content": "Fallback ok"}}],
                "usage": {"total_tokens": 9},
            }
        ).encode("utf-8")
        fb_tokens: list[str] = []
        with patch(
            "nina.legacy.providers.urllib.request.urlopen",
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

        # Mid-stream cancel immediately raises KeyboardInterrupt and propagates out of chat_completion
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
            patch("nina.legacy.providers.urllib.request.urlopen", return_value=_FakeSSEResp(partial_chunks)),
        ):
            with self.assertRaises(KeyboardInterrupt):
                chat_completion(
                    cfg,
                    [{"role": "user", "content": "hi"}],
                    stream=True,
                    on_token=cancel_on_first,
                    cancel_event=cancel_ev,
                )

    def test_kernel_plan_prompt_hooks_episode_recall_and_eval(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target_file = root / "note.txt"
            target_file.write_text("initial\n", encoding="utf-8")
            vault = NinaVault(root / "vault.db")
            vault.add_episode(
                goal="Update note file cleanly",
                surface="cli",
                voc_tier="LOW",
                voc_score=0.2,
                steps_count=1,
                verified=True,
                summary="Read note.txt and wrote verified update.",
                tools_used=["fs_read", "fs_write"],
                eval_score=1.0,
                eval_flags=[],
            )

            cfg = NinaConfig(
                provider="nim",
                model="nvidia/nemotron-3.5-lightning-30b-a3b",
                workdir=tmp,
                approval_mode="plan",
            )
            kernel = NinaKernel(cfg, vault=vault, workdir=root, session_id="t_found")

            # System prompt recalls matching prior episode
            from nina.legacy.voc import compute_voc_decision

            voc = compute_voc_decision("Update note file", cfg, vault)
            sys_prompt = kernel._build_system_prompt(voc, "Update note file", "cli", approval_mode="plan")
            self.assertIn("PAST RELEVANT EPISODES", sys_prompt)
            self.assertIn("plan (READ-ONLY", sys_prompt)

            # Plan mode blocks fs_write before writing
            tool_reply = {
                "provider": "nim",
                "model": cfg.model,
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
                "model": cfg.model,
                "content": "Plan: would update note.txt.",
                "reasoning_content": "",
                "tool_calls": [],
                "usage": {"total_tokens": 8},
                "raw_message": {"role": "assistant", "content": "Plan: would update note.txt."},
            }
            with patch("nina.legacy.kernel.chat_completion", side_effect=[tool_reply, done_reply]):
                res_plan = kernel.run_turn("Update note.txt", surface="cli", approval_mode="plan")

            self.assertEqual(target_file.read_text(encoding="utf-8"), "initial\n")
            self.assertEqual(res_plan.approval_mode, "plan")
            self.assertIn("Plan: would update note.txt.", res_plan.content)

            # Prompt mode denies when declined, executes when approved once
            with patch("nina.legacy.kernel.chat_completion", side_effect=[tool_reply, done_reply]):
                kernel.run_turn(
                    "Update note.txt",
                    surface="cli",
                    approval_mode="prompt",
                    on_confirm=lambda _req: "deny",
                )
            self.assertEqual(target_file.read_text(encoding="utf-8"), "initial\n")

            seen_confirm: list[str] = []
            with patch("nina.legacy.kernel.chat_completion", side_effect=[tool_reply, done_reply]):
                res_prompt = kernel.run_turn(
                    "Update note.txt",
                    surface="cli",
                    approval_mode="prompt",
                    on_confirm=lambda req: (seen_confirm.append(req["tool"]), "once")[1],
                )
            self.assertEqual(seen_confirm, ["fs_write"])
            self.assertEqual(target_file.read_text(encoding="utf-8"), "mutated")
            self.assertTrue(res_prompt.verified)
            self.assertEqual(res_prompt.eval_score, 1.0)

            # pre_tool hook returning exit 2 blocks mutating tool in auto mode
            hook_cfg = NinaConfig(
                provider="nim",
                model="nvidia/nemotron-3.5-lightning-30b-a3b",
                workdir=tmp,
                approval_mode="auto",
                extra={"hooks": {"pre_tool": [f"{sys.executable} -c 'import sys; sys.exit(2)'"]}},
            )
            hook_kernel = NinaKernel(hook_cfg, vault=vault, workdir=root, session_id="t_hook")
            target_file.write_text("before_hook\n", encoding="utf-8")
            with patch("nina.legacy.kernel.chat_completion", side_effect=[tool_reply, done_reply]):
                hook_kernel.run_turn("Update note.txt", surface="cli")
            self.assertEqual(target_file.read_text(encoding="utf-8"), "before_hook\n")

    def test_eval_scoring_drift_watcher_gateway_and_cli(self) -> None:
        score, flags = _evaluate_turn_quality(
            content="No response text returned.",
            tool_trace=[{"name": "fs_patch", "ok": False}],
            mutated_files={"a.py"},
            verified=False,
            rolled_back=["a.py"],
            had_loop_breaker=True,
        )
        self.assertLessEqual(score, 0.25)
        self.assertIn("EMPTY_ANSWER", flags)
        self.assertIn("ROLLED_BACK", flags)
        self.assertIn("TOOL_LOOP", flags)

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

    def test_tui_streaming_and_inline_confirm_resolution(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vault = NinaVault(root / "vault.db")
            cfg = NinaConfig(
                provider="nim",
                model="nvidia/nemotron-3.5-lightning-30b-a3b",
                workdir=tmp,
                approval_mode="prompt",
            )
            kernel = NinaKernel(cfg, vault=vault, workdir=root, session_id="t_tui_confirm")
            tui = NinaTui(kernel, vault, session_id="t_tui_confirm")
            tui._app = _FakeApp()
            tui.input_buffer = SimpleNamespace(text="write hello")

            def fake_chat(_cfg, _msgs, **kwargs):
                if kwargs.get("on_token"):
                    kwargs["on_token"]("Hello ")
                    kwargs["on_token"]("world!")
                if len(_msgs) <= 2:
                    return {
                        "provider": "nim",
                        "model": cfg.model,
                        "content": "",
                        "reasoning_content": "",
                        "tool_calls": [
                            {"id": "c1", "name": "fs_write", "arguments": {"path": "out.txt", "content": "ok"}}
                        ],
                        "usage": {"total_tokens": 5},
                        "raw_message": {
                            "role": "assistant",
                            "content": "",
                            "tool_calls": [
                                {
                                    "id": "c1",
                                    "type": "function",
                                    "function": {"name": "fs_write", "arguments": '{"path":"out.txt","content":"ok"}'},
                                }
                            ],
                        },
                    }
                return {
                    "provider": "nim",
                    "model": cfg.model,
                    "content": "Hello world!",
                    "reasoning_content": "",
                    "tool_calls": [],
                    "usage": {"total_tokens": 7},
                    "raw_message": {"role": "assistant", "content": "Hello world!"},
                }

            with patch("nina.legacy.kernel.chat_completion", side_effect=fake_chat):
                tui._submit()
                deadline = time.monotonic() + 3.0
                while tui._pending_confirm is None and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertIsNotNone(tui._pending_confirm)
                tui._resolve_confirm("once")
                if tui.worker_thread is not None:
                    tui.worker_thread.join(timeout=5.0)

            self.assertFalse(tui.busy)
            self.assertEqual((root / "out.txt").read_text(encoding="utf-8"), "ok")
            rendered = "".join(txt for _, txt in tui.frags)
            self.assertEqual(rendered.count("Hello world!"), 1)
            self.assertEqual(tui._streaming_text, "")


if __name__ == "__main__":
    unittest.main()
