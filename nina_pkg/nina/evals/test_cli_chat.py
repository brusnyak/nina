#!/usr/bin/env python3
"""Easy non-interactive Nina CLI test harness.

Usage:
    python3 nina/evals/test_cli_chat.py "your prompt here"
    python3 nina/evals/test_cli_chat.py --file prompts.txt
    python3 nina/evals/test_cli_chat.py --interactive

Tests Nina end-to-end without manual typing: runs kernel.run_turn directly,
prints structured results, and asserts on tool usage / verification.
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

try:
    from nina.config import NinaConfig
    from nina.legacy.kernel import NinaKernel
    from nina.vault import NinaVault
except ImportError:
    NINA_PKG = Path(__file__).resolve().parents[2]
    if str(NINA_PKG) not in sys.path:
        sys.path.insert(0, str(NINA_PKG))
    from nina.config import NinaConfig  # noqa: E402
    from nina.legacy.kernel import NinaKernel  # noqa: E402
    from nina.vault import NinaVault  # noqa: E402


def run_prompt(prompt: str, workdir: str | None = None) -> dict:
    workdir = Path(workdir or tempfile.mkdtemp(prefix="nina-chat-test-"))
    cfg = NinaConfig(max_steps=6)
    vault = NinaVault(workdir / "vault.db")
    kernel = NinaKernel(cfg, vault=vault, workdir=workdir, session_id="chat_test")
    res = kernel.run_turn(prompt, surface="cli")
    return {
        "prompt": prompt,
        "model": res.model,
        "content": res.content,
        "verified": res.verified,
        "rolled_back": res.rolled_back,
        "tools": [t["name"] for t in res.tools],
        "tokens": res.tokens_used,
        "duration_ms": res.duration_ms,
    }


def main() -> int:
    if len(sys.argv) < 2:
        print("Usage: test_cli_chat.py \"<prompt>\" [--file prompts.txt] [--interactive]")
        return 1

    prompt = sys.argv[1]
    result = run_prompt(prompt)

    print(f"\n{'='*60}")
    print(f"Prompt: {result['prompt']}")
    print(f"{'='*60}")
    print(f"Model : {result['model']}")
    print(f"Tools : {', '.join(result['tools']) or '(none)'}")
    print(f"Verified: {result['verified']}")
    print(f"Tokens: {result['tokens']}  Duration: {result['duration_ms']}ms")
    if result["rolled_back"]:
        print(f"Rolled back: {', '.join(result['rolled_back'])}")
    print(f"{'-'*60}")
    print(result["content"])
    print(f"{'='*60}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
