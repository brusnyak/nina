# Nina ☤

**Nina** is a standalone Python autonomous engineering agent. Single-tenant, BYOK, no lock-in.

Run it on your hardware, point it at your project, and it plans, reads, patches, verifies, and rolls back its own edits — with a reviewer gate on every mutation and a temporal vault that remembers what worked.

> **Runtime status (19 Dec 2026)** — All surfaces (CLI, Web UI via `nina.bridge`, daemon, gateway webhooks, and Telegram) run on the unified `nina.core` (14 files, 1,168 lines) + `nina.agent` runtime. `nina/legacy/` has been retired. [Phase A gate results](docs/specs/core-bench-results.md) · [Parity & gap audit](docs/research/nina-opencode-claudecode-parity.md).

```
Nina · dev
provider=nim · model=auto (measured routing) · facts=1 · rules=4 · /help
──────────────────────────────────────────────────────────────────────
```

## What it is

| Capability | What it does |
|---|---|
| **Slim adaptive core (`nina.core`)** | 1,168-line model-agnostic harness with adaptive weak/mid/strong tiers, optional pre-tool planner, repeat/alternation/no-progress/stall guards, auto-checks with bounded repair rounds, untrusted test protection, and cheap synthesis wrap-up. |
| **BYOK multi-provider** | NVIDIA NIM (`NIM_1..NIM_6` key pool with 429 cooldown rotation), Gemini, OpenRouter, LiteLLM, Anthropic, or any OpenAI-compatible endpoint. Secrets live in `~/.nina/.env` (chmod 600), never in `config.yaml`. |
| **Measured model routing** | Per-task routing (`chat / explain / edit / fix / plan`) backed by observed pass rates, token counts, and latencies in `~/.nina/models.json`. |
| **Temporal SQLite + FTS5 vault** | `~/.nina/vault.db` stores superseding facts, active rules, procedural skills, episodes, evolution proposals, watchers, EVI logs with adaptive `act`/`dismiss` feedback bias, and hybrid FTS5 + vector knowledge chunks. |
| **Eval-gated durable goals (`GoalStore`)** | `~/.nina/goals.db` tracks owner and intake-proposed goals with external `cmd:` acceptance verification against clean file snapshots and strict daily token budgets. |
| **Dev tooling & subagents (`nina.agent`)** | Atomic `fs_multi_patch` with post-edit JSON/JS syntax diagnostics, session-scoped `todo_read`/`todo_write`, native in-process `explore`/`worker` subagents with rollback-on-gate-failure and background `task_output`/`task_stop`, `web_research` multi-page search + citation fetch, and executable GitHub/Ollama/Slack connectors. |
| **Verified self-development** | Path-confined reads/patches/writes, allowlisted multi-language commands (`python3`, `pytest`, `git`, `pip`, `node`, `npm`, `npx`, `tsc`, `eslint`, `vite`, `ruff`, `mypy`, `cargo`, `go`, `make`, `gh`, `uv`, `uvx`), auto-detected project checks, syntax regression blocking, interactive REPL `/approve [auto|prompt|plan]`, checkpoint rollback, and `nina approve-merge` human gate (never commits or pushes directly to `main`/`master`). |
| **Dual proactive daemon & Telegram** | Always-on Expected Value of Information (EVI) watcher sweeps (including `workspace_drift` scanning) with adaptive feedback calibration paired with bounded idle goal cycles; Telegram bot bridge with allowlists (`TELEGRAM_ALLOWED_CHAT_IDS`) and inline action buttons. |
| **Web Workspace UI** | React + Express server (`server.ts`, port `3000`) backed by `python3 -m nina.bridge`: live SSE core trace drawer, model & approval selectors, Durable Goals & Intake queue, EVI `act`/`mute` feedback controls, Persona Editor, Daily Digest & Runway, and Measured Model Matrix. |
| **Self-update** | `nina update` upgrades cleanly via npm (`npm install -g nina-agent`), local git checkout, or `pipx` and verifies `nina --version` afterward. |

## Personality

Nina speaks like an engineer to an engineer: terse, direct, no filler. A one-line question gets a one-line answer. Finished work gets a short report of what changed, what's verified, and what's left — never a replay of the process. Plain claims over adjectives; when unsure, she says so plainly.

## Install & Update (macOS / Linux / VPS)

### Recommended (`npm`, just like OpenCode / Claude Code)

```bash
npm install -g nina-agent   # installs `nina` binary, auto-syncs ~/.nina/venv
nina setup                  # pick provider, paste API key -> ~/.nina/.env (chmod 600)
nina doctor                 # verify provider, live chat ping, unit tests, GitHub, Telegram
nina                        # start Nina in the terminal (native scrollback)
nina -p "Summarize this repository"  # run one turn and exit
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
# CLI diagnostics & live provider verification
nina doctor
nina test --live

# Non-interactive task or interactive REPL
export NINA_WORKDIR=/path/to/your/project
nina -p "Run security audit and summarize findings"
nina

# Durable goals & idle intake supervisor
nina goal add "Fix parser edge case" --acceptance "cmd: python3 -m unittest discover -s tests"
nina goal proposals
nina idle --once

# Human-approved merge gate for a verified self-dev branch
nina approve-merge feature/my-change

# Proactive EVI watcher sweep or continuous dual daemon
nina pulse
nina daemon --interval 300

# Standalone Telegram bot bridge (set TELEGRAM_BOT_TOKEN & TELEGRAM_ALLOWED_CHAT_IDS)
nina telegram
```

### Custom Web Workspace UI (Port 3000)

```bash
npm install
npm run dev         # dev mode (Vite + Express on http://localhost:3000)
# For VPS / production:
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
- `docs/architecture/system.md` — unified `nina.core` + `nina.agent` module layout, model routing, and safety boundaries
- `docs/runway/RUNWAY.md` — execution roadmap and development process
- `docs/self-dev/safety.md` — self-development safety constraints, breakout hardening, evals
- `docs/personality/jarvis.md` — Jarvis persona, vault rules, system prompt voice
- `docs/specs/core-bench-results.md` — Phase A gate benchmarks and token telemetry
- `docs/archive/` — historical handoff notes and superseded milestone plans
- `CRUSH.md` — dev rules, self-dev safety, command allowlist

## Verification

```bash
PYTHONPATH=nina_pkg python3 -m unittest discover -s nina_pkg/tests -v
PYTHONPATH=nina_pkg python3 -m unittest discover -s nina_pkg/nina/evals -v
node --test npm/test/nina.test.mjs
```

## License

MIT — see `LICENSE`.
