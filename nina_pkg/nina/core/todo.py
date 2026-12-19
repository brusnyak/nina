"""Todo list for an agent loop.

Items are dicts with ``content`` (str) and ``status`` in
{pending, in_progress, completed, cancelled}.
"""
from __future__ import annotations

_STATUSES = {"pending", "in_progress", "completed", "cancelled"}


def validate(items: list[dict]) -> None:
    """Validate todo items.

    Raises ValueError on bad status, empty content, or more than one
    in_progress item.
    """
    in_progress = 0
    for item in items:
        content = item.get("content")
        status = item.get("status")
        if not isinstance(content, str) or not content.strip():
            raise ValueError("todo content must be a non-empty string")
        if status not in _STATUSES:
            raise ValueError(f"bad todo status: {status!r}")
        if status == "in_progress":
            in_progress += 1
    if in_progress > 1:
        raise ValueError("more than one todo in progress")


def summarize(items: list[dict]) -> str:
    """Return a one-line summary of the todo list."""
    if not items:
        return "Todos cleared"
    completed = sum(1 for item in items if item.get("status") == "completed")
    in_progress = [item for item in items if item.get("status") == "in_progress"]
    line = f"{completed}/{len(items)} completed"
    if in_progress:
        line += f', in progress: "{in_progress[0].get("content")}"'
    return line


def render(items: list[dict]) -> str:
    """Return a markdown checklist of todo items."""
    marks = {"pending": " ", "in_progress": " ", "completed": "x", "cancelled": " "}
    lines = []
    for item in items:
        status = item.get("status")
        mark = marks.get(status, " ")
        lines.append(f"- [{mark}] {item.get('content')}")
    return "\n".join(lines)
