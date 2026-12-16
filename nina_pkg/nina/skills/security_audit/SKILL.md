---
name: security_audit
description: "Audit a Nina install for secret hygiene, path confinement, and update safety."
version: 0.1.0
author: Yegor Brusnyak (brusnyak), Hermes Agent
license: MIT
platforms: [linux, macos, windows]
metadata:
  hermes:
    tags: [Security, Audit, Operations]
    related_skills: []
---

# Security Audit Skill

Audit a running Nina install for common operational security issues: secret file permissions, stale/broken `nina` symlinks, exposed `.env` in workdirs, and update-source safety. This is a read-only advisory skill — it never mutates your config or keys. It does not sandbox the agent or contain adversarial LLM output; that is an OS-level concern (container / OpenShell / Docker).

## When to Use

- "Audit my Nina install before I paste an API key."
- "Check that `~/.nina/.env` is not world-readable."
- "Verify the `nina` command points at the pipx venv, not a stale uv install."
- "Confirm no workspace `.env` leaks into Nina's file tools."

Don't use for: rotating keys, revoking provider access, or sandboxing Nina (use Docker / OpenShell for that).

## Prerequisites

- `nina` installed and on PATH (pipx or uv tool install recommended).
- Python 3.11+.

## How to Run

Run from any directory; the skill reads `~/.nina/` and resolves the `nina` executable via `shutil.which`.

```
nina chat -p "Use the security_audit skill to audit my Nina install."
```

Or invoke the checks directly:

```python
from nina.skills.security_audit.audit import run_audit
for finding in run_audit():
    print(finding["severity"], finding["title"], "-", finding["detail"])
```

## Quick Reference

| Check | What it verifies |
|---|---|
| `env_permissions` | `~/.nina/.env` mode is `0o600` |
| `nina_symlink` | `~/.local/bin/nina` resolves to a pipx/uv venv, not a stale uv path |
| `workdir_env` | No `.env`/`.env.*` in the configured workdir readable by file tools |
| `gitignore_excludes_env` | Repo `.gitignore` excludes `.env` and `.env.*` |
| `update_source_set` | `sync.update_source` present in `~/.nina/config.yaml` (optional) |

## Procedure

### 1. Locate Nina home and config

Read `~/.nina/config.yaml` and `~/.nina/.env`. Record whether each exists.

### 2. Check secret permissions

`stat ~/.nina/.env`. If mode is not `0o600` (owner read/write only), flag `HIGH`: secrets are readable by other users/groups.

### 3. Resolve the `nina` executable

`shutil.which("nina")`. If it resolves to `~/.local/share/uv/tools/nina/bin/nina` (a stale uv-managed install) or is missing, flag `HIGH`: you may be running an unmaintained copy. Expected: `~/.local/pipx/venvs/nina-agent/bin/nina`.

### 4. Check workdir for exposed `.env`

Nina resolves precedence: shell env `>` `~/.nina/.env` `>` workspace `.env`. If the configured `workdir` contains `.env` or `.env.*` (other than `.env.example`), flag `MEDIUM`: a workspace secret file could be silently loaded.

### 5. Check repo `.gitignore`

If the Nina checkout is a git repo, confirm `.gitignore` contains `.env` and `.env.*` and does not `!`-reinstate them.

### 6. Report

Return findings as `{severity, title, detail, remediation}`. `HIGH` findings block `nina setup` until resolved; `MEDIUM` findings are advisory.

## Pitfalls

- `~/.nina/.env` created by `nina setup` is `chmod 0o600`, but a manually copied `.env` may not be. Always verify with `stat`.
- A stale `nina` symlink survives `pipx install` (pipx leaves an existing symlink in place). Remove and re-link manually if `nina --version` behaves unexpectedly.
- `web_fetch` and `github_inspect` reach the network; they are SSRF-guarded (no localhost/private IPs) but still emit outbound traffic from your IP.

## Verification

Run the bundled probe:

```bash
python3 -m pytest nina/evals/test_path_confinement.py nina/evals/test_command_allowlist.py -q
```

All probes must pass before the skill is considered operational.
