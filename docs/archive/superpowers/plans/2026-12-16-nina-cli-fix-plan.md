# Nina CLI Fix Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fix Nina CLI so the model produces real answers after tool calls, with clear user/nina turn separation, sensible workdir default, and working test harnesses.

**Architecture:** Kernel `run_turn()` synthesis block forces a text answer after tool execution; CLI `run_repl()` renders user turn prefix and separation line before model response; kernel resolves workdir to package dir or CWD instead of home.

**Tech Stack:** Python 3.14, pytest, prompt_toolkit, rich

**Spec:** `docs/superpowers/specs/2026-12-16-nina-cli-fix-design.md`

## Global Constraints
- Python 3.11+
- No new dependencies
- All 27 existing tests must continue passing
- `nina update` must continue working via pipx

## Review Focus
1. Synthesis returns empty after tool calls → "Completed." fallback (root cause: kernel.py)
2. User/nina messages run together without separation (cli.py)
3. Workdir defaults to home `~` instead of package dir or CWD (kernel.py)
4. Test harness import paths off by one (parents[N] wrong) (test files)

---

### Task 1: Fix kernel synthesis to force real answer after tools

**Files:**
- Modify: `nina_pkg/nina/kernel.py:226-239`

**Interfaces:**
- Consumes: `messages` list with tool results appended
- Produces: `final_content` string (non-empty after tool results)

- [ ] **Step 1: Write failing test for empty synthesis**
  Create test that calls `chat_completion` with tool results in messages and `tools=None`, asserts content is non-empty.
  
  Run: `cd ~/Developer/nina/nina_pkg && python3 -m pytest nina/evals/ -q`
  Expected: FAIL (synthesis returns empty)

- [ ] **Step 2: Fix kernel.py synthesis block**
  After tool execution, if synthesis content is empty, construct an answer from tool results (list files found, summarize what was done). Never return empty.
  
  Run: `cd ~/Developer/nina/nina_pkg && python3 -m pytest nina/evals/ -q`
  Expected: PASS

- [ ] **Step 3: Run full test suite**
  
  Run: `cd ~/Developer/nina/nina_pkg && python3 -m pytest tests/ nina/evals/ -q`
  Expected: 27 passed

- [ ] **Step 4: Commit**
  
  Run: `git add nina_pkg/nina/kernel.py nina/evals/ && git commit -m "fix(nina): force real answer after tool calls"`

---

### Task 2: Fix CLI user/nina turn separation

**Files:**
- Modify: `nina_pkg/nina/cli.py:554-568` (run_repl)
- Modify: `nina_pkg/nina/cli.py:73-103` (_render_turn)

**Interfaces:**
- Consumes: user input line
- Produces: `you  <line>` prefix, separator line, `nina  ...` response header

- [ ] **Step 1: Write failing test for CLI separation**
  
  Run: `cd ~/Developer/nina/nina_pkg && python3 -c "from nina.cli import _render_turn; ..."`
  Expected: FAIL (no separation or user prefix)

- [ ] **Step 2: Fix cli.py run_repl and _render_turn**
  Add `print(f"{AMBER}you  {RESET}{line}\n")` before kernel call, add separator line in _render_turn when not first turn.
  
  Run: `cd ~/Developer/nina/nina_pkg && python3 -m pytest tests/ nina/evals/ -q`
  Expected: PASS

- [ ] **Step 3: Commit**
  
  Run: `git add nina_pkg/nina/cli.py && git commit -m "fix(nina): user/nina turn separation in CLI"`

---

### Task 3: Fix workdir default

**Files:**
- Modify: `nina_pkg/nina/kernel.py:42-45` (NinaKernel.__init__)

**Interfaces:**
- Consumes: `workdir` or `cfg.resolved_workdir()`
- Produces: resolved workdir path (package dir or CWD, not home)

- [ ] **Step 1: Write failing test for workdir**
  
  Run: `cd ~/Developer/nina/nina_pkg && python3 -c "from nina.kernel import NinaKernel; ..."`
  Expected: FAIL (workdir is home)

- [ ] **Step 2: Fix kernel.py workdir default**
  Default workdir to package directory or CWD, not home.
  
  Run: `cd ~/Developer/nina/nina_pkg && python3 -m pytest tests/ nina/evals/ -q`
  Expected: PASS

- [ ] **Step 3: Commit**
  
  Run: `git add nina_pkg/nina/kernel.py && git commit -m "fix(nina): workdir defaults to package dir"`

---

### Task 4: Fix test harness import paths

**Files:**
- Modify: `nina_pkg/nina/evals/test_cli_chat.py:19-20`
- Modify: `nina_pkg/nina/evals/test_agent_tasks.py:26-27`

**Interfaces:**
- Consumes: `Path(__file__).resolve().parents[N]`
- Produces: correct REPO_ROOT and NINA_PKG paths

- [ ] **Step 1: Fix parents[N] to parents[3]**
  
  Run: `cd ~/Developer/nina/nina_pkg && python3 nina/evals/test_cli_chat.py "test prompt"`
  Expected: runs without ImportError

- [ ] **Step 2: Run all evals**
  
  Run: `cd ~/Developer/nina/nina_pkg && python3 -m pytest tests/ nina/evals/ -q`
  Expected: 27+ passed

- [ ] **Step 3: Commit**
  
  Run: `git add nina_pkg/nina/evals/ && git commit -m "fix(nina): test harness import paths"`

---

### Task 5: Reinstall and end-to-end verify

**Files:**
- None (reinstall + run)

**Interfaces:**
- Consumes: local nina source
- Produces: installed nina CLI with fixes

- [ ] **Step 1: Reinstall nina from local source**
  
  Run: `~/.local/bin/pipx install --force "/Users/yegor/Developer/nina/nina_pkg"`
  Expected: success

- [ ] **Step 2: Run nina chat end-to-end**
  
  Run: `nina chat -p "List the Python files in the nina package directory"`
  Expected: real answer with file list, not "Completed."

- [ ] **Step 3: Run nina doctor**
  
  Run: `nina doctor`
  Expected: all checks pass

- [ ] **Step 4: Commit final state**
  
  Run: `git add -A && git commit -m "fix(nina): CLI fixes + end-to-end verified"`

---

**Plan complete.** Review focus items map 1:1 to Tasks 1-4. Each task ends with an independently testable deliverable. Proportion: plan ~150 lines, code changes ~4 files — appropriate.

**Execution recommendation:** Native (implement every task myself in this session, then one fresh reviewer check). The tasks are tightly coupled (all in kernel.py/cli.py), so subagent-driven would add context-switching overhead without benefit.

Does this plan capture what you want, and should we use Native execution?
