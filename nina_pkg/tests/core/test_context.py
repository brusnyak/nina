"""Compaction retains evidence needed to avoid repeating completed reads."""
import copy
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from nina.core.context import compact


def history(name="fs_read", args=None, content=None):
    return [
        {"role": "assistant", "content": None, "tool_calls": [
            {"id": "old", "type": "function", "function": {
                "name": name, "arguments": json.dumps(args or {"path": "src/main.py"})}}]},
        {"role": "tool", "tool_call_id": "old", "content": content or "def useful_function():\n" + "x" * 5000},
        *[{"role": "user", "content": "recent"} for _ in range(4)],
    ]


def size(messages):
    return sum(len(str(m.get("content") or "")) for m in messages)


class TestContext(unittest.TestCase):
    def test_old_result_retains_tool_argument_and_result_prefix(self):
        messages = history()
        original = copy.deepcopy(messages)
        out = compact(messages, 1000)
        digest = out[1]["content"]
        self.assertIn("fs_read", digest)
        self.assertIn("src/main.py", digest)
        self.assertIn("def useful_function():", digest)
        self.assertLess(len(digest), 400)
        self.assertLessEqual(size(out), 1000)
        self.assertEqual(out[1]["tool_call_id"], "old")
        self.assertEqual(messages, original)
        self.assertEqual(out[-4:], messages[-4:])

    def test_search_map_survives_tight_budget_and_repeated_compaction(self):
        for name in ("fs_glob", "fs_grep"):
            with self.subTest(name=name):
                content = "\n".join(f"src/module_{i:03}.py" for i in range(150))
                messages = history(name, {"pattern": "*.py"}, content)
                out = compact(messages, 900)
                digest = out[1]["content"]
                self.assertIn(name, digest)
                self.assertIn("*.py", digest)
                self.assertIn(content[:600], digest)
                self.assertLessEqual(size(out), 900)
                self.assertEqual(compact(out, 1), out)

    def test_below_budget_keeps_everything_verbatim(self):
        messages = history()
        self.assertEqual(compact(messages, 10000), messages)

    def test_malformed_arguments_and_missing_calls_do_not_lose_result(self):
        for arguments in ("not-json", "[]", None):
            with self.subTest(arguments=arguments):
                messages = history()
                messages[0]["tool_calls"][0]["function"]["arguments"] = arguments
                out = compact(messages, 1000)
                self.assertIn("def useful_function():", out[1]["content"])
                self.assertLessEqual(size(out), 1000)
                out = compact(messages[1:], 1000)
                self.assertIn("def useful_function():", out[0]["content"])

    def test_small_search_map_is_not_compacted_away(self):
        messages = history("fs_glob", content="src/main.py\n" * 30)
        self.assertEqual(compact(messages, 1), messages)

    def test_budget_stops_compaction_and_matches_parallel_calls_by_id(self):
        messages = history()
        messages[0]["tool_calls"].append({
            "id": "second", "type": "function", "function": {
                "name": "fs_grep", "arguments": {"query": "TODO"}}})
        messages.insert(2, {"role": "tool", "tool_call_id": "second", "content": "TODO: fix this\n" * 200})
        messages.insert(3, {"role": "tool", "tool_call_id": "old", "content": "untouched" * 500})
        out = compact(messages, 5500)
        self.assertIn("fs_read", out[1]["content"])
        self.assertIn("fs_grep", out[2]["content"])
        self.assertIn("TODO", out[2]["content"])
        self.assertEqual(out[3], messages[3])
        self.assertLessEqual(size(out), 5500)


if __name__ == "__main__":
    unittest.main()
