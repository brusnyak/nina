"""python3 -m nina.core -p "task"  |  python3 -m nina.core   (inline REPL, native scrollback)."""
from __future__ import annotations

import argparse
import os
import re
import sys
import time
from pathlib import Path

try:  # line editing and an fd-based input(), so a paste leaves the rest waiting on the tty
    import readline  # noqa: F401
except ImportError:
    pass
from ..config import core_home, core_runtime_settings
from ..theme import get_theme
from . import models
from .llm import LLMError, llm_from_env
from .loop import run_turn
from .profile import profile_for
from .prompt import build_system
from .registry import Registry
from .render import format_trace, make_sink
from .safety import default_before_tool
from .session import Session
from .api import api_tool
from .delegate import delegate_tool
from .scaffold import scaffold_tool
from .escalate import RESCUE_STOPS, escalate_tool, rescue
from .tools_core import core_tools, self_status_tool, tool_search_tool
from .keys import KEY_NAME, load_key_file
from .mdrender import render_md
from .commands import ReplState, handle as handle_command, help_text  # noqa: F401
from .types import ToolCtx


PASTE_MIN_LINES, PASTE_MIN_CHARS = 4, 600


def read_message(prompt_label: str) -> str:
    """One user message. A paste arrives as many lines at once; input() would turn each into its own turn.

    After the first line, drain whatever is already waiting on stdin and join it into the same message. A long
    paste is then collapsed on screen to one '[pasted text · N lines]' line, as Claude Code does."""
    first = input(prompt_label)
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return first
    import select
    import unicodedata
    fd = sys.stdin.fileno()
    raw = b""
    while select.select([fd], [], [], 0.05)[0]:
        chunk = os.read(fd, 65536)
        if not chunk:
            break
        raw += chunk  # decode once, after all chunks: a read can split a character or a line
    text = raw.decode("utf-8", errors="replace").replace("\x1b[200~", "").replace("\x1b[201~", "").replace("\r", "\n")
    rest = text.split("\n")
    if text.endswith("\n"):
        rest = rest[:-1]
    lines = [first] + (rest if raw else [])
    msg = "\n".join(lines).strip("\n")
    if len(lines) >= PASTE_MIN_LINES or len(msg) >= PASTE_MIN_CHARS:
        cols = os.get_terminal_size().columns or 80

        def width(t: str) -> int:
            return sum(0 if unicodedata.combining(ch) else 2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in t.expandtabs(8))

        label_len = width(re.sub(r"\x1b\[[0-9;]*m", "", prompt_label).split("\n")[-1])
        rows = sum(max(1, -(-(width(ln) + (label_len if i == 0 else 0)) // cols)) for i, ln in enumerate(lines))
        sys.stdout.write(f"\033[{rows}A\r\033[J")  # erase the echoed paste
        sys.stdout.write(f"\033[1m❯\033[0m \033[2m[pasted text · {len(lines)} lines · {len(msg)} chars]\033[0m\n")
        sys.stdout.flush()
    return msg


KEY_ENV = KEY_NAME
SELF_INFO: dict = {}  # filled per turn; read by the self_status tool (key NAMES only, never values)


def build(workdir: Path, home: Path, as_json: bool):
    reg = Registry()
    reg.load_mcp(home)
    for t in core_tools():
        reg.register(t)
    reg.register(tool_search_tool(reg))
    reg.register(escalate_tool())
    reg.register(api_tool())
    reg.register(scaffold_tool())
    reg.register(delegate_tool())
    reg.register(self_status_tool(lambda: dict(SELF_INFO)))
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
    ap = argparse.ArgumentParser(prog="nina")
    ap.add_argument("-p", "--prompt")
    ap.add_argument("--workdir", default=".")
    ap.add_argument("--home", default=None, help="Nina home (default: NINA_HOME or ~/.nina)")
    ap.add_argument("--model", help="model id, or 'auto' to route by task class from measured results")
    ap.add_argument("--session", default="main")
    ap.add_argument("--max-steps", type=int, default=40)
    ap.add_argument("--json", action="store_true", help="JSONL events on stdout (machine interface)")
    ap.add_argument("--proposals", action="store_true")
    ap.add_argument("--approve", type=int)
    ap.add_argument("--reject", type=int)
    ap.add_argument("--reason", default="")
    ap.add_argument("--yes-outbound", action="store_true")
    ap.add_argument("--goals", action="store_true", help="list durable goals")
    ap.add_argument("--goal-add", metavar="TITLE", help="add a durable goal (needs --acceptance and --provenance)")
    ap.add_argument("--acceptance", default="", help="how a goal is proven done; 'cmd: <command>' is verified by the supervisor")
    ap.add_argument("--provenance", default="", help="who or what authorised the goal")
    ap.add_argument("--idle-once", action="store_true", help="work one leased goal under the daily token budget, then exit")
    ap.add_argument("--daily-tokens", type=int, default=300_000, help="idle-mode token budget per day")
    ap.add_argument("--list-models", action="store_true", help="print the model catalog and measured stats")
    a = ap.parse_args(argv)
    workdir, home = Path(a.workdir).resolve(), core_home(a.home)
    if a.list_models:
        print(models.describe(home))
        return 0
    warn = load_key_file(home)
    if warn:
        print(f"warning: {warn}", file=sys.stderr)
    settings = core_runtime_settings(home)
    reg, ctx = build(workdir, home, a.json)
    system, hook = build_system(workdir), default_before_tool(workdir, task=lambda: cur_task[0])
    st = ReplState(home=home, workdir=workdir, model=a.model, session=a.session, tier=os.environ.get("NINA_TIER") or None,
                   system=system, trace=lambda: getattr(ctx.emit, "trace", []), info=lambda: SELF_INFO or {"key_names": sorted(k for k in os.environ if KEY_ENV.match(k)), "keys": sum(1 for k in os.environ if KEY_ENV.match(k))},
                   default_model=os.environ.get("NINA_MODEL") or settings["model"] or models.DEFAULT_MODEL)

    pinned: dict[str, str] = {}
    cur_task = [""]
    steer_in: list = []  # holds the StdinSteer when running on a real terminal

    def one(prompt: str) -> int:
        cur_task[0] = prompt
        # Pin the model per session: auto-routing must not switch models between turns of one conversation.
        explicit = (st.model or "").strip()
        if explicit.lower() == "auto":
            model = resolve_model("auto", prompt, home, config_model=settings["model"])
            st.model = model  # re-routed once; stay on it for the rest of the session
        else:
            model = explicit or pinned.get(st.session) or resolve_model(None, prompt, home, config_model=settings["model"])
        pinned[st.session] = model
        session = Session(home / "sessions" / f"{st.session}.jsonl")
        try:
            llm = llm_from_env(model, key_env=settings["key_env"], base_url=settings["base_url"],
                              alt_envs=settings["alt_envs"])
        except LLMError as e:
            print(f"error: {e}")
            return 2
        t0 = time.perf_counter()
        session.repair_interrupted()  # a previous Ctrl+C or crash must not leave dangling tool calls
        prof = profile_for(model, home, override=st.tier)
        SELF_INFO.update(model=model, tier=prof.tier, keys=len(getattr(llm, "_pool", None).keys) if getattr(llm, "_pool", None) else 0,
                         key_names=sorted(k for k in os.environ if KEY_ENV.match(k)),
                         workdir=str(workdir), provider=settings.get("provider"),
                         capabilities="read/edit files inside the working directory (fs_patch, fs_write), run allowed commands and tests, search the web; no deleting; you may edit your own source when it is the working directory")
        if steer_in:
            steer_in[0].set_active(True)
        try:
            t = run_turn(prompt, llm=llm, registry=reg, session=session, ctx=ctx, system=system,
                         max_steps=a.max_steps, before_tool=hook, profile=prof,
                         steer=steer_in[0].drain if steer_in else None)
        except KeyboardInterrupt:
            n = session.repair_interrupted()
            print("\n\033[2m  · interrupted (Ctrl+C). Session kept; send a new message to steer.\033[0m", file=sys.stderr)
            return 130
        finally:
            if steer_in:
                steer_in[0].set_active(False)
                for late in steer_in[0].drain():  # typed after her last model call: never drop silently
                    print(f"\033[2m  · not delivered (turn had ended): {late!r}. Send it again.\033[0m", file=sys.stderr)
        if t.stop in RESCUE_STOPS:
            t = rescue(t, prompt, ctx, lambda text: run_turn(text, llm=llm, registry=reg, session=session, ctx=ctx, system=system,
                                                            max_steps=a.max_steps, before_tool=hook, profile=prof, token_budget=80_000))
        secs = time.perf_counter() - t0
        if not a.json:
            if sys.stdout.isatty():
                print(f"\n\033[1m❍ Nina\033[0m")
            print(render_md(t.text, color=sys.stdout.isatty() and not os.environ.get("NO_COLOR")))
            v = "verified" if t.verified else ("unverified" if t.verified is False else "no edits")
            print(f"\n◇ {model} · {t.steps} steps · {t.tokens} tok · {v}", file=sys.stderr)
        if t.stop != "error":
            ok = t.stop == "final" and t.verified is not False
            try:
                models.record(home, model, models.classify_task(prompt), ok=ok, tokens=t.tokens, secs=secs, judged=t.verified is not None)
            except (OSError, ValueError, TypeError):
                pass  # a stats write must never break the answer
        return 0 if t.stop == "final" else 1

    if a.goals or a.goal_add or a.idle_once or a.proposals or a.approve is not None or a.reject is not None:
        from .goals import GoalStore
        from .idle import make_verifier, run_once
        store = GoalStore(home / "goals.db")
        if a.proposals:
            for proposal in store.proposals():
                print(f"{proposal['id']}  {proposal['title']}  {proposal['acceptance']}  {proposal['provenance']}  needs_owner={proposal['needs_owner']}")
            return 0
        if a.approve is not None or a.reject is not None:
            try:
                if a.approve is not None:
                    store.approve(a.approve, yes_outbound=a.yes_outbound)
                else:
                    store.reject(a.reject, a.reason)
            except ValueError as exc:
                print(f"error: {exc}")
                return 2
            print("proposal decided")
            return 0
        if a.goal_add:
            try:
                gid = store.add(title=a.goal_add, acceptance=a.acceptance, provenance=a.provenance)
            except ValueError as e:
                print(f"error: {e}")
                return 2
            print(f"goal {gid} added")
            return 0
        if a.goals:
            with store._conn() as c:
                rows = c.execute("SELECT id, status, priority, attempts, title, blocker FROM goals ORDER BY id").fetchall()
            for r in rows:
                print(f"{r[0]:>3}  {r[1]:<7} p{r[2]} tries={r[3]}  {r[4]}" + (f"  [{r[5]}]" if r[5] else ""))
            if not rows:
                print("no goals")
            return 0

        def goal_turn(g: dict) -> tuple[str, int]:
            prompt = (f"Work on this goal. Title: {g['title']}\nAcceptance (checked by a supervisor, not by you): {g['acceptance']}\n"
                      f"Next action hint: {g.get('next_action') or 'none'}\nDo the work with your tools, then report in 3 lines.")
            model = resolve_model(st.model, prompt, home, config_model=settings["model"])
            llm = llm_from_env(model, key_env=settings["key_env"], base_url=settings["base_url"], alt_envs=settings["alt_envs"])
            sess = Session(home / "sessions" / f"goal-{g['id']}.jsonl")
            t = run_turn(prompt, llm=llm, registry=reg, session=sess, ctx=ctx, system=system, max_steps=a.max_steps,
                         before_tool=hook, token_budget=60_000, profile=profile_for(model, home, override=st.tier))
            return t.text, t.tokens

        from .intake import run_intake
        run_intake(store, workdir)
        rep = run_once(store, time.time(), a.daily_tokens, time.strftime("%Y-%m-%d"), goal_turn, make_verifier(workdir))
        print(("idle: " + str(rep.get("why"))) if not rep.get("ran") else f"ran goal {rep.get('goal_id')}: {rep}")
        return 0

    if a.prompt:
        return one(a.prompt)
    terminal = not a.json and sys.stdin.isatty() and sys.stdout.isatty()
    prompt_label = ""
    if terminal:
        from .steer import StdinSteer
        sw = StdinSteer(sys.stdin)
        sw.start()
        steer_in.append(sw)
        theme = get_theme(settings["theme"])
        print(f"\n{theme.ansi_accent}❍ Nina{theme.ansi_reset} · {workdir.name or workdir}")
        print(f"{theme.ansi_muted}{settings['provider']} · {st.model or st.default_model} · session {st.session} · /help · /model · /session · /exit{theme.ansi_reset}")
        print(f"{theme.ansi_border}{'─' * 40}{theme.ansi_reset}")
        prompt_label = f"\n{theme.ansi_accent}❯ {theme.ansi_reset}"
    while True:
        try:
            line = read_message(prompt_label).strip()
        except EOFError:
            return 0
        except KeyboardInterrupt:
            print("\n(Ctrl+C at the prompt. /exit or Ctrl+D to leave)")
            continue
        res = handle_command(line, st)
        if res is not None:
            if res.exit:
                return 0
            if res.out:
                print(res.out)
            continue
        if line:
            getattr(ctx.emit, "trace", []).clear()
            one(line)
            if terminal:
                print(f"{theme.ansi_border}{'─' * 40}{theme.ansi_reset}")


if __name__ == "__main__":
    sys.exit(main())
