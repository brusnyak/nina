"""Tests for nina.core.compaction."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from nina.core.compaction import apply_compaction, build_summary_prompt


class TestBuildSummaryPrompt(unittest.TestCase):
    def test_contains_all_sections(self):
        prompt = build_summary_prompt([])
        for section in [
            "Objective",
            "Requirements",
            "Decisions",
            "Work State (Completed/Active/Blocked)",
            "Next Move",
            "Relevant Files (max 15)",
            "Important Context",
        ]:
            self.assertIn(section, prompt)

    def test_rules_present(self):
        prompt = build_summary_prompt([])
        self.assertIn("terse single-line bullets", prompt)
        self.assertIn("Preserve exact file paths", prompt)
        self.assertIn("Carry unanswered user requests forward verbatim", prompt)
        self.assertIn("Do not continue the task", prompt)
        self.assertIn("Do not use tools", prompt)
        self.assertIn("Output only the summary", prompt)

    def test_returns_string(self):
        self.assertIsInstance(build_summary_prompt([{"role": "user", "content": "hi"}]), str)


class TestApplyCompaction(unittest.TestCase):
    def _msg(self, role, content="c", tool_calls=None, tool_call_id=None):
        m = {"role": role, "content": content}
        if tool_calls is not None:
            m["tool_calls"] = tool_calls
        if tool_call_id is not None:
            m["tool_call_id"] = tool_call_id
        return m

    def test_system_message_prefix(self):
        messages = [self._msg("user", "hello")]
        result = apply_compaction(messages, "summ")
        self.assertEqual(result[0], {"role": "system", "content": "[compacted summary]\nsumm"})

    def test_tail_pairing_adjustment(self):
        # Tail of 3 would start with an orphaned tool message; cut moves left
        # to include the assistant that made the tool call.
        messages = [
            self._msg("user", "a"),
            self._msg("assistant", tool_calls=[{"id": "t1", "type": "function", "function": {}}]),
            self._msg("tool", "r1", tool_call_id="t1"),
            self._msg("user", "b"),
        ]
        result = apply_compaction(messages, "summ", keep_tail=3)
        # Without adjustment tail would be [tool, user]; adjusted tail starts
        # at the assistant message.
        self.assertEqual(result[1]["role"], "assistant")
        roles = [m["role"] for m in result[1:]]
        self.assertEqual(roles, ["assistant", "tool", "user"])

    def test_no_adjustment_when_tail_starts_non_tool(self):
        messages = [
            self._msg("user", "a"),
            self._msg("assistant", "x"),
            self._msg("user", "b"),
        ]
        result = apply_compaction(messages, "summ", keep_tail=2)
        self.assertEqual(result[1]["role"], "assistant")

    def test_small_input_passthrough(self):
        messages = [self._msg("user", "hi")]
        result = apply_compaction(messages, "summ", keep_tail=8)
        self.assertEqual(len(result), 2)
        self.assertEqual(result[1], messages[0])

    def test_empty_messages(self):
        result = apply_compaction([], "summ")
        self.assertEqual(result, [{"role": "system", "content": "[compacted summary]\nsumm"}])

    def test_keep_tail_zero(self):
        messages = [self._msg("user", "hi"), self._msg("assistant", "there")]
        result = apply_compaction(messages, "summ", keep_tail=0)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["role"], "system")


if __name__ == "__main__":
    unittest.main()
