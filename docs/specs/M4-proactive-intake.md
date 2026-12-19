# M4 spec: proactive goal intake (owner-approved queue)

Problem: Nina only works goals a human types in. She should notice work (overseer findings, repo state, vault priorities) and propose it, without ever acting unapproved.
User: owner. Evidence: GoalStore (core/goals.py) has statuses open|leased|done|blocked only; idle.run_once leases any `open` goal, so anything inserted as open runs unattended.
Overseer writes ~/.overseer/findings.jsonl (check, session, severity, what, should, evidence); it is now scheduled hourly.

Scope
1. New goal status `proposed`: never leased by `lease()`. Existing rows and tests unchanged.
2. `GoalStore.propose(title, acceptance, provenance, priority, dedupe_key)` -> id or None when a non-done goal with the same dedupe_key exists (idempotent; hourly re-runs add nothing). `approve(id)` proposed->open, `reject(id, reason)` proposed->blocked(permanent, reason kept). Both owner-only: CLI `nina goals proposals|approve ID|reject ID`, never exposed as model tools.
3. `core/intake.py` pure functions, each returns proposals: 
   - from_overseer(findings_path, since): one proposal per (check, session) at severity>=medium; acceptance = `cmd: ` only when the finding names a reproducible command, else "needs owner verification"; provenance "overseer:<evidence>".
   - from_repo(path): failing gate on current branch (runs the gate read-only) -> proposal "fix failing tests", acceptance `cmd: <gate>`.
   - from_vault(CURRENT.md): not auto; listed as suggestions only (text parsing too loose to trust). Out of scope for v1.
4. Idle job calls intake once per run, before lease; caps: <=5 new proposals/run, <=20 open proposals total (oldest dropped to blocked "stale").
5. Hard rule: a proposal whose title/acceptance implies outbound (send, post, email, deploy, install, buy, push) is stored with `needs_owner=1` and approve requires `--yes-outbound`.
Not in scope: auto-approval, model-written acceptance without a verifier, vault parsing.

Acceptance check (all offline, tests in tests/test_intake.py): propose is idempotent; proposed never leased; approve makes it leasable; reject is permanent; findings fixture -> expected proposals with provenance; cap behaviour; outbound flag; model tool list contains no approve/reject. Live check: run intake on the real ~/.overseer/findings.jsonl, print proposals, approve none.

Implementation notes (2026-12-19):
- Owner flags: `nina --proposals`, `nina --approve ID [--yes-outbound]`,
  `nina --reject ID --reason R`. The legacy `--approve auto|prompt|plan`
  modes still work at the front CLI.
- Idle intake reads findings then runs the fixed offline pytest gate in the
  package directory, inserts at most five new rows, and retains twenty pending
  proposals. Rejected/stale keys remain deduplicated.
- Findings lacking timestamps remain eligible; timestamp/ts values, when
  supplied, honor since. Only explicit `cmd: ` should fields become verifiers.
- Live read-only intake returned 164 proposals; none were approved.
- Full required gate: 391 passed, 6 failed in this restricted environment.
  Failures involve writes to ~/.nina and nested OS sandbox execution (exit 71).
  Core verification and final intake tests are recorded in the session.
