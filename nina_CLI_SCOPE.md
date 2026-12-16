# Nina CLI Fix — Scope & Plan

## Problem Statement
The `nina` CLI chat is broken/poor UX:
1. Model doesn't produce final answers after tool calls (returns "Completed.")
2. Model unaware of its own code/tools
3. Messages run together — no visual separation between user/nina turns
4. No easy non-interactive way to test (requires live chat typing)

## Root Causes (from session review)
- Kernel loop (`kernel.py:run_turn`) forces synthesis after tools, but the model returns empty content on synthesis → falls back to "Completed."
- System prompt didn't describe Nina's own modules/tools (now added, unverified)
- `run_repl` printed user input and model output without separation lines
- No test harness for non-interactive testing

## What Was Done (partially, needs verification)
- `cli.py`: added user turn prefix, separation line, improved `_render_turn` with `is_first` flag
- `kernel.py`: added nina code structure to system prompt; added synthesis-after-tools block
- `evals/test_cli_chat.py`: non-interactive test harness (path imports broken)
- `evals/test_agent_tasks.py`: path imports broken (parents[1] → parents[3])

## What Still Needs to Be Done

### Phase 1: Fix the kernel loop (critical — model never answers)
The synthesis-after-tools block runs `chat_completion(tools=None)` but the model returns empty content. Need to:
- Debug why synthesis returns empty
- Ensure read-only tool calls (fs_glob) also trigger synthesis (currently they do, but model returns empty)
- Consider: after tool results, the model should be instructed to answer

### Phase 2: Fix CLI UX
- Verify `_render_turn` separation works
- Verify user turn prefix renders
- Add clear "nina" label before responses

### Phase 3: Fix test harness paths
- `test_cli_chat.py` and `test_agent_tasks.py` have wrong `parents[N]` (off by one)
- Tests import `nina` module but path calculation points to wrong dir

### Phase 4: Reinstall + end-to-end test
- `pipx install --force ./nina_pkg`
- Run `nina chat -p "<prompt>"` and verify model answers
- Run full pytest suite

## Files in Scope
- `nina_pkg/nina/kernel.py` — core fix (synthesis after tools)
- `nina_pkg/nina/cli.py` — UX fixes (verification needed)
- `nina_pkg/nina/evals/test_cli_chat.py` — fix imports, verify it works
- `nina_pkg/nina/evals/test_agent_tasks.py` — fix imports
- `nina_pkg/nina/config.py` — already has mask_secrets (verify exported)

## Not in Scope
- New features (telegram, daemon, org, vault)
- Packaging/install changes (already done)
- Pushing to GitHub (already done)
