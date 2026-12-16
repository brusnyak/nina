# Nina ☤

**Nina** is a standalone Python autonomous engineering agent. Single-tenant, BYOK, no lock-in.

Run it on your hardware, point it at your project, and it plans, reads, patches, verifies, and rolls back its own edits — with a reviewer gate on every mutation and a temporal vault that remembers what worked.

```
Nina · dev
provider=nim · model=auto (chat-filtered) · facts=1 · rules=4 · /help
──────────────────────────────────────────────────────────────────────
```

## What it is

| Capability | What it does |
|---|---|
| **BYOK multi-provider** | NVIDIA NIM (auto-discovered Nemotron chat models), Gemini, OpenRouter, or any OpenAI-compatible endpoint. Secrets live in `~/.nina/.env` (chmod 600), never in `config.yaml`. |
| **VOC metareasoning router** | Routes each turn between `skill_direct`, `bounded_tactical`, and `deep_escalation` based on complexity, mutation risk, skill match, and historical failure rate. |
| **Elastic Budgeted Org** | Decomposes multi-domain goals into scoped `Planner`/`Engineer`/`Researcher`/`Reviewer` tickets with hard token budgets and a reviewer gate before mutation. |
| **Temporal SQLite + FTS5 vault** | `~/.nina/vault.db` stores superseding facts, active rules, procedural skills, episodes, evolution proposals, watchers, and EVI logs. |
| **Verified self-development** | Path-confined reads/patches/writes, allowlisted commands (`python3`, `pytest`, `git`, `pip`), mandatory `compileall` + unit-test verification, snapshot + automatic rollback on failure. **Git commit-to-feature-branch** (`git_commit` tool, never `main`/`master`, never pushes). |
| **Code intelligence** | `fs_symbols` AST-based symbol index (functions, classes, methods with line numbers) for precise code navigation instead of grep-only edits. |
| **Issue → task pipeline** | `github_ingest_issues` fetches open GitHub issues and shapes them into Elastic Budgeted Org ticket specs for `delegate_org_tickets`, so nina can pick up real issues and self-dev them. |
| **Proactive EVI daemon** | Computes Expected Value of Information across local repo checks and GitHub releases/commits; optionally dispatches alerts to Telegram. |
| **Self-update** | `nina update` pulls via `git pull --ff-only` or a signed zipball, syntax-verifies (`compileall`) before overwriting, and never touches your secrets. |

## Personality

Nina speaks like an engineer to an engineer: terse, direct, no filler. A one-line question gets a one-line answer. Finished work gets a short report of what changed, what's verified, and what's left — never a replay of the process. No "Great question," no restating the request, no narrating tool calls you can see. Plain claims over adjectives; when unsure, she says so plainly.

## Install

### Recommended — pipx (isolated, one command)

```bash
pipx install "git+https://github.com/brusnyak/nina.git"
nina setup          # pick provider, paste API key -> ~/.nina/.env
nina doctor         # verify provider, key, self-checks
nina                # start interactive CLI
```

### Alternative — uv

```bash
uv tool install "git+https://github.com/brusnyak/nina.git"
nina setup && nina doctor && nina
```

### Alternative — install.sh (from a local clone)

```bash
git clone https://github.com/brusnyak/nina.git
cd nina
bash install.sh
```

**What `install.sh` does:** validates Python 3.11+, creates an isolated venv at `~/.nina/venv`, installs `nina-agent[tui]`, and symlinks `~/.local/bin/nina`. No `curl | bash` of remote code by default.

> ⚠️ The README's older `npx`/`npm` launcher and remote `curl -fsSL ... \| bash install.sh` options reference a `npm/` layout that does not ship in the published `nina-agent` package. Use pipx or `uv tool install` instead.

## First run

```bash
# 1. Configure provider + API key (key stored in ~/.nina/.env, chmod 600)
nina setup

# 2. Verify provider discovery, live chat ping, and Python self-checks
nina doctor

# 3. Run unit tests + live tool-calling smoke test
nina test --live

# 4. Run a proactive EVI watcher sweep, or the continuous daemon
nina pulse
nina daemon --interval 300

# 5. Start the interactive REPL
nina
```

## Working against a project (not your home dir)

```bash
export NINA_WORKDIR=/path/to/your/project
nina --workdir /path/to/your/project
```

`nina doctor` scopes `compileall` + `pytest` to the Nina package directory — it never scans your whole home tree.

## Security

**Threat model:** Nina is a single-tenant personal agent. The only real security boundary is the OS (user account / container / sandbox). In-process heuristics (allowlists, approval gate, secret redaction) prevent accidents, not determined attackers. If you feed Nina untrusted web content or inbound messages, run her under whole-process isolation (Docker / OpenShell / container), not the default local backend.

**Before you paste an API key:**

1. Use a key you can rotate/revoke — don't use a primary account key if avoidable.
2. `nina setup` writes it to `~/.nina/.env` with mode `0o600`. Verify after setup: `ls -la ~/.nina/.env`.
3. `doctor` masks all known secret env keys (`NVIDIA_API_KEY`, `GEMINI_API_KEY`, `OPENROUTER_API_KEY`, `TELEGRAM_BOT_TOKEN`, `GITHUB_TOKEN`, …) in error output.
4. `run_command` allowlists only `python3`, `pytest`, `git`, `pip`; blocks `-c`, shell metacharacters, destructive git subcommands, and `pip install`. `pip` is read-only (`list`/`show`/`check`).
5. `web_fetch` blocks localhost/private IP resolution, including on HTTP redirects (SSRF guard).
6. `update` rejects zipball members that escape the staging directory (zip-slip guard) and syntax-verifies before overwriting.

**Secrets resolution precedence:** shell env `>` `~/.nina/.env` `>` workspace `.env`. `.env` and `.env.*` are never readable through Nina's file tools and are excluded from git (`.gitignore`).

```
# ~/.nina/.env (chmod 600, never committed)
NVIDIA_API_KEY=...
GEMINI_API_KEY=...
OPENROUTER_API_KEY=...
TELEGRAM_BOT_TOKEN=...
```

## Documentation

- `CRUSH.md` — dev rules, self-dev safety, personality (Jarvis), command allowlist
- `docs/architecture/system.md` — system architecture, tool categories, security boundaries, data flow
- `docs/personality/jarvis.md` — Jarvis vs Ultron vs Friday, vault rules, system prompt persona
- `docs/self-dev/safety.md` — self-development safety constraints, breakout hardening, evals
- `docs/shipable/checklist.md` — shipable-without-babysitting checklist, reliability definition, observability
- `nina_CLI_SCOPE.md` — CLI fix scope & plan (historical)

## Working with nina

```bash
export NINA_WORKDIR=/path/to/your/project
nina --workdir /path/to/your/project
```

Give nina tasks via `nina chat` (interactive) or `nina -p "<prompt>"` (non-interactive). She will read, patch, run `compileall`+`pytest`, roll back on red, and commit to a feature branch (never `main`, never push). You review via `git diff`/`git log` and merge when ready.

### Self-development (nina developing nina)

Set `NINA_WORKDIR` to nina's own repo and give her tasks like:

- "Add unit tests for `fs_symbols` in `nina_pkg/tests/test_tools_and_kernel.py`, run checks, commit to `feature/nina-tests`."
- "Fix the post-tool synthesis in `kernel.py` so it never returns 'Completed.', verify, commit to `feature/kernel-fix`."

Constraints: read-first, exact-match patch, compileall+pytest gate, auto-rollback on red, single feature branch, never `main`, never push. Human approval required to merge to `main`.

## Contributing

- Security reports: please open privately via GitHub Security Advisories, not public issues.
- All dependencies in `pyproject.toml` are exact-pinned (no ranges) to avoid supply-chain surprises.
- Run `pytest nina_pkg/tests/` before submitting changes.

## License

MIT — see `LICENSE`.
