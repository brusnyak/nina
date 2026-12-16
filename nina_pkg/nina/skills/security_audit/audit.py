"""Read-only operational security audit for a Nina installation."""
from __future__ import annotations

import shutil
import stat
from pathlib import Path
from typing import Any

from nina.config import get_config_path, get_env_path, load_config


def run_audit(workdir: Path | None = None) -> list[dict[str, str]]:
    """Inspect local Nina home, secret file permissions, executable path, and workdir hygiene."""
    findings: list[dict[str, str]] = []
    cfg = load_config()
    cfg_path = get_config_path()
    env_path = get_env_path()
    target_workdir = (workdir or cfg.resolved_workdir()).resolve()

    if env_path.exists():
        mode = stat.S_IMODE(env_path.stat().st_mode)
        if mode != 0o600:
            findings.append(
                {
                    "severity": "HIGH",
                    "title": "env_permissions",
                    "detail": f"{env_path} has mode {oct(mode)}, expected 0o600.",
                    "remediation": f"Run: chmod 600 {env_path}",
                }
            )
    else:
        findings.append(
            {
                "severity": "MEDIUM",
                "title": "env_missing",
                "detail": f"{env_path} does not exist yet (using process env or workspace .env).",
                "remediation": "Run `nina setup` to store BYOK secrets in ~/.nina/.env (0o600).",
            }
        )

    nina_bin = shutil.which("nina")
    if not nina_bin:
        findings.append(
            {
                "severity": "MEDIUM",
                "title": "nina_symlink",
                "detail": "`nina` binary is not currently on PATH.",
                "remediation": "Install with `pipx install -e ./nina_pkg[all]` or add ~/.local/bin to PATH.",
            }
        )
    elif "/uv/tools/nina/" in nina_bin:
        findings.append(
            {
                "severity": "HIGH",
                "title": "nina_symlink",
                "detail": f"`nina` resolves to a uv tool path ({nina_bin}) which may be stale.",
                "remediation": "Remove the stale symlink and reinstall via pipx.",
            }
        )

    if target_workdir.exists() and target_workdir.is_dir():
        exposed = [
            p.name
            for p in target_workdir.iterdir()
            if p.is_file() and (p.name == ".env" or p.name.startswith(".env.")) and p.name != ".env.example"
        ]
        if exposed:
            findings.append(
                {
                    "severity": "MEDIUM",
                    "title": "workdir_env",
                    "detail": f"Workspace {target_workdir} contains {', '.join(sorted(exposed))}.",
                    "remediation": "Move secrets into ~/.nina/.env (0o600) or keep .env untracked.",
                }
            )

        gitignore = target_workdir / ".gitignore"
        if (target_workdir / ".git").exists() and gitignore.exists():
            gi_text = gitignore.read_text(encoding="utf-8", errors="replace")
            if ".env" not in gi_text or ".env.*" not in gi_text:
                findings.append(
                    {
                        "severity": "HIGH",
                        "title": "gitignore_excludes_env",
                        "detail": f"{gitignore} does not exclude both .env and .env.*.",
                        "remediation": "Add `.env` and `.env.*` (with `!.env.example`) to .gitignore.",
                    }
                )

    if cfg_path.exists() and not cfg.update_source.strip():
        findings.append(
            {
                "severity": "LOW",
                "title": "update_source_unset",
                "detail": "sync.update_source is unset in config.yaml (defaults to PyPI stable).",
                "remediation": "Set sync.update_source if tracking a git fork.",
            }
        )

    if not findings:
        findings.append(
            {
                "severity": "OK",
                "title": "all_checks_passed",
                "detail": "Secret permissions, executable resolution, and workdir hygiene passed.",
                "remediation": "None",
            }
        )

    return findings
