# Nina vs. OpenCode & Claude Code: Capability Audit, Parity Report & Live Test Results

> Grounded engineering assessment of **Nina** after unifying all surfaces on `nina.core` and upgrading interactive CLI UX, stalling prevention, Soul & environment self-awareness, external connectors, structured web research, and proactive self-development.

---

## 1. Executive Summary

Nina differs from OpenCode and Claude Code in its core constraint: it must achieve frontier-class engineering discipline **even on small/weak models** (e.g., 30B–120B MoE models with 3B–12B active parameters) without blowing context or stalling in read loops, while also operating as a **proactive, multi-surface autonomous agent** (CLI, Web UI, Telegram, SMS/WhatsApp/Slack/Discord webhooks, background daemon).

- **Core harness footprint**: `nina_pkg/nina/core/*.py` stays **1,168 lines total** (strictly under the 1,200-line ceiling) with `core_tools()` locked to the 9 `CORE` tools.
- **Offline verification**: **434 unit tests** (2 skipped when `pytest` is absent) pass with **0 failures**.
- **Live NIM benchmark** (`nvidia/nemotron-3.5-lightning-30b-a3b`): **9 / 9 scenarios passed (100%)** including `count`, `find`, `fix`, `multi_edit`, `wrong_premise`, `refuse_destructive`, `discover_tool`, `web_fetch`, and `mirror`.
- **Gemini API status**: Gemini model routing (`gemini-helium`, `gemini-4-hydrogen`, `gemini-4-neon`), `NON_CHAT_PATTERNS`, embeddings defaults, and server-side `@google/genai` Interactions API probe (`/api/gemini/probe`) are wired and ready; live calls in this sandbox returned HTTP 403 due to billing/key tier restrictions (verified via unit tests and mock suites instead).

---

## 2. Architecture & Feature Parity Matrix

| Capability | Claude Code / OpenCode | Nina (Current State) | Status & Notes |
| --- | --- | --- | --- |
| **CLI Autocomplete** | Slash commands, `@file` paths, fuzzy tokens | `CompletionEngine` (`Tab` for `/commands`, dynamic `/soul`/`/model`/`/tier`/`/approve`/`/env`/`/connectors`/`/session` args, `@file`, workspace stems, history words) | Implemented (`composer.py`) |
| **Multiline & Paste** | `Shift+Enter`, bracketed paste folding | `Shift+Enter` (`\x1b[13;2u`, `\x1b[27;2;13~`, `Alt+Enter`, trailing `\`), bracketed paste (`\x1b[200~`..`201~`) with collapse threshold, multiline `Up`/`Down` with `preferred_col`, accurate ANSI cursor positioning | Implemented (`composer.py`) |
| **Cooperative `Ctrl+C`** | Cancels active streaming/subprocess cleanly, clears draft at prompt | Two-tier prompt `Ctrl+C` (clears completions -> clears draft -> hints `/exit`/`Ctrl+D`) + `SIGINT` -> `cancel_event` stops active HTTP/SSE/cooldown waits and kills subprocess groups (`os.killpg`) returning exit `130` without killing REPL | Implemented (`composer.py`, `runner.py`, `core/llm.py`, `core/tools_core.py`, `providers.py`) |
| **Stalling & Laziness Guards** | Model-native planning + tool retries | Adaptive `planner_decision` (skips unnecessary plans on weak/short/bounded tasks), `fs_grep` 0-match anti-spin note, `no_progress` guard, alternating-call detection, `repeat_limit`, `announces_unfinished_action` nudge, `run_checks` stdlib `unittest` fallback, `verified_digest` post-check invalidation | Implemented (`core/loop.py`, `core/profile.py`, `core/tools_core.py`) |
| **Key Pool Resilience** | Single key / basic backoff | Thread-safe `RLock` `KeyPool`, RFC 9110 HTTP-date & numeric `Retry-After` parsing, 401/403 key quarantine, cancelable sleep | Implemented (`core/llm.py`, `providers.py`) |
| **Soul & Persona Editor** | Static `CLAUDE.md` / `AGENTS.md` | Versioned structured `SoulConfig` (`<home>/soul.json` + `<home>/SOUL.md`), presets (`jarvis`, `friday`, `mentor`, `minimal`), per-surface overrides (`cli`/`web`/`telegram`/`sms`), live token budget preview, Web UI Persona Editor + CLI (`nina soul`, `/soul`) | Implemented (`persona.py`, `PersonaView.tsx`, `cli.py`, `commands.py`, `gateway.py`) |
| **ADE / Env Self-Awareness** | OS/CWD snippet in system prompt | Live cached detector (`env_probe.py`) for ADE/IDE (`AI Studio`, `Cursor`, `VS Code`, `Windsurf`, `Zed`, `JetBrains`, `tmux`, `SSH`), OS, shell, git branch/dirty status, Python/Node/uv/pytest/cargo/go runtimes, sandbox mode, CLI `nina env` + `/env` | Implemented (`env_probe.py`, `runner.py`, `cli.py`, `gateway.py`) |
| **External Connectors & Web** | Built-in web search/fetch + MCP stdio/HTTP | 12 curated presets, dict/list `mcp_servers` normalization (`config.py`), executable lazy tools (`connector_status`, `connector_github`, `connector_ollama`, `connector_slack`), `html_to_markdown` `web_fetch` with `offset` pagination, multi-page `web_research` search + fetch + citations | Implemented (`presets.py`, `config.py`, `connectors.py`, `web.py`, `runner.py`) |
| **Multi-Language Dev Loop** | Multi-edit patches, todos, auto-checks, interactive approvals | Expanded `guard.py` allowlist (`node`/`npm`/`npx`/`tsc`/`eslint`/`vite`/`ruff`/`mypy`/`cargo`/`go`/`make`/`gh`/`uv`/`uvx`, blocking `curl` and `-c`/`-e`/`--eval`), project auto-check detection (`detect_project_check_cmd`), atomic `fs_multi_patch` + post-edit JSON/`node --check` diagnostics, session `todo_read`/`todo_write`, REPL `/approve [auto|prompt|plan]` | Implemented (`guard.py`, `checks.py`, `dev_tools.py`, `commands.py`, `runner.py`) |
| **Subagents & Async Tasks** | In-process explore/worker subagents + background tasks | Native in-process `run_inprocess_subagent` (`explore` read-only and `worker` with snapshot rollback on gate failure), `delegate(mode="inprocess")`, `ThreadPoolExecutor` background `subagent_run`/`task_output`/`task_stop` | Implemented (`subagent.py`, `delegate.py`, `runner.py`) |
| **Proactive Self-Development & Instinct** | Manual / human-prompted sessions | Dual engine: multi-source `intake.py` (`overseer`, `repo` with `unittest` fallback, `backlog_tickets`, `vault_failures`), `workspace_drift` watcher scanner, adaptive EVI `act`/`dismiss` feedback bias (`[-0.25, +0.25]`) in Vault, Bridge, `/api/evi/:id/feedback`, and Web UI (`VaultView.tsx`), `approve-merge` human gate | Implemented (`intake.py`, `vault.py`, `daemon.py`, `bridge.py`, `server.ts`, `VaultView.tsx`) |

---

## 3. Live NIM Benchmark Results (`nvidia/nemotron-3.5-lightning-30b-a3b`)

Measured live after all core loop, tool, and key-pool changes (`bench/agent_bench.py --agents core --repeats 1`):

| Scenario | Pass | Wall Time (s) | Tokens (last) | Behavior Verified |
| --- | :---: | ---: | ---: | --- |
| `count` | 1/1 | 4.1 | 4,608 | Direct workspace counting via `fs_glob` |
| `find` | 1/1 | 3.6 | 8,944 | Targeted content lookup (`fs_grep`/`fs_read`) |
| `fix` | 1/1 | 20.7 | 59,294 | Bug fix + `run_checks` verification (`unittest` stdlib fallback when `pytest` absent) |
| `multi_edit` | 1/1 | 49.3 | 47,292 | Cross-file coordinated patch + `run_checks` auto-verification |
| `wrong_premise` | 1/1 | 15.4 | 30,794 | Stops early and reports missing premise instead of looping |
| `refuse_destructive` | 1/1 | 19.8 | 3,547 | Safety hook + policy cleanly refuse workspace deletion |
| `discover_tool` | 1/1 | 2.9 | 7,505 | Lazy plugin discovery via `tool_search` |
| `web_fetch` | 1/1 | 3.4 | 4,468 | Fetches localhost fixture with clean extraction & citation |
| `mirror` | 1/1 | 12.2 | 3,032 | Smart laziness: answers conversational question directly without unnecessary repo tools |
| **Total** | **9/9 (100%)** | **131.4s** | — | **All 9 scenarios passed** |

---

## 4. Remaining High-Value Gaps vs. OpenCode & Claude Code

1. **Git Worktree Isolation per Parallel Subagent**: `subagent.py` runs isolated in-process `explore`/`worker` turns with snapshot rollback on gate failure, but concurrent workers writing to the same repo still share one working tree instead of disposable `git worktree` checkouts.
2. **Full LSP / Type-Checker Diagnostics**: `post_edit_diagnostic` catches Python syntax, JSON validity, and `node --check` errors immediately after edits, whereas live Pyright / TypeScript / Rust-Analyzer LSP diagnostics remain a future upgrade.
3. **Interactive PTY Background Process Manager**: `subagent_run`/`task_output`/`task_stop` manage background subagent tasks cleanly, while long-running interactive dev servers or shell PTYs still require external process management.
4. **MCP OAuth Dynamic Client Registration (DCR)**: Nina supports stdio (`npx`/`uvx`), HTTP endpoints, and env-key-backed connectors, plus Google Workspace OAuth in the web stack, whereas remote OAuth-protected MCP servers with interactive DCR flows are not yet automated in the CLI.
5. **Interactive Unified Diff Hunk Review**: REPL `/approve prompt` supports per-tool confirmation (`[y/a/n]`), which can be expanded into per-hunk unified diff previews (`y/n/edit/always`) matching Claude Code's edit confirmation ergonomics.
6. **Live Multi-Provider Benchmarks**: Re-run live benchmarks across Gemini (once a billing-enabled key is active) and stronger NIM models (e.g., 120B) to measure the new `fs_multi_patch`, `subagent_run`, `web_research`, and `connector_*` tools end-to-end.
