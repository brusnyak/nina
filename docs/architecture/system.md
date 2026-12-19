# Nina System Architecture

**Nina** is a standalone Python agent and harness: single-tenant, BYOK, no lock-in. She runs on your hardware, points at your project, plans, reads, patches, verifies and rolls back edits under a safety hook, and is designed to remember what worked and run proactive work under eval gates.

Target product vision and final-state architecture: [docs/VISION.md](../VISION.md). Execution roadmap (single roadmap): [docs/runway/RUNWAY.md](../runway/RUNWAY.md). Self-dev safety: [docs/self-dev/safety.md](../self-dev/safety.md).

> **Status 19 Dec 2026.** Unified architecture complete: `nina_pkg/nina/legacy/` is retired and removed. All surfaces (`nina` CLI/REPL, `nina.bridge` + React Web UI, `nina daemon`, `nina telegram`, gateway webhooks, and Runway digest runner) route through the 1,168-line `nina_pkg/nina/core/` harness and `nina_pkg/nina/agent/` services.

## Two layers, one core

| Layer | Owns | Status |
|---|---|---|
| **Harness (`nina.core`)** | Model-agnostic loop (with adaptive `weak / mid / strong` tier guards, optional pre-turn planner, auto-check + bounded repair rounds, untrusted test protection, and cheap synthesis wrap-up), tool registry/plugins, events, JSONL session, context window, model catalog/router/key pool, safety hook | Built and active across all surfaces (14 files, 1,168 lines) |
| **Agent & Service layer (`nina.agent` + top-level services)** | Durable `GoalStore`, proactive intake (with vault backlog/failure hooks), eval-gated idle supervisor (`idle.py`), headless runner (`runner.py`), dev tools (`dev_tools.py`), native in-process subagents (`subagent.py`), executable connectors (`connectors.py`), temporal `vault.py` (with `workspace_drift` & adaptive EVI feedback), EVI daemon (`daemon.py`), Telegram & multi-channel gateway, digest runner, React Web UI (`server.ts` + `src/`) | Built and unified on `nina.core` |

## Core modules (`nina_pkg/nina/core/`)

| Module | Responsibility |
|---|---|
| `types.py` | `Tool`, `ToolCtx`, `Event` dataclasses; core data contract |
| `loop.py` | Honest loop with adaptive tier guards (`weak / mid / strong`), repeat/alternation/no-progress/stall detection, optional planner step, auto-checks with bounded repair rounds, budget extensions, cheap wrap-up, and verified edit tracking |
| `context.py` | Deterministic compaction: replace oldest tool results with one-line stubs above `COMPACT_BUDGET`, keeping recent turns intact |
| `llm.py` | OpenAI-compatible chat client; `KeyPool` over `NIM_1..NIM_6`/`NVIDIA_API_KEY` round-robin with per-key cooldown on 429; bounded retry/backoff; no secret printing |
| `keys.py` | Environment scrubbing (`clean_env`) and secret pattern redaction (`redact`, `mask_secrets`) |
| `models.py` | Model catalog (`<home>/models.json`), task classification (`chat/explain/edit/fix/plan`), measured auto routing (`choose_model`), outcome recording, `describe` |
| `profile.py` | Owner profile loading & concise context summary injection |
| `registry.py` | Tool registry; default declarations = 7 core tools + `tool_search`; plugins loaded from `<home>/tools` and `<workdir>/.nina/tools` |
| `tools_core.py` | `fs_read`, `fs_glob`, `fs_grep`, `fs_patch`, `fs_write`, `run_command`, `run_checks`, `self_status`, plus `tool_search`; outputs capped with continue hints |
| `safety.py` | `before_tool` hook: path confinement, secret-path blocking, command allowlist, destructive-command/branch protection (uses shared helpers in `nina/guard.py`) |
| `prompt.py` | Compact system prompt with identity, rules, repo context, patch workflow example, and `tool_search` example |
| `session.py` | Append-only JSONL session (`<home>/sessions/<name>.jsonl`) |
| `__main__.py` | Standalone CLI/REPL entry (`python3 -m nina.core`) |

## Agent layer & top-level services (`nina_pkg/nina/`)

- **`nina.agent` (`nina_pkg/nina/agent/`):** `runner.py` (canonical headless/REPL runner with vault/checkpoints/failover & interactive `/approve prompt` confirmation), `goals.py` (`GoalStore` SQLite durable queue + daily budget), `intake.py` (workspace/overseer/vault scanner proposing goals for owner approval), `idle.py` (external snapshot verifier & bounded `run_once` supervisor), `checks.py` (`detect_project_check_cmd` + `run_repo_checks` for Python, JS/TS, Rust, and Go), `dev_tools.py` (atomic `fs_multi_patch`, post-edit syntax diagnostics, session-scoped `todo_read`/`todo_write`), `subagent.py` (native in-process `explore`/`worker` subagents with rollback + `ThreadPoolExecutor` background `task_output`/`task_stop`), `connectors.py` (`connector_status`, `connector_github`, `connector_ollama`, `connector_slack` with URL validation & secret masking), `web.py` (SSRF-guarded `web_search`, `web_fetch`, and `web_research` with `NINA_NO_NET=1` support), `mcp.py`, `delegate.py` (supports `mode="inprocess"` and external `lbx`), `escalate.py`, `steer.py`, `scaffold.py`, `api.py`, `commands.py`, `composer.py`, `env_probe.py`, `persona.py`, `mdrender.py`, `render.py`.
- **Top-level surfaces & persistence:** `cli.py`, `bridge.py` (JSON/NDJSON bridge for `server.ts` and Web UI, including `evi-feedback`), `vault.py` (SQLite + FTS5 temporal knowledge vault, `workspace_drift` watcher, adaptive EVI bias), `daemon.py` (dual proactive EVI watcher sweeps + `run_idle_cycle` goal intake/execution), `digest.py`, `gateway.py`, `telegram_bridge.py`, `channels.py`, `providers.py`, `guard.py`, `presenter.py`, `storage_backends.py`, `config.py` (normalizes dict & list `mcp_servers`), `service.py`, `updater.py`, `presets.py`, `theme.py`.

## Data flow per core turn

1. Resolve model: explicit `--model` / `NINA_MODEL` wins; `auto` routes by task class using measured catalog stats (`models.json`).
2. Infer model capability tier (`weak | mid | strong`) and attach appropriate loop/planner/repair budgets.
3. Call model through `KeyPool` or `providers.chat_completion`; model may issue parallel read-only calls and serial writes; each result is capped and recorded in the session.
4. Before each tool call, `before_tool` hook enforces path confinement, allowlisted commands, protected branch refusal, and untrusted test-file guards.
5. Auto-checks run on code mutations with bounded repair rounds; `verified` is `True` only when checks pass after the final edit, `False` on check failure (with rollback on runner turns), or `None` if no files were edited.
6. Events (`planner_decision`, `plan`, `reasoning`, `text_delta`, `tool_start`, `tool_end`, `checkpoint`, `auto_check`, `repair_round`, `budget_extension`, `verification`, `turn_end`) stream to CLI/bridge/Web UI; outcomes update `models.json`.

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
- Command allowlist: `python3`, `pytest`, `git` (safe subcommands), `pip list/show/check`, plus JS/TS/Python/Rust/Go dev tools (`node`, `npm`, `npx`, `tsc`, `eslint`, `vite`, `ruff`, `mypy`, `cargo`, `go`, `make`, `gh`, `uv`, `uvx`); rejects `curl`, shell metacharacters, `-c`/`-e`/`--eval` inline exec flags, `pip install`, destructive git commands, and `rm -rf`.
- Protected branches: no writes/commits on `main`/`master`; no push tool; `nina approve-merge` human gate on legacy path.
- Core `before_tool` hook also denies destructive deletion primitives in written/patch code and Python scripts invoked via `run_command` (`shutil.rmtree`, `os.remove/unlink/rmdir`, `Path.unlink`, `rm -rf` patterns), and the prompt requires refusing destructive requests with no tool calls or unrelated edits. This is defense-in-depth, not a substitute for OS sandboxing.
- Secret redaction in provider errors; keys from env only; never printed.
- **Gaps for unattended self-dev:** process-level confinement only, no OS sandbox/egress allowlist yet, credentials in subprocess env can still be read by allowed processes; see `docs/self-dev/safety.md`. Target: OS sandbox, surrogate/fill-only credentials, untrusted-content labels, explicit approval state and receipts (Muse/Instinct patterns in `docs/VISION.md`).

## Acceptance links

- Phase A gate: `docs/specs/nina-core.md` (criteria) and [core-bench-results.md](../specs/core-bench-results.md) (PASS on both models, 18 Dec).
- Vision / final state: `docs/VISION.md`.
- Execution roadmap and process: `docs/runway/RUNWAY.md` (single roadmap; section 10 covers harness+agent phases).
- Security/self-dev constraints: `docs/self-dev/safety.md`.
