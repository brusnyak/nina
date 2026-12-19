"""The loop: call the model, run its tool calls, append results, repeat. No routing, no org, no hidden modes."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Callable

from .context import compact
from .profile import Profile, planner_decision
from .keys import redact
from .llm import LLMError, ToolCall
from .registry import Registry
from .session import Session
from .types import Event, ToolCtx

MAX_RESULT_CHARS = 12000
MAX_NUDGES = 2
COMPACT_BUDGET = 20000  # chars of history sent per step; older tool results become stubs
NUDGE = ("You said what you would do next but made no tool call. "
         "Make the tool call now, or if the task is complete, give the final report.")
NUDGE_SEARCH = ("You have not called tool_search yet. If the task needs data or a tool that is not visible, "
                "call tool_search with keywords now; do not tell the user to call it. "
                "If you are sure the task is complete from visible tools, give the final answer.")

_INTENT = re.compile(r"\b(let me|let's|i'll|i will|i need to|i should|i'm going to|i am going to|now i|next,? i|going to)\b", re.I)
_REPORT = re.compile(r"\b(done|completed|passed|fixed|added|created|result|found|there (?:are|is))\b", re.I)

KINDS = {"answer": (6, 20_000), "research": (20, 120_000), "repo": (40, 200_000)}  # steps, tokens
PLAN_MIN_WORDS = 18
STALL_WARN, STALL_STOP = 3, 5
REPEAT_LIMIT = 2  # an identical call may run twice per turn (state can change); the third is refused
PLAN_ASK = ("Before acting, plan in at most 4 lines, no tools. Use exactly this format:\n"
            "KIND: answer | research | repo\nNEED: the evidence or change required\nDONE WHEN: the stop condition\n"
            "Only plan: do not answer, refuse or claim you lack a capability; the tools listed below are real and callable. "
            "If the data is specific to the user, project or accounts and not in files, NEED must say tool_search. "
            "answer = you can answer from what you know or the conversation. "
            "research = needs the web or several sources. repo = needs reading or changing files here.")
CHECKPOINT = ("[checkpoint] Half your step budget is used. In at most 3 lines: what is established so far, does your plan "
              "still fit the goal, and what is the single next step. If the plan is not working, change approach or stop and report.")
STALL = ("[stall] Your last {n} tool calls failed. Do not repeat them. Change approach, or stop and report what is blocked.")
WRAP = ("[stop] {why}. Reply now with no tool calls, at most 6 lines: what is established, what is missing, "
        "and what you would do next.")
WRAP_SYSTEM = "Report the task's current status in at most 6 lines. Use the evidence in the conversation; do not claim unverified success. No tools."
NO_PROGRESS = ("[no progress] You keep reading without touching new files or making an edit. "
               "Make the edit now, or state what is blocking you. Three more read-only steps without progress will stop this turn.")

REPEAT_RESULT = {"ok": False, "error": "repeat blocked: this exact call already ran twice this turn with no change in between. "
                 "Use a different tool or arguments, or report what you have.", "repeat": True}

BeforeTool = Callable[[str, dict[str, Any]], tuple[bool, str]]


def announces_unfinished_action(text: str) -> bool:
    """True when a reply with no tool call only says what it is about to do."""
    last = (text or "").strip().split("\n\n")[-1].strip()
    if not last or len(last) > 400 or _REPORT.search(last):
        return False
    return bool(_INTENT.search(last)) or last.endswith(":")


@dataclass
class Turn:
    text: str
    steps: int
    tokens: int
    stop: str  # final | max_steps | stalled | budget | error
    verified: bool | None  # None: nothing was edited
    edited: list[str] = field(default_factory=list)
    verification_reason: str = ""



_REPEAT = re.compile(r"(\S+(?:\s\S+){0,3}?)(?:\s+\1){7,}")


def trim_repeats(text: str) -> str:
    """Cut model degeneration ('new_pro new_pro new_pro ...'): keep one copy and mark the cut."""
    if not text or len(text) < 40:
        return text
    for m in _REPEAT.finditer(text):
        if sum(ch.isalpha() for ch in m.group(1)) >= 6:  # table rules ('| --- | --- |') and '0 0 0' are not degeneration
            return text[:m.end(1)] + " [repetition trimmed]"
    return text


def is_alternating(keys: list[str], cycles: int = 3) -> bool:
    """True when the last 2*cycles calls are two different calls taking turns."""
    n = 2 * cycles
    if len(keys) < n:
        return False
    tail = keys[-n:]
    return tail[0] != tail[1] and tail[0::2] == [tail[0]] * cycles and tail[1::2] == [tail[1]] * cycles


def parse_plan(text: str) -> tuple[str, str]:
    """Return (kind, plan text). Unparseable plans default to the widest budget, 'repo'."""
    m = re.search(r"KIND:\s*(answer|research|repo)", text or "", re.I)
    lines = [ln.strip() for ln in (text or "").splitlines() if re.match(r"\s*(KIND|NEED|DONE WHEN):", ln, re.I)]
    return (m.group(1).lower() if m else "repo"), "\n".join(lines)


def _workspace_state(root: Path) -> dict[str, str]:
    """Content state, excluding harness logs and generated/cache metadata."""
    state = {}
    for path in root.rglob("*"):
        rel = path.relative_to(root)
        if any(part.startswith(".") or part in {"__pycache__", "node_modules"} for part in rel.parts):
            continue
        if len(state) >= 5000:  # bound the cost on huge trees; change detection stays best-effort there
            break
        if path.is_file() and path.suffix not in {".jsonl", ".pyc"}:
            try:
                state[str(rel)] = hashlib.sha256(path.read_bytes()).hexdigest()
            except OSError:
                continue
    return state


def _key(c: ToolCall) -> str:
    return c.name + json.dumps(c.args, sort_keys=True, default=str)


def _cap(result: dict[str, Any]) -> str:
    s = json.dumps(result, ensure_ascii=False, default=str)
    if len(s) <= MAX_RESULT_CHARS:
        return s
    return s[:MAX_RESULT_CHARS] + f'... [truncated {len(s) - MAX_RESULT_CHARS} chars; ask for a narrower range]'


def _execute(call: ToolCall, registry: Registry, ctx: ToolCtx, before_tool: BeforeTool | None) -> dict[str, Any]:
    tool = registry.get(call.name)
    if call.args_error:
        return {"ok": False, "error": call.args_error}
    if tool is None:
        return {"ok": False, "error": f"unknown tool '{call.name}'. Use tool_search to find and load tools."}
    if before_tool is not None:
        allowed, reason = before_tool(call.name, call.args)
        if not allowed:
            return {"ok": False, "error": reason}
    try:
        out = tool.run(ctx, call.args)
        return out if isinstance(out, dict) else {"ok": True, "result": out}
    except Exception as err:  # tool failures are data for the model, never a crash
        return {"ok": False, "error": f"{type(err).__name__}: {err}"}


def _check_args(ctx: ToolCtx, edited: Any) -> dict[str, str]:
    """Run the checks in the project that holds the last edited file (nested repos), else in the working directory."""
    from .tools_core import project_root
    paths = [str(p) for p in (edited or [])]
    root = project_root(ctx.workdir, paths[-1]) if paths else "."
    return {"path": root} if root != "." else {}


LOGGED_EVENTS = frozenset({"final_verification", "auto_check", "repair_round", "turn_end"})


def _brief(value: Any) -> Any:
    """Event payloads for the observer log: redacted, bounded."""
    if isinstance(value, (bool, int, float)) or value is None:
        return value
    return redact(value if isinstance(value, str) else json.dumps(value, default=str))[:500]


def run_turn(prompt: str, *, llm: Any, registry: Registry, session: Session, ctx: ToolCtx, system: str,
             max_steps: int = 40, before_tool: BeforeTool | None = None, parallel_reads: bool = True,
             plan: bool = True, token_budget: int | None = None, profile: Profile | None = None,
             steer: Callable[[], list[str]] | None = None) -> Turn:
    prof = profile or Profile()
    history = session.messages()
    user = {"role": "user", "content": prompt}
    session.append(user)
    msgs: list[dict[str, Any]] = history + [user]
    tokens, nudges, dirty, verified, edited = 0, 0, False, None, []
    repairs = 0
    untrusted_tests: set[str] = set()
    last_text = ""
    searched, search_nudged = False, False
    search_mentioned = "tool_search" in prompt.lower() and registry.get("tool_search") is not None
    seen: dict[str, int] = {}
    fail_streak, checkpointed = 0, False
    recent: list[str] = []
    alt_warned = False
    touched_paths: set[str] = set()
    no_progress_steps, progress_warned = 0, False

    def emit(kind: str, **data: Any) -> None:
        ctx.emit(Event(kind, data))
        if kind in LOGGED_EVENTS:
            session.log_event(kind, **{k: _brief(v) for k, v in data.items() if k != "text"})

    def inject(text: str) -> None:
        m = {"role": "user", "content": text}
        msgs.append(m)
        session.append(m)

    def read_steering() -> None:
        if steer is not None:
            for line in steer():
                inject("[owner, mid-turn] " + line)
                emit("steer", text=line)

    def wrap_up(why: str, stop: str, step: int) -> Turn:
        nonlocal tokens, verified, dirty
        if dirty and registry.get("run_checks") is not None:
            check = ToolCall("final-verification", "run_checks", _check_args(ctx, edited))
            result = _execute(check, registry, ctx, before_tool)
            verified = None if untrusted_tests else bool(result.get("ok", True))
            dirty = not bool(result.get("ok", True))
            emit("final_verification", verified=verified, result=result,
                 reason="edited existing test without request" if untrusted_tests else "budget reserve")
        inject(WRAP.format(why=why))
        emit("turn_end", stop=stop, why=why)
        try:
            if tokens >= hard_tokens:
                raise LLMError("hard token ceiling reached")
            read_steering()
            reply = llm.chat([{"role": "system", "content": WRAP_SYSTEM}] + compact(msgs, 6000), None)
            tokens += max(1, int((reply.usage or {}).get("total_tokens") or (len(json.dumps(reply.raw, default=str)) + 3) // 4))
            msgs.append(reply.raw)
            session.append(reply.raw)
            text = trim_repeats(reply.text)
        except LLMError:
            text = ""
        if not text:  # a deterministic report beats a blank or stale one
            used = [m.get("tool_calls") for m in msgs if m.get("role") == "assistant" and m.get("tool_calls")]
            names = sorted({c["function"]["name"] for calls in used for c in calls})
            text = f"Stopped: {why}. No conclusion was reached. Tools tried: {', '.join(names) or 'none'}."
        return Turn(text, step, tokens, stop, verified, edited, "edited existing test without request" if untrusted_tests else "")

    kind, plan_text = "repo", ""
    should_plan, decision = planner_decision(prompt, prof)
    if plan:
        emit("planner_decision", planned=should_plan, reason=decision, tier=prof.tier)
    if plan and should_plan:
        try:
            read_steering()
            pr = llm.chat([{"role": "system", "content": f"{PLAN_ASK}\nTools: {', '.join(d['function']['name'] for d in registry.declarations(ctx.loaded))}"}] + compact(msgs, prof.compact_budget), None)
            tokens += max(1, int((pr.usage or {}).get("total_tokens") or (len(json.dumps(pr.raw, default=str)) + 3) // 4))
            kind, plan_text = parse_plan(pr.text)
            if plan_text:
                emit("plan", plan_kind=kind, text=plan_text)
        except LLMError:
            pass  # planning is an aid; the turn still runs
    budget_steps, budget_tokens = KINDS[kind]
    steps_cap = min(max_steps, max(3, int(budget_steps * prof.step_scale)))
    tok_cap = token_budget if token_budget is not None else int(budget_tokens * prof.token_scale)
    pinned = f"{system}\n[plan]\n{plan_text}" if plan_text else system
    checkpoint_at = min(max(1, steps_cap - 1), max(3, int(steps_cap * prof.checkpoint_frac)))

    base_steps, base_tokens = steps_cap, tok_cap
    hard_steps, hard_tokens = steps_cap * 2, tok_cap * 2
    extensions, progress_credit = 0, False
    previous_failures = None
    reserved_check = False
    existing_tests = {p.resolve() for p in ctx.workdir.rglob("*") if p.is_file() and
                      (p.name.startswith("test_") and p.suffix == ".py" or
                       p.name.endswith("_test.py") or "tests" in p.relative_to(ctx.workdir).parts)}
    def extend() -> bool:
        nonlocal steps_cap, tok_cap, extensions, progress_credit
        if not progress_credit or extensions >= 2 or base_steps < 2:
            return False
        extensions += 1
        progress_credit = False
        steps_cap = min(hard_steps, steps_cap + max(1, base_steps // 2))
        tok_cap = min(hard_tokens, tok_cap + max(1, base_tokens // 2))
        emit("budget_extension", steps=steps_cap, tokens=tok_cap, extension=extensions)
        return True

    step = 0
    while step < steps_cap:
        step += 1
        sys_msg = {"role": "system", "content": f"{pinned}\n[budget] steps_left={steps_cap - step + 1}"}
        force = None
        if step == 1 and not searched and registry.get("tool_search") is not None and (
                search_mentioned or re.search(r"tool_search", plan_text, re.I)):
            force = {"type": "function", "function": {"name": "tool_search"}}  # a weak model may ignore the instruction
        try:
            try:
                read_steering()
                reply = llm.chat([sys_msg] + compact(msgs, prof.compact_budget), registry.declarations(ctx.loaded),
                                 on_text=lambda t: emit("text_delta", text=t), **({"tool_choice": force} if force else {}))
            except LLMError:
                if force is None:
                    raise
                read_steering()
                reply = llm.chat([sys_msg] + compact(msgs, prof.compact_budget), registry.declarations(ctx.loaded),
                                 on_text=lambda t: emit("text_delta", text=t))  # provider rejected tool_choice
        except LLMError as err:
            emit("turn_end", stop="error", error=redact(str(err))[:300])
            return Turn(f"Model call failed: {err}", step, tokens, "error", verified, edited, "edited existing test without request" if untrusted_tests else "")
        tokens += max(1, int((reply.usage or {}).get("total_tokens") or (len(json.dumps(reply.raw, default=str)) + 3) // 4))
        if reply.reasoning:
            emit("reasoning", text=reply.reasoning)
        clean = trim_repeats(reply.text)
        if clean != reply.text:
            reply.text = clean
            reply.raw = {**reply.raw, "content": clean}
        msgs.append(reply.raw)
        session.append(reply.raw)
        last_text = reply.text or last_text

        if not reply.tool_calls and tokens > tok_cap and reply.text and announces_unfinished_action(reply.text):
            return wrap_up(f"token budget of {tok_cap} reached ({tokens} used)", "budget", step)
        if not reply.tool_calls:
            no_progress_steps = 0
            if search_mentioned and not searched and not search_nudged:
                search_nudged = True
                inject(NUDGE_SEARCH)
                continue
            if nudges < MAX_NUDGES and announces_unfinished_action(reply.text):
                nudges += 1
                inject(NUDGE)
                continue
            if dirty and edited and repairs < 2 and registry.get("run_checks") is not None:
                # Edits exist and the checks have not passed: run them ourselves, and send failures back to the model.
                result = _execute(ToolCall(f"auto-check-{repairs}", "run_checks", _check_args(ctx, edited)), registry, ctx, before_tool)
                emit("auto_check", ok=bool(result.get("ok", True)), detail=result.get("error") or result.get("output") or "")
                if result.get("ok", True):
                    dirty = False
                    verified = None if untrusted_tests else True
                else:
                    repairs += 1
                    emit("repair_round", round=repairs, result=result)
                    inject("[checks failed after your edits] " + json.dumps(result, default=str)[-1500:] +
                           "\nFix the code (not the tests) and finish when the checks pass.")
                    continue
            emit("turn_end", stop="final")
            return Turn(reply.text, step, tokens, "final", verified, edited, "edited existing test without request" if untrusted_tests else "")

        if tokens > tok_cap and not (tokens < hard_tokens and extend()):
            if not reserved_check and all(c.name == "run_checks" for c in reply.tool_calls):
                reserved_check = True
            else:
                return wrap_up(f"token budget of {tok_cap} reached ({tokens} used)", "budget", step)
        calls = reply.tool_calls
        if any(c.name == "tool_search" for c in calls):
            searched = True
        for c in calls:
            emit("tool_start", id=c.id, name=c.name, args=c.args)
        read_batch = parallel_reads and len(calls) > 1 and all(
            registry.get(c.name) is not None and registry.get(c.name).risk == "read" for c in calls)
        results: list[dict[str, Any]] = []
        if read_batch:  # reads cannot change state, so the repeat check can run up front
            blocked = {}
            for c in calls:
                k = _key(c)
                if seen.get(k, 0) >= prof.repeat_limit:
                    blocked[c.id] = dict(REPEAT_RESULT)
                seen[k] = seen.get(k, 0) + 1
            runnable = [c for c in calls if c.id not in blocked]
            with ThreadPoolExecutor(max_workers=min(8, len(runnable) or 1)) as ex:
                done = dict(zip([c.id for c in runnable], ex.map(lambda c: _execute(c, registry, ctx, before_tool), runnable)))
            results = [blocked.get(c.id) or done[c.id] for c in calls]
        else:  # sequential: check just before each call so an earlier write in the batch clears the memory
            for c in calls:
                k = _key(c)
                if seen.get(k, 0) >= prof.repeat_limit:
                    res = dict(REPEAT_RESULT)
                else:
                    path = ctx.workdir / str(c.args.get("path", ""))
                    before = path.read_bytes() if path.is_file() and c.name in {"fs_write", "fs_patch"} else None
                    state_before = _workspace_state(ctx.workdir) if c.name == "run_command" else None
                    res = _execute(c, registry, ctx, before_tool)
                    if state_before is not None:
                        state_after = _workspace_state(ctx.workdir)
                        if state_before == state_after:
                            progress_credit = False
                        if state_before != state_after:
                            progress_credit = True
                            dirty, verified = True, False
                            for test in existing_tests:
                                rel = str(test.relative_to(ctx.workdir.resolve()))
                                if state_before.get(rel) != state_after.get(rel) and test.name not in prompt.split():
                                    untrusted_tests.add(rel)
                    if c.name in {"fs_write", "fs_patch"} and path.is_file() and before is not None:
                        res = {**res, "changed": before != path.read_bytes()}
                    if c.name == "fs_patch" and "old" in c.args and c.args.get("old") == c.args.get("new"):
                        res = {**res, "changed": False}
                seen[k] = seen.get(k, 0) + 1
                t = registry.get(c.name)
                if t is not None and t.risk == "write" and res.get("ok", True) and res.get("changed", True):
                    seen.clear()
                    recent.clear()
                    alt_warned = False
                results.append(res)
        new_paths: set[str] = set()
        wrote = False
        for c, res in zip(calls, results):
            tool = registry.get(c.name)
            ok = bool(res.get("ok", True))
            if not res.get("repeat"):  # a guard refusal is not a tool failure; other guards bound the repetition
                fail_streak = 0 if ok else fail_streak + 1
            if tool is not None and tool.risk == "write" and ok and res.get("changed", True):
                wrote = True
                dirty, verified = True, False
                path = str(c.args.get("path", c.name))
                resolved = (ctx.workdir / path).resolve()
                if resolved in existing_tests and not any(
                        token.strip("`'\".,:;") in {path, str(resolved), resolved.name}
                        for token in prompt.split()):
                    untrusted_tests.add(path)
                if path not in edited:
                    edited.append(path)
            if ok:
                paths = []
                if c.name == "fs_read":
                    paths.append(c.args.get("path"))
                elif c.name == "fs_glob":
                    paths.extend(res.get("files") or [])
                elif c.name == "fs_grep":
                    paths.extend(m.get("file") for m in res.get("matches", []) if isinstance(m, dict))
                for path in paths:
                    if isinstance(path, str) and path:
                        new_paths.add(str((ctx.workdir / Path(path)).resolve()))
            if c.name == "run_checks" and edited:
                dirty = not ok
                verified = None if untrusted_tests else ok and not dirty
                if untrusted_tests:
                    emit("verification", verified=None, reason="edited existing test without request", paths=sorted(untrusted_tests))
            if c.name in {"run_checks", "run_command"}:
                match = re.search(r"(\d+) failed", json.dumps(res))
                if match:
                    failures = int(match.group(1))
                    if previous_failures is not None and failures < previous_failures:
                        progress_credit = True
                    previous_failures = failures
            emit("tool_end", id=c.id, name=c.name, ok=ok, result=res)
            tmsg = {"role": "tool", "tool_call_id": c.id, "content": _cap(res)}
            msgs.append(tmsg)
            session.append(tmsg)

        # Count model steps, not calls: parallel reads are one opportunity to act.
        read_only = all(c.name in {"fs_read", "fs_grep", "fs_glob"} or c.name.startswith("web_") for c in calls)
        if wrote:
            progress_credit = True
        noop_write = any(c.name in {"fs_write", "fs_patch"} for c in calls) and not wrote
        if noop_write:
            progress_credit = False
        if wrote or new_paths - touched_paths or (not read_only and not noop_write):
            no_progress_steps = 0
        else:
            no_progress_steps += 1
        touched_paths.update(new_paths)
        if no_progress_steps >= prof.no_progress_limit + 3:
            return wrap_up("read-only steps continued without new files or an edit", "stalled", step)
        if no_progress_steps >= prof.no_progress_limit and not progress_warned:
            progress_warned = True  # one warning per turn, even if later progress resets the streak
            inject(NO_PROGRESS)

        recent.extend(_key(c) + json.dumps(res, sort_keys=True, default=str) for c, res in zip(calls, results))
        if is_alternating(recent):  # A,B,A,B,A,B: the ping-pong a repeat counter never sees
            if alt_warned:
                return wrap_up("alternating between the same two calls without progress", "stalled", step)
            alt_warned = True
            inject("[stall] You are alternating between the same two calls and getting nowhere. Stop; change approach or report.")
        if fail_streak >= prof.stall_stop:
            return wrap_up(f"{fail_streak} tool calls in a row failed", "stalled", step)
        if fail_streak == prof.stall_warn:
            inject(STALL.format(n=fail_streak))
        if tokens > tok_cap and not (tokens < hard_tokens and extend()):
            return wrap_up(f"token budget of {tok_cap} reached ({tokens} used)", "budget", step)
        if step >= steps_cap:
            extend()
        if not checkpointed and step >= checkpoint_at and step < steps_cap:
            checkpointed = True
            emit("checkpoint", step=step)
            inject(CHECKPOINT)

    t = wrap_up(f"the {steps_cap}-step budget is used", "max_steps", steps_cap)
    return t
