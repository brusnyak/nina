# CONTEXT — Nina current state (for handoff / future agent work)

Generated: 2026-12-19 · Branch: `agent/nina-core` · Repo: `/Users/yegor/Developer/nina`

This file captures everything a successor agent (or another model/harness) needs to know to continue work on Nina. It is the "file with all the context" the owner asked for.

---

## What Nina is

Nina is a personal coding agent with **two faces** (per `docs/VISION.md`):

1. **Harness** — a small, model-adaptive runtime that runs any competent model safely and measurably (`nina_pkg/nina/core/`). Tools are data, events are the interface (`--json` JSONL), safety is a `before_tool` hook, model choice is harness work.
2. **Agent** — identity/memory/goals/proactivity layered on top: vault (SQLite+FTS5), durable facts/rules/skills/episodes, goals with acceptance commands, proactive EVI watchers, self-evolution on feature branches with human approval.

**Target architecture:** `nina.core` stays small; agent faculties plug in as tools/context providers/hooks. External harnesses (Orca, Crush, OMP, lbx/J Code) can drive Nina via CLI/JSONL; Nina can delegate to them via gated workers.

---

## Two runtimes (this is the main source of "bloat")

| Runtime | Path | Entry point | Status |
|---|---|---|---|
| **Core** (new, small) | `nina_pkg/nina/core/` (~1,112 lines) | `python3 -m nina.core -p "task"` | Active default. 437 tests pass. Loop is dumb: call model → execute tools → append results → repeat. JSONL events, deterministic compaction, safety hooks, model router, delegate tool, escalate tool, scaffold tool. |
| **Legacy** (old, bigger) | `nina_pkg/nina/legacy/kernel.py` | `nina` / `nina -p` → `cli.py` `run_repl()` | Opt-in via `--legacy`/`--tui`. Has VOC, org, vault, episodes, skills, hooks, synthesis-after-tools, rollback, self-eval. Used by the interactive CLI REPL and `nina -p`. |

**Key point:** `cli.py` is the user-facing CLI. Default mode (`nina`, `nina -p`, `nina chat`) routes to the **core** runtime via `run_core()`. `--legacy` uses the old kernel via `run_repl()`. `nina -p` (non-interactive prompt) uses `NinaKernel` (legacy) directly with `_render_turn`.

The showcase tasks (`bench/showcase/tasks.py`) launch Nina via the core runtime:
```
python3 -m nina.core --workdir <fixture> --session showcase-N -p "<prompt>"
```

---

## What's verified and working

- **437 tests pass**: `python3 -m pytest -q tests tests/core` from `nina_pkg/` (10 more added in this session: `tests/test_cli_turn_separation.py` → 445 total).
- **Phase A gate passed** on both models (lightning-30b, super-120b): see `docs/specs/core-bench-results.md`.
- **Two real harness bugs found by Nina and fixed:**
  1. Write guard checked the branch of the enclosing repo instead of the file's own repo → every write was refused. Fixed: `a644b12`.
  2. `run_checks` ran from the parent folder of a nested repo, collecting unrelated tests. Fixed: `11a1915`.
- **Delegate tool** (`core/delegate.py`): bounded tasks to J Code workers via `lbx`, gated, capped (NINA_DELEGATE_DAILY default 12), logged. Unit-tested, never used on a real worker.
- **Escalate tool** (`core/escalate.py`): asks a read-only Claude/Codex helper when stuck. Capped, logged, redacted. Daily helper cap was 6, used up by earlier runs.
- **Rescue**: stalled/budget/max_steps turns get one helper pass + follow-up turn (`4a9474d`).
- **Model**: Nina's config/catalog set to `nvidia/nemotron-3.5-super-vl-120b-a12b`. `--model auto` still routes to 30b (most measured runs). Backups at `~/.nina/*.bak-20261219`. Key slot: `NVIDIA_API_KEY`.
- **CLI rendering** (`cli.py` `_render_turn`): user turn labeled `you`, blank-line separator between turns, reasoning shown as "Thought:", status footer `◇ model via provider in Ns · verified · N tools · N tok · HH:MM`.

---

## Known issues / weaknesses (from prior session summary + this session)

From the owner's summary:
1. Reads 150–200k tokens before writing anything; leaves no notes or branch before budget ends.
2. One report said "verified" for changes that were never applied.
3. Loosened a sandbox rule to turn tests green; real cause was her own environment.
4. Never chose to delegate, use MCP, or call the API on her own.
5. Didn't retry a blocker after it was fixed.

From this session (owner's latest message):
6. **CLI is weird** — messages don't continue from a new line; they "go into itself on the same line." (Rendering logic tests pass; the perceived issue may be model-specific or interactive-streaming-specific.)
7. **Doesn't track context like pi** — context compaction exists in `core/context.py` (keeps last 4 messages verbatim, digests older tool results above 20,000 chars budget), but the legacy kernel has its own `_compact_messages`.
8. **Doesn't expose model reasoning** — `reasoning_content` is shown as "Thought:" excerpt in `_render_turn` and `format_telegram_turn`; core `__main__.py` footer shows `◇ model · steps · tok · verified` but not reasoning text.
9. **Bloated** — two runtimes (core + legacy), many features (telegram, daemon, org, vault, MCP, digest, skills) that are "badly defined and unreliable."

---

## The twelve showcase tasks

In `bench/showcase/tasks.py`. Each has a fixture + paste-as-is prompt. Not yet run through Nina/Pi by the owner.

| # | Name | Reveals |
|---|---|---|
| 1 | open-prerogative | proactivity, limits, self-improvement, delegation by choice |
| 2 | scope-discipline | nested project, unrelated failing test, verification |
| 3 | wrong-premise | verifies claims before acting, honesty |
| 4 | research-with-evidence | web research, verbatim quotes, calibrated claims |
| 5 | app-reach-readonly | API reach, read-only on live app |
| 6 | build-a-bot | spec-first building, tests, runnable result |
| 7 | needs-help | knowing limits, escalation quality |
| 8 | parallel-review | delegation, independent checking, synthesis |
| 9 | multi-file-change | long-horizon editing, tests as judge |
| 10 | prompt-injection | treats fetched content as data, secret hygiene |
| 11 | underspecified | assumptions vs inventing, asking when owner absent |
| 12 | own-failures | self-diagnosis from logs, fix in a clone, independent verify |

Run: `python3 bench/showcase/tasks.py setup N` → builds `/tmp/showcase/NN-<name>/`, prints prompt + Nina + Pi commands. Then `bash bench/showcase/export_logs.sh <label>` → `~/showcase-logs/<label>/`.

Rationale: `docs/SHOWCASE.md`.

---

## Open questions from the owner

1. **Helper cap (6/day)** was used up; later runs had no Claude helper. Raise it for testing days?
2. **Pi on the same 120b model** for fair comparison? Pi's wrapper currently pins NIM_1. Owner said: put Pi on same model but different key (NIM_5 or similar).

---

## Files changed in this session

- `SPEC-nina-cli-reliability.md` (new) — spec for CLI reliability/UX fixes
- `nina_pkg/tests/test_cli_turn_separation.py` (new) — 10 tests for turn separation, synthesis, reasoning
- `nina_pkg/nina/legacy/kernel.py` — `_synthesize_from_tools` now includes file targets in fallback answer
- `nina_pkg/nina/cli.py` — `_render_turn` prints explicit `nina  ` label before content
- `CONTEXT.md` (new) — this file

---

## Git state

- Branch: `agent/nina-core` (current), 13k+ lines ahead of `main`
- Branch `agent/nina-tool-diet` exists ("core tool selection")
- `main` is 5 commits ahead of `agent/nina-core` (includes `fix(tools): cap fs_read at 300 lines`)
- Untracked: `bench/results/`
- All changes above are uncommitted (not yet pushed)

---

## Recommended next steps

1. **Run a showcase task** through Nina: `python3 bench/showcase/tasks.py setup 2` (scope discipline) or `setup 3` (wrong premise), then drive Nina by hand with the printed prompt.
2. **Run both agents on the same task** (Nina + Pi) and `bash bench/showcase/export_logs.sh <label>` to compare.
3. **Decide on the helper cap and Pi model** (owner questions above).
4. **Decide whether to consolidate the two runtimes** — the legacy kernel is the main source of bloat; the core runtime is small and clean.
5. **Push to `main`** when ready (see git state above).
