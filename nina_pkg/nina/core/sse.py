"""Parse OpenAI-compatible streaming chat completion SSE lines."""

import json


def parse_openai_sse(lines):
    """Parse an iterable of SSE lines into a result dict.

    Handles lines with or without the 'data: ' prefix, '[DONE]', comment lines
    starting with ':', blank lines, and malformed JSON (skipped).

    Returns:
        dict with keys: text, reasoning, text_deltas, tool_calls, usage,
        finish_reason.
    """
    text_parts = []
    reasoning_parts = []
    text_deltas = []
    tool_calls_by_index = {}
    finish_reason = ""
    usage = {}

    for raw in lines:
        line = raw if isinstance(raw, str) else raw.decode("utf-8", errors="replace")
        stripped = line.strip()

        if not stripped:
            continue
        if stripped.startswith(":"):
            continue
        if stripped == "[DONE]":
            continue

        data = stripped
        if data.startswith("data:"):
            data = data[len("data:"):].strip()
        if not data:
            continue

        try:
            chunk = json.loads(data)
        except (json.JSONDecodeError, ValueError):
            continue

        if not isinstance(chunk, dict):
            continue

        if "usage" in chunk and isinstance(chunk["usage"], dict):
            usage = chunk["usage"]

        choices = chunk.get("choices")
        if isinstance(choices, list) and choices:
            choice = choices[0]
            if isinstance(choice, dict):
                delta = choice.get("delta")
                if isinstance(delta, dict):
                    content = delta.get("content")
                    if isinstance(content, str):
                        text_parts.append(content)
                        text_deltas.append(content)

                    reasoning = delta.get("reasoning_content")
                    if reasoning is None:
                        reasoning = delta.get("reasoning")
                    if isinstance(reasoning, str):
                        reasoning_parts.append(reasoning)

                    finish = choice.get("finish_reason")
                    if finish:
                        finish_reason = finish

                    tc_list = delta.get("tool_calls")
                    if isinstance(tc_list, list):
                        for tc in tc_list:
                            if not isinstance(tc, dict):
                                continue
                            index = tc.get("index", 0)
                            entry = tool_calls_by_index.setdefault(
                                index, {"id": "", "name": "", "arguments": ""}
                            )
                            if tc.get("id"):
                                entry["id"] = tc["id"]
                            function = tc.get("function")
                            if isinstance(function, dict):
                                if function.get("name"):
                                    entry["name"] = function["name"]
                                arguments = function.get("arguments")
                                if isinstance(arguments, str):
                                    entry["arguments"] += arguments
                            elif tc.get("type") == "function":
                                # Some providers nest name/arguments directly.
                                if tc.get("name"):
                                    entry["name"] = tc["name"]
                                arguments = tc.get("arguments")
                                if isinstance(arguments, str):
                                    entry["arguments"] += arguments

    tool_calls = [tool_calls_by_index[i] for i in sorted(tool_calls_by_index)]

    return {
        "text": "".join(text_parts),
        "reasoning": "".join(reasoning_parts),
        "text_deltas": text_deltas,
        "tool_calls": tool_calls,
        "usage": usage,
        "finish_reason": finish_reason,
    }
