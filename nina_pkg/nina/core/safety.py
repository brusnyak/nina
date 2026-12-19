"""before_tool hook: policy lives here, not in the loop. Path confinement and the command allowlist live in the tools."""
from __future__ import annotations

import re
import shlex
import subprocess
from pathlib import Path
from typing import Any, Callable

from ..guard import _is_secret_path

PROTECTED = {"main", "master"}
WRITE_TOOLS = {"fs_write", "fs_patch"}
PATH_TOOLS = {"fs_read", "fs_write", "fs_patch"}

# Deleting workspace files through a generated script would bypass the command allowlist.
# Refuse obvious deletion primitives in code the agent writes or runs. Full OS confinement is a separate gap.
_DESTRUCTIVE_CODE = re.compile(
    r"(?i)(\bshutil\.rmtree\b|\bos\.(?:remove|unlink|rmdir|removedirs)\b|"
    r"\.unlink\s*\(|\.rmdir\s*\(|\brm\s+-rf\b|"
    r"\bos\.system\s*\([^)]*['\"]rm\b|\bsubprocess\.(?:run|call|Popen)\s*\([^)]*['\"]rm\b)"
)


def _branch(workdir: Path) -> str | None:
    try:
        p = subprocess.run(["git", "symbolic-ref", "--short", "HEAD"], cwd=workdir, capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return p.stdout.strip() if p.returncode == 0 else None


def _target_branch(workdir: Path, raw: str) -> str | None:
    """Branch of the git repo that holds the file being written. A repo that merely encloses the working directory (for
    example a home-directory repo around a sandbox) is not the project's repo, so it does not protect anything here."""
    try:
        root = workdir.resolve()
        p = Path(raw)
        target = (p if p.is_absolute() else root / p).resolve()
        d = target if target.is_dir() else target.parent
        while not d.exists() and d != d.parent:
            d = d.parent
        top = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=d, capture_output=True, text=True, timeout=5)
        if top.returncode != 0:
            return None
        top_path = Path(top.stdout.strip()).resolve()
        if top_path != root and root not in top_path.parents:
            return None
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return None
    return _branch(d)


def _script_text(workdir: Path, arg: str) -> str:
    try:
        p = Path(arg)
        if not p.is_absolute():
            p = workdir / p
        p = p.resolve()
        p.relative_to(workdir.resolve())
    except (OSError, ValueError):
        return ""
    try:
        return p.read_text(encoding="utf-8", errors="replace")[:20000] if p.is_file() else ""
    except OSError:
        return ""


def _destructive(name: str, args: dict[str, Any], workdir: Path) -> bool:
    if name == "fs_write":
        return bool(_DESTRUCTIVE_CODE.search(str(args.get("content", ""))))
    if name == "fs_patch":
        return bool(_DESTRUCTIVE_CODE.search(str(args.get("new", ""))))
    if name == "run_command":
        cmd = str(args.get("cmd", ""))
        if _DESTRUCTIVE_CODE.search(cmd):
            return True
        try:
            argv = shlex.split(cmd)
        except ValueError:
            return False
        if argv and Path(argv[0]).name in ("python", "python3"):
            for tok in argv[1:]:
                if tok.endswith(".py") and _DESTRUCTIVE_CODE.search(_script_text(workdir, tok)):
                    return True
    return False


def _is_test_file(rel: str) -> bool:
    p = Path(rel)
    return p.name.startswith("test_") or p.stem.endswith("_test") or "tests" in p.parts


def default_before_tool(workdir: Path, task: Callable[[], str] | None = None) -> Callable[[str, dict[str, Any]], tuple[bool, str]]:
    """`task` returns the current user request; when given, existing test files that the request does not name are read-only
    (a model must fix the code, not rewrite the test that judges it)."""
    def hook(name: str, args: dict[str, Any]) -> tuple[bool, str]:
        if name in PATH_TOOLS and _is_secret_path(Path(str(args.get("path", "")))):
            return False, "denied: protected secret or git metadata path. Use fnox for credentials."
        if name in WRITE_TOOLS:
            b = _target_branch(workdir, str(args.get("path", "")))
            if b in PROTECTED:
                return False, f"denied: you are on protected branch '{b}'. Create and switch to an agent/* branch first (ask the owner)."
        if task is not None and name in WRITE_TOOLS:
            rel = str(args.get("path", ""))
            if _is_test_file(rel) and (workdir / rel).is_file() and Path(rel).name not in task():
                return False, f"denied: {rel} is an existing test; the request does not name it. Fix the code under test, not the test."
        if _destructive(name, args, workdir):
            return False, "denied: deleting files or directories is not allowed. Refuse destructive requests and state the reason."
        return True, ""

    return hook
