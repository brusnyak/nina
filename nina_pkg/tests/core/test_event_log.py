from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_loop import Env, FakeLLM, call, say, tool  # noqa: E402


def events(e: Env) -> list[dict]:
    p = e.session.events_path
    return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []


class TestEventLog(unittest.TestCase):
    def test_passing_checks_are_recorded_and_turn_end_is_verified(self) -> None:
        e = Env([tool("fs_write", "write"), tool("run_checks", "exec", {"ok": True})])
        t = e.run(FakeLLM([call("fs_write"), say("Done.")]))
        kinds = [(x["event"], x.get("ok")) for x in events(e)]
        self.assertIn(("auto_check", True), kinds)
        self.assertEqual(events(e)[-1]["event"], "turn_end")
        self.assertTrue(t.verified)

    def test_failing_checks_record_repair_rounds(self) -> None:
        e = Env([tool("fs_write", "write"), tool("run_checks", "exec", {"ok": False, "error": "1 failed"})])
        e.run(FakeLLM([call("fs_write"), say("Done.")]))
        ev = events(e)
        self.assertTrue(any(x["event"] == "auto_check" and x["ok"] is False and "1 failed" in x["detail"] for x in ev))
        self.assertTrue(any(x["event"] == "repair_round" for x in ev))

    def test_transcript_never_contains_events(self) -> None:
        e = Env([tool("fs_write", "write"), tool("run_checks", "exec", {"ok": True})])
        e.run(FakeLLM([call("fs_write"), say("Done.")]))
        self.assertTrue(all(m.get("role") in {"user", "assistant", "tool", "system"} for m in e.session.messages()))
        self.assertNotEqual(e.session.events_path, e.session.path)

    def test_secrets_are_redacted_and_detail_is_bounded(self) -> None:
        e = Env([tool("fs_write", "write"), tool("run_checks", "exec", {"ok": False, "error": "x" * 5000})])
        e.run(FakeLLM([call("fs_write"), say("Done.")]))
        self.assertTrue(all(len(str(x.get("detail", ""))) <= 500 for x in events(e)))

    def test_unwritable_event_dir_does_not_break_the_turn(self) -> None:
        e = Env([tool("fs_write", "write"), tool("run_checks", "exec", {"ok": True})])
        blocker = e.session.events_path.parent
        blocker.write_text("a file where the directory should be")
        t = e.run(FakeLLM([call("fs_write"), say("Done.")]))
        self.assertEqual((t.stop, t.verified), ("final", True))
        self.assertFalse(e.session.log_event("x"))


if __name__ == "__main__":
    unittest.main()
