"""Compaction retains evidence needed to avoid repeating completed reads."""
import copy
import json

import pytest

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


def test_old_result_retains_tool_argument_and_result_prefix():
    messages = history()
    original = copy.deepcopy(messages)
    out = compact(messages, 1000)
    digest = out[1]["content"]
    assert "fs_read" in digest
    assert "src/main.py" in digest
    assert "def useful_function():" in digest
    assert len(digest) < 400
    assert size(out) <= 1000
    assert out[1]["tool_call_id"] == "old"
    assert messages == original
    assert out[-4:] == messages[-4:]


@pytest.mark.parametrize("name", ["fs_glob", "fs_grep"])
def test_search_map_survives_tight_budget_and_repeated_compaction(name):
    content = "\n".join(f"src/module_{i:03}.py" for i in range(150))
    messages = history(name, {"pattern": "*.py"}, content)
    out = compact(messages, 900)
    digest = out[1]["content"]
    assert name in digest
    assert "*.py" in digest
    assert content[:600] in digest
    assert size(out) <= 900
    assert compact(out, 1) == out


def test_below_budget_keeps_everything_verbatim():
    messages = history()
    assert compact(messages, 10000) == messages


@pytest.mark.parametrize("arguments", ["not-json", "[]", None])
def test_malformed_arguments_and_missing_calls_do_not_lose_result(arguments):
    messages = history()
    messages[0]["tool_calls"][0]["function"]["arguments"] = arguments
    out = compact(messages, 1000)
    assert "def useful_function():" in out[1]["content"]
    assert size(out) <= 1000
    out = compact(messages[1:], 1000)
    assert "def useful_function():" in out[0]["content"]


def test_small_search_map_is_not_compacted_away():
    messages = history("fs_glob", content="src/main.py\n" * 30)
    assert compact(messages, 1) == messages


def test_budget_stops_compaction_and_matches_parallel_calls_by_id():
    messages = history()
    messages[0]["tool_calls"].append({
        "id": "second", "type": "function", "function": {
            "name": "fs_grep", "arguments": {"query": "TODO"}}})
    messages.insert(2, {"role": "tool", "tool_call_id": "second", "content": "TODO: fix this\n" * 200})
    messages.insert(3, {"role": "tool", "tool_call_id": "old", "content": "untouched" * 500})
    out = compact(messages, 5500)
    assert "fs_read" in out[1]["content"]
    assert "fs_grep" in out[2]["content"]
    assert "TODO" in out[2]["content"]
    assert out[3] == messages[3]
    assert size(out) <= 5500
