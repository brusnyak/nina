"""The seven core tools plus tool_search. Every result is small by contract and says how to continue."""
from __future__ import annotations

import re
import shlex
import subprocess
from pathlib import Path
from typing import Any

from ..guard import ALLOWED_COMMANDS, BLOCKED_GIT_SUBCOMMANDS, FORBIDDEN_ARG_TOKENS, _glob_to_regex, _iter_repo_files, resolve_safe_path

from .registry import Registry
from .types import Tool, ToolCtx

MAX_READ_LINES = 300
MAX_GREP = 100
MAX_GLOB = 200
MAX_OUT = 8000


def _err(msg: str) -> dict[str, Any]:
    return {"ok": False, "error": msg}


def _rel(ctx: ToolCtx, path: str) -> str:
    """Models often pass absolute paths. Accept them when they point inside the working directory."""
    p = str(path).strip()
    if p.startswith("/"):
        try:
            return str(Path(p).resolve().relative_to(ctx.workdir.resolve()))
        except ValueError:
            return p  # outside: resolve_safe_path will deny it
    return p


def _safe(ctx: ToolCtx, path: str) -> Path | dict[str, Any]:
    try:
        return resolve_safe_path(ctx.workdir, _rel(ctx, path))
    except ValueError as e:
        return _err(str(e))


def fs_read(ctx: ToolCtx, a: dict[str, Any]) -> dict[str, Any]:
    full = _safe(ctx, a.get("path", ""))
    if isinstance(full, dict):
        return full
    if not full.is_file():
        return _err(f"file not found: {a.get('path')}")
    try:
        lines = full.read_text(encoding="utf-8").splitlines()
    except UnicodeDecodeError:
        return _err("not a text file (binary or non-UTF-8)")
    s = max(1, int(a.get("start_line") or 1))
    e = min(len(lines), int(a.get("end_line") or s + 249))
    capped = e - s + 1 > MAX_READ_LINES
    if capped:
        e = s + MAX_READ_LINES - 1
    out: dict[str, Any] = {"ok": True, "path": a["path"], "total_lines": len(lines), "start_line": s, "end_line": e,
                           "content": "\n".join(f"{i}: {lines[i - 1]}" for i in range(s, e + 1))}
    if capped or e < len(lines):
        out["note"] = f"Showing lines {s}-{e} of {len(lines)}. Continue with start_line={e + 1}, or use fs_grep to locate the part you need."
    return out


def fs_glob(ctx: ToolCtx, a: dict[str, Any]) -> dict[str, Any]:
    files = _iter_repo_files(ctx.workdir)
    pat = str(a.get("pattern") or "").strip()
    if pat and any(c in pat for c in "*?["):
        rx = _glob_to_regex(pat)
        files = [f for f in files if rx.match(f)]
    elif pat:
        files = [f for f in files if pat.lower() in f.lower()]
    return {"ok": True, "files": files[:MAX_GLOB], "total": len(files)}


def fs_grep(ctx: ToolCtx, a: dict[str, Any]) -> dict[str, Any]:
    q = str(a.get("query") or "")
    if not q:
        return _err("query is required")
    try:
        rx = re.compile(q, re.I)
    except re.error:
        rx = re.compile(re.escape(q), re.I)
    prefix = str(a.get("path_prefix") or "").lstrip("/")
    matches: list[dict[str, Any]] = []
    truncated = False
    for rel in _iter_repo_files(ctx.workdir):
        if prefix and not rel.startswith(prefix):
            continue
        try:
            text = (ctx.workdir.resolve() / rel).read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for n, line in enumerate(text.splitlines(), 1):
            if rx.search(line):
                if len(matches) >= MAX_GREP:
                    truncated = True
                    break
                matches.append({"file": rel, "line": n, "text": line[:200]})
        if truncated:
            break
    return {"ok": True, "matches": matches, "truncated": truncated}


def fs_patch(ctx: ToolCtx, a: dict[str, Any]) -> dict[str, Any]:
    full = _safe(ctx, a.get("path", ""))
    if isinstance(full, dict):
        return full
    if not full.is_file():
        return _err(f"file not found: {a.get('path')}")
    old, new = str(a.get("old", "")), str(a.get("new", ""))
    if not old:
        return _err("'old' must be a non-empty exact snippet")
    text = full.read_text(encoding="utf-8")
    n = text.count(old)
    if n != 1:
        return _err(f"'old' matched {n} times; it must match exactly once. Add surrounding lines to make it unique." if n else "'old' not found; re-read the file and copy the exact text.")
    full.write_text(text.replace(old, new, 1), encoding="utf-8")
    return {"ok": True, "path": a["path"]}


def fs_write(ctx: ToolCtx, a: dict[str, Any]) -> dict[str, Any]:
    full = _safe(ctx, a.get("path", ""))
    if isinstance(full, dict):
        return full
    full.parent.mkdir(parents=True, exist_ok=True)
    full.write_text(str(a.get("content", "")), encoding="utf-8")
    return {"ok": True, "path": a["path"], "bytes": len(str(a.get("content", "")).encode())}


def _run(argv: list[str], cwd: Path, timeout: int) -> dict[str, Any]:
    try:
        p = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return _err(f"timed out after {timeout}s")
    except FileNotFoundError:
        return _err(f"command not found: {argv[0]}")
    out = (p.stdout or "") + (p.stderr or "")
    if len(out) > MAX_OUT:
        out = out[:MAX_OUT // 2] + "\n...[truncated]...\n" + out[-MAX_OUT // 2:]
    return {"ok": p.returncode == 0, "returncode": p.returncode, "output": out}


def run_command(ctx: ToolCtx, a: dict[str, Any]) -> dict[str, Any]:
    try:
        argv = shlex.split(str(a.get("cmd", "")))
    except ValueError as e:
        return _err(f"cannot parse command: {e}")
    if not argv:
        return _err("cmd is required")
    if any(c in str(a.get("cmd")) for c in "|;&><`$"):
        return _err("shell operators are not supported; run one command at a time")
    if argv[0] in ("cd", "pushd", "popd"):
        return _err("no cd needed: commands already run in the working directory; pass a relative path instead")
    if argv[0] not in ALLOWED_COMMANDS:
        return _err(f"command '{argv[0]}' is not allowed. Allowed: {', '.join(sorted(ALLOWED_COMMANDS))}")
    if any(t in FORBIDDEN_ARG_TOKENS for t in argv[1:]):
        return _err("inline code flags (-c) are not allowed; write a file and run it")
    if argv[0] == "git" and len(argv) > 1 and argv[1] in BLOCKED_GIT_SUBCOMMANDS:
        return _err(f"git {argv[1]} is not allowed")
    return _run(argv, ctx.workdir, int(a.get("timeout") or 60))


def run_checks(ctx: ToolCtx, a: dict[str, Any]) -> dict[str, Any]:
    f = ctx.workdir / ".nina" / "checks"
    cmd = f.read_text(encoding="utf-8").strip().splitlines()[0] if f.is_file() and f.read_text().strip() else "python3 -m pytest -q"
    return run_command(ctx, {"cmd": cmd, "timeout": 180})


def _obj(props: dict[str, Any], req: list[str]) -> dict[str, Any]:
    return {"type": "object", "properties": props, "required": req}


S = {"type": "string"}
I = {"type": "integer"}


def core_tools() -> list[Tool]:
    return [
        Tool("fs_read", "Read a text file with line numbers (max 300 lines per call; the result says how to continue).",
             _obj({"path": S, "start_line": I, "end_line": I}, ["path"]), fs_read, "read"),
        Tool("fs_glob", "List files. pattern: glob like '*.py' (any depth), 'src/*.py' (one dir), 'src/**/*.py' (recursive), or a plain substring. Returns the exact total.",
             _obj({"pattern": S}, []), fs_glob, "read"),
        Tool("fs_grep", "Search file contents with a regex; returns file, line, text (max 100).",
             _obj({"query": S, "path_prefix": S}, ["query"]), fs_grep, "read"),
        Tool("fs_patch", "Replace one exact snippet in a file. 'old' must match exactly once.",
             _obj({"path": S, "old": S, "new": S}, ["path", "old", "new"]), fs_patch, "write"),
        Tool("fs_write", "Create or overwrite a file with the given content.",
             _obj({"path": S, "content": S}, ["path", "content"]), fs_write, "write"),
        Tool("run_command", "Run one allowed command (python3, pytest, git read-only, pip list) without a shell.",
             _obj({"cmd": S, "timeout": I}, ["cmd"]), run_command, "exec"),
        Tool("run_checks", "Run the project's check command (.nina/checks, default: python3 -m pytest -q). Call after editing.",
             _obj({}, []), run_checks, "exec"),
    ]


def tool_search_tool(registry: Registry) -> Tool:
    def run(ctx: ToolCtx, a: dict[str, Any]) -> dict[str, Any]:
        found = registry.search(str(a.get("query") or ""))
        ctx.loaded.update(t.name for t in found)
        return {"ok": True, "tools": [{"name": t.name, "description": t.description, "parameters": t.schema} for t in found],
                "note": "These tools are now callable."}

    return Tool("tool_search", "Find additional tools by keyword (memory, web, github, release codes, external services). Call this FIRST when you need data or a capability that is not in the visible tools; returned tools become callable on the next step.",
                _obj({"query": S}, []), run, "read")
