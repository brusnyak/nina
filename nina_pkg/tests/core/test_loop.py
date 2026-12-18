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

    def chat(self, messages, tools, on_text=None):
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
        t = e.run(llm, prompt="Find the release build code; if no relevant tool is visible, call tool_search first.")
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
        self.assertFalse(t2.verified)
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
        self.assertEqual([ev.kind for ev in e.events if ev.kind != "text_delta"], ["tool_start", "tool_end", "turn_end"])

    def test_tool_output_is_capped(self) -> None:
        e = Env([tool("fs_read", result={"ok": True, "content": "x" * 50000})])
        e.run(FakeLLM([call("fs_read"), say("ok")]))
        content = [m for m in e.session.messages() if m["role"] == "tool"][0]["content"]
        self.assertLess(len(content), 13000)


if __name__ == "__main__":
    unittest.main()
