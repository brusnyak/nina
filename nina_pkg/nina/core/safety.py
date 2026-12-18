"""before_tool hook: policy lives here, not in the loop. Path confinement and the command allowlist live in the tools."""
from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any, Callable

from nina.tools import _is_secret_path

PROTECTED = {"main", "master"}
WRITE_TOOLS = {"fs_write", "fs_patch"}
PATH_TOOLS = {"fs_read", "fs_write", "fs_patch"}


def _branch(workdir: Path) -> str | None:
    try:
        p = subprocess.run(["git", "symbolic-ref", "--short", "HEAD"], cwd=workdir, capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return p.stdout.strip() if p.returncode == 0 else None


def default_before_tool(workdir: Path) -> Callable[[str, dict[str, Any]], tuple[bool, str]]:
    def hook(name: str, args: dict[str, Any]) -> tuple[bool, str]:
        if name in PATH_TOOLS and _is_secret_path(Path(str(args.get("path", "")))):
            return False, "denied: protected secret or git metadata path. Use fnox for credentials."
        if name in WRITE_TOOLS:
            b = _branch(workdir)
            if b in PROTECTED:
                return False, f"denied: you are on protected branch '{b}'. Create and switch to an agent/* branch first (ask the owner)."
        return True, ""

    return hook
