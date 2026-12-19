"""The loop: call the model, enforce weak-model scaffolding, run tools, verify edits, repeat."""
from __future__ import annotations

import hashlib, json, re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable
from .compaction import apply_compaction, build_summary_prompt
from .context import compact
from .keys import redact
from .models import ctx_for as _ctx_for
from .llm import LLMError, ToolCall
from .profile import Profile, planner_decision
from .registry import Registry
from .session import Session
from .types import Event, ToolCtx

MAX_RESULT_CHARS, MAX_NUDGES = 12000, 2
KINDS = {"answer": (6, 20_000), "research": (20, 120_000), "repo": (40, 200_000)}
NUDGE = "You said what you would do next but made no tool call. Make the tool call now, or give the final report."
NUDGE_SEARCH = "You have not called tool_search yet. Call tool_search with keywords now if needed, else give the final answer."
PLAN_ASK = "Before acting, plan in at most 4 lines, no tools. Use exactly:\nKIND: answer | research | repo\nNEED: the evidence or change required\nDONE WHEN: the stop condition\nOnly plan; if non-file data is needed, NEED must say tool_search."
CHECKPOINT = "[checkpoint] Half your step budget is used. In <=3 lines: what is established, does the plan fit, and what is the single next step?"
STALL = "[stall] Your last {n} tool calls failed. Do not repeat them. Change approach, or stop and report what is blocked."
WRAP = "[stop] {why}. Reply now with no tool calls, at most 6 lines: what is established, what is missing, and what you would do next."
WRAP_SYSTEM = "Report the task's current status in at most 6 lines from conversation evidence; do not claim unverified success. No tools."
NO_PROGRESS = "[no progress] You keep reading without touching new files or making an edit. Make the edit now, or state what is blocking you."
REPEAT_RESULT = {"ok": False, "error": "repeat blocked: exact call already ran twice this turn with no change. Use a different tool/args or report.", "repeat": True}
LOGGED_EVENTS = frozenset({"final_verification", "auto_check", "repair_round", "turn_end", "compaction"})
_INTENT = re.compile(r"\b(let me|let's|i'll|i will|i need to|i should|i'm going to|i am going to|now i|next,? i|going to)\b", re.I)
_REPORT = re.compile(r"\b(done|completed|passed|fixed|added|created|result|found|there (?:are|is))\b", re.I)
_REPEAT = re.compile(r"(\S+(?:\s\S+){0,3}?)(?:\s+\1){7,}")
BeforeTool = Callable[[str, dict[str, Any]], tuple[bool, str]]


@dataclass
class Turn:
    text: str; steps: int; tokens: int; stop: str; verified: bool | None
    edited: list[str] = field(default_factory=list); verification_reason: str = ""

def announces_unfinished_action(text: str) -> bool:
    last = (text or "").strip().split("\n\n")[-1].strip()
    return bool(last and len(last) <= 400 and not _REPORT.search(last) and (_INTENT.search(last) or last.endswith(":")))

def trim_repeats(text: str) -> str:
    if text and len(text) >= 40:
        for m in _REPEAT.finditer(text):
            if sum(ch.isalpha() for ch in m.group(1)) >= 6: return text[:m.end(1)] + " [repetition trimmed]"
    return text

def is_alternating(keys: list[str], cycles: int = 3) -> bool:
    n = 2 * cycles
    return len(keys) >= n and (t := keys[-n:])[0] != t[1] and t[0::2] == [t[0]] * cycles and t[1::2] == [t[1]] * cycles

def parse_plan(text: str) -> tuple[str, str]:
    m = re.search(r"KIND:\s*(answer|research|repo)", text or "", re.I)
    return (m.group(1).lower() if m else "repo"), "\n".join(ln.strip() for ln in (text or "").splitlines() if re.match(r"\s*(KIND|NEED|DONE WHEN):", ln, re.I))

def _workspace_state(root: Path) -> dict[str, str]:
    state: dict[str, str] = {}
    for p in root.rglob("*"):
        rel = p.relative_to(root)
        if any(part.startswith(".") or part in {"__pycache__", "node_modules"} for part in rel.parts): continue
        if len(state) >= 5000: break
        if p.is_file() and p.suffix not in {".jsonl", ".pyc"}:
            try: state[str(rel)] = hashlib.sha256(p.read_bytes()).hexdigest()
            except OSError: continue
    return state

def _ws_digest(root: Path) -> str:
    h = hashlib.sha256()
    for rel, digest in sorted(_workspace_state(root).items()): h.update(f"{rel}:{digest}\n".encode("utf-8", "ignore"))
    return h.hexdigest()[:16]

_key = lambda c: c.name + json.dumps(c.args, sort_keys=True, default=str)
_cap = lambda res: s if len(s := json.dumps(res, ensure_ascii=False, default=str)) <= MAX_RESULT_CHARS else s[:MAX_RESULT_CHARS] + f"... [truncated {len(s) - MAX_RESULT_CHARS} chars; ask for a narrower range]"
_brief = lambda v: v if isinstance(v, (bool, int, float)) or v is None else redact(v if isinstance(v, str) else json.dumps(v, default=str))[:500]
_tok = lambda r: max(1, int((r.usage or {}).get("total_tokens") or (len(json.dumps(r.raw, default=str)) + 3) // 4))

def _execute(call: ToolCall, registry: Registry, ctx: ToolCtx, before_tool: BeforeTool | None) -> dict[str, Any]:
    if call.args_error: return {"ok": False, "error": call.args_error}
    if (tool := registry.get(call.name)) is None: return {"ok": False, "error": f"unknown tool '{call.name}'. Use tool_search to find and load tools."}
    if before_tool is not None and not (res := before_tool(call.name, call.args))[0]: return {"ok": False, "error": res[1]}
    try: out = tool.run(ctx, call.args); return out if isinstance(out, dict) else {"ok": True, "result": out}
    except Exception as err: return {"ok": False, "error": f"{type(err).__name__}: {err}"}

def _check_args(ctx: ToolCtx, edited: Any) -> dict[str, str]:
    from .tools_core import project_root
    paths = [str(p) for p in (edited or [])]
    return {"path": root} if paths and (root := project_root(ctx.workdir, paths[-1])) != "." else {}

def run_turn(prompt: str, *, llm: Any, registry: Registry, session: Session, ctx: ToolCtx, system: str,
             max_steps: int = 40, before_tool: BeforeTool | None = None, parallel_reads: bool = True,
             plan: bool = True, token_budget: int | None = None, profile: Profile | None = None,
             steer: Callable[[], list[str]] | None = None, cancel_event: Any = None,
             context_window: int | None = None) -> Turn:
    prof, user = profile or Profile(), {"role": "user", "content": prompt}
    msgs: list[dict[str, Any]] = session.messages() + [user]
    session.append(user)
    tokens = nudges = repairs = fail_streak = no_progress_steps = step = 0
    dirty = searched = search_nudged = checkpointed = alt_warned = progress_warned = reserved_check = False
    verified: bool | None = None
    verified_digest: str | None = None
    edited, recent, seen, untrusted_tests, touched_paths = [], [], {}, set(), set()
    search_mentioned = "tool_search" in prompt.lower() and registry.get("tool_search") is not None
    prev_failures: int | None = None
    compact_attempts = 0
    win = context_window or _ctx_for(getattr(llm, "model", "") or "")
    check_cancel = lambda: (_ for _ in ()).throw(KeyboardInterrupt("cancelled")) if (cancel_event is not None and cancel_event.is_set()) else None
    def emit(kind: str, **data: Any) -> None:
        ctx.emit(Event(kind, data))
        if kind in LOGGED_EVENTS: session.log_event(kind, **{k: _brief(v) for k, v in data.items() if k != "text"})
    def account_usage(reply: Any, phase: str) -> None:
        nonlocal tokens
        usage = reply.usage or {}
        consumed = _tok(reply)
        tokens += consumed
        counts = {
            key: usage[key] for key in ("prompt_tokens", "completion_tokens")
            if isinstance(usage.get(key), int)
        }
        session.log_event(
            "model_usage", phase=phase, model=getattr(llm, "model", ""),
            total_tokens=consumed, estimated=not bool(usage.get("total_tokens")), **counts,
        )
    def inject(text: str) -> None:
        m = {"role": "user", "content": text}; msgs.append(m); session.append(m)
    def read_steer() -> None:
        if steer is not None:
            for line in steer(): inject("[owner, mid-turn] " + line); emit("steer", text=line)
    def _est_tokens() -> int:
        return (len(system) + sum(len(str(m.get("content") or "")) for m in msgs)) // 4
    def maybe_compact() -> bool:
        """Summarise history into a pinned summary at 85% of the window. Returns True on thrash-stop."""
        nonlocal msgs, tokens, compact_attempts
        if compact_attempts >= 3 and _est_tokens() > 0.85 * win: return True
        if len(msgs) <= 12 or _est_tokens() <= 0.85 * win: return False
        compact_attempts += 1
        head = msgs[:-8]
        try:
            reply = llm.chat([{"role": "system", "content": build_summary_prompt(head)}] + compact(head, 6000), None)
            account_usage(reply, "compaction")
            summary = (reply.text or "").strip()
        except LLMError:
            summary = ""
        if not summary:
            emit("compaction", ok=False, attempt=compact_attempts)
            return compact_attempts >= 3 and _est_tokens() > 0.85 * win
        msgs = apply_compaction(msgs, summary, keep_tail=8)
        try: session.replace(msgs)
        except OSError: pass
        emit("compaction", ok=True, attempt=compact_attempts, est_tokens=_est_tokens(), window=win)
        return False
    def wrap_up(why: str, stop: str, cur_step: int) -> Turn:
        nonlocal tokens, verified, verified_digest, dirty
        check_cancel()
        if dirty and registry.get("run_checks") is not None:
            res = _execute(ToolCall("final-verification", "run_checks", _check_args(ctx, edited)), registry, ctx, before_tool)
            ok = bool(res.get("ok", True))
            verified = None if untrusted_tests else ok
            verified_digest = _ws_digest(ctx.workdir) if (verified is True) else None
            dirty = not ok
            emit("final_verification", verified=verified, digest=verified_digest, result=res, reason="edited existing test without request" if untrusted_tests else "budget reserve")
        inject(WRAP.format(why=why)); emit("turn_end", stop=stop, why=why)
        try:
            if tokens >= hard_tokens: raise LLMError("hard token ceiling reached")
            read_steer()
            reply = llm.chat([{"role": "system", "content": WRAP_SYSTEM}] + compact(msgs, 6000), None)
            account_usage(reply, "wrap_up"); msgs.append(reply.raw); session.append(reply.raw); text = trim_repeats(reply.text)
        except LLMError: text = ""
        if not text:
            used = [m.get("tool_calls") for m in msgs if m.get("role") == "assistant" and m.get("tool_calls")]
            text = f"Stopped: {why}. No conclusion was reached. Tools tried: {', '.join(sorted({c['function']['name'] for cs in used for c in cs})) or 'none'}."
        return Turn(text, cur_step, tokens, stop, verified, edited, "edited existing test without request" if untrusted_tests else "")
    kind, plan_text = "repo", ""
    should_plan, decision = planner_decision(prompt, prof)
    if plan: emit("planner_decision", planned=should_plan, reason=decision, tier=prof.tier)
    if plan and should_plan:
        try:
            check_cancel(); read_steer(); maybe_compact()
            names = ", ".join(d["function"]["name"] for d in registry.declarations(ctx.loaded))
            pr = llm.chat([{"role": "system", "content": f"{PLAN_ASK}\nTools: {names}"}] + compact(msgs, prof.compact_budget), None)
            account_usage(pr, "plan"); kind, plan_text = parse_plan(pr.text)
            if plan_text: emit("plan", plan_kind=kind, text=plan_text)
        except LLMError: pass
    b_steps, b_toks = KINDS[kind]
    steps_cap = min(max_steps, max(3, int(b_steps * prof.step_scale)))
    tok_cap = token_budget if token_budget is not None else int(b_toks * prof.token_scale)
    base_steps, base_tokens, hard_steps, hard_tokens = steps_cap, tok_cap, steps_cap * 2, tok_cap * 2
    extensions, progress_credit = 0, False
    pinned = f"{system}\n[plan]\n{plan_text}" if plan_text else system
    checkpoint_at = min(max(1, steps_cap - 1), max(3, int(steps_cap * prof.checkpoint_frac)))
    existing_tests = {p.resolve() for p in ctx.workdir.rglob("*") if p.is_file() and (
        (p.name.startswith("test_") and p.suffix == ".py") or p.name.endswith("_test.py") or "tests" in p.relative_to(ctx.workdir).parts)}
    def extend() -> bool:
        nonlocal steps_cap, tok_cap, extensions, progress_credit
        if not progress_credit or extensions >= 2 or base_steps < 2: return False
        extensions, progress_credit = extensions + 1, False
        steps_cap, tok_cap = min(hard_steps, steps_cap + max(1, base_steps // 2)), min(hard_tokens, tok_cap + max(1, base_tokens // 2))
        emit("budget_extension", steps=steps_cap, tokens=tok_cap, extension=extensions)
        return True
    while step < steps_cap:
        check_cancel(); step += 1
        if maybe_compact():
            return wrap_up("context compaction thrashing: context refills after each summary", "budget", step)
        _win = win
        _est = (len(pinned) + sum(len(str(m.get("content") or "")) for m in msgs)) // 4
        sys_msg = {"role": "system", "content": f"{pinned}\n[budget] steps_left={steps_cap - step + 1} context_used~{_est}/{_win} ({100 * _est // max(1, _win)}%)"}
        force = {"type": "function", "function": {"name": "tool_search"}} if (
            step == 1 and not searched and registry.get("tool_search") is not None and (search_mentioned or re.search(r"tool_search", plan_text, re.I))) else None
        try:
            try:
                read_steer()
                reply = llm.chat([sys_msg] + compact(msgs, prof.compact_budget), registry.declarations(ctx.loaded),
                                 on_text=lambda t: emit("text_delta", text=t), **({"tool_choice": force} if force else {}))
            except LLMError:
                if force is None: raise
                read_steer()
                reply = llm.chat([sys_msg] + compact(msgs, prof.compact_budget), registry.declarations(ctx.loaded), on_text=lambda t: emit("text_delta", text=t))
        except LLMError as err:
            emit("turn_end", stop="error", error=redact(str(err))[:300])
            return Turn(f"Model call failed: {err}", step, tokens, "error", verified, edited, "edited existing test without request" if untrusted_tests else "")
        account_usage(reply, "turn")
        if reply.reasoning: emit("reasoning", text=reply.reasoning)
        if (clean := trim_repeats(reply.text)) != reply.text: reply.text, reply.raw = clean, {**reply.raw, "content": clean}
        msgs.append(reply.raw); session.append(reply.raw)
        if not reply.tool_calls and tokens > tok_cap and reply.text and announces_unfinished_action(reply.text):
            return wrap_up(f"token budget of {tok_cap} reached ({tokens} used)", "budget", step)
        if not reply.tool_calls:
            no_progress_steps = 0
            if search_mentioned and not searched and not search_nudged: search_nudged = True; inject(NUDGE_SEARCH); continue
            if nudges < MAX_NUDGES and announces_unfinished_action(reply.text): nudges += 1; inject(NUDGE); continue
            if verified is True and verified_digest is not None and _ws_digest(ctx.workdir) != verified_digest: dirty, verified, verified_digest = True, False, None
            if dirty and edited and repairs < 2 and registry.get("run_checks") is not None:
                res = _execute(ToolCall(f"auto-check-{repairs}", "run_checks", _check_args(ctx, edited)), registry, ctx, before_tool)
                ok = bool(res.get("ok", True))
                emit("auto_check", ok=ok, detail=res.get("error") or res.get("output") or "")
                if ok:
                    dirty, verified = False, (None if untrusted_tests else True)
                    verified_digest = _ws_digest(ctx.workdir) if verified is True else None
                else:
                    repairs += 1; emit("repair_round", round=repairs, result=res)
                    inject("[checks failed after your edits] " + json.dumps(res, default=str)[-1500:] + "\nFix the code (not the tests) and finish when the checks pass."); continue
            emit("turn_end", stop="final")
            return Turn(reply.text, step, tokens, "final", verified, edited, "edited existing test without request" if untrusted_tests else "")
        if tokens > tok_cap and not (tokens < hard_tokens and extend()):
            if not reserved_check and all(c.name == "run_checks" for c in reply.tool_calls): reserved_check = True
            else: return wrap_up(f"token budget of {tok_cap} reached ({tokens} used)", "budget", step)
        calls = reply.tool_calls; searched = searched or any(c.name == "tool_search" for c in calls)
        for c in calls: emit("tool_start", id=c.id, name=c.name, args=c.args)
        read_batch = parallel_reads and len(calls) > 1 and all((t := registry.get(c.name)) is not None and t.risk == "read" for c in calls)
        results: list[dict[str, Any]] = []
        mutated_this_step = exec_progressed = False
        if read_batch:
            blocked = {c.id: dict(REPEAT_RESULT) for c in calls if seen.get(_key(c), 0) >= prof.repeat_limit}
            for c in calls: seen[_key(c)] = seen.get(_key(c), 0) + 1
            runnable = [c for c in calls if c.id not in blocked]; check_cancel()
            with ThreadPoolExecutor(max_workers=min(8, len(runnable) or 1)) as ex:
                done = dict(zip([c.id for c in runnable], ex.map(lambda c: _execute(c, registry, ctx, before_tool), runnable))) if runnable else {}
            results = [blocked.get(c.id) or done[c.id] for c in calls]
        else:
            for c in calls:
                check_cancel(); k = _key(c)
                if seen.get(k, 0) >= prof.repeat_limit: res = dict(REPEAT_RESULT)
                else:
                    p = ctx.workdir / str(c.args.get("path", ""))
                    before = p.read_bytes() if p.is_file() and c.name in {"fs_write", "fs_patch"} else None
                    sb = _workspace_state(ctx.workdir) if c.name == "run_command" else None
                    res = _execute(c, registry, ctx, before_tool)
                    if sb is not None and (sa := _workspace_state(ctx.workdir)) != sb:
                        mutated_this_step = exec_progressed = progress_credit = True; dirty, verified, verified_digest = True, False, None
                        for test in existing_tests:
                            rel = str(test.relative_to(ctx.workdir.resolve()))
                            if sb.get(rel) != sa.get(rel) and test.name not in prompt.split(): untrusted_tests.add(rel)
                    if c.name in {"fs_write", "fs_patch"} and p.is_file() and before is not None: res = {**res, "changed": before != p.read_bytes()}
                    if c.name == "fs_patch" and "old" in c.args and c.args.get("old") == c.args.get("new"): res = {**res, "changed": False}
                seen[k] = seen.get(k, 0) + 1
                if (t := registry.get(c.name)) is not None and t.risk == "write" and res.get("ok", True) and res.get("changed", True):
                    seen.clear(); recent.clear(); alt_warned = False; mutated_this_step = True
                results.append(res)
        new_paths: set[str] = set(); wrote = grep_hit = False
        for c, res in zip(calls, results):
            tool, ok = registry.get(c.name), bool(res.get("ok", True))
            if not res.get("repeat"): fail_streak = 0 if ok else fail_streak + 1
            if tool is not None and tool.risk == "write" and ok and res.get("changed", True):
                wrote, dirty, verified, verified_digest, path = True, True, False, None, str(c.args.get("path", c.name))
                resolved = (ctx.workdir / path).resolve()
                if resolved in existing_tests and not any(tok.strip("`'\".,:;") in {path, str(resolved), resolved.name} for tok in prompt.split()): untrusted_tests.add(path)
                if path not in edited: edited.append(path)
            if ok:
                paths = ([c.args.get("path")] if c.name == "fs_read" else (res.get("files") or []) if c.name == "fs_glob"
                         else [m.get("file") for m in res.get("matches", []) if isinstance(m, dict)] if c.name == "fs_grep" else [])
                if c.name == "fs_grep" and res.get("matches"): grep_hit = True
                new_paths.update(str((ctx.workdir / Path(p)).resolve()) for p in paths if isinstance(p, str) and p)
            if c.name == "run_checks" and edited:
                dirty, verified = not ok, (None if untrusted_tests else ok)
                verified_digest = _ws_digest(ctx.workdir) if verified is True else None
                if untrusted_tests: emit("verification", verified=None, reason="edited existing test without request", paths=sorted(untrusted_tests))
            if c.name in {"run_checks", "run_command"} and (m := re.search(r"(\d+) failed", json.dumps(res))):
                if prev_failures is not None and int(m.group(1)) < prev_failures: progress_credit = exec_progressed = True
                prev_failures = int(m.group(1))
            emit("tool_end", id=c.id, name=c.name, ok=ok, result=res)
            tmsg = {"role": "tool", "tool_call_id": c.id, "content": _cap(res)}; msgs.append(tmsg); session.append(tmsg)
        if wrote or mutated_this_step: progress_credit = True
        elif any(c.name in {"fs_write", "fs_patch"} for c in calls): progress_credit = False
        non_rw_ok = any((t := registry.get(c.name)) is not None and t.risk not in {"read", "write", "exec"} and bool(r.get("ok", True)) for c, r in zip(calls, results))
        no_progress_steps = 0 if (wrote or exec_progressed or grep_hit or non_rw_ok or bool(new_paths - touched_paths)) else no_progress_steps + 1
        touched_paths.update(new_paths)
        if no_progress_steps >= prof.no_progress_limit + 3: return wrap_up("steps continued without workspace progress or new findings", "stalled", step)
        if no_progress_steps >= prof.no_progress_limit and not progress_warned: progress_warned = True; inject(NO_PROGRESS)
        recent.extend(_key(c) + json.dumps(res, sort_keys=True, default=str) for c, res in zip(calls, results))
        if is_alternating(recent):
            if alt_warned: return wrap_up("alternating between the same two calls without progress", "stalled", step)
            alt_warned = True; inject("[stall] You are alternating between the same two calls and getting nowhere. Stop; change approach or report.")
        if fail_streak >= prof.stall_stop: return wrap_up(f"{fail_streak} tool calls in a row failed", "stalled", step)
        if fail_streak == prof.stall_warn: inject(STALL.format(n=fail_streak))
        if tokens > tok_cap and not (tokens < hard_tokens and extend()): return wrap_up(f"token budget of {tok_cap} reached ({tokens} used)", "budget", step)
        if step >= steps_cap: extend()
        if not checkpointed and step >= checkpoint_at and step < steps_cap: checkpointed = True; emit("checkpoint", step=step); inject(CHECKPOINT)
    return wrap_up(f"the {steps_cap}-step budget is used", "max_steps", steps_cap)
