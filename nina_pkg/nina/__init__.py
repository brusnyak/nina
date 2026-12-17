"""Nina standalone autonomous agent package."""
from __future__ import annotations

import subprocess
from pathlib import Path

__version__ = "0.4.1"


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
    display = f"{__version__} ({commit})" if commit else __version__
    return {
        "version": __version__,
        "commit": commit,
        "display": display,
        "repo_root": str(repo) if repo else "",
    }

