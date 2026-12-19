"""before_tool hook: secret protection, protected branches, test-file protection, and destructive-code blocking."""
from __future__ import annotations

import re, shlex, subprocess
from pathlib import Path
from typing import Any, Callable
from ..guard import _is_secret_path
from .permissions import PermissionRule, evaluate, matching

PROTECTED, WRITE_TOOLS, PATH_TOOLS = {"main", "master"}, {"fs_write", "fs_patch"}, {"fs_read", "fs_write", "fs_patch"}
# Owner decision 2026-12-19: auto mode; ask for env-file reads (example allowed), deny env edits.
# Config rules (runner settings["permissions"]) append after these and win (last match).
DEFAULT_RULES = (
    PermissionRule("read", "*.env*", "ask"),
    PermissionRule("read", "*.env.example", "allow"),
    PermissionRule("edit", "*.env*", "deny"),
)
_ACTION_OF = {"fs_read": "read", "fs_write": "edit", "fs_patch": "edit", "run_command": "shell"}
_DESTRUCTIVE_CODE = re.compile(
    r"(?i)(\bshutil\.rmtree\b|\bos\.(?:remove|unlink|rmdir|removedirs)\b|\.unlink\s*\(|\.rmdir\s*\(|\brm\s+-rf\b|"
    r"\bos\.system\s*\([^)]*['\"]rm\b|\bsubprocess\.(?:run|call|Popen)\s*\([^)]*['\"]rm\b)")


def _branch(workdir: Path) -> str | None:
    try:
        p = subprocess.run(["git", "symbolic-ref", "--short", "HEAD"], cwd=workdir, capture_output=True, text=True, timeout=5)
        return p.stdout.strip() if p.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired): return None


def _target_branch(workdir: Path, raw: str) -> str | None:
    try:
        root, p = workdir.resolve(), Path(raw)
        d = (p if p.is_absolute() else root / p).resolve()
        d = d if d.is_dir() else d.parent
        while not d.exists() and d != d.parent: d = d.parent
        top = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=d, capture_output=True, text=True, timeout=5)
        if top.returncode != 0: return None
        top_path = Path(top.stdout.strip()).resolve()
        return _branch(d) if (top_path == root or root in top_path.parents) else None
    except (OSError, subprocess.TimeoutExpired, ValueError): return None


def _script_text(workdir: Path, arg: str) -> str:
    try:
        p = (Path(arg) if Path(arg).is_absolute() else workdir / arg).resolve()
        p.relative_to(workdir.resolve())
        return p.read_text(encoding="utf-8", errors="replace")[:20000] if p.is_file() else ""
    except (OSError, ValueError): return ""


def _destructive(name: str, args: dict[str, Any], workdir: Path) -> bool:
    if name in WRITE_TOOLS:
        return bool(_DESTRUCTIVE_CODE.search(str(args.get("content" if name == "fs_write" else "new", ""))))
    if name != "run_command": return False
    cmd = str(args.get("cmd", ""))
    if _DESTRUCTIVE_CODE.search(cmd): return True
    try: argv = shlex.split(cmd)
    except ValueError: return False
    if argv and Path(argv[0]).name in ("python", "python3"):
        return any(tok.endswith(".py") and _DESTRUCTIVE_CODE.search(_script_text(workdir, tok)) for tok in argv[1:])
    return False


def _is_test_file(rel: str) -> bool:
    p = Path(rel)
    return p.name.startswith("test_") or p.stem.endswith("_test") or "tests" in p.parts


def default_before_tool(workdir: Path, task: Callable[[], str] | None = None,
                        rules: Any = None, confirm: Callable[[str, str], bool] | None = None) -> Callable[[str, dict[str, Any]], tuple[bool, str]]:
    all_rules = tuple(DEFAULT_RULES) + tuple(rules or ())
    def hook(name: str, args: dict[str, Any]) -> tuple[bool, str]:
        raw_path = str(args.get("path", ""))
        if name in PATH_TOOLS and _is_secret_path(Path(raw_path)):
            return False, "denied: protected secret or git metadata path. Use fnox for credentials."
        if name in WRITE_TOOLS:
            if (b := _target_branch(workdir, raw_path)) in PROTECTED:
                return False, f"denied: you are on protected branch '{b}'. Create and switch to an agent/* branch first (ask the owner)."
            if task is not None and _is_test_file(raw_path) and (workdir / raw_path).is_file() and Path(raw_path).name not in task():
                return False, f"denied: {raw_path} is an existing test; the request does not name it. Fix the code under test, not the test."
        if _destructive(name, args, workdir):
            return False, "denied: deleting files or directories is not allowed. Refuse destructive requests and state the reason."
        action = _ACTION_OF.get(name)
        if action is not None:
            resource = raw_path if name != "run_command" else str(args.get("cmd", ""))
            if resource and matching(all_rules, action, resource):
                effect = evaluate(all_rules, action, resource)
                if effect == "deny":
                    return False, f"denied: permission rule denies {action} {resource!r}. Do not retry; tell the user."
                if effect == "ask" and not (confirm and confirm(action, resource)):
                    return False, (f"blocked: {action} {resource!r} requires owner approval (ask rule). "
                                   "In non-interactive mode this is blocked; tell the user what you wanted to do.")
        return True, ""
    return hook
