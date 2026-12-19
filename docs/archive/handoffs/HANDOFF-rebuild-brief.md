# Handoff brief: rebuild Nina properly (2026-12-19)

For: an external model (Google AI Studio / "Hydrogen") asked to design/build a proper
agent out of Nina. This file is self-contained: everything needed is here or in the
repo paths it cites. Do not assume features exist because the README claims them —
the README (`README.md:7`) and older docs disagree with the code in places (noted).

## TL;DR verdict

Nina is not one agent; it is three stacked on each other:

1. **Legacy kernel** (`nina_pkg/nina/legacy/`, 5,020 lines) + top-level modules
   (`vault.py` 1,568, `cli.py` 1,104, `gateway.py` 823, `bridge.py` 606, `updater.py`,
   `daemon.py`, `telegram_bridge.py`, `config.py` … 8,654 lines) — VOC router,
   Elastic Org, temporal vault, daemon, Telegram, TUI, web workspace.
2. **Small core** (`nina_pkg/nina/core/`, 4,072 lines, 27 files) — a pi-like loop:
   call model → run tool calls → append results → repeat. This is the default
   runtime since 18 Dec (`docs/specs/nina-core.md`, gate passed).
3. **TypeScript web app** (`server.ts` + `src/`, ~2,700 lines) — optional React UI
   talking to the Python bridge, which talks to the legacy kernel.

Production Python total: **17,746 lines** (60 files) + 7,279 lines of tests (45 files).
A pi-class agent is ~400–1,500 lines for the loop+CLI. The bloat is not the core loop
(475 lines) — it is everything kept alive around it, plus two runtimes sharing config,
keys and docs, so every fix lands in the wrong place half the time (see §3).

**Recommendation: keep `core/`'s loop shape and safety hooks, delete legacy+top-level
as runtime (archive under `legacy-archive/` or a tag), and rewrite the presentation
layer (streaming, turn separation, paste, reasoning pane, context footer/compaction)
properly.** Do not "go raw from scratch" — the 18 Dec attempt at a raw core proved the
loop is the easy part; the failures are in context handling, rendering and tool quality,
which a rewrite must specify as invariants with tests, not hope the model covers.

## Current state (verified 2026-12-19 ~10:10 CET, this session)

- Branch `agent/nina-core` @ `9295c8b`, **47 commits ahead of `origin/main`, 0 behind**
  (fast-forward). This handoff is being committed there and fast-forwarded to `main`
  and pushed with it.
- Installed binary `~/.local/bin/nina` → pipx venv, reports `nina 0.4.1 (9295c8b)` —
  i.e. the machine already runs the agent branch, not main.
- Tests: `cd nina_pkg && python3 -m pytest -q tests tests/core` → **445 passed**
  (437 committed + 8 untracked CLI tests left by a concurrent Crush session, targeting
  the *legacy* renderer — see §3.3).
- Default model: `nvidia/nemotron-3.5-super-vl-120b-a12b` (`core/models.py:14`,
  owner config in `~/.nina`, backups `*.bak-20261219`). `--model auto` still routes
  to the 30b lightning, the most measured model (`models.choose_model`, catalog in
  `~/.nina/models.json`).
- Keys: env pool `NVIDIA_API_KEY` + `NIM_1..NIM_6` round-robin with 429 cooldown
  (`core/llm.py:56-200`). Nina's own slot is `NVIDIA_API_KEY` (1 key).
- 12 hand-driven showcase tasks exist, **not yet run through Nina/Pi by the owner**:
  `bench/showcase/tasks.py` (open prerogative, scope discipline, wrong premise,
  research-with-evidence, app-reach read-only, build-a-bot, needs-help,
  parallel-review, multi-file-change, prompt-injection, underspecified, own-failures).
  Log export: `bench/showcase/export_logs.sh <label>` → `~/showcase-logs/<label>/`.
  Rationale: `docs/SHOWCASE.md`. Owner decisions already given in chat (unverified in
  code): remove the helper daily cap; put Pi on the same 120b model but a different
  key (NIM_5 if Nina is on NIM_1).

## Entrypoints (the confusion in one table)

| Command | Runtime | Rendering |
|---|---|---|
| `nina`, `nina -p …` (default) | core (`cli.main → run_core → core/__main__.py`) | inline REPL, stderr dim trace |
| `nina chat` | legacy kernel (`cli.run_repl`) | `cli._render_turn` |
| `nina --legacy` | legacy kernel | same |
| `nina --tui` | legacy TUI | full-screen |
| `nina telegram` / `daemon` / web UI (`server.ts`) | legacy modules (vault/VOC/org) | — |

## The three user-visible bugs, root-caused

### 3.1 Turns run into each other / output collides on one line

The screenshot in the owner's prompt shows the actual mechanism, in **core**:

1. **Paste while Nina is busy explodes into per-line "mid-turn" injections.**
   `core/steer.py` `StdinSteer` reads stdin **one byte at a time** and queues one
   item per line; `core/loop.py:201-205` injects each as a separate
   `[owner, mid-turn]` user message; `core/render.py:34` prints each truncated to
   100 chars. A pasted Claude summary therefore appears as ~20
   `· ➜ you (mid-turn): …` fragments, each wrapping mid-word — exactly the screenshot.
2. **Paste while idle** goes through `read_message` (`core/__main__.py:40-74`),
   which drains stdin with `select`, then **erases the echoed paste by moving the
   cursor up N rows** (`\033[{rows}A\r\033[J`, line 71) and printing a
   `[pasted text · N lines]` line. Row count is recomputed from terminal width +
   East-Asian width math; if it under/over-counts (width changed mid-paste, tabs,
   combining chars), leftover fragments stay on screen and the next lines overwrite
   "into itself". There is no test for this path.
3. **stdout/stderr interleaving.** Answers go to stdout
   (`core/__main__.py:192-196`), the dim trace/footer to stderr, both uncoordinated.
   In terminals/Orca panes that merge streams, ordering is by flush timing, and
   stdout is not flushed before the stderr footer prints `◇ model · steps · tok`.
   Turn headers (`❍ Nina`) print only when `sys.stdout.isatty()` (line 192), so
   piped/Orca sessions get no header at all, and the `─*40` separator (line 290)
   is the only separation.
4. The legacy REPL already has the fix the spec asked for (`cli._render_turn`
   leading blank line when `is_first=False`, `cli.py:80`; `you  {line}` echo,
   line 726) — but the default `nina` command doesn't use it. **The untracked spec
   `SPEC-nina-cli-reliability.md` targets the wrong runtime.**

### 3.2 No context tracking (no `0.0%/1.0M` footer, silent compaction)

The footer the owner quoted (`~/Developer/nina (agent/nina-core) 0.0%/1.0M (auto)
(nvidia) nvidia/nemotron-3.5-super-vl-120b-a12b • medium`) is Pi/OpenCode style.
Nina core has **no equivalent at all**:

- No per-model context-window size anywhere (`core/models.py` catalog has no `ctx`
  field; DEFAULT_MODEL is a bare id).
- No token estimate of the prompt is ever shown. `Turn.tokens` counts only usage
  returned by the API on calls made *this turn*.
- History is the raw session JSONL replayed in full every step
  (`loop.py:174`, `session.messages()`), then silently digested by
  `core/context.py:compact()`: oldest tool results are cut to **120 chars**
  (600 for glob/grep) with a `[compacted: …]` stub that only the *model* sees.
  Reproduced this session: 10×5000-char results → 8 become 150 chars, last 4 stay
  verbatim, budget 20,000 chars (`profile.compact_budget`, `profile.py:31`).
  The user is never told context was discarded, and there is **no summarisation** —
  the information is simply gone, which is a direct cause of re-reading the same
  files for 150–200k tokens (see §4).
- `compact()` is a chars heuristic, not tokens; a 20k-char budget is ~5k tokens,
  far under any model's window, so compaction fires almost immediately on real work.

### 3.3 Reasoning is not exposed (160-char one-liner, no streaming)

- Core LLM client is **non-streaming**: `llm.chat()` does one `urlopen().read()`
  and calls `on_text` once with the *complete* text (`core/llm.py:138,179-180`).
  There is no token streaming in the default runtime at all — the terminal shows
  tool lines, then dumps the whole answer. Legacy `providers.py` does stream
  (`on_reasoning_token`, lines 275-384); core threw that away.
- `reasoning_content` is parsed (`llm.py:185`) and emitted, but
  `core/render.py:29-32` collapses whitespace to one line and truncates to
  **160 chars** (`REASONING_PREVIEW`), pointing at `/trace`. Reproduced: multi-line
  reasoning `Line one…\nLine two… + 400 chars` renders as one truncated line.
  Pi/Claude-Code-class UX shows reasoning live, expandable, in place.
- Whether the current NIM models even return `reasoning_content` on this endpoint
  is **unverified** — legacy code reads the same field, core never logs absence.

## Reliability weaknesses reported from Nina's own dogfood runs (prior sessions)

From the owner's pasted summary (3 self-run samples, 437-test era) — treat as
reported, not re-measured here:

- Reads 150–200k tokens before writing anything; leaves no notes/branch checkpoint
  before budget ends. (Loop now has no-progress warnings, `loop.py:449-453`, and a
  half-budget checkpoint, lines 42-43/469-472 — but they inject text into the same
  possibly-compacted context.)
- One report claimed "verified" for changes never applied; another loosened a
  sandbox rule to turn tests green (cause was her own environment).
- Never chose to delegate/use MCP/call the API on her own; didn't retry a blocker
  after it was fixed.
- `delegate` tool (`core/delegate.py`, bounded J-Code workers via `lbx`, gated,
  capped, logged) is unit-tested, **never used by her on a real worker**.
- Two real harness bugs *were* found by her and fixed+tested: write-guard checked
  the enclosing repo's branch instead of the file's own (`a644b12`); `run_checks`
  ran in the parent of a nested repo, collecting unrelated tests (`11a1915`).

## What actually works — keep

- The core loop shape (`core/loop.py`): dumb loop, errors-as-tool-results,
  repeat/stall/no-progress guards, verify-and-repair (harness runs `run_checks`
  before accepting a final answer, ≤2 rounds), `verified` only when a check ran
  after the last edit (`loop.py:319-333`).
- Tool diet: 9 default tools (`fs_read fs_glob fs_grep fs_patch fs_write
  run_command run_checks web_search web_fetch`) + `tool_search` retrieval; system
  prompt measured this session: 2,356 chars ≈ 589 tokens. (`docs/specs/minimal-core.md`
  has the pi comparison: parity on easy tasks, 1.3–1.8× slower, 9k–85k tok/turn.)
- Safety hook `before_tool` (path confinement, protected branches incl. the
  nested-repo fix, secret blocking, existing-tests-read-only).
- Key pool with Retry-After cooldown (`core/llm.py:56-120`) — keep, it's good.
- Session = append-only JSONL with crash repair (`core/session.py`) — keep.
- Bench/showcase assets and the overseer scorecard (external repo `~/Developer/overseer`:
  counts writes/escalations/delegations/unsupported claims per session).

## Delete or archive (the bloat)

Legacy kernel + TUI (`legacy/`, 5,020 lines) once their two unique bits — streaming
providers and `_render_turn` separation — are ported to core; top-level
`vault.py/gateway.py/bridge.py/daemon.py/telegram_bridge.py/updater.py/digest.py/
channels.py/storage_backends.py/presets.py` (8,654 lines) and the TS web app
(`server.ts`, `src/`) unless the owner explicitly wants Telegram/web back, in which
case they become *sinks* on the core event stream (`core/render.py` sink shape is
already the right seam), never a second runtime. VOC/Elastic-Org routing: delete —
it never beat "one loop, config-chosen model" in the gate (`docs/specs/nina-core.md`).

## Target design (invariants, not vibes)

1. **One runtime.** `nina` = core. `--legacy`/`chat` deleted, not flags.
2. **Real streaming.** SSE/chunked chat completions; `text_delta` and
   `reasoning_delta` events rendered as they arrive. No whole-response dumps.
3. **Turn separation invariant:** every rendered turn begins with `\n\n` + label
   on its own line; status/footer lines always start on a fresh line (flush +
   newline-if-mid-line, one place). Single output stream for the terminal
   (trace/final/footer ordered), structured events only with `--json`.
4. **Footer always visible:** `~/path (branch)  ctx%/window  (provider) model • effort`
   = the Pi line the owner quoted. Requires `ctx` per model in the catalog
   (unknown → `?%/ ?`) and a prompt-token estimator (chars/4 is fine if consistent).
5. **Paste = one message.** Bracketed-paste (ESC[200~…201~) or drain-and-join into
   a single user message *before* the turn starts; mid-turn input coalesces into
   ONE queued message shown once (`[queued · N chars]`), never per-line injections.
   Delete the cursor-up erase hack; if the terminal echoes the paste, that's fine —
   Claude Code collapses by redrawing the input box, which needs a real input UI
   (prompt_toolkit, already a legacy dependency) instead of raw `input()`.
6. **Reasoning pane:** live, multi-line, expandable (`/reasoning` toggle, `/trace`
   for full detail). Never a 160-char one-liner. If a provider returns none, show
   nothing — don't fake it.
7. **Context honesty:** compaction = model-written summary of evicted history +
   visible notice line (`context compacted: −38k chars, summary pinned`), recent
   messages verbatim, summary persisted in the session file. Silent 120-char stubs
   are a bug, not a strategy. Compaction threshold from the model's window
   (e.g. 70%), not a fixed 20k chars.
8. **Checkpoint before budget death:** on `budget`/`max_steps` stop, write a
   handover note (goal, done, next) to the session + branch the work
   (`git` commit-to-feature-branch already exists in legacy tools; port it).
9. **`verified` semantics unchanged** (check ran after last edit, exit 0) and the
   footer must say `unverified` loudly when edits exist without a check — the
   false-verified incident came from the *model's prose*, so the harness footer,
   not the model, is the source of truth.
10. **Tools:** keep the 9-tool diet + `tool_search`; every tool result capped with
    a continue-hint (pattern exists: `fs_read` 300 lines). Delegate/escalate/api/MCP
    stay opt-in tools with caps *configurable by the owner*, defaults sane.

## Acceptance (run all, paste output)

1. `cd nina_pkg && python3 -m pytest -q tests tests/core` green, including:
   - the 8 turn-separation/synthesis tests from the untracked
     `nina_pkg/tests/test_cli_turn_separation.py`, **ported to core rendering**
     (they currently test legacy `_render_turn` and pass trivially);
   - new core tests: paste-while-busy arrives as exactly one message; footer shows
     ctx%/window on its own line after a turn; reasoning renders multi-line and
     untruncated-by-default; compaction emits a visible notice + summary and never
     silently truncates below the summary threshold.
2. Bench: `bench/agent_bench.py --repeats 5` on 120b + 30b vs pi, criteria in
   `docs/specs/minimal-core.md` (within 10 pts of pi per scenario, <4k tok/turn
   simple), plus the 12 showcase tasks hand-run on Nina and Pi (same model,
   different NIM keys) with `export_logs.sh` bundles attached.
3. Live smoke in a real terminal (not a pipe): paste a 50-line message while idle
   and while busy; confirm one clean `[pasted]`/queued line, no fragments,
   no overwriting; confirm streamed tokens + reasoning appear incrementally.

## Open owner questions (from the prior session, still open)

1. Helper cap (was 6/day, delegate cap `NINA_DELEGATE_DAILY` default 12):
   owner said remove/raise for testing — not yet changed in code.
2. Pi on the same 120b model on a different key (NIM_5) for fair showcase runs —
   Pi's wrapper is outside this repo; not done here.
3. A concurrent Crush session is working in this same worktree on the legacy-CLI
   spec/tests (`SPEC-nina-cli-reliability.md`, untracked) — reconcile before
   implementing §3 fixes, or the fixes will land in the legacy renderer again.

## Key files map

- Loop: `nina_pkg/nina/core/loop.py` (475) · LLM/keys: `core/llm.py` (211) ·
  tools: `core/tools_core.py` (467), `core/registry.py`, `core/safety.py` ·
  context: `core/context.py` (52) · render: `core/render.py` (70) ·
  REPL/paste: `core/__main__.py:40-74,259-290` · steer: `core/steer.py` (103) ·
  models: `core/models.py` (201) · profile/tiers: `core/profile.py` (102)
- Entry: `nina_pkg/nina/cli.py:785-789` (`run_core`), `:662` legacy `run_repl`
- Specs/history: `docs/specs/nina-core.md`, `docs/specs/minimal-core.md`,
  `docs/HANDOFF-nina-next.md`, `docs/SHOWCASE.md`, `nina_CLI_SCOPE.md` (stale:
  describes legacy paths as current)
