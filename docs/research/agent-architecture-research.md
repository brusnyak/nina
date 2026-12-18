# Agent Architecture Research (primary sources) — 18 Dec 2026

## Question
How are capable dev agents built, and should Nina keep its Python core or rebuild on pi's RPC mode? (minimal-core.md decision rule: keep Python core if within 10 pts of pi on every scenario + <4k tokens/turn; else rebuild core on pi's RPC.)

## Primary sources consulted

1. **Pi RPC mode** — https://pi.dev/docs/latest/rpc
   - Pi runs as a long-lived subprocess controlled via JSONL records on stdin/stdout.
   - Four record families: command (stdin), response (stdout), session event (stdout), extension UI (both).
   - `prompt` command accepts a message; `agent_settled` marks end of a run; correlate commands by `id`; honor stdout/stdin backpressure; diagnostics to stderr.
   - Normal CLI options (`--provider`, `--model`, `--name`, `--no-session`, `--session-dir`) apply in RPC mode.
   - Minimal Python client example shown (subprocess + binary pipe reader splitting on LF).

2. **How Pi Works** — https://pi.dev/docs/latest/how-pi-works
   - Pi coordinates model requests, tool execution, context assembly, session storage.
   - Session entries form a tree; active branch supplies history for the next model request.
   - System prompt built from base instructions + discovered context files; request carries tool definitions and skill descriptions.
   - Full skill instructions loaded on demand; extensions can add instructions or transform context.
   - Compaction inserts a summary entry replacing older messages in subsequent model requests; original entries remain in the tree.
   - All interfaces (interactive, print, JSON, RPC) use the same agent/session mechanisms.

3. **Google Cloud — Choose a design pattern for your agentic AI system** — https://docs.cloud.google.com/architecture/choose-design-pattern-agentic-ai-system
   - Single-agent system: model + defined tool set + comprehensive system prompt. Recommended when starting.
   - **Key finding:** "A single agent's performance can degrade as the number of tools and task complexity increase: increased latency, incorrect tool selection or use, failure to complete." Mitigate with ReAct or multi-agent.
   - Multi-agent patterns: sequential, parallel, loop, review/critique, iterative refinement, coordinator.

4. **Google agent course** (repo mirror) — docs/research/google-agent-course.md (already in repo)
   - Agent = LMs in a loop with tools; few granular tools; concise outputs; tool retrieval (tool_search); results small with continue hints; session separate from long-term memory; evaluate outside-in (end-to-end first, then trajectory); robustness/safety non-negotiable.

## Local evidence

- `nina/core/` (13 files, 1,112 lines; 18 Dec after model catalog/router, key pool, destructive-script guard and tool_search nudge) implements a single-agent loop matching the above: 7 core tools + `tool_search`, compaction stubs, 12k-char result caps, 300-line reads, `before_tool` safety hook (protected branches, secret paths, destructive-code/script scan), JSONL session, events to a sink. Model catalog/router in `models.py`; six-key pool with 429 cooldown in `llm.py`.
- Core test suite: `python3 -m pytest -q tests tests/core` → **162 passed** (18 Dec 2026).
- Pre-router bench evidence (handoff): core median **316k tokens/turn**, 30 steps, uses `cd` in run_command despite the prompt, writes throwaway scripts instead of fs_patch flow; 2/12 on fix tasks vs old Nina 59k tokens/turn. Root cause candidates: weak model (lightning-30b) for fix tasks, resending full system prompt + tool schemas + history every step, prompt not strong enough on fs_patch flow. Later edits cut `COMPACT_BUDGET` to 20k chars, strengthened the fs_patch prompt/`cd` hint and added task-class routing.
- `pi` is a compiled binary 0.12.65 with `--mode rpc`, extensions, skills, `--print`, provider/model selection.
- `pi --list-models nvidia` lists OpenRouter-hosted NVIDIA models (nano 30b, super 120b, ultra 550b, lightning 3.5, super-vl 3.5) with context/max-out/thinking flags. Actual NIM API (integrate.api.nvidia.com) has its own model list to confirm.

## Decision

Keep the Python core for now. The architecture already matches primary-source patterns (single agent, few granular tools, tool retrieval on demand, small results, compaction, session separate from memory, safety hook outside the loop). The measured weakness is **model selection per task class** (lightning-30b is too weak for fix/edit tasks; super-120b won fix_glob 2/2 vs old Nina 1/3), not the core design.

Plan: implement `nina/core/models.py` (NIM model catalog + per-task-class routing, measured metrics, `~/.nina/models.json`), then the six-key scheduler, then rerun the bench on 120B + best routed model and check the gate before deciding to retire the old kernel or rebuild on pi RPC.

**Outcome (18 Dec 2026):** the Phase A gate passed on both 30b and 120b models (`docs/specs/core-bench-results.md`). The core is now the default turn runtime and the old kernel moved to `nina_pkg/nina/legacy/`; next work is Phase B–C in `docs/runway/RUNWAY.md` §10.

## Sources
- https://pi.dev/docs/latest/rpc
- https://pi.dev/docs/latest/how-pi-works
- https://docs.cloud.google.com/architecture/choose-design-pattern-agentic-ai-system
- docs/research/google-agent-course.md (in repo)

---

# Follow-up research: Mira, Instinct, Muse, FreeHand, Scaffold Effect (18 Dec 2026)

Question: how should Nina be **both a harness and an agent**, with a dedicated model system, long-lived conversation/memory, self-evaluation, adaptive evolution and overnight self-improvement across Orca/Crush/OMP? Full target architecture is in `docs/VISION.md`; this section records what was actually read and what is uncertain.

## Primary sources read

- Mira v0.23.0 spec docs (raw from `miraassist/mira` tag `v0.23.0`): `docs/spec/models.md`, `agents.md`, `context.md`, `evals.md`, `retry.md`, `fallbacks.md`, plus `overview.md`/`history.md`/`memory-file.md`.
- Instinct: independent black-box teardowns — Dhravya Shah / supermemory, "I reverse-engineered Instinct's memory" (20 Sep 2026, updated 8 Oct 2026), and Personal Agent Bench "What is Instinct AI? A teardown of the agent in your texts" / "How does Instinct AI work?" (accessed 18 Dec 2026).
- Muse: Meta official posts "How We Designed Muse" and "How We Built Safety Into Muse" (8 Sep 2026); CodePick "Muse Architecture Explained" (24 Sep 2026, secondary analysis with explicit evidence limits).
- FreeHand: arXiv:2612.02442v2 abstract (9 Dec 2026). Scaffold Effect: arXiv:2607.22585v1 abstract (8 Jun 2026).

## Findings

| Area | Evidence | Implication for Nina |
|---|---|---|
| **Named model system** | Mira: model = endpoint + model + token + `privacy: local\|cloud` + `parallel` + optional explicit `fallback` + context size discovered from provider (`GET /models`; OpenRouter `context_length`, Mistral `max_context_length`, Anthropic `max_input_tokens`, vLLM `max_model_len`, Google/LM Studio special cases) + limits; every agent names a model (default `main`); privacy rule refuses cloud for local-required agents/skills; context size from server once at setup. | Adopt named model entries, per-agent/per-task routing, privacy constraint, context discovery, explicit fallback and parallel limits. Current core has only the seed catalog/task-class routing/key pool; extend to named entries and per-agent routing. |
| **Agents as first-class units** | Mira: agent = name, description, input/output schema, model, context profile (`conversation`/`background`/`isolated`), tools, rights (read/act/remember/messages/web), limits; callable as tool; call context passes rights narrower, never wider; third-party text tracked. | Model agent definitions as data; allow agents/tools to call each other with narrowed rights; track untrusted text provenance. |
| **Context and cache** | Mira: fixed order system (rules/house structure/profile) → tools → example → channel style → history → current turn (volatile); stable parts byte-identical across channels; no timestamps in prefix; history append-only; volatile profile/memory/thread hints in the turn; prefix hash logged. | Organize prompt for cache hits: stable system/tools before volatile turn; keep history append-only; log prefix changes. |
| **Compaction and continuity** | Mira explicitly rejects LLM summaries ("costs a call, is not predictable"); cuts whole turns in jumps (`max_turns` 50 → `keep_turns` 30), at latest at 90% context, running thread always kept whole, every cut logged with reason/tokens/removed/kept; tool results capped at a quarter context with explicit truncation note. Instinct teardown: memory is git-tracked markdown with aliases/grep, daily background reconciliation; prompt sees conversation context + identity profile + memory one-pager (~4.25k toks) + compaction recap (~8.75k toks, written at compaction) + todo board; memory read-only to main agent; chat hits a compaction limit. | Target: append-only session on disk + deterministic windowing + explicit logs + durable external memory/profile/recap/todos as context providers. Do **not** market "no compaction": Instinct compacts too; the lesson is externalized continuity and no hidden model summary on the critical path. |
| **Dedicated model for memory?** | Instinct teardown says answering model is "likely an open-weights model"; profile/memory generator model/prompt/schedule are unknown; Personal Agent Bench could not establish production model id, main host, or instruction body (only headings). | Keep "Instinct has a dedicated model system / avoids compaction" as **unverified/contradicted**, not a design premise. |
| **Evals** | Mira: three levels, levels 1–2 decide pass — result state queried hard, behaviour rules from trace (must/must not); runner starts own agent with fresh DB, sends steps, checks result + trace; per-setup files and committed reports with scenario rates, time, tokens, costs; hosted test HA only by call. | Build Nina eval matrix by model setup, objective state/hidden-test judges + trace rules, fresh worktrees/homes, results/costs in repo. Existing `agent_bench.py`/`real_bench.py` are the seed; add trace rules and per-setup reports. |
| **Retries and errors** | Mira: every retry classifies retryable vs fatal; bounded attempts/waits; honour `Retry-After`/`RetryInfo`; no silent substitute unless a spec decides; every error leaves a trace and names its input; fatal errors fail fast. | Model/key router must distinguish 429/5xx/timeout from 4xx, honour named waits, rotate keys, preserve trace; never silently swap model. |
| **Memory stores / secrets / approvals** | Instinct: three stores (git markdown, indexed connector data, fill-only credential vault); approval card with approve/deny/dismiss bound to exact text shown; receipt on request; clock/event wakes with platform safety check. Muse: Hatch harness in isolated runtime cell, inference outside, Sentinel sole permission authority, approvals/grants separate state bound to connector/scope, authd surrogate credentials so model never sees real secrets, untrusted input labels, background work continues and notifies only when worth it, user-editable memory files. | Separate history/context/memory/credentials; keep approval state outside model output; design credentials never visible to model; add receipts and trigger safety check; plan OS sandbox. |
| **Self-improvement** | Muse official intro says model trained for long context/long trajectory/tool calling and harness isolates execution; secondary CodePick reports compaction checkpoints, separate memory_search vs chat read, subagent transcript snapshot and background handoffs, and **no evidence of online base-weight updates**; improvement path observed as memory/skill revision. FreeHand: minimal shell+memory+meter harness beats first-party harnesses for frontier models in 11 settings, but with lower-tier models first-party harnesses win again. Scaffold Effect: harness choice with same model causes up to 40x tokens-per-solved-task difference; within-model pass differences 0–8 pts; report harness-model pair under budgets. | Self-improvement = offline, eval-gated changes to prompts/skills/tools/routing/memory policies/code on branches; no weight-update claim; adaptive harness presets matter because weak models need more scaffolding than frontier ones; always measure pair, tokens, latency. |

## Concrete design takeaways (verified against current code)

1. **Keep core small but make model layer first-class.** Already built: `models.py` seeded catalog, task classes, auto routing, stats file, `--list-models`; `llm.py` key pool/429 cooldown. Next: named entries with privacy/fallback/context, provider adapters, calibration matrix.
2. **Do not build a single fixed prompt/harness for all models.** FreeHand + Scaffold Effect support adaptive routing/presets; benchmark model+harness pairs and record tokens/time.
3. **Continuity = durable state outside context + auditable windowing**, not infinite context or hidden summaries; test cross-turn/restart/long-session recall and verify every compaction logs what was dropped.
4. **Overnight self-dev** needs: objective acceptance command, isolated worktree/branch, external orchestrator gate (Orca/lbx/Crush/OMP), budget caps, rollback, trace/model stats, human merge approval. No push/merge to main from Nina.
5. **Safety must move from process-level to OS-level** before unattended self-modification; credentials must be surrogate/fill-only; approvals must be explicit state tied to exact action.
6. **Docs/vision:** `docs/VISION.md` owns target architecture and final state; `docs/runway/RUNWAY.md` §10 owns execution roadmap; `docs/architecture/system.md` describes current vs target layout; `docs/self-dev/safety.md` owns constraints.

## Uncertain / not verified

- Instinct internal model identity, "dedicated model system", profile generator, whether memory writes use a separate model, main agent host.
- Muse internal compaction model/threshold/index/VM topology; secondary observations are from one analysis and not reproducible from public docs alone.
- Whether a minimal harness wins for every free NIM model on Nina's bench; current gate run must decide (Phase A). Lower-tier evidence says presets/routing likely needed.
- Full overnight orchestration on the new core, per-setup eval matrix, core memory/proactivity port and OS sandbox are **not built yet**.

## URLs

- https://raw.githubusercontent.com/miraassist/mira/v0.23.0/docs/spec/models.md
- https://raw.githubusercontent.com/miraassist/mira/v0.23.0/docs/spec/agents.md
- https://raw.githubusercontent.com/miraassist/mira/v0.23.0/docs/spec/context.md
- https://raw.githubusercontent.com/miraassist/mira/v0.23.0/docs/spec/evals.md
- https://raw.githubusercontent.com/miraassist/mira/v0.23.0/docs/spec/retry.md
- https://raw.githubusercontent.com/miraassist/mira/v0.23.0/docs/spec/fallbacks.md
- https://supermemory.ai/blog/reverse-engineering-instinct-memory
- https://personalagentbench.com/agents/instinct/
- https://personalagentbench.com/how-instinct-ai-works/
- https://introducing.muse.ai/
- https://research.meta.ai/blog/security-and-safety-for-ai-agents-our-approach-with-muse
- https://codepick.dev/en/guides/muse-architecture
- https://arxiv.org/abs/2612.02442
- https://arxiv.org/abs/2607.22585
