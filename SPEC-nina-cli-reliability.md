# Spec: Nina CLI reliability and UX fixes

## Problem
The Nina interactive CLI (`nina` / `nina -p`, served by `nina_pkg/nina/cli.py` → `nina/legacy/kernel.py`) is unreliable and unpleasant to use, which is the owner's main complaint:
1. **Messages run together** — user turns and Nina replies lack clear visual separation; streaming output can collide with the rendered turn, so replies appear to "go into itself on the same line" instead of starting on a new line.
2. **Model often gives no final answer after tools** — `_synthesize_final_text` asks the model to synthesize after tool execution, but the model returns empty content, so Nina falls back to a terse "Done - N reads, N writes" tool-count summary or "Completed." instead of a real answer.
3. **Model reasoning not exposed** — when the model returns `reasoning_content`, the CLI does not surface it clearly.
4. **No reliable non-interactive CLI test path** — `nina -p` goes through the legacy kernel with no deterministic test asserting a substantive answer.

## Evidence
- `nina_CLI_SCOPE.md` (repo): "Model doesn't produce final answers after tool calls (returns 'Completed.')", "Messages run together — no visual separation between user/nina turns", "No test harness for non-interactive testing".
- Owner's latest message: "her current cli is weird, mesages don't continue from the new line but go into itself on the same line, she doesn't track the context like you do nor expose model reasoning like you do".
- `tests/test_kernel_continue.py` already proves the legacy kernel can be tested deterministically with mocked `chat_completion`.
- 437 tests currently pass (`python3 -m pytest -q tests tests/core` from `nina_pkg/`).

## User
Yegor (owner of Nina). Wants Nina to be a great, reliable agent; specifically wants the CLI to behave like a proper chat (clear turns, real answers, visible reasoning) rather than a bloated, unreliable tool.

## Scope
In scope:
- `nina_pkg/nina/cli.py` — `run_repl` turn rendering (`_render_turn`), streaming handling, user-turn labeling, inter-turn separation.
- `nina_pkg/nina/legacy/kernel.py` — `_synthesize_final_text` (ensure a substantive non-empty answer after tools), `_synthesize_from_tools` (better fallback), reasoning-content propagation.
- New tests under `nina_pkg/tests/` (or `nina_pkg/nina/evals/`) asserting turn separation and synthesis reliability with mocked LLM.

Out of scope:
- Removing the legacy kernel or merging the two runtimes (core vs legacy) — that's a larger architectural decision.
- New features (telegram, daemon, org, vault, MCP).
- Model/router changes.

## Acceptance checks
1. **Turn separation**: each Nina reply in the REPL is clearly separated from the user turn and from previous turns (user label + blank separator + Nina label/footer).
2. **Substantive answer after tools**: when the model is asked to synthesize after tool calls, `_synthesize_final_text` returns non-empty content grounded in tool results; the empty-content fallback path is exercised in a test.
3. **Reasoning exposed**: `reasoning_content` from the model is rendered in the CLI when present.
4. **No regressions**: `python3 -m pytest -q tests tests/core` from `nina_pkg/` still passes (437 tests).
5. **New tests pass**: tests written for 1–3 above pass.
