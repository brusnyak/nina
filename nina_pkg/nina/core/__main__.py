"""python3 -m nina.core -p "task"  |  python3 -m nina.core   (inline REPL, native scrollback)."""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

from ..config import core_home, core_runtime_settings
from . import models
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


def resolve_model(requested: str | None, prompt: str, home: Path, config_model: str = "") -> str:
    req = (requested or "").strip()
    if req and req.lower() != "auto":
        return req
    if not req and os.environ.get("NINA_MODEL"):
        return os.environ["NINA_MODEL"]
    if not req and config_model:
        return config_model
    return models.choose_model(prompt=prompt, home=home, requested="auto")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="nina.core")
    ap.add_argument("-p", "--prompt")
    ap.add_argument("--workdir", default=".")
    ap.add_argument("--home", default=None, help="Nina home (default: NINA_HOME or ~/.nina)")
    ap.add_argument("--model", help="model id, or 'auto' to route by task class from measured results")
    ap.add_argument("--session", default="main")
    ap.add_argument("--max-steps", type=int, default=40)
    ap.add_argument("--json", action="store_true", help="JSONL events on stdout (machine interface)")
    ap.add_argument("--list-models", action="store_true", help="print the model catalog and measured stats")
    a = ap.parse_args(argv)
    workdir, home = Path(a.workdir).resolve(), core_home(a.home)
    if a.list_models:
        print(models.describe(home))
        return 0
    settings = core_runtime_settings(home)
    reg, ctx = build(workdir, home, a.json)
    session = Session(home / "sessions" / f"{a.session}.jsonl")
    system, hook = build_system(workdir), default_before_tool(workdir)

    def one(prompt: str) -> int:
        model = resolve_model(a.model, prompt, home, config_model=settings["model"])
        try:
            llm = llm_from_env(model, key_env=settings["key_env"], base_url=settings["base_url"],
                              alt_envs=settings["alt_envs"])
        except LLMError as e:
            print(f"error: {e}")
            return 2
        t0 = time.perf_counter()
        t = run_turn(prompt, llm=llm, registry=reg, session=session, ctx=ctx, system=system,
                     max_steps=a.max_steps, before_tool=hook)
        secs = time.perf_counter() - t0
        if not a.json:
            print(t.text)
            v = "verified" if t.verified else ("unverified" if t.verified is False else "no edits")
            print(f"\n◇ {model} · {t.steps} steps · {t.tokens} tok · {v}", file=sys.stderr)
        if t.stop != "error":
            ok = t.stop == "final" and t.verified is not False
            try:
                models.record(home, model, models.classify_task(prompt), ok=ok, tokens=t.tokens, secs=secs)
            except (OSError, ValueError, TypeError):
                pass  # a stats write must never break the answer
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
