"""REPL slash commands as data: name -> (usage, description, handler). Local only."""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from ..core import models
from .render import format_trace

_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$")
TIERS = ("weak", "mid", "strong")


@dataclass
class ReplState:
    home: Path
    workdir: Path
    model: str | None
    session: str
    tier: str | None
    system: str
    trace: Callable[[], list]
    info: Callable[[], dict[str, Any]]
    default_model: str = ""
    approval_mode: str = "auto"
    last_selected: dict[str, str] = field(default_factory=dict)

    @property
    def model_mode(self) -> str:
        return self.model or self.default_model or "auto"


@dataclass
class Result:
    out: str = ""
    exit: bool = False


def _model(st: ReplState, arg: str) -> Result:
    if not arg:
        selected = st.last_selected.get(st.session, "none yet")
        return Result(f"model: {st.model_mode}\nlast selected: {selected}\nusage: /model <id|auto>   (see /models)")
    st.model = arg.split()[0]
    return Result(f"model set to {st.model}")


def _models(st: ReplState, arg: str) -> Result:
    return Result(models.describe(st.home))


def _tier(st: ReplState, arg: str) -> Result:
    if not arg:
        return Result(f"tier: {st.tier or 'adaptive'}   usage: /tier weak|mid|strong|auto")
    if arg == "auto":
        st.tier = None
        return Result("tier: adaptive")
    if arg not in TIERS:
        return Result(f"tier '{arg}' is not one of weak, mid, strong, auto")
    st.tier = arg
    return Result(f"tier set to {arg}")


def _session(st: ReplState, arg: str) -> Result:
    if not arg:
        return Result(f"session: {st.session}   usage: /session <name>   (see /sessions)")
    if not _NAME.match(arg):
        return Result("invalid session name: use letters, digits, - and _ (max 40)")
    st.session = arg
    return Result(f"session: {arg}")


def _sessions(st: ReplState, arg: str) -> Result:
    d = st.home / "sessions"
    rows = []
    for f in sorted(d.glob("*.jsonl")) if d.is_dir() else []:
        try:
            n = sum(1 for _ in f.open(encoding="utf-8", errors="replace"))
        except OSError:
            n = 0
        rows.append(f"{'*' if f.stem == st.session else ' '} {f.stem}  ({n} msgs)")
    return Result("\n".join(rows) or "no sessions yet")


def _new(st: ReplState, arg: str) -> Result:
    name = arg or f"s-{time.strftime('%m%d-%H%M%S')}"
    if not _NAME.match(name):
        return Result("invalid session name: use letters, digits, - and _ (max 40)")
    st.session = name
    return Result(f"new session: {name} (the old one stays on disk)")


def _clear(st: ReplState, arg: str) -> Result:
    return _new(st, "")


def _prompt(st: ReplState, arg: str) -> Result:
    return Result(st.system)


def _status(st: ReplState, arg: str) -> Result:
    i = st.info()
    return Result("\n".join([
        f"model:    {st.model or st.default_model or 'auto'}",
        f"tier:     {st.tier or 'adaptive'}",
        f"approval: {st.approval_mode}",
        f"session:  {st.session}",
        f"keys:     {i.get('keys', '?')} ({', '.join(i.get('key_names', [])) or 'none in env'})",
        f"workdir:  {st.workdir}",
    ]))


def _approve(st: ReplState, arg: str) -> Result:
    from ..config import APPROVAL_MODES, load_config, normalize_approval_mode, save_config

    if not arg:
        return Result(f"approval: {st.approval_mode}\nusage: /approve auto|prompt|plan")
    cand = normalize_approval_mode(arg.split()[0].lower())
    if arg.split()[0].lower() not in APPROVAL_MODES:
        return Result(f"approval '{arg}' is not one of: {', '.join(APPROVAL_MODES)}")
    st.approval_mode = cand
    try:
        cfg = load_config()
        cfg.approval_mode = cand
        save_config(cfg)
    except Exception:
        pass
    return Result(f"approval mode set to {cand}")


def _trace(st: ReplState, arg: str) -> Result:
    return Result(format_trace(st.trace()))


def _exit(st: ReplState, arg: str) -> Result:
    return Result(exit=True)


def _version(st: ReplState, arg: str) -> Result:
    return Result("nina 0.1.0")


def _soul(st: ReplState, arg: str) -> Result:
    from .persona import SOUL_PRESETS, load_soul, render_soul_markdown, reset_soul

    parts = arg.split()
    if not parts or parts[0].lower() == "show":
        return Result(render_soul_markdown(load_soul(st.home)).strip())
    action = parts[0].lower()
    if action == "reset":
        preset = parts[1].lower() if len(parts) > 1 else "jarvis"
        if preset not in SOUL_PRESETS:
            return Result(f"unknown preset '{preset}'. Options: {', '.join(sorted(SOUL_PRESETS))}")
        soul = reset_soul(st.home, preset=preset)
        return Result(f"soul reset to {soul.preset} (v{soul.version})")
    if action == "preset" and len(parts) > 1:
        preset = parts[1].lower()
        if preset not in SOUL_PRESETS:
            return Result(f"unknown preset '{preset}'. Options: {', '.join(sorted(SOUL_PRESETS))}")
        soul = reset_soul(st.home, preset=preset)
        return Result(f"soul preset set to {soul.preset} (v{soul.version})")
    return Result("usage: /soul [show|preset <jarvis|friday|mentor|minimal>|reset [preset]]")


def _env(st: ReplState, arg: str) -> Result:
    from .env_probe import format_env_summary, probe_environment

    snap = probe_environment(st.workdir, force=bool(arg == "refresh"))
    return Result(format_env_summary(snap))


def _connectors(st: ReplState, arg: str) -> Result:
    from ..config import load_config
    from ..presets import probe_connectors

    rows = probe_connectors(load_config())
    lines = [
        f"- {r['name']:<16} {'installed' if r['installed'] else 'available':<9} env={'ready' if r['env_ready'] else 'missing'}  {r['description']}"
        for r in rows
    ]
    return Result("\n".join(lines))


COMMANDS: dict[str, tuple[str, str, Callable[[ReplState, str], Result]]] = {
    "help": ("", "list commands", lambda st, a: Result(help_text())),
    "model": ("[id|auto]", "show or set the model for the next turns", _model),
    "models": ("", "model catalog and measured results", _models),
    "tier": ("[weak|mid|strong|auto]", "show or force the harness tier", _tier),
    "session": ("[name]", "show or switch the conversation session", _session),
    "sessions": ("", "list sessions", _sessions),
    "new": ("[name]", "start a fresh session (old one is kept)", _new),
    "clear": ("", "start a fresh session", _clear),
    "soul": ("[show|preset <name>|reset]", "inspect or switch active persona/soul", _soul),
    "env": ("[refresh]", "show detected IDE/ADE, OS, shell, git, and runtimes", _env),
    "connectors": ("", "show external connector & MCP readiness", _connectors),
    "approve": ("[auto|prompt|plan]", "show or switch tool approval mode", _approve),
    "prompt": ("", "show the system prompt", _prompt),
    "status": ("", "model, tier, session, keys, workdir", _status),
    "trace": ("", "expand the last turn's tool trace", _trace),
    "exit": ("", "leave the REPL", _exit),
    "quit": ("", "leave the REPL", _exit),
    "version": ("", "show version", _version),
}


def help_text() -> str:
    return "\n".join(f"/{n} {u}".rstrip().ljust(30) + d for n, (u, d, _) in COMMANDS.items()) + "\n"


def handle(line: str, st: ReplState) -> Result | None:
    m = re.match(r"^/([A-Za-z]+)(?:\s+(.*))?$", line.strip())
    if not m:
        return None
    name, arg = m.group(1).lower(), (m.group(2) or "").strip()
    if name not in COMMANDS:
        return Result(f"unknown command /{name}. Type /help.")
    return COMMANDS[name][2](st, arg)
