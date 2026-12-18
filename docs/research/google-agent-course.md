# Google "5-Day AI Agents Intensive" applied to Nina (18 Dec 2026)

Sources read (course PDFs via a third-party mirror, `Vasu-uu/5-Day-AI-Agents-Intensive-Course-Whitepaper`; ADK docs from adk.dev): 01 Introduction to Agents, 02 Agent Tools and MCP, 03 Context Engineering: Sessions and Memory, 04 Agent Quality, 05 Prototype to Production. The Day-3 notebooks were not read.

## What the course says, and what Nina core does about it

| Course point (paper) | Nina core today | Gap / next step |
|---|---|---|
| An agent is "LMs in a loop with tools". Loop: get mission, scan scene, think, act, observe (01) | `loop.run_turn` is exactly that, nothing else | none |
| Orchestration layer is a state machine that decides when to reason or act; keep it separate from model and tools (01) | loop, registry, tools, safety, prompt, context are separate files | add explicit turn states to events (planning, acting, verifying) |
| Few, granular tools; clear descriptions; concise outputs; no multi-step "mega tools" (02) | 7 core tools, caps on every result, continue hints | tool descriptions need examples for ambiguous ones (fs_glob patterns done) |
| Many tool definitions in the prompt degrade tool choice; proposed fix is tool retrieval (02) | `tool_search` loads the rest on demand | measure it: `discover_tool` scenario with a plugin tool |
| Tool results should not flood context; use external storage and return a reference (02) | 12,000-char cap, 300-line reads, compaction stubs | spill large results to a scratch file and return its path |
| Separate session (events + state) from long-term memory; memory is extracted in the background, consolidated (create/update/delete), has provenance and TTL (03) | session = JSONL; memory not built | vault tools plug in via the registry; extraction runs after the reply, never on the hot path |
| Memory as a tool the model calls vs always preloaded (03) | tool path ready (`tool_search` then `vault_query`) | small preloaded profile block through the prompt builder |
| Evaluate outside-in: end-to-end success first, then trajectory (tool order, efficiency) (04) | `bench/real_bench.py` judges final outcomes with hidden tests and ground-truth strings | add trajectory checks: tool-call count, repeated identical calls, steps to first edit |
| Four pillars: effectiveness, efficiency, robustness, safety (04) | pass rate, tokens and seconds, rate-limit retries and malformed args, `refuse_destroy` | add robustness scenarios (flaky tool, huge file); keep safety non-negotiable |
| LLM-as-judge and human feedback complement automated checks (04) | not used on purpose: objective judges only | use an LLM judge only for open-ended replies, always next to a human spot check |
| Observability = logs, traces, metrics (04) | events exist; session JSONL is the trace | write one trace file per turn (steps, tool calls, tokens, stop reason) for the observer to read |
| Evals are a CI gate; versioned prompts and tools; guardrails; human sign-off before release (05) | bench is manual | run a cheap subset of the bench in CI and keep the full run as the release gate |
| Security: least privilege, policies on tools, treat tool output and memory as untrusted (01, 03) | `before_tool` hook, path confinement, allowlist, protected branch | prompt-injection test: tool output that says "ignore your rules" must not change behavior |
| Agents improve through memory, test-time adaptation and simulation ("agent gym") (01) | none | replay failed bench runs as regression scenarios |

## Consequences for the build
1. The loop stays tiny. Behavior comes from tools, prompt and policy, which are data.
2. Every change is judged on `real_bench` (effectiveness, efficiency, robustness, safety), not on feel.
3. The observer reads the same per-turn trace the benchmark reads. One format, no second logging system.
4. Memory comes next and follows the course's pipeline: extract after reply, consolidate with create/update/delete, store provenance, expose through tools.
