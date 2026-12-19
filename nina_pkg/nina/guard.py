"""Shared filesystem and command safety rules used across Nina."""
from __future__ import annotations

import os
import re
import shlex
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
    "python", "python3", "pytest", "git", "pip",
    "node", "npm", "npx", "tsc", "eslint", "vite",
    "ruff", "mypy", "cargo", "go", "make", "gh", "uv", "uvx",
}
BLOCKED_GIT_SUBCOMMANDS = {"push", "reset", "clean", "checkout", "rebase", "filter-branch"}
FORBIDDEN_ARG_TOKENS = {"-c", "-e", "--eval"}
READ_COMMANDS = {"cat", "head", "tail", "sed", "grep", "wc", "ls", "sort", "uniq"}
_FLAGS = {
    "cat": "AbEenstTuv",
    "head": "qv",
    "tail": "qv",
    "sed": "n",
    "grep": "EFinvwxclhHso",
    "wc": "clwmL",
    "ls": "alhArtSd1F",
    "sort": "nrfbu",
    "uniq": "cdu",
}


def _is_secret_path(rel_or_name: Path) -> bool:
    name = rel_or_name.name.lower()
    if name == ".env.example":
        return False
    if name == ".env" or name.startswith(".env."):
        return True
    return ".git" in {p.lower() for p in rel_or_name.parts}


def resolve_safe_path(workdir: Path, rel_path: str) -> Path:
    base = workdir.resolve()
    cleaned = rel_path.strip()
    if not cleaned:
        raise ValueError("Path cannot be empty.")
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
            rel = (Path(root) / fname).relative_to(base)
            if not _is_secret_path(rel):
                files.append(rel.as_posix())
    files.sort()
    return files


def _glob_to_regex(pattern: str) -> "re.Pattern[str]":
    pat = pattern.lstrip("./")
    prefix = "" if "/" in pat else "(?:.*/)?"
    out: list[str] = []
    i = 0
    while i < len(pat):
        if pat.startswith("**/", i):
            out.append("(?:.*/)?"); i += 3
        elif pat.startswith("**", i):
            out.append(".*"); i += 2
        elif pat[i] == "*":
            out.append("[^/]*"); i += 1
        elif pat[i] == "?":
            out.append("[^/]"); i += 1
        else:
            out.append(re.escape(pat[i])); i += 1
    return re.compile(prefix + "".join(out) + r"\Z")


def _tokens(cmd: str) -> list[str]:
    if any(c in cmd for c in "`$\n\r"):
        raise ValueError("command substitution and multiline commands are not supported")
    lx = shlex.shlex(cmd, posix=True, punctuation_chars="|;&><")
    lx.whitespace_split, lx.commenters = True, ""
    return list(lx)


def _read_paths(argv: list[str]) -> list[str]:
    name, flags, paths, pattern, args, opts = argv[0], _FLAGS[argv[0]], [], argv[0] in {"grep", "sed"}, iter(argv[1:]), True
    for arg in args:
        if opts and arg == "--":
            opts = False
            continue
        if opts and arg.startswith("-") and arg != "-":
            if name in {"head", "tail"} and (re.fullmatch(r"-\d+|-[nc]\d+", arg) or (arg in {"-n", "-c"} and re.fullmatch(r"[+\-]?\d+", next(args, "")))):
                continue
            if not arg[1:] or any(c not in flags for c in arg[1:]):
                raise ValueError(f"unsupported read-only option: {arg}")
            continue
        if pattern:
            if name == "sed":
                sel = re.fullmatch(r"(?:\d+|\$)(?:,(?:\d+|\$))?[pdq]", arg)
                parts = arg[2:].split(arg[1]) if len(arg) > 2 and arg[0] == "s" and arg[1] in "/#|:@%" else []
                if not sel and not (len(parts) == 3 and re.fullmatch(r"[gp0-9]*", parts[-1])):
                    raise ValueError("sed supports read-only line selection and substitutions without e/w flags")
            pattern = False
        elif arg != "-":
            paths.append(arg)
    if pattern:
        raise ValueError(f"{name} requires a pattern")
    return paths or (["."] if name == "ls" else [])


def command_refusal(cmd: str, workdir: Path | None = None, root: Path | None = None) -> tuple[list[str] | None, str | None]:
    try:
        argv = _tokens(str(cmd))
    except ValueError as e:
        return None, f"cannot parse command: {e}"
    if not argv:
        return None, "cmd is required"
    if any(t in {"|", "&&", ";", "&", ">", "<", ">>", "||"} for t in argv):
        return None, "shell operators are not supported; run one command at a time"
    if argv[0] in ("cd", "pushd", "popd"):
        return None, "no cd needed: commands already run in the working directory; pass a relative path instead"
    if argv[0] not in ALLOWED_COMMANDS | READ_COMMANDS:
        return None, f"command '{argv[0]}' is not allowed. Allowed: {', '.join(sorted(ALLOWED_COMMANDS))}"
    if any(t in FORBIDDEN_ARG_TOKENS for t in argv[1:]) and not (argv[0] == "python3" and argv[1:2] == ["-c"] and len(argv) >= 3):
        return None, "inline code flags (-c) are not allowed; write a file and run it"
    if argv[0] == "git" and len(argv) > 1 and argv[1] in BLOCKED_GIT_SUBCOMMANDS:
        return None, f"git {argv[1]} is not allowed"
    if argv[0] in READ_COMMANDS:
        try:
            if workdir is None:
                raise ValueError("read commands require a validated working directory")
            base = (root or workdir).resolve()
            for path in _read_paths(argv):
                resolve_safe_path(base, str((workdir / path).resolve().relative_to(base)))
        except ValueError as exc:
            return None, str(exc)
    return argv, None
