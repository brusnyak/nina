# Nina ☤

**Nina** is a standalone Python autonomous engineering agent. Single-tenant, BYOK, no lock-in.

Run it on your hardware, point it at your project, and it plans, reads, patches, verifies, and rolls back its own edits — with a reviewer gate on every mutation and a temporal vault that remembers what worked.

> **Runtime status (18 Dec 2026)** — `nina` opens the inline, themed terminal session. `nina -p` runs one turn. Both use the core runtime in `nina_pkg/nina/core/`. Older scripts can still use `nina chat`. `--legacy` selects the old kernel and `--tui` opens its full-screen interface. VOC, Elastic Org, vault, daemon and Telegram still use legacy modules pending Phase C. [Phase A gate results](docs/specs/core-bench-results.md).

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
| **Skills loader (`SKILL.md`)** | Auto-discovers `nina/skills/*/SKILL.md` bundles into the Vault (including `security_audit` and `ai-session-audit`) and injects matched procedures directly into the system prompt. |
| **External app client (`external_call`)** | Calls user-configured stdio MCP servers, local HTTP APIs, and CLI apps from `~/.nina/config.yaml` (`mcp_servers` / `external_apps`) without exposing Nina as an open server. |
| **Proactive EVI daemon & Telegram** | Computes Expected Value of Information across local checks, GitHub, and web topics; dispatches alerts with inline action buttons (`Run Pulse`, `Acknowledge`), chat allowlists (`TELEGRAM_ALLOWED_CHAT_IDS`), and slash commands. |
| **Custom Web Workspace UI** | Optional lightweight React + Express server (`server.ts`, port `3000`) backed directly by `python3 -m nina.bridge` for Overview, Agent Console, Vault & Skills, EVI Pulse, and Diagnostics. |
| **Self-update** | `nina update` upgrades cleanly via npm (`npm install -g nina-agent`), local git checkout, or `pipx`, using an OpenCode-style step UI and verifying `nina --version` afterward. |
| **Interactive TUI & Web Terminal** | Legacy full-screen Lingonberry Day/Night/Warm TUI (`nina --tui`: `F2` theme toggle, `F1` help, live `/` command suggestions, real-time tool target streaming, `Ctrl+C` cancellation with rollback) + SSE-streamed React web terminal. |

## Personality

Nina speaks like an engineer to an engineer: terse, direct, no filler. A one-line question gets a one-line answer. Finished work gets a short report of what changed, what's verified, and what's left — never a replay of the process. Plain claims over adjectives; when unsure, she says so plainly.

## Install & Update (macOS / Linux / VPS)

### Recommended (`npm`, just like OpenCode / Claude Code)

```bash
npm install -g nina-agent   # installs `nina` binary, auto-syncs ~/.nina/venv[tui]
nina setup                  # pick provider, paste API key -> ~/.nina/.env (chmod 600)
nina doctor                 # verify provider, live chat ping, unit tests, GitHub, Telegram
nina                        # start Nina in the terminal (native scrollback)
nina -p "Summarize this repository"  # run one turn and exit
nina --tui                  # opt-in legacy full-screen TUI
```

Upgrade anytime with:

```bash
nina update                 # auto-detects npm / git checkout / pipx (or `--method npm`)
```

> **Releasing via GitHub Actions:** Pushing a semver tag (`git tag v0.4.2 && git push origin v0.4.2`) runs all tests, bundles `nina_pkg` into the npm tarball, publishes to npm (using `NPM_TOKEN` repository secret), creates a GitHub Release, and publishes to PyPI (if `PYPI_API_TOKEN` is set).

### From a local git clone (`bash install.sh` / `pipx`)

```bash
git clone https://github.com/brusnyak/nina.git
cd nina
bash install.sh     # detects ./nina_pkg, creates ~/.nina/venv, links ~/.local/bin/nina
# or: pipx install -e "./nina_pkg[all]"
```

## Running Commands & Services

```bash
# CLI diagnostics & live NVIDIA NIM verification
nina doctor
nina test --live

# Non-interactive task or interactive REPL
export NINA_WORKDIR=/path/to/your/project
nina -p "Run security audit and summarize findings"
nina

# Human-approved merge gate for a verified self-dev branch
nina approve-merge feature/my-change

# Proactive EVI watcher sweep or continuous daemon
nina pulse
nina daemon --interval 300

# Standalone Telegram bot bridge (set TELEGRAM_BOT_TOKEN & TELEGRAM_ALLOWED_CHAT_IDS)
nina telegram
```

### Custom Web Workspace UI (Port 3000)

```bash
npm install
npm run dev         # dev mode (Vite + Express on http://localhost:3000)
# For Oracle VPS production:
npm run build && NODE_ENV=production npm start
```

Service templates for macOS (`launchd` under `deploy/launchd/`) and Oracle Linux / Ubuntu (`systemd` under `deploy/systemd/`), plus `deploy/config.example.yaml` for connecting local MCP/HTTP/CLI apps via `external_call`, are included in `deploy/`.

## Security

**Threat model:** Nina is a single-tenant personal agent. In-process confinement (path confinement, command allowlist, `NINA_NO_NET=1` offline toggle, secret env scrubbing from subprocesses, single-feature-branch commits, human `approve-merge` gate, secret redaction) prevents accidents; run under an OS-level sandbox (`sandbox-exec`, `bwrap`, or container) if processing untrusted inputs.

**Secrets resolution precedence:** shell env `>` `~/.nina/.env` `>` workspace `.env`. `.env` and `.env.*` (except `.env.example`) are blocked from Nina's file/command tools and excluded from git (`.gitignore`).

```bash
# ~/.nina/.env (chmod 600, never committed)
NVIDIA_API_KEY=...
GEMINI_API_KEY=...
OPENROUTER_API_KEY=...
TELEGRAM_BOT_TOKEN=...
TELEGRAM_ALLOWED_CHAT_IDS=123456789
```

## Documentation

- `docs/VISION.md` — product vision, final-state architecture (harness + agent), research evidence and status
- `docs/research/agent-architecture-research.md` — primary-source research notes (pi, Google, Mira, Instinct, Muse, FreeHand, Scaffold Effect)
- `docs/runway/RUNWAY.md` — single execution roadmap (stages, phases, process)
- `docs/specs/nina-core.md` — small-core spec and retire-old-kernel gate (PASSED 18 Dec 2026)
- `docs/specs/core-bench-results.md` — gate results on both models, token check, judge notes
- `CRUSH.md` — dev rules, self-dev safety, personality (Jarvis), command allowlist
- `docs/architecture/system.md` — current vs target system architecture, modules, model system, safety boundaries
- `docs/personality/jarvis.md` — Jarvis vs Ultron vs Friday, vault rules, system prompt persona
- `docs/self-dev/safety.md` — self-development safety constraints, breakout hardening, evals
- `docs/shipable/checklist.md` — reliability contract, current coverage, and remaining gaps

## Verification

```bash
PYTHONPATH=nina_pkg python3 -m unittest discover -s nina_pkg/tests -v
PYTHONPATH=nina_pkg python3 -m unittest discover -s nina_pkg/nina/evals -v
node --test npm/test/nina.test.mjs
```

## License

MIT — see `LICENSE`.
