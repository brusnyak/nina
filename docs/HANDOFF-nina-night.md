# Handoff: Nina overnight development (2026-12-19)

Branch `agent/nina-core`, everything uncommitted by owner's order (no commit/deploy until a stable version; local commit only if asked).
Ticket: T-20261215-02. Gate: `cd nina_pkg && python3 -m pytest -q tests` (330 passed at last run).

## Operating model (owner's instruction)
Claude is the thin reasoning layer: spec, plan, delegate, review, re-run the gate. Workers run in LIVE Orca terminals and are steered by
`orca terminal send/read`: Codex (`codex -C <repo> -s workspace-write -a never "<prompt>"`), OpenCode (`opencode --auto -p "<prompt>"`, free
DeepSeek), Nina herself (terminal "Nina (watch)", dogfood), Crush/OMP when useful. Never trust a worker's report: read its diff, run the gate.
Spread NIM keys (429s hit when one key is shared: pi/jcode/Nina/launchd at once).

## What exists (verified this session)
- core loop, tiers (profile.py; measured upgrade needs >=30 runs), commands (commands.py), markdown render, self_status (allowlist),
  keys (keys.py: env, <home>/keys.env 0600; front CLI also loads ~/.nina/.env), redaction, child-env scrub, token cap before effects,
  context digests (Codex), no-progress guard (Codex), Ctrl+C repair, fs_grep path fix, fs_write shrink guard, fs_patch fuzzy match.
- Idle machinery: goals.py (sqlite queue, atomic lease), idle.py (supervisor; only the supervisor verifies; `cmd:` acceptance goes through
  tools_core.command_refusal), CLI `nina --goal-add/--goals/--idle-once`.
- launchd job `com.yegor.nina-idle` (every 600 s, `nina --idle-once --workdir ~/.nina/sandbox/nina`, logs ~/.nina/logs/idle.{log,err}).
  Sandbox = rsync copy of the repo with its own git on branch `agent/night`; Nina edits only there. Adopt her work by reviewing
  `git -C ~/.nina/sandbox/nina diff` and porting by hand. Remove job: `launchctl bootout gui/$(id -u)/com.yegor.nina-idle`.
- Bench: `bench/harness_compare.py` (Nina vs pi vs J Code, same task/models/gate; results bench/results/harness_compare.jsonl).

## Findings that change the plan (evidence)
1. Passing the scripted gate did not predict real use. Real edit task "add /version": 30b and 120b both burned ~200k tokens with no edit (before fixes).
2. Causes found by using her: fs_grep silently empty for absolute path; fs_write overwrote a file with a truncated copy (-85 lines);
   fs_patch exact match failed on whitespace; run_command forbids the shell habits models rely on (cat | head, cd); hard token caps end
   turns early; plan/checkpoint/nudge extra calls.
3. pi (4 tools: read, bash, edit, write; short prompt; real bash; edit with fuzzy match; no planner, no budgets) passes the same task with
   120b in 26 s. See bench numbers in docs/specs/standalone-keys-and-hardening.md (Milestone 3).

## Roadmap (ordered; each step ends with a live check, not only tests)
A. Reliability floor (now): close the gap to pi/J Code on real edit tasks at 30b and 120b. Method: bench N>=3, read failing traces, fix the
   harness (not the prompt first). Candidates: relax run_command (allow pipes via a vetted mini-shell or a real bash behind the path/branch
   guard), drop the planner call for short tasks, raise or remove token caps for edit tasks, one-shot read-before-write rule.
B. Steering: lines typed mid-turn injected before the next model call (needs a loop hook; Ctrl+C already works).
C. Practice mode: scheduler (done), goal intake (Nina proposes goals into the store, owner approves), idle tasks: vault organise, project
   state check, research with quote verification (code checks the quote exists on the fetched page).
D. Safe self-development: candidate runs from the sandbox on a separate process/identity (Oracle VM), her gate/judge/hooks write-protected,
   promotion only after an external gate and the owner. Never let her edit tests that define her acceptance.
E. Evaluation: held-out real tasks from her own logs; judge by outcome (diff + gate), track per model/tier/version.
F. Only then: money experiments (owner said hold), channels (Telegram), voice.

## Open questions for the owner
- Commit locally on agent/nina-core? (left uncommitted)
- Oracle VM as the self-dev sandbox?

## Night state (written 2026-12-19, late)
- Bench 8 tasks x {nina,pi,jcode} x 30b running: /tmp/hct.log, bench/results/harness_compare_tasks.jsonl. Read it first; analyse failures per task.
- Goal 2 ("Add a /version slash command") reopened for the launchd job; check `nina --goals`, ~/.nina/logs/idle.log, `git -C ~/.nina/sandbox/nina diff`.
- Done since the roadmap above: B (steering), part of A (fuzzy patch, write guard). Next: finish A using the 8-task bench, then pin the model per session.
