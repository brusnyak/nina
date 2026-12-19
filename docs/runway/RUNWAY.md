# Nina Autonomous Runway Specification

> **Core Principle:** Do not build a bloated monolith trying to compete with Google, X, or Palantir. Keep Nina as a lean, durable, self-verifying kernel ("the airline runway") that delegates heavy lifting to proven open-source infrastructure and advances future capabilities one verified `feature/` branch at a time.

---

## 1. Proven Open-Source Routing Stack (Stop Rebuilding Routers)

| Need | Recommended Tool | How Nina Integrates |
|---|---|---|
| **Multi-provider fallback (100+ models)** | **LiteLLM** (`pip install litellm` or `litellm --config` proxy) | Set `provider: litellm` or `router: litellm` in `~/.nina/config.yaml`; Nina automatically fails over on `429` / usage limits and persists cooldowns in `~/.nina/vault.db`. |
| **Zero-ops model aggregator** | **OpenRouter** | Set `OPENROUTER_API_KEY` in `~/.nina/.env` as primary or fallback tier. |
| **High-concurrency local proxy** | **Bifrost** (Go binary) | Run Bifrost on `localhost:8000/v1` and set `provider: openai_compatible` + `base_url`. |
| **Claude Code CLI usage-limit rollover** | **Claude Code Router (`@musistudio/claude-code-router`)** | Run `ccr start` on `127.0.0.1:3456` with Gemini/NIM/OpenRouter fallbacks so external CLI sessions keep running after hitting Anthropic 5-hour limits. |

---

## 2. Database & Memory Scaling Path

- **Stage 1 (Active Now — Zero Infrastructure):** SQLite WAL (`~/.nina/vault.db`) with `FTS5` BM25 lexical search + chunked `kb_chunks` + optional cosine/RRF hybrid ranking when embeddings are configured. Single-file atomic backups (`nina backup` / `nina restore`).
- **Stage 2 (Scale > 50k–100k Chunks):** Install `sqlite-vec` for in-process ANN vector tables, or implement the `VaultStore` protocol against **LanceDB** (embedded columnar + native Tantivy FTS + vector hybrid search) or **PostgreSQL + pgvector** using `export_snapshot` / `import_snapshot` for zero-loss migration.

---

## 3. Channel-Agnostic Surface Contract

Every surface (`cli`, `tui`, `terminal`, `telegram`, `viber`, `whatsapp`, `slack`, `discord`, `sms`, `webhook`) normalizes into `ChannelEnvelope` and executes through the same canonical kernel and vault.

---

## 4. Runway Stages for Self-Evolution

1. **Stage 0 — Durable Harness (Foundation):** Persisted SQLite failover cooldowns, LiteLLM/proxy adapter, `fs_write` truncation guard, pre-run backup checkpoints, optional OS sandbox (`NINA_OS_SANDBOX=1` via `bwrap`/`sandbox-exec`), and deterministic sandbox evals.
2. **Stage 1 — Digest-to-Completion Engine:** Raw thought ingestion (`nina digest parse`), deduplicated backlog tickets with acceptance criteria, bounded `nina digest run` execution loop, and evening check-in watcher (`daily_checkin`).
3. **Stage 2 — Hybrid Knowledge Base:** Automated embedding generation + `sqlite-vec` / LanceDB backend behind `VaultStore`.
4. **Stage 3 — Ecosystem & MCP Connectors:** Curated MCP stdio servers (`external_call`) for GitHub, Calendar/Tasks, browser automation, and personal data feeds without bespoke brittle scrapers.
5. **Stage 4 — Personal Pillar Specialists:** Scoped Elastic Org tickets & skills for research synthesis, trading/finance analysis sandboxes, health/habit logs, and daily summaries—each developed on a `feature/` branch and gated by `nina approve-merge`.

---

## 5. Development process (applies to every stage, every agent, every harness) — added 2026-12-18

This file is the single roadmap. A new session amends it; it does not start another spec. A spec file may exist only if it links back here.

Every work item passes these steps in order. Skipping one needs the owner's word.
1. **Idea:** one line, with the owner's words.
2. **Research:** what already exists (repo, vault, installed tool, maintained project). Primary sources, cited. Verdict: adopt / adopt partly / skip.
3. **Spec:** problem, user, evidence, scope, and an **acceptance command written by someone other than the builder**.
4. **Reasoning review:** a second agent (different model family if possible) challenges the spec. Open questions are listed, not buried.
5. **Plan:** steps, each with its own gate.
6. **Build:** failing test first.
7. **Verify:** deterministic gates first (tests, lint, diff scope, secrets), then an independent reviewer. The builder's "done" is not evidence.
8. **Record:** ticket logged, the one owning page updated, result reported with the command that proves it.

Why this exists (evidence):
- A Google Cloud study of 1,300+ graded agent runs found that builds passing their own tests failed a hidden answer key in nearly 3 of 4 cases, and that "double-check" prompting produced 8x more over-claims. Source: cloud.google.com/blog/topics/developers-practitioners/designing-better-loops-how-to-build-reliable-guardrails-for-multi-agent-coding. Self-checks are not gates.
- Advisory hooks do not enforce anything. On 2026-12-18 the intent router (`~/.agents/hooks/intent_router.py`) only injected `additionalContext`; no `/plan` or `/feature` ran in the session, and `permissions.defaultMode` is `auto`. Enforcement must be a check that fails: a script run by CI and by any agent that refuses build work without an acceptance command. **To build (stage 0).**
- GitHub Spec Kit (github/spec-kit, MIT, ~156k stars, weekly releases; read by a research agent 2026-12-18): **skip.** "Adopt partly" was wrong: nothing would call it. Its gates are prompts the builder checks itself, its generated files differ per agent, and jcode and Nina need a custom adapter that we would then own. Our caller is the dispatcher in section 8 (`lbx run --gate` with jcode workers). Revisit only for a project driven natively by Claude Code or Codex, where `specify init` needs no adapter.
- Course to read before more Nina work: Kaggle "5-Day AI Agents Intensive with Google" (kaggle.com/learn-guide/5-day-agents), Day 1 (Agent Ops) and Day 4 (Agent Quality: observability, logging, tracing, metrics). Only the syllabus has been read; the whitepapers have not. Also a separate "AI Evaluation Intensive".

## 6. Overseer

Moved out: the overseer is a separate project above Nina, Orca and every agent (`~/Developer/overseer`, see its README and ROADMAP). Nina is one of the things it watches, so it does not live in this repo.

## 7. Adaptive core

- The digest, the daily tasks and the intake mapping are **skills stored as data**. Nina may rewrite them through her own safety path (branch, tests, reviewer, owner approval), per `docs/self-dev/safety.md`.
- **Timers stay fixed and dumb.** A learned schedule is how things silently stop.
- Intake maps each item to existing work: attach to X, new task, or reference only. The digest shows the match so the owner can correct it.

## 8. Surfaces and fallbacks

- One brain (Nina kernel and vault), many surfaces: CLI, Telegram, voice (Mac, own process, same kernel), Berry's visual body. Berry has no brain or intake of its own. Its intake job is paused in Hermes (2026-12-18).
- Every critical path has two tested routes. Orchestration: Orca, and direct headless jcode (verified 2026-12-18: read probe 6.4 s, edit task with gate 11.8 s, gate re-run by the coordinator). Models: NVIDIA NIM keys NIM_1..NIM_6 on the Mac, NIM_1..NIM_5 on Oracle. The "10 keys x 40 rpm" plan is **unverified**: key quotas may be per account. Test whether the limit follows the key before relying on it.
- Orca is a viewer and build-time orchestrator, not a runtime dependency.

## 9. Open facts (2026-12-18)

- YouTube blocks yt-dlp on Oracle for the `default`, `tv`, `web_safari` and `android_vr` clients ("Sign in to confirm you're not a bot"). Oracle can read the title and author through oEmbed. Transcripts are fetched on the Mac, then synced.
- `ovp_system_loop.py` could not find `ovp2` or `lingonberry-core` from a bare PATH (what a timer has). Fixed with a test (`scripts/test_ovp_system_loop.py` in ai-context).

## 10. Harness + agent final state (added 2026-12-18)

Owning target architecture and final state: **`docs/VISION.md`** (links back here). Evidence and uncertainty from Mira/Instinct/Muse/FreeHand/Scaffold Effect: `docs/research/agent-architecture-research.md` (follow-up section). Current layout/status: `docs/architecture/system.md`. Phase A spec: `docs/specs/nina-core.md`; gate results: `docs/specs/core-bench-results.md` (PASSED 18 Dec).

The runway also describes how Nina earns operational reach in a new environment. The [capacity-building loop](../VISION.md#the-runway-builds-capacity) starts with durable research and approved observation, then tests a change and checks whether its benefit survives later episodes. Passing the bare-agent initiative test is the first gate for that behavior.

Nina is one core with two faces: a model-adaptive **harness** (`nina_pkg/nina/core/`: small loop, tools as data, events/JSONL, safety hook, named-model catalog/router, objective evals) and a persistent **agent** on top (identity, memory/profile/recap, goals/tickets, scheduler/watchers, receipts, gated self-improvement). External harnesses (Orca, Crush, OMP, lbx/J Code) drive her via CLI/JSONL or receive delegated workers; Nina can also drive them through the safety path. No second codebase.

Phases, each ending with a gate run by someone other than the builder:

1. **A — Finish core Phase A (DONE).** Core runtime unified across CLI, bridge/Web UI, daemon, Telegram, and gateway; `nina/legacy/` retired and removed; weak-model adaptive tiers, planner/checkpoint/repeat/alternation/repair guards active in `nina_pkg/nina/core/` (1,193 lines).
2. **B — Model system + eval matrix + continuity (in progress).** Named model catalog (`models.json`) and per-task routing (`chat/explain/edit/fix/plan`), Web UI Measured Model Matrix, live SSE core traces, and deterministic compaction active; expand multi-model calibration matrix and provider context-window discovery next.
3. **C — Agent layer on core + safety boundary (in progress).** Temporal SQLite/FTS5 `vault.db`, eval-gated `GoalStore` (`goals.db` + `intake` + `idle.run_once`), dual EVI + Goal daemon, and Telegram/Web/SMS channel gateway now run on `nina.core` + `nina.agent`; OS-level sandbox (`bwrap`/`sandbox-exec`) enforcement remains target for unattended self-dev.
4. **D — Overnight self-evolution across harnesses.** Ticket/goal with pre-agreed `cmd:` acceptance command + daily token budget → isolated branch → bounded attempts → trace-driven diagnosis → deterministic external verifier gate → commit `agent/*` + receipt → human `nina approve-merge`.
5. **E — Channel/product breadth.** Expand MCP connectors, voice, and personal pillar workflows on top of the verified core.

Rule for new work here: every capability claim matches a built-and-measured status in `docs/VISION.md` / `docs/architecture/system.md`; unknowns from external teardowns stay labelled unverified.
