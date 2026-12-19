# Process Capture and Replication — Research

Result first: the owner already owns most of the pieces (skills library, skill_mgr, curator agent, overseer, session_report/session_retro scripts, AGENTS.md/CLAUDE.md conventions). What is missing is the *loop* that closes them: an automated session-end capture, a distill step that produces an owner-approved SKILL.md/rule/checklist draft, a reuse path that loads it in the next session, and a measure (overseer labels + bench deltas). The recommendation below is "adopt where something already works, build only the missing glue." All web claims are marked verified (primary source read) or unverified (search result only).

## 1. Web research: existing systems and patterns

Each entry: what it captures, how reuse is triggered, evidence it works, cost, fit for a solo owner running several harnesses (Claude Code, Codex, OpenCode, J Code, pi, Orca).

### 1.1 Anthropic Agent Skills / Claude Code skills, hooks, slash commands, plugins
**VERIFIED** — read https://code.claude.com/docs/en/skills.md, https://code.claude.com/docs/en/hooks-guide.md, https://code.claude.com/docs/llms.txt, https://agentskills.io

- **What it captures:** A skill is a folder with a required `SKILL.md` (metadata `name`/`description` + instructions) plus optional scripts/references/assets. Follows the open Agent Skills standard (agentskills.io), works across Claude Code, Codex, OpenCode, etc. Claude Code also has hooks (deterministic shell commands at lifecycle events: PreToolUse, PostToolUse, Notification, Stop, etc.), subagents, MCP, plugins/mods, and CLAUDE.md.
- **How reuse is triggered:** Progressive disclosure — at startup only skill names+descriptions load; when a task matches a description the full SKILL.md loads into context. Invoke directly with `/skill-name`, or Claude invokes it automatically when relevant. Bundled skills (`/debug`, `/code-review`, `/verify`, `/run`) ship with Claude Code; `/run-skill-generator` records a project's build/launch recipe as a per-project `.claude/skills/run-<name>/` skill so later runs and other agents follow it instead of rediscovering it.
- **Evidence it works:** Anthropic's own bundled skills and the `/run-skill-generator`/`/verify` recording loop are shipping product (docs read directly). Custom commands were merged into skills; existing `.claude/commands/` files keep working.
- **Cost:** Low. SKILL.md is plain markdown with YAML frontmatter; no infrastructure; zero per-use token cost until activated.
- **Fit:** Excellent. Cross-harness, open standard, already matches the owner's `~/.agents/skills` + `skill_mgr.py` two-tier layout. The natural reuse vehicle for this owner.

### 1.2 Voyager-style skill libraries
**UNVERIFIED** — arxiv paper 2305.11293 (Voyager/MineDojo) blocked by 403; confirmed only via search snippets (Wang et al. 2023).

- **What it captures:** A skill library distilled from agent trajectories (Minecraft gameplay): skills as executable code + descriptions, retrieved by similarity, executed to solve new tasks.
- **How reuse is triggered:** Skill retrieval by semantic similarity at inference; skill execution as code.
- **Evidence it works:** Voyager showed continual learning and generalization in Minecraft; unbounded exploration. No solo-owner engineering evidence found.
- **Cost:** High — needs a code-execution environment, skill embedding/index, retrieval infra.
- **Fit:** Moderate. Conceptually relevant (library of reusable skills) but too heavy for a solo owner; the Agent Skills standard covers the same reuse more lightly.

### 1.3 Reflexion / ExpeL / Agent Workflow Memory / ACE-style playbook learning
**UNVERIFIED** — confirmed via search snippets only (Reflexion: Shinn et al.; ExpeL: AAAI 2024; Agent Workflow Memory: Wang et al.; ACE: Zhang et al.). Primary papers not fetched.

- **What it captures:** After a failure, the agent writes a verbal reflection and stores it in episodic memory (Reflexion); ExpeL extracts cross-task insights from trajectories; Agent Workflow Memory induces reusable workflows from trajectories; ACE maintains a "context playbook" in `rules.md` via a Generator/Reflector/Curator loop with incremental updates to avoid brevity bias and context collapse.
- **How reuse is triggered:** Retrieval of past reflections/workflows by similarity at inference; playbook edits applied to `rules.md`.
- **Evidence it works:** Reported latency gains (e.g. ~86.9% avg in one ACE-related claim) and improved cross-task performance in papers; search-snippet only, not primary-source verified.
- **Cost:** Moderate — needs a curation loop and owner approval to avoid garbage accumulation (ACE explicitly curates; "no lesson is ever removed" in one variant is a risk).
- **Fit:** Good for the *distill* step of this owner's loop, but heavier than needed; the owner already has `curator` + `skill-creator` + `ai-session-audit`.

### 1.4 Cursor rules / AGENTS.md conventions
**VERIFIED** — read https://code.claude.com/docs/llms.txt (AGENTS.md section) and https://docs.cursor.com (rules / .mdc / AGENTS.md).

- **What it captures:** `AGENTS.md` (project root or subdirectories) and `.cursor/rules/*.mdc` files — standing instructions for agents working in that repo.
- **How reuse is triggered:** Auto-loaded into context at session start for that repo; no explicit invoke needed.
- **Evidence it works:** Cursor docs recommend AGENTS.md over plain `.cursor/rules`; community `awesome-cursorrules` collects shared `.mdc` files. Widely adopted convention.
- **Cost:** Low — markdown files checked into the repo.
- **Fit:** Good for repo-scoped rules, but *repo-scoped* not cross-harness, and always-loaded (token cost). Complements, not replaces, on-demand skills.

### 1.5 Anthropic Clio and Transluce Docent (trajectory analysis)
**VERIFIED** — read https://www.anthropic.com/research/clio, https://arxiv.org/abs/2412.13678 (paper landing; PDF 403), https://transluce.org/docent/blog/introducing-docent.

- **What it captures:** Bottom-up analysis of real agent conversations/transcripts. Clio distills conversations into abstracted topic clusters, auto-anonymized and aggregated; only clusters visible to analysts. Docent summarizes, clusters, and searches agent transcripts; surfaces unexpected behaviors; supports counterfactual experimentation (modify and resume agents from checkpoints).
- **How reuse is triggered:** Findings become proposals/checks in a review queue; owner accepts/rejects (each decision is a label). On InterCode, Docent found missing packages; adding them raised GPT-4o solve rate 68.6% → 78%.
- **Evidence it works:** Clio is a running Anthropic system (Dec 2024, later "Anthropic Insights"); Docent public alpha with measured benchmark improvement. Primary sources read directly.
- **Cost:** Low-to-moderate — read-only transcript processing; the owner already runs overseer modeled on Clio/Docent.
- **Fit:** Excellent — the owner's `~/Developer/overseer` is explicitly built on Clio + Docent and already emits findings to `~/.overseer/findings.jsonl`.

### 1.6 Langfuse / Braintrust / Inspect-style eval-and-trace loops
**VERIFIED** (Langfuse) — read https://langfuse.com/docs and https://github.com/langfuse/langfuse. Braintrust/Inspect: not fetched (general knowledge).

- **What it captures:** Traces (all LLM and non-LLM calls), sessions, users, scores, agent graphs, dashboards. OpenTelemetry-based; self-hostable.
- **How reuse is triggered:** Eval datasets + scoring catch regressions; traces surface where sessions went wrong.
- **Evidence it works:** Langfuse is a shipping open-source AI engineering platform; Braintrust and Inspect (UK AI Safety Institute) are established eval frameworks.
- **Cost:** Moderate — self-hosting Langfuse or using SaaS; SDK instrumentation.
- **Fit:** Moderate — more aimed at AI-app teams than a solo agent-builder; the owner can use lighter local traces plus overseer instead.

### 1.7 Skill extraction from session logs
**VERIFIED locally** — `~/.agents/skills/ai-session-audit/` exists with `SKILL.md` and scripts (`process_audit.py`, `review_session_log.py`). Skill description: "Review AI agent session transcripts/logs to identify what went wrong, what needs fixing, and what patterns caused failures."

- **What it captures:** Session transcripts → failures, fix patterns, reusable skill/rule/checklist candidates.
- **How reuse is triggered:** Owner invokes the audit; output feeds distill. Not yet automated at session end (see gap below).
- **Fit:** This is the owner's existing distill candidate; needs wiring into the loop.

### 1.8 GitHub Spec Kit / BMAD / Superpowers-style process frameworks
**VERIFIED** (Spec Kit) — read https://github.com/github/spec-kit (GitHub page; repo content not fetched). BMAD/Superpowers: not fetched (general knowledge).

- **What it captures:** Spec-first project scaffolding (spec → plan → tasks → code) as templates; process checklists for starting new work.
- **How reuse is triggered:** Run the scaffold command to generate a new project from the spec kit template.
- **Evidence it works:** GitHub Spec Kit is GitHub's own spec-driven scaffolding tool; widely referenced.
- **Fit:** Good basis for the *foundation* `/new-agent` starter, but needs to be specialized to Nina's loop (spec → failing bench → harness loop → overseer).

### 1.9 cookiecutter / copier-style project templates
**UNVERIFIED** — general knowledge, not fetched.

- **What it captures:** Cookiecutter/Copier generate a project from a template (prompts + Jinja scaffolding).
- **How reuse is triggered:** `cookiecutter` or `copier` invocation produces a new repo.
- **Fit:** Solid mechanism for the foundation starter; adopt as the scaffolding engine rather than building from scratch.

### 1.10 ADRs and runbooks
**VERIFIED locally** — `architecture-decision-records` exists in `~/.agents/library/`. ADRs capture architectural decisions with context/consequences; runbooks capture operational procedures.

- **Fit:** Relevant for the foundation and reuse layers; low cost, markdown-based.

## 2. Local inventory: what the owner already has

Read-only inventory; nothing edited.

### 2.1 Exists and active
| Item | Path | State |
|---|---|---|
| Active skills (Tier 1, cap 20) | `~/.agents/skills/` | 19 active: ai-session-audit, code-review, codebase-design, ego-browser, grill-me, handoff, orca-cli, orchestration, pr, research, skill-creator, strategic-compact, systematic-debugging, tdd, verification-before-completion, webapp-testing, writing-plans |
| Library skills (Tier 2) | `~/.agents/library/` | ~52 incl. architecture-decision-records, eval-harness, continuous-agent-loop, agent-harness-construction, continuous-agent-loop, context-budget |
| Skill manager | `~/.agents/bin/skill_mgr.py` | 2-tier system (active/lib), registry.json + catalog.json, deterministic anti-duplication; symlinks into every harness skill dir (.claude/skills, .codex/skills, .config/opencode/skills, ...) |
| Claude commands | `~/.claude/commands/` | 11 commands (build-fix, curate, debug, feature, plan, refactor-clean, review, ship, skill-add, test-coverage, verify), symlinked to `~/.agents/commands/` |
| Claude agents | `~/.claude/agents/` | 16 agents incl. curator, architect, harness-optimizer, loop-operator, verifier, reviewer |
| Rules index | `~/ai-context/rules/INDEX.md` | Generated by `build_index_md.py`; ~16 rule files, skills list, hooks, scripts |
| Hooks registered | settings.json | Stop: `verify_gate.py`; UserPromptSubmit: `intent_router.py` (<=2 lines, silent on acks) |
| Overseer | `~/Developer/overseer/` | Read-only observer; M1 with 7 deterministic checks; findings → `~/.overseer/findings.jsonl` (869 KB, "unverified-parked" findings); modeled on Clio + Docent |
| Session scripts | `~/.claude/scripts/` | `session_report.py`, `session_retro.py`, `build_index_md.py`, `config_audit.py`, `security_check.py`, `learn_selftest.py`, ... |
| Vault | `~/memory-vault/pages/CURRENT.md` | DRAFT (not applied, 2026-12-15); 7 headings: Goal, Goal decision, Owner decisions pending, Projects, Blocked, Conflicting facts, Where rules live |

### 2.2 Unused or stale
- `~/.claude/hooks/` **does not exist** — although the hooks-guide documents session-lifecycle hooks, no hook directory is configured.
- Overseer findings: all `status: "open"`, none accepted/rejected → **no labels, precision unknown** (overseer README admits this). No scheduling installed.
- `ai-session-audit` exists but there is no evidence it runs automatically at session end.
- `skill_mgr.py` active cap is 20; 19 active → almost full; little room for new auto-captured skills without pruning/promotion decisions.
- `CURRENT.md` is a DRAFT, not applied — the vault alone "doesn't do it," consistent with the owner's problem statement.

### 2.3 The specific gap
Capture happens (transcripts exist; overseer reads them) but there is **no automated session-end capture that turns a session into a reusable SKILL.md/rule/checklist draft**, no hook fires at session end, overseer findings never convert into approved assets, and there is no `/new-agent` foundation flow that loads a starter (spec → failing bench → harness loop → overseer). Measure is absent: overseer precision is unknown (no labels) and no bench deltas are tracked. That is the loop to close.

## 3. Recommendation: the smallest system that closes the loop

Build vs adopt choice for each part, with a source.

### 3.1 Capture — ADOPT
Wire the existing `session_report.py` + `session_retro.py` + `ai-session-audit` into a **Stop hook** at session end. Log a normalized session event (transcript ref, turn count, outcome, failed/untested items, tool failures, idle/spend) appended to `~/.agents/logs/sessions.jsonl`. Source: hooks-guide (verified) — Stop hooks run when Claude finishes tasks; session_report/session_retro already exist in `~/.claude/scripts/`. Where: `~/.claude/hooks/` (create it) + `~/.agents/logs/sessions.jsonl`.

### 3.2 Distill — BUILD (thin wrapper)
The existing `curator` agent + `skill-creator` skill already author SKILL.md files. Build one glue step: at session end (or on owner demand), feed the session log + overseer findings for that session into `curator`/`skill-creator` to propose a **draft SKILL.md / rule / checklist**. Owner approves or rejects (standing-approvals envelope already exists: `standing-approvals.md`). Approved assets go into `~/.agents/skills/` (active) or `~/.agents/library/` via `skill_mgr.py add`. Source: Agent Skills standard (verified, agentskills.io) — SKILL.md is the portable unit; skill_mgr provides the registry/catalog.

### 3.3 Reuse — ADOPT
Next session loads it through the existing router/hook: `intent_router.py` (UserPromptSubmit) injects context at agent start; skills load on demand via the Agent Skills progressive-disclosure model; invoke with `/skill-name` or auto-invoke when the task matches a skill description. Source: skills.md (verified) — discovery → activation → execution; no new infra. The owner's `catalog.json` is already consumed by `intent_router.py`.

### 3.4 Foundation — BUILD a minimal starter, adopt cookiecutter/copier as engine
A `/new-agent` flow built from what worked on Nina: **spec → failing bench → harness loop → overseer**. Adopt cookiecutter/copier (unverified, general knowledge) as the scaffolding engine; build the template content from Nina's working pieces (spec template, bench harness, loop script, overseer integration). Source: Spec Kit (verified, GitHub) — spec-driven scaffolding is the established pattern.

### 3.5 Measure — ADOPT + extend
Use overseer findings (accepted/rejected labels → precision) + bench deltas (`harness_compare` benchmark results already feed overseer). Install overseer scheduling (README: "No scheduling is installed yet"), add the owner label loop, and track bench delta per session. Source: overseer README (verified) — Judge uses pairwise with position swaps calibrated on owner labels; Langfuse LLM-as-a-judge reference.

### 3.6 What would falsify this recommendation
- After N sessions, no captured skill is ever auto-loaded or invoked in a later session (router never fires a captured skill).
- Overseer findings remain all `open` with zero accepted/rejected labels after two weeks → the label loop isn't closing.
- Bench deltas do not improve, or the harness loop is never used to start new agents.

### 3.7 First one-day experiment
1. Create `~/.claude/hooks/` and add a Stop hook that runs `session_retro.py` + `ai-session-audit` on the just-ended session, appending to `~/.agents/logs/sessions.jsonl`.
2. Run one Nina session end-to-end; confirm a session event is logged.
3. Feed that event to `curator`/`skill-creator` to produce one draft SKILL.md; owner approves it via standing-approvals; `skill_mgr.py add` promotes it.
4. Start a second session and confirm the new skill is discoverable (name+description) and loadable via `/skill-name` when a matching task appears.
Success = one session → one approved skill → reused in the next session.
