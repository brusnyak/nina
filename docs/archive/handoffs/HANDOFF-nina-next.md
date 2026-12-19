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

## State update (2026-12-19, ~04:20)
- M1 done (overseer repo commit 60fa41d): Nina/Codex adapters, 7 deterministic checks, `python3 -m overseer report --since 24h` (needs the repo-local
  runtime or `python3 -m overseer` from the repo; `-I` only works after the editable install in README). First run: 87 findings (25 high); top highs are
  false positives (conversational Codex text flagged as a success claim): precision unknown, owner labels needed. NOT scheduled: owner approves the plist in README.
- M2 done at the transport level (commit d2424ac): stdlib MCP stdio client, lazy start, env-name allowlist, risk=exec unless readOnlyHint; verified live
  against the installed Chrome DevTools MCP (init, 25 tools, structured error). A successful browse call is NOT yet verified. 376 tests pass.
- M3 research: docs/research/nina-app-reach.md. TypeWhisper has a local HTTP API (/v1/status etc.; read routes verified live, writes not exercised) and an npm MCP wrapper (not installed). Next: wire it through MCP/HTTP with owner approval for writes.
- Process capture: docs/research/process-capture-and-replication.md (J Code on NIM_5). 3 claims spot-checked true (local session_report/retro scripts, agentskills.io, Stop/SessionEnd hooks); Voyager/Reflexion/ACE entries are search-snippet only. Proposal: Stop hook -> ~/.agents/logs/sessions.jsonl -> curator drafts SKILL.md -> owner approves -> skill_mgr add; /new-agent starter from the Nina flow. Needs owner approval (new hook).

## State update (2026-12-19, ~05:10, session 2)
- Owner approved: SessionEnd hook (`~/.claude/scripts/session_capture.py` -> `~/.agents/logs/sessions.jsonl`; used SessionEnd not Stop = one record per session; settings.json backup `.bak-20261219`) and overseer hourly launchd (`com.yegor.overseer`, verified kickstart, empty err). TypeWhisper is only a TEST target for generic reach (MCP/API/config), not a goal in itself.
- Overseer 988824f: `success_claims` resets per user turn; flags only same-turn write + stale/failed check (27 tests). Remaining 10 hits are mostly real: Nina bench sessions claim "tests pass"/"done" while the harness's own run_checks results are not in the transcript. Fix in flight: Nina event log `<state>/events/<session>.jsonl` (task C), then overseer reads it as check evidence.
- Nina fixes: turn_end carries redacted model error (6164554); pipe refusal tells the model to drop the pipe/use run_checks (64e224b). Found by dogfooding: Nina stalled 5x on `pytest | head`. 377 tests pass.
- Dogfood data: Nina (30b) on "write MCP fixture+tests" burned 300k tokens, wrote a fixture importing non-stdlib `jsonrpc` and tests at wrong paths: discarded. Existing tests/core/test_mcp.py already covers crash/timeout/bad/huge/error/env/risk offline. The missing piece is ONE successful live tools/call against a real server: the auto-mode classifier denied `npx -y chrome-devtools-mcp@latest`; owner must run it or allow it (command in report).
- lbx jcode workers: A ok (overseer fix applied), B timed out x3 (900 s each), C failed ("Tool 'todo' is not allowed" in jcode). A worker also left stray files in the main repo (test_mcp_e2e.py, stderr.out): lbx isolation leak, trashed.
- Spec written: docs/specs/M4-proactive-intake.md (proposed-status goals, owner-only approve, overseer findings -> proposals). Not built yet.
- 05:40: event sidecar built by me (Nina 120b used 219k tokens on it with zero file changes: dogfood failure, logged). Nina `sessions/events/<id>.jsonl` (auto_check, final_verification, repair_round, turn_end; redacted, bounded, never raises); overseer reads it (commit in overseer repo), harness-verified turns are not flagged. 382 Nina tests, 31 overseer tests. Live: a real Nina run wrote the sidecar; the model ran run_checks itself so only turn_end was logged. Note: stale sessions logged before this change still show the old false positives.
- Open for owner: live MCP success call (`npx -y chrome-devtools-mcp@latest` was classifier-denied); run it yourself or allow it. Overseer findings need your labels (true/false) to measure precision.
- 07:00 session 2 end: escalate tool + harness rescue, api_call, scaffold_agent, M4 intake (Codex built it; I re-ran its gate: it blamed its sandbox for 6 failures, they passed outside it), all live-checked. See docs/NINA-STANDALONE.md. 426 tests. Next: M5 evaluation (repeat variance, 120b vs 30b, held-out tasks from failed runs), hardening of Nina-written code (bounds checks), Exa-keyed MCP success, voice-agent link, content pipeline.
- 08:00 wrap-up: default model now super-vl-120b (owner config + catalog; backups `*.bak-20261219`). `delegate` tool, write-guard fix, run_checks project root, overseer `scorecard`. Hand-driven tasks + log export: docs/SHOWCASE.md, bench/showcase/. Owner drives Nina and Pi directly from here. 437 tests.
