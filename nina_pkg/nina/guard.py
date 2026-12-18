"""Shared filesystem and command safety rules used by the core and the legacy kernel."""
from __future__ import annotations

import os
import re
from pathlib import Path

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

ALLOWED_COMMANDS = {
    "python",
    "python3",
    "pytest",
    "git",
    "pip",
}

BLOCKED_GIT_SUBCOMMANDS = {"push", "reset", "clean", "checkout", "rebase", "filter-branch"}

# Tokens that are never allowed as command arguments — arbitrary code
# execution or exfiltration vectors.
FORBIDDEN_ARG_TOKENS = {"-c"}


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


def _iter_repo_files(workdir: Path) -> list[str]:
    base = workdir.resolve()
    files: list[str] = []
    for root, dirs, filenames in os.walk(base):
        dirs[:] = [d for d in dirs if d not in IGNORED_DIRS and not d.endswith(".egg-info")]
        for fname in filenames:
            full = Path(root) / fname
            rel = full.relative_to(base)
            if _is_secret_path(rel):
                continue
            files.append(rel.as_posix())
    files.sort()
    return files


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
