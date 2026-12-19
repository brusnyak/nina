"""Cached runtime Environment Introspector for IDE/ADE/OS/shell/git/toolchain awareness."""
from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

_CACHE_TTL_S = 30.0
_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}

_RUNTIME_BINS: tuple[str, ...] = ("python3", "node", "npm", "npx", "pytest", "git", "rg", "uvx", "docker", "gh")


def detect_ade_host(env: dict[str, str] | None = None) -> str:
    e = env if env is not None else os.environ
    term_prog = (e.get("TERM_PROGRAM") or "").strip().lower()
    if e.get("AI_STUDIO") or e.get("IDX_CHANNEL") or "aistudio" in (e.get("HOSTNAME") or "").lower():
        return "Google AI Studio"
    if e.get("CURSOR_TRACE_ID") or "cursor" in term_prog:
        return "Cursor"
    if e.get("ZED_TERM") or "zed" in term_prog:
        return "Zed"
    if e.get("VSCODE_IPC_HOOK_CLI") or e.get("VSCODE_PID") or "vscode" in term_prog:
        return "VS Code"
    if e.get("TERMINAL_EMULATOR", "").lower().startswith("jetbrains") or e.get("IDEA_INITIAL_DIRECTORY"):
        return "JetBrains IDE"
    if e.get("TMUX"):
        return "tmux terminal"
    if e.get("SSH_TTY") or e.get("SSH_CONNECTION"):
        return "SSH session"
    if e.get("CODESPACES"):
        return "GitHub Codespaces"
    if e.get("TERM_PROGRAM"):
        return e["TERM_PROGRAM"].strip()[:40]
    return "Terminal / Headless"


def detect_sandbox_mode(env: dict[str, str] | None = None) -> str:
    e = env if env is not None else os.environ
    if Path("/.dockerenv").exists():
        return "container"
    if e.get("K_SERVICE") or e.get("CLOUD_RUN_JOB"):
        return "cloud-run"
    if e.get("CI"):
        return "ci"
    if e.get("NINA_NO_NET") == "1":
        return "offline"
    return "local"


def _git_status(workdir: Path) -> dict[str, Any]:
    out: dict[str, Any] = {"is_repo": False, "branch": "", "dirty": False, "changed_files": 0}
    try:
        br = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=str(workdir),
            capture_output=True,
            text=True,
            timeout=3,
        )
        if br.returncode != 0:
            return out
        out["is_repo"] = True
        out["branch"] = br.stdout.strip()[:80]
        st = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=str(workdir),
            capture_output=True,
            text=True,
            timeout=3,
        )
        if st.returncode == 0:
            lines = [ln for ln in st.stdout.splitlines() if ln.strip()]
            out["dirty"] = bool(lines)
            out["changed_files"] = len(lines)
    except (OSError, subprocess.SubprocessError):
        pass
    return out


def _probe_runtimes() -> list[str]:
    found: list[str] = []
    for name in _RUNTIME_BINS:
        if shutil.which(name):
            found.append(name)
    return found


def probe_environment(workdir: Path | str, *, cfg: Any = None, force: bool = False) -> dict[str, Any]:
    root = Path(workdir).resolve()
    key = str(root)
    now = time.monotonic()
    cached = _CACHE.get(key)
    if not force and cached and (now - cached[0]) < _CACHE_TTL_S:
        snap = dict(cached[1])
        # Refresh git dirty/branch quickly since edits change it frequently
        snap["git"] = _git_status(root)
        return snap

    shell = Path(os.environ.get("SHELL") or "").name or ("powershell" if os.name == "nt" else "sh")
    connectors: list[str] = []
    if cfg is not None:
        extra = getattr(cfg, "extra", None)
        if isinstance(extra, dict):
            for section in ("mcp_servers", "external_apps"):
                block = extra.get(section)
                if isinstance(block, dict):
                    connectors.extend(sorted(str(k) for k in block.keys()))
                elif isinstance(block, list):
                    connectors.extend(sorted(str(item.get("name")) for item in block if isinstance(item, dict) and item.get("name")))

    snap: dict[str, Any] = {
        "os": f"{platform.system()} {platform.release()}".strip(),
        "arch": platform.machine() or "unknown",
        "python": sys.version.split()[0],
        "shell": shell,
        "terminal": os.environ.get("TERM") or ("tty" if sys.stdout.isatty() else "non-tty"),
        "tty": bool(sys.stdin.isatty() and sys.stdout.isatty()),
        "ade_host": detect_ade_host(),
        "sandbox_mode": detect_sandbox_mode(),
        "workdir": key,
        "workspace_name": root.name or key,
        "git": _git_status(root),
        "runtimes": _probe_runtimes(),
        "active_connectors": sorted(set(connectors)),
        "captured_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    _CACHE[key] = (now, snap)
    return snap


def format_env_summary(snap: dict[str, Any]) -> str:
    git = snap.get("git") or {}
    git_str = (
        f"{git.get('branch') or 'detached'} ({'dirty ' + str(git.get('changed_files', 0)) + ' files' if git.get('dirty') else 'clean'})"
        if git.get("is_repo")
        else "no-git"
    )
    runtimes = ", ".join((snap.get("runtimes") or [])[:10]) or "none detected"
    connectors = ", ".join((snap.get("active_connectors") or [])[:8]) or "none"
    return (
        f"Runtime: {snap.get('ade_host', 'Terminal')} | {snap.get('os', '?')} ({snap.get('arch', '?')}) | "
        f"shell={snap.get('shell', '?')} | mode={snap.get('sandbox_mode', 'local')} | "
        f"git={git_str} | tools=[{runtimes}] | connectors=[{connectors}]"
    )
