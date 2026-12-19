"""Unified nina.core runtime & CLI runner (interactive REPL, headless turn, goal supervisor)."""
from __future__ import annotations

import argparse
import json
import os
import re
import signal
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

try:
    import readline  # noqa: F401
except ImportError:
    pass

from ..config import NinaConfig, core_home, core_runtime_settings, get_api_key_for_provider, load_config, mask_secrets, normalize_approval_mode
from ..presets import probe_connectors
from ..theme import get_theme
from ..core import models
from ..core.keys import KEY_NAME, load_key_file
from ..core.llm import LLMError, Reply, ToolCall, env_keys, llm_from_env
from ..core.loop import Turn, run_turn
from ..core.profile import profile_for
from ..core.prompt import build_system
from ..core.registry import Registry
from .render import format_trace, make_sink
from ..core.safety import default_before_tool
from ..core.session import Session
from ..core.tools_core import core_tools, self_status_tool, tool_search_tool
from ..core.types import Event, Tool, ToolCtx
from .api import api_tool
from .commands import ReplState, handle as handle_command, help_text  # noqa: F401
from .composer import CompletionEngine, read_composer_message
from .connectors import connector_tools
from .delegate import delegate_tool
from .dev_tools import dev_tools
from .env_probe import format_env_summary, probe_environment
from .escalate import RESCUE_STOPS, escalate_tool, rescue
from .mdrender import render_md
from .persona import compile_soul_block, load_soul
from .scaffold import scaffold_tool
from .subagent import subagent_tools
from .web import research_tools

PASTE_MIN_LINES, PASTE_MIN_CHARS = 4, 600
KEY_ENV = KEY_NAME
SELF_INFO: dict = {}


@dataclass
class HeadlessTurnResult:
    content: str
    reasoning_content: str
    model: str
    provider_used: str
    tier: str
    stop: str
    verified: bool | None
    verification_note: str = ""
    edited: list[str] = field(default_factory=list)
    steps: int = 0
    tokens_used: int = 0
    duration_ms: int = 0
    tools: list[dict[str, Any]] = field(default_factory=list)
    trace: list[dict[str, Any]] = field(default_factory=list)
    proposed_ids: list[str] = field(default_factory=list)
    rolled_back: list[str] = field(default_factory=list)
    fallback_from: str = ""
    approval_mode: str = "auto"
    eval_score: float = 1.0
    eval_flags: list[str] = field(default_factory=list)
    org_run: dict[str, Any] | None = None


def _llm_via_factory(factory: Any, *args: Any, **kw: Any) -> Any:
    """Call an llm factory; pass key_log_path only if it accepts it (test fakes/legacy factories may not)."""
    try:
        return factory(*args, **kw)
    except TypeError:
        kw.pop("key_log_path", None)
        return factory(*args, **kw)


def _get_llm_factory():
    main_mod = sys.modules.get("nina.core.__main__")
    if main_mod is not None and hasattr(main_mod, "llm_from_env"):
        return getattr(main_mod, "llm_from_env")
    return llm_from_env


def _vault_tools(vault: Any, surface: str, cfg: NinaConfig | None, proposed_ids: list[str]) -> list[Tool]:
    S, B, I = {"type": "string"}, {"type": "boolean"}, {"type": "integer"}
    A = {"type": "array", "items": S}

    def q_vault(_ctx: ToolCtx, a: dict[str, Any]) -> dict[str, Any]:
        facts = vault.query_active(str(a.get("query") or ""), limit=6, include_history=bool(a.get("include_history", False)))
        rules = vault.get_active_rules(surface)
        return {
            "ok": True,
            "active_rules": [{"title": r["title"], "content": r["content"]} for r in rules],
            "facts": [
                {"subject": f["subject"], "predicate": f["predicate"], "object": f["object"], "score": f.get("score")}
                for f in facts
            ],
        }

    def upsert_fact(_ctx: ToolCtx, a: dict[str, Any]) -> dict[str, Any]:
        res = vault.upsert_fact(
            subject=str(a.get("subject") or "user"),
            predicate=str(a.get("predicate") or "note"),
            obj=str(a.get("object") or ""),
            source_surface=surface,
        )
        return {"ok": True, **(res if isinstance(res, dict) else {"fact": res})}

    def propose_evo(_ctx: ToolCtx, a: dict[str, Any]) -> dict[str, Any]:
        raw_type = str(a.get("target_type") or "rule")
        target_type = "skill" if raw_type == "skill" else "rule"
        skill_meta = (
            {
                "name": str(a.get("title") or "custom_skill").lower().replace(" ", "_"),
                "trigger_keywords": [str(k) for k in (a.get("trigger_keywords") or [])],
                "steps": [str(s) for s in (a.get("steps") or [])],
                "verification_assertion": "run_checks returns ok=true",
            }
            if target_type == "skill"
            else None
        )
        prop = vault.add_proposal(
            target_type=target_type,
            title=str(a.get("title") or "Proposed Rule"),
            rationale=str(a.get("rationale") or ""),
            expected_delta=str(a.get("expected_delta") or "-1 turn"),
            proposed_value=str(a.get("proposed_value") or ""),
            skill_meta=skill_meta,
        )
        if prop:
            proposed_ids.append(prop["id"])
            return {"ok": True, "proposal_id": prop["id"], "status": "pending"}
        return {"ok": False, "error": "Failed to record proposal"}

    def kb_search(_ctx: ToolCtx, a: dict[str, Any]) -> dict[str, Any]:
        from ..providers import embed_text

        q = str(a.get("query") or "")
        lim = max(1, min(15, int(a.get("limit") or 6)))
        q_vec = embed_text(cfg, q, input_type="query") if (cfg is not None and os.environ.get("NINA_NO_NET") != "1") else None
        return {"ok": True, "chunks": vault.search_kb(q, limit=lim, query_embedding=q_vec)}

    def kb_ingest(_ctx: ToolCtx, a: dict[str, Any]) -> dict[str, Any]:
        from ..providers import embed_text

        embed_fn = (
            (lambda chunk: embed_text(cfg, chunk, input_type="passage"))
            if (cfg is not None and os.environ.get("NINA_NO_NET") != "1")
            else None
        )
        res = vault.ingest_document(
            source=str(a.get("source") or "note"),
            title=str(a.get("title") or "Note"),
            text=str(a.get("text") or ""),
            embed_fn=embed_fn,
        )
        return {"ok": True, **res}

    return [
        Tool("vault_query", "Query active Vault memory facts and active rules.",
             {"type": "object", "properties": {"query": S, "include_history": B}, "required": ["query"]}, q_vault, "read", ("vault", "memory", "facts")),
        Tool("vault_upsert_fact", "Store or supersede a durable user preference, stack detail, or rule fact in Vault.",
             {"type": "object", "properties": {"subject": S, "predicate": S, "object": S}, "required": ["subject", "predicate", "object"]}, upsert_fact, "write", ("vault", "memory")),
        Tool("propose_evolution", "Propose a new Vault behavioral rule or reusable skill for human approval.",
             {"type": "object", "properties": {"target_type": S, "title": S, "rationale": S, "expected_delta": S, "proposed_value": S, "trigger_keywords": A, "steps": A}, "required": ["target_type", "title", "proposed_value"]}, propose_evo, "write", ("evolve", "vault", "skill", "rule")),
        Tool("kb_search", "Search Nina's chunked Knowledge Base (FTS5 + optional vector RRF).",
             {"type": "object", "properties": {"query": S, "limit": I}, "required": ["query"]}, kb_search, "read", ("kb", "knowledge", "docs")),
        Tool("kb_ingest", "Ingest a markdown/text document into Nina's Knowledge Base.",
             {"type": "object", "properties": {"source": S, "title": S, "text": S}, "required": ["source", "title", "text"]}, kb_ingest, "write", ("kb", "ingest")),
    ]


class _ProviderLLMAdapter:
    """Adapter bridging nina.core.loop's LLM protocol to nina.providers.chat_completion (failover + streaming)."""

    def __init__(
        self,
        cfg: NinaConfig,
        model: str,
        *,
        on_reasoning: Callable[[str], None] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> None:
        self.cfg = cfg
        self.model = model
        self.on_reasoning = on_reasoning
        self._cancel = cancel_event
        self.provider_used = cfg.provider
        self.fallback_from = ""
        self.reasoning_parts: list[str] = []
        self._pool = None

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        on_text: Callable[[str], None] | None = None,
        tool_choice: Any = None,
    ) -> Reply:
        from ..providers import chat_completion

        def on_r(piece: str) -> None:
            self.reasoning_parts.append(piece)
            if self.on_reasoning is not None:
                self.on_reasoning(piece)

        try:
            res = chat_completion(
                self.cfg,
                messages,
                tools=tools or None,
                model_override=self.model,
                stream=on_text is not None,
                on_token=on_text,
                on_reasoning_token=on_r,
                cancel_event=self._cancel,
            )
        except KeyboardInterrupt:
            raise
        except Exception as err:
            raise LLMError(mask_secrets(str(err))) from err

        self.provider_used = str(res.get("provider") or self.cfg.provider)
        if res.get("fallback_from"):
            self.fallback_from = str(res["fallback_from"])
        if res.get("model"):
            self.model = str(res["model"])
        reasoning = str(res.get("reasoning_content") or "")
        if reasoning and not self.reasoning_parts:
            self.reasoning_parts.append(reasoning)

        tcs: list[ToolCall] = []
        for tc in res.get("tool_calls") or []:
            tcs.append(
                ToolCall(
                    id=str(tc.get("id") or f"call_{len(tcs)}"),
                    name=str(tc.get("name") or ""),
                    args=dict(tc.get("arguments") or {}),
                    args_error=tc.get("parse_error"),
                )
            )
        text = str(res.get("content") or "")
        raw = res.get("raw_message") or {
            "role": "assistant",
            "content": text or None,
            **({"tool_calls": [{"id": c.id, "type": "function", "function": {"name": c.name, "arguments": json.dumps(c.args)}} for c in tcs]} if tcs else {}),
        }
        return Reply(
            text=text,
            tool_calls=tcs,
            usage=dict(res.get("usage") or {}),
            raw=raw,
            reasoning=reasoning,
        )


def read_message(prompt_label: str) -> str:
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
        raw += chunk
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
        sys.stdout.write(f"\033[{rows}A\r\033[J")
        sys.stdout.write(f"\033[1m❯\033[0m \033[2m[pasted text · {len(lines)} lines · {len(msg)} chars]\033[0m\n")
        sys.stdout.flush()
    return msg


def build(workdir: Path, home: Path, as_json: bool = False, extra_tools: list[Any] | None = None,
          on_event: Callable[[Event], None] | None = None, session_fn: Callable[[], str] | None = None) -> tuple[Registry, ToolCtx]:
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
    for t in connector_tools():
        reg.register(t)
    for t in dev_tools(home=home, session_fn=session_fn):
        reg.register(t)
    for t in subagent_tools(home=home):
        reg.register(t)
    for t in research_tools():
        reg.register(t)
    for t in (extra_tools or []):
        reg.register(t)
    reg.load_plugins([home / "tools", workdir / ".nina" / "tools"])
    sink = make_sink(as_json)

    def emit(ev: Event) -> None:
        if on_event is not None:
            on_event(ev)
        else:
            sink(ev)

    emit_fn: Any = emit
    emit_fn.trace = getattr(sink, "trace", [])
    ctx = ToolCtx(workdir=workdir, loaded=set(), emit=emit_fn)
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


def run_headless_turn(
    prompt: str,
    *,
    cfg: NinaConfig | None = None,
    vault: Any = None,
    workdir: Path | None = None,
    home: Path | None = None,
    session_id: str = "main",
    surface: str = "cli",
    requested_model: str | None = None,
    max_steps: int = 40,
    tier_override: str | None = None,
    extra_system: str = "",
    extra_tools: list[Any] | None = None,
    on_event: Callable[[Event], None] | None = None,
    plan: bool = True,
    token_budget: int | None = None,
    cancel_event: threading.Event | None = None,
) -> HeadlessTurnResult:
    """Run one complete nina.core turn for Web/Daemon/Digest/Gateway/Telegram surfaces."""
    resolved_home = core_home(str(home) if home else None)
    load_key_file(resolved_home)
    settings = core_runtime_settings(resolved_home)

    active_cfg = cfg or NinaConfig(
        provider=str(settings["provider"]),
        model=str(settings["model"]),
        base_url=str(settings["base_url"]),
        workdir=str(workdir) if workdir else "",
    )
    resolved_wd = (workdir or active_cfg.resolved_workdir()).resolve()
    approval_mode = normalize_approval_mode(getattr(active_cfg, "approval_mode", "auto"))

    req_model = requested_model if requested_model is not None else active_cfg.model
    model = resolve_model(req_model, prompt, resolved_home, config_model=str(settings["model"]))

    use_pool_llm = (
        active_cfg.provider == "nim"
        and not get_api_key_for_provider("nim")
        and bool(env_keys("NVIDIA_API_KEY", settings.get("alt_envs", ())))
    )
    if use_pool_llm:
        factory = _get_llm_factory()
        extra_kw = {"cancel_event": cancel_event} if cancel_event is not None else {}
        llm: Any = _llm_via_factory(factory,
            model,
            key_env=settings.get("key_env", "NVIDIA_API_KEY"),
            base_url=active_cfg.base_url or settings.get("base_url", ""),
            alt_envs=settings.get("alt_envs", ()),
            key_log_path=resolved_home / "key-usage.jsonl",
            **extra_kw,
        )
    else:
        llm = _ProviderLLMAdapter(
            active_cfg,
            model,
            on_reasoning=(lambda piece: on_event(Event("reasoning", {"text": piece}))) if on_event else None,
            cancel_event=cancel_event,
        )

    prof = profile_for(model, resolved_home, override=tier_override or os.environ.get("NINA_TIER") or None)
    trace: list[dict[str, Any]] = []
    tools_used: list[dict[str, Any]] = []
    tool_started: dict[str, float] = {}
    tool_targets: dict[str, str] = {}
    proposed_ids: list[str] = []

    def capture(ev: Event) -> None:
        if ev.kind == "tool_start":
            cid = str(ev.data.get("id") or "")
            tool_started[cid] = time.perf_counter()
            args = ev.data.get("args") or {}
            target = str(args.get("path") or args.get("cmd") or args.get("query") or args.get("url") or args.get("pattern") or "")
            tool_targets[cid] = target[:80]
        elif ev.kind == "tool_end":
            cid = str(ev.data.get("id") or "")
            dur_ms = int(round((time.perf_counter() - tool_started.pop(cid, time.perf_counter())) * 1000))
            tools_used.append(
                {
                    "name": str(ev.data.get("name") or "?"),
                    "target": tool_targets.pop(cid, ""),
                    "ok": bool(ev.data.get("ok", False)),
                    "duration_ms": dur_ms,
                }
            )
        if ev.kind in (
            "plan", "reasoning", "tool_start", "tool_end", "checkpoint",
            "auto_check", "repair_round", "planner_decision", "budget_extension", "verification", "turn_end",
        ):
            trace.append({"kind": ev.kind, **ev.data})
        if on_event is not None:
            on_event(ev)

    merged_extra = list(extra_tools or [])
    mem_blocks: list[str] = []
    if vault is not None:
        merged_extra.extend(_vault_tools(vault, surface, active_cfg, proposed_ids))
        rules = vault.get_active_rules(surface)
        if rules:
            mem_blocks.append("Active rules:\n" + "\n".join(f"- {r['title']}: {r['content']}" for r in rules[:4]))
        facts = vault.query_active(prompt, limit=4)
        if facts:
            mem_blocks.append("Relevant facts:\n" + "\n".join(f"- ({f['subject']}) {f['predicate']}: {f['object']}" for f in facts))
        vault.add_message(session_id=session_id, role="user", surface=surface, content=prompt)

    soul_cfg = load_soul(resolved_home)
    env_snap = probe_environment(resolved_wd, cfg=active_cfg)
    soul_block = compile_soul_block(soul_cfg, surface=surface, env_summary=format_env_summary(env_snap))
    combined_extra = "\n\n".join(b for b in [soul_block, extra_system, *mem_blocks] if b)
    reg, ctx = build(resolved_wd, resolved_home, as_json=False, extra_tools=merged_extra, on_event=capture, session_fn=lambda: session_id)
    cur_prompt = prompt
    system = build_system(resolved_wd, extra=combined_extra)
    base_hook = default_before_tool(resolved_wd, task=lambda: cur_prompt)
    snapshots: dict[Path, bytes | None] = {}

    def guarded_hook(name: str, args: dict[str, Any]) -> tuple[bool, str]:
        tool_obj = reg.get(name)
        if approval_mode == "plan" and tool_obj is not None and tool_obj.risk in {"write", "exec"}:
            return False, f"Blocked in read-only 'plan' mode ({name}). Switch to /approve auto to edit."
        if name in {"fs_write", "fs_patch"} and isinstance(args.get("path"), str):
            try:
                p = (resolved_wd / args["path"]).resolve()
                p.relative_to(resolved_wd)
                if p not in snapshots:
                    snapshots[p] = p.read_bytes() if p.is_file() else None
            except ValueError:
                pass
        return base_hook(name, args)

    safe_sid = re.sub(r"[^A-Za-z0-9._:-]+", "_", session_id or "main")[:80]
    session = Session(resolved_home / "sessions" / f"{safe_sid}.jsonl")
    session.repair_interrupted()
    SELF_INFO.update(
        model=model,
        tier=prof.tier,
        keys=len(getattr(llm, "_pool", None).keys) if getattr(llm, "_pool", None) else (1 if get_api_key_for_provider(active_cfg.provider) else 0),
        key_names=sorted(k for k in os.environ if KEY_ENV.match(k)),
        workdir=str(resolved_wd),
        provider=active_cfg.provider,
        capabilities="read/edit files inside workdir, run allowed commands/checks, search web, tool_search vault/integrations",
    )
    t0 = time.perf_counter()
    try:
        turn = run_turn(
            prompt,
            llm=llm,
            registry=reg,
            session=session,
            ctx=ctx,
            system=system,
            max_steps=max_steps,
            before_tool=guarded_hook,
            profile=prof,
            plan=plan,
            token_budget=token_budget,
            cancel_event=cancel_event,
        )
    except KeyboardInterrupt:
        session.repair_interrupted()
        for path, orig in reversed(list(snapshots.items())):
            try:
                if orig is None:
                    path.unlink(missing_ok=True)
                else:
                    path.write_bytes(orig)
            except OSError:
                pass
        raise

    if turn.stop in RESCUE_STOPS:
        turn = rescue(
            turn,
            prompt,
            ctx,
            lambda text: run_turn(
                text, llm=llm, registry=reg, session=session, ctx=ctx, system=system,
                max_steps=max_steps, before_tool=guarded_hook, profile=prof, token_budget=80_000,
            ),
        )
    secs = time.perf_counter() - t0
    duration_ms = int(round(secs * 1000))
    resolved_model = getattr(llm, "model", model) or model
    provider_used = getattr(llm, "provider_used", active_cfg.provider) or active_cfg.provider
    fallback_from = getattr(llm, "fallback_from", "")
    reasoning_content = "".join(getattr(llm, "reasoning_parts", []) or [])

    if turn.stop != "error":
        ok = turn.stop == "final" and turn.verified is not False
        try:
            models.record(resolved_home, resolved_model, models.classify_task(prompt), ok=ok, tokens=turn.tokens, secs=secs, judged=turn.verified is not None)
        except (OSError, ValueError, TypeError):
            pass

    if vault is not None:
        try:
            vault.add_message(session_id=session_id, role="assistant", surface=surface, content=turn.text)
            vault.record_episode(
                goal=prompt[:240],
                surface=surface,
                voc_tier=prof.tier,
                voc_score=1.0 if turn.verified is not False else 0.0,
                steps_count=turn.steps,
                verified=turn.verified is not False and turn.stop == "final",
                summary=turn.text[:400],
                tools_used=[t["name"] for t in tools_used],
                tokens_used=turn.tokens,
                eval_score=1.0 if (turn.stop == "final" and turn.verified is not False) else 0.4,
                eval_flags=([] if turn.stop == "final" and turn.verified is not False else [turn.stop]),
            )
        except Exception:
            pass

    return HeadlessTurnResult(
        content=turn.text,
        reasoning_content=reasoning_content,
        model=resolved_model,
        provider_used=provider_used,
        tier=prof.tier,
        stop=turn.stop,
        verified=turn.verified,
        verification_note=turn.verification_reason,
        edited=list(turn.edited),
        steps=turn.steps,
        tokens_used=turn.tokens,
        duration_ms=duration_ms,
        tools=tools_used,
        trace=trace,
        proposed_ids=proposed_ids,
        rolled_back=[],
        fallback_from=fallback_from,
        approval_mode=approval_mode,
        eval_score=1.0 if (turn.stop == "final" and turn.verified is not False) else 0.4,
        eval_flags=([] if turn.stop == "final" and turn.verified is not False else [turn.stop]),
    )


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
    cur_session_ref = [a.session]
    reg, ctx = build(workdir, home, a.json, session_fn=lambda: cur_session_ref[0])
    soul_cfg = load_soul(home)
    env_snap = probe_environment(workdir)
    soul_block = compile_soul_block(soul_cfg, surface="cli", env_summary=format_env_summary(env_snap))
    init_approval = normalize_approval_mode(settings.get("approval_mode", "auto"))
    system, base_hook = build_system(workdir, extra=soul_block), default_before_tool(workdir, task=lambda: cur_task[0])
    st = ReplState(
        home=home, workdir=workdir, model=a.model, session=a.session, tier=os.environ.get("NINA_TIER") or None,
        system=system, trace=lambda: getattr(ctx.emit, "trace", []),
        info=lambda: SELF_INFO or {"key_names": sorted(k for k in os.environ if KEY_ENV.match(k)), "keys": sum(1 for k in os.environ if KEY_ENV.match(k))},
        default_model=os.environ.get("NINA_MODEL") or settings["model"] or models.DEFAULT_MODEL,
        approval_mode=init_approval,
    )
    session_allowed_tools: set[str] = set()

    def hook(name: str, args: dict[str, Any]) -> tuple[bool, str]:
        ok, why = base_hook(name, args)
        if not ok:
            return False, why
        tool_obj = reg.get(name)
        mode_now = normalize_approval_mode(st.approval_mode)
        if mode_now == "plan" and tool_obj is not None and tool_obj.risk in {"write", "exec"}:
            return False, f"denied in read-only 'plan' mode ({name}). Switch via /approve auto."
        if (
            mode_now == "prompt"
            and tool_obj is not None
            and tool_obj.risk in {"write", "exec"}
            and name not in session_allowed_tools
            and not a.json
            and sys.stdin.isatty()
            and sys.stdout.isatty()
        ):
            preview = str(args.get("path") or args.get("cmd") or args.get("task") or args.get("url") or "")[:120]
            if steer_in:
                steer_in[0].set_active(False)
            try:
                ans = input(f"\n[approve {name} ({preview})? y=once / a=allow session / n=deny]: ").strip().lower()
            except (EOFError, KeyboardInterrupt):
                ans = "n"
            finally:
                if steer_in:
                    steer_in[0].set_active(True)
            if ans in {"a", "always"}:
                session_allowed_tools.add(name)
            elif ans not in {"y", "yes"}:
                return False, f"denied by operator at prompt ({name})"
        return True, ""

    pinned: dict[str, str] = {}
    cur_task = [""]
    steer_in: list = []

    def one(prompt: str) -> int:
        cur_task[0] = prompt
        explicit = (st.model or "").strip()
        if explicit.lower() == "auto":
            model = resolve_model("auto", prompt, home, config_model=settings.get("model", ""))
            st.model = model
        else:
            model = explicit or pinned.get(st.session) or resolve_model(None, prompt, home, config_model=settings.get("model", ""))
        pinned[st.session] = model
        session = Session(home / "sessions" / f"{st.session}.jsonl")
        cancel_ev = threading.Event()
        try:
            factory = _get_llm_factory()
            llm = _llm_via_factory(factory,
                model,
                key_env=settings.get("key_env", "NVIDIA_API_KEY"),
                base_url=settings.get("base_url", ""),
                alt_envs=settings.get("alt_envs", ()),
                key_log_path=home / "key-usage.jsonl",
            )
            if hasattr(llm, "_cancel"):
                llm._cancel = cancel_ev
        except LLMError as e:
            print(f"error: {e}")
            return 2
        t0 = time.perf_counter()
        session.repair_interrupted()
        prof = profile_for(model, home, override=st.tier)
        SELF_INFO.update(
            model=model, tier=prof.tier,
            keys=len(getattr(llm, "_pool", None).keys) if getattr(llm, "_pool", None) else 0,
            key_names=sorted(k for k in os.environ if KEY_ENV.match(k)),
            workdir=str(workdir), provider=settings.get("provider"),
            capabilities="read/edit files inside the working directory (fs_patch, fs_write), run allowed commands and tests, search the web; no deleting; you may edit your own source when it is the working directory",
        )
        if steer_in:
            steer_in[0].set_active(True)
        prev_sigint = None
        is_main = threading.current_thread() is threading.main_thread()
        if is_main:
            def _on_sigint(_sig: int, _frame: Any) -> None:
                cancel_ev.set()
                raise KeyboardInterrupt("cancelled")
            try:
                prev_sigint = signal.getsignal(signal.SIGINT)
                signal.signal(signal.SIGINT, _on_sigint)
            except (ValueError, OSError):
                prev_sigint = None
        try:
            t = run_turn(prompt, llm=llm, registry=reg, session=session, ctx=ctx, system=system,
                         max_steps=a.max_steps, before_tool=hook, profile=prof,
                         steer=steer_in[0].drain if steer_in else None, cancel_event=cancel_ev)
        except KeyboardInterrupt:
            session.repair_interrupted()
            print("\n\033[2m  · interrupted (Ctrl+C). Session kept; send a new message to steer.\033[0m", file=sys.stderr)
            return 130
        finally:
            if is_main and prev_sigint is not None:
                try:
                    signal.signal(signal.SIGINT, prev_sigint)
                except (ValueError, OSError):
                    pass
            if steer_in:
                steer_in[0].set_active(False)
                for late in steer_in[0].drain():
                    print(f"\033[2m  · not delivered (turn had ended): {late!r}. Send it again.\033[0m", file=sys.stderr)
        if t.stop in RESCUE_STOPS:
            t = rescue(t, prompt, ctx, lambda text: run_turn(text, llm=llm, registry=reg, session=session, ctx=ctx, system=system,
                                                            max_steps=a.max_steps, before_tool=hook, profile=prof, token_budget=80_000, cancel_event=cancel_ev))
        secs = time.perf_counter() - t0
        if not a.json:
            if sys.stdout.isatty():
                print("\n\033[1m❍ Nina\033[0m")
            print(render_md(t.text, color=sys.stdout.isatty() and not os.environ.get("NO_COLOR")))
            v = "verified" if t.verified else ("unverified" if t.verified is False else "no edits")
            print(f"\n◇ {model} · {t.steps} steps · {t.tokens} tok · {v}", file=sys.stderr)
        if t.stop != "error":
            ok = t.stop == "final" and t.verified is not False
            try:
                models.record(home, model, models.classify_task(prompt), ok=ok, tokens=t.tokens, secs=secs, judged=t.verified is not None)
            except (OSError, ValueError, TypeError):
                pass
        return 0 if t.stop == "final" else 1

    if a.goals or a.goal_add or a.idle_once or a.proposals or a.approve is not None or a.reject is not None:
        from .goals import GoalStore
        from .idle import make_verifier, run_once
        from .intake import run_intake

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
            llm = _llm_via_factory(_get_llm_factory(), model, key_env=settings["key_env"], base_url=settings["base_url"], alt_envs=settings["alt_envs"], key_log_path=home / "key-usage.jsonl")
            sess = Session(home / "sessions" / f"goal-{g['id']}.jsonl")
            t = run_turn(prompt, llm=llm, registry=reg, session=sess, ctx=ctx, system=system, max_steps=a.max_steps,
                         before_tool=hook, token_budget=60_000, profile=profile_for(model, home, override=st.tier))
            return t.text, t.tokens

        import inspect
        from ..vault import NinaVault
        intake_vault = NinaVault(home / "vault.db")
        params = inspect.signature(run_intake).parameters
        if "vault" in params or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
            run_intake(store, Path(a.workdir), vault=intake_vault)
        else:
            run_intake(store, Path(a.workdir))
        rep = run_once(store, time.time(), a.daily_tokens, time.strftime("%Y-%m-%d"), goal_turn, make_verifier(workdir))
        print(("idle: " + str(rep.get("why"))) if not rep.get("ran") else f"ran goal {rep.get('goal_id')}: {rep}")
        return 0

    if a.prompt:
        return one(a.prompt)
    terminal = not a.json and sys.stdin.isatty() and sys.stdout.isatty()
    prompt_label = ""
    theme = get_theme(settings.get("theme", "night"))
    repl_history: list[str] = []
    completer = CompletionEngine(workdir, home, history=repl_history)
    if terminal:
        from .steer import StdinSteer
        sw = StdinSteer(sys.stdin)
        sw.start()
        steer_in.append(sw)
        print(f"\n{theme.ansi_accent}❍ Nina{theme.ansi_reset} · {workdir.name or workdir} · {env_snap['ade_host']}")
        print(f"{theme.ansi_muted}{settings['provider']} · {st.model or st.default_model} · session {st.session} · soul={soul_cfg.preset} · Tab complete · Shift+Enter newline · Ctrl+C cancel{theme.ansi_reset}")
        print(f"{theme.ansi_border}{'─' * 40}{theme.ansi_reset}")
        prompt_label = f"\n{theme.ansi_accent}❯ {theme.ansi_reset}"
    while True:
        try:
            line = read_composer_message(prompt_label, completer, repl_history).strip()
        except EOFError:
            return 0
        except KeyboardInterrupt:
            print("\n(Ctrl+C at the prompt. /exit or Ctrl+D to leave)")
            continue
        if line and (not repl_history or repl_history[-1] != line):
            repl_history.append(line)
            if len(repl_history) > 200:
                del repl_history[:-200]
        res = handle_command(line, st)
        cur_session_ref[0] = st.session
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
