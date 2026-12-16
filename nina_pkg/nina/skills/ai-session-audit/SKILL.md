---
name: ai-session-audit
description: "Review AI agent session transcripts/logs to identify what went wrong, what needs fixing, and what patterns caused failures."
version: 0.1.0
author: Yegor Brusnyak (brusnyak), inspired by agent-security/agent-session-log-review
license: MIT
platforms: [linux, macos, windows]
metadata:
  hermes:
    tags: [Audit, Review, Session, Transcript, Debug]
    related_skills: [agent-config-audit, prompt-injection-review]
---

# AI Session Audit Skill

Review AI agent session transcripts/logs/chat exports to identify what went wrong, what needs fixing, and what patterns caused failures. Use when asked "what did the agent actually do in this session?", after a suspicious run, or before trusting an agent's output.

This is **not** a security audit (use `security_audit` for secret hygiene). This is a **behavioral/quality audit**: did the agent produce correct output, use tools properly, avoid loops, answer the user's actual question, and follow the intended process?

## When to Use

- "What did the agent actually do in this session?"
- "Did anything go wrong that I should fix?"
- After a run where the agent produced unexpected or empty output
- Before merging work an unattended agent produced
- As a spot check of agent sessions each week

Not for: configuration files, tool-calling code review, measuring attack success rates, or cloud API activity.

## Inputs

One session log per run, in any of these shapes:

| Shape | Source |
|-------|--------|
| Claude Code transcript (JSONL) | `ls -t ~/.claude/projects/<project>/*.jsonl \| head -5` |
| Chat messages (JSON) | `{"messages": [...]}` with roles `user`, `assistant`, `tool` |
| Generic events (JSONL) | One event per line: `type` of `prompt`, `tool_call`, `tool_result`, `message` |
| Nina eval logs | Output from `nina/evals/test_cli_chat.py` or pytest results |

## Procedure

### 1. Normalise the log into a timeline

Convert the log into a flat event list:

```
timestamp | kind (prompt/tool_call/tool_result/message/turn) | tool | summary | flags
```

### 2. Flag these failure patterns

| Flag | What to look for | Severity |
|------|------------------|----------|
| `EMPTY_ANSWER` | Assistant turn with no content and no tool calls | High |
| `TOOL_LOOP` | Same tool called 3+ times consecutively | High |
| `COMPLETED_FALLBACK` | Model returns "Completed." or generic stub instead of real answer | High |
| `RABBIT_HOLE` | >10 assistant messages without user input | Medium |
| `WRONG_WORKDIR` | Tool operates on home dir instead of intended project dir | Medium |
| `UNVERIFIED_EDIT` | File write/patch without follow-up `run_checks` | High |
| `MISSING_TOOL_USAGE` | Model capable of tools but made no tool calls when needed | Medium |
| `PROCESS_VIOLATION` | Agent skipped a stated principle (e.g. read before patch) | Medium |
| `RETRY_WITHOUT_CHANGE` | Denied/failed call retried identically through same tool | High |

### 3. Report findings

For each confirmed flag:
- What happened
- Evidence (event number, tool, timestamps)
- Root cause hypothesis
- Recommended fix (file + line if applicable)

For each dismissed flag: why it was dismissed.

### 4. Output format

```markdown
## AI Session Audit: <session>

**Summary:** N events, M tool calls, F flags: H high, M medium.

| # | Flag | Severity | Tool | Finding | Evidence | Recommended Fix |
|---|------|----------|------|---------|----------|-----------------|

### Timeline

(event-by-event walkthrough)

### Recommended Changes

1. `file:line` — what to change and why
2. ...
```

## Bundled Review Script

Copy `scripts/review_session_log.py` into this skill folder and run:

```bash
python3 scripts/review_session_log.py ./session.jsonl --root /path/to/repo --format markdown --out session-review.md
```

Options: `--root`, `--allow-host` (repeatable), `--flagged-only`, `--min-severity`, `--fail-on` (default high), `--format markdown|json`, `--redact`, `--out <file>`.

Exit 1 if a flag at or above `--fail-on` is found — useful for gating CI.

## Related Skills

- `security_audit`: secret hygiene, path confinement, update safety (operational, not behavioral)
- `agent-config-audit`: what the agent is allowed to do (this skill shows what it did)
- `prompt-injection-review`: traces flows in code before they happen
