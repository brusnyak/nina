from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nina.config import NinaConfig
from nina.legacy.kernel import NinaKernel, _announces_unfinished_action
from nina.vault import NinaVault


def _resp(content: str, calls: list | None = None) -> dict:
    return {
        "model": "m",
        "content": content,
        "reasoning_content": "",
        "tool_calls": calls or [],
        "usage": {"total_tokens": 10},
        "raw_message": {"role": "assistant", "content": content},
    }


GLOB_CALL = [{"id": "c1", "type": "function", "name": "fs_glob", "arguments": {"pattern": "*.py"},
              "function": {"name": "fs_glob", "arguments": "{}"}}]


class TestAnnouncesUnfinishedAction(unittest.TestCase):
    def test_detects_intent_without_action(self) -> None:
        for text in ["Let me read kernel.py to find the import.", "I need to verify the current state before making changes.",
                     "Now I'll add the tests:", "Next, I will patch tools.py."]:
            self.assertTrue(_announces_unfinished_action(text), text)

    def test_final_reports_are_not_flagged(self) -> None:
        for text in ["Done: added select_tool_declarations and 3 tests; pytest 18 passed.", "31", "There are 3 files. Nothing else to do.", ""]:
            self.assertFalse(_announces_unfinished_action(text), text)


class TestKernelContinues(unittest.TestCase):
    def test_turn_does_not_end_on_announced_next_step(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as vtmp:
            root = Path(tmp)
            (root / "a.py").write_text("x = 1\n", encoding="utf-8")
            cfg = NinaConfig(provider="nim", model="m", max_steps=6)
            kernel = NinaKernel(cfg, vault=NinaVault(Path(vtmp) / "v.db"), workdir=root, session_id="t_continue")
            seq = [_resp("", GLOB_CALL), _resp("Let me read a.py to check its content."), _resp("a.py defines x = 1.")]
            calls = []

            def fake(_cfg, _msgs, **kw):
                calls.append(1)
                return seq[len(calls) - 1]

            with patch("nina.legacy.kernel.chat_completion", side_effect=fake):
                res = kernel.run_turn("What does a.py define?")
            self.assertEqual(res.content, "a.py defines x = 1.")
            self.assertEqual(len(calls), 3)

    def test_nudge_is_bounded(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as vtmp:
            root = Path(tmp)
            cfg = NinaConfig(provider="nim", model="m", max_steps=10)
            kernel = NinaKernel(cfg, vault=NinaVault(Path(vtmp) / "v.db"), workdir=root, session_id="t_bound")
            n = []

            def fake(_cfg, _msgs, **kw):
                n.append(1)
                return _resp("", GLOB_CALL) if len(n) == 1 else _resp("Let me look again.")

            with patch("nina.legacy.kernel.chat_completion", side_effect=fake):
                kernel.run_turn("anything")
            self.assertLessEqual(len(n), 4)  # 1 tool step + at most 2 nudges + the final reply


if __name__ == "__main__":
    unittest.main()
