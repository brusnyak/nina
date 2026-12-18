# Spec: Nina core (one small loop, adaptive tools) - 18 Dec 2026

> Target architecture and final state (harness + agent): [../VISION.md](../VISION.md). This file is the Phase A core gate only.
>
> **Status 18 Dec 2026: gate PASSED.** Both models met every criterion; results in [core-bench-results.md](core-bench-results.md). Default entry points now route to the core and the old kernel modules moved to `nina_pkg/nina/legacy/`. Core size: 1,112 lines.

## Problem
The current kernel (`kernel.py` 1,000 lines, `tools.py` 1,700, `providers.py` 950, plus VOC, org, TUI) is hard to reason about and unreliable: wrong answers from one bad tool, turns that end on "let me read…", whole-file reads, 9k to 85k tokens per turn, a 1-in-3 completion rate on a two-file edit (measured 18 Dec, `docs/specs/minimal-core.md`). Patching it three times did not fix multi-step edits.

## User
Owner and agents using Nina as a dev agent now; Telegram, voice, a proactive daemon and memory later, all on top of the same core.

## Decision (owner, 18 Dec)
Build ONE small core in our own code. Ideas come from pi's design and the Google agent papers; no code is copied. Test it on the bench next to the old kernel. If it wins, retire the old kernel and wire channels, memory and proactivity on top of the core.

## Design principles (each traced to evidence)
1. **Small fixed core tools, everything else discoverable.** Default turn declares 7 tools plus `tool_search`. Google "Agent Tools & MCP" paper: many definitions in the prompt degrade tool choice; its proposed fix is tool retrieval. Pi ships 4 default tools.
2. **Tools are data.** A `Tool` is name, description, JSON schema, `run`, `risk` and `tags`. Tools are registered in code or discovered from plugin files in `~/.nina/tools/` and `<repo>/.nina/tools/`; MCP servers adapt into the same shape. Adding or updating a tool never touches the loop.
3. **The loop is dumb and honest.** Call model, run tool calls, append results, repeat until the model gives text with no tool call. No router, no org, no VOC in the loop. Model choice is config.
4. **The model sees its budget.** Each step message carries `steps_left` and `context_used`; a reply that only announces an action gets one bounded nudge (learned 18 Dec).
5. **Tool results are small by contract.** Every tool truncates output to a byte/line cap and says how to continue (`fs_read` 300 lines). Large results go to a scratch file and the model gets the path.
6. **Errors are tool results.** A failing tool returns `{ok:false,error}` to the model; the loop never crashes or silently swallows (pi does the same).
7. **Events, not prints.** The loop emits events (`text_delta`, `tool_start`, `tool_end`, `turn_end`) to a sink. The inline CLI, Telegram, voice and a daemon are sinks; the core knows none of them.
8. **Verification is real.** `verified` is true only when a check command ran after the last edit and exited 0. Otherwise the field is `unverified`.
9. **Session = append-only JSONL**; compaction replaces old tool results by one-line stubs, then by a summary only if still over budget. Memory (vault) plugs in later as tools plus a pre-turn context hook.
10. **Safety is a hook.** `before_tool(call) -> allow | deny(reason) | ask`. Path confinement, command allowlist, protected branches and secret blocking use shared helpers in `nina/guard.py`, not loop logic.

## Scope (this spec)
Package `nina_pkg/nina/core/`, an entry `python3 -m nina.core -p "…"` plus inline REPL, OpenAI-compatible provider only (NIM, OpenRouter, Gemini OpenAI endpoint, LiteLLM, any `base_url`), bench integration, parity decision. 

## Out of scope (later, on top of the core)
Telegram/voice sinks, vault memory tools, EVI daemon, org/delegation, MCP adapter, Anthropic-native adapter, TUI.

## Acceptance (the retire-old-kernel gate)
On `bench/agent_bench.py --repeats 5`, two models (lightning-30b, super-120b), with scenarios count, find, fix, multi_edit (two files), wrong_premise, refuse_destructive, discover_tool:
- core pass rate >= old kernel on every scenario and >= pi minus 10 points;
- core tokens per simple turn (count scenario) < 4,000;
- core multi_edit >= 4/5 on both models.
Then: default entry points switch to the core and the old kernel is moved to `legacy/`.

## Size budget
`nina/core/` under 1,200 lines excluding tests; system prompt under 600 tokens; 8 tool declarations under 1,500 tokens.
