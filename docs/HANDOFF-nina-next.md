# Handoff: Nina next milestones (2026-12-19, after the reliability floor)

Branch `agent/nina-core`, local commits only (owner: commit locally, no push/deploy). Gate: `cd nina_pkg && python3 -m pytest -q tests` (363 pass).
Ticket T-20261215-02. Earlier state: `docs/HANDOFF-nina-night.md`. Evidence: `docs/research/nina-harness-gap-analysis.md`,
`docs/research/nina-build-on-foundations.md` (decision: keep the Python core, vendor proven pieces; no fork, no plugin-in-pi).

## Done and verified (this session)
fuzzy+escape-tolerant fs_patch with closest-lines hint and python syntax guard; write-shrink guard; existing tests read-only unless the request
names them; run_command with read-only pipes/cd/python -c (Codex); model pinned per session; key pool (random start, Retry-After, never reuses a cooling
key, waits <=120 s then errors); adaptive planner, soft caps with reserve + hard ceiling, state-aware loop guard, verify-and-repair (harness runs
run_checks before accepting a final answer, <=2 repair rounds), verified=None when an existing test was edited (Codex); bench `--jobs N`, `--skip`.
Bench (30b, bench/harness_compare.py --tasks, 16 edit tasks): last run nina 16/16. Earlier runs on the same suite failed 1 task each: not proven stable.
Unmeasured: 120b on all 16, repeat variance, J Code/pi at equal concurrency, held-out tasks.

## Owner's goals for Nina (newest message)
Drive sessions, reason thoroughly, research, at or above Claude Code level; proactivity ("instinct"); standalone reach via MCP/API to any app
(TypeWhisper config/words, a new tool installed from the web and set up for the owner, a voice agent talking to Nina, content pipeline with viral
research). Owner wants usage and context kept small: work in short sessions, commit often, delegate.

## Overseer (the "observer" the owner means)
`~/Developer/overseer` (own git repo): read-only observer above Nina/Orca/Claude/Codex/jcode/omp/vault. State: v0, ONE check (`unfinished.py`),
Claude Code transcripts only, 4 tests, findings in `~/.overseer/findings.jsonl`, NOT scheduled, does not read Nina sessions, Codex sessions, idle.log,
bench results. So it was not configured to monitor this work. Boundaries (README): read-only, proposes never applies, independent of what it watches.

## Milestones (each ends with a live check, then commit)
M1 Overseer covers Nina: adapters for ~/.nina/sessions/*.jsonl, ~/.nina/logs/idle.{log,err}, ~/.codex/sessions, bench/results/*.jsonl; deterministic
   checks: claimed success vs verified flag, stopped (stalled/budget) turns, edited-test events, repeated identical failures, 429 bursts, goals blocked;
   a `report` command printing "what is wrong / what it should be / evidence" per finding; scheduled by its own launchd timer (ask owner before adding).
M2 MCP client in Nina (stdio JSON-RPC, tools/list + tools/call, allowlisted servers in config, secrets via env names only, each MCP tool risk-labelled
   and routed through before_tool). Live check: connect a real server and use a tool end to end.
M3 App reach: TypeWhisper config/word add (find its config or API first, `ls ~/Library/Application Support`), "install and set up a tool from the web"
   as a gated flow (research -> plan -> owner approval for installs -> verify), voice-agent link.
M4 Proactivity: goal intake from observations (overseer findings, repo state, vault CURRENT.md), owner-approved queue, idle tasks (state check,
   research with quote verification). Never act on outbound/paid/install without owner approval.
M5 Evaluation: held-out tasks from Nina's own failed runs; per-model/tier stats; 120b vs 30b on all 16 x3 repeats; J Code/pi at equal concurrency.

## Rules that stay
Workers headless: `codex exec -C <repo> -s workspace-write --config 'approval_policy="never"' "$(cat task.md)"` (a hook blocks shell text containing
the literal ".env": tell workers); `opencode run "$(cat task.md)"`. Never trust a report: read the diff, re-run the gate. One worker per file set.
Idle job: com.yegor.nina-idle, 300k tokens/day, sandbox ~/.nina/sandbox/nina; adopt her work by reviewing `git -C ~/.nina/sandbox/nina diff`.
