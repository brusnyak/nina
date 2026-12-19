M4 implementation plan
Problem/user/evidence: the owner needs noticed work queued safely; M4 and goals.py show only open work can currently be added.
Scope: migrate dedupe_key and needs_owner, atomic proposal decisions, deterministic finding parsing and a fixed offline repository gate, bounded idle intake, owner CLI flags. No vault parsing or automatic approvals.
Acceptance: public GoalStore lifecycle and migration tests; fixture intake, malformed input, caps, outbound and CLI tests; registry exposes no decisions. Run the exact supplied full pytest gate and commit.
Sequence: failing lifecycle test, store implementation; failing intake tests, parser and bounded collection; CLI/idle integration and tests; full gate and review.
