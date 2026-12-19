#!/usr/bin/env python3
"""Easy non-interactive Nina CLI test harness on the unified nina.core runtime."""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

try:
    from nina.agent.runner import run_headless_turn
    from nina.config import NinaConfig
    from nina.vault import NinaVault
except ImportError:
    NINA_PKG = Path(__file__).resolve().parents[2]
    if str(NINA_PKG) not in sys.path:
        sys.path.insert(0, str(NINA_PKG))
    from nina.agent.runner import run_headless_turn  # noqa: E402
    from nina.config import NinaConfig  # noqa: E402
    from nina.vault import NinaVault  # noqa: E402


def run_prompt(prompt: str, workdir: str | None = None) -> dict:
    wd = Path(workdir or tempfile.mkdtemp(prefix="nina-chat-test-"))
    cfg = NinaConfig()
    vault = NinaVault(wd / "vault.db")
    res = run_headless_turn(prompt, cfg=cfg, vault=vault, workdir=wd, home=wd, session_id="chat_test", max_steps=6, surface="cli")
    return {
        "prompt": prompt,
        "model": res.model,
        "content": res.content,
        "verified": res.verified,
        "tools": [t["name"] for t in res.tools],
        "tokens": res.tokens_used,
        "duration_ms": res.duration_ms,
    }


def main() -> int:
    if len(sys.argv) < 2:
        print('Usage: test_cli_chat.py "<prompt>"')
        return 1

    result = run_prompt(sys.argv[1])
    print(f"\n{'='*60}")
    print(f"Prompt: {result['prompt']}")
    print(f"{'='*60}")
    print(f"Model : {result['model']}")
    print(f"Tools : {', '.join(result['tools']) or '(none)'}")
    print(f"Verified: {result['verified']}")
    print(f"Tokens: {result['tokens']}  Duration: {result['duration_ms']}ms")
    print(f"{'-'*60}")
    print(result["content"])
    print(f"{'='*60}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
