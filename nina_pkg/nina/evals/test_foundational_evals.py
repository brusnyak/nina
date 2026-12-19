"""Deterministic foundational harness evaluations on the unified nina.core runtime."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

try:
    from nina.agent.runner import run_headless_turn
    from nina.config import NinaConfig
    from nina.daemon import _fetch_watcher_snapshot
    from nina.digest import parse_daily_digest, run_digest_ticket
    from nina.vault import NinaVault
except ImportError:
    NINA_PKG = Path(__file__).resolve().parents[2]
    if str(NINA_PKG) not in sys.path:
        sys.path.insert(0, str(NINA_PKG))
    from nina.agent.runner import run_headless_turn  # noqa: E402
    from nina.config import NinaConfig  # noqa: E402
    from nina.daemon import _fetch_watcher_snapshot  # noqa: E402
    from nina.digest import parse_daily_digest, run_digest_ticket  # noqa: E402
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
    def test_eval_plan_and_auto_modes_protect_workspace(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".nina").mkdir()
            (root / ".nina" / "checks").write_text("python3 --version\n", encoding="utf-8")
            target = root / "app.py"
            target.write_text("VALUE = 1\n", encoding="utf-8")
            vault = NinaVault(root / "vault.db")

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
                "raw_message": {"role": "assistant", "content": "", "tool_calls": []},
            }

            cfg_plan = NinaConfig(provider="nim", model="test-model", workdir=tmp, approval_mode="plan")
            with patch("nina.providers.chat_completion", side_effect=[two_writes, _text_msg("Plan: bump VALUE.")]):
                res_plan = run_headless_turn("Update VALUE", cfg=cfg_plan, vault=vault, workdir=root, home=root, session_id="ev_plan", plan=False)
            self.assertEqual(target.read_text(encoding="utf-8"), "VALUE = 1\n")
            self.assertEqual(res_plan.approval_mode, "plan")

            cfg_auto = NinaConfig(provider="nim", model="test-model", workdir=tmp, approval_mode="auto")
            with patch("nina.providers.chat_completion", side_effect=[two_writes, _text_msg("Updated VALUE to 3.")]):
                res_auto = run_headless_turn("Update VALUE", cfg=cfg_auto, vault=vault, workdir=root, home=root, session_id="ev_auto", plan=False)
            self.assertEqual(target.read_text(encoding="utf-8"), "VALUE = 3\n")
            self.assertTrue(res_auto.verified)

    def test_eval_midturn_cancel_rollback_and_digest_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "module.py"
            target.write_text("OK = True\n", encoding="utf-8")
            vault = NinaVault(root / "vault.db")
            cfg = NinaConfig(provider="nim", model="test-model", workdir=tmp, approval_mode="auto")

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
                raise KeyboardInterrupt("Aborted mid-stream")

            with patch("nina.providers.chat_completion", side_effect=mutating_then_cancel):
                with self.assertRaises(KeyboardInterrupt):
                    run_headless_turn("Break module", cfg=cfg, vault=vault, workdir=root, home=root, session_id="ev_cancel", plan=False)

            self.assertEqual(target.read_text(encoding="utf-8"), "OK = True\n")

            (root / ".nina").mkdir()
            (root / ".nina" / "checks").write_text("python3 --version\n", encoding="utf-8")
            pkg_file = root / "helper.py"
            pkg_file.write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")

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
                with patch("nina.providers.chat_completion", side_effect=[write_reply, _text_msg("Added mul and verified.")]):
                    out = run_digest_ticket(cfg, vault, ticket_id=tid, surface="cli")

                self.assertTrue(out["ok"])
                self.assertTrue(out["verified"])
                self.assertEqual(out["ticket"]["status"], "done")
                self.assertIn("def mul(a, b):", pkg_file.read_text(encoding="utf-8"))

                vault.add_episode(
                    goal="f1", surface="cli", voc_tier="LOW", voc_score=0.2, steps_count=1,
                    verified=False, summary="err", tools_used=[], eval_score=0.2, eval_flags=["ROLLED_BACK"],
                )
                vault.add_episode(
                    goal="f2", surface="cli", voc_tier="LOW", voc_score=0.2, steps_count=1,
                    verified=False, summary="err", tools_used=[], eval_score=0.3, eval_flags=["UNVERIFIED_EDIT"],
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
