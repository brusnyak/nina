# Nina Gen-4 Evolution Blueprint & Research Specification

**Status:** Approved Architectural Roadmap (2026-12-16)  
**Scope:** Transforming Nina from a reliable Gen-1.5 single-tenant coding assistant into a self-improving, self-researchable Gen-4 autonomous engineering agent with rigorous empirical verification, Darwinian self-evolution (DGM/GEPA), Expected Value of Information (VoI) smart laziness, and unbreakable sandbox security.

---

## 1. Executive Summary: The Gen-4 Paradigm Shift

While Gen-1/2 agents (OpenClaw, Hermes) established reliable local tool loops and Gen-3 agents (Meta Muse, xAI Grokbot, Instinct) achieved consumer-grade cloud automation and browser reach, they share a fundamental architectural flaw: **static foundational design**. Over time, hardcoded orchestrators, static prompts, and manual skill creation lead to code bloat, fragility, and maintenance debt.

**Gen-4 defines the self-evolving agent:** an agent whose runtime harness, skills, and prompts recursively improve themselves through *empirical execution, test-time compute (TTC), and Darwinian genetic-Pareto evolution (GEPA/DGM)*, operating behind an immutable, sandboxed verification core.

---

## 2. Core Research Papers & Architectural Synthesis

### A. The Darwin Gödel Machine (DGM)
- **Source:** UBC & Sakana AI (2025)
- **Concept:** Replaces impossible mathematical proofs of code superiority with **empirical validation against benchmarks and unit test suites**. An agent maintains an archive of candidate variations (prompts, tool wrappers, skill procedures), mutates them via foundation models, evaluates their offspring on test tasks, and promotes verified superiors.
- **Application to Nina:** Nina's self-development loop (`git_commit` + `run_checks` + `approve-merge`) will be expanded into a background DGM candidate generator that tests patch variants in isolated temp worktrees before presenting verified pull requests.

### B. GEPA (Genetic-Pareto Prompt & Skill Evolution)
- **Source:** Automated Prompt Optimization Research (DSPy-aligned evolution)
- **Concept:** Instead of manual prompt engineering, an LLM evaluator inspects execution traces flagged with failure modes (e.g., `EMPTY_ANSWER`, `TOOL_LOOP`, `UNVERIFIED_EDIT`), mutates system prompt instructions, tool descriptions, or `SKILL.md` steps, and runs Pareto selection across test cases.
- **Application to Nina:** Nina's `ai-session-audit` skill and SQLite episode logs will feed an automated reflection engine that mutates and optimizes active vault rules and procedural skills based on historical task success rates.

### C. Test-Time Compute (TTC) & Verifier Harnesses
- **Source:** SWE-bench / Reasoning Agent Architecture (2025-2026)
- **Concept:** Smaller open-weight or mid-tier models (like 30B Nemotron or Flash-tier models) matched with flagship models can outperform zero-shot prompts when the *harness* enforces test-time compute (parallel rollouts, best-of-$N$ voting, and recursive error-feedback loops with compile/test verifiers).
- **Application to Nina:** Nina's VOC router and kernel will incorporate parallel candidate rollouts for `deep_escalation` tasks, feeding exact test failure `stderr` back into targeted repair loops.

### D. Expected Value of Information (VoI) & Smart Laziness
- **Source:** Decision-Theoretic Proactive Agent Frameworks
- **Concept:** True proactivity requires knowing when *not* to interrupt. The agent computes $\text{VoI} = \text{Value}(\text{New Info}) - \text{Cost}(\text{Interruption})$.
- **Application to Nina:** Nina's EVI daemon will transition from static thresholding to dynamic VoI scoring, executing silent background pre-computation and batching alerts only when actionable utility exceeds interruption cost.

---

## 3. The Gen-4 Architectural Blueprint for Nina

```
┌────────────────────────────────────────────────────────────────────────┐
│                        IMMUTABLE KERNEL & SANDBOX                      │
│  (Path confinement · Command allowlist · Secret redaction · OS Sandbox)  │
└───────────────────────────────────┬────────────────────────────────────┘
                                    │
        ┌───────────────────────────┴───────────────────────────┐
        ▼                                                       ▼
┌───────────────────────────────┐                       ┌───────────────────────────────┐
│     ACTIVE EXECUTION LOOP     │                       │    BACKGROUND CONSOLIDATION   │
│  - VOC Router                 │                       │  - Sleep-cycle memory cleanup │
│  - TTC Parallel Rollouts      │                       │  - Episodic -> Semantic Facts │
│  - Deterministic Verifiers    │                       │  - SKILL.md Crystallization   │
└───────────────┬───────────────┘                       └───────────────┬───────────────┘
                │                                                       │
                └───────────────────────────┬───────────────────────────┘
                                            ▼
                                ┌───────────────────────┐
                                │   SQLITE FTS5 VAULT   │
                                │   (Facts, Rules,      │
                                │    Skills, Episodes)  │
                                └───────────────────────┘
```

### Phase Roadmap to Gen-4

| Phase | Milestone | Core Mechanism | Security Boundary |
|---|---|---|---|
| **Phase 1 (Current Baseline)** | Gen-1.5 Reliable Core | Read-first, exact patch, compile/test gate, auto-rollback, feature branch commits. | Process-level confinement, secret scrubbing. |
| **Phase 2** | Gen-2 Enhanced Scaffolding | Parallel candidate rollouts, structured tool serialization, compact context sliding windows. | Strict command allowlist (`python3`, `pytest`, `git`, `pip`). |
| **Phase 3** | Gen-3 Proactive Intelligence | VoI-gated background daemon, automated Telegram action cards, idle skill crystallization. | SSRF guards, allowlist chat gating. |
| **Phase 4** | Gen-4 Autonomous Self-Evolution | DGM/GEPA offline reflection loop, automated skill mutation & verification testing. | **OS-level container / bubblewrap sandbox** + human `approve-merge` gate. |

---

## 4. Safety & Invariant Guarantees

To ensure Nina never becomes an unaligned or runaway process ("Ultron"):
1. **The Read-Only Production Rule:** `main` and `master` remain strictly immutable to autonomous agents; all mutations occur on `feature/` or `fix/` branches.
2. **The Human-in-the-Loop Merge Gate:** No code change is promoted without explicit human review (`nina approve-merge`) and green test verification (`run_checks`).
3. **OS-Level Sandboxing:** Subprocesses and self-evolution runs execute within restricted container or namespace isolation (`bwrap` / `sandbox-exec`), preventing network egress and filesystem escape.
