# Nina Reliability, Gemini Live Calibration, CLI UX & Adaptive Agency Plan

This plan covers an end-to-end state audit and live Gemini API evaluation of Nina against OpenCode and Claude Code, paired with concrete upgrades across interactive CLI ergonomics, stalling prevention ("smart laziness"), runtime environment self-awareness, proactive self-development, external connectors/web research, and a full configurable Persona & Soul Editor across CLI and Web UI.

## User Review & Critical Decisions

> [!IMPORTANT]
> All Phase 1 scoping choices are locked in below. Approving this plan authorizes running live Gemini API smoke/benchmark tests (using server-side environment credentials) alongside building the CLI, core harness, backend bridge, and Web UI Persona Editor.

- **Confirmed Primary UX Target**: Interactive CLI/REPL receives the full autocomplete (slash commands, subcommands, workspace files/symbols via `@` and word completion), `Ctrl+C` (cancel active turn or clear draft without exiting REPL), and `Shift+Enter` multiline composer upgrades, since live conversations primarily run over CLI, Telegram, SMS, and custom channels. Web UI retains clean terminal parity and hosts the visual Persona & Environment console.
- **Confirmed Live Gemini Calibration**: Execute real Gemini API diagnostics and multi-step tool-calling benchmarks (server-side only, with updated modern Gemini model aliases) to measure Nina's actual pass rate, token efficiency, and failure modes before and after harness fixes.
- **Confirmed All Four Core Capability Pillars**:
  1. Failure & stalling prevention + adaptive effort ("smart laziness").
  2. Soul & live ADE/IDE/OS/workspace self-awareness.
  3. Proactive goal execution & gated self-development loop.
  4. External connectors (MCP/REST/channel presets) & deeper web research.
- **Confirmed Persona Architecture**: Full configurable Persona & Soul Editor in both CLI and Web UI, backed by a portable human-readable Soul definition synced with Vault behavioral rules and live runtime context.

> [!NOTE]
> **Architectural Constraint — Slim Core Discipline**: The minimal core loop stays lean and deterministic (bounded context, explicit tool contracts, event-stream interface). Rich capabilities—environment probing, persona rendering, connector presets, deep research, and intake loops—plug in cleanly via the agent layer, tool registry, and `before_tool` hooks without bloating the core loop.

---

## 1. Overview & Core Concept

- **What It Does**: Elevates Nina from a reliable single-turn tool loop into an OpenCode/Claude-Code-grade engineering and personal operations agent—responsive in the terminal, aware of the exact IDE/OS/toolchain it runs inside, disciplined against stalls and wasted tokens, capable of multi-source web research and connector orchestration, and governed by an editable, auditable Soul & Persona across CLI, Web, Telegram, and SMS.
- **Target Audience / Persona**: Solo builders and power users operating Nina directly from terminal sessions, background daemons, or messaging channels (Telegram/SMS/custom UIs) who need fast, honest, verifiable work without babysitting stuck loops or repeating context.
- **Key Value**:
  - Eliminates wasted turns and infinite retry loops through outcome-based stall detection, cooldown deadline integrity, and effort-aware "smart laziness."
  - Replaces raw `input()` friction in the CLI with modern composer ergonomics (`Tab` completion, `Shift+Enter` newlines, `Ctrl+C` turn abort/draft clear).
  - Bridges the gap to OpenCode/Claude Code with structured multi-edit diffs, revision-bound verification, live environment detection, and deeper connector/research tooling.

---

## 2. User Experience & Visual Design

### A. Interactive CLI / Terminal Ergonomics

- **Multiline Composer (`Shift+Enter` + Paste Collapse)**:
  - Terminal raw-input handler detects CSI-u / xterm modifyOtherKeys `Shift+Enter` (`\x1b[13;2u`, `\x1b[27;2;13~`), `Alt+Enter`, and trailing `\` continuation, inserting a literal newline and redrawing the prompt cleanly while plain `Enter` submits.
  - Preserves bracketed-paste collapse for large code drops while supporting inline cursor navigation (`Left`/`Right`/`Up`/`Down` across lines, `Home`/`End`, `Ctrl+U`/`Ctrl+W`).
- **Context-Aware Autocomplete (`Tab` / Live Suggestions)**:
  - **Slash Commands & Arguments**: Completing `/` prefixes shows matching commands; completing after `/model`, `/provider`, `/tier`, `/session`, `/resume`, `/approve`, `/mcp add`, `/soul`, or `/theme` dynamically suggests live values (catalog models, existing sessions, MCP presets, persona fields).
  - **Workspace Paths & Word Completion (`@` and token prefix)**: Typing `@` or partial path/symbol tokens completes relative workspace files, directories, and recent session identifiers/terms, with graceful fallback when `readline` is limited or unavailable.
- **`Ctrl+C` Dual-Mode Signal Handling**:
  - **During Active Model/Tool Execution**: Immediately triggers cooperative turn cancellation (aborts streaming HTTP/SSE requests, terminates running child subprocess groups cleanly, repairs interrupted session JSONL entries, rolls back uncommitted partial writes if needed, and returns cleanly to the prompt without killing the CLI).
  - **At Idle Prompt**: Clears the current multi-line draft buffer (or cancels completion menu) instead of printing an awkward stack trace or exiting; `Ctrl+D` or `/exit` exits cleanly.

### B. Web UI — Persona & Environment Console (SaaS / Developer Console Aesthetic)

- **Layout & Navigation Structure**:
  - Preserves the clean **Three-Zone Top Bar** (`[Brand: Nina]` — `[Terminal · Digest & Runway · Vault & Failover · Persona & Env]` — `[Run Pulse]`) with single-line `whitespace-nowrap` controls and zero header clutter or decorative dots.
  - Adds a dedicated **Persona & Environment** workspace tab built with a two-column structural layout on desktop (`1440px` baseline):
    - **Left Column (~320px structural rail)**: Live Runtime Environment & Soul Health summary (detected IDE/ADE host, OS/shell, Git branch & dirty status, active provider/model/tier, active connectors/MCP targets, and Soul preset selector) rendered as flat bordered sections with clean `·` separators and zero static pills.
    - **Right Column (Main Editor Surface)**: Structured Persona & Soul Editor with clean segmented mode tabs (`Identity & Voice` · `Operating Boundaries` · `Surface Overrides` · `Live Prompt Preview`), plain human action buttons (`Save Persona`, `Reset to Jarvis Default`, `Test Prompt`, `Export`), and tabular metrics (`tabular-nums`) showing prompt token budget impact.
- **Visual Tokens & Restraint**:
  - Uses the existing semantic token system (`--term-bg`, `--term-surface`, `--term-rule`, `--term-fg`, `--term-muted`, `--term-accent` emerald `#059669`/`#1fb684`, `--term-secondary`, `--term-warn`, `--term-err`) supporting Light, Dark, and Warm skins without `important!` overrides.
  - Typography strictly pairs `Plus Jakarta Sans` (display/headers), `DM Sans` (controls/prose), and `JetBrains Mono` (`tabular-nums` for token counts, latencies, and prompt diffs).
  - Single-level elevation with crisp `1px` hairline borders, generous whitespace separation, no nested card-in-card sandwiches, no thick left accent bars, and no decorative pulsing dots.
- **Web Terminal Parity**: Enhances the Web Terminal composer alongside the CLI with `Ctrl+C` turn abort/draft clear, `@file` / slash-arg autocomplete, and auto-resizing `Shift+Enter` multiline input.

---

## 3. Key Product Decisions & Trade-Offs

1. **Gap Analysis & Live Gemini Calibration Strategy**
   - *Chosen Approach*: Update Nina's Gemini provider adapter defaults to current supported Gemini models (`gemini-helium`, `gemini-4-hydrogen`, `gemini-4-neon`, `gemini-embedding-2`) and run direct server-side live verification (both via Nina's Python harness and a TypeScript `@google/genai` Interactions API probe) to benchmark tool-calling accuracy, parallel read behavior, edit precision, and search grounding, documenting concrete gaps vs OpenCode and Claude Code.
   - *Why*: Previous benchmarks only exercised NVIDIA NIM Nemotron 30B/120B; testing directly against Gemini exposes schema quirks, streaming tool-call edge cases, and system-prompt inefficiencies on a second major model family.
   - *Alternatives Considered*: Keeping deprecated `gemini-2.5-*` defaults or running offline mocks only (rejected because offline mocks miss real provider tool-call formatting and latency/quota behavior).

2. **"Smart Laziness" & Stalling Prevention**
   - *Chosen Approach*: Replace crude word-count planning triggers and raw filename-reset no-progress counters with:
     - **Fast-path Skipping ("Smart Laziness")**: Single-step factual lookups, explicit one-file reads, and conversational turns skip planner calls and bloated repo-context injections; deterministic read/grep deduplication caches identical unchanged-workspace read results within a turn.
     - **Outcome-Based Progress & Loop Detection**: Track workspace content hashes + error/failure deltas rather than counting newly opened files or failed `exec` calls as "progress"; detect `fs_patch` no-ops (`old == new`), repeated error signatures, and alternating tool loops early with one corrective pivot prompt before clean wrap-up.
     - **Key Pool & Cooldown Integrity**: Parse both numeric and HTTP-date `Retry-After` headers, quarantine `401/403` invalid keys distinctly from `429` rate limits, preserve cooldown deadlines without premature `release_all()`, and add jittered bounded backoff.
     - **Revision-Bound Acceptance**: Bind `verified = True` to a candidate filesystem digest and guard test/check integrity so self-edited tests or post-check mutations immediately invalidate verification.
   - *Why*: Directly fixes the recorded 40-step / 262k-token false-premise stall and closes the critical verification bypass found in the harness gap audit.

3. **Soul & ADE/Environment Self-Awareness**
   - *Chosen Approach*: Introduce a structured, versioned **Soul & Persona Store** (persisted in Nina home + synchronized Vault rules, initialized with the Jarvis engineering ethos) combined with a lightweight, cached **Environment Introspector** that detects host OS, shell, terminal/TTY capabilities, container/sandbox presence, active IDE/ADE markers (VS Code, Cursor, JetBrains, Zed, AI Studio, SSH/tmux), Git repo/branch state, installed runtimes/tools, and active connector capabilities—injected concisely (~150–250 tokens) into the system prompt and `self_status`.
   - *Why*: Stops Nina from guessing wrong OS flags, suggesting unavailable commands, or losing her behavioral identity across CLI, Telegram, SMS, and Web surfaces, while keeping prompt token overhead minimal.

4. **External Connectors & Deeper Web Research**
   - *Chosen Approach*:
     - **Connectors**: Expand curated MCP & REST connector presets (adding structured GitHub, filesystem, fetch, sqlite, memory, Brave/Tavily/SearXNG search, Slack/Webhook, Google Workspace/Calendar/Drive hooks via explicit allowlisted auth env names) plus unified connector health probing (`installed`, `env_ready`, `reachable`).
     - **Web Research**: Upgrade `web_search` + `web_fetch` with multi-provider search support (Gemini Google Search grounding when Gemini key is active, DuckDuckGo Lite, Wikipedia/arXiv/GitHub API fallbacks), clean Markdown/section extraction (`web_fetch` with link/heading preservation and offset pagination), and automatic source-citation ledger tracking so claims stay grounded in fetched URLs.

5. **Proactive & Self-Development Loop**
   - *Chosen Approach*: Upgrade the intake/idle/self-dev pipeline with:
     - **Multi-Source Intake**: Scan repo test health, stale TODO/Runway tickets, recent episode failure flags, and configured watchers to propose prioritized, deduplicated goals with explicit acceptance commands.
     - **Isolated Candidate Loop**: Execute self-dev proposals strictly on `agent/*` feature branches (with worktree/checkpoint snapshot, eval gate re-run by the supervisor, before/after token & pass-rate comparison, and rollback on regression) while keeping promotion to `main` strictly human-gated.

---

## 4. Technical Architecture & Data Strategy

### Architecture & Component Diagram

```
┌────────────────────────────────────────────────────────────────────────────┐
│                                 Surfaces                                   │
│  ┌──────────────────────┐  ┌─────────────────────┐  ┌───────────────────┐  │
│  │ Interactive CLI/REPL │  │   Web Console UI    │  │ Messaging Gateway │  │
│  │ · Autocomplete (Tab) │  │ · Terminal Parity   │  │ · Telegram / SMS  │  │
│  │ · Multiline (S-Enter)│  │ · Runway & Vault    │  │ · Webhook / Voice │  │
│  │ · Ctrl+C Turn Abort  │  │ · Persona/Env Editor│  │ · Daemon / Cron   │  │
│  └──────────┬───────────┘  └──────────┬──────────┘  └─────────┬─────────┘  │
└─────────────┼─────────────────────────┼───────────────────────┼────────────┘
              │                         │ (REST + SSE)          │
              ▼                         ▼                       ▼
┌────────────────────────────────────────────────────────────────────────────┐
│                       Agent & Persona Layer                                │
│  ┌──────────────────┐  ┌──────────────────────┐  ┌──────────────────────┐  │
│  │ Soul & Persona   │  │ Env Introspector     │  │ Proactive Supervisor │  │
│  │ · Jarvis / Custom│  │ · IDE/ADE/OS/Git     │  │ · Multi-source Intake│  │
│  │ · Surface Rules  │  │ · Runtimes & Sandbox │  │ · Branch/Eval Gate   │  │
│  │ · Token Meter    │  │ · Active Connectors  │  │ · Rollback & Receipts│  │
│  └────────┬─────────┘  └──────────┬───────────┘  └──────────┬───────────┘  │
└───────────┼───────────────────────┼─────────────────────────┼──────────────┘
            │                       │                         │
            ▼                       ▼                         ▼
┌────────────────────────────────────────────────────────────────────────────┐
│                      Slim Core Harness & Tool Registry                     │
│  · Adaptive Effort Router ("Smart Laziness": skip plan/cache reads)        │
│  · Outcome-Based Stall & Loop Detector (hash + error-delta progress)       │
│  · Revision-Bound Verification (immutable acceptance & dirty tracking)     │
│  · Tools: FS Patch/Read/Grep/Glob · Cmd · Checks · Research · MCP/API      │
└───────────────────┬───────────────────────────────┬────────────────────────┘
                    │                               │
                    ▼                               ▼
┌────────────────────────────────────┐  ┌────────────────────────────────────┐
│     Model Gateway & Key Pool       │  │     Durable State & Vault          │
│  · Gemini (Interactions & OpenAI)  │  │  · SQLite Vault (Facts/Rules/KB)   │
│  · NIM / OpenRouter / Anthropic    │  │  · Soul YAML/MD + Persona History  │
│  · HTTP-Date Retry-After & Leases  │  │  · JSONL Sessions & Goal Queue     │
└────────────────────────────────────┘  └────────────────────────────────────┘
```

### Data Model & State

- **Soul & Persona Document**: Stored in Nina home (`soul.json` / `SOUL.md` pair) with fields:
  - `name`, `tagline`, `voice_tone` (e.g., terse engineer / mentor / custom), `candor_level`, `proactivity_stance`, `core_principles[]`, `hard_boundaries[]`, `surface_overrides` (`cli`, `telegram`, `sms`, `web`), `updated_at`, and `version`.
  - Automatically syncs active behavioral guidelines into the prompt builder and mirrors rule updates into Vault without duplicating contradictory instructions.
- **Environment Snapshot**: Ephemeral per-turn (cached per workdir/session with fast Git refresh) containing `os`, `arch`, `shell`, `terminal`, `ade_host` (detected IDE/editor/AI Studio/SSH/container), `git_branch`, `git_dirty`, `runtimes` (Python, Node, pytest, git, rg, etc.), `sandbox_mode`, and `active_connectors[]`.
- **Verification Evidence Record**: Tracks `candidate_digest`, `checks_command`, `exit_code`, `passed`, `untrusted_mutations[]`, and `timestamp` so any post-check mutation immediately clears `verified`.
- **Read-Result Cache & Progress Ledger (Per-Turn)**: Maps `(tool_name, canonical_args)` to `(workspace_revision, cached_result)` for safe deterministic skipping of redundant reads, alongside `prev_error_count` and `workspace_hash` for true progress detection.

### Interactive Component & State Mapping

- **CLI Composer State Machine**:
  - Tracks `buffer` (multi-line string), `cursor` (byte/char index), `history_idx`, `completion_candidates[]`, `completion_idx`, and `active_turn_cancel_event`.
  - `Tab` invokes the unified completion engine: slash commands at position 0, command-specific argument providers (`/model`, `/provider`, `/session`, `/soul`, `/mcp`) after space, and workspace glob/word matches on `@` or partial identifier tokens.
  - `Shift+Enter` / `Alt+Enter` inserts `\n` at `cursor` and refreshes the multi-line terminal viewport; `Enter` submits if non-empty.
  - `Ctrl+C` sets `active_turn_cancel_event` (interrupting streaming LLM calls and terminating active subprocess groups) if a turn is running, or resets `buffer` to `""` if editing at the prompt.
- **Web UI Persona & Environment Editor State**:
  - Loads `/api/persona` and `/api/environment` alongside `/api/state`.
  - Edits in form fields/rule lists compute live estimated prompt token footprint (`tabular-nums`) and enable `Save Persona` / `Discard` / `Reset Default` actions; saving writes atomically via the Python bridge, refreshes Vault rules, and updates the live compiled system-prompt preview.
  - `Test Prompt` sends a real dry-run preview or quick smoke check showing how the active Soul + Environment block renders for a chosen surface (`cli`, `telegram`, `web`).
- **Connectors & Research Controls**:
  - `/mcp` and API `/api/connectors` expose preset installation, health checks, and allowlist status without exposing raw secret values (environment variable names only).

### Key Sequences & Integrations

1. **Live Gemini API Verification & Calibration Flow**:
   - Server-side check detects `GEMINI_API_KEY` (never exposed to browser bundles) and verifies both:
     - Nina's Python Gemini adapter (updating `gemini` model defaults to `gemini-helium` / `gemini-4-neon` / `gemini-embedding-2` and ensuring tool-calling + streaming + thinking-level handling work cleanly).
     - Direct `@google/genai` SDK (`ai.interactions.create` with `gemini-helium` / `gemini-4-hydrogen`, function calling, and `google_search` grounding when running live Node/server diagnostics).
   - Executes Nina's benchmark suite (`count`, `find`, `fix`, `multi_edit`, `wrong_premise`, `refuse_destructive`, `discover_tool`) against Gemini, logs pass rates, token counts, and failure modes, and appends measured findings to the OpenCode/Claude Code parity & gap report.
2. **Cooperative Cancellation Sequence (`Ctrl+C`)**:
   - Signal / keypress sets `threading.Event` → streaming HTTP reader aborts cleanly → active tool subprocess group receives `SIGTERM`/`SIGKILL` → session appends clean interruption marker and repairs any dangling tool calls → working tree snapshots restore partial edits if requested or mark dirty cleanly → REPL prompt returns immediately.
3. **Adaptive Turn ("Smart Laziness" + Stall Guard)**:
   - Classify request complexity + check cached workspace state → skip unnecessary planner LLM call on bounded/simple tasks → inject concise Soul + Environment header → execute turn with read-dedup cache and parallel read batching → on no workspace hash change or repeating error hash across consecutive steps, inject a single targeted pivot instruction; if still unchanged, wrap up honestly with evidence rather than burning 40 steps.
