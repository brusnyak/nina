"""Tests for nina.core.sse.parse_openai_sse."""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from nina.core.sse import parse_openai_sse


def _chunk(delta=None, usage=None, finish_reason=None):
    chunk = {}
    if delta is not None:
        chunk["choices"] = [{"delta": delta, "finish_reason": finish_reason}]
    if usage is not None:
        chunk["usage"] = usage
    return chunk


class TestParseOpenAI_SSE(unittest.TestCase):
    def test_content_only(self):
        lines = [
            'data: ' + json.dumps(_chunk({"content": "Hello"})),
            'data: ' + json.dumps(_chunk({"content": " world"})),
            "data: [DONE]",
        ]
        result = parse_openai_sse(lines)
        self.assertEqual(result["text"], "Hello world")
        self.assertEqual(result["text_deltas"], ["Hello", " world"])
        self.assertEqual(result["reasoning"], "")
        self.assertEqual(result["tool_calls"], [])
        self.assertEqual(result["usage"], {})
        self.assertEqual(result["finish_reason"], "")

    def test_no_prefix_tolerated(self):
        lines = [
            json.dumps(_chunk({"content": "Hi"})),
            "[DONE]",
        ]
        result = parse_openai_sse(lines)
        self.assertEqual(result["text"], "Hi")

    def test_reasoning_deltas(self):
        lines = [
            'data: ' + json.dumps(_chunk({"reasoning_content": "Let me think"})),
            'data: ' + json.dumps(_chunk({"reasoning_content": " about it"})),
        ]
        result = parse_openai_sse(lines)
        self.assertEqual(result["reasoning"], "Let me think about it")
        self.assertEqual(result["text"], "")

    def test_reasoning_alias(self):
        lines = [
            'data: ' + json.dumps(_chunk({"reasoning": "alt"})),
        ]
        result = parse_openai_sse(lines)
        self.assertEqual(result["reasoning"], "alt")

    def test_tool_call_split_across_chunks(self):
        lines = [
            'data: ' + json.dumps(_chunk({
                "tool_calls": [
                    {"index": 0, "id": "call_1", "function": {"name": "get_weather"}}
                ]
            })),
            'data: ' + json.dumps(_chunk({
                "tool_calls": [
                    {"index": 0, "function": {"arguments": '{"city": "'}}
                ]
            })),
            'data: ' + json.dumps(_chunk({
                "tool_calls": [
                    {"index": 0, "function": {"arguments": "London"}}
                ]
            })),
            'data: ' + json.dumps(_chunk({
                "tool_calls": [
                    {"index": 0, "function": {"arguments": '"}'}}
                ]
            })),
        ]
        result = parse_openai_sse(lines)
        self.assertEqual(len(result["tool_calls"]), 1)
        call = result["tool_calls"][0]
        self.assertEqual(call["id"], "call_1")
        self.assertEqual(call["name"], "get_weather")
        self.assertEqual(call["arguments"], '{"city": "London"}')

    def test_usage_capture(self):
        lines = [
            'data: ' + json.dumps(_chunk({"content": "x"}, usage={"prompt_tokens": 5, "completion_tokens": 2})),
            'data: ' + json.dumps(_chunk({"content": "y"}, usage={"prompt_tokens": 9, "completion_tokens": 3})),
        ]
        result = parse_openai_sse(lines)
        self.assertEqual(result["usage"], {"prompt_tokens": 9, "completion_tokens": 3})

    def test_finish_reason(self):
        lines = [
            'data: ' + json.dumps(_chunk({"content": "done"}, finish_reason="stop")),
        ]
        result = parse_openai_sse(lines)
        self.assertEqual(result["finish_reason"], "stop")

    def test_done_malformed_blank_comments_tolerated(self):
        lines = [
            "",
            "   ",
            ": this is a comment",
            'data: not valid json',
            'data: ' + json.dumps(_chunk({"content": "ok"})),
            "data: [DONE]",
            "data: ",
            "garbage line without data",
        ]
        result = parse_openai_sse(lines)
        self.assertEqual(result["text"], "ok")
        self.assertEqual(result["tool_calls"], [])
        self.assertEqual(result["finish_reason"], "")

    def test_multiple_tool_calls_ordered_by_index(self):
        lines = [
            'data: ' + json.dumps(_chunk({
                "tool_calls": [
                    {"index": 1, "id": "b", "function": {"name": "fn_b", "arguments": "{}"}},
                    {"index": 0, "id": "a", "function": {"name": "fn_a", "arguments": "{}"}},
                ]
            })),
        ]
        result = parse_openai_sse(lines)
        self.assertEqual([c["id"] for c in result["tool_calls"]], ["a", "b"])
