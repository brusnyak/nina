"""python3 -m nina.core -p "task"  |  python3 -m nina.core   (inline REPL, native scrollback)."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .llm import LLMError, llm_from_env
from .loop import run_turn
from .prompt import build_system
from .registry import Registry
from .render import make_sink
from .safety import default_before_tool
from .session import Session
from .tools_core import core_tools, tool_search_tool
from .types import ToolCtx


def build(workdir: Path, home: Path, as_json: bool):
    reg = Registry()
    for t in core_tools():
        reg.register(t)
    reg.register(tool_search_tool(reg))
    reg.load_plugins([home / "tools", workdir / ".nina" / "tools"])
    ctx = ToolCtx(workdir=workdir, loaded=set(), emit=make_sink(as_json))
    return reg, ctx


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="nina.core")
    ap.add_argument("-p", "--prompt")
    ap.add_argument("--workdir", default=".")
    ap.add_argument("--home", default=str(Path.home() / ".nina"))
    ap.add_argument("--model")
    ap.add_argument("--session", default="main")
    ap.add_argument("--max-steps", type=int, default=16)
    ap.add_argument("--json", action="store_true", help="JSONL events on stdout (machine interface)")
    a = ap.parse_args(argv)
    workdir, home = Path(a.workdir).resolve(), Path(a.home)
    try:
        llm = llm_from_env(a.model)
    except LLMError as e:
        print(f"error: {e}")
        return 2
    reg, ctx = build(workdir, home, a.json)
    session = Session(home / "sessions" / f"{a.session}.jsonl")
    system, hook = build_system(workdir), default_before_tool(workdir)

    def one(prompt: str) -> int:
        t = run_turn(prompt, llm=llm, registry=reg, session=session, ctx=ctx, system=system,
                     max_steps=a.max_steps, before_tool=hook)
        if not a.json:
            print(t.text)
            v = "verified" if t.verified else ("unverified" if t.verified is False else "no edits")
            print(f"\n◇ {getattr(llm, 'model', '?')} · {t.steps} steps · {t.tokens} tok · {v}", file=sys.stderr)
        return 0 if t.stop == "final" else 1

    if a.prompt:
        return one(a.prompt)
    print("nina core · empty line or Ctrl-D to quit", file=sys.stderr)
    while True:
        try:
            line = input("\n› ").strip()
        except EOFError:
            return 0
        if not line:
            return 0
        one(line)


if __name__ == "__main__":
    sys.exit(main())
