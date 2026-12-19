# Nina reliability: current truth, operating model, and the bar

Updated 2026-12-19 after the Orca CLI check. Read this instead of the older handoffs
(`docs/archive/handoffs/`, `docs/HANDOFF-*.md` are history, not current state).

## Continue here

The installed `nina` command now includes the composer and Ctrl+C fixes.
To start Nina from a fresh Orca terminal:

```sh
cd ~/Developer/nina
nina
```

Use the CLI for supervised work. The Orca screen confirmed live inference and
correct Shift+Enter alignment after the raw-mode redraw fix. The terminal prints
the answer after the turn and shows a short reasoning preview. The transport
already emits text deltas, but the terminal renderer does not display them.
CLI presentation and the measured reliability battery are the next lanes.

## Current state

| Thing | State |
|---|---|
| `origin/main` | `94cda06` per `git ls-remote`. Streaming and permission test patches landed, along with the earlier streaming, todo and compaction wiring. |
| Checkout suite | **496 passed** with `PYTHONDONTWRITEBYTECODE=1 python3 -B -m pytest -q -p no:cacheprovider`. |
| Installed `nina` (pipx) | Linked to the local checkout. Verified bare `nina update` outside the repo and bare `nina` with model Auto in Orca. Earlier Orca verification confirmed Ctrl+C clears a draft, then exits the empty prompt with code 0. |
| Model routing | The banner and `/model` show the active mode. Auto resolves each turn by task type. Bare `/model` also shows the last selected model for the session. Use `/model <id>` for an explicit pin and `/model auto` to restore routing. |
| CPU | Three process snapshots found transient pytest children. After pytest, a Brave renderer (~31%) and WindowServer (~23%) led that sample, with Orca (~0.6%) and J Code (~1.5%). The earlier fan incident was not reproduced. |

### Updating Nina

The installed launcher is linked to `~/Developer/nina/nina_pkg`. Start a new
process to pick up local changes. `nina update` follows that source from any
directory, fast-forwards a clean checkout with an upstream, and reports when
local changes prevent a pull. `nina --version` shows the checkout revision and
`+local` when the package tree has changes. A packaged VCS install reports the
commit recorded by the installer.

Select a different local source with `nina update --from /path/to/nina`.
Select packaged remote main with `NINA_INSTALL_CHANNEL=main nina update`.
This explicitly switches the launcher to remote main. Local edits become
available to remote installs once they are committed and published there.

The launcher's provenance comes from its loaded checkout or installer metadata.
Update verification runs in isolated Python, so the current directory and
`PYTHONPATH` cannot mask a stale package. The old updater looked for a checkout
in the caller's working directory, which caused the downgrade to `57aa45a`.

### Terminal UI follow-up

- In the installed launcher, Ctrl+C dismisses an open completion menu, clears a
  draft, or exits an empty prompt. A separate Orca pane verified draft clearing
  and exit. The running-turn handler cancels the turn and keeps the session.
  Restart any running session to load the fix.
- Review the busy-turn interaction and transcript presentation against the
  gen4 design. Take an Orca screen reading after each interaction change.

## Operating model: who decides, who observes

Owner stays decision-maker for goals/permissions/config. The **main agent session
(me) is the orchestrator**: plan → spec each task → delegate disjoint bounded
tasks → gate → re-verify myself → merge → test Nina directly → log. Workers
never self-certify; a green gate + my re-run is the evidence standard.

### Tool/resource inventory (checked 2026-12-19)

| Resource | Status | Evidence / notes |
|---|---|---|
| J-Code via `lbx`, workers `jcode-nim_1..7` | Working, flaky | Workers for NIM_1–7 registered in `~/.lbx/workers.json` (2026-12-19). Landed gated: intake fix (nim_1), todo (nim_6), permissions (nim_5), compaction (nim_4), keylog (nim_7), SSE parser (nim_2). Failures seen: nim_5 `agentgrep not allowed` crash, nim_1 timeout + cooldown (`workers_exhausted`), lbx gate-from-root import trap (test files must `sys.path.insert(parents[2])`), worker patches polluted with `.pytest_cache`/`__pycache__` if worker runs pytest bare. Orchestrate ≥3 workers in parallel on disjoint files; main session integrates + re-verifies. |
| NIM keys NIM_1–NIM_7 + Google/Groq/OpenRouter | Registered in fnox global config | `~/.config/fnox/config.toml` now registers NIM_6, NIM_7, OPENROUTER_API_KEY, GOOGLE_STUDIO_API_2/3/4 (added 2026-12-19; injection verified for NIM_6/7). Provider probes via JCode (tiny live runs, 2026-12-19): **Google works** — `gemini-3.5-flash-lite` on GOOGLE_STUDIO_API_2 (`gemini-2.5-flash` is retired for new users, 404 with pointer to 3.5-flash-lite); **OpenRouter free works** — `nvidia/nemotron-3.5-super-vl:free` on OPENROUTER_API_KEY (6s). **Groq blocked**: `llama-3.3-70b-versatile` retired (404), `gpt-oss-120b` free TPM 8000 < JCode prompt (~9k tok, 413). Multi-provider worker `~/ai-context/scripts/lbx-jcode-worker-p` (provider/key/env/model; created by jcode-nim_6, contract-fixed + committed in ai-context) wired as lbx entries `jcode-google` (GOOGLE_STUDIO_API_2 → GOOGLE_API_KEY, gemini-3.5-flash-lite), `jcode-google3` (GOOGLE_STUDIO_API_3), `jcode-openrouter` (nvidia/nemotron-3.5-super-vl:free) — both probed end-to-end via gated lbx runs 2026-12-19 (google applied clean; openrouter gate passed, apply collided only with the identical probe file). Groq entry deliberately absent (TPM above). Google free-tier limits are per-model (owner-pasted tables; exotic models mostly Not-supported on Free) — see `docs/research/harness-comparison-2026-12-19.md`. |
| Nina directly (`nina -p`) | Works on gen4 + streaming | Live samples: answer ✓, edit ×2 ✓ verified, wrong-premise ✓, post-streaming answer on NIM_7 ✓ (installed build reinstalled 2026-12-19, `core/sse.py` present). Still anecdotes (n≈6), **not** a reliability measurement (see bar below). |
| Pi | Stopped 2026-12-19 (owner instruction). Binary: `~/.local/bin/pi`, wrapper pins NIM_1 via fnox. Restartable for showcase comparisons. |
| Overseer (observer) | **Working and recording** | launchd `com.yegor.overseer` loaded; `~/.overseer/findings.jsonl` live (905KB, updated today); `cd ~/Developer/overseer && python3 -m overseer report --since 24h` → 139 findings (21 high). Reads Nina sessions + event sidecar, Codex sessions, idle logs. Caveat: precision unlabelled — some HIGHs are bench-harness claims the sidecar now covers; owner labels needed to measure. **Key monitoring**: Nina logs every pool attempt to `~/.nina/key-usage.jsonl` (key name/index/model/tokens, never values; `core/keylog.py`); overseer `key-spread` check (commit `fb80c0f` in overseer repo, 34 tests pass) flags one key serving >80% of ≥20 calls. Note Nina's pool round-robins over *all* injected keys incl. `~/.nina/.env`'s `NVIDIA_API_KEY` — for single-key experiments that key must be absent. |
| Tickets | `~/.claude/scripts/ticket`, Nina work under `T-20261215-02` | Log every change (cmd, exit, note). |
| Bench/showcase | `bench/agent_bench.py`, `bench/showcase/tasks.py` (12 tasks, setup+export) | Not yet run end-to-end on gen4 — that's the reliability bar below. |

### Lessons already learned the hard way (don't repeat)

1. Gate commands run from repo root: test files need the `sys.path.insert(parents[2])` line, or lbx discards good work.
2. Tell workers `PYTHONDONTWRITEBYTECODE=1 python3 -B -m pytest -q -p no:cacheprovider` or patches arrive polluted and lbx apply-conflicts.
3. Two failed delegations on one task ⇒ fix it in the main session; don't burn quota retrying flaky workers.
4. `nina update` in a stale checkout downgrades the install (above).
5. A worker's green self-report means nothing until the gate + my re-run pass (one worker claimed "verified" with a root-run gate failure).

## The reliability bar (what "trust her" requires)

The daily-driver gate requires measured outcomes in addition to the passing suite.

1. **Bench gate**: `bench/agent_bench.py --repeats 5` on 120b + 30b vs pi —
   criteria in `docs/specs/minimal-core.md` (within 10 pts of pi per scenario,
   <4k tokens/turn simple, multi_edit ≥4/5 both models).
2. **Showcase battery**: all 12 tasks in `bench/showcase/tasks.py` hand-driven
   through Nina (and Pi on the same model, different key), logs via
   `export_logs.sh`; each task's stated pass criteria checked by a human/orchestrator, not the model.
3. **Variance**: each edit-class task run 3× — reliability is the worst run, not the best.
4. **Overseer trend**: high-severity findings on Nina sessions trending down across runs; false-"verified" claims → zero.

Until 1–2 are measured on gen4, treat Nina as experimental: fine for supervised
tasks in scratch/sandbox dirs, not for unattended work on real projects.

## Known gaps before the bar is reachable (core lane, ordered)

The [foundation audit](research/nina-foundation-audit-2026-12-19.md) covers the
GitHub and sibling-project failures, provider usage evidence, CodeGraph and voice relay.

1. Render live `text_delta` events in the CLI with correct interrupt, tool and
   final-answer behavior. Provider streaming and plain-JSON fallback already have tests.
2. Measure long-turn behavior with the wired summarising compaction and catalog context limits.
3. Last-step tool-less handover note (patterns doc §9).
4. Snapshot/rewind via shadow git (owner decision, patterns doc §6).

## Proactive reliability milestones

1. Make tool denials actionable. Carry the structured reason into the next
   decision. After a protected-branch denial, stop the write attempt and request
   an authorized worktree. The reported model investigation took 28 steps and
   kept trying writes after the denial. Capture that as a regression case.
2. Record routing and verification as evidence. Surface requested mode, fallback,
   selected model and route reason. Bind completion to the acceptance check and
   the exact revision or artifact. Compare fixed-model runs against another
   harness on the same fixtures, then evaluate escalation separately.
3. Exercise an approved goal through interruption and recovery. The existing
   intake, SQLite proposal and lease queue, and independent verifier provide the
   pieces. Verify pause, restart, lease expiry, stable action IDs and one
   completion notification on a real recurring workflow before expanding it.
4. Give each connector explicit read, draft and execute permissions. Show the
   approval, evidence and result in one timeline. Add connectors when a workflow
   needs them.

Comparison references: [Claude Code lifecycle controls](https://code.claude.com/docs/en/features-overview),
[OpenCode permissions](https://opencode.ai/docs/permissions/),
[Gemini agent](https://blog.google/intl/en-au/products/explore-get-answers/the-new-gemini-agent-australia/),
[OpenAI dots](https://help.openai.com/en/articles/20001530-getting-started-with-your-dot),
and [Meta Muse](https://about.fb.com/news/2026/11/muse-is-rolling-out-to-more-people-around-the-world-muse-does-the-work-you-stay-in-control/).

## Pending owner decisions

- ~~Register NIM_7 (and NIM_6) in `~/.config/fnox/config.toml`; add lbx J-Code workers for NIM_2/3/4/7~~ — **done 2026-12-19** (keys registered + injection verified; workers `jcode-nim_1..7` in `~/.lbx/workers.json`).
- The multi-provider J Code script landed in ai-context at `b85707c`. Configured
  worker names observed here are `jcode-google`, `jcode-google3`, and
  `jcode-openrouter`. Live probe evidence is in the inventory above.
- Run the full reliability battery (bench repeats + 12 showcase tasks, Nina on
  one key vs Pi on another) now for a baseline, then fix gaps and re-measure —
  recommended — or wire gaps first and measure once.
