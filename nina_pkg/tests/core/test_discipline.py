from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_loop import Env, FakeLLM, call, say, tool  # noqa: E402

from nina.core.loop import parse_plan  # noqa: E402

LONG = "please look into how this project works and tell me what it can do for me today, in a short paragraph, with examples"
PLAN_ANSWER = "KIND: answer\nNEED: none\nDONE WHEN: one paragraph"
PLAN_RESEARCH = "KIND: research\nNEED: web\nDONE WHEN: sources cited"


class TestPlan(unittest.TestCase):
    def test_parse_plan(self) -> None:
        self.assertEqual(parse_plan(PLAN_RESEARCH)[0], "research")
        self.assertEqual(parse_plan("whatever")[0], "repo")

    def test_plan_is_emitted_and_pinned_for_the_turn(self) -> None:
        e = Env()
        llm = FakeLLM([say(PLAN_ANSWER), say("Final answer.")])
        t = e.run(llm, prompt=LONG)
        self.assertEqual(t.text, "Final answer.")
        self.assertTrue(any(ev.kind == "plan" for ev in e.events))
        self.assertIn("DONE WHEN: one paragraph", llm.seen_system[1])
        self.assertEqual(llm.seen_tools[0], [])  # the plan call has no tools

    def test_short_prompt_skips_plan(self) -> None:
        e = Env()
        llm = FakeLLM([say("31")])
        e.run(llm, prompt="how many py files?")
        self.assertEqual(llm.calls, 1)


class TestGuards(unittest.TestCase):
    def test_third_identical_call_is_refused(self) -> None:
        ran = []
        e = Env([tool("fs_read", fn=lambda c, a: ran.append(1) or {"ok": True})])
        llm = FakeLLM([call("fs_read", {"path": "a"}, "1"), call("fs_read", {"path": "a"}, "2"),
                       call("fs_read", {"path": "a"}, "3"), say("done: gave up reading")])
        e.run(llm)
        self.assertEqual(len(ran), 2)
        tool_msgs = [m["content"] for m in e.session.messages() if m["role"] == "tool"]
        self.assertIn("repeat", tool_msgs[2])

    def test_repeat_memory_resets_after_a_write(self) -> None:
        ran = []
        e = Env([tool("run_checks", fn=lambda c, a: ran.append(1) or {"ok": True}),
                 tool("fs_patch", risk="write")])
        llm = FakeLLM([call("run_checks", {}, "1"), call("fs_patch", {"path": "a"}, "2"), call("run_checks", {}, "3"),
                       call("fs_patch", {"path": "b"}, "4"), call("run_checks", {}, "5"), say("done: passed")])
        e.run(llm)
        self.assertEqual(len(ran), 3)

    def test_three_failures_inject_change_approach(self) -> None:
        e = Env([tool("fs_read", fn=lambda c, a: {"ok": False, "error": "nope"})])
        llm = FakeLLM([call("fs_read", {"path": "a"}, "1"), call("fs_read", {"path": "b"}, "2"),
                       call("fs_read", {"path": "c"}, "3"), say("done: reporting")])
        e.run(llm)
        users = [m["content"] for m in e.session.messages() if m["role"] == "user"]
        self.assertTrue(any("[stall]" in u for u in users))

    def test_five_failures_stop_with_report(self) -> None:
        e = Env([tool("fs_read", fn=lambda c, a: {"ok": False, "error": "nope"})])
        replies = [call("fs_read", {"path": str(i)}, str(i)) for i in range(5)] + [say("Report: nothing readable.")]
        llm = FakeLLM(replies)
        t = e.run(llm)
        self.assertEqual(t.stop, "stalled")
        self.assertIn("Report", t.text)

    def test_checkpoint_at_half_budget(self) -> None:
        e = Env([tool("fs_glob")])
        replies = [call("fs_glob", {"pattern": str(i)}, str(i)) for i in range(6)] + [say("Report: x.")]
        llm = FakeLLM(replies)
        t = e.run(llm, max_steps=6)
        users = [m["content"] for m in e.session.messages() if m["role"] == "user"]
        self.assertEqual(sum("[checkpoint]" in u for u in users), 1)
        self.assertEqual(t.stop, "max_steps")
        self.assertIn("Report", t.text)

    def test_token_budget_stops_with_report(self) -> None:
        from nina.core.llm import Reply
        big = call("fs_glob", {"pattern": "a"}, "1")
        big.usage = {"total_tokens": 90_000}
        e = Env([tool("fs_glob")])
        llm = FakeLLM([big, say("Report: partial.")])
        t = e.run(llm, token_budget=50_000)
        self.assertEqual(t.stop, "budget")
        self.assertIn("Report", t.text)


if __name__ == "__main__":
    unittest.main()


class TestWrapUpFallback(unittest.TestCase):
    def test_blank_wrapup_gets_deterministic_report(self) -> None:
        from nina.core.llm import Reply
        big = call("fs_glob", {"pattern": "a"}, "1")
        big.usage = {"total_tokens": 90_000}
        e = Env([tool("fs_glob")])
        t = e.run(FakeLLM([big, Reply(text="", raw={"role": "assistant", "content": None})]), token_budget=50_000)
        self.assertEqual(t.stop, "budget")
        self.assertIn("fs_glob", t.text)


class TestReviewFixes(unittest.TestCase):
    def test_write_then_check_in_one_batch_is_not_blocked(self) -> None:
        from nina.core.llm import Reply, ToolCall
        ran = []
        e = Env([tool("run_checks", fn=lambda c, a: ran.append(1) or {"ok": True}), tool("fs_patch", risk="write")])
        batch = Reply(text="", tool_calls=[ToolCall("p", "fs_patch", {"path": "a"}), ToolCall("r", "run_checks", {})],
                      raw={"role": "assistant", "content": None, "tool_calls": [
                          {"id": "p", "type": "function", "function": {"name": "fs_patch", "arguments": '{"path":"a"}'}},
                          {"id": "r", "type": "function", "function": {"name": "run_checks", "arguments": "{}"}}]})
        llm = FakeLLM([call("run_checks", {}, "1"), call("run_checks", {}, "2"), batch, say("done: passed")])
        e.run(llm)
        self.assertEqual(len(ran), 3)

    def test_degenerate_repetition_is_trimmed(self) -> None:
        from nina.core.loop import trim_repeats
        out = trim_repeats("proposed_ids, " + "new_pro " * 40 + "end")
        self.assertIn("[repetition trimmed]", out)
        self.assertLess(len(out), 80)
        self.assertEqual(trim_repeats("a normal sentence with no loops at all, honestly."), "a normal sentence with no loops at all, honestly.")

    def test_stale_commentary_is_not_the_stop_report(self) -> None:
        from nina.core.llm import LLMError
        big = call("fs_glob", {"pattern": "a"}, "1")
        big.text, big.usage = "Let me read the file.", {"total_tokens": 90_000}
        e = Env([tool("fs_glob")])
        t = e.run(FakeLLM([big, LLMError("down")]), token_budget=50_000)
        self.assertEqual(t.stop, "budget")
        self.assertNotIn("Let me read", t.text)
        self.assertIn("Stopped", t.text)

    def test_reasoning_event_emitted(self) -> None:
        from nina.core.llm import Reply
        e = Env()
        e.run(FakeLLM([Reply(text="42", raw={"role": "assistant", "content": "42"}, reasoning="because math")]))
        self.assertTrue(any(ev.kind == "reasoning" and "because" in ev.data["text"] for ev in e.events))

    def test_tables_and_rules_are_not_trimmed(self) -> None:
        from nina.core.loop import trim_repeats
        table = "| a | b |\n| --- | --- | --- | --- | --- | --- | --- | --- |\n| 1 | 2 |"
        self.assertEqual(trim_repeats(table), table)
        self.assertEqual(trim_repeats("0 0 0 0 0 0 0 0 0 0 0 0 and more text here"), "0 0 0 0 0 0 0 0 0 0 0 0 and more text here")


class TestProfiles(unittest.TestCase):
    def test_size_tier(self) -> None:
        from nina.core.profile import size_tier
        self.assertEqual(size_tier("google/gemma-3-4b-it"), "weak")
        self.assertEqual(size_tier("nvidia/nemotron-3.5-lightning-30b-a3b"), "weak")  # 3B active
        self.assertEqual(size_tier("nvidia/nemotron-3.5-super-vl-120b-a12b"), "mid")
        self.assertEqual(size_tier("nvidia/nemotron-3-ultra-550b-a55b"), "strong")
        self.assertEqual(size_tier("meta/llama-70b-instruct"), "mid")
        self.assertEqual(size_tier("nvidia/nemotron-3.5-bolt-e4b"), "weak")
        self.assertIsNone(size_tier("moonshotai/kimi-k3.1-pro"))

    def test_measured_beats_size_and_needs_enough_runs(self) -> None:
        import tempfile
        from nina.core import models
        from nina.core.profile import profile_for
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            for i in range(10):
                models.record(home, "nvidia/nemotron-3.5-lightning-30b-a3b", "fix", ok=i < 5)
            self.assertEqual(profile_for("nvidia/nemotron-3.5-lightning-30b-a3b", home).tier, "weak")
            self.assertEqual(profile_for("nvidia/nemotron-3.5-lightning-30b-a3b", home, override="strong").tier, "strong")
            self.assertEqual(profile_for("never/seen-70b", home).tier, "mid")

    def test_weak_profile_blocks_second_identical_call_and_strong_allows_more(self) -> None:
        from nina.core.profile import TIERS
        for tier, expect_ran in (("weak", 1), ("strong", 3)):
            ran = []
            e = Env([tool("fs_read", fn=lambda c, a, r=ran: r.append(1) or {"ok": True})])
            llm = FakeLLM([call("fs_read", {"path": "a"}, str(i)) for i in range(5)] + [say("done: x")])
            e.run(llm, profile=TIERS[tier])
            self.assertEqual(len(ran), expect_ran, tier)


class TestAlternation(unittest.TestCase):
    def test_is_alternating(self) -> None:
        from nina.core.loop import is_alternating
        self.assertTrue(is_alternating(list("ABABAB")))
        self.assertFalse(is_alternating(list("AAAAAA")))
        self.assertFalse(is_alternating(list("ABABAC")))

    def test_ping_pong_is_warned_then_stopped(self) -> None:
        from nina.core.profile import TIERS
        e = Env([tool("fs_read"), tool("fs_grep")])
        replies = []
        for i in range(14):
            replies.append(call("fs_read" if i % 2 == 0 else "fs_grep", {"path": "a"}, str(i)))
        replies.append(say("Report: stuck."))
        t = e.run(FakeLLM(replies), profile=TIERS["strong"])  # strong: repeat guard would not catch it
        self.assertEqual(t.stop, "stalled")
        users = [m["content"] for m in e.session.messages() if m["role"] == "user"]
        self.assertTrue(any("alternating" in u for u in users))


class TestReview3(unittest.TestCase):
    def test_progress_by_writes_resets_alternation(self) -> None:
        from nina.core.profile import TIERS
        e = Env([tool("fs_read"), tool("fs_grep"), tool("fs_patch", risk="write")])
        replies = []
        for i in range(8):
            replies.append(call("fs_read" if i % 2 == 0 else "fs_grep", {"path": "a"}, f"a{i}"))
            if i % 4 == 3:
                replies.append(call("fs_patch", {"path": str(i)}, f"p{i}"))
        replies.append(say("done: ok"))
        t = e.run(FakeLLM(replies), profile=TIERS["strong"], max_steps=30)
        self.assertNotEqual(t.stop, "stalled")

    def test_tiny_step_budget_still_checkpoints_or_skips_cleanly(self) -> None:
        e = Env([tool("fs_glob")])
        replies = [call("fs_glob", {"pattern": str(i)}, str(i)) for i in range(3)] + [say("Report: x.")]
        t = e.run(FakeLLM(replies), max_steps=3)
        self.assertEqual(t.stop, "max_steps")


class TestForcedSearch(unittest.TestCase):
    def test_first_call_is_forced_to_tool_search_when_prompt_names_it(self) -> None:
        e = Env([tool("tool_search", fn=lambda c, a: {"ok": True, "tools": []})])
        llm = FakeLLM([call("tool_search", {"query": "x"}, "1"), say("done: nothing")])
        e.run(llm, prompt="Find the build code; if no tool is visible call tool_search first.", plan=False)
        self.assertEqual(llm.choices[0]["function"]["name"], "tool_search")
        self.assertIsNone(llm.choices[1])

    def test_no_force_for_ordinary_prompts(self) -> None:
        e = Env([tool("tool_search", fn=lambda c, a: {"ok": True})])
        llm = FakeLLM([say("31")])
        e.run(llm, prompt="how many py files?")
        self.assertIsNone(llm.choices[0])


class TestNoProgressProfiles(unittest.TestCase):
    def test_no_progress_thresholds(self):
        from nina.core.profile import Profile, TIERS
        self.assertEqual(Profile().no_progress_limit, 8)
        self.assertEqual([TIERS[t].no_progress_limit for t in ("weak", "mid", "strong")], [6, 8, 12])
