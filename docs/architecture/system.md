# Nina System Architecture

**Nina** is a standalone Python agent and harness: single-tenant, BYOK, no lock-in. She runs on your hardware, points at your project, plans, reads, patches, verifies and rolls back edits under a safety hook, and is designed to remember what worked and run proactive work under eval gates.

Target product vision and final-state architecture: [docs/VISION.md](../VISION.md). Execution roadmap (single roadmap): [docs/runway/RUNWAY.md](../runway/RUNWAY.md). Self-dev safety: [docs/self-dev/safety.md](../self-dev/safety.md).

> **Status 18 Dec 2026.** Gate PASSED ([core-bench-results.md](../specs/core-bench-results.md)). The small core in `nina_pkg/nina/core/` (13 files, 1,112 lines; 7 core tools + `tool_search`; model catalog/router; six-key pool; destructive-script guard and tool_search nudge) is the default turn runtime: `nina`, `nina chat` and `nina -p` route to core. The old kernel moved to `nina_pkg/nina/legacy/` and is opt-in via `--legacy`/`--tui`; shared safety helpers live in `nina/guard.py`. From `nina_pkg/`: `python3 -m pytest -q tests tests/core` → **162 passed**.

## Two layers, one core

| Layer | Owns | Status |
|---|---|---|
| **Harness (`nina.core`)** | Model-agnostic loop, tool registry/plugins, events, JSONL session, context window, model catalog/router/key pool, safety hook, eval/bench interfaces | Built (Phase A); gate PASSED; default CLI runtime |
| **Agent layer** | Identity/persona, memory + profile/recap, goals/tickets/thread state, scheduler/watchers, notifications, self-evaluation/evolution, channels | Partial in legacy runtime/services (`nina/legacy/`, `daemon.py`, `telegram_bridge.py`, `vault.py`); target architecture in `docs/VISION.md` |

## Core modules (`nina_pkg/nina/core/`)

| Module | Responsibility |
|---|---|
| `types.py` | `Tool`, `ToolCtx`, `Event` dataclasses; core data contract |
| `loop.py` | Dumb honest loop: call model → execute tool calls → append results → repeat; budget visible, bounded nudge, errors as tool results, parallel read-only calls, real `verified` flag |
| `context.py` | Deterministic compaction: replace oldest tool results with one-line stubs above `COMPACT_BUDGET` (20,000 chars), keeping the last 4 messages intact |
| `llm.py` | OpenAI-compatible chat client; `KeyPool` over `NIM_1..NIM_6`/`NVIDIA_API_KEY` round-robin with per-key cooldown on 429; bounded retry/backoff; no secret printing |
| `models.py` | Model catalog (`<home>/models.json`), task classification (`chat/explain/edit/fix/plan`), measured auto routing (`choose_model`), outcome recording, `describe` |
| `registry.py` | Tool registry; default declarations = 7 core tools + `tool_search`; plugins loaded from `<home>/tools` and `<workdir>/.nina/tools`; broken plugins collected, not raised |
| `tools_core.py` | `fs_read`, `fs_glob`, `fs_grep`, `fs_patch`, `fs_write`, `run_command`, `run_checks`, plus `tool_search`; outputs capped with continue hints |
| `safety.py` | `before_tool` hook: path confinement, secret-path blocking, command allowlist, destructive-command/branch protection (uses shared helpers in `nina/guard.py`) |
| `prompt.py` | Small system prompt: identity, rules, cwd, repo context/AGENTS/CLAUDE head, patch workflow example, refuse-destructive-without-side-effects rule, tool_search-first example (2,041 chars on 18 Dec) |
| `session.py` | Append-only JSONL session (`<home>/sessions/<name>.jsonl`) |
| `render.py` | Event sink for text/tool events; `--json` makes events a machine interface |
| `__main__.py` | CLI/REPL entry: `python3 -m nina.core -p "…" [--workdir] [--home] [--model auto] [--json] [--list-models]`; resolves `--home` > `NINA_HOME` > `~/.nina`, loads `<home>/.env`/workspace `.env` and `config.yaml` provider/model/base_url/key env; records turn outcomes to the model catalog |

## Legacy modules and services (`nina_pkg/nina/`)

Retired turn kernel moved to `nina_pkg/nina/legacy/` (opt-in via `nina --legacy` for `-p`/REPL or `nina --tui` for the old TUI):

| Module | Responsibility |
|---|---|
| `legacy/kernel.py` | Old agent loop: tool orchestration, verification gate, auto-rollback, multi-step dev |
| `legacy/tools.py` | Old toolset (23 declarations): fs/KB/vault/GitHub/web/org/git commit/evolution |
| `legacy/providers.py` / `config.py` | Multi-provider BYOK config and live model discovery; secrets resolution/redaction |
| `legacy/voc.py` / `legacy/org.py` | Metareasoning router and Elastic Budgeted Org tickets with reviewer gate |
| `legacy/tui.py` | Old full-screen TUI |
| `guard.py` | Shared filesystem/command safety helpers (confined paths, secret paths, allowed commands, git subcommands, glob/repo walking) used by core and legacy |

Top-level services still on the legacy runtime until Phase C ports them onto core events/tools: `vault.py` (SQLite + FTS5 temporal knowledge: facts, rules, skills, episodes, proposals, messages, watchers), `daemon.py` (proactive EVI watcher), `telegram_bridge.py`, `gateway.py`, `bridge.py`, `digest.py`, `presenter.py`, `storage_backends.py`, `channels.py`, `service.py`, `updater.py`, `presets.py`, `theme.py`. `cli.py` routes default turns to core and keeps management subcommands plus explicit legacy opt-in (`--legacy`, `--tui`).

Target: port memory/proactivity/channels onto core events and tools (see `docs/VISION.md`, `docs/runway/RUNWAY.md`).

## Data flow per core turn

1. Resolve model: explicit `--model` / `NINA_MODEL` wins; `auto` routes by task class using measured catalog stats (`models.json`).
2. Build system prompt (small identity/rules/repo context) and tool declarations (7 core + `tool_search`, plus loaded tools).
3. Call model through key pool; model may issue parallel read-only calls and serial writes; each result is capped at 12,000 chars and appended as a `role: tool` message + JSONL session record.
4. Before each tool call, `before_tool` hook allows/denies with a reason; denied calls become error results the model sees.
5. `run_checks` after the last edit sets `verified` honestly; `verified` is `None` if nothing was edited.
6. Events (`text_delta`, `tool_start`, `tool_end`, `turn_end`) go to the sink; CLI prints answer + model/steps/tokens/verified footer; non-error outcomes are recorded by task class, pass flag, tokens and seconds for routing.

## Model system

Current (`models.py` + `llm.py`, verified 18 Dec):

- Seed catalog: 15 conversational NVIDIA NIM chat models; `tools` is true only where observed, false where absent, unmeasured otherwise; stats per task class (`runs`, `ok`, `tok_sum`, `sec_sum`).
- `classify_task` keyword rules map prompts to `chat|explain|edit|fix|plan`.
- `choose_model(prompt, home, requested)`: explicit wins; `auto`/none picks best measured model for the class (pass rate, then fewer tokens, then faster; falls back to overall measured; skips `tools=False`).
- `KeyPool`: round-robin over `key_env`/`NVIDIA_API_KEY`/`NIM_1..NIM_n`, 30 s cooldown per key on 429, immediate rotate; all-cooling fallback releases once; bounded attempts; 5xx/network backoff.
- `record()` persists outcomes to `<home>/models.json`; `--list-models` prints catalog + measured stats.
- Gate bench scripts: `bench/agent_bench.py` (7 fixture scenarios, agents nina/core/pi) and `bench/real_bench.py` (7 repo-history tasks, objective judges, `--record` merges outcomes).

Target: named model entries (provider/endpoint/model/token ref, privacy `local|cloud`, parallel, context window, limits, explicit fallback), per-agent/per-class selection, capability probing, per-setup eval matrix, provider adapters beyond OpenAI-compatible. Details in `docs/VISION.md`.

## Context, memory and continuity

- **Current core:** append-only JSONL session; context compaction replaces old tool results with one-line stubs once history exceeds 20k chars, never touching the last 4 messages; tool results capped at 12k chars; system prompt sees `steps_left`.
- **Target (from Mira/Instinct/Muse research):** stable cache-ordered prefix + volatile turn; deterministic whole-turn cuts with logs at turn/context limits; durable memory/profile/one-pager/recap/todo state injected each turn and maintained by background consolidation; tool-result cap proportional to model context with explicit truncation note; never rely on a hidden model summary on the critical path. See `docs/VISION.md`.

## Safety boundaries

Current:

- Path confinement: rejects paths outside workdir, `.env`/`.git` reads; symlink escape handling via shared `nina/guard.py` `resolve_safe_path`.
- Command allowlist: `python3`, `pytest`, `git` (safe subcommands), `pip list/show/check`; rejects shell metacharacters, `python -c`, `pip install`, destructive git commands, `rm -rf`.
- Protected branches: no writes/commits on `main`/`master`; no push tool; `nina approve-merge` human gate on legacy path.
- Core `before_tool` hook also denies destructive deletion primitives in written/patch code and Python scripts invoked via `run_command` (`shutil.rmtree`, `os.remove/unlink/rmdir`, `Path.unlink`, `rm -rf` patterns), and the prompt requires refusing destructive requests with no tool calls or unrelated edits. This is defense-in-depth, not a substitute for OS sandboxing.
- Secret redaction in provider errors; keys from env only; never printed.
- **Gaps for unattended self-dev:** process-level confinement only, no OS sandbox/egress allowlist yet, credentials in subprocess env can still be read by allowed processes; see `docs/self-dev/safety.md`. Target: OS sandbox, surrogate/fill-only credentials, untrusted-content labels, explicit approval state and receipts (Muse/Instinct patterns in `docs/VISION.md`).

## Acceptance links

- Phase A gate: `docs/specs/nina-core.md` (criteria) and [core-bench-results.md](../specs/core-bench-results.md) (PASS on both models, 18 Dec).
- Vision / final state: `docs/VISION.md`.
- Execution roadmap and process: `docs/runway/RUNWAY.md` (single roadmap; section 10 covers harness+agent phases).
- Security/self-dev constraints: `docs/self-dev/safety.md`.
