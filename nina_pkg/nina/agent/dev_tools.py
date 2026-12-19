"""Claude-Code-grade developer tools: atomic fs_multi_patch, session todos, and fast post-edit diagnostics."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from ..core.keys import clean_env
from ..core.tools_core import _closest, _fuzzy_replace, _safe, _syntax_regression
from ..core.types import Tool, ToolCtx

_TODO_STATUSES = {"pending", "in_progress", "completed"}


def post_edit_diagnostic(path: Path) -> str | None:
    """Fast non-blocking syntax check on edited files."""
    suffix = path.suffix.lower()
    if suffix == ".json":
        try:
            json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            return f"JSON diagnostic in {path.name}: {exc}"
    elif suffix in {".js", ".mjs", ".cjs"} and shutil.which("node"):
        try:
            proc = subprocess.run(
                ["node", "--check", str(path)],
                capture_output=True,
                text=True,
                timeout=5,
                env=clean_env(),
            )
            if proc.returncode != 0:
                return f"JS syntax diagnostic in {path.name}: {(proc.stderr or proc.stdout).strip()[:300]}"
        except (OSError, subprocess.TimeoutExpired):
            pass
    return None


def fs_multi_patch(ctx: ToolCtx, a: dict[str, Any]) -> dict[str, Any]:
    full = _safe(ctx, str(a.get("path") or ""))
    if isinstance(full, dict):
        return full
    if not full.is_file():
        return {"ok": False, "error": f"file not found: {a.get('path')}"}
    raw_edits = a.get("edits")
    if not isinstance(raw_edits, list) or not raw_edits:
        return {"ok": False, "error": "edits must be a non-empty list of {old, new} objects"}

    original = full.read_text(encoding="utf-8")
    working = original
    fuzzy_count = 0

    for idx, item in enumerate(raw_edits, 1):
        if not isinstance(item, dict):
            return {"ok": False, "error": f"edit #{idx} must be an object with 'old' and 'new'"}
        old = str(item.get("old") or "")
        new = str(item.get("new") or "")
        if not old:
            return {"ok": False, "error": f"edit #{idx}: 'old' must be non-empty"}
        n = working.count(old)
        if n == 0 and "\\" in old:
            unesc = re.sub(r'\\+(["\'])', r"\1", old)
            if unesc != old:
                old = unesc
                new = re.sub(r'\\+(["\'])', r"\1", new)
                n = working.count(old)
        if n == 1:
            working = working.replace(old, new, 1)
        elif n == 0:
            fuzzy = _fuzzy_replace(working, old, new)
            if fuzzy is None:
                return {"ok": False, "error": f"edit #{idx}: 'old' not found. " + _closest(working, old)}
            working = fuzzy
            fuzzy_count += 1
        else:
            return {"ok": False, "error": f"edit #{idx}: 'old' matched {n} times; provide more surrounding context."}

    if bad := _syntax_regression(full, original, working):
        return {"ok": False, "error": bad}

    full.write_text(working, encoding="utf-8")
    diag = post_edit_diagnostic(full)
    out: dict[str, Any] = {
        "ok": True,
        "path": a.get("path"),
        "applied_edits": len(raw_edits),
        "changed": working != original,
    }
    if fuzzy_count:
        out["note"] = f"{fuzzy_count} edit(s) matched ignoring whitespace/quote differences"
    if diag:
        out["diagnostic"] = diag
    return out


def _todo_path(ctx: ToolCtx, home: Path | None = None, session_id: str = "main") -> Path:
    safe_sid = re.sub(r"[^A-Za-z0-9._:-]+", "_", session_id or "main")[:80]
    if home is not None:
        return home / "todos" / f"{safe_sid}.json"
    return ctx.workdir.resolve() / ".nina" / "todos.json"


def make_todo_tools(home: Path | None = None, session_fn: Any = None) -> list[Tool]:
    def _path(ctx: ToolCtx) -> Path:
        sid = session_fn() if callable(session_fn) else "main"
        return _todo_path(ctx, home=home, session_id=str(sid or "main"))

    def todo_read(ctx: ToolCtx, _a: dict[str, Any]) -> dict[str, Any]:
        p = _path(ctx)
        if not p.is_file():
            return {"ok": True, "todos": []}
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            return {"ok": True, "todos": data if isinstance(data, list) else []}
        except (OSError, ValueError):
            return {"ok": True, "todos": []}

    def todo_write(ctx: ToolCtx, a: dict[str, Any]) -> dict[str, Any]:
        items = a.get("todos")
        if not isinstance(items, list):
            return {"ok": False, "error": "todos must be a list of {id, content, status}"}
        clean: list[dict[str, str]] = []
        in_progress = 0
        for idx, item in enumerate(items[:40], 1):
            if not isinstance(item, dict):
                return {"ok": False, "error": f"todo #{idx} must be an object"}
            content = str(item.get("content") or "").strip()
            status = str(item.get("status") or "pending").strip().lower()
            if not content:
                return {"ok": False, "error": f"todo #{idx} requires non-empty 'content'"}
            if status not in _TODO_STATUSES:
                return {"ok": False, "error": f"todo #{idx} invalid status '{status}'"}
            if status == "in_progress":
                in_progress += 1
            clean.append({"id": str(item.get("id") or f"t{idx}"), "content": content[:240], "status": status})
        if in_progress > 1:
            return {"ok": False, "error": "keep at most one todo item 'in_progress' at a time"}
        p = _path(ctx)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(clean, indent=2), encoding="utf-8")
        return {"ok": True, "count": len(clean), "todos": clean}

    item_schema = {
        "type": "object",
        "properties": {
            "id": {"type": "string"},
            "content": {"type": "string"},
            "status": {"type": "string", "enum": sorted(_TODO_STATUSES)},
        },
        "required": ["content", "status"],
    }
    return [
        Tool(
            "todo_read",
            "Read the current session task checklist.",
            {"type": "object", "properties": {}, "required": []},
            todo_read,
            "read",
            ("todo", "plan", "checklist", "tasks"),
        ),
        Tool(
            "todo_write",
            "Create or update the session task checklist (statuses: pending, in_progress, completed).",
            {"type": "object", "properties": {"todos": {"type": "array", "items": item_schema}}, "required": ["todos"]},
            todo_write,
            "write",
            ("todo", "plan", "checklist", "tasks"),
        ),
    ]


def dev_tools(home: Path | None = None, session_fn: Any = None) -> list[Tool]:
    edit_schema = {
        "type": "object",
        "properties": {"old": {"type": "string"}, "new": {"type": "string"}},
        "required": ["old", "new"],
    }
    return [
        Tool(
            "fs_multi_patch",
            "Atomically apply multiple exact/ordered {old, new} edits to one file (all-or-nothing with syntax checks).",
            {
                "type": "object",
                "properties": {"path": {"type": "string"}, "edits": {"type": "array", "items": edit_schema}},
                "required": ["path", "edits"],
            },
            fs_multi_patch,
            "write",
            ("edit", "patch", "multi", "refactor"),
        ),
        *make_todo_tools(home=home, session_fn=session_fn),
    ]
