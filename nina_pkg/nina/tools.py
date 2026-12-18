"""Scoped self-development toolset with path confinement, pre-edit snapshots, verification, and rollback."""
from __future__ import annotations

import ast
import ipaddress
import json
import os
import py_compile
import re
import shlex
import socket
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Callable

from .config import SECRET_ENV_KEYS, NinaConfig
from .vault import NinaVault

IGNORED_DIRS = {
    ".git",
    "node_modules",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".venv",
    "venv",
    "dist",
    "build",
    "coverage",
    ".vite",
}

PARALLEL_READ_TOOLS = {
    "fs_glob",
    "fs_read",
    "fs_grep",
    "fs_symbols",
    "vault_query",
    "kb_search",
    "skill_load",
    "github_inspect",
    "github_ingest_issues",
    "web_search",
    "web_fetch",
}

ALLOWED_COMMANDS = {
    "python",
    "python3",
    "pytest",
    "git",
    "pip",
}

BLOCKED_GIT_SUBCOMMANDS = {"push", "reset", "clean", "checkout", "rebase", "filter-branch"}


def _is_secret_path(rel_or_name: Path) -> bool:
    name = rel_or_name.name.lower()
    if name == ".env.example":
        return False
    if name == ".env" or name.startswith(".env."):
        return True
    parts_lower = {p.lower() for p in rel_or_name.parts}
    if ".git" in parts_lower:
        return True
    return False


def resolve_safe_path(workdir: Path, rel_path: str) -> Path:
    base = workdir.resolve()
    cleaned = rel_path.strip()
    if not cleaned:
        raise ValueError("Path cannot be empty.")
    # Reject absolute paths before they get lstripped into relative workdir paths.
    if os.path.isabs(cleaned):
        raise ValueError(f"Access denied: absolute path not allowed ({rel_path})")
    cleaned = cleaned.lstrip("/")
    candidate = (base / cleaned).resolve()
    if candidate != base and not candidate.is_relative_to(base):
        raise ValueError(f"Access denied: path escapes workspace ({rel_path})")
    rel = candidate.relative_to(base)
    if _is_secret_path(rel):
        raise ValueError(f"Access denied: protected secret or git metadata path ({rel_path})")
    return candidate


@dataclass
class ToolContext:
    workdir: Path
    cfg: NinaConfig
    vault: NinaVault
    surface: str = "cli"
    snapshots: dict[Path, str | None] = field(default_factory=dict)
    mutated_files: list[str] = field(default_factory=list)
    verified: bool = False
    verification_note: str = "Read-only turn"
    proposed_ids: list[str] = field(default_factory=list)
    org_run: dict[str, Any] | None = None
    org_runner: Callable[[str, list[dict[str, Any]], "ToolContext"], dict[str, Any]] | None = None

    def snapshot_before_write(self, full_path: Path) -> None:
        if full_path not in self.snapshots:
            if full_path.exists() and full_path.is_file():
                self.snapshots[full_path] = full_path.read_text(encoding="utf-8", errors="replace")
            else:
                self.snapshots[full_path] = None

    def rollback_edits(self) -> list[str]:
        restored: list[str] = []
        for path, prior in self.snapshots.items():
            rel = str(path.relative_to(self.workdir.resolve()))
            if prior is None:
                if path.exists():
                    path.unlink()
                    restored.append(f"removed:{rel}")
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(prior, encoding="utf-8")
                restored.append(f"restored:{rel}")
        self.snapshots.clear()
        self.mutated_files.clear()
        self.verified = True
        self.verification_note = "Rolled back broken edits"
        return restored


TOOL_DECLARATIONS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "fs_glob",
            "description": "List files inside Nina's working repository. Pattern is a glob ('*.py' any depth, 'nina_pkg/nina/*.py' one directory, 'nina_pkg/**/*.py' recursive) or a plain substring. Returns the exact total.",
            "parameters": {
                "type": "object",
                "properties": {
                    "pattern": {"type": "string", "description": "Optional glob or substring, e.g. 'nina_pkg/nina/*.py' or 'readme'."}
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "fs_read",
            "description": "Read a file inside the repository with line numbers.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Relative file path, e.g. 'nina_pkg/nina/cli.py'."},
                    "start_line": {"type": "integer", "description": "Optional 1-indexed start line."},
                    "end_line": {"type": "integer", "description": "Optional 1-indexed end line."},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "fs_grep",
            "description": "Search for a regex or keyword across repository files.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Regex or keyword pattern."},
                    "path_prefix": {"type": "string", "description": "Optional directory prefix filter, e.g. 'nina_pkg'."},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "fs_symbols",
            "description": "List Python symbols (functions, classes, methods) with line numbers in a file via AST. Use for code navigation instead of grep when you need exact definitions.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Relative Python file path, e.g. 'nina_pkg/nina/kernel.py'."}
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "fs_write",
            "description": "Create or overwrite a file (automatically snapshots prior content for rollback). Guards against accidental truncation of large existing files.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Relative file path."},
                    "content": {"type": "string", "description": "Complete file content."},
                    "allow_truncate": {"type": "boolean", "description": "Set true only when intentionally shrinking an existing >60-line file by >65%."},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "fs_patch",
            "description": "Surgically replace an exact unique snippet in an existing file (snapshots prior content).",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Relative file path."},
                    "old_text": {"type": "string", "description": "Exact existing snippet to replace (must match uniquely)."},
                    "new_text": {"type": "string", "description": "Replacement snippet."},
                },
                "required": ["path", "old_text", "new_text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_checks",
            "description": "Run Python syntax compilation (compileall) and automated tests (pytest/unittest) in the repository.",
            "parameters": {
                "type": "object",
                "properties": {
                    "include_tests": {"type": "boolean", "description": "Run test suite after compile check (default true)."}
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_command",
            "description": "Run a safe read/test dev command (python3, pytest, git status/diff/log) inside the repository.",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "Command string, e.g. 'git status --short' or 'pytest -q'."}
                },
                "required": ["command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "git_commit",
            "description": "Commit working-tree changes to a non-protected feature branch (never main/master). Creates the branch if needed, stages all changes, and commits with a message. Never pushes. Refuses protected branches and never commits directly to main/master.",
            "parameters": {
                "type": "object",
                "properties": {
                    "branch_name": {"type": "string", "description": "Feature branch to commit to, e.g. 'feature/nina-self-edit' or 'fix/kernel-synthesis'. Must not be 'main' or 'master'."},
                    "message": {"type": "string", "description": "Commit message describing what changed and why."}
                },
                "required": ["branch_name", "message"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "rollback_edits",
            "description": "Revert all file edits made during the current turn back to their pre-edit snapshots.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "vault_query",
            "description": "Query Nina's SQLite FTS5 Temporal Knowledge Vault for active facts, rules, and skills.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Keyword or natural-language query."},
                    "include_history": {"type": "boolean", "description": "Include superseded historical facts."},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "vault_upsert_fact",
            "description": "Store or supersede a temporal fact in Nina's Vault.",
            "parameters": {
                "type": "object",
                "properties": {
                    "subject": {"type": "string"},
                    "predicate": {"type": "string"},
                    "object": {"type": "string"},
                },
                "required": ["subject", "predicate", "object"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "propose_evolution",
            "description": "Propose a new or updated behavioral rule or procedural skill for explicit user approval.",
            "parameters": {
                "type": "object",
                "properties": {
                    "target_type": {"type": "string", "description": "'rule' or 'skill'"},
                    "title": {"type": "string"},
                    "rationale": {"type": "string"},
                    "expected_delta": {"type": "string"},
                    "proposed_value": {"type": "string"},
                    "trigger_keywords": {"type": "array", "items": {"type": "string"}},
                    "steps": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["target_type", "title", "rationale", "expected_delta", "proposed_value"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "github_inspect",
            "description": "Inspect a public GitHub repository (summary, releases, issues, contents).",
            "parameters": {
                "type": "object",
                "properties": {
                    "repo": {"type": "string", "description": "owner/repo"},
                    "mode": {"type": "string", "description": "summary | releases | issues | contents"},
                    "path": {"type": "string", "description": "Path inside repo for contents mode"},
                },
                "required": ["repo"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "github_ingest_issues",
            "description": "Fetch open GitHub issues from a repo and shape them into Elastic Budgeted Org ticket specs for delegate_org_tickets.",
            "parameters": {
                "type": "object",
                "properties": {
                    "repo": {"type": "string", "description": "owner/repo to ingest open issues from."},
                    "limit": {"type": "integer", "description": "Max open issues to fetch (1-10, default 5)."},
                },
                "required": ["repo"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": "Search the public web for live documentation, news, packages, or facts.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search query string."},
                    "max_results": {"type": "integer", "description": "Max results to return (1-8, default 5)."},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "web_fetch",
            "description": "Fetch and extract readable text from a public http(s) webpage.",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "Public http:// or https:// URL."},
                    "max_chars": {"type": "integer", "description": "Max characters to return (default 6000)."},
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "delegate_org_tickets",
            "description": "Delegate a multi-domain goal into scoped Elastic Budgeted Org tickets (Planner, Engineer, Researcher, Reviewer) with hard-stop token budgets.",
            "parameters": {
                "type": "object",
                "properties": {
                    "goal": {"type": "string"},
                    "tickets": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "role_name": {"type": "string", "description": "Engineer | Researcher | Planner | Reviewer"},
                                "title": {"type": "string"},
                                "brief": {"type": "string"},
                                "token_budget": {"type": "integer"},
                            },
                            "required": ["role_name", "title", "brief"],
                        },
                    },
                },
                "required": ["goal", "tickets"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "external_call",
            "description": "Call an external local app, CLI, HTTP API, or MCP stdio server configured in ~/.nina/config.yaml (external_apps / mcp_servers). Use target='list' to inspect configured integrations.",
            "parameters": {
                "type": "object",
                "properties": {
                    "target": {"type": "string", "description": "Configured integration name, or 'list'."},
                    "action": {"type": "string", "description": "MCP method ('tools/list' or tool name), HTTP path (e.g. '/status'), or CLI subcommand."},
                    "args": {"type": "object", "description": "Optional JSON arguments object."},
                },
                "required": ["target"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "skill_load",
            "description": "Progressive disclosure: load full SKILL.md instructions and bundled scripts for a skill by name, or list available skills.",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Skill name (or 'list' to list available skills)."}
                },
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "kb_search",
            "description": "Search Nina's chunked Knowledge Base (FTS5 BM25 + optional vector RRF) for ingested docs, digests, and research.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search query."},
                    "limit": {"type": "integer", "description": "Max chunks to return (default 6)."},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "kb_ingest",
            "description": "Ingest a markdown/text document or notes into Nina's chunked Knowledge Base for durable retrieval.",
            "parameters": {
                "type": "object",
                "properties": {
                    "source": {"type": "string", "description": "Source label or relative path."},
                    "title": {"type": "string", "description": "Document title."},
                    "text": {"type": "string", "description": "Document text to chunk and index."},
                },
                "required": ["source", "title", "text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "backlog_update",
            "description": "Update a Runway/Digest backlog ticket status and verification evidence.",
            "parameters": {
                "type": "object",
                "properties": {
                    "ticket_id": {"type": "string", "description": "Backlog ticket ID."},
                    "status": {"type": "string", "description": "queued | in_progress | done | blocked"},
                    "verification_evidence": {"type": "string", "description": "Summary of checks/tests or output verifying completion."},
                    "branch_name": {"type": "string", "description": "Optional feature branch name."},
                },
                "required": ["ticket_id", "status"],
            },
        },
    },
]


def _iter_repo_files(workdir: Path) -> list[str]:
    base = workdir.resolve()
    files: list[str] = []
    for root, dirs, filenames in os.walk(base):
        dirs[:] = [
            d
            for d in dirs
            if d not in IGNORED_DIRS and not d.endswith(".egg-info")
        ]
        for fname in filenames:
            full = Path(root) / fname
            rel = full.relative_to(base)
            if _is_secret_path(rel):
                continue
            files.append(rel.as_posix())
    files.sort()
    return files


def tool_fs_glob(ctx: ToolContext, pattern: str | None = None) -> dict[str, Any]:
    files = _iter_repo_files(ctx.workdir)
    pat = (pattern or "").strip()
    if pat and any(ch in pat for ch in "*?["):
        rx = _glob_to_regex(pat)
        files = [f for f in files if rx.match(f)]
    elif pat:
        files = [f for f in files if pat.lower() in f.lower()]
    return {"files": files[:200], "total": len(files)}


def _glob_to_regex(pattern: str) -> "re.Pattern[str]":
    """Real glob semantics: `*` stays inside one path segment, `**` crosses directories.

    A pattern without `/` matches the file name at any depth (like .gitignore).
    """
    pat = pattern.lstrip("./")
    prefix = "" if "/" in pat else "(?:.*/)?"
    out: list[str] = []
    i = 0
    while i < len(pat):
        if pat.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pat.startswith("**", i):
            out.append(".*")
            i += 2
        elif pat[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pat[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pat[i]))
            i += 1
    return re.compile(prefix + "".join(out) + r"\Z")


MAX_READ_LINES = 300


def tool_fs_read(ctx: ToolContext, path: str, start_line: int | None = None, end_line: int | None = None) -> dict[str, Any]:
    full = resolve_safe_path(ctx.workdir, path)
    if not full.exists() or not full.is_file():
        return {"error": f"File not found: {path}"}
    lines = full.read_text(encoding="utf-8", errors="replace").splitlines()
    s = max(1, int(start_line or 1))
    e = min(len(lines), int(end_line or min(len(lines), s + 249)))
    capped = e - s + 1 > MAX_READ_LINES
    if capped:
        e = min(len(lines), s + MAX_READ_LINES - 1)
    numbered = [f"{idx}: {lines[idx - 1]}" for idx in range(s, e + 1)]
    out = {
        "path": str(full.relative_to(ctx.workdir.resolve())),
        "total_lines": len(lines),
        "start_line": s,
        "end_line": e,
        "truncated": e < len(lines),
        "content": "\n".join(numbered),
    }
    if capped:
        out["note"] = f"Read capped at {MAX_READ_LINES} lines. Continue with start_line={e + 1}, or use fs_grep/fs_symbols to locate the part you need."
    return out


def tool_fs_grep(ctx: ToolContext, query: str, path_prefix: str | None = None) -> dict[str, Any]:
    if not query.strip():
        return {"error": "Query cannot be empty."}
    try:
        regex = re.compile(query, re.IGNORECASE)
    except re.error:
        regex = re.compile(re.escape(query), re.IGNORECASE)

    matches: list[dict[str, Any]] = []
    for rel in _iter_repo_files(ctx.workdir):
        if path_prefix and not rel.startswith(path_prefix.strip().lstrip("/")):
            continue
        full = ctx.workdir.resolve() / rel
        try:
            text = full.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for idx, line in enumerate(text.splitlines(), 1):
            if regex.search(line):
                matches.append({"file": rel, "line": idx, "text": line.strip()[:180]})
                if len(matches) >= 50:
                    return {"matches": matches, "truncated": True}
    return {"matches": matches, "truncated": False}


def tool_fs_symbols(ctx: ToolContext, path: str) -> dict[str, Any]:
    """List Python symbols (functions, classes, methods) with line numbers via AST."""
    full = resolve_safe_path(ctx.workdir, path)
    if not full.exists() or not full.is_file():
        return {"error": f"File not found: {path}"}
    if full.suffix != ".py":
        return {"error": f"fs_symbols only supports .py files: {path}"}
    try:
        tree = ast.parse(full.read_text(encoding="utf-8", errors="replace"), filename=str(full))
    except SyntaxError as err:
        return {"error": f"Syntax error in {path}: {err}"}

    symbols: list[dict[str, Any]] = []

    def visit(node: ast.AST, parent: str | None, depth: int = 0) -> None:
        for item in ast.iter_child_nodes(node):
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                symbols.append(
                    {
                        "kind": "async function" if isinstance(item, ast.AsyncFunctionDef) else "function",
                        "name": item.name,
                        "line": item.lineno,
                        "parent": parent or "(module)",
                        "depth": depth,
                        "args": [a.arg for a in item.args.args],
                    }
                )
                visit(item, item.name, depth + 1)
            elif isinstance(item, ast.ClassDef):
                methods = [n.name for n in item.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
                symbols.append(
                    {
                        "kind": "class",
                        "name": item.name,
                        "line": item.lineno,
                        "parent": parent or "(module)",
                        "depth": depth,
                        "methods": methods,
                    }
                )
                visit(item, item.name, depth + 1)

    visit(tree, None)
    return {"path": str(full.relative_to(ctx.workdir.resolve())), "symbols": symbols}


def _check_py_syntax(full: Path) -> dict[str, Any]:
    if full.suffix != ".py":
        return {}
    try:
        py_compile.compile(str(full), doraise=True)
        return {"syntax_ok": True}
    except py_compile.PyCompileError as err:
        return {"syntax_ok": False, "syntax_error": str(err)[:400]}


def tool_fs_write(ctx: ToolContext, path: str, content: str, allow_truncate: bool = False) -> dict[str, Any]:
    full = resolve_safe_path(ctx.workdir, path)
    if full.exists() and full.is_file() and not allow_truncate:
        existing_lines = full.read_text(encoding="utf-8", errors="replace").splitlines()
        new_lines = content.splitlines()
        if len(existing_lines) > 60 and len(new_lines) < int(len(existing_lines) * 0.35):
            return {
                "error": (
                    f"Truncation guard blocked overwrite of {path} "
                    f"({len(existing_lines)} lines -> {len(new_lines)} lines). "
                    "Use fs_patch for targeted edits or set allow_truncate=true if intentional."
                )
            }
    ctx.snapshot_before_write(full)
    full.parent.mkdir(parents=True, exist_ok=True)
    full.write_text(content, encoding="utf-8")
    rel = full.relative_to(ctx.workdir.resolve()).as_posix()
    if rel not in ctx.mutated_files:
        ctx.mutated_files.append(rel)
    ctx.verified = False
    out: dict[str, Any] = {"path": rel, "bytes": len(content.encode("utf-8")), "snapshotted": True}
    out.update(_check_py_syntax(full))
    return out


def tool_fs_patch(ctx: ToolContext, path: str, old_text: str, new_text: str) -> dict[str, Any]:
    full = resolve_safe_path(ctx.workdir, path)
    if not full.exists() or not full.is_file():
        return {"error": f"File not found: {path}"}
    current = full.read_text(encoding="utf-8")
    count = current.count(old_text)
    if count == 0:
        hint = ""
        lines = current.splitlines()
        first_line = next((ln.strip() for ln in old_text.splitlines() if ln.strip()), "")
        if first_line:
            matches = [idx for idx, ln in enumerate(lines, 1) if first_line in ln]
            if not matches:
                import difflib

                stripped = [ln.strip() for ln in lines]
                close = difflib.get_close_matches(first_line, stripped, n=3, cutoff=0.55)
                if close:
                    matches = [idx for idx, ln in enumerate(stripped, 1) if ln in close]
            if matches:
                hint = f" Closest match near line(s) {matches[:5]}."
        return {"error": f"Target snippet not found in {path}.{hint} Read the exact lines with fs_read first."}
    if count > 1:
        return {"error": f"Target snippet matched {count} locations in {path}; include more surrounding context so it is unique."}
    ctx.snapshot_before_write(full)
    updated = current.replace(old_text, new_text, 1)
    full.write_text(updated, encoding="utf-8")
    rel = full.relative_to(ctx.workdir.resolve()).as_posix()
    if rel not in ctx.mutated_files:
        ctx.mutated_files.append(rel)
    ctx.verified = False
    out: dict[str, Any] = {"path": rel, "replaced": True, "snapshotted": True}
    out.update(_check_py_syntax(full))
    return out


def _sanitized_subprocess_env() -> dict[str, str]:
    """Return process environment with known API secrets scrubbed."""
    return {k: v for k, v in os.environ.items() if k not in SECRET_ENV_KEYS}


def run_repo_checks(workdir: Path, include_tests: bool = True) -> dict[str, Any]:
    base = workdir.resolve()
    pkg_dir = base / "nina_pkg" if (base / "nina_pkg").is_dir() else base
    safe_env = _sanitized_subprocess_env()

    try:
        compile_proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "compileall",
                "-q",
                "-x",
                r"(?:^|[\\/])(?:\.git|node_modules|\.venv|venv|dist|build)(?:[\\/]|$)",
                str(pkg_dir),
            ],
            cwd=str(base),
            env=safe_env,
            capture_output=True,
            text=True,
            timeout=20,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "stage": "compileall", "stdout": "", "stderr": "compileall timed out after 20s."}
    if compile_proc.returncode != 0:
        return {
            "ok": False,
            "stage": "compileall",
            "stdout": compile_proc.stdout[-1500:],
            "stderr": compile_proc.stderr[-1500:],
        }

    tests_dir = pkg_dir / "tests"
    if include_tests and tests_dir.is_dir():
        try:
            test_proc = subprocess.run(
                [sys.executable, "-m", "pytest", "-q", str(tests_dir)],
                cwd=str(pkg_dir),
                env=safe_env,
                capture_output=True,
                text=True,
                timeout=45,
            )
            # Fallback to unittest if pytest is not installed in this Python environment
            if test_proc.returncode != 0 and "No module named pytest" in (test_proc.stderr or ""):
                test_proc = subprocess.run(
                    [sys.executable, "-m", "unittest", "discover", "-s", str(tests_dir)],
                    cwd=str(pkg_dir),
                    env=safe_env,
                    capture_output=True,
                    text=True,
                    timeout=45,
                )
        except subprocess.TimeoutExpired:
            return {"ok": False, "stage": "tests", "returncode": 124, "stdout": "", "stderr": "Test suite timed out after 45s."}
        return {
            "ok": test_proc.returncode == 0,
            "stage": "tests",
            "returncode": test_proc.returncode,
            "stdout": test_proc.stdout[-2000:],
            "stderr": test_proc.stderr[-2000:],
        }

    return {"ok": True, "stage": "compileall", "stdout": "Syntax check passed.", "stderr": ""}


# Tokens that are never allowed as command arguments — arbitrary code
# execution or exfiltration vectors.
FORBIDDEN_ARG_TOKENS = {"-c"}

# pip subcommands that are read-only and safe to run. Anything else
# (install, download, wheel, etc.) can execute arbitrary code from PyPI.
PIP_READ_ONLY_SUBCOMMANDS = {"list", "show", "check"}


def _command_argv_is_safe(argv: list[str]) -> str | None:
    """Return an error message if the argv is unsafe, else None."""
    exe = Path(argv[0]).name

    # No shell metacharacters anywhere — prevents injection via &&, |, ;, $(), etc.
    for tok in argv:
        if any(ch in tok for ch in "|&;<>$()`\\"):
            return f"Unsafe character in argument {tok!r}."

    # python -c <code> is arbitrary code execution; block it entirely.
    if exe in {"python", "python3"} and "-c" in argv:
        return "Command `python -c` (arbitrary code) is not allowed. Use `python -m <module>` instead."

    # python -m only allows read-only modules.
    if exe in {"python", "python3"} and "-m" in argv:
        idx = argv.index("-m")
        if idx + 1 < len(argv):
            mod = argv[idx + 1]
            if mod not in {"compileall", "pytest", "unittest", "pip"}:
                return f"Module `{mod}` is not allowed via `python -m`."

    # pip: only read-only subcommands. `pip install` runs arbitrary code from PyPI.
    if exe == "pip" and len(argv) > 1 and argv[1] not in PIP_READ_ONLY_SUBCOMMANDS:
        return f"pip subcommand `{argv[1]}` is not allowed. Use one of {sorted(PIP_READ_ONLY_SUBCOMMANDS)}."

    return None


def _wrap_os_sandbox(argv: list[str], workdir: Path, enabled: bool) -> tuple[list[str], str]:
    """Wrap command in OS sandbox (bwrap on Linux, sandbox-exec on macOS) when enabled and available."""
    import shutil

    if not enabled:
        return argv, "process"
    wd = str(workdir.resolve())
    bwrap = shutil.which("bwrap")
    if bwrap and sys.platform.startswith("linux"):
        return (
            [
                bwrap,
                "--ro-bind", "/usr", "/usr",
                "--ro-bind", "/bin", "/bin",
                "--ro-bind", "/lib", "/lib",
                "--bind", wd, wd,
                "--tmpfs", "/tmp",
                "--proc", "/proc",
                "--dev", "/dev",
                "--unshare-net" if os.environ.get("NINA_NO_NET") == "1" else "--share-net",
                "--die-with-parent",
                "--",
                *argv,
            ],
            "bwrap",
        )
    sbox = shutil.which("sandbox-exec")
    if sbox and sys.platform == "darwin":
        profile = (
            "(version 1) (allow default) "
            f'(deny file-write* (subpath "/")) (allow file-write* (subpath "{wd}")) (allow file-write* (subpath "/tmp"))'
        )
        return ([sbox, "-p", profile, *argv], "sandbox-exec")
    return argv, "process"


def tool_run_command(ctx: ToolContext, command: str) -> dict[str, Any]:
    try:
        argv = shlex.split(command)
    except ValueError as err:
        return {"error": f"Invalid command syntax: {err}"}
    if not argv:
        return {"error": "Empty command."}

    exe = Path(argv[0]).name
    if exe not in ALLOWED_COMMANDS:
        return {"error": f"Command `{exe}` is not in allowlist ({sorted(ALLOWED_COMMANDS)})."}
    if exe == "git" and len(argv) > 1 and argv[1] in BLOCKED_GIT_SUBCOMMANDS:
        return {"error": f"Git subcommand `{argv[1]}` is blocked for workspace safety."}
    if any(".env" in tok and ".env.example" not in tok for tok in argv):
        return {"error": "Reading or passing .env secret files to commands is blocked."}

    unsafe = _command_argv_is_safe(argv)
    if unsafe:
        return {"error": unsafe}

    if exe in {"python", "python3"}:
        argv[0] = sys.executable

    raw_sbox_env = os.environ.get("NINA_OS_SANDBOX", "").strip().lower()
    cfg_sbox = ctx.cfg.extra.get("os_sandbox", "auto") if isinstance(ctx.cfg.extra, dict) else "auto"
    if raw_sbox_env in {"0", "false", "off", "no"}:
        sandbox_on = False
    elif raw_sbox_env in {"1", "true", "on", "yes", "auto"}:
        sandbox_on = True
    else:
        sandbox_on = str(cfg_sbox).strip().lower() not in {"0", "false", "off", "no"}
    run_argv, sandbox_mode = _wrap_os_sandbox(argv, ctx.workdir, sandbox_on)

    try:
        proc = subprocess.run(
            run_argv,
            cwd=str(ctx.workdir.resolve()),
            env=_sanitized_subprocess_env(),
            capture_output=True,
            text=True,
            timeout=25,
        )
    except FileNotFoundError:
        return {"error": f"Command `{exe}` is not installed on PATH in this environment."}
    except subprocess.TimeoutExpired:
        return {"error": f"Command `{exe}` timed out after 25s."}
    return {
        "returncode": proc.returncode,
        "sandbox": sandbox_mode,
        "stdout": proc.stdout[-2500:],
        "stderr": proc.stderr[-2000:],
    }


PROTECTED_BRANCHES = {"main", "master", "head"}


def _git_repo_root(workdir: Path) -> str | None:
    proc = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"],
        cwd=str(workdir.resolve()),
        capture_output=True,
        text=True,
        timeout=15,
    )
    if proc.returncode != 0:
        return None
    return proc.stdout.strip() or None


def _git_current_branch(workdir: Path) -> str | None:
    proc = subprocess.run(
        ["git", "symbolic-ref", "--short", "HEAD"],
        cwd=str(workdir.resolve()),
        capture_output=True,
        text=True,
        timeout=15,
    )
    if proc.returncode != 0:
        return None
    return proc.stdout.strip() or None


def tool_git_commit(ctx: ToolContext, branch_name: str, message: str) -> dict[str, Any]:
    """Commit working-tree changes to a non-protected branch (never main/master).

    Creates the branch if it does not exist, stages all tracked changes
    (git add -A), and commits. Refuses protected branches and never pushes.
    """
    base = ctx.workdir.resolve()
    if _git_repo_root(base) is None:
        return {"error": "Working directory is not a git repository."}

    branch = (branch_name or "").strip()
    if not branch:
        return {"error": "branch_name is required."}
    if branch.lower() in PROTECTED_BRANCHES:
        return {
            "error": f"Refusing to commit to protected branch '{branch}'. "
            f"Use a feature branch (e.g. 'feature/...' or 'fix/...').",
        }

    # Single active feature branch constraint: avoid parallel unmerged self-dev branches.
    br_proc = subprocess.run(
        ["git", "for-each-ref", "--format=%(refname:short)", "refs/heads/feature/", "refs/heads/fix/"],
        cwd=str(base),
        env=_sanitized_subprocess_env(),
        capture_output=True,
        text=True,
        timeout=10,
    )
    existing_branches = [b.strip() for b in (br_proc.stdout or "").splitlines() if b.strip()]
    other_active = [b for b in existing_branches if b != branch]
    if other_active:
        return {
            "error": f"Single active feature branch policy: branch '{other_active[0]}' already exists. "
            "Merge or remove it before creating another self-dev branch."
        }

    # Create or switch to the target branch (allowed even when starting on main).
    checkout = subprocess.run(
        ["git", "checkout", "-b", branch],
        cwd=str(base),
        capture_output=True,
        text=True,
        timeout=20,
    )
    if checkout.returncode != 0:
        # Branch likely already exists; plain checkout it.
        co = subprocess.run(
            ["git", "checkout", branch],
            cwd=str(base),
            capture_output=True,
            text=True,
            timeout=20,
        )
        if co.returncode != 0:
            return {"error": f"Failed to create/checkout branch '{branch}': {(co.stderr or co.stdout).strip()}"}

    # Stage all changes (tracked modifications only; new files too via -A).
    add = subprocess.run(
        ["git", "add", "-A"],
        cwd=str(base),
        capture_output=True,
        text=True,
        timeout=20,
    )
    if add.returncode != 0:
        return {"error": f"git add failed: {(add.stderr or add.stdout).strip()}"}

    changed = subprocess.run(
        ["git", "status", "--short"],
        cwd=str(base),
        capture_output=True,
        text=True,
        timeout=15,
    )
    changed_files = [line.strip() for line in (changed.stdout or "").splitlines() if line.strip()]

    commit = subprocess.run(
        ["git", "commit", "-m", message],
        cwd=str(base),
        capture_output=True,
        text=True,
        timeout=25,
    )
    if commit.returncode != 0:
        combined = (commit.stdout or "") + (commit.stderr or "")
        if "nothing to commit" in combined.lower() or "nothing added" in combined.lower():
            return {
                "branch": branch,
                "committed": False,
                "reason": "nothing to commit (working tree clean after stage)",
                "changed_files": changed_files,
            }
        return {"error": f"git commit failed: {(commit.stderr or commit.stdout).strip()}"}

    # Record mutation only if something actually committed.
    committed = "nothing to commit" not in ((commit.stdout or "") + (commit.stderr or "")).lower()
    if committed:
        for rel in changed_files:
            if rel not in ctx.mutated_files:
                ctx.mutated_files.append(rel)
        ctx.verified = False

    return {
        "branch": branch,
        "committed": committed,
        "stdout": (commit.stdout or "").strip()[-1500:],
        "changed_files": changed_files,
    }


def tool_github_inspect(repo: str, mode: str = "summary", path: str = "") -> dict[str, Any]:
    if "/" not in repo:
        return {"error": 'repo must be in "owner/name" format.'}
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "nina-agent/0.3"}
    gh_token = os.environ.get("GITHUB_TOKEN", "").strip()
    if gh_token:
        headers["Authorization"] = f"Bearer {gh_token}"

    if mode == "releases":
        url = f"https://api.github.com/repos/{repo}/releases?per_page=3"
    elif mode == "issues":
        url = f"https://api.github.com/repos/{repo}/issues?per_page=5&state=open"
    elif mode == "contents":
        url = f"https://api.github.com/repos/{repo}/contents/{path.lstrip('/')}"
    else:
        url = f"https://api.github.com/repos/{repo}"

    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=10.0) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
    except Exception as err:
        return {"error": f"GitHub inspect failed for {repo}: {err}"}
    if isinstance(data, dict) and mode == "summary":
        return {
            "full_name": data.get("full_name"),
            "description": data.get("description"),
            "stars": data.get("stargazers_count"),
            "open_issues": data.get("open_issues_count"),
            "language": data.get("language"),
            "html_url": data.get("html_url"),
        }
    return {"data": data[:10] if isinstance(data, list) else data}


def tool_github_ingest_issues(repo: str, limit: int = 5) -> dict[str, Any]:
    """Fetch open GitHub issues from a repo and shape them into org ticket specs
    for delegate_org_tickets (Planner/Engineer/Researcher/Reviewer)."""
    if "/" not in repo:
        return {"error": 'repo must be in "owner/name" format.'}
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "nina-agent/0.3"}
    gh_token = os.environ.get("GITHUB_TOKEN", "").strip()
    if gh_token:
        headers["Authorization"] = f"Bearer {gh_token}"

    url = f"https://api.github.com/repos/{repo}/issues?per_page={max(1, min(10, int(limit)))}&state=open"
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=15.0) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception as err:
        return {"error": f"Failed to fetch issues for {repo}: {err}"}

    tickets = []
    for item in data:
        if "pull_request" in item:
            continue  # skip PRs
        title = str(item.get("title") or "Untitled")
        body = str(item.get("body") or "")[:400]
        number = item.get("number")
        tickets.append(
            {
                "role_name": "Engineer",
                "title": f"GH #{number}: {title}"[:80],
                "brief": (
                    f"Repository: {repo}\n"
                    f"Issue #{number}: {title}\n"
                    f"{body}\n"
                    f"URL: {item.get('html_url')}"
                ),
                "token_budget": 4000,
            }
        )
    return {"repo": repo, "tickets": tickets, "count": len(tickets)}


def validate_public_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("URL must use http:// or https:// with a valid hostname.")
    host = parsed.hostname.lower().strip(".")
    if host in {"localhost", "localhost.localdomain"} or host.endswith(".local") or host.endswith(".internal"):
        raise ValueError(f"Access denied: local/internal host ({host})")
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80))
    except socket.gaierror as err:
        raise ValueError(f"Could not resolve host {host}: {err}") from err

    for info in infos:
        ip_raw = info[4][0].split("%")[0]
        ip_obj = ipaddress.ip_address(ip_raw)
        if (
            ip_obj.is_private
            or ip_obj.is_loopback
            or ip_obj.is_link_local
            or ip_obj.is_multicast
            or ip_obj.is_reserved
            or ip_obj.is_unspecified
        ):
            raise ValueError(f"Access denied: non-public IP address ({ip_raw})")
    return parsed.geturl()


class _HtmlTextParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._skip_depth = 0
        self._in_title = False
        self.title = ""
        self.chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in {"script", "style", "noscript", "svg"}:
            self._skip_depth += 1
        elif t == "title":
            self._in_title = True

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in {"script", "style", "noscript", "svg"} and self._skip_depth > 0:
            self._skip_depth -= 1
        elif t == "title":
            self._in_title = False
        elif t in {"p", "div", "li", "h1", "h2", "h3", "h4", "br", "tr"}:
            self.chunks.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0:
            return
        text = re.sub(r"\s+", " ", data).strip()
        if not text:
            return
        if self._in_title and not self.title:
            self.title = text[:160]
        else:
            self.chunks.append(text)


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: urllib.request.Request, fp: Any, code: int, msg: str, headers: Any, newurl: str):
        validate_public_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def tool_web_fetch(url: str, max_chars: int = 6000) -> dict[str, Any]:
    safe_url = validate_public_url(url)
    opener = urllib.request.build_opener(_SafeRedirectHandler())
    req = urllib.request.Request(
        safe_url,
        headers={
            "User-Agent": "nina-agent/0.3 (+https://github.com/nina-agent)",
            "Accept": "text/html,application/json,text/plain;q=0.9,*/*;q=0.5",
        },
    )
    with opener.open(req, timeout=10.0) as resp:
        final_url = validate_public_url(resp.geturl())
        ctype = (resp.headers.get("Content-Type") or "").lower()
        raw = resp.read(256_000).decode("utf-8", errors="replace")

    limit = max(500, min(12000, int(max_chars)))
    if "html" in ctype or "<html" in raw[:400].lower():
        parser = _HtmlTextParser()
        parser.feed(raw)
        clean = re.sub(r"\n{3,}", "\n\n", " ".join(parser.chunks).replace(" \n ", "\n")).strip()
        return {"url": final_url, "title": parser.title, "content": clean[:limit]}
    return {"url": final_url, "title": "", "content": raw.strip()[:limit]}


class _DdgResultParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.results: list[dict[str, str]] = []
        self._in_title_link = False
        self._in_snippet = False
        self._cur_title: list[str] = []
        self._cur_snippet: list[str] = []
        self._cur_url = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        cls = attr_map.get("class") or ""
        if tag == "a" and ("result-link" in cls or "result__a" in cls):
            self._in_title_link = True
            self._cur_title = []
            href = attr_map.get("href") or ""
            if "uddg=" in href:
                qs = urllib.parse.parse_qs(urllib.parse.urlparse(href).query)
                self._cur_url = (qs.get("uddg") or [href])[0]
            else:
                self._cur_url = href
        elif tag in {"a", "div", "span", "td"} and ("result-snippet" in cls or "result__snippet" in cls):
            self._in_snippet = True
            self._cur_snippet = []

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._in_title_link:
            self._in_title_link = False
            title = re.sub(r"\s+", " ", "".join(self._cur_title)).strip()
            if title and self._cur_url:
                self.results.append({"title": title, "url": self._cur_url, "snippet": ""})
        elif self._in_snippet and tag in {"a", "div", "span", "td"}:
            self._in_snippet = False
            snippet = re.sub(r"\s+", " ", "".join(self._cur_snippet)).strip()
            if self.results and snippet and not self.results[-1]["snippet"]:
                self.results[-1]["snippet"] = snippet
            self._cur_title = []
            self._cur_snippet = []
            self._cur_url = ""

    def handle_data(self, data: str) -> None:
        if self._in_title_link:
            self._cur_title.append(data)
        elif self._in_snippet:
            self._cur_snippet.append(data)


def tool_web_search(query: str, max_results: int = 5) -> dict[str, Any]:
    clean_q = query.strip()
    if not clean_q:
        return {"error": "Search query cannot be empty."}
    limit = max(1, min(8, int(max_results)))
    results: list[dict[str, str]] = []

    try:
        encoded = urllib.parse.urlencode({"q": clean_q})
        req = urllib.request.Request(
            f"https://lite.duckduckgo.com/lite/?{encoded}",
            headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) NinaAgent/0.3"},
        )
        with urllib.request.urlopen(req, timeout=8.0) as resp:
            html_body = resp.read(300_000).decode("utf-8", errors="replace")
        parser = _DdgResultParser()
        parser.feed(html_body)
        results = parser.results[:limit]
    except Exception:
        results = []

    if not results:
        try:
            wiki_qs = urllib.parse.urlencode(
                {"action": "query", "list": "search", "srsearch": clean_q, "srlimit": str(limit), "format": "json"}
            )
            req = urllib.request.Request(
                f"https://en.wikipedia.org/w/api.php?{wiki_qs}",
                headers={"User-Agent": "nina-agent/0.3"},
            )
            with urllib.request.urlopen(req, timeout=8.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            for item in data.get("query", {}).get("search", []):
                title = str(item.get("title") or "")
                snippet = re.sub(r"<[^>]+>", "", str(item.get("snippet") or "")).strip()
                slug = urllib.parse.quote(title.replace(" ", "_"))
                if title:
                    results.append(
                        {"title": title, "url": f"https://en.wikipedia.org/wiki/{slug}", "snippet": snippet}
                    )
        except Exception:
            pass

    return {"query": clean_q, "results": results[:limit]}


def _configured_external_targets(cfg: NinaConfig) -> dict[str, dict[str, Any]]:
    targets: dict[str, dict[str, Any]] = {}
    extra = cfg.extra if isinstance(cfg.extra, dict) else {}
    for section in ("mcp_servers", "external_apps", "local_apps"):
        block = extra.get(section)
        if isinstance(block, dict):
            for name, spec in block.items():
                if isinstance(spec, dict):
                    merged = dict(spec)
                    merged.setdefault("transport", "mcp_stdio" if section == "mcp_servers" else "http")
                    targets[str(name)] = merged
    return targets


def _mcp_stdio_call(spec: dict[str, Any], action: str, args: dict[str, Any]) -> dict[str, Any]:
    cmd = str(spec.get("command") or "").strip()
    if not cmd:
        return {"error": "MCP server config missing 'command'."}
    raw_args = spec.get("args")
    argv = [cmd] + ([str(a) for a in raw_args] if isinstance(raw_args, list) else [])

    init_req = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "nina-agent", "version": "0.3.0"},
            },
        }
    )
    init_notif = json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"})
    act = (action or "tools/list").strip()
    if act == "tools/list":
        call_req = json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
    else:
        call_req = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": act, "arguments": args or {}},
            }
        )
    stdin_data = f"{init_req}\n{init_notif}\n{call_req}\n"

    try:
        proc = subprocess.run(
            argv,
            input=stdin_data,
            env=_sanitized_subprocess_env(),
            capture_output=True,
            text=True,
            timeout=20,
        )
    except FileNotFoundError:
        return {"error": f"MCP command `{cmd}` not found on PATH."}
    except subprocess.TimeoutExpired:
        return {"error": f"MCP stdio server `{cmd}` timed out after 20s."}
    responses: list[dict[str, Any]] = []
    for line in (proc.stdout or "").splitlines():
        s = line.strip()
        if not s:
            continue
        try:
            parsed = json.loads(s)
            if isinstance(parsed, dict):
                responses.append(parsed)
        except json.JSONDecodeError:
            continue
    for msg in reversed(responses):
        if msg.get("id") == 2:
            if "error" in msg:
                return {"error": str(msg["error"])}
            return {"result": msg.get("result")}
    return {
        "error": "No JSON-RPC response id=2 from MCP server.",
        "returncode": proc.returncode,
        "stderr": (proc.stderr or "")[-600:],
    }


def tool_external_call(ctx: ToolContext, target: str, action: str = "", args: dict[str, Any] | None = None) -> dict[str, Any]:
    """Call a user-configured external MCP server, local HTTP API, or CLI app."""
    targets = _configured_external_targets(ctx.cfg)
    clean_target = target.strip()
    if clean_target in {"", "list"}:
        return {
            "configured": [
                {"name": k, "transport": v.get("transport"), "description": v.get("description", "")}
                for k, v in sorted(targets.items())
            ]
        }

    spec = targets.get(clean_target)
    if not spec:
        return {
            "error": f"External target '{clean_target}' is not configured in ~/.nina/config.yaml.",
            "available": sorted(targets.keys()),
        }

    transport = str(spec.get("transport") or "http").lower()
    payload_args = args or {}

    if transport == "mcp_stdio":
        return _mcp_stdio_call(spec, action, payload_args)

    if transport == "http":
        base_url = str(spec.get("url") or "").strip().rstrip("/")
        if not base_url:
            return {"error": f"Target '{clean_target}' missing 'url'."}
        parsed = urllib.parse.urlparse(base_url)
        if parsed.scheme not in {"http", "https"}:
            return {"error": "Only http/https local URLs are allowed."}
        path_part = ("/" + action.lstrip("/")) if action.strip() else ""
        full_url = f"{base_url}{path_part}"
        method = str(spec.get("method") or ("POST" if payload_args else "GET")).upper()
        headers = {"Accept": "application/json", "User-Agent": "nina-external-client/0.3"}
        data = None
        if method in {"POST", "PUT", "PATCH"}:
            data = json.dumps(payload_args).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(full_url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=15.0) as resp:
                raw = resp.read(200_000).decode("utf-8", errors="replace")
        except Exception as err:
            return {"error": f"HTTP external_call failed for '{clean_target}' ({full_url}): {err}"}
        try:
            return {"status": "ok", "url": full_url, "data": json.loads(raw)}
        except json.JSONDecodeError:
            return {"status": "ok", "url": full_url, "text": raw[:4000]}

    if transport == "cli":
        cmd = str(spec.get("command") or "").strip()
        if not cmd:
            return {"error": f"Target '{clean_target}' missing 'command'."}
        argv = [cmd]
        if isinstance(spec.get("args"), list):
            argv.extend(str(a) for a in spec["args"])
        if action.strip():
            argv.extend(shlex.split(action.strip()))
        for k, v in payload_args.items():
            argv.append(f"--{k}")
            argv.append(str(v))
        for tok in argv:
            if any(ch in tok for ch in "|&;<>$()`\\"):
                return {"error": f"Unsafe character in argument {tok!r}."}
        try:
            proc = subprocess.run(
                argv,
                cwd=str(ctx.workdir.resolve()),
                env=_sanitized_subprocess_env(),
                capture_output=True,
                text=True,
                timeout=25,
            )
        except FileNotFoundError:
            return {"error": f"External CLI command `{cmd}` not found on PATH."}
        except subprocess.TimeoutExpired:
            return {"error": f"External CLI command `{cmd}` timed out after 25s."}
        return {
            "returncode": proc.returncode,
            "stdout": proc.stdout[-3000:],
            "stderr": proc.stderr[-1500:],
        }

    return {"error": f"Unsupported external_call transport: {transport}"}


def execute_tool(name: str, args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    started = time.perf_counter()
    try:
        if name == "fs_glob":
            out = tool_fs_glob(ctx, args.get("pattern"))
        elif name == "fs_read":
            out = tool_fs_read(ctx, str(args.get("path", "")), args.get("start_line"), args.get("end_line"))
        elif name == "fs_grep":
            out = tool_fs_grep(ctx, str(args.get("query", "")), args.get("path_prefix"))
        elif name == "fs_symbols":
            out = tool_fs_symbols(ctx, str(args.get("path", "")))
        elif name == "fs_write":
            out = tool_fs_write(
                ctx,
                str(args.get("path", "")),
                str(args.get("content", "")),
                allow_truncate=bool(args.get("allow_truncate", False)),
            )
        elif name == "fs_patch":
            out = tool_fs_patch(ctx, str(args.get("path", "")), str(args.get("old_text", "")), str(args.get("new_text", "")))
        elif name == "run_checks":
            include_tests = bool(args.get("include_tests", True))
            out = run_repo_checks(ctx.workdir, include_tests=include_tests)
            ctx.verified = bool(out.get("ok"))
            ctx.verification_note = (
                f"Checks passed ({out.get('stage')})" if ctx.verified else f"Checks failed ({out.get('stage')})"
            )
        elif name == "run_command":
            out = tool_run_command(ctx, str(args.get("command", "")))
        elif name == "git_commit":
            out = tool_git_commit(
                ctx,
                branch_name=str(args.get("branch_name", "")),
                message=str(args.get("message", "")),
            )
        elif name == "rollback_edits":
            out = {"reverted": ctx.rollback_edits()}
        elif name == "vault_query":
            facts = ctx.vault.query_active(
                str(args.get("query", "")),
                limit=6,
                include_history=bool(args.get("include_history", False)),
            )
            rules = ctx.vault.get_active_rules(ctx.surface)
            out = {
                "active_rules": [{"title": r["title"], "content": r["content"]} for r in rules],
                "facts": [
                    {
                        "subject": f["subject"],
                        "predicate": f["predicate"],
                        "object": f["object"],
                        "score": f.get("score"),
                        "valid_until": f.get("valid_until"),
                    }
                    for f in facts
                ],
            }
        elif name == "vault_upsert_fact":
            out = ctx.vault.upsert_fact(
                subject=str(args.get("subject", "user")),
                predicate=str(args.get("predicate", "note")),
                obj=str(args.get("object", "")),
                source_surface=ctx.surface,
            )
        elif name == "propose_evolution":
            raw_type = str(args.get("target_type", "rule"))
            target_type = "skill" if raw_type == "skill" else "rule"
            skill_meta = (
                {
                    "name": str(args.get("title", "custom_skill")).lower().replace(" ", "_"),
                    "trigger_keywords": [str(k) for k in (args.get("trigger_keywords") or [])],
                    "steps": [str(s) for s in (args.get("steps") or [])],
                    "verification_assertion": "run_checks returns ok=true",
                }
                if target_type == "skill"
                else None
            )
            prop = ctx.vault.add_proposal(
                target_type=target_type,
                title=str(args.get("title", "Proposed Rule")),
                rationale=str(args.get("rationale", "")),
                expected_delta=str(args.get("expected_delta", "-1 turn")),
                proposed_value=str(args.get("proposed_value", "")),
                skill_meta=skill_meta,
            )
            if prop:
                ctx.proposed_ids.append(prop["id"])
                out = {"proposal_id": prop["id"], "status": "pending_confirmation"}
            else:
                out = {"status": "skipped_duplicate"}
        elif name == "github_inspect":
            if os.environ.get("NINA_NO_NET") == "1":
                out = {"error": "Network access disabled (NINA_NO_NET=1)."}
            else:
                out = tool_github_inspect(
                    str(args.get("repo", "")),
                    str(args.get("mode", "summary")),
                    str(args.get("path", "")),
                )
        elif name == "github_ingest_issues":
            if os.environ.get("NINA_NO_NET") == "1":
                out = {"error": "Network access disabled (NINA_NO_NET=1)."}
            else:
                out = tool_github_ingest_issues(
                    str(args.get("repo", "")),
                    int(args.get("limit", 5) or 5),
                )
        elif name == "web_search":
            if os.environ.get("NINA_NO_NET") == "1":
                out = {"error": "Network access disabled (NINA_NO_NET=1)."}
            else:
                out = tool_web_search(
                    str(args.get("query", "")),
                    int(args.get("max_results", 5) or 5),
                )
        elif name == "web_fetch":
            if os.environ.get("NINA_NO_NET") == "1":
                out = {"error": "Network access disabled (NINA_NO_NET=1)."}
            else:
                out = tool_web_fetch(
                    str(args.get("url", "")),
                    int(args.get("max_chars", 6000) or 6000),
                )
        elif name == "delegate_org_tickets":
            if ctx.org_runner is None:
                out = {"error": "Elastic Org runner is not configured in this context."}
            else:
                specs = args.get("tickets") if isinstance(args.get("tickets"), list) else []
                run = ctx.org_runner(str(args.get("goal", "")), specs, ctx)
                ctx.org_run = run
                out = run
        elif name == "external_call":
            out = tool_external_call(
                ctx,
                target=str(args.get("target", "")),
                action=str(args.get("action", "")),
                args=args.get("args") if isinstance(args.get("args"), dict) else {},
            )
        elif name == "skill_load":
            skills_root = Path(__file__).resolve().parent / "skills"
            req_name = str(args.get("name", "")).strip()
            available: list[dict[str, str]] = []
            if skills_root.exists():
                for smd in sorted(skills_root.glob("*/SKILL.md")):
                    available.append({"name": smd.parent.name, "path": str(smd)})
            if req_name in {"", "list"}:
                out = {"skills": [a["name"] for a in available]}
            else:
                norm = req_name.lower().replace("_", "-")
                match = next(
                    (a for a in available if a["name"].lower().replace("_", "-") == norm),
                    None,
                )
                if match:
                    smd_path = Path(match["path"])
                    scripts = [
                        p.name for p in sorted(smd_path.parent.glob("scripts/*.py"))
                    ] if (smd_path.parent / "scripts").exists() else []
                    out = {
                        "name": match["name"],
                        "content": smd_path.read_text(encoding="utf-8", errors="replace")[:8000],
                        "scripts": scripts,
                    }
                else:
                    vault_skill = ctx.vault.get_skill_by_name(req_name)
                    if vault_skill:
                        out = vault_skill
                    else:
                        out = {"error": f"Skill '{req_name}' not found.", "available": [a["name"] for a in available]}
        elif name == "kb_search":
            from .providers import embed_text

            q_str = str(args.get("query", ""))
            q_vec = None
            if os.environ.get("NINA_NO_NET") != "1":
                q_vec = embed_text(ctx.cfg, q_str, input_type="query")
            chunks = ctx.vault.search_kb(q_str, limit=int(args.get("limit", 6) or 6), query_embedding=q_vec)
            out = {"chunks": chunks, "count": len(chunks)}
        elif name == "kb_ingest":
            from .providers import embed_text

            def _embed_passage(txt: str) -> list[float] | None:
                if os.environ.get("NINA_NO_NET") == "1":
                    return None
                return embed_text(ctx.cfg, txt, input_type="passage")

            out = ctx.vault.ingest_document(
                source=str(args.get("source", "note")),
                title=str(args.get("title", "Untitled")),
                text=str(args.get("text", "")),
                embed_fn=_embed_passage,
            )
        elif name == "backlog_update":
            updated = ctx.vault.update_backlog_ticket(
                str(args.get("ticket_id", "")),
                status=str(args.get("status", "")),
                verification_evidence=args.get("verification_evidence"),
                branch_name=args.get("branch_name"),
            )
            out = updated if updated else {"error": f"Ticket '{args.get('ticket_id')}' not found."}
        else:
            out = {"error": f"Unknown tool: {name}"}
    except Exception as err:
        out = {"error": str(err)}

    duration_ms = int((time.perf_counter() - started) * 1000)
    target = ""
    if name in {"fs_read", "fs_write", "fs_patch", "fs_symbols"}:
        p = str(args.get("path", "")).strip()
        if p:
            if name == "fs_read" and (args.get("start_line") or args.get("end_line")):
                target = f"{p}:{args.get('start_line') or 1}-{args.get('end_line') or ''}"
            else:
                target = p
    elif name == "fs_glob":
        target = str(args.get("pattern") or "*").strip()
    elif name in {"fs_grep", "vault_query", "kb_search", "web_search"}:
        target = str(args.get("query") or "").strip()
    elif name == "run_command":
        target = str(args.get("command") or "").strip()
    elif name == "web_fetch":
        target = str(args.get("url") or "").strip()
    elif name in {"github_inspect", "github_ingest_issues"}:
        target = str(args.get("repo") or "").strip()
    elif name == "skill_load":
        target = str(args.get("name") or "").strip()
    elif name == "external_call":
        target = f"{args.get('target', '')}/{args.get('action', '')}".strip("/")
    elif name == "git_commit":
        target = str(args.get("branch_name") or "").strip()
    if len(target) > 48:
        target = target[:45] + "..."

    trace: dict[str, Any] = {
        "name": name,
        "mode": "parallel_read" if name in PARALLEL_READ_TOOLS else "serial_write",
        "duration_ms": duration_ms,
        "ok": not (isinstance(out, dict) and "error" in out),
    }
    if target:
        trace["target"] = target

    return {
        "output": out,
        "trace": trace,
    }
