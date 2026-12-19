# Nina reliability: current truth, operating model, and the bar

Updated 2026-12-19 (after gen4 merge). Read this instead of the older handoffs
(`docs/archive/handoffs/`, `docs/HANDOFF-*.md` are history, not current state).

## Current truth (verified this session)

| Thing | State |
|---|---|
| `origin/main` | `c4a8354` = Google Studio gen4 (`46aa212`, `6f173ee`) + intake fix + bridge-test fix + `core/todo.py` + `core/permissions.py` + merged research docs. **458 tests pass.** |
| `~/Developer/nina` checkout | `main` @ `c4a8354`. Crush's legacy-CLI WIP preserved on local branch `agent/crush-legacy-cli-wip-backup` (`1ffe663`, not pushed — obsolete on gen4). Untracked `bench/results/` left alone. |
| Installed `nina` (pipx) | gen4, reinstalled from this checkout. Live smoke on NIM_2: edit task fixed + `verified`, independently re-checked with pytest. |
| Default model | `nvidia/nemotron-3.5-super-vl-120b-a12b` (owner config); `--model auto` routes per measured stats. |

### The `nina update` trap (bit us 2026-12-19)

`nina update` uses the **git_checkout method from the current directory's repo**.
Running it in a stale checkout silently *downgrades* the installed binary to that
checkout's HEAD (happened: gen4 install replaced by `57aa45a` old-CORE REPL, which
is why the UI looked old again). Rules:

- Only run `nina update` inside `~/Developer/nina` on `main` @ current `origin/main`.
- Or reinstall explicitly: `pipx install --force './nina_pkg[all]'` from this checkout.
- After any update: `nina --version` + check `…/site-packages/nina/agent/runner.py` exists.

### UI known issues (Google Studio lane, not yet fixed)

- In Orca panes (piped stdin, not a real tty) the gen4 composer prints
  `(draft empty — use /exit or Ctrl+D to quit)` under the prompt. In a real
  terminal the composer (Tab complete, Shift+Enter, bracketed paste) works.
- Reasoning still renders as 160-char one-liners in the trace; no token streaming
  yet (see gaps below). These are presentation items — the event seam exists.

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

Unit tests green (458 now) is necessary, not sufficient — the owner is right not
to feel certain from that. Before daily-driver trust, measure on gen4:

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

1. Wire `core/todo.py` + `core/permissions.py` into the loop/prompt/safety
   (modules exist, tested, unused — `agent/permissions` ask-mode needs the
   `permission_request` event for the UI lane).
2. Token-streaming LLM (`core/llm.py` still reads whole responses; SSE decode).
3. Summarising compaction + model `ctx` in catalog (patterns doc §1/§8) —
   replaces silent 120-char stubs; largest single reliability lever for long tasks.
4. Last-step tool-less handover note (patterns doc §9).
5. Snapshot/rewind via shadow git (owner decision, patterns doc §6).

## Pending owner decisions

- ~~Register NIM_7 (and NIM_6) in `~/.config/fnox/config.toml`; add lbx J-Code workers for NIM_2/3/4/7~~ — **done 2026-12-19** (keys registered + injection verified; workers `jcode-nim_1..7` in `~/.lbx/workers.json`).
- Multi-provider JCode workers (Groq/OpenRouter/Google via `lbx-jcode-worker-p`): script delegated; entries to add per provider once a live tiny run passes its gate (Groq free TPM may block JCode's large prompt — see inventory).
- Run the full reliability battery (bench repeats + 12 showcase tasks, Nina on
  one key vs Pi on another) now for a baseline, then fix gaps and re-measure —
  recommended — or wire gaps first and measure once.
