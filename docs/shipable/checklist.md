# Shipable-without-babysitting Checklist

## Reliability definition — the unattended contract

An agent is "shipable without babysitting" only if **every mutation** satisfies all of the following, unattended:

| # | Requirement | nina status |
|---|---|---|
| 1 | Read-first: every write/patch preceded by `fs_read` of exact target lines | Done (system prompt + `fs_patch` exact-match) |
| 2 | Exact-match patch: `old_text` must occur exactly once | Done (`tools.py`) |
| 3 | Compile + test gate after any mutation: `compileall -q` + `pytest -q` | Done (`run_checks`) |
| 4 | Auto-rollback on red at turn end | Done (`kernel.py` auto-gate + `rollback_edits`) |
| 5 | Commit to feature branch only, never `main`/`master`/`head` | Done (`git_commit`) |
| 6 | Never push — push is not a tool, blocked in `run_command` | Done |
| 7 | Observable evidence: test outcomes, file paths, durations, tokens, verified flag | Done (turn result + vault episodes) |
| 8 | Per-patch verification (not just turn-end) | **Gap** — recommended |
| 9 | Single active feature branch at a time | **Gap** — recommended |
| 10 | Human approval before merge to main | **Gap** — not implemented |
| 11 | OS-level sandbox (container/seccomp) for self-dev | **Gap** — not implemented |

## Evals without a live model (deterministic sandbox)

Modeled on Hermes `ab_eval`: isolated `tempfile.mkdtemp` sandbox per task → actions through the real tool dispatcher → observable checks on files/exit codes. No network, no live provider, no LLM-output assertions.

### Existing evals (`nina_pkg/nina/evals/`)

| File | Tests | What they assert |
|---|---|---|
| `test_command_allowlist.py` | 7 | `python3 --version`/`pip list`/`git status` OK; `python -c` blocked; `pip install/download` blocked; shell metacharacters blocked; destructive git blocked; `.env` reads blocked |
| `test_path_confinement.py` | 6 | `../` rejected; absolute `/etc/passwd` rejected; symlink escaping rejected; `.env` blocked, `.env.example` allowed; write→read roundtrip works |
| `test_agent_tasks.py` | 5 | Write+verify roundtrip; path escape raises; arbitrary-code blocked; `pip install` blocked; broken patch → rollback restores |
| `test_self_dev.py` | 4 | Edit→verify→commit to feature branch; refuses `main`; rollback on broken edit; path escape blocked; `python3 -c` blocked |

Run: `python3 -m pytest nina_pkg/tests nina_pkg/nina/evals -q` → **34 passed** (27 original + 4 self-dev + 3 nina added herself).

### Recommended eval additions
- Single-branch-only enforcement simulation
- Per-patch verify + immediate rollback on red
- Human-approval-gated merge simulation
- Network-egress blocking during self-dev

## Observability (what to keep for auditing unattended agents)

- Tool traces: name, duration, ok (per tool call)
- Token budgets per turn/ticket (VOC + Elastic Org)
- Reviewer verdicts (org.py Reviewer Gate persists `reviewer_verdict`)
- Episode log: goal, tools used, verified flag, tokens, duration, summary
- EVI watcher logs: drift detection, threshold crossings, dispatch/suppression

## Proactive / instinct work (bounded, not Ultron)

EVI daemon computes Expected Value of Information across:
- Local repo checks (`run_repo_checks`)
- GitHub releases/commits (`github_inspect`)
- AI topic web search (`web_search`)

Threshold-based dispatch to Telegram when `evi_score > evi_threshold` (default 0.45). Bounded by cooldowns, watcher enables/disables, and tool confinement — never autonomous main/push/deploy.

## Web access reliability

- `web_search`: DuckDuckGo-lite scraping + Wikipedia fallback. Good for docs/facts, unreliable for JS-heavy pages, logins, social media (Instagram), real-time feeds.
- `web_fetch`: urllib-based, blocks localhost/private IP (SSRF guard), no browser/lightpanda integration.
- No inherent sense of "last 30 days" — only what's in the vault or surfaced by web search.

## Language learning / online courses

**Cannot.** nina reads docs and writes code; she cannot "learn" a language like a human or complete an online course. No browser, no JS execution, no login handling.

## GitHub issue → task pipeline

`github_ingest_issues` fetches open GitHub issues and shapes them into Elastic Budgeted Org ticket specs (Planner/Engineer/Researcher/Reviewer) with hard token budgets + Reviewer Gate. nina can ingest real issues and self-dev them on feature branches.

## What remains before shipable (do not build yet without approval)

1. Per-patch verification gate (not just turn-end)
2. Single active feature branch enforcement
3. Human approval workflow before feature-branch → main merge
4. OS-level sandbox (container/seccomp) for self-dev turns
5. Outbound network allowlist / egress blocking
6. Secret env scrubbing from subprocess environment

No push, no commit, no deploy until you approve.
