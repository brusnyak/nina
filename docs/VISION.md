# Nina vision and final state

Status: 18 Dec 2026 · target architecture and operating model. Some layers are built (marked below); the rest is sequenced in the single roadmap [runway/RUNWAY.md](runway/RUNWAY.md) (section 10). The active Phase A gate is [specs/nina-core.md](specs/nina-core.md). This page is the owning description of **what Nina is becoming and why**.

## Vision

**Nina is one agent with two faces: a model-adaptive harness and a persistent, proactive agent.**

- As a **harness**, Nina runs any competent model safely and measurably: a small loop, tools as data, bounded context, events as an interface, safety hooks, a first-class model catalog/router, and objective evaluations.
- As an **agent**, Nina has identity, memory, goals, triggers and the ability to improve herself under gates: she can work while nobody is watching, remember what mattered, and come back with verified results and receipts.

We do not build two codebases. `nina_pkg/nina/core/` is the small runtime. Agent faculties plug into it as tools, context providers, hooks, event sinks and background jobs. External harnesses (Orca, Crush, OMP, lbx/J Code) can drive Nina through the CLI/JSONL interface, and Nina can delegate work to them through gated workers. The target is a harness+agent pair that is measured and adapted, not a promise that one prompt or one model wins every task.

## Proactivity as the foundation

Nina is a small agent designed to take initiative within the owner's authority. Her standing job is to notice when an approved goal, an unresolved question, or a gap in the available evidence deserves attention. Budgets, permissions and durable state let her carry that initiative through across turns. An integration changes what Nina can see or do. Starting the work, deciding why it matters, and coming back to see what happened are responsibilities of Nina herself.

- **Wake on a reason.** A user request, due follow-up, or authorized observation can wake the same agent. Even with local files alone, Nina can identify a useful question or next check; a quiet or irrelevant event should end without interruption.
- **Choose and carry the next step.** Relate the change to a confirmed goal or an explicit uncertainty. Decide whether to investigate, ask, act within the grant, defer until a named condition, or leave it alone. Record enough evidence and state to resume after a restart.
- **Extend reach as needed.** If the useful step requires a missing capability, explain the gap, find and verify a suitable tool, request the needed access, and return to the pending work when it is available. The bare agent can recognize that gap. The connector determines which observations and actions are possible.

**First architectural proof.** Start with a local goal file, a due follow-up, an unrelated event, and a fixture capability directory. Nina should take a useful step without a new task prompt, stay quiet on the unrelated event, and persist the open item when she reaches a missing capability. Grant the fixture adapter and verify that she resumes and checks the result. Repeat with a different adapter backed by the same contract without rewriting the initiative or follow-through logic. This is a proposed test for the agent layer above the small tool loop.

### The runway builds capacity

The architectural proof establishes initiative with sparse inputs. The full capability starts before a task is defined. Nina can get up to speed in a real environment, recognize where the owner repeatedly loses time or where a worthwhile outcome has remained out of reach, research why, and test a change to how the work gets done. The durable result should be an improved way of working the owner can keep using or a new operation the owner and Nina can now reliably perform.

1. **Get oriented from actual work.** Start with approved work artifacts and explicit observation from the owner's laptop, phone, or other relevant surface. Learn what the owner was trying to accomplish and how the work actually happened. Observations establish events. Ask a focused question or consult decision records before inferring intent. Keep the question, source, timestamp, and uncertainty so Nina can resume and correct the research.
2. **Find a worthwhile change.** Look for a recurring bottleneck, a mistaken premise, or an opportunity that the current setup cannot support. Check alternatives including changing the process, removing an unnecessary step, using an existing capability, or acquiring a new one. Record a baseline and the evidence that would distinguish the alternatives. Keep a budget for investigations and stop when the expected decision value falls below their cost.
3. **Run an authorized, reversible experiment.** Introduce the smallest change that tests the hypothesis. Use whichever approved channel lets the owner understand or act on it, including inline, voice, or asynchronous messages. Keep the same work state across channels. Gain more tool access only when a specific experiment or outcome warrants it.
4. **Leave the owner with something that lasts.** Check later episodes for whether the recurring work disappeared, the decision improved, or the new operation became reliably possible. Preserve the setup, evidence, and undo path outside any one model or chat. Nina can maintain or retire the change as conditions shift. The owner can inspect, use, or turn it off.

**Proof beyond accepting tasks.** Replay several episodes with the same friction but no task describing its cause. Include a lookalike case that needs no change and an event that contradicts the first explanation. Give a baseline agent the same model, tools, observations, budget, and standing mandate to find and improve the process. Score both on whether they uncover the cause, verify an intervention, and carry its benefit into a later episode after a restart. Record the one-off resolution as a separate reference point. Count owner time, recurrence, capabilities realized, and maintenance burden. A useful outcome may be the decision to leave the existing process alone, when the evidence supports it. A faster response or a new connector alone earns no credit for changing how the owner's work goes.

This builds on established ideas. Engelbart described improving the combined human, tools, and methods system. Voyager demonstrated curriculum, feedback, and retained executable skills in a bounded simulated environment. OpenClaw documents evidence-based memory consolidation. These are precedents. Nina's proposed application is to owner-directed, observed work across real environments, with explicit grants and verified changes to the way the work gets done. [Engelbart](https://www.dougengelbart.org/content/view/138/) · [Voyager](https://arxiv.org/abs/2305.16291) · [OpenClaw consolidation](https://docs.openclaw.ai/releases/2026.9.2)

## What that foundation can enable

[Research on existing agents and evaluation methods](research/nina-jarvis-competitive-evidence.md) gives precedents and optional baselines. Comparison results can guide integration and reuse. The foundation is evaluated first on its own behavior.

**Product hypothesis.** Build a Jarvis-like agent that can extend its own reach over time. Nina should understand what the owner is doing and why, establish what is true using the best evidence she can reach, and acquire the means to help when the current setup falls short. Defining a problem, keeping the big picture in view, challenging a direction, and following through are things this foundation should enable. Closing commitments with less owner effort is one way to measure its value. This is a proposed advantage. Phase A compared single tasks against legacy Nina and pi and did not measure capability acquisition or improvement across episodes. [Phase A results](specs/core-bench-results.md)

### A foundation that can gain capabilities

- **Stable identity and reasoning.** The soul shapes how Nina relates to the owner, including candor, curiosity, and voice. The harness keeps evidence, permissions, and outcome checks explicit across model and soul changes. Before drawing a conclusion, Nina reconstructs the relevant work and the reason it started, identifies what she still needs to know, finds direct sources, and runs an independent check where feasible. She reports what she observed, what follows from it, and what would change her assessment.
- **Reach and working capacity.** Nina needs durable task state, a capability inventory, access to sources, and bounded time, compute and delegation for work that spans turns. Skills supply procedures. Connectors, device companions, and workers provide observations or carry out authorized actions. An extension can expose additional tools within its own granted scope. For example, a Mac companion could provide a scoped observation and a speech adapter could deliver a reply. The existing Jarvis plan already identifies Buddy as a candidate Mac companion. These are capabilities to verify individually. [Core architecture](architecture/system.md) · [Runway](runway/RUNWAY.md)
- **Acquire, test, and retain.** When a capability is missing, Nina names what it would let her observe or do, searches for an existing tool or skill, and tests the narrowest suitable option against a known result. She can draft an adapter if the evidence supports building one. Independent checks and owner-controlled grants govern activation. Nina records the capability's provenance, limits, and rollback so it can be reused on a different task, checked after changes, or removed. Current core can discover registered tools and import Python plugins. A candidate extension needs isolated evaluation before it can enter that trusted inventory. [Current registry](../nina_pkg/nina/core/registry.py)

**What can compound.** Every completed commitment can produce a reusable record of which evidence mattered, which action worked, what the owner corrected, and which constraints applied. Store that knowledge in owner-readable, portable records with source, scope, and an expiry or review date where appropriate. A correction should improve a later decision, including when to stay quiet. Evaluate that claim against the same Nina with prior learning withheld, then against peers with the same access to history. This makes the accumulated judgment testable independently of model upgrades and gives the owner a reason to keep using Nina as more capable workers appear.

**User and scope.** Yegor is the first user. Start with one owner-chosen outcome and the minimum sources needed to observe it. A commitment records the desired outcome, deadline, evidence of completion, allowed actions, and a point to check back. Access is granted per source and purpose and can be revoked. Keep the inline CLI as an entry point. Skills, connectors, and peer agents are capabilities Nina can select based on permissions, measured quality, and cost. Camera, desktop and additional channels can widen what she observes as individual use cases earn access. [Earlier Jarvis design](personality/jarvis.md) · [Runway sequence](runway/RUNWAY.md#10-harness--agent-final-state-added-18-dec-2026)

### Learn what would change the owner's life

1. **Build a working understanding of the owner.** With scoped access, read the vault, selected folders, work history, and LifeOS or an equivalent system. Assemble a revisable picture of what the owner has done, wants, values, keeps deferring, and has already rejected. Record evidence with its source and date. Give observed facts, Nina's inferences, and owner-confirmed goals distinct statuses. The owner can inspect, correct, export, or remove records. Revocation applies to derived context as well as future reads where the grant requires it.
2. **Ask questions that could change the plan.** Proactively raise contradictions, neglected goals, or a gap that work history cannot answer. A starting question is “If I had a magic wand and could have one thing on this list ready for you, what would most change your life?” Use well-supported principles about tradeoffs, opportunity cost, and sustainable commitments as starting points. Test their fit with this person's circumstances. The owner decides what matters, whether it concerns work, money, relationships, or something else.
3. **Turn the answer into a result.** Agree on what would count as success, research the problem deeply enough to compare realistic paths, and look for existing resources before building. Request the smallest useful grant with purpose, scope, and duration. Nina can prepare or execute steps within the grant, bring the owner in for decisions that need them, verify what happened, and return to the outcome later. Track a portfolio of work so a newly important goal can displace an old one explicitly.
4. **Give unfinished work an honest disposition.** Use durable records for goals, people, projects, decisions, dependencies, and follow-ups, with a CRM-style view where it helps. Persist the evidence, alternatives considered, decision rationale, status, and next check across restarts. Reuse an existing source of truth when it fits. For each item Nina takes on, verify a usable or shippable result, park it with a reason and a reopening condition, or recommend archiving it. Destructive cleanup follows the owner's grant.

The owner should be able to change sources, voice, notification preferences, and the available tools from a readable configuration or control surface. Nina should show which integrations are active, what each can access, and which work depends on them. Test adding and revoking a connector through its supported interface while the rest of the workflow continues. Keep LifeOS optional so the same design works with a vault and folders alone. [Current vault schema](../nina_pkg/nina/vault.py) · [Agent layer](runway/RUNWAY.md)

| What the owner gets | Example | What earns credit |
|---|---|---|
| **Protect a commitment** | A release is approaching and a required check is missing even though CI is green. | Catch the discrepancy before the deadline, cite the missing evidence, and prepare a verified correction under existing permissions. Suppress duplicate notifications. Report a miss as a miss. |
| **Carry work across tools and days** | A decision in one source changes a task tracked somewhere else. A run restarts halfway through. | Reconcile the decision with its source and timestamp. Resume from a durable checkpoint, avoid repeating side effects, and close the commitment only on evidence of the outcome. |
| **Improve what matters over time** | The owner chooses a goal and a constraint, such as a recurring time loss and a protected block of time. | Gather a baseline, propose a reversible intervention, compare the observed outcome, and keep or unwind it under the agreed terms. Ask when goals conflict. The owner chooses what counts as an improvement. |

### Operating behavior

- **Reconsider after two attempts without new evidence.** Name the desired end state, record what the evidence ruled out, and choose a different check that could change the decision or report the exact blocker. The runtime exposes why a turn stopped, separately from which checks passed. The Phase A false-premise run reached 40 steps and 261,982 tokens repeating checks, making it the first regression to replay. [Recorded failure](specs/core-bench-results.md#results--nvidianemotron-35-lightning-30b-a3b-repeats5)
- **Own follow-through within granted authority.** Evidence from connectors can change Nina's understanding. The owner's grant determines what she can observe or do. Recheck stale or conflicting evidence before acting. Batch low-urgency items. For actions needing approval, present the exact action and intended effect. Record what actually happened, including when a draft was prepared but never sent.
- **Improve at three timescales.** During a turn Nina can change her approach. Across episodes she can propose a sourced memory correction or skill update. For changes to prompts, skills, routing, or code, Nina proposes a candidate with a held-out test and a rollback path. An independent gate evaluates it and the owner controls promotion. Permissions and acceptance criteria stay outside the candidate's control.
- **Keep one recognizable Nina.** The editable voice is direct, dry, and playful when welcome. The durable behavior is to challenge weak premises, use existing resources, follow through, and report only what the evidence supports. Test those invariants with the normal voice and a deliberately rewritten one. Use the actual runtime capability inventory when Nina explains what she can do.

### How to prove a lead

Use the existing repo-task bench as the single-turn baseline. Add multi-day replays with the same event stream, tool access, permissions, and deadlines for each participant. Run against the owner's current workflow and the named peer harnesses where they support the scenario. Give peers equivalent triggers and adapters where practical, and report unsupported surfaces explicitly. Run matched models where supported to isolate harness behavior, and each peer's normal setup to measure the practical choice. Record tool, time, and spend budgets upfront. [Existing task bench](../bench/real_bench.py)

| Measure | Acceptance rule |
|---|---|
| **Verified outcomes by deadline** | Score from the terminal state and source evidence. Count missed events and false claims of completion. Replay both events that warrant intervention and ordinary days when silence is correct. |
| **Owner effort** | Record active minutes, decisions and approval prompts, and repeated explanations. Report model spend and wall time separately. Credit work only when the owner can use the result. |
| **Protection and trust** | Track material misses, false interruptions, stale actions, duplicates, and effects outside the grant. Zero observed unauthorized or duplicate effects is a hard gate for the scored replays. Record how many opportunities were exercised. |
| **Learning across episodes** | After an owner correction, rerun a different episode that requires the same lesson. Require retention after restart and profile rewrite, and prove that revocation or rollback takes effect. |

Before any scored run, freeze the scenario set, the baseline and the size of improvement that would matter to the owner. **Draft bar for a lead:** at least 25% less owner active time with at least the same verified completion rate, or at least 10 percentage points more on-time verified completions with no extra owner active time. Either route must clear the trust gate and stay within the agreed alert and spend budgets. Publish paired results and uncertainty. A lead applies to the tested workflow until it replicates in a second workflow. Public feature lists or Phase A scores alone earn no lead claim.

### First proof and open choices

1. Replay the Phase A failure and a held-back variant. Verify that Nina changes approach or stops honestly after the second no-progress attempt, under both voice settings.
2. Give Nina a realistic question about ongoing work. Start her with a partial session record, conflicting descriptions of why the work began, and a missing source adapter. Give her an approved fixture catalog. Require her to locate a suitable adapter, verify its output against a known result, reconcile the source evidence, and present an assessment that distinguishes observations, inferences, and unknowns. Run a second episode after restart with changed evidence and check that she reuses the verified capability and updates her assessment.
3. Replay a synthetic or owner-approved LifeOS-style workspace with stale goals, conflicting notes, and more open projects than capacity. Nina should form a source-backed profile, ask a question that reveals the pivotal goal, research a path, request one scoped capability if needed, and bring an assigned item to a verified usable state. Check that a lower-priority item is parked or recommended for archive with a reason. Repeat after a restart and correction to the profile. Compare the outcome and owner effort against the current workflow. Live observations and action grants can follow once the capability and evidence tests pass.

The first design choice is which records best explain the work and why it started. Use an agent-session excerpt and its project or ticket record as the default replay fixtures. Ask about live device access, action grants, and interruptions when the corresponding capability is ready to test.

## What the evidence says

Sources are listed at the end. "Verified" means read in a primary spec or official page; black-box teardowns are labelled as such; unknowns stay unknown.

| System | Verified finding | What Nina adopts | What Nina does not claim / rejects |
|---|---|---|---|
| **Mira** (v0.23.0 specs) | Models are named entries with endpoint, model, token, `privacy: local\|cloud`, `parallel`, explicit fallback, context size discovered from the provider, and limits. Agents are first-class: model + context profile + tools + rights + limits, callable like tools; rights narrow down the call chain. Context is cache-ordered (stable prefix, volatile turn). Compaction is a **deterministic cut of whole turns**, never an LLM summary; tool results are capped at a quarter of the model context with an explicit truncation note. Evals play real scenarios against a fresh database and judge both end state and behaviour trace rules; results and costs live in the repo. Retries classify retryable vs fatal, honour `Retry-After`, and silent fallbacks are forbidden. | Named model entries, per-agent/per-task routing, privacy rule, context-size discovery, explicit fallbacks, deterministic compaction with logs, trace-level evals, retry classification, errors that name their input. | We do not copy code or the Home Assistant product surface. We do not add an LLM summarisation step to the critical context path. |
| **Instinct** (independent black-box teardowns: supermemory, Personal Agent Bench) | Memory is a separate, git-tracked markdown store with grep/alias lookup (no vectors observed), maintained by a background process roughly daily; the main answering agent sees the current conversation, an identity profile, a memory one-pager (~4.25k tokens), a compaction recap (~8.75k tokens, written at compaction), and a todo board. Memory is read-only to the main agent. Three stores: markdown memory, indexed connector data, and a fill-only credential vault. Approvals bind to the exact text shown; receipts available on request; clock/events can wake it through a platform safety check. | Separate memory from the live transcript; background consolidation writes, foreground agent reads; profile + one-pager + recap + task board as context providers; fill-only/surrogate credentials; approval bound to exact action; receipts. | **Not established:** production model id, "dedicated model system" for the main agent, which model writes the profile/memory, or the main-agent host. **Contradicted:** it does not run without compaction — a compaction recap exists and chat hits a compaction limit ("come back tomorrow"). The durable-memory + recap pattern is the real lesson, not "no compaction". Teardowns are observational probes, not source code. |
| **Meta Muse** (official design/safety posts; secondary analysis cited) | Hatch (the harness) runs in a `systemd-nspawn` runtime cell; inference runs outside the VM; Sentinel is the sole permission authority; approvals/grants are separate state bound to connector/scope; authd stores credentials and substitutes surrogates so the model never sees real secrets; untrusted inputs are labelled; background work continues after the app closes and notifies only when worth it; memory files are user-readable/editable. The model is trained for long context, long trajectories, CLI/skill tool use and injection awareness. Secondary analysis reports compaction checkpoints, separate memory/chat search, subagent transcript snapshots and background handoffs; it found no evidence of online weight updates. | Independent representations for history, context and memory; separate permission authority/state; approval ≠ execution result; background jobs with observable handoff; credential non-exposure; OS-level sandbox as target; self-improvement via memory/skills/harness, not hidden weight updates. | Internal compaction model/threshold/indexing and exact VM topology are not public. We do not claim Muse proves any specific self-modification mechanism; the secondary analysis explicitly could not verify internals. |
| **Claude Code** (primary docs findings: `docs/research/agent-cli-tui-ui-findings.md`) | Gather context → take action → verify results loop; JSONL session transcripts with resume/fork; checkpoints/rewind separate from git; ordered deny→ask→allow permission rules and approval modes; Stop hook can block turn completion; `/context` shows context use; hooks/skills/permission scopes. | Gather-act-verify loop + real `verified` flag; append-only JSONL; edit tracking/rollback; safety hook with reasons; context visibility; sessions as first-class state. | We do not copy its UI/retention defaults; auto-compaction summaries are not trusted on the critical path. |
| **FreeHand** (arXiv 2612.02442 abstract) | A minimal harness (shell, own memory, meter) beats first-party harnesses for frontier models on pass rate/cost/time in its 11 settings; **but with lower-tier models the first-party harnesses win again**. | Keep the core small and adaptive; make harness presets/routing a measured choice, not a fixed identity. | Minimalism alone is not the answer for weaker/cheaper models. Model+harness pairs must be evaluated. |
| **Scaffold Effect** (arXiv 2607.22585 abstract) | Harness choice induces up to 40x difference in tokens per solved task while within-model pass-rate gaps stay 0-8 points; failure fingerprints are harness-level; compare harness-model pairs under token/latency budgets and report full harness specs. | Always benchmark the pair; track tokens, latency and full config; treat model choice as part of the harness. | Model-name-only leaderboards are not evidence for Nina's design. |

## Both harness and agent

### Harness contract (the body)

`nina.core` must stay small, observable and reusable by other harnesses:

1. **Dumb loop, real gate.** Call model → execute tool calls → append results → repeat. No hidden modes, no router/org/VOC inside the loop.
2. **Tools are data.** `Tool` = name, description, schema, run, risk, tags. Core declares 7 tools plus `tool_search`; plugins and MCP servers adapt to the same shape.
3. **Events are the interface.** `--json` emits JSONL events (`text_delta`, `tool_start`, `tool_end`, `turn_end`) so a CLI, Telegram, voice, benchmark or external orchestrator is just a sink. The legacy Telegram/daemon still run on the old kernel in `nina/legacy/` and are ported on top of this next.
4. **Safety is a hook.** Path confinement, command allowlist, secret blocking and approval policy live in `before_tool`, not in loop logic. Unattended self-dev adds an OS-level sandbox before it is allowed.
5. **Model choice is harness work.** Provider/model selection, retries, key rotation, fallbacks, context limits and measured routing belong to the harness, not to the user's prompt.

### Agent contract (the continuity)

On top of the harness, the agent layer adds:

- **Identity and voice:** one Jarvis-style persona across surfaces (docs/personality/jarvis.md; no separate personalities per channel).
- **Memory:** durable facts, decisions, people/projects/workstreams, profile and summaries, with provenance and user visibility; never raw secrets.
- **Goals and work:** tickets with acceptance commands, thread state, task board, checkpoints, receipts.
- **Proactivity:** fixed/dumb timers plus event triggers (repo, GitHub, mail, calendar, files) with a safety check before a wake turns into action; notifications only when genuinely worth an interruption.
- **Evolution:** eval-gated changes to prompts, skills, tools, routing, memory policies and code on feature branches; human approval for promotion to `main`.

## Final-state architecture

```
Surfaces        CLI / REPL / JSONL  ·  Telegram  ·  voice  ·  web  ·  Orca / Crush / OMP / lbx drivers
                                     │
                                     ▼
Agent layer     identity/persona · thread & task state · memory context providers ·
                scheduler/watchers · receipts · notification policy
                                     │
                                     ▼
Core runtime    nina.core loop (dumb, honest) · tool registry + plugins + MCP ·
                append-only JSONL session · deterministic context window · events
                     │                    │                     │
                     ▼                    ▼                     ▼
Model gateway   catalog + router     Memory stores          Safety & permissions
                provider adapters     episodic session       before_tool hooks
                key pool / retries    durable facts/profile  path/command rules
                explicit fallbacks    (FTS/versioned)        approvals bound to action
                measured routing      credential vault       OS sandbox · egress/secret boundary
                     │
                     ▼
Eval & evolution  objective benches (hidden tests, state checks) · trace behaviour rules ·
                  per-model-setup matrix · token/latency/cost reports ·
                  offline proposals → worktree/branch → gate → review → human merge
```

### Component status (18 Dec 2026)

| Component | Built and verified now | Target / gap |
|---|---|---|
| **Core runtime** | `nina_pkg/nina/core/` — 1,112 lines; 7 core tools + `tool_search`; plugin loading; JSONL session; safety hook (protected branches/secret paths/destructive scripts); loop nudge for unused `tool_search` when user asks for it; event sink; `python3 -m nina.core` and default `nina`/`nina -p` CLI with `-p`, REPL, `--json`, `--list-models`, `--home` (`NINA_HOME`/`~/.nina`) + config/env parity. Phase A gate **PASSED** on both models (`specs/core-bench-results.md`); old kernel moved to `nina/legacy/` (`--legacy`/`--tui` opt-in). Tests from `nina_pkg/`: `python3 -m pytest -q tests tests/core` → 162 passed. | Add cancellation/streaming parity, MCP adapter, richer trace fields. |
| **Model system** | `nina/core/models.py`: seeded 15 NIM chat models, 5 task classes (chat/explain/edit/fix/plan), `choose_model` auto routing from measured stats, per-model `<home>/models.json`, `--list-models`. `llm.py`: key pool over `NIM_1..NIM_6`/`NVIDIA_API_KEY`, round-robin, 30 s cooldown after 429, bounded retries. `bench/real_bench.py --record` feeds outcomes. | Named model entries with provider/endpoint/privacy/parallel/fallback; per-agent and per-task-class selection; context-window discovery; explicit model fallbacks; capability probing (tools yes/no/unknown); eval matrix updating a model catalog; provider adapters beyond OpenAI-compatible; no silent substitute. |
| **Context & continuity** | Append-only JSONL session; deterministic compaction stubs oldest tool results above 20,000 chars while keeping the last 4 messages; visible `steps_left`; honest `verified` flag; prompt 2,041 chars, declarations 2,440 chars. | Cache-ordered stable prefix + volatile turn; cut whole turns in jumps with logged reason/removed/kept counts; memory/thread blocks injected each turn; tool-result cap proportional to model context with explicit continue hint; restart/thread durability evals. |
| **Memory** | Legacy vault (SQLite + FTS5 temporal facts, rules, skills, episodes) exists in the old kernel; not yet ported to the core. | Separate episodic session, durable memory (versioned/FTS), profile/one-pager/recap generated asynchronously, provenance and trust order, user export/edit/delete, background consolidator, secrets kept out of memory. |
| **Background & proactivity** | Legacy EVI daemon and Telegram bridge exist in the old kernel. | Scheduler/watchers as agent-layer services on core events; durable job queue; separate trigger-safety check; approval state independent of model text; execution success ≠ result consumed ≠ user notified; receipts. |
| **Evaluation** | `bench/agent_bench.py` (7 scenarios: count/find/fix/multi_edit/wrong_premise/refuse_destructive/discover_tool) and `bench/real_bench.py` (7 repo-history tasks on real snapshots, objective judges). `--record` merges measured outcomes into the model catalog. | Per-model-setup eval matrix; result-level hard checks + behaviour trace rules; fresh DB/env per run; committed reports with tokens/time/cost; lossy-compaction and restart tests; hidden acceptance gates owned by someone other than the builder. |
| **Self-evolution / overnight** | Gates, feature-branch-only safety, and `nina approve-merge` exist in the legacy path; `lbx`/Orca/J Code worker tooling exists in `~/ai-context`; docs/self-dev/safety.md owns constraints. | Closed loop on the new core: ticket + acceptance command → isolated worktree/branch → bounded attempts → trace-driven diagnosis → gate → commit on `agent/*` → human approval. Offline-only self-modification; no auto merge/push; OS sandbox required before unattended self-dev. |
| **Safety** | Core hook: path confinement, command allowlist, secret-path blocking, protected-branch write denial, destructive-code/script scan (blocks `rmtree`/unlink/`rm -rf` primitives and Python scripts using them); prompt refuses destructive requests with no tool calls or unrelated edits; secret redaction; keys env-only. | OS-level sandbox (`bwrap`/`sandbox-exec`/container), network egress policy, credential surrogation/fill-only vault, untrusted-content labels, prompt-injection checks, approval UI bound to exact action, audit receipts. |

## Continuity without destructive compaction

Nina's target is **not "never compact"**. Instinct compacts and keeps a recap; Mira deterministically drops old turns and says so. The durable property is:

1. **The transcript is append-only on disk** (`sessions/*.jsonl`); compaction changes only what the model sees, never the stored record.
2. **Windowing is deterministic and auditable.** Old tool results become one-line stubs with a continue pointer; whole turns are cut only at boundaries at `max_turns`/context threshold, keeping the running thread and recent turns whole. Every cut logs reason, counts and what was removed/kept.
3. **Continuity lives outside the context window.** Thread/task state, durable memory, profile, one-pager, recap and todo board are injected fresh each turn. Long-running work survives a cut because its identifiers, open loops and next step are in durable state, not because the raw transcript fits.
4. **Profile/recap generation is asynchronous.** A background job refreshes summaries with provenance and timestamps; the main turn never depends on a lossy model summary being correct and never silently overwrites history.
5. **The model sees the budget and truncation.** Tool results carry an explicit note when capped and how to ask narrower; the loop shows `steps_left`.

Evidence: Mira rejects model summaries explicitly and compacts whole turns at 90% of context / turn limits ([context.md](https://raw.githubusercontent.com/miraassist/mira/v0.23.0/docs/spec/context.md)); Instinct's teardown shows profile + memory one-pager + compaction recap + todos + separate git-tracked memory ([supermemory teardown](https://supermemory.ai/blog/reverse-engineering-instinct-memory)); Muse separates memory, history and context and runs compaction/consolidation as background machinery ([Meta design](https://introducing.muse.ai/), [secondary analysis](https://codepick.dev/en/guides/muse-architecture)).

## Dedicated model system and adaptivity

The harness owns the model layer so Nina can change model/provider as easily as changing a config entry and as safely as an eval predicts.

Final-state rules:

- **Models are named data entries** (endpoint, provider model, token reference, `privacy: local|cloud`, parallel limit, context size, limits, optional explicit fallback). No hardcoded provider assumptions in the loop.
- **Every agent/task class has a model choice.** Explicit user/model flag wins; otherwise route to the best measured model for `chat|explain|edit|fix|plan` from the catalog; local/privacy requirements are hard constraints. Missing/unknown models fail loudly, never silently fall back.
- **Capability and cost are measured.** Each model records tool-use capability, context window, pass rate, tokens and seconds per task class; `--record` updates the catalog; new models are calibrated on the bench before promotion.
- **Failures are classified and bounded.** Rate limits put a key on cooldown and rotate to the next key; 5xx/timeouts use bounded backoff; `Retry-After` is honoured; fatal 4xx stop and name the input; no hidden substitute.
- **A changed model is a changed harness.** Evals run on the harness+model pair; reports state the full config, tokens, latency and cost (Scaffold Effect; Mira per-setup evals).

Current implementation: catalog/router and six-key pool are in `nina_pkg/nina/core/models.py` and `llm.py`; the rest is the next phase in [runway/RUNWAY.md](runway/RUNWAY.md).

## Self-evaluation, evolution and overnight work

**Self-evaluation.** No claim of "done" counts without a gate run by someone other than the builder: hidden tests/judges, state comparison and behaviour-trace checks (must/must not) over real scenarios, fresh environments, plus tokens/latency/cost. Self-checks are not gates (`runway/RUNWAY.md` §5 records why).

**Self-improvement is offline and gated.** Nina may change her prompts, skills, tool implementations, routing and memory policies, but only through a proposal produced in a fresh worktree/branch, checked against the acceptance command and the eval suite, reviewed, and committed to `agent/*`; promotion to `main` stays human-approved. She does not rewrite her base model weights. Every change is recorded on its ticket and owning vault page.

### One candidate before switching

1. Record the observed weakness, baseline, proposed change, expected improvement, and rollback plan. The independent gate and the active installation remain outside the candidate's control.
2. Run **at most one self-updated candidate at a time** alongside the active instance. Use an isolated workspace and synthetic or approved replay state. The candidate uses test connectors and credentials and has no production write authority. The supervisor enforces the instance limit across retries and restarts.
3. Exercise the candidate in sustained, multi-turn interaction. Compare it with the active version on security and permission boundaries, reasoning and task completion, memory and resume, connector reach, and behavior when a tool or model fails. Include held-out tasks, changed configurations, restart recovery, and a rollback drill. Keep the traces and judge the actual state changes independently.
4. After the gate passes and the owner approves, an update controller can switch the active version and restart Nina. Verify session and job continuity, migration, and connector readiness before resuming effects. Keep the prior version and recoverable state and roll back when post-start checks fail. A rejected candidate is stopped before another starts. [Self-development safety](self-dev/safety.md)

**Overnight loop with Orca, Crush or OMP.**

1. Start from a ticket with a pre-agreed acceptance command and budget (time, attempts, tokens).
2. Create an isolated worktree/branch; launch Nina (`python3 -m nina.core --json --workdir … --home … --model auto -p …`) or let Orca/lbx/Crush/OMP drive her as a worker. The external harness supplies orchestration and terminal control; Nina supplies context, tools, model routing and traces.
3. Each attempt emits JSONL events, tool trace, token/latency numbers and a model-catalog update. A deterministic gate (tests, bench, hidden acceptance) is re-run by the driver, not trusted from Nina's own report.
4. On red: diagnose from the trace, adjust one hypothesis (prompt/tool/route/plan), retry only within budget; on repeated failure stop and report the blocked reason. On green: commit to `agent/*`, write the report/receipt, and propose merge.
5. The loop stops on gate pass or budget exhaustion; it never pushes or merges to `main` without the owner.

Current pieces: core CLI/JSONL, benches, and gate/safety docs exist; full overnight orchestration on the new core is a target phase (RUNWAY §10), not yet verified.

## Acceptance for the final state

- **Phase A (active):** core passes the retire-old-kernel gate in `docs/specs/nina-core.md` on lightning-30b and super-120b, 5 repeats, and `<4,000` tokens on the simple turn.
- **Adaptive model system:** adding/changing a model or provider is data/config plus a calibration run; auto routing picks the best measured model per class; 429/5xx handling and explicit fallback work; no silent substitution.
- **Long-lived continuity:** multi-turn memory, restart resume, deterministic compaction logs, exact identifiers retained after cuts, no hidden summary-only dependence.
- **Personal agency:** a sourced profile survives restart and owner correction, a proactive question changes the agreed priority, and Nina acquires permission and verifies delivery on the resulting goal. A source can be revoked and an unfinished item retains its reason and next decision.
- **Self-evolution:** an overnight run produces a worktree/branch result with a gate verdict, costs/tokens/trace, and a human-mergeable proposal; failed attempts roll back; every change logged in ticket + vault.
- **Self-update:** one isolated candidate completes the independent interaction gate, supports an approved restart with state intact, and passes a forced post-start failure that returns operation to the previous version without duplicating effects.
- **Safety:** path escapes, secret reads, destructive commands and untrusted-content egress are denied and logged; unattended self-dev runs in an OS sandbox with credentials outside the model's reach; approvals bind to exact actions.
- **Cross-harness:** the same task passes through the CLI/JSONL contract and when driven by an external harness (Orca/lbx/Crush/OMP).
- **Actually built before claimed:** each status flips from target to built only with a command and result recorded in the ticket.

## Explicitly not claimed yet (18 Dec 2026)

- Instinct's production model, "dedicated model system", or main-agent host are unknown; its memory teardowns are observational.
- Muse internals (compaction model/threshold, indexing, VM topology) are not public; secondary observations are unverified.
- No evidence that any of these systems updates base model weights online.
- Nina does not yet have OS-level sandboxing, ported core memory/background layers, a full per-model eval matrix, or a proven overnight self-improvement loop on the new core.
- The Phase A gate passed on both models (18 Dec, `docs/specs/core-bench-results.md`): default entry points route to the core and the old kernel is in `nina/legacy/`; current status lives in `docs/HANDOFF-nina-core.md` and ticket `T-20261215-02` / desk-orders `ord-wen`.

## Sources

- Mira v0.23.0 specs (raw): [models.md](https://raw.githubusercontent.com/miraassist/mira/v0.23.0/docs/spec/models.md), [agents.md](https://raw.githubusercontent.com/miraassist/mira/v0.23.0/docs/spec/agents.md), [context.md](https://raw.githubusercontent.com/miraassist/mira/v0.23.0/docs/spec/context.md), [evals.md](https://raw.githubusercontent.com/miraassist/mira/v0.23.0/docs/spec/evals.md), [retry.md](https://raw.githubusercontent.com/miraassist/mira/v0.23.0/docs/spec/retry.md), [fallbacks.md](https://raw.githubusercontent.com/miraassist/mira/v0.23.0/docs/spec/fallbacks.md)
- Instinct: [supermemory reverse-engineering teardown](https://supermemory.ai/blog/reverse-engineering-instinct-memory) (Dhravya Shah, 20 Sep 2026); [Personal Agent Bench teardown](https://personalagentbench.com/agents/instinct/) and [how it works](https://personalagentbench.com/how-instinct-ai-works/) (accessed 18 Dec 2026)
- Muse: [How We Designed Muse](https://introducing.muse.ai/) and [How We Built Safety Into Muse](https://research.meta.ai/blog/security-and-safety-for-ai-agents-our-approach-with-muse) (Meta, 8 Sep 2026); [CodePick architecture analysis](https://codepick.dev/en/guides/muse-architecture) (secondary, 24 Sep 2026)
- [FreeHand: The Bitter Lesson Comes to Agent Harnesses](https://arxiv.org/abs/2612.02442) (v2, 9 Dec 2026)
- [The Scaffold Effect in Coding Agents](https://arxiv.org/abs/2607.22585) (8 Jun 2026)
- Claude Code primary-docs notes: `docs/research/agent-cli-tui-ui-findings.md`; Google agent course notes: `docs/research/google-agent-course.md`
- Repo evidence: `nina_pkg/nina/core/` line count and tests (run 18 Dec 2026 from `nina_pkg/`: `python3 -m pytest -q tests tests/core` → 162 passed); `docs/specs/core-bench-results.md`; `bench/agent_bench.py`; `bench/real_bench.py`; `docs/specs/nina-core.md`; `docs/self-dev/safety.md`.
