from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from nina.agent.commands import COMMANDS, ReplState, handle, help_text  # noqa: E402


def mk(tmp: str) -> ReplState:
    return ReplState(home=Path(tmp), workdir=Path(tmp), model=None, session="main", tier=None,
                     system="SYSTEM PROMPT", trace=lambda: [], info=lambda: {"model": "m", "keys": 2, "key_names": ["NIM_1", "NIM_2"]},
                     default_model="d/default")


class TestCommands(unittest.TestCase):
    def test_not_a_command_returns_none(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            self.assertIsNone(handle("hello there", mk(d)))
            self.assertIsNone(handle("/ not", mk(d)))

    def test_unknown_command_is_answered_locally(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            r = handle("/nope", mk(d))
            self.assertIn("unknown", r.out)
            self.assertIn("/help", r.out)

    def test_help_lists_every_command(self) -> None:
        for c in COMMANDS:
            self.assertIn("/" + c, help_text())

    def test_model_show_set_auto(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            st = mk(d)
            self.assertIn("d/default", handle("/model", st).out)
            handle("/model nvidia/x-120b", st)
            self.assertEqual(st.model, "nvidia/x-120b")
            handle("/model auto", st)
            self.assertEqual(st.model, "auto")

    def test_tier_validates(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            st = mk(d)
            handle("/tier weak", st)
            self.assertEqual(st.tier, "weak")
            self.assertIn("weak", handle("/tier bogus", st).out)
            self.assertEqual(st.tier, "weak")
            handle("/tier auto", st)
            self.assertIsNone(st.tier)

    def test_session_switch_sanitised_and_listed(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            st = mk(d)
            (Path(d) / "sessions").mkdir()
            (Path(d) / "sessions" / "old.jsonl").write_text('{"a":1}\n{"a":2}\n')
            handle("/session work-1", st)
            self.assertEqual(st.session, "work-1")
            self.assertIn("invalid", handle("/session ../../etc", st).out)
            self.assertEqual(st.session, "work-1")
            out = handle("/sessions", st).out
            self.assertIn("old", out)

    def test_new_and_clear_start_fresh_without_deleting(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            st = mk(d)
            (Path(d) / "sessions").mkdir()
            f = Path(d) / "sessions" / "main.jsonl"
            f.write_text('{"a":1}\n')
            handle("/clear", st)
            self.assertNotEqual(st.session, "main")
            self.assertTrue(f.exists())
            handle("/new mine", st)
            self.assertEqual(st.session, "mine")

    def test_prompt_status_exit(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            st = mk(d)
            self.assertIn("SYSTEM PROMPT", handle("/prompt", st).out)
            s = handle("/status", st).out
            self.assertIn("NIM_1", s)
            self.assertTrue(handle("/exit", st).exit)
            self.assertTrue(handle("/quit", st).exit)


if __name__ == "__main__":
    unittest.main()


class TestTierPrior(unittest.TestCase):
    def _home(self, d: str, runs: int, ok: int, model: str) -> Path:
        import json
        from nina.core import models as m
        cat = m._empty_catalog()
        cat["models"][model] = {"id": model, "stats": {"explain": {"runs": runs, "ok": ok}}, "tools": True}
        (Path(d) / "models.json").write_text(json.dumps(cat))
        return Path(d)

    def test_few_easy_runs_cannot_upgrade_past_size_prior(self) -> None:
        from nina.core.profile import profile_for
        mid = "nvidia/nemotron-3.5-lightning-30b-a3b"
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(profile_for(mid, self._home(d, 14, 12, mid)).tier, "weak")

    def test_many_runs_can_upgrade_and_failures_always_downgrade(self) -> None:
        from nina.core.profile import profile_for
        mid = "nvidia/nemotron-3.5-lightning-30b-a3b"
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(profile_for(mid, self._home(d, 40, 36, mid)).tier, "mid")
        big = "nvidia/nemotron-3.5-super-vl-120b-a12b"
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(profile_for(big, self._home(d, 10, 3, big)).tier, "weak")


class TestSessionRepair(unittest.TestCase):
    def test_interrupted_tool_calls_get_stub_results(self) -> None:
        from nina.core.session import Session
        with tempfile.TemporaryDirectory() as d:
            s = Session(Path(d) / "s.jsonl")
            s.append({"role": "user", "content": "go"})
            s.append({"role": "assistant", "content": None, "tool_calls": [
                {"id": "a", "type": "function", "function": {"name": "fs_read", "arguments": "{}"}},
                {"id": "b", "type": "function", "function": {"name": "fs_grep", "arguments": "{}"}}]})
            s.append({"role": "tool", "tool_call_id": "a", "content": "ok"})
            self.assertEqual(s.repair_interrupted(), 1)
            ids = [m["tool_call_id"] for m in s.messages() if m["role"] == "tool"]
            self.assertEqual(sorted(ids), ["a", "b"])
            self.assertEqual(s.repair_interrupted(), 0)  # idempotent
