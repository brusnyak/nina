# Nina Self-Development Safety

## Status: DO NOT BUILD autonomous self-dev merge to main yet

Autonomous self-modification that merges to `main` without a human approval gate and an OS-level sandbox is **disabled by default**. nina may edit her own code on a feature branch, but promotion to `main` requires explicit human approval.

## Constraints

### Single-branch constraint
nina commits to **one active self-dev feature branch at a time** (never `main`/`master`/`head`, never pushes). Parallel `feature/*` branches for self-dev are not allowed — require merge/cleanup before starting a new one.

### Read-first enforcement
Every `fs_write`/`fs_patch` must be preceded by `fs_read` of the exact target lines. `fs_patch` requires `old_text` to occur exactly once (0 matches → error, >1 matches → error). No fuzzy/regex patching.

### Per-patch verification gate
Run `run_checks` (compileall + pytest) after each mutation, not just at turn end. On red, auto-rollback immediately via `rollback_edits`. Do not attempt repair more than once — roll back and halt self-dev.

### Human merge approval
Feature-branch commit is allowed, but promotion to `main` requires explicit human approval (e.g., CLI `nina approve-merge <branch>` or PR review). `git_commit` must never target main; `git push` remains blocked entirely (no push tool exists; `push` is in `BLOCKED_GIT_SUBCOMMANDS`).

### Breakout hardening (status)
- Process-level confinement (path confinement, command allowlist, protected branch guards, and secret scrubbing in subprocesses via `clean_env()`, plus `NINA_NO_NET=1` offline web tool toggle) is active in `nina/guard.py`, `nina/core/safety.py`, and `nina/core/keys.py`.
- Full OS-level container/seccomp/network-egress sandboxing (`bwrap`/`sandbox-exec`) remains recommended before running completely unattended overnight self-modification on untrusted code.

## Tool boundaries

| Tool | Allowed | Blocked |
|---|---|---|
| `fs_read`/`fs_patch`/`fs_write` | Paths inside repo root | Absolute paths, `..` escapes, escaping symlinks, `.env`/`.git/*`, protected branches |
| `run_command` | `python3`, `pytest`, `git` (read-only), `pip list/show/check` | Pipelines with `python3 -c` / `sh -c` / `curl`, `pip install`, shell metacharacters, destructive git commands, `.env` args |
| `web_search`/`web_fetch`/`github_*` | Outbound-only to public endpoints (disabled when `NINA_NO_NET=1`) | No localhost/private IP (SSRF guard) |
| `git_commit` | Feature branches only | `main`/`master`/`head`; no push |

### Core hook additions

`nina/core/safety.py` enforces destructive-code/script checks in `before_tool`: written/patched code and scripts invoked via `run_command` containing `shutil.rmtree`, `os.remove/unlink/rmdir`, `Path.unlink`/`rmdir`, or `rm -rf` patterns are denied with a clear reason. Untrusted test modification during coding turns is also flagged so models cannot weaken acceptance checks to fake passing tests.

## Existing self-dev evals

`nina_pkg/nina/evals/test_self_dev.py` — deterministic sandboxed tests (no live model, no network):
- Feature-branch edit → `run_repo_checks` passes → `approve-merge feature/nina-*` merges cleanly
- Refuses edits/merges targeting protected `main` branch
- Syntax-error patch → refused with file unchanged
- Path escape (`../outside.txt`) blocked

**Recommended additions:** single-branch-only enforcement, per-patch verify, human-approval-gated merge simulation, network-egress blocking.

## Target policy for overnight self-development (18 Dec 2026)

Target architecture and phases are in `docs/VISION.md` and `docs/runway/RUNWAY.md` §10. Until the gaps above are closed, an overnight/self-dev run stays inside these bounds:

- Work only on one `agent/*` branch in a fresh worktree; never `main`, never push; promotion stays human-approved (`nina approve-merge` or PR review).
- Pre-agree the acceptance command and budget (time, attempts, tokens); the driver re-runs the deterministic gate (tests/bench/hidden acceptance) — Nina's own report is not the gate.
- Offline only for the modification loop until the OS sandbox exists; no new network tools or credential access during self-edit.
- Every proposal carries a trace, model/token/latency stats and a receipt (what ran, what changed, what was verified); failed attempts roll back and stop within budget.
- Approval state/grants are separate from model text and bind to the exact action shown; secrets remain outside the model's reach (surrogate/fill-only credentials).
- OS sandbox (filesystem/network/process confinement), egress policy and credential surrogation are hard prerequisites before any unattended self-dev promotion beyond a branch proposal.
