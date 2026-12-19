# What makes OpenCode / Claude Code great — and how Nina adopts it (core lane)

Date: 2026-12-19. Scope split (owner, this session): **Google Studio owns CLI
UI + rendering reliability** (the brief in `docs/HANDOFF-rebuild-brief.md` §3);
**this doc owns the agent core** — loop, context, permissions, subagents,
instructions, checkpoints, hooks, model routing. UI findings already researched
in `agent-cli-tui-ui-findings.md` are not repeated here.

Sources (primary, read this session):
- OpenCode source clone `/tmp/research-src/nina-gap-opencode` @ `ea61326`
  (installed binary is `opencode v2.6.4`); docs https://opencode.ai/docs
  (`/agents/`, `/permissions/` fetched 2026-12-19).
- Claude Code docs https://code.claude.com/docs (`how-claude-code-works`,
  `context-window`, `sub-agents` fetched 2026-12-19; `permissions`,
  `best-practices` Stop-hook per `agent-cli-tui-ui-findings.md:110-114`).
- Prior: `nina-harness-gap-analysis.md`, `nina-build-on-foundations.md`
  (decision stands: do **not** fork a harness or host Nina as a plugin).

## The thesis in one line

Neither wins on the loop — both loops are dumb (`call → tools → repeat`). They win
on **everything around the loop**: context economy (compaction summaries,
subagent firewalls, progressive disclosure), deterministic guardrails (permission
rules, hooks, checkpoints) instead of prompt pleading, and a model catalog with
real metadata (window, tools, reasoning) driving routing and budgets. Nina's
core already has the loop, the safety hook and measured model routing; it is
missing exactly those three layers.

## Patterns, evidence, Nina gap, adoption spec

### 1. Structured compaction with a verbatim tail (the big one)

- **OpenCode** (`packages/core/src/session/compaction.ts`, 1,475 lines):
  trigger at window − 15% reserve (`RESERVE_SHARE=0.15`, ≥16k free; unknown
  window ⇒ 200k, `UNKNOWN_WINDOW`). Summary via a *hidden `compaction` agent*
  using a fixed template — Objective / Requirements / Decisions / Work State
  (Completed·Active·Blocked) / Next Move / Relevant Files (≤15) / Important
  Context — plus rules (terse bullets, preserve exact paths/commands/errors,
  carry unanswered user requests forward verbatim). Recent tail kept verbatim
  beside the summary (tail share ≤40% of budget). Background precompute starts
  60k tokens ahead (`PRECOMPUTE_LEAD`) so the swap is instant. Token accounting
  is `measured` (provider-reported) + `estimated` (text since).
- **Claude Code**: same shape — auto-compact to a structured summary, `/context`
  breakdown by category, `/compact <focus>` guidance, "Compact Instructions"
  in CLAUDE.md, stops after repeated failed compactions (thrash error), reloads
  root instructions/memory/git-snapshot/≤5 recent file paths after.
- **Nina today**: `core/context.py` cuts old tool results to 120 chars at a
  fixed 20k-char budget. No summary, no window awareness, user never told.
  This is the direct cause of the 150–200k-token re-reading loops.
- **Adopt (P0)**: add `ctx` to the model catalog (§8); replace stubs with:
  summary entry (template above, cheap/fast model) + verbatim tail; trigger at
  85% of window; persist summary in the session JSONL; emit a `compaction`
  event (notice line is UI's job, event is core's). ~150 lines replacing
  `context.py`. Add thrash-stop: 3 failed compactions ⇒ stop turn with error.

### 2. Subagents as context firewalls, defined as data

- **OpenCode**: agents are config/Markdown (`.opencode/agents/*.md`): `mode`
  (primary/subagent/all), `model`, `permissions`, `steps`. Built-ins: `build`,
  `plan` (edit-denied), `general` (no sub-subagents), `explore` (read-only);
  hidden `compaction`/`title`/`summary` maintenance agents. Subagents run in
  child sessions, always background; parent receives a report on idle.
- **Claude Code**: same, plus `Explore`/`Plan` built-ins skip CLAUDE.md+git
  snapshot for speed, `isolation: worktree`, resume-by-ID, fork (inherit
  conversation, share prompt cache). Description budget: >15k tokens of
  subagent descriptions ⇒ warning (descriptions are context too).
- **Why it wins**: exploration reads never enter the main context; only the
  summary returns. This alone fixes Nina's "reads 200k then dies" failure mode.
- **Nina today**: one persona; `delegate.py` shells out to external J-Code
  workers via `lbx` (unit-tested, never used live). No in-process child session.
- **Adopt (P0/P1)**: in-process child sessions on the existing loop —
  `explore` (read-only tools, fresh context, cheap model), `reviewer`
  (read-only, reports findings with file:line), `general` (full tools, capped
  steps, no nested delegation). Definition = one dict (prompt, model, tools,
  permissions, steps) mirroring `Registry`/`Tool` shape Nina already has.
  `delegate` (lbx) stays as the cross-harness escape hatch.

### 3. Permission engine: ordered allow/ask/deny rules, not a boolean hook

- **OpenCode**: rules `(action, resource, effect)`, last match wins, no match
  ⇒ `ask`; saved approvals (`always` persists a pattern, never overrides a
  configured `deny`); multi-resource ops: any deny ⇒ deny, else any ask ⇒ ask.
  Shell checked per-subcommand by a scanner (compound commands decomposed).
  Agent rules append to global rules; a subagent uses its *own* permissions.
  Hard-deny `policies` sit above everything (org layer).
- **Claude Code**: modes Manual / AcceptEdits / Plan / Auto (background
  classifier blocks risky actions) / dontAsk / bypass; deny→ask→allow order;
  `.env` reads ask by default in OpenCode's base policy too.
- **Nina today**: `core/safety.py:94` `default_before_tool` returns allow/deny
  only — no `ask` path in core, no user rules, policy is code not config.
- **Adopt (P0)**: `PermissionRule{action(glob), resource(glob), effect}` in
  `~/.nina/config.yaml`, evaluated in `before_tool`; `ask` emits a
  `permission_request` event and blocks the tool until the UI answers
  (interface contract for Google Studio). Ship defaults: `read *.env* → ask`
  (except `.env.example`), `edit` on protected branch ⇒ deny (exists),
  shell unknown ⇒ ask in Manual mode. Modes: `plan` (no write tools declared),
  `auto` (current behaviour), `ask` (default for write/shell). Skip Claude's
  classifier mode — it needs a strong model; NIM tiers are too weak (unverified
  claim, so: revisit only with measured data).

### 4. Instructions hierarchy + progressive disclosure

- **OpenCode**: `session/instructions.ts` walks ancestors from cwd to root,
  merges instruction files, skips files >512KB; skills load descriptions
  always, bodies on use.
- **Claude Code**: CLAUDE.md hierarchy — root reloads after compaction,
  nested/subdirectory and path-scoped rules (`paths:` frontmatter) load on
  demand when a matching file is touched; auto-memory first 200 lines/25KB.
- **Nina today**: `core/prompt.py:23-27` reads root `AGENTS.md` xor
  `CLAUDE.md`, truncates to 1,500 chars. No ancestors, no path rules, no memory.
- **Adopt (P1)**: ancestor walk + merge (root→cwd order), `.nina/rules/*.md`
  with `paths:` globs injected when a tool touches a matching path, skill
  descriptions-only at startup (the vault skills loader already exists in
  legacy — port the *loading rule*, not the vault).

### 5. Todo as externalised working memory

- **OpenCode**: `todowrite` tool (content + pending/in_progress/completed/
  cancelled); full list resent each update; one-line summary (`2/5 completed,
  in progress: "…"`) is what surfaces to the user.
- **Nina today**: one-shot plan text (`loop.py` PLAN_ASK) injected once, then
  lost to compaction. No persistent task list ⇒ nothing forces "edit now".
- **Adopt (P1)**: `todo` tool (same schema), prompt rule "multi-step task ⇒
  todo first, exactly one in_progress", todo state written into the compaction
  summary's Work State (§1) so it survives. Cheap, and directly attacks the
  read-forever loop.

### 6. Checkpoints / rewinding via a shadow git repo

- **OpenCode**: `snapshot.ts` keeps a *separate* git dir per project
  (`<data>/snapshot/<project-id>/<hash-of-worktree>`) — captures trees without
  touching the user's repo; `revert.ts` stages a restore per-file to any
  message boundary; tree diffs answer "what changed this turn".
- **Claude Code**: checkpoints snapshot edited files; `Esc Esc` rewinds;
  explicit limits (files only, symlinks skipped, remotes not covered).
- **Nina today**: core tracks `edited[]` + `verified` but cannot restore;
  rollback exists only in legacy.
- **Adopt (P1)**: snapshot (shadow-git via plumbing commands Nina already
  allowlists, or copy-touched-files to `~/.nina/snapshots/<session>/<turn>/`)
  before the first write of each turn; expose `/rewind` and a per-turn diff
  summary event. Pure Python + `git` CLI — no new deps.

### 7. Hooks: deterministic guardrails outside the prompt

- **Claude Code**: `PreToolUse` (exit 2 ⇒ block, stderr becomes the model's
  error), `PostToolUse` (format/lint after every edit — the context-window
  timeline shows Prettier output re-entering context), `Stop` (exit 2 ⇒ turn
  cannot end; used to gate on tests), `SessionStart` re-injects context after
  compaction.
- **OpenCode**: plugin hooks incl. `experimental.step`; shipped `goal` plugin
  (kickoff/continuation/judge prompts, 50 rounds max, 3 stalls, wait limit).
- **Nina today**: verify-and-repair (`loop.py:319-333`) *is* a built-in Stop
  hook — keep it, it's the best piece in the core. `before_tool` is a fixed
  PreToolUse. Neither is user-extensible.
- **Adopt (P1/P2)**: hook config in `~/.nina/config.yaml`:
  `hooks: {pre_tool: [{matcher, cmd, timeout}], post_tool: [...], stop: [...]}`
  run as subprocesses with JSON on stdin (Claude's contract), exit-2 semantics.
  Built-ins remain defaults when no user hooks exist.

### 8. Model catalog with real metadata; routing on measured outcomes

- **OpenCode**: models.dev catalog (window, output limit, cost, modalities,
  reasoning/tool-call support), bundled snapshot + refresh; provider layer
  normalises streaming events across vendors — which is why OpenCode streams
  reasoning and Nina (hand-rolled, non-streaming) doesn't.
- **Nina today**: `core/models.py` seed knows only `tools: true/false/None`;
  routing by measured pass-rate is *ahead* of OpenCode — keep it. Missing:
  `ctx`, `max_out`, `reasoning` support flag, cost.
- **Adopt (P0, enables §1/§3)**: add those fields (seed values from NIM
  `/v1/models`, unknown⇒200k window like OpenCode); `effort` tiers already
  exist as `profile.py` tiers — surface the tier in the footer (UI lane) and
  use `reasoning`-capable models only where the tier benefits (measured).

### 9. Step budgets with a graceful last step

- **OpenCode**: per-agent `steps`; on the final step tools are removed and the
  model gets `MAX_STEPS_PROMPT` ("tools won't run; reply with what you did,
  what's left, and what to do next"). New user input resets the allowance.
- **Nina today**: `wrap_up()` (`loop.py:207-233`) does nearly this, but after
  overshoot, with a 6k-char compacted context. Already injects `steps_left`
  per step (`loop.py:277`) — good, keep.
- **Adopt (P0, small)**: make the *last* step itself tool-less with the
  did/left/next prompt (so the handover note is written by the model from full
  context, not reconstructed), and persist that note as the session's resume
  point. ~30 lines in `loop.py`.

### 10. What NOT to copy

Effect/TS server–client–ACP split, plugin marketplace, desktop app, Claude's
Auto classifier mode and prompt-cache games (NIM cache semantics unverified),
agent *teams*/swarm orchestration (unproven value here; `delegate` + subagents
cover the need), doom-loop permission (OpenCode v2 removed it — step limits +
compaction-failure stop do the job; Nina's repeat/stall guards stay).

## Interface contract owed to the Google Studio UI lane

Core emits (extends today's `Event` sink in `core/render.py`):
`text_delta`, `reasoning_delta`, `tool_start`, `tool_end`, `permission_request`
(blocking, UI answers), `compaction` (notice), `snapshot`/`rewind`, `todo_update`,
`turn_end{steps, tokens, verified}`. Streaming `*_delta` requires the §8/provider
work: real SSE decoding in `core/llm.py` (`chat(..., on_text)` already has the
signature — it is just never called incrementally today).

## Roadmap (core lane only)

| Pri | Item | Files | Size |
|---|---|---|---|
| P0 | Model catalog `ctx`/features + token accounting | `core/models.py`, `core/llm.py` | ~80 lines |
| P0 | Summarising compaction + verbatim tail + thrash-stop | `core/context.py`→new, `core/loop.py`, `core/session.py` | ~180 |
| P0 | Last-step tool-less handover | `core/loop.py` | ~30 |
| P0 | Permission rules (allow/ask/deny + modes) | `core/safety.py`→`core/permissions.py`, config | ~200 |
| P1 | In-process subagents: explore/reviewer/general | `core/subagent.py` (new), registry | ~250 |
| P1 | Todo tool + prompt rule | `core/tools_core.py`, `core/prompt.py` | ~60 |
| P1 | Instruction ancestors + path-scoped rules | `core/prompt.py` | ~80 |
| P1 | Snapshot/rewind (shadow git) | `core/session.py`, tools | ~150 |
| P2 | User hooks (pre/post/stop) | `core/hooks.py` (new) | ~120 |

Total ≈ 1,150 lines added to `core/` — still a small agent, and each item maps
to one showcase weakness in `bench/showcase/tasks.py` (compaction→multi-file,
subagents→parallel-review, permissions→scope-discipline, todo→own-failures).

## Questions for the owner (asked in chat too)

1. In-process subagents on NIM keys (spread across NIM_1..6) — OK to build, or
   keep delegation external-only via `lbx`/J-Code for now?
2. Permission default: Claude-style `ask` before write/shell (Manual) as the
   default mode, or keep today's permissive `auto` and make `ask` opt-in?
3. Snapshot/rewind: shadow-git (OpenCode way, needs `git` plumbing) vs
   copy-touched-files (simpler, clunkier diffs)?

Suggested default if you don't answer: yes to subagents, `auto` default with
`ask` for `.env`/outside-workdir only, shadow-git snapshots.
