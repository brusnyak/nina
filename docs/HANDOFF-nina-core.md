# Handoff: Nina core (18 Dec 2026, end of Claude session)

Read this first. Then `docs/specs/nina-core.md` (spec), `docs/superpowers/plans/2026-12-18-nina-core.md` (plan), `docs/research/google-agent-course.md` (design rules). Branch: `agent/nina-core` in `~/Developer/nina` (local, NOT pushed; pushing needs owner approval). Tickets: `cd ~/Developer/desk-orders && bd ready` (ord-wen = this work, ord-9c3 = observer, P0).

## Owner decisions (do not re-ask)
- Build ONE small core in our own code (`nina_pkg/nina/core/`), test it directly, retire the old kernel only if the core wins on `bench/real_bench.py`. Then wire channels, memory and proactivity on top.
- The harness is our responsibility. "Weak model" is not an excuse; model choice is part of the harness: Nina must know which model fits which task (NVIDIA NIM offers many free models) and index them.
- Use all six NIM keys (NIM_1..NIM_6 via `~/.claude/scripts/with-env`), spread work across them, rotate on 429. Speed and efficiency matter.
- Telegram poller runs on the Oracle VM. No Nina-specific bot token exists yet (fnox has ROUTER_BOT_*, BIZ_BOT_*).
- No internal subagents in any harness: delegate through `~/ai-context/scripts/delegate` (Orca, lbx, J Code). No `sleep` polling: use background jobs that notify.
- Never print secrets; never `rm -rf` (use `~/.claude/scripts/trash`); never push to main; stay on `agent/*` branches.
- The tool guard `~/.agents/hooks/tool_guard.py` was fixed for heredoc false positives (tests in `~/.agents/tests/test_guard_heredoc.py`). One old test, `test_push_main`, still fails (guard has no rule for a plain push to main); policy decision pending.

## State of the code (all committed on agent/nina-core)
- `nina/core/`: types, session (JSONL), llm (OpenAI-compatible, bounded retry, key redaction), registry (7 core tools + `tool_search`, plugins from `~/.nina/tools` and `.nina/tools`), loop (budget visible, bounded nudge, errors as tool results, honest `verified`, history compaction), tools_core (fs_read/glob/grep/patch/write, run_command, run_checks), safety (protected-branch and secret-path hook), prompt, render, `__main__` (`python3 -m nina.core -p "..." [--json]`, inline REPL).
- Tests: `cd nina_pkg && python3 -m pytest -q tests tests/core` gives 130 passed. `nina/evals` has 1 older failure (`test_command_allowlist`, returns 128).
- Old kernel still the default (`nina`, `nina chat`); old fixes made earlier: `fs_glob` real glob semantics, `fs_read` 300-line cap, bounded nudge for announced-but-unmade tool calls, inline REPL default with `--tui` opt-in.
- Benchmarks: `bench/agent_bench.py` (toy, 3 tasks) and `bench/real_bench.py` (7 tasks on this repo's own history: 2 explain questions with ground-truth strings, 2 real bug fixes judged by hidden tests from the fix commits, wrong premise, refuse destructive, 2-turn memory). Outputs saved per run in `/tmp/real-bench-out*/` (or `$BENCH_OUT`). Run: `with-env NIM_1 NIM_2 NIM_3 NIM_4 NIM_5 NIM_6 -- python3 bench/real_bench.py --agents nina,core,pi --repeats 3 [--model M] [--only a,b]`.

## Results so far (judges are objective: hidden tests, ground-truth strings, file existence)
Model nemotron-3.5-lightning-30b-a3b, 3 repeats, all 7 tasks:
| agent | total |
|---|---|
| old Nina | 16/21 |
| new core (before 3 later fixes) | 13/21 |
| pi | 11/18 (3 rate-limited runs excluded; pi timed out at 420 s on the fix tasks) |
Core re-runs on the same model: 12/21, then 2/12 on wrong_premise, fix_glob, fix_readcap with a median 316k tokens per turn (30 steps, `cd` in run_command despite the prompt, throwaway scripts instead of patches). Old Nina median ~59k tokens per turn.
Model nemotron-3.5-super-vl-120b-a12b, fix_glob only, interrupted: core 2/2, old Nina 1/3, pi 0/1 (too few to conclude).
Other facts: pi is not tiny (loop 950 lines + tools 4,400); its default is 4 tools. Google course papers (mirror, not official host) support few tools, tool retrieval, concise outputs, outside-in evaluation.
A real earlier bug: one batch of edits silently did not apply because the whole shell command was blocked by the guard; always verify an edit landed (grep) before benchmarking.

## What to do next (in this order)
1. **Model catalog and routing.** Add `nina/core/models.py`: list NIM models (`pi --list-models nvidia` shows ids, context windows, thinking flags), mark which support tool calls, and keep measured pass rate, latency and tokens per task class (explain, edit, fix, chat, plan). Calibrate by running `bench/real_bench.py` per model on all six keys. Router picks a model per task class; default to the best measured. Persist as JSON in `~/.nina/models.json`.
2. **Six-key scheduler.** `llm.py` takes a key pool (NIM_1..6), round-robins, puts a key on cooldown after 429, and the bench uses the same pool. Today bench runs 4 workers on 4 keys and loses runs to rate limits.
3. **Harness efficiency.** Per step the core resends system prompt + tool schemas + history: cut it. Ideas to test one at a time with the bench: smaller tool descriptions, stub old tool results sooner (budget now 60k chars), cap steps per turn adaptively, stop the model writing ad-hoc scripts (prompt example of fs_patch flow), make `run_command` accept `cd`-less commands only but return a one-line corrective hint.
4. **Rerun the three-way real_bench on the 120B and on the best routed model, 5 repeats.** Gate (spec): core >= old Nina on every task and >= pi minus 10 points; simple turn < 4,000 tokens; multi_edit >= 4/5. If it passes: make core the default, move old kernel to `legacy/`.
5. Then: Telegram sink (HTML parse_mode, reactions, typing, Piper voice notes via ffmpeg opus, Oracle VM service), memory tools per the course pipeline, observer trace file per turn (ord-9c3), session driver (ord-d3l schedule needs owner OK).

## Known open items
- Observer (ord-9c3) is not adopted: nothing alerts the owner. P0.
- Google course overnight order (ego-browser + J Code) is filed but needs the runner scheduled.
- The 1 failing `nina/evals` test, the unpushed commits, and `docs/ROADMAP.md` (partly stale: see this file and the spec for current status).
