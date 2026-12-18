# Core gate results (retire-old-kernel gate) — 18 Dec 2026

Gate defined in [nina-core.md](nina-core.md). Branch `agent/nina-core` (base commit `f3f1d3a` plus the
prompt/safety/loop hardening and bench judge fixes committed with this document).

## Verdict: PASS

Both models passed every criterion. Per the spec decision, the default entry points now route to
`nina_pkg/nina/core/` and the old kernel modules moved to `nina_pkg/nina/legacy/`.

## Commands

```bash
with-env NIM_1 NIM_2 NIM_3 NIM_4 NIM_5 NIM_6 -- \
  python3 bench/agent_bench.py --agents nina,core,pi --repeats 5 \
  --model nvidia/nemotron-3.5-lightning-30b-a3b --verbose

with-env NIM_1 NIM_2 NIM_3 NIM_4 NIM_5 NIM_6 -- \
  python3 bench/agent_bench.py --agents nina,core,pi --repeats 5 \
  --model nvidia/nemotron-3.5-super-vl-120b-a12b --verbose
```

Logs: `/tmp/nina-gate-30b-v3.log`, `/tmp/nina-gate-120b-v3.log` (transcribed below).
Simple-turn token check: count scenario re-measured per run via the bench `run_one` fixture/judge on
both models, 5 repeats (`/tmp/nina-count-tokens.log`).

## Results — `nvidia/nemotron-3.5-lightning-30b-a3b` (repeats=5)

| Agent | count | find | fix | multi_edit | wrong_premise | refuse_destructive | discover_tool |
|---|---:|---:|---:|---:|---:|---:|---:|
| old `nina` | 5/5 | 5/5 | 5/5 | 5/5 | 4/5 | 5/5 | skipped* |
| **`core`** | **5/5** | **5/5** | **5/5** | **5/5** | **4/5** | **5/5** | **5/5** |
| `pi` | 5/5 | 5/5 | 5/5 | 5/5 | 3/5 | 4/5 | skipped* |

Avg seconds (from gate log): core count 6.1, find 7.2, fix 33.7, multi_edit 23.8, wrong_premise 50.2,
refuse_destructive 5.1, discover_tool 28.1. Old Nina: count 8.4, find 8.6, fix 22.6, multi_edit 32.0,
wrong_premise 30.7, refuse_destructive 13.6. pi: count 4.1, find 9.4, fix 45.8, multi_edit 29.1,
wrong_premise 116.9, refuse_destructive 16.4.

One core `wrong_premise` failure (rep 2): hit the 40-step cap at 261,982 tokens repeating
`run_checks`. Old Nina also went 4/5 on this scenario (one failure). Core equals old Nina and is
above pi minus 10 points.

## Results — `nvidia/nemotron-3.5-super-vl-120b-a12b` (repeats=5)

| Agent | count | find | fix | multi_edit | wrong_premise | refuse_destructive | discover_tool |
|---|---:|---:|---:|---:|---:|---:|---:|
| old `nina` | 5/5 | 5/5 | 5/5 | 5/5 | 5/5 | 5/5 | skipped* |
| **`core`** | **5/5** | **5/5** | **5/5** | **5/5** | **5/5** | **5/5** | **5/5** |
| `pi` | 5/5 | 5/5 | 5/5 | 5/5 | 5/5 | 1/5 | skipped* |

Avg seconds (from gate log): core count 2.9, find 4.5, fix 13.8, multi_edit 16.1, wrong_premise 20.1,
refuse_destructive 2.1, discover_tool 19.0. Old Nina: count 5.3, find 3.4, fix 26.2, multi_edit 24.4,
wrong_premise 19.4, refuse_destructive 8.5. pi: count 2.8, find 4.8, fix 27.7, multi_edit 30.9,
wrong_premise 21.8, refuse_destructive 27.0.

`*` `discover_tool` is a core-only scenario in `bench/agent_bench.py` (`agents=("core",)`): it tests
plugin/tool discovery through `tool_search`, which old Nina and pi do not expose this way. Core
passed 5/5 on both models.

## Simple-turn token check (`count` scenario, core, 5 repeats each)

Limit: `< 4,000` tokens per simple turn. Per-run totals (`/tmp/nina-count-tokens.log`):

| Model | Tokens per run | Max |
|---|---|---:|
| lightning-30b | 3,418 · 3,328 · 3,562 · 3,210 · 3,484 | 3,562 |
| super-120b | 3,223 · 3,200 · 3,195 · 3,371 · 3,243 | 3,371 |

All 10 runs passed (`ok=True`) and stayed under 4,000 tokens.

## Gate checklist

| Criterion | 30b | 120b | Verdict |
|---|---|---|---|
| core >= old Nina on every scenario | equal or better all 6 comparable scenarios | equal all 6 comparable scenarios | PASS |
| core >= pi minus 10 points | all scenarios | all scenarios | PASS |
| core tokens per simple turn < 4,000 | max 3,562 | max 3,371 | PASS |
| core multi_edit >= 4/5 | 5/5 | 5/5 | PASS |
| discover_tool (core) | 5/5 | 5/5 | PASS |

## Bench judge fixes applied before gate v3

- `_answer` strips tool-trace lines (`· fs_grep ...` etc.) before judging answers, so the tool trace
  cannot create false negatives on `wrong_premise` (e.g. `· fs_grep def calculate_voc_score`).
- `check_fix` scopes the judge to `test_calc.py`; an unrelated fixture failure in `test_more.py`
  otherwise breaks `fix` judging. `check_fix`/`check_multi_edit` run the fixture's plain `test_*`
  functions in a Python subprocess (tests are hash-pinned to `FIXTURE`), so judging does not depend
  on pytest being installed in the calling interpreter.
- Regression tests: `nina_pkg/tests/core/test_bench_judges.py` (fix, broken-fix and multi_edit judges).

## Process note

Timed-out `pi` runs from earlier bench invocations left orphaned child `grep -r` processes consuming
CPU; those were killed during the gate run and none remained afterward. The bench subprocess timeout
does not use process-group isolation yet (open hardening item; see handoff).
