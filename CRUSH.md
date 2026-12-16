# Nina dev rules (Crush)
- Read before writing. After every edit run `python3 -m compileall -q nina_pkg` and `pytest`; snapshot and roll back on failure.
- Commands allowlist: python3, pytest, git, pip. No em-dashes. One-line answers when possible.
- Verify in the real path before reporting.
