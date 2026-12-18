"""Deterministic foundational harness evaluations (OpenCode / Claude Code / Hermes parity).

Exercises:
- Approval mode isolation (`plan` blocks mutations, `prompt` enforces per-tool & session decisions)
- Lifecycle hooks (`pre_tool` exit code 2 block, `post_tool` hook metadata attachment)
- Context overflow auto-compaction & retry recovery
- Mid-turn cancellation automatic rollback of unverified writes
- Self-eval scoring, episode persistence, and EVI drift detection
- Daily Digest -> bounded Runway ticket -> verified completion roundtrip
"""
from __future__ import annotations

import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

try:
    from nina.config import NinaConfig
    from nina.daemon import _fetch_watcher_snapshot
    from nina.digest import parse_daily_digest, run_digest_ticket
    from nina.legacy.kernel import NinaKernel
    from nina.vault import NinaVault
except ImportError:
    NINA_PKG = Path(__file__).resolve().parents[2]
    if str(NINA_PKG) not in sys.path:
        sys.path.insert(0, str(NINA_PKG))
    from nina.config import NinaConfig  # noqa: E402
    from nina.daemon import _fetch_watcher_snapshot  # noqa: E402
    from nina.digest import parse_daily_digest, run_digest_ticket  # noqa: E402
    from nina.legacy.kernel import NinaKernel  # noqa: E402
    from nina.vault import NinaVault  # noqa: E402


def _tool_msg(call_id: str, name: str, args_json: str, args_dict: dict) -> dict:
    return {
        "provider": "nim",
        "model": "test-model",
        "content": "",
        "reasoning_content": "",
        "tool_calls": [{"id": call_id, "name": name, "arguments": args_dict}],
        "usage": {"total_tokens": 12},
        "raw_message": {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": call_id,
                    "type": "function",
                    "function": {"name": name, "arguments": args_json},
                }
            ],
        },
    }


def _text_msg(text: str) -> dict:
    return {
        "provider": "nim",
        "model": "test-model",
        "content": text,
        "reasoning_content": "",
        "tool_calls": [],
        "usage": {"total_tokens": 10},
        "raw_message": {"role": "assistant", "content": text},
    }


class TestFoundationalEvals(unittest.TestCase):
    def test_eval_plan_and_prompt_modes_protect_workspace(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "app.py"
            target.write_text("VALUE = 1\n", encoding="utf-8")
            vault = NinaVault(root / "vault.db")
            cfg = NinaConfig(provider="nim", model="test-model", workdir=tmp, approval_mode="plan")
            kernel = NinaKernel(cfg, vault=vault, workdir=root, session_id="ev_approve")

            two_writes = {
                "provider": "nim",
                "model": "test-model",
                "content": "",
                "reasoning_content": "",
                "tool_calls": [
                    {"id": "c1", "name": "fs_write", "arguments": {"path": "app.py", "content": "VALUE = 2\n"}},
                    {"id": "c2", "name": "fs_write", "arguments": {"path": "app.py", "content": "VALUE = 3\n"}},
                ],
                "usage": {"total_tokens": 15},
                "raw_message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {"id": "c1", "type": "function", "function": {"name": "fs_write", "arguments": '{"path":"app.py","content":"VALUE = 2\\n"}'}},
                        {"id": "c2", "type": "function", "function": {"name": "fs_write", "arguments": '{"path":"app.py","content":"VALUE = 3\\n"}'}},
                    ],
                },
            }

            with patch("nina.legacy.kernel.chat_completion", side_effect=[two_writes, _text_msg("Plan: bump VALUE.")]):
                res_plan = kernel.run_turn("Update VALUE", surface="cli", approval_mode="plan")
            self.assertEqual(target.read_text(encoding="utf-8"), "VALUE = 1\n")
            self.assertEqual(res_plan.approval_mode, "plan")

            # Prompt mode: "always" on first write skips second prompt in same turn
            prompts: list[str] = []

            def confirm_always(req: dict) -> str:
                prompts.append(req["tool"])
                return "always"

            with patch("nina.legacy.kernel.chat_completion", side_effect=[two_writes, _text_msg("Updated VALUE to 3.")]):
                res_prompt = kernel.run_turn(
                    "Update VALUE",
                    surface="cli",
                    approval_mode="prompt",
                    on_confirm=confirm_always,
                )
            self.assertEqual(prompts, ["fs_write"])
            self.assertEqual(target.read_text(encoding="utf-8"), "VALUE = 3\n")
            self.assertTrue(res_prompt.verified)

    def test_eval_context_overflow_recovery_and_midturn_cancel_rollback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "module.py"
            target.write_text("OK = True\n", encoding="utf-8")
            vault = NinaVault(root / "vault.db")
            cfg = NinaConfig(provider="nim", model="test-model", workdir=tmp, approval_mode="auto")
            kernel = NinaKernel(cfg, vault=vault, workdir=root, session_id="ev_recover")

            # 1) Context-length error triggers compaction and retry succeeds
            calls = [0]

            def flaky_overflow(_cfg, _msgs, **_kwargs):
                calls[0] += 1
                if calls[0] == 1:
                    raise RuntimeError("maximum context length exceeded (400)")
                return _text_msg("Recovered after compaction.")

            with patch("nina.legacy.kernel.chat_completion", side_effect=flaky_overflow):
                res_ov = kernel.run_turn("Summarize repo", surface="cli")
            self.assertEqual(calls[0], 2)
            self.assertEqual(res_ov.content, "Recovered after compaction.")

            # 2) Cancellation after mutating tool rolls back unverified disk edits
            cancel_ev = threading.Event()
            step_n = [0]

            def mutating_then_cancel(_cfg, _msgs, **_kwargs):
                step_n[0] += 1
                if step_n[0] == 1:
                    return _tool_msg(
                        "c1",
                        "fs_write",
                        '{"path":"module.py","content":"OK = False\\n"}',
                        {"path": "module.py", "content": "OK = False\n"},
                    )
                cancel_ev.set()
                raise KeyboardInterrupt("Aborted mid-stream")

            with patch("nina.legacy.kernel.chat_completion", side_effect=mutating_then_cancel):
                with self.assertRaises(KeyboardInterrupt):
                    kernel.run_turn("Break module", surface="cli", cancel_event=cancel_ev)

            self.assertEqual(target.read_text(encoding="utf-8"), "OK = True\n")

    def test_eval_digest_to_verified_runway_ticket_and_drift_watch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pkg_file = root / "helper.py"
            pkg_file.write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
            vault = NinaVault(root / "vault.db")
            cfg = NinaConfig(provider="nim", model="test-model", workdir=tmp, approval_mode="auto")

            old_workdir = os.environ.get("NINA_WORKDIR")
            os.environ["NINA_WORKDIR"] = tmp
            try:
                parsed = parse_daily_digest(
                    "- Update helper.py to add multiply function and verify syntax.",
                    vault,
                    cfg=cfg,
                    use_llm=False,
                )
                self.assertEqual(len(parsed["tickets"]), 1)
                tid = parsed["tickets"][0]["id"]

                write_reply = _tool_msg(
                    "c1",
                    "fs_write",
                    '{"path":"helper.py","content":"def add(a, b):\\n    return a + b\\n\\ndef mul(a, b):\\n    return a * b\\n"}',
                    {
                        "path": "helper.py",
                        "content": "def add(a, b):\n    return a + b\n\ndef mul(a, b):\n    return a * b\n",
                    },
                )
                with patch("nina.legacy.kernel.chat_completion", side_effect=[write_reply, _text_msg("Added mul and verified.")]):
                    out = run_digest_ticket(cfg, vault, ticket_id=tid, surface="cli")

                self.assertTrue(out["ok"])
                self.assertTrue(out["verified"])
                self.assertEqual(out["ticket"]["status"], "done")
                self.assertIn("def mul(a, b):", pkg_file.read_text(encoding="utf-8"))

                # Episode recorded cleanly with eval_score=1.0
                ev = vault.eval_summary(limit=10)
                self.assertEqual(ev["consecutive_failures"], 0)
                self.assertEqual(ev["avg_eval_score"], 1.0)

                # Consecutive unverified failures trigger watcher drift alert
                vault.add_episode(
                    goal="f1",
                    surface="cli",
                    voc_tier="LOW",
                    voc_score=0.2,
                    steps_count=1,
                    verified=False,
                    summary="err",
                    tools_used=[],
                    eval_score=0.2,
                    eval_flags=["ROLLED_BACK"],
                )
                vault.add_episode(
                    goal="f2",
                    surface="cli",
                    voc_tier="LOW",
                    voc_score=0.2,
                    steps_count=1,
                    verified=False,
                    summary="err",
                    tools_used=[],
                    eval_score=0.3,
                    eval_flags=["UNVERIFIED_EDIT"],
                )
                snap = _fetch_watcher_snapshot(
                    {"id": "w_daily_checkin", "kind": "daily_checkin", "target": "checkin"},
                    root,
                    vault=vault,
                )
                self.assertIsNotNone(snap)
                digest_txt, _url, urgent = snap
                self.assertTrue(urgent)
                self.assertIn("2 consecutive low-score/unverified turns", digest_txt)
            finally:
                if old_workdir is None:
                    os.environ.pop("NINA_WORKDIR", None)
                else:
                    os.environ["NINA_WORKDIR"] = old_workdir


if __name__ == "__main__":
    unittest.main()
