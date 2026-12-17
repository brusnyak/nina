# Nina System Architecture

**nina** is a standalone Python autonomous engineering agent. Single-tenant, BYOK, no lock-in. Runs on your hardware, points at your project, plans, reads, patches, verifies, and rolls back its own edits — with a reviewer gate on every mutation and a temporal vault that remembers what worked.

## Core modules (`nina_pkg/nina/`)

| Module | Responsibility |
|---|---|
| `kernel.py` | Agent run loop: tool orchestration, verification gate, auto-rollback, multi-step dev (read → analyze → patch → verify → commit) |
| `tools.py` | Scoped self-development toolset: fs_read/fs_write/fs_patch/fs_glob/fs_grep/fs_symbols, run_command, run_checks, rollback_edits, vault_query, vault_upsert_fact, propose_evolution, github_inspect, github_ingest_issues, web_search, web_fetch, delegate_org_tickets, git_commit |
| `config.py` | BYOK config (`~/.nina/.env` secrets + `~/.nina/config.yaml` routing), secret redaction, provider defaults |
| `providers.py` | Multi-provider BYOK chat (NVIDIA NIM, Gemini, OpenRouter, OpenAI-compatible), live model discovery |
| `vault.py` | SQLite + FTS5 temporal knowledge: facts, rules, skills, episodes, proposals, messages, org_runs/tickets, watchers, EVI logs |
| `voc.py` | VOC metareasoning router: routes each turn between skill_direct, bounded_tactical, deep_escalation |
| `org.py` | Elastic Budgeted Org: Planner/Engineer/Researcher/Reviewer tickets with hard token budgets + Reviewer Gate |
| `daemon.py` | Proactive EVI watcher daemon: local checks + GitHub releases/commits, Telegram alerts |
| `cli.py` | Interactive CLI (setup, model, doctor, test, pulse, daemon, telegram, theme, update, TUI/REPL launcher) |
| `tui.py` | Full-screen `prompt_toolkit` TUI with thread-safe `call_soon_threadsafe` streaming, live `/` command drawer, welcome guide, markdown rendering, and `Ctrl+C` rollback |
| `theme.py` | Unified Lingonberry Night / Day / Warm palettes (`prompt_toolkit` + 24-bit ANSI) |
| `presenter.py` | Universal turn & tool-line formatting (`name + target + duration`) across CLI, TUI, Web, and Telegram |
| `bridge.py` | JSON & NDJSON `--stream` bridge entrypoint for external UIs/servers (turn, slash, doctor, test, pulse, state) |
| `updater.py` | OpenCode-style self-update supporting npm, local git checkouts, pipx (with remote SHA check), and zipballs |
| `telegram_bridge.py` | Telegram Bot API long-poller with approve/reject callbacks for evolution proposals |

## Tool categories

**Read tools** (parallel-safe): `fs_glob`, `fs_read`, `fs_grep`, `fs_symbols`, `vault_query`, `github_inspect`, `github_ingest_issues`, `web_search`, `web_fetch`

**Write tools** (serial, snapshot-before-write): `fs_write`, `fs_patch`, `rollback_edits`, `vault_upsert_fact`, `propose_evolution`

**Verification tools**: `run_checks` (compileall + pytest)

**Org tools**: `delegate_org_tickets`

**Git tools**: `git_commit` (feature branches only, never main/master, never push)

## Security boundaries

- Path confinement: `resolve_safe_path` rejects absolute paths, `..` escapes, escaping symlinks, `.env`/`.git` reads
- Command allowlist: `python3`, `pytest`, `git`, `pip` (read-only pip); blocks `python -c`, `pip install`, shell metacharacters, destructive git subcommands
- Secret redaction: `mask_secrets` redacts known secret env keys in error output
- SSRF guard: `web_fetch` blocks localhost/private IP resolution, including on redirects
- `git_commit` refuses `main`/`master`/`head`; no `git push` tool exists; push is blocked in `run_command`
- Confinement is process-level, not OS-level — no container/seccomp yet (see self-dev safety)

## Data flow per turn

1. VOC router computes tier (skill_direct / bounded_tactical / deep_escalation) and model
2. System prompt built from vault rules + active facts + nina's own module documentation
3. Chat completion with tool declarations; model may issue parallel reads + serial writes
4. Tool results appended as `role: tool` messages; loop continues until model makes no tool calls
5. Mandatory verification gate if files mutated and unverified: compileall + pytest
6. Auto-rollback on red; final content from model's answer
7. Episode logged to vault with goal, tools used, verified flag, tokens, duration
