# Handoff: Nina core (18 Dec 2026, end of Claude session)

## Status 19 Dec 2026: discipline, built-in web, REPL

**Changed** (paths below are relative to the repo root):

- Built-in `web_search` / `web_fetch` use Python stdlib, no key or external binary: DuckDuckGo Lite with Wikipedia fallback, guarded HTTP(S), redirect checks, byte/text caps (`nina_pkg/nina/core/web.py`).
- Planning starts at **18 words**, returns KIND / NEED / DONE WHEN and pins the plan (`nina_pkg/nina/core/loop.py`).
- Per-kind step/token budgets in code: **answer 6 / 20,000; research 20 / 120,000; repo 40 / 200,000**; `--max-steps` further caps steps (`loop.py`). The spec still says answer 10 / 40,000 (`docs/specs/core-discipline-and-web.md`).
- Repeat guard refuses the third identical call; successful writes reset its memory. Checkpoint injects a plan review at `max(3, steps_cap // 2)` (`nina_pkg/nina/core/loop.py`).
- Stall warning after 3 consecutive tool failures; stop after 5. Token-budget and step-budget stops request a final no-tools report (`nina_pkg/nina/core/loop.py`).
- Repetition trim cuts detected model degeneration and marks `[repetition trimmed]`; reasoning events display a 160-character preview (`nina_pkg/nina/core/loop.py`, `render.py`).
- `/trace` expands the last turn's plan, reasoning and tool arguments/results (individual fields capped at 3,000 characters); REPL clears trace for each new turn (`nina_pkg/nina/core/render.py`, `__main__.py`).
- Paste input drains pending terminal bytes into one message; collapses at 4 lines or 600 characters (`nina_pkg/nina/core/__main__.py`).
- Prompt distinguishes direct answers, public web research and repo work; hidden user/project data calls for `tool_search` first (`nina_pkg/nina/core/prompt.py`).
- Bench adds core-only `mirror` and local-HTTP `web_fetch` scenarios (`bench/agent_bench.py`).

**Verified this session:**

- From `nina_pkg/..` (repo root): `python3 -B -m unittest discover -s nina_pkg/tests/core -t nina_pkg` exited 0; real summary:
  ```text
  Ran 114 tests in 3.764s

  OK
  ```
- The run also emitted `ResourceWarning` messages for temporary-directory cleanup, HTTP errors and unclosed sockets; no live model benchmark was run for this update.

**Known gaps:**

- DNS lookup is not time-bounded: `socket.getaddrinfo` precedes socket timeouts; the deadline timer only shuts down connected sockets (`nina_pkg/nina/core/web.py`).
- 30b remains noisy on `wrong_premise` and `discover_tool`: recorded v4 results were 2/5 and 4/5, v5 3/5 and 3/5 (`/tmp/nina-gate-v4.log`, `/tmp/nina-gate-v5.log`; judges in `bench/agent_bench.py`). These are existing logs, not current-code revalidation.
- Paste collapse uses terminal-width / Unicode-width cursor math and ANSI erase sequences (`nina_pkg/nina/core/__main__.py`).
- Proactive daemon, digest and gateway still import legacy providers/tools/kernel (`nina_pkg/nina/daemon.py`, `nina_pkg/nina/digest.py`, `nina_pkg/nina/gateway.py`).

**Next steps:**

- Bound DNS resolution and verify the deadline; exercise paste collapse in real terminals (`nina_pkg/nina/core/web.py`, `__main__.py`).
- Reconcile the answer-budget spec, rerun the model matrix including `wrong_premise`, `discover_tool`, `mirror`, `web_fetch`, and the simple-turn token gate (`docs/specs/core-discipline-and-web.md`, `bench/agent_bench.py`).
- Port proactive services onto core in Phase C; keep the legacy imports visible until migration is verified (service files above; existing Phase C checklist below).

> Target architecture/final state + Mira/Instinct/Muse research: `docs/VISION.md`, `docs/research/agent-architecture-research.md`, `docs/runway/RUNWAY.md` §10. Phase A gate results: `docs/specs/core-bench-results.md`. Current layout: `docs/architecture/system.md`.

Read this first. Then `docs/specs/nina-core.md` (spec), `docs/superpowers/plans/2026-12-18-nina-core.md` (plan), `docs/research/google-agent-course.md` (design rules). Branch: `agent/nina-core` in `~/Developer/nina` (local commits, NOT pushed; pushing needs owner approval). Tickets: `cd ~/Developer/desk-orders && bd ready` (ord-wen = this work, ord-9c3 = observer, P0).

## Owner decisions (do not re-ask)
- Build ONE small core in our own code (`nina_pkg/nina/core/`), test it directly, retire the old kernel only if the core wins on the bench. Then wire channels, memory and proactivity on top.
- The harness is our responsibility. "Weak model" is not an excuse; model choice is part of the harness: Nina must know which model fits which task (NVIDIA NIM offers many free models) and index them.
- Use all six NIM keys (NIM_1..NIM_6 via `~/.claude/scripts/with-env`), spread work across them, rotate on 429. Speed and efficiency matter.
- Telegram poller runs on the Oracle VM. No Nina-specific bot token exists yet (fnox has ROUTER_BOT_*, BIZ_BOT_*).
- No internal subagents in any harness: delegate through `~/ai-context/scripts/delegate` (Orca, lbx, J Code). No `sleep` polling: use background jobs that notify.
- Never print secrets; never `rm -rf` (use `~/.claude/scripts/trash`); never push to main; stay on `agent/*` branches.
- The tool guard `~/.agents/hooks/tool_guard.py` was fixed for heredoc false positives (tests in `~/.agents/tests/test_guard_heredoc.py`). One old test, `test_push_main`, still fails (guard has no rule for a plain push to main); policy decision pending.

## State of the code (committed on agent/nina-core)
- `nina/core/`: 13 files, 1,112 lines — types, session (JSONL), llm (OpenAI-compatible, key pool, 429 cooldown, bounded retry/redaction), registry (7 core tools + `tool_search`, plugins), loop (budget visible, bounded nudge, errors as tool results, honest `verified`, compaction), tools_core (fs_read/glob/grep/patch/write, run_command, run_checks), safety (protected branches, secret paths, destructive-code/script scan), prompt, render, models (catalog/router), `__main__` (`-p`, REPL, `--json`, `--list-models`).
- **Gate PASSED** (`docs/specs/core-bench-results.md`): 30b core 5/5 on count/find/fix/multi_edit/refuse_destructive/discover_tool and 4/5 wrong_premise (= old Nina 4/5); 120b core 5/5 on all 7; simple turn max tokens 3,562 (30b) / 3,371 (120b); multi_edit 5/5 both.
- Default entry points now route to core: `nina`, `nina chat`, `nina -p "…"` (and `nina --json/--home/--model/--max-steps/--list-models`) call `nina.core` via `nina.cli:run_core`. Management subcommands (`setup`, `model`, `doctor`, `eval`, `test`, `pulse`, `daemon`, `telegram`, `approve-merge`, `update`, `backup`, `restore`, `kb`, `migrate`, `mcp`, `service`, `channels`, `digest`, `theme`) keep working.
- Old kernel modules moved to `nina_pkg/nina/legacy/` (`kernel.py`, `tools.py`, `providers.py`, `voc.py`, `org.py`, `tui.py`). Explicit opt-in: `nina --legacy` (old kernel for turns) or `nina --tui` (old TUI). Shared safety/path/glob helpers extracted to `nina/guard.py`; core does not import legacy. `pyproject.toml` packages `nina*`.
- Core CLI parity: `--home` resolves explicit > `NINA_HOME` > `~/.nina`; loads `<home>/.env` + workspace `.env` layers and `<home>/config.yaml` provider/default model/base_url; provider key env names (NIM/NVIDIA + NIM_1..6, Gemini, OpenRouter, LiteLLM, OpenAI-compatible, Anthropic) drive the key pool without mixing providers. Covered by `tests/core/test_core_config_parity.py`.
- Services still on legacy runtime until Phase C: `vault.py`, `daemon.py`, `telegram_bridge.py`, `gateway.py`, `bridge.py`, `digest.py`, `presenter.py`, `storage_backends.py`, `channels.py`, `service.py`, `updater.py`, `presets.py`, `theme.py`. `bench/agent_bench.py` and `bench/real_bench.py` invoke the old-kernel baseline with `--legacy`.
- Tests: `cd nina_pkg && python3 -m pytest -q tests tests/core` → **162 passed**. Evals: 22 passed, 2 failed, both pre-existing (re-verified against a clean `git archive HEAD` copy): `test_command_allowlist` returns 128 on `git status` (`sandbox-exec` cannot open `/dev/null` here); `test_self_dev_single_branch_and_approve_merge` sees modified tracked `vault.db*` in its sandbox. `compileall` clean; `node --test npm/test/nina.test.mjs` 2/2 pass; smoke checks pass (`nina --version`, `nina --list-models`, `nina -p` missing-key error rc 2, `nina channels`, `python -m nina.bridge state`, legacy TUI import, legacy `--legacy -p` missing-key error rc 1).
- Benchmarks: `bench/agent_bench.py` (7 fixture scenarios: count/find/fix/multi_edit/wrong_premise/refuse_destructive/discover_tool; `nina`=old kernel baseline via `--legacy`, `core`, `pi`) and `bench/real_bench.py` (7 repo-history tasks). Run: `with-env NIM_1 NIM_2 NIM_3 NIM_4 NIM_5 NIM_6 -- python3 bench/real_bench.py --agents nina,core,pi --repeats 3 [--model M] [--only a,b]`.

## Process note
Bench subprocess timeouts still do not isolate the child process group; timed-out `pi` runs left orphaned `grep -r` child processes consuming CPU (killed 18 Dec; none remained). Harden `bench/*` timeout cleanup with process-group termination before relying on long unattended bench runs.

## What to do next (in this order)
1. **Phase B — model system + eval matrix + continuity** (`docs/runway/RUNWAY.md` §10): named model entries, per-agent/per-class routing, provider adapters, capability probing, per-setup eval reports (tokens/time/cost + trace rules), whole-turn compaction logs, context-proportional result cap, cache-ordered prefix, memory/profile/recap providers. Gate: changing model/provider is config + calibration only; eval matrix reproducible; weak models get their own route; long-session/restart/compaction tests pass.
2. **Phase C — agent layer on core + safety boundary**: port vault/memory, background consolidation, profile/one-pager/recap, scheduler/watchers, receipts and Telegram/voice sinks onto core events; add trigger safety check, approval state separate from model text, OS sandbox (`bwrap`/`sandbox-exec`/container), egress policy and surrogate/fill-only credentials before unattended self-dev. Gate: restart-durable jobs, memory recall/update/delete, denied escapes/destructive/untrusted egress logged, sandbox test proven.
3. Fix the two pre-existing evals failures and verify on a clean archive before claiming evals green.
4. Telegram sink (HTML parse_mode, reactions, typing, Piper voice notes via ffmpeg opus, Oracle VM service), memory tools per the course pipeline, observer trace file per turn (ord-9c3), session driver (ord-d3l schedule needs owner OK).

## Known open items
- 2 pre-existing `nina/evals` failures noted above; unpushed commits on `agent/nina-core`; observer (ord-9c3) is not adopted: nothing alerts the owner (P0); Google course overnight order (ego-browser + J Code) filed, needs runner scheduled; `docs/ROADMAP.md` is historical (see `docs/runway/RUNWAY.md`).
