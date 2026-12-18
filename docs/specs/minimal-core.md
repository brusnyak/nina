# Spec: minimal Nina core (18 Dec 2026)

## Problem
Nina answers simple repo questions less reliably than pi, which has a similar design but 4 default tools. Evidence from this session:
- Nina sends 23 tool declarations (10.5k chars) plus a long system prompt on every turn: about 9.4k to 11k tokens for a one-tool question.
- `fs_glob` returned wrong counts (substring match). Fixed in 3818670; the model then answered correctly 3/3 on 120B and 2/3 on the default 30B.
- The footer "verified" only covers edit checks, so it appeared next to a wrong answer.
- Google's course papers (Agent Tools & MCP, Nov 2025): fewer, granular tools; concise outputs; many tool definitions degrade tool choice; evaluate end to end first, then trajectory.

## User
Owner and agents using Nina as a dev environment, later Telegram and voice channels on top.

## Scope
1. Default turn loads a small tool set: `fs_read`, `fs_glob`, `fs_grep`, `fs_patch`, `fs_write`, `run_command`, `run_checks` (7). Everything else (vault, kb, github, web, org, external, skills, backlog, evolution) stays but is discovered on demand through one `tool_search` / `tool_load` tool (the "tool retrieval" idea in the course), or via skills.
2. The system prompt for simple turns is cut to identity, rules and the small tool list. VOC and org context load only when VOC picks them.
3. The "verified" label is only shown when a check actually ran against the claim; otherwise omit it.
4. `bench/agent_bench.py` is the acceptance harness and runs in CI-less local mode, with pi as the baseline.

## Out of scope
Replacing the Python core with pi. Decision rule below.

## Decision rule (data, not taste)
After step 1 and 2, run `bench/agent_bench.py --repeats 5` on two models. If Nina's pass rate is within 10 points of pi on every scenario and tokens per turn are under 4k, keep the Python core. If not, rebuild the core as a thin layer on pi's RPC mode (pi is MIT, has RPC, JSON and SDK modes, and extensions) and keep only vault, channels, daemon and persona.

## Acceptance
- `with-env NIM_2 -- python3 bench/agent_bench.py --repeats 5` shows nina >= baseline numbers recorded below and no scenario worse than before.
- `pytest nina_pkg/tests nina_pkg/nina/evals` green apart from the pre-existing `test_command_allowlist` item until fixed.
- Tokens per simple turn reported by the CLI footer under 4k.

## Baseline (nemotron-3.5-lightning-30b-a3b, 18 Dec, after the fs_glob fix, before the diet; 3 repeats, keys NIM_1-4 rotated on 429)
| agent | scenario | pass | avg s | tokens per turn |
|---|---|---|---|---|
| nina | count | 3/3 | 4.4 | ~9.4k |
| nina | find | 3/3 | 6.0 | ~24k |
| nina | fix | 3/3 | 17.1 | 75k-85k |
| pi | count | 3/3 | 2.4 | not reported |
| pi | find | 3/3 | 4.6 | not reported |
| pi | fix | 3/3 | 13.0 | not reported |

Reading: reliability is at parity on these easy tasks once the tool bug is fixed (an earlier run showed pi at 0/3 only because of 429s, which is why the bench now rotates keys and excludes rate-limited runs). The gap is cost and speed: Nina is 1.3x to 1.8x slower and spends 9k to 85k tokens per turn. So the diet targets tokens first. Harder scenarios (multi-file edit, wrong-premise question, refusal of a destructive command) still need to be added before any decision to replace the core.
