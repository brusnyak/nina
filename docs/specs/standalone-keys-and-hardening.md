# Standalone keys and hardening (2026-12-19)

## Familiar command syntax

Problem/user: normal model shell habits exhausted goal-run budgets on blanket refusals.
Evidence: tools_core.command_refusal rejected pipes, cd and inline Python before execution.
Scope: run_command orchestrates read-only pipelines without a shell, accepts workspace cd followed by
one command, and permits python3 -c with the same scrubbed environment and timeout as scripts.
Read utilities use a strict option grammar; sed permits numeric line selection and substitutions with
print/global/count flags, never file writes or execution. macOS cat translates GNU -A/-E/-T display flags.
Paths resolve inside the workspace (including symlinks); redirects, substitutions, arbitrary chaining,
unsafe pipeline stages and existing blocked git operations remain refused. Python code has the same
permissions as existing Python scripts; cwd is not an OS sandbox. The idle verifier keeps its single-argv contract.
Acceptance: regression tests cover allowed syntax, traversal, symlinks, operators, sed writes and inline timeouts;
gate: `cd nina_pkg && python3 -m pytest -q tests`.

Problem: Nina only finds API keys in the process environment, which in practice means the owner's personal `fnox`
launcher. A standalone Nina must find keys without any personal tool, never expose their values, and learn only from
verified outcomes. Source: Codex read-only review of the uncommitted diff (/tmp/codex-review-nina.txt) and the owner.

Acceptance (each has a test):
1. Keys: sources in priority order: process env; `$NINA_HOME/keys.env` (KEY=VALUE lines, must be mode 0600, else ignored with a
   one-line warning). No dependency on fnox; fnox, 1Password, direnv or plain `export` all work because they only set env.
2. `self_status` returns an explicit allowlist of fields (model, tier, provider, key count, key NAMES, workdir, version). A synthetic
   secret placed in any other field never appears.
3. Subprocesses started by `run_command` do not inherit key variables. `/trace` and JSON events redact values of known key variables.
4. Tier learning: a run counts as measured success only when verified or independently judged, not merely "final answer".
5. Token cap is checked before executing the next tool batch; wrap-up call has its own small allowance.
6. HTTPS total deadline cancels the live TLS socket (web.py); test with a trickling TLS response.
7. Bench judges require the source citation (codename scenario) and reject repo exploration (mirror scenario).

Work split (disjoint files, one owner each):
- Claude (main): 1, 2, 3, 4, 5 -> core/keys.py, tools_core.py, render.py, loop.py, __main__.py, tests/core/test_keys_security.py
- Codex worker: 6 -> core/web.py, tests/core/test_web.py only
- OpenCode worker (free DeepSeek): 7 -> bench/agent_bench.py only
Gate for all: `cd nina_pkg && python3 -m pytest -q tests` must stay green. Claude re-runs it before accepting any worker result.

## Result (2026-12-19)
Done and verified (230 passed): 1 keys.env loader (core/keys.py), 2 self_status allowlist, 3 child env scrub + trace/JSON redaction,
4 unjudged runs no longer move pass rates, 5 token cap before tool effects, 6 TLS deadline (already present, verified by reading
web.py and test_web.py), 7 bench judges (OpenCode deepseek-v4.1-flash-free; selftest 4/4 PASS, diff read by Claude).
Not tested red-first: item 5's test was written together with the fix.

## Dogfood findings, next work (live session, Orca terminal "Nina (watch)")
- Steering: a message typed mid-turn is only queued in the terminal buffer and runs after the turn ends (correction applied after 123k tokens).
  Needed: Ctrl+C cancels the turn cleanly (session kept), and lines typed during a turn are injected as steering before the next model call.
- Waste: "list files, one line each" took 12 steps / 123k tokens; compaction dropped glob results, she re-read files and hit the repeat guard.
  Needed: compaction keeps the last glob/grep result per path set; a "summary of what I already read" survives compaction.
- Self-knowledge: she said she cannot modify her own code although she has fs_patch in her workdir. Fix prompt/self_status (workdir, capabilities).

## Milestone 2 (2026-12-19): idle supervisor works end to end (299 tests)
Live sessions: Codex (context compaction digest, loop no-progress guard, cheap wrap-up), OpenCode/DeepSeek-free (goals.py durable queue, idle.py supervisor),
Nina herself (dogfood), Claude (review, keys, command policy, Ctrl+C, CLI wiring). Claude re-ran the gate and read every worker diff.
Found by review: idle verifier ran any `cmd:` without the command allowlist -> now one shared policy (tools_core.command_refusal).
Found by dogfood: fs_grep silently returned nothing for an absolute path_prefix (fixed, now errors on an unmatched prefix);
Ctrl+C left no repair path (Session.repair_interrupted); the 30b and the 120b both failed a 2-file edit task (200k tokens, no edit): still open.
First real idle run: `nina --goal-add ... --acceptance "cmd: python3 -m pytest -q nina_pkg/tests/core"`, `nina --idle-once` -> Nina worked it
(4 steps, 14k tokens), the supervisor ran the acceptance itself, goal marked done.
Open: mid-turn steering injection (needs loop.py hook), edit-task reliability, scheduler (launchd/cron needs owner approval), Oracle VM sandbox.

## Milestone 3 (2026-12-19 night): why pi looked more reliable, and the head-to-head
Task: "add a /version slash command" in a clone of the sandbox baseline (failing test present), gate = that test passes and the test file is unchanged.
Bench: `python3 bench/harness_compare.py` (results bench/results/harness_compare.jsonl). N is small: treat as direction, not proof.
| model | Nina | pi | J Code |
|---|---|---|---|
| 120b (1 run) | pass 38 s | pass 26 s | pass 31 s |
| 30b (3 runs, after fixes) | pass x3: 51, 50, 32 s | pass 1/3 (210 s; others failed, one with a 429 and a wrong relative import) | pass x3: 52, 62, 82 s |
| 30b, Nina BEFORE fixes (1 run) | FAIL: fs_write overwrote commands.py with a truncated copy (-85 lines) | | |
pi's 429s are partly self-inflicted (Nina's key pool and the launchd job share the NIM keys); rate-limited runs retry once, so read pi's numbers as lower bound.
Why pi/J Code are steadier (source: pi dist/core system-prompt.js, tools/edit.js, bash.js): 4 tools (read, bash, edit, write); real bash ("use bash for ls, rg, find");
edit takes oldText with fuzzy matching (trailing whitespace, smart quotes, CRLF) and multi-edit; short system prompt; no planner call, no step/token
caps. Nina had: exact-match-only fs_patch, fs_write that could shrink a file silently, a restricted run_command that forbids the shell habits models
carry (pipes, cd, -c), a planner call plus checkpoint/nudge messages, hard token caps. Fixed this round: fuzzy fs_patch, fs_write shrink guard (both
test-first). Not yet changed: run_command restrictions, planner call, token caps (candidates for the next bench round).
Also done: mid-turn steering (steer.py by Codex + loop hook + REPL wiring; verified live: correction injected before her next step, she dropped the
files she was told to skip), 8 edit tasks (bench/edit_tasks.py by OpenCode, 8/8 red->green check), 8-task bench running overnight
(bench/results/harness_compare_tasks.jsonl, log /tmp/hct.log).
Side finding: with the model unset, Nina's auto router switched from the 120b to the 30b between two turns of one conversation. Decide: pin per session.

## Adaptive roadmap 2, 4, 5, 7 (2026-12-19)

Problem/user: productive Nina goal repairs exhaust fixed allowances, bounded tasks pay for planning,
no-op writes evade guards, and mutable tests can grant false verification. Scope: loop/profile/idle
and their regression tests only. Acceptance: red-first regressions for all four items, then the full
`cd nina_pkg && python3 -m pytest -q tests` gate. No commit; provider work belongs to the lead.

- **2 — acceptance integrity:** pre-existing test edits without an explicitly named test yield
  `verified=None` with a reason. Idle hashes tests, check material and acceptance configuration at
  verifier creation and compares before and after execution. Source-only changes remain eligible.
  Deterministic changed/deleted/unchanged tests measured; temporary tampering followed by restoration
  and process isolation remain unmeasured/unprotected by hashes alone.
- **4 — adaptive planner:** file/test targets, precise requests and strong tiers skip planning;
  ambiguous multi-phase work may plan even when short. Decisions and reasons appear in trace events.
  Deterministic routing measured; model completion/latency benefit unmeasured.
- **5 — soft caps:** actual file changes or decreasing reported failure counts earn up to two
  50% extensions, with a ceiling of twice the initial allowance. Repeated commands and unchanged
  writes earn no extension. Workspace content changes from commands also count. Missing usage gets
  a response-size estimate; the step ceiling still applies. Budget stops reserve one direct
  `run_checks` execution, respecting the tool policy. Provider calls can overshoot reported token
  ceilings because usage arrives afterward; no further effects are allowed beyond the ceiling.
  Deterministic productive/blocked/reserved-check paths measured; live 63–73k repair benefit,
  provider retries and exact request-side token accounting remain unmeasured.
- **7 — state-aware guards:** patch old==new and same-byte writes do not clear repeat memory or
  reset no-progress counters; alternating detection includes observations. Deterministic same-byte
  and repeated no-op regressions measured; live model efficiency remains unmeasured.

Session evidence: six new regressions first failed (54 existing targeted tests passed), then the
focused loop/idle/discipline suite passed. The full gate encountered unrelated restricted-home writes
and macOS sandbox subprocess failures; final gate output is reported in the handoff. No external
provider benchmark or independent harness review was run. Ticket/vault writes are outside this
assignment's allowed file scope; this section is the owning in-repo record for the lead to link.

## M2: configured stdio MCP tools (19 December 2026)

Problem/user: Nina needs external app tools through the core's existing tool hook.
Evidence: the registry supported Python plugins but had no MCP discovery/transport.
Scope: stdlib stdio JSON-RPC client, config reader, lazy registry discovery and one
startup registration line. No dependencies, installs or remote transports.

Configure an explicit server list in ~/.nina/config.yaml:

```yaml
mcp_servers:
  - name: local_app
    command: /absolute/path/to/server
    args: []
    env_names: [APP_TOKEN]
    enabled: true
    allow_tools: [lookup]
```

Only listed, enabled commands run. Environment entries are names, never values;
the child receives only PATH, HOME and explicitly named variables. Omit allow_tools
to expose all advertised tools; an empty list exposes none. Server startup waits
until registry search or an MCP tool lookup needs discovery. Names are
mcp__<server>__<tool>, with the advertised input schema; risk defaults to exec,
and becomes read only for boolean readOnlyHint=true. Normal before_tool policy
can deny execution. MCP risk labels are metadata, not an additional approval UI.

The client initializes with 2025-06-18 and accepts 2025-03-26 or 2024-11-05
negotiation, acknowledges initialization, paginates tools/list, and calls only
listed/allowed tools. Requests serialize per server, with bounded writes/reads,
10-second deadlines, 4 MiB wire limit and 32k-character returned-output limit.
Output truncation is explicit; exceeding the wire limit closes the connection.
Configured environment values and known Nina secrets are redacted from call
results. Stderr is drained and logged as byte counts only; peer error text is
withheld. Transport failures close/reap the process; atexit closes active servers.
Discovery failures are recorded in Registry.errors.

Acceptance: fake subprocess tests cover initialization/fallback, list/call, RPC
errors, crash, timeout, malformed JSON, huge results, unknown tools/servers,
allowlists, disabled servers, environment filtering, redaction, process cleanup,
risk labels and hook denial. The required full gate returned 6 failed, 370 passed:
restricted ~/.nina writes and sandbox subprocess exit 71 prevented a green gate.
An installed Chrome DevTools MCP server negotiated 2025-06-18 and listed 25 tools;
list_pages returned a structured Target closed error, so successful browser
operation remains unverified. No packages installed. Ticket T-20261215-02:
this section is the in-scope change record; external ticket/vault writes are
excluded by this task's file restriction.
