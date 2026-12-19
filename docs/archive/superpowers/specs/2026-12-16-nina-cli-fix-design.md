# Nina CLI Fix — Design Doc

## Intent and why
Nina's CLI chat returns "Completed." instead of answers after tool calls, runs user/nina messages together without visual separation, defaults workdir to home (~), and its test harnesses can't import the nina module. These are root-cause issues in `kernel.py` (synthesis-after-tools block returns empty) and `cli.py` (no turn separation, wrong workdir default), compounded by broken test import paths.

## Goals / non-goals / anti-goals
**Goals:**
- Model produces real answers after tool calls, never "Completed."
- Clear user/nina turn separation in CLI
- Sensible default workdir (package dir or CWD, not home)
- Test harnesses import and run correctly

**Non-goals:**
- New features (telegram, daemon, org, vault)
- Packaging/install changes (already done)
- Pushing to GitHub

**Anti-goals:**
- Papering over "Completed." with a hardcoded fallback
- More unverified changes (what caused this session's TOOL_LOOPs)

## Constraints
- Python 3.11+
- No new dependencies beyond what's installed
- All existing tests must continue passing (27 tests)
- nina update must continue working via pipx

## Approaches considered
1. **Incremental in-place patches** — Fast, but risks repeating this session's unverified-change pattern.
2. **Rewrite kernel.run_turn() synthesis loop** — Addresses root cause; forces real text answer after tools.
3. **Minimal symptom patch** — Hardcoded fallback for empty synthesis; doesn't fix root cause.

**Selected: Approach 2** — The synthesis block is the root cause; fixing it properly prevents recurrence.

## What's left to the builder
- Fix kernel.py synthesis to force text answer after tool execution
- Fix cli.py run_repl/_render_turn for user/nina separation
- Fix workdir default in kernel.py
- Fix test harness import paths (parents[N] off by one)
- Reinstall + verify end-to-end
