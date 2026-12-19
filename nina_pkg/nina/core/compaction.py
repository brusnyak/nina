"""Conversation compaction for the agent loop."""

from __future__ import annotations

SUMMARY_SECTIONS = [
    "Objective",
    "Requirements",
    "Decisions",
    "Work State (Completed/Active/Blocked)",
    "Next Move",
    "Relevant Files (max 15)",
    "Important Context",
]


def build_summary_prompt(messages: list[dict]) -> str:
    """Return a system prompt instructing a model to summarize the conversation."""
    sections = "\n".join(f"- {section}" for section in SUMMARY_SECTIONS)
    return (
        "You are a conversation summarizer. Summarize the conversation above "
        "into a terse summary.\n"
        "Include only these sections, in order:\n"
        f"{sections}\n"
        "Rules:\n"
        "- Write terse single-line bullets only.\n"
        "- Preserve exact file paths, symbols, commands, and errors.\n"
        "- Carry unanswered user requests forward verbatim.\n"
        "- Do not continue the task.\n"
        "- Do not use tools.\n"
        "- Output only the summary, nothing else.\n"
    )


def apply_compaction(
    messages: list[dict], summary: str, keep_tail: int = 8
) -> list[dict]:
    """Return a system summary message plus the last keep_tail messages.

    The tail is adjusted so it never starts with a tool message orphaned from
    its assistant tool_call: the cut moves left until the tail start is not a
    role tool message.
    """
    system_msg = {"role": "system", "content": "[compacted summary]\n" + summary}

    n = len(messages)
    start = max(0, n - max(0, keep_tail))
    tail = list(messages[start:])

    while start > 0 and tail and tail[0].get("role") == "tool":
        start -= 1
        tail = list(messages[start:])

    return [system_msg] + tail
