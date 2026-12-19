from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from nina.core.llm import LLMError, Reply, ToolCall
from nina.core.loop import run_turn
from nina.core.registry import Registry
from nina.core.session import Session
from nina.core.types import Event, Tool, ToolCtx

SCHEMA = {"type": "object", "properties": {}}


class FakeLLM:
    def __init__(self, replies):
        self.replies, self.calls, self.seen_tools, self.seen_system = list(replies), 0, [], []

    def chat(self, messages, tools, on_text=None, tool_choice=None):
        self.choices = getattr(self, 'choices', []) + [tool_choice]
        self.seen_messages = getattr(self, "seen_messages", []) + [[dict(m) for m in messages]]
        self.seen_tools.append([d["function"]["name"] for d in (tools or [])])
        self.seen_system.append(messages[0]["content"])
        r = self.replies[min(self.calls, len(self.replies) - 1)]
        self.calls += 1
        if isinstance(r, Exception):
            raise r
        if on_text and r.text:
            on_text(r.text)
        return r


def say(text):
    return Reply(text=text, raw={"role": "assistant", "content": text})


def call(name, args=None, cid="c1", err=None):
    tc = ToolCall(cid, name, args or {}, err)
    return Reply(text="", tool_calls=[tc], raw={"role": "assistant", "content": None, "tool_calls": [
        {"id": cid, "type": "function", "function": {"name": name, "arguments": json.dumps(args or {})}}]})


class Env:
    def __init__(self, tools=()):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.events: list[Event] = []
        self.reg = Registry()
        for t in tools:
            self.reg.register(t)
        self.session = Session(self.root / "s.jsonl")
        self.ctx = ToolCtx(workdir=self.root, loaded=set(), emit=self.events.append)

    def run(self, llm, prompt="go", **kw):
        return run_turn(prompt, llm=llm, registry=self.reg, session=self.session, ctx=self.ctx, system="SYS", **kw)


def tool(name, risk="read", result=None, fn=None):
    return Tool(name, f"{name} tool", SCHEMA, fn or (lambda c, a: result or {"ok": True}), risk=risk)


class TestVerifyAndRepair(unittest.TestCase):
    def test_final_answer_with_failing_checks_is_sent_back_to_repair(self) -> None:
        results = [{"ok": False, "error": "1 failed: NameError hashlib"}, {"ok": True}]
        e = Env([tool("fs_write", "write"), tool("run_checks", "exec", fn=lambda c, a: results.pop(0))])
        llm = FakeLLM([call("fs_write"), say("Done."), call("fs_write", cid="c2"), say("Fixed it.")])
        t = e.run(llm)
        self.assertEqual((t.stop, t.verified), ("final", True))
        self.assertTrue(any("NameError hashlib" in str(m.get("content")) for m in llm.seen_messages[2]))

    def test_repair_rounds_are_bounded(self) -> None:
        e = Env([tool("fs_write", "write"), tool("run_checks", "exec", {"ok": False, "error": "1 failed"})])
        t = e.run(FakeLLM([call("fs_write"), say("Done.")]))
        self.assertEqual((t.stop, t.verified), ("final", False))
        self.assertLessEqual(t.steps, 6)

    def test_edit_without_any_check_is_verified_automatically(self) -> None:
        e = Env([tool("fs_write", "write"), tool("run_checks", "exec", {"ok": True})])
        t = e.run(FakeLLM([call("fs_write"), say("Done.")]))
        self.assertEqual((t.stop, t.verified), ("final", True))


class TestRepeatBlockIsNotAFailure(unittest.TestCase):
    def test_blocked_repeats_do_not_trip_the_failure_stall(self) -> None:
        reads = [call("fs_read", {"path": "a"}, cid=f"c{i}") for i in range(6)]
        e = Env([tool("fs_read", "read", {"ok": True, "content": "x"})])
        t = e.run(FakeLLM(reads + [say("done")]))
        self.assertNotIn("in a row failed", t.text)
        self.assertNotEqual(t.stop, "stalled") if "failed" in t.text else None


class TestLoop(unittest.TestCase):
    def test_plain_answer_one_step(self) -> None:
        e = Env()
        t = e.run(FakeLLM([say("31")]))
        self.assertEqual((t.text, t.steps, t.stop), ("31", 1, "final"))

    def test_tool_then_answer(self) -> None:
        e = Env([tool("fs_glob", result={"ok": True, "files": ["a.py"]})])
        t = e.run(FakeLLM([call("fs_glob"), say("1 file")]))
        self.assertEqual((t.text, t.steps), ("1 file", 2))
        roles = [m["role"] for m in e.session.messages()]
        self.assertEqual(roles, ["user", "assistant", "tool", "assistant"])

    def test_malformed_args_returns_error_result_and_continues(self) -> None:
        e = Env([tool("fs_read")])
        t = e.run(FakeLLM([call("fs_read", err="invalid arguments JSON: x"), say("recovered")]))
        self.assertEqual(t.text, "recovered")
        tool_msg = [m for m in e.session.messages() if m["role"] == "tool"][0]
        self.assertIn("invalid arguments", tool_msg["content"])

    def test_tool_batch_after_token_cap_is_not_executed(self) -> None:
        ran = []
        e = Env([tool("fs_write", risk="write", fn=lambda c, a: ran.append(1) or {"ok": True})])
        over = call("fs_write", {"path": "x", "content": "y"})
        over.usage = {"total_tokens": 999_999}
        t = e.run(FakeLLM([over, say("stopped")]), token_budget=1000)
        self.assertEqual(ran, [])
        self.assertEqual(t.stop, "budget")

    def test_unknown_tool_error_mentions_tool_search(self) -> None:
        e = Env()
        e.run(FakeLLM([call("vault_query"), say("ok")]))
        tool_msg = [m for m in e.session.messages() if m["role"] == "tool"][0]
        self.assertIn("tool_search", tool_msg["content"])

    def test_announced_action_is_nudged_twice_then_accepted(self) -> None:
        e = Env()
        llm = FakeLLM([say("Let me read the file."), say("Next, I will patch it."), say("Now I'll check the tests:")])
        t = e.run(llm)
        self.assertEqual(llm.calls, 3)
        self.assertEqual(t.stop, "final")

    def test_final_report_is_not_nudged(self) -> None:
        e = Env()
        llm = FakeLLM([say("Done: added 3 tests, pytest passed.")])
        e.run(llm)
        self.assertEqual(llm.calls, 1)

    def test_prompt_mentioning_tool_search_is_nudged_once_when_unused(self) -> None:
        e = Env([tool("tool_search", fn=lambda c, a: {"ok": True, "tools": []})])
        llm = FakeLLM([say("Nothing in the repo."), say("Still nothing.")])
        t = e.run(llm, prompt="Find the release build code; if no relevant tool is visible, call tool_search first.", plan=False)
        self.assertEqual(llm.calls, 2)
        self.assertEqual(t.stop, "final")
        self.assertIn("tool_search", [m for m in e.session.messages() if m["role"] == "user"][-1]["content"])
        # prompt without tool_search gets no search nudge and works with no tool_search tool registered
        e2 = Env()
        llm2 = FakeLLM([say("Done.")])
        e2.run(llm2)
        self.assertEqual(llm2.calls, 1)

    def test_max_steps_stops(self) -> None:
        e = Env([tool("fs_glob")])
        t = e.run(FakeLLM([call("fs_glob")]), max_steps=3)
        self.assertEqual((t.stop, t.steps), ("max_steps", 3))

    def test_steps_left_is_visible_to_model(self) -> None:
        e = Env([tool("fs_glob")])
        llm = FakeLLM([call("fs_glob"), say("done")])
        e.run(llm, max_steps=5)
        self.assertIn("steps_left=5", llm.seen_system[0])
        self.assertIn("steps_left=4", llm.seen_system[1])

    def test_tool_search_makes_tool_callable_next_step(self) -> None:
        def search(ctx, args):
            ctx.loaded.add("vault_query")
            return {"ok": True, "found": ["vault_query"]}

        e = Env([tool("tool_search", fn=search), tool("vault_query")])
        llm = FakeLLM([call("tool_search"), say("done")])
        e.run(llm)
        self.assertNotIn("vault_query", llm.seen_tools[0])
        self.assertIn("vault_query", llm.seen_tools[1])

    def test_verified_requires_check_after_last_edit(self) -> None:
        wr, chk = tool("fs_write", "write"), tool("run_checks", "exec", {"ok": True})
        e = Env([wr, chk])
        t = e.run(FakeLLM([call("fs_write"), call("run_checks", cid="c2"), say("Done: fixed, tests passed.")]))
        self.assertTrue(t.verified)
        e2 = Env([wr, chk])
        t2 = e2.run(FakeLLM([call("run_checks"), call("fs_write", cid="c2"), say("Done: fixed.")]))
        self.assertTrue(t2.verified)  # the harness now runs the final check itself
        e3 = Env([chk])
        self.assertIsNone(e3.run(FakeLLM([say("31")])).verified)

    def test_failing_check_means_not_verified(self) -> None:
        e = Env([tool("fs_write", "write"), tool("run_checks", "exec", {"ok": False, "error": "1 failed"})])
        t = e.run(FakeLLM([call("fs_write"), call("run_checks", cid="c2"), say("Done: wrote it.")]))
        self.assertFalse(t.verified)

    def test_tool_exception_becomes_error_result(self) -> None:
        def boom(c, a):
            raise RuntimeError("kaput")

        e = Env([tool("fs_read", fn=boom)])
        t = e.run(FakeLLM([call("fs_read"), say("ok")]))
        self.assertEqual(t.text, "ok")
        self.assertIn("kaput", [m for m in e.session.messages() if m["role"] == "tool"][0]["content"])

    def test_before_tool_denial_is_an_error_result(self) -> None:
        ran = []
        e = Env([tool("run_command", "exec", fn=lambda c, a: ran.append(1) or {"ok": True})])
        t = e.run(FakeLLM([call("run_command", {"cmd": "rm -rf /"}), say("ok")]), before_tool=lambda n, a: (False, "blocked: rm -rf"))
        self.assertEqual(ran, [])
        self.assertIn("blocked: rm -rf", [m for m in e.session.messages() if m["role"] == "tool"][0]["content"])

    def test_model_error_stops_with_error_not_exception(self) -> None:
        e = Env()
        t = e.run(FakeLLM([LLMError("HTTP 503")]))
        self.assertEqual(t.stop, "error")
        self.assertIn("503", t.text)

    def test_events_emitted_in_order(self) -> None:
        e = Env([tool("fs_glob")])
        e.run(FakeLLM([call("fs_glob"), say("x")]))
        self.assertEqual([ev.kind for ev in e.events if ev.kind != "text_delta"], ["planner_decision", "tool_start", "tool_end", "turn_end"])

    def test_tool_output_is_capped(self) -> None:
        e = Env([tool("fs_read", result={"ok": True, "content": "x" * 50000})])
        e.run(FakeLLM([call("fs_read"), say("ok")]))
        content = [m for m in e.session.messages() if m["role"] == "tool"][0]["content"]
        self.assertLess(len(content), 13000)


if __name__ == "__main__":
    unittest.main()


class TestNoProgress(unittest.TestCase):
    """Different queries over the same files must not evade the progress guard."""

    def reads(self, n, *, path="a.py", start=0):
        return [call("fs_read", {"path": path, "start_line": i + 1}, f"r{i}") for i in range(start, start + n)]

    def warnings(self, e):
        return [m["content"] for m in e.session.messages()
                if m["role"] == "user" and "[no progress]" in m["content"]]

    def test_warns_once_then_stops_after_three_more_read_only_steps(self):
        from nina.core.profile import Profile
        e = Env([tool("fs_read")])
        llm = FakeLLM(self.reads(20) + [say("Report: blocked.")])
        t = e.run(llm, profile=Profile(), plan=False)
        # First touch is progress; eight stale steps warn, three more stop.
        self.assertEqual((t.stop, t.steps), ("stalled", 12))
        self.assertEqual(len(self.warnings(e)), 1)
        self.assertIn("edit", self.warnings(e)[0])
        self.assertIn("blocking", self.warnings(e)[0])

    def test_new_path_and_successful_edit_reset_the_streak(self):
        e = Env([tool("fs_read"), tool("fs_patch", risk="write")])
        replies = self.reads(8) + self.reads(8, path="b.py", start=20)
        replies += [call("fs_patch", {"path": "a.py"}, "patch")]
        replies += self.reads(7, start=40) + [say("Done: patched.")]
        t = e.run(FakeLLM(replies), plan=False)
        self.assertEqual(t.stop, "final")
        self.assertEqual(self.warnings(e), [])

    def test_web_steps_are_guarded_even_with_different_queries(self):
        e = Env([tool("web_search")])
        replies = [call("web_search", {"query": f"version command {i}"}, str(i)) for i in range(20)]
        t = e.run(FakeLLM(replies), plan=False)
        self.assertEqual((t.stop, t.steps), ("stalled", 11))
        self.assertEqual(len(self.warnings(e)), 1)

    def test_parallel_reads_count_as_one_step_and_glob_paths_are_progress(self):
        e = Env([tool("fs_glob", fn=lambda c, a: {"ok": True, "files": [a["pattern"]]}), tool("fs_read")])
        batch = call("fs_read", {"path": "a.py"}, "a")
        other = call("fs_read", {"path": "b.py"}, "b")
        batch.tool_calls += other.tool_calls
        batch.raw["tool_calls"] += other.raw["tool_calls"]
        replies = [batch] + [call("fs_glob", {"pattern": f"new{i}.py"}, str(i)) for i in range(15)]
        replies += [say("Done: mapped.")]
        self.assertEqual(e.run(FakeLLM(replies), plan=False).stop, "final")
        self.assertEqual(self.warnings(e), [])

    def test_warning_allows_immediate_edit_or_blocker_report(self):
        for finish in ([say("Blocked: need the command location.")],
                       [call("fs_patch", {"path": "a.py"}, "patch"), say("Done: patched.")]):
            e = Env([tool("fs_read"), tool("fs_patch", risk="write")])
            t = e.run(FakeLLM(self.reads(9) + finish), plan=False)
            self.assertEqual(t.stop, "final")
            self.assertEqual(len(self.warnings(e)), 1)

    def test_grep_new_matches_count_as_progress(self):
        e = Env([tool("fs_grep", fn=lambda c, a: {"ok": True, "matches": [{"file": a["pattern"], "line": 1}]})])
        replies = [call("fs_grep", {"pattern": f"file{i}.py"}, str(i)) for i in range(15)] + [say("Done: found.")]
        self.assertEqual(e.run(FakeLLM(replies), plan=False).stop, "final")
        self.assertEqual(self.warnings(e), [])

    def test_each_profile_uses_its_threshold(self):
        from nina.core.profile import TIERS
        for tier, stop_step in (("weak", 10), ("mid", 12), ("strong", 16)):
            with self.subTest(tier=tier):
                e = Env([tool("fs_read")])
                t = e.run(FakeLLM(self.reads(25)), plan=False, profile=TIERS[tier])
                self.assertEqual((t.stop, t.steps), ("stalled", stop_step))
                self.assertEqual(len(self.warnings(e)), 1)

    def test_failed_reads_do_not_count_as_new_paths(self):
        from nina.core.profile import Profile
        e = Env([tool("fs_read", result={"ok": False, "error": "missing"})])
        replies = [call("fs_read", {"path": f"missing{i}.py"}, str(i)) for i in range(20)]
        t = e.run(FakeLLM(replies), plan=False, profile=Profile(stall_warn=50, stall_stop=100))
        self.assertEqual((t.stop, t.steps), ("stalled", 11))
        self.assertEqual(len(self.warnings(e)), 1)

    def test_parallel_repeated_paths_count_steps_not_calls(self):
        e = Env([tool("fs_read")])
        replies = []
        for i in range(15):
            batch = call("fs_read", {"path": "a.py", "start_line": i + 1}, f"a{i}")
            other = call("fs_read", {"path": "b.py", "start_line": i + 1}, f"b{i}")
            batch.tool_calls += other.tool_calls
            batch.raw["tool_calls"] += other.raw["tool_calls"]
            replies.append(batch)
        t = e.run(FakeLLM(replies), plan=False)
        self.assertEqual((t.stop, t.steps), ("stalled", 12))

    def test_path_aliases_do_not_fake_progress(self):
        e = Env([tool("fs_read")])
        replies = [call("fs_read", {"path": "./" * i + "a.py"}, str(i)) for i in range(20)]
        t = e.run(FakeLLM(replies), plan=False)
        self.assertEqual((t.stop, t.steps), ("stalled", 12))

    def test_progress_after_warning_does_not_inject_a_second_warning(self):
        e = Env([tool("fs_read")])
        replies = self.reads(9) + self.reads(15, path="b.py", start=20)
        t = e.run(FakeLLM(replies), plan=False)
        self.assertEqual(t.stop, "stalled")
        self.assertEqual(len(self.warnings(e)), 1)


class TestCheapWrapUp(unittest.TestCase):
    def test_wrapup_uses_short_instruction_and_six_thousand_char_compaction(self):
        from unittest.mock import patch
        from nina.core.context import compact
        e = Env([tool("fs_glob")])
        llm = FakeLLM([call("fs_glob", {"pattern": str(i)}, str(i)) for i in range(3)] + [say("Report: partial.")])
        with patch("nina.core.loop.compact", wraps=compact) as compactor:
            run_turn("go", llm=llm, registry=e.reg, session=e.session, ctx=e.ctx,
                     system="Long project instructions. " * 1000, plan=False, max_steps=3)
        self.assertEqual(compactor.call_args.args[1], 6000)
        self.assertLess(len(llm.seen_system[-1]), 400)
        self.assertEqual(llm.seen_tools[-1], [])


class TestMidTurnSteering(unittest.TestCase):
    def test_second_model_call_sees_owner_steering_and_turn_completes(self):
        e = Env([tool("fs_read")])
        llm = FakeLLM([call("fs_read", {"path": "a.py"}), say("Done: followed correction.")])
        polls = []

        def steer():
            polls.append(1)
            return ["Use b.py instead."] if len(polls) == 2 else []

        turn = e.run(llm, plan=False, steer=steer)
        message = {"role": "user", "content": "[owner, mid-turn] Use b.py instead."}
        self.assertNotIn(message, llm.seen_messages[0])
        self.assertIn(message, llm.seen_messages[1])
        self.assertEqual(turn.stop, "final")
        self.assertEqual(len(polls), 2)
        self.assertEqual(e.session.messages().count(message), 1)
        events = [ev for ev in e.events if ev.kind == "steer"]
        self.assertEqual([ev.data["text"] for ev in events], ["Use b.py instead."])

    def test_multiple_lines_keep_order_and_are_not_replayed(self):
        e = Env([tool("fs_read")])
        llm = FakeLLM([call("fs_read"), say("Done.")])
        pending = [["First correction", "Second correction"], []]
        e.run(llm, plan=False, steer=lambda: pending.pop(0))
        expected = ["[owner, mid-turn] First correction", "[owner, mid-turn] Second correction"]
        self.assertEqual([m["content"] for m in llm.seen_messages[0] if m["content"] in expected], expected)
        self.assertEqual([m["content"] for m in e.session.messages() if m["content"] in expected], expected)

    def test_planning_and_wrapup_also_poll_steering(self):
        e = Env()
        llm = FakeLLM([say("KIND: repo\nNEED: edit\nDONE WHEN: checked"), say("Report: stopped.")])
        pending = [["Plan this first."], ["Keep the report brief."]]
        turn = e.run(llm, prompt="Investigate architecture then migrate the system", max_steps=0, steer=lambda: pending.pop(0))
        self.assertEqual(turn.stop, "max_steps")
        self.assertIn("[owner, mid-turn] Plan this first.", [m["content"] for m in llm.seen_messages[0]])
        self.assertIn("[owner, mid-turn] Keep the report brief.", [m["content"] for m in llm.seen_messages[1]])

    def test_tool_choice_retry_polls_again_before_the_retry(self):
        e = Env([tool("tool_search")])
        llm = FakeLLM([LLMError("tool_choice unsupported"), call("tool_search"), say("Done: nothing found.")])
        pending = [[], ["Search for commands only."], []]
        e.run(llm, prompt="tool_search", plan=False, steer=lambda: pending.pop(0))
        self.assertIn("[owner, mid-turn] Search for commands only.", [m["content"] for m in llm.seen_messages[1]])

class TestAdaptiveRoadmap(unittest.TestCase):
    def test_bounded_long_prompt_skips_planner(self):
        e = Env()
        llm = FakeLLM([say('Done.')])
        e.run(llm, prompt='Fix src/widget.py ' + 'preserve behavior and validate carefully ' * 10)
        self.assertEqual(llm.calls, 1)

    def test_short_multiphase_prompt_plans(self):
        e = Env()
        llm = FakeLLM([say('KIND: repo\nNEED: investigate\nDONE WHEN: checked'), say('Done.')])
        e.run(llm, prompt='Investigate architecture then redesign and migrate the system')
        self.assertEqual(llm.calls, 2)

    def test_existing_test_edit_is_untrusted(self):
        e = Env([tool('fs_write', 'write', fn=lambda c,a: (c.workdir / a['path']).write_text('changed') and {'ok': True}), tool('run_checks', 'exec')])
        (e.root / 'test_x.py').write_text('assert False')
        t = e.run(FakeLLM([call('fs_write', {'path': 'test_x.py'}), call('run_checks'), say('Done.')]))
        self.assertIsNone(t.verified)

    def test_same_bytes_writes_stall(self):
        e = Env([tool('fs_write', 'write')])
        (e.root / 'x.py').write_text('same')
        replies = [call('fs_write', {'path': 'x.py', 'content': 'same', 'nonce': i}) for i in range(20)]
        t = e.run(FakeLLM(replies), plan=False)
        self.assertEqual(t.stop, 'stalled')

    def test_productive_steps_extend_and_verify(self):
        def write(c, a):
            (c.workdir / 'x.py').write_text(a['content'])
            return {'ok': True}
        e = Env([tool('fs_write', 'write', fn=write), tool('run_checks', 'exec')])
        replies = [call('fs_write', {'path': 'x.py', 'content': str(i)}) for i in range(4)]
        replies += [call('run_checks'), say('Done.')]
        t = e.run(FakeLLM(replies), max_steps=3, plan=False)
        self.assertTrue(t.verified)
        self.assertTrue(any(ev.kind == 'budget_extension' for ev in e.events))

    def test_strong_tier_skips_ambiguous_planner(self):
        from nina.core.profile import TIERS
        e = Env()
        llm = FakeLLM([say('Done.')])
        e.run(llm, prompt='Investigate architecture then redesign and migrate the system', profile=TIERS['strong'])
        self.assertEqual(llm.calls, 1)

    def test_explicit_test_request_can_verify(self):
        e = Env([tool('fs_write', 'write', fn=lambda c,a: (c.workdir / a['path']).write_text('changed') and {'ok': True}), tool('run_checks', 'exec')])
        (e.root / 'test_x.py').write_text('pass')
        t = e.run(FakeLLM([call('fs_write', {'path': 'test_x.py'}), call('run_checks'), say('Done.')]), prompt='Update test_x.py')
        self.assertIsNotNone(t.verified)

    def test_noop_patch_does_not_clear_repeat_memory(self):
        e = Env([tool('fs_patch', 'write')])
        e.run(FakeLLM([call('fs_patch', {'path': 'x', 'old': 'same', 'new': 'same'})] * 4 + [say('Done.')]))
        results = [json.loads(m['content']) for m in e.session.messages() if m['role'] == 'tool']
        self.assertFalse(results[2]['ok'])

    def test_budget_stop_reserves_final_check(self):
        def write(c, a):
            (c.workdir / 'x.py').write_text('changed')
            return {'ok': True}
        checks = []
        e = Env([tool('fs_write', 'write', fn=write), tool('run_checks', 'exec', fn=lambda c,a: checks.append(1) or {'ok': False})])
        t = e.run(FakeLLM([call('fs_write', {'path': 'x.py'}), say('Report: partial.')]), max_steps=1, plan=False)
        self.assertEqual(checks, [1])
        self.assertFalse(t.verified)

    def test_repeated_commands_do_not_extend(self):
        e = Env([tool('run_command', 'exec')])
        t = e.run(FakeLLM([call('run_command', {'command': 'same'})]), max_steps=3, plan=False)
        self.assertEqual(t.steps, 3)
        self.assertFalse(any(ev.kind == 'budget_extension' for ev in e.events))

    def test_productive_token_budget_extends_but_hard_stop_remains(self):
        def write(c, a):
            (c.workdir / 'x.py').write_text(a['content'])
            return {'ok': True}
        e = Env([tool('fs_write', 'write', fn=write), tool('run_checks', 'exec')])
        replies = []
        for i in range(10):
            r = call('fs_write', {'path': 'x.py', 'content': str(i)})
            r.usage = {'total_tokens': 40}
            replies.append(r)
        t = e.run(FakeLLM(replies), token_budget=100, plan=False)
        self.assertEqual(t.stop, 'budget')
        self.assertLessEqual(len(t.edited), 1)
        self.assertTrue(any(ev.kind == 'budget_extension' for ev in e.events))
        self.assertTrue(t.verified)
