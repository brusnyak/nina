"""Nina standalone autonomous agent package."""
from __future__ import annotations

import json
import subprocess
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path

__version__ = "0.4.1"


def install_origin() -> dict:
    """Read the installer-recorded provenance of the active distribution."""
    try:
        origin = json.loads(distribution("nina-agent").read_text("direct_url.json") or "{}")
    except (PackageNotFoundError, OSError, ValueError):
        return {}
    return origin if isinstance(origin, dict) else {}


def get_repo_root() -> Path | None:
    """Return the enclosing git repository root if running from a source checkout."""
    here = Path(__file__).resolve()
    for parent in (here.parent.parent.parent, here.parent.parent):
        if (parent / ".git").exists():
            return parent
    return None


def get_version_info() -> dict[str, str]:
    """Return semantic version plus short git commit SHA when running from a checkout."""
    repo = get_repo_root()
    commit = ""
    if repo is not None:
        try:
            proc = subprocess.run(
                ["git", "rev-parse", "--short", "HEAD"],
                cwd=str(repo),
                capture_output=True,
                text=True,
                timeout=3,
            )
            if proc.returncode == 0:
                commit = proc.stdout.strip()
        except Exception:
            commit = ""
    build = commit
    if build:
        try:
            status = subprocess.run(
                ["git", "status", "--porcelain", "--", "nina_pkg/nina", "nina_pkg/pyproject.toml"],
                cwd=repo, capture_output=True, text=True, timeout=3,
            )
        except (OSError, subprocess.TimeoutExpired):
            status = None
        if status is not None and status.returncode == 0 and status.stdout:
            build += "+local"
    elif repo is None:
        vcs = install_origin().get("vcs_info") or {}
        commit = str(vcs.get("commit_id") or "")[:7]
        build = commit or "installed"
    display = f"{__version__} ({build})" if build else __version__
    return {
        "version": __version__,
        "commit": commit,
        "display": display,
        "repo_root": str(repo) if repo else "",
    }

