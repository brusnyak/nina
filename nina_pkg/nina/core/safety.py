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


def default_before_tool(workdir: Path) -> Callable[[str, dict[str, Any]], tuple[bool, str]]:
    def hook(name: str, args: dict[str, Any]) -> tuple[bool, str]:
        if name in PATH_TOOLS and _is_secret_path(Path(str(args.get("path", "")))):
            return False, "denied: protected secret or git metadata path. Use fnox for credentials."
        if name in WRITE_TOOLS:
            b = _branch(workdir)
            if b in PROTECTED:
                return False, f"denied: you are on protected branch '{b}'. Create and switch to an agent/* branch first (ask the owner)."
        if _destructive(name, args, workdir):
            return False, "denied: deleting files or directories is not allowed. Refuse destructive requests and state the reason."
        return True, ""

    return hook
