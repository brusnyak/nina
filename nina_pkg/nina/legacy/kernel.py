"""Standalone Python Agentic Kernel with parallel reads, verification gate, and auto-rollback."""
from __future__ import annotations

import json
import shlex
import subprocess
import threading
import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from ..config import NinaConfig, normalize_approval_mode
from .org import run_elastic_org_plan
from .providers import chat_completion
from .tools import (
    PARALLEL_READ_TOOLS,
    TOOL_DECLARATIONS,
    ToolContext,
    execute_tool,
    run_repo_checks,
)
from ..vault import NinaVault
from .voc import VocDecision, compute_voc_decision

MUTATING_TOOLS: frozenset[str] = frozenset(
    {"fs_write", "fs_patch", "run_command", "git_commit", "external_call", "backlog_update"}
)


@dataclass
class AgentTurnResult:
    content: str
    reasoning_content: str
    voc: VocDecision
    tools: list[dict[str, Any]]
    verified: bool
    verification_note: str
    rolled_back: list[str]
    proposed_ids: list[str]
    org_run: dict[str, Any] | None
    tokens_used: int
    duration_ms: int
    model: str
    provider_used: str = ""
    fallback_from: str = ""
    eval_score: float = 1.0
    eval_flags: list[str] = field(default_factory=list)
    approval_mode: str = "auto"


def _serialize_tool_output(output: Any, max_chars: int = 12000) -> str:
    """Serialize tool output cleanly, truncating long text fields while preserving valid JSON."""
    raw = json.dumps(output)
    if len(raw) <= max_chars:
        return raw
    if isinstance(output, dict):
        trimmed = dict(output)
        for key in ("content", "stdout", "stderr", "text"):
            val = trimmed.get(key)
            if isinstance(val, str) and len(val) > max_chars // 2:
                half = max(1000, max_chars - 1200)
                trimmed[key] = val[:half] + f"\n... [truncated {len(val) - half} chars]"
                trimmed["truncated_output"] = True
        raw_trimmed = json.dumps(trimmed)
        if len(raw_trimmed) <= max_chars:
            return raw_trimmed
    return json.dumps({"truncated_preview": raw[: max_chars - 64]})


def _synthesize_from_tools(tool_trace: list[dict[str, Any]]) -> str:
    """Build a structured answer from tool traces only as a last resort when synthesis is empty."""
    lines: list[str] = []
    read_count = 0
    write_count = 0
    for t in tool_trace:
        name = t.get("name", "?")
        ok = t.get("ok", False)
        mode = t.get("mode", "")
        target = str(t.get("target") or "").strip()
        if mode == "parallel_read" or name in {
            "fs_read",
            "fs_glob",
            "fs_grep",
            "fs_symbols",
            "vault_query",
            "skill_load",
            "web_search",
            "web_fetch",
            "github_inspect",
        }:
            read_count += 1
        else:
            write_count += 1
        status = "ok" if ok else "FAILED"
        label = f"{name} {target}".strip() if target else name
        lines.append(f"- {label} ({status})")
    summary = [
        f"Done - {read_count} read(s), {write_count} write(s).",
        "",
    ]
    summary.extend(lines)
    return "\n".join(summary)


def _is_context_limit_error(err: Exception) -> bool:
    msg = str(err).lower()
    return any(
        tok in msg
        for tok in (
            "context_length",
            "maximum context length",
            "context window",
            "too many tokens",
            "prompt is too long",
            "exceeds the maximum",
        )
    )


def _compact_messages(messages: list[dict[str, Any]], *, keep_recent_tools: int = 4) -> list[dict[str, Any]]:
    """Compact older verbose tool outputs while preserving system, recent history, and latest tool results."""
    tool_indices = [i for i, m in enumerate(messages) if m.get("role") == "tool"]
    stale_set = set(tool_indices[:-keep_recent_tools]) if len(tool_indices) > keep_recent_tools else set()
    compacted: list[dict[str, Any]] = []
    for idx, msg in enumerate(messages):
        if idx in stale_set:
            raw = str(msg.get("content") or "")
            if len(raw) > 360:
                compacted.append(
                    {
                        **msg,
                        "content": raw[:280] + "\n... [earlier tool output compacted to fit context]",
                    }
                )
                continue
        compacted.append(msg)
    return compacted


def _run_stop_hooks(cfg: NinaConfig, workdir: Path) -> tuple[bool, str]:
    """Run optional configured Stop hooks (Claude Code contract: exit code 2 blocks turn completion)."""
    extra = cfg.extra if isinstance(cfg.extra, dict) else {}
    hooks_cfg = extra.get("hooks") if isinstance(extra.get("hooks"), dict) else {}
    stop_cmds = hooks_cfg.get("stop") if isinstance(hooks_cfg.get("stop"), list) else []
    for raw_cmd in stop_cmds:
        cmd = str(raw_cmd).strip()
        if not cmd:
            continue
        try:
            argv = shlex.split(cmd)
            proc = subprocess.run(
                argv,
                cwd=str(workdir.resolve()),
                capture_output=True,
                text=True,
                timeout=30,
            )
            if proc.returncode == 2:
                msg = (proc.stderr or proc.stdout or f"Stop hook blocked completion: {cmd}").strip()
                return False, msg[-1000:]
        except Exception as err:
            return False, f"Stop hook error ({cmd}): {err}"
    return True, ""


def _run_tool_hooks(
    cfg: NinaConfig,
    workdir: Path,
    stage: str,
    tool_name: str,
    tool_args: dict[str, Any],
    *,
    tool_ok: bool | None = None,
) -> tuple[bool, str]:
    """Run optional configured pre_tool / post_tool hooks (exit code 2 blocks execution in pre_tool)."""
    import os

    extra = cfg.extra if isinstance(cfg.extra, dict) else {}
    hooks_cfg = extra.get("hooks") if isinstance(extra.get("hooks"), dict) else {}
    hook_cmds = hooks_cfg.get(stage) if isinstance(hooks_cfg.get(stage), list) else []
    if not hook_cmds:
        return True, ""

    env = dict(os.environ)
    env["NINA_HOOK_STAGE"] = stage
    env["NINA_TOOL_NAME"] = tool_name
    env["NINA_TOOL_ARGS"] = json.dumps(tool_args, default=str)[:1200]
    if tool_ok is not None:
        env["NINA_TOOL_OK"] = "1" if tool_ok else "0"

    notes: list[str] = []
    for raw_cmd in hook_cmds:
        cmd = str(raw_cmd).strip()
        if not cmd:
            continue
        try:
            argv = shlex.split(cmd)
            proc = subprocess.run(
                argv,
                cwd=str(workdir.resolve()),
                env=env,
                capture_output=True,
                text=True,
                timeout=20,
            )
            if proc.returncode == 2:
                msg = (proc.stderr or proc.stdout or f"{stage} hook blocked tool `{tool_name}`: {cmd}").strip()
                return False, msg[-1000:]
            out_txt = (proc.stdout or proc.stderr or "").strip()
            if out_txt:
                notes.append(out_txt[-300:])
        except Exception as err:
            if stage == "pre_tool":
                return False, f"{stage} hook error ({cmd}): {err}"
            notes.append(f"{stage} hook warning ({cmd}): {err}")
    return True, " | ".join(notes)


def _tool_target_label(name: str, arguments: dict[str, Any]) -> str:
    if name in {"fs_write", "fs_patch", "fs_read", "fs_symbols"}:
        return str(arguments.get("path") or "")
    if name == "run_command":
        return str(arguments.get("command") or "")
    if name == "git_commit":
        return str(arguments.get("branch_name") or "")
    if name == "external_call":
        target = str(arguments.get("target") or "")
        act = str(arguments.get("action") or "")
        return f"{target} {act}".strip()
    if name == "backlog_update":
        return f"{arguments.get('ticket_id', '')}:{arguments.get('status', '')}".strip(":")
    return name


_INTENT_RE = re.compile(
    r"\b(let me|let's|i'll|i will|i need to|i should|i'm going to|i am going to|now i|next,? i|going to)\b", re.IGNORECASE
)
_REPORT_RE = re.compile(r"\b(done|completed|passed|fixed|added|created|result|found|there (?:are|is))\b", re.IGNORECASE)


def _announces_unfinished_action(text: str) -> bool:
    """True when a reply with no tool call only says what it is about to do (it is not a final report)."""
    last = (text or "").strip().split("\n\n")[-1].strip()
    if not last or len(last) > 400:
        return False
    if _REPORT_RE.search(last):
        return False
    return bool(_INTENT_RE.search(last)) or last.endswith(":")


def _evaluate_turn_quality(
    *,
    content: str,
    tool_trace: list[dict[str, Any]],
    mutated_files: list[str],
    verified: bool,
    rolled_back: list[str],
    had_loop_breaker: bool,
) -> tuple[float, list[str]]:
    """Deterministic post-turn self-eval inspired by ai-session-audit."""
    flags: list[str] = []
    score = 1.0
    stripped = (content or "").strip()
    if not stripped or stripped in {"No response text returned.", "Completed.", "Done."}:
        flags.append("EMPTY_ANSWER")
        score -= 0.2

    if rolled_back:
        flags.append("ROLLED_BACK")
        score -= 0.35
    elif mutated_files and not verified:
        flags.append("UNVERIFIED_EDIT")
        score -= 0.35

    last_sig = ""
    consec = 0
    loop_hit = had_loop_breaker
    failed_writes = 0
    for tr in tool_trace:
        sig = f"{tr.get('name')}:{tr.get('target', '')}"
        if sig == last_sig:
            consec += 1
            if consec >= 3:
                loop_hit = True
        else:
            last_sig = sig
            consec = 1
        if not tr.get("ok") and tr.get("mode") != "parallel_read":
            failed_writes += 1
    if loop_hit:
        flags.append("TOOL_LOOP")
        score -= 0.25
    if failed_writes >= 2:
        flags.append("REPEATED_TOOL_FAILURE")
        score -= 0.1

    return round(max(0.0, min(1.0, score)), 3), flags


class NinaKernel:
    def __init__(
        self,
        cfg: NinaConfig,
        vault: NinaVault | None = None,
        workdir: Path | None = None,
        session_id: str = "default",
    ) -> None:
        self.cfg = cfg
        self.vault = vault or NinaVault()
        default_wd = cfg.resolved_workdir()
        if workdir is not None:
            self.workdir = workdir.resolve()
        elif default_wd != Path.home().resolve():
            self.workdir = default_wd
        else:
            self.workdir = (Path(__file__).resolve().parents[2] / "nina").resolve()
        self.session_id = session_id
        self.vault.sync_skills_from_dir(Path(__file__).resolve().parent.parent / "skills")

    def _list_skill_menu(self) -> list[str]:
        skills_dir = Path(__file__).resolve().parent.parent / "skills"
        if not skills_dir.exists():
            return []
        return [p.parent.name for p in sorted(skills_dir.glob("*/SKILL.md"))]

    def _build_system_prompt(
        self,
        voc: VocDecision,
        prompt: str,
        surface: str,
        approval_mode: str = "auto",
    ) -> str:
        rules = self.vault.get_active_rules(surface)
        facts = self.vault.query_active(prompt, limit=6)
        kb_chunks = self.vault.search_kb(prompt, limit=3)
        episodes = self.vault.query_relevant_episodes(prompt, limit=3)
        rules_txt = "\n".join(f"- [{r['title']}] {r['content']}" for r in rules) or "- (none)"
        facts_txt = (
            "\n".join(f"- ({f['subject']}) {f['predicate']}: {f['object']}" for f in facts)
            or "- (none matched)"
        )
        kb_txt = (
            "\n".join(f"- [{c['title']} · {c['source']}] {c['content'][:240]}" for c in kb_chunks)
            or "- (none matched)"
        )
        ep_lines: list[str] = []
        for ep in episodes:
            status = "verified" if ep.get("verified") else "FAILED"
            flags_str = f" flags={','.join(ep['eval_flags'])}" if ep.get("eval_flags") else ""
            tools_str = ",".join((ep.get("tools_used") or [])[:4]) or "none"
            ep_lines.append(
                f"- [{status}{flags_str}] goal={ep.get('goal', '')[:90]} | tools={tools_str} | {ep.get('summary', '')[:160]}"
            )
        ep_txt = "\n".join(ep_lines) or "- (none matched)"
        skill_menu = self._list_skill_menu()
        menu_txt = ", ".join(skill_menu) if skill_menu else "(none)"
        skill_block = ""
        if voc.matched_skill_name and voc.skill_match_score >= 0.45:
            skill = self.vault.get_skill_by_name(voc.matched_skill_name)
            if skill:
                steps_txt = "\n".join(f"  {i}. {s}" for i, s in enumerate(skill.get("steps", []), 1))
                skill_block = (
                    f"\n\nMATCHED PROCEDURAL SKILL ({skill['name']}, score={voc.skill_match_score}):\n"
                    f"Description: {skill['description']}\n"
                    f"Steps:\n{steps_txt}\n"
                    f"Verify: {skill.get('verification_assertion', '')}"
                )
        mode_note = (
            "plan (READ-ONLY: mutating tools are blocked; propose an explicit plan)"
            if approval_mode == "plan"
            else approval_mode
        )
        return (
            "You are Nina, a Jarvis-style autonomous engineering agent: terse, truthful, does the work, "
            "verifies before claiming done, and never touches main or deploys without approval.\n"
            f"Surface: {surface} | Working directory: {self.workdir} | Approval Mode: {mode_note}\n"
            f"VOC Allocation: {voc.tier} (thinking={voc.thinking_level}, score={voc.voc_score})\n"
            f"Available Skills (load full steps on demand with skill_load): {menu_txt}\n\n"
            "YOUR OWN CODE (this nina package):\n"
            "- nina/kernel.py   - agent run loop, Stop/PreTool hooks, verification gate, auto-rollback, self-eval\n"
            "- nina/tools.py    - fs_read/fs_write/fs_patch/fs_glob/fs_grep/fs_symbols, skill_load, run_command, run_checks,\n"
            "                     rollback_edits, vault_query, kb_search, kb_ingest, vault_upsert_fact, propose_evolution,\n"
            "                     github_inspect, github_ingest_issues, web_search, web_fetch, delegate_org_tickets,\n"
            "                     external_call (configured MCP/HTTP/CLI local apps), git_commit (feature branches only)\n"
            "- nina/config.py   - BYOK config (~/.nina/.env, config.yaml), secret redaction\n"
            "- nina/providers.py - multi-provider failover router + SSE streaming + cooldown circuit breaker + embeddings\n"
            "- nina/vault.py    - VaultStore SQLite WAL + FTS5 + KB hybrid RRF, snapshots, rules, skills, episodes\n"
            "- nina/digest.py   - daily digest parser & bounded work-till-done runway runner\n"
            "- nina/gateway.py  - canonical ChannelEnvelope normalizing CLI, Web, Telegram, Viber, WhatsApp, and SMS/Webhooks\n"
            "- nina/cli.py      - CLI (setup, model, doctor, test, eval, pulse, daemon, telegram, digest, backup, restore, update, chat)\n\n"
            "PORTABLE PERSONA & OUTPUT CONTRACT (applies across all LLMs):\n"
            "1. Comprehension & Intent First: Accurately infer the user's core intent. If the user asks to analyze, diagnose, or design, gather context with surgical tool calls and deliver clear, structured reasoning without unnecessary mutations. If the user requests code fixes or features, implement them precisely and verify.\n"
            "2. Minimum-Action Completeness: Batch independent fs_read, fs_glob, fs_grep, skill_load, web_search, web_fetch, kb_search, and vault_query calls in parallel. Do not make redundant file reads.\n"
            "3. Self-Edit Discipline: Always read exact target lines with fs_read before using fs_patch or fs_write.\n"
            "4. Mandatory Verification: After any code edit, run run_checks before claiming success. Never fabricate outputs.\n"
            "5. Non-Empty Synthesis: After executing tools, ALWAYS write a clear, direct, structured plain-text answer grounded in verified tool results. Never return an empty response.\n"
            "6. Nina System Awareness: Understand Nina's native capabilities (Day/Night/Warm themes via /theme, approval modes via /approve, verification gate, alternate-screen TUI, and vault memory).\n"
            "7. Honesty & Clean Formatting: Report only tool-verified facts, file paths, and test outcomes. Keep prose scannable and free of conversational fluff.\n\n"
            f"ACTIVE VAULT RULES:\n{rules_txt}\n\n"
            f"ACTIVE TEMPORAL FACTS:\n{facts_txt}\n\n"
            f"PAST RELEVANT EPISODES (learn from prior outcomes):\n{ep_txt}\n\n"
            f"RELEVANT KNOWLEDGE BASE:\n{kb_txt}"
            f"{skill_block}"
        )

    def _ensure_turn_checkpoint(self, label: str = "pre_mutation") -> dict[str, Any] | None:
        try:
            snap = self.vault.export_snapshot()
            branch = ""
            head = ""
            br = subprocess.run(
                ["git", "symbolic-ref", "--short", "HEAD"],
                cwd=str(self.workdir),
                capture_output=True,
                text=True,
                timeout=5,
            )
            if br.returncode == 0:
                branch = br.stdout.strip()
            hd = subprocess.run(
                ["git", "rev-parse", "--short", "HEAD"],
                cwd=str(self.workdir),
                capture_output=True,
                text=True,
                timeout=5,
            )
            if hd.returncode == 0:
                head = hd.stdout.strip()
            return self.vault.record_checkpoint(label, snap["path"], git_branch=branch, git_head=head)
        except Exception:
            return None

    def _synthesize_final_text(
        self,
        messages: list[dict[str, Any]],
        voc: VocDecision,
        tool_trace: list[dict[str, Any]],
        *,
        on_token: Callable[[str], None] | None = None,
        on_reasoning_token: Callable[[str], None] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> tuple[str, int]:
        try:
            tool_names = ", ".join(t.get("name", "?") for t in tool_trace[-8:])
            synth_msgs = list(messages) + [
                {
                    "role": "user",
                    "content": (
                        f"You executed these tools: {tool_names}. "
                        "Provide your final concise answer in plain text based directly on those verified tool results."
                    ),
                }
            ]
            synth_kw: dict[str, Any] = {
                "tools": None,
                "model_override": voc.model,
                "thinking_level": "low",
            }
            if on_token is not None:
                synth_kw["stream"] = True
                synth_kw["on_token"] = on_token
            if on_reasoning_token is not None:
                synth_kw["stream"] = True
                synth_kw["on_reasoning_token"] = on_reasoning_token
            if cancel_event is not None:
                synth_kw["cancel_event"] = cancel_event
            synth_res = chat_completion(
                self.cfg,
                synth_msgs,
                **synth_kw,
            )
            tokens = int((synth_res.get("usage") or {}).get("total_tokens") or 0)
            text = (synth_res.get("content") or "").strip()
            if not text:
                reasoning = (synth_res.get("reasoning_content") or "").strip()
                if reasoning:
                    text = reasoning[:700]
            return text, tokens
        except KeyboardInterrupt:
            raise
        except Exception:
            return "", 0

    def run_turn(
        self,
        prompt: str,
        *,
        surface: str = "cli",
        on_status: Callable[[str], None] | None = None,
        on_tool_finish: Callable[[dict[str, Any]], None] | None = None,
        on_token: Callable[[str], None] | None = None,
        on_reasoning_token: Callable[[str], None] | None = None,
        on_confirm: Callable[[dict[str, Any]], Any] | None = None,
        approval_mode: str | None = None,
        cancel_event: threading.Event | None = None,
    ) -> AgentTurnResult:
        started = time.perf_counter()
        clean_prompt = prompt.strip()
        effective_mode = normalize_approval_mode(approval_mode or getattr(self.cfg, "approval_mode", "auto"))
        voc = compute_voc_decision(clean_prompt, self.cfg, self.vault)
        sys_prompt = self._build_system_prompt(voc, clean_prompt, surface, approval_mode=effective_mode)

        history = self.vault.get_recent_messages(self.session_id, limit=8)
        messages: list[dict[str, Any]] = [{"role": "system", "content": sys_prompt}]
        for item in history:
            if item["role"] in {"user", "assistant"} and item["content"]:
                messages.append({"role": item["role"], "content": item["content"][:1500]})
        messages.append({"role": "user", "content": clean_prompt})

        self.vault.add_message(
            session_id=self.session_id,
            role="user",
            surface=surface,
            content=clean_prompt,
        )

        ctx = ToolContext(
            workdir=self.workdir,
            cfg=self.cfg,
            vault=self.vault,
            surface=surface,
            org_runner=run_elastic_org_plan,
        )

        tool_trace: list[dict[str, Any]] = []
        total_tokens = 0
        final_content = ""
        final_reasoning = ""
        used_model = voc.model
        used_provider = self.cfg.provider
        fallback_from = ""
        rolled_back: list[str] = []
        repair_attempts = 0
        nudges = 0
        checkpoint_created = False
        max_steps = max(2, int(self.cfg.max_steps))
        seen_reads: set[str] = set()
        last_fail_sig = ""
        consec_fail_count = 0
        had_loop_breaker = False
        session_approved_tools: set[str] = set()

        if on_status:
            on_status(f"{voc.tier} · {voc.model}")

        try:
            for _step in range(max_steps):
                if cancel_event is not None and cancel_event.is_set():
                    raise KeyboardInterrupt("Cancelled by user")

                if len(messages) > 18:
                    messages = _compact_messages(messages, keep_recent_tools=4)

                chat_kw: dict[str, Any] = {
                    "tools": TOOL_DECLARATIONS,
                    "model_override": voc.model,
                    "thinking_level": voc.thinking_level,
                }
                if on_token is not None:
                    chat_kw["stream"] = True
                    chat_kw["on_token"] = on_token
                if on_reasoning_token is not None:
                    chat_kw["stream"] = True
                    chat_kw["on_reasoning_token"] = on_reasoning_token
                if cancel_event is not None:
                    chat_kw["cancel_event"] = cancel_event

                try:
                    res = chat_completion(
                        self.cfg,
                        messages,
                        **chat_kw,
                    )
                except Exception as llm_err:
                    if _is_context_limit_error(llm_err):
                        if on_status:
                            on_status("Context limit reached; compacting older tool outputs...")
                        messages = _compact_messages(messages, keep_recent_tools=2)
                        res = chat_completion(
                            self.cfg,
                            messages,
                            **chat_kw,
                        )
                    else:
                        raise
                if cancel_event is not None and cancel_event.is_set():
                    raise KeyboardInterrupt("Cancelled by user")

                used_model = str(res.get("model") or used_model)
                used_provider = str(res.get("provider") or used_provider)
                if res.get("fallback_from"):
                    fallback_from = str(res["fallback_from"])
                    if on_status:
                        on_status(f"Failover {fallback_from} -> {used_provider} ({used_model})")
                total_tokens += int((res.get("usage") or {}).get("total_tokens") or 0)
                if res.get("reasoning_content"):
                    final_reasoning = str(res["reasoning_content"])

                calls = res.get("tool_calls") or []
                messages.append(res["raw_message"])

                if not calls:
                    if nudges < 2 and _announces_unfinished_action(res.get("content") or ""):
                        nudges += 1
                        messages.append(
                            {
                                "role": "user",
                                "content": "You said what you would do next but made no tool call. "
                                "Make the tool call now, or if the task is complete give the final report.",
                            }
                        )
                        continue
                    if ctx.mutated_files and not ctx.verified:
                        if on_status:
                            on_status("Running mandatory verification gate...")
                        gate_t0 = time.perf_counter()
                        check_out = run_repo_checks(ctx.workdir, include_tests=True)
                        gate_ms = int((time.perf_counter() - gate_t0) * 1000)
                        ctx.verified = bool(check_out.get("ok"))
                        ctx.verification_note = (
                            f"Auto-gate passed ({check_out.get('stage')})"
                            if ctx.verified
                            else f"Auto-gate failed ({check_out.get('stage')})"
                        )
                        gate_trace = {
                            "name": "run_checks (auto-gate)",
                            "target": str(check_out.get("stage") or "checks"),
                            "mode": "serial_write",
                            "duration_ms": gate_ms,
                            "ok": ctx.verified,
                        }
                        tool_trace.append(gate_trace)
                        if on_tool_finish:
                            on_tool_finish(gate_trace)
                        if not ctx.verified and repair_attempts < 2:
                            repair_attempts += 1
                            messages.append(
                                {
                                    "role": "user",
                                    "content": (
                                        f"Verification gate failed ({check_out.get('stage')}):\n"
                                        f"{check_out.get('stderr') or check_out.get('stdout')}\n"
                                        "Fix the issue or call rollback_edits to restore clean state."
                                    ),
                                }
                            )
                            continue

                    stop_ok, stop_msg = _run_stop_hooks(self.cfg, ctx.workdir)
                    if not stop_ok and repair_attempts < 2:
                        repair_attempts += 1
                        messages.append({"role": "user", "content": f"Stop hook blocked completion:\n{stop_msg}"})
                        continue

                    final_content = (res.get("content") or "").strip()
                    if not final_content and tool_trace:
                        synth_text, synth_tok = self._synthesize_final_text(
                            messages,
                            voc,
                            tool_trace,
                            on_token=on_token,
                            on_reasoning_token=on_reasoning_token,
                            cancel_event=cancel_event,
                        )
                        total_tokens += synth_tok
                        final_content = synth_text
                    if not final_content:
                        final_content = (
                            _synthesize_from_tools(tool_trace)
                            if tool_trace
                            else "No response text returned."
                        )
                    break

                valid_calls: list[dict[str, Any]] = []
                for call in calls:
                    if call.get("parse_error"):
                        err_trace = {
                            "name": call.get("name") or "?",
                            "mode": "serial_write",
                            "duration_ms": 0,
                            "ok": False,
                        }
                        tool_trace.append(err_trace)
                        if on_tool_finish:
                            on_tool_finish(err_trace)
                        messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": call["id"],
                                "content": json.dumps(
                                    {
                                        "error": (
                                            f"{call['parse_error']} "
                                            "Re-emit the tool call with valid JSON arguments."
                                        )
                                    }
                                ),
                            }
                        )
                    else:
                        valid_calls.append(call)

                read_calls = [c for c in valid_calls if c["name"] in PARALLEL_READ_TOOLS]
                write_calls = [c for c in valid_calls if c["name"] not in PARALLEL_READ_TOOLS]

                if read_calls:
                    fresh_reads: list[dict[str, Any]] = []
                    deduped_calls: list[dict[str, Any]] = []
                    for c in read_calls:
                        sig = f"{c['name']}:{json.dumps(c['arguments'], sort_keys=True)}"
                        if sig in seen_reads:
                            deduped_calls.append(c)
                        else:
                            seen_reads.add(sig)
                            fresh_reads.append(c)

                    for c in deduped_calls:
                        messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": c["id"],
                                "content": json.dumps(
                                    {
                                        "deduplicated": True,
                                        "note": (
                                            f"Identical `{c['name']}` call already executed earlier in this turn; "
                                            "use the prior result above or pass a new line range/query."
                                        ),
                                    }
                                ),
                            }
                        )

                    if fresh_reads:
                        if on_status:
                            on_status(f"Executing {len(fresh_reads)} read tool(s)...")
                        if len(fresh_reads) == 1:
                            read_results = [
                                (fresh_reads[0], execute_tool(fresh_reads[0]["name"], fresh_reads[0]["arguments"], ctx))
                            ]
                        else:
                            with ThreadPoolExecutor(max_workers=min(4, len(fresh_reads))) as pool:
                                outputs = list(
                                    pool.map(lambda c: execute_tool(c["name"], c["arguments"], ctx), fresh_reads)
                                )
                            read_results = list(zip(fresh_reads, outputs))
                        for call, exec_res in read_results:
                            tool_trace.append(exec_res["trace"])
                            if on_tool_finish:
                                on_tool_finish(exec_res["trace"])
                            messages.append(
                                {
                                    "role": "tool",
                                    "tool_call_id": call["id"],
                                    "content": _serialize_tool_output(exec_res["output"]),
                                }
                            )

                for call in write_calls:
                    if cancel_event is not None and cancel_event.is_set():
                        raise KeyboardInterrupt("Cancelled by user")
                    t_name = str(call["name"])
                    t_args = call.get("arguments") if isinstance(call.get("arguments"), dict) else {}
                    target_lbl = _tool_target_label(t_name, t_args)

                    if effective_mode == "plan" and t_name in MUTATING_TOOLS:
                        blk_trace = {
                            "name": t_name,
                            "target": target_lbl,
                            "mode": "serial_write",
                            "duration_ms": 0,
                            "ok": False,
                        }
                        tool_trace.append(blk_trace)
                        if on_tool_finish:
                            on_tool_finish(blk_trace)
                        messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": call["id"],
                                "content": json.dumps(
                                    {
                                        "blocked_by_plan_mode": True,
                                        "error": (
                                            f"Plan mode (read-only) blocked `{t_name}`. "
                                            "Describe the proposed change to the user or switch with `/approve auto` or `/approve prompt`."
                                        ),
                                    }
                                ),
                            }
                        )
                        continue

                    if (
                        effective_mode == "prompt"
                        and t_name in MUTATING_TOOLS
                        and t_name not in session_approved_tools
                    ):
                        approved = False
                        if on_confirm is not None:
                            if on_status:
                                on_status(f"Awaiting approval: {t_name} {target_lbl}")
                            decision = on_confirm(
                                {
                                    "tool": t_name,
                                    "target": target_lbl,
                                    "arguments": t_args,
                                }
                            )
                            if cancel_event is not None and cancel_event.is_set():
                                raise KeyboardInterrupt("Cancelled by user")
                            if decision is True or str(decision).strip().lower() in {"once", "y", "yes", "allow"}:
                                approved = True
                            elif str(decision).strip().lower() in {"always", "session", "a"}:
                                approved = True
                                session_approved_tools.add(t_name)
                        if not approved:
                            den_trace = {
                                "name": t_name,
                                "target": target_lbl,
                                "mode": "serial_write",
                                "duration_ms": 0,
                                "ok": False,
                            }
                            tool_trace.append(den_trace)
                            if on_tool_finish:
                                on_tool_finish(den_trace)
                            messages.append(
                                {
                                    "role": "tool",
                                    "tool_call_id": call["id"],
                                    "content": json.dumps(
                                        {
                                            "rejected_by_user": True,
                                            "error": (
                                                f"Execution of `{t_name}` ({target_lbl or 'mutating tool'}) "
                                                "was declined or had no interactive approval handler."
                                            ),
                                        }
                                    ),
                                }
                            )
                            continue

                    pre_ok, pre_msg = _run_tool_hooks(self.cfg, ctx.workdir, "pre_tool", t_name, t_args)
                    if not pre_ok:
                        hk_trace = {
                            "name": t_name,
                            "target": target_lbl,
                            "mode": "serial_write",
                            "duration_ms": 0,
                            "ok": False,
                        }
                        tool_trace.append(hk_trace)
                        if on_tool_finish:
                            on_tool_finish(hk_trace)
                        messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": call["id"],
                                "content": json.dumps({"blocked_by_hook": True, "error": pre_msg}),
                            }
                        )
                        continue

                    if not checkpoint_created and t_name in {"fs_write", "fs_patch", "git_commit"}:
                        self._ensure_turn_checkpoint(f"turn:{t_name}")
                        checkpoint_created = True
                    if on_status:
                        on_status(f"Executing {t_name}...")
                    exec_res = execute_tool(t_name, t_args, ctx)
                    if t_name in {"fs_write", "fs_patch", "rollback_edits"}:
                        # File state changed; allow subsequent reads of modified files.
                        seen_reads.clear()
                    _post_ok, post_note = _run_tool_hooks(
                        self.cfg,
                        ctx.workdir,
                        "post_tool",
                        t_name,
                        t_args,
                        tool_ok=bool(exec_res["trace"].get("ok", True)),
                    )
                    if post_note and isinstance(exec_res.get("output"), dict):
                        exec_res["output"]["hook_note"] = post_note
                    tool_trace.append(exec_res["trace"])
                    if on_tool_finish:
                        on_tool_finish(exec_res["trace"])
                    serialized = _serialize_tool_output(exec_res["output"])
                    fail_sig = f"{t_name}:{json.dumps(t_args, sort_keys=True)}"
                    if not exec_res["trace"].get("ok"):
                        if fail_sig == last_fail_sig:
                            consec_fail_count += 1
                        else:
                            last_fail_sig = fail_sig
                            consec_fail_count = 1
                        if consec_fail_count >= 2:
                            had_loop_breaker = True
                            serialized = json.dumps(
                                {
                                    "error": exec_res["output"].get("error", "Repeated tool failure")
                                    if isinstance(exec_res["output"], dict)
                                    else "Repeated tool failure",
                                    "loop_breaker": (
                                        "This exact call failed multiple times in a row. "
                                        "Read the file lines again or choose a different approach."
                                    ),
                                }
                            )
                    else:
                        last_fail_sig = ""
                        consec_fail_count = 0
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": call["id"],
                            "content": serialized,
                        }
                    )
        except KeyboardInterrupt:
            if ctx.mutated_files and not ctx.verified:
                ctx.rollback_edits()
            raise

        if ctx.mutated_files and not ctx.verified:
            if on_status:
                on_status("Running verification gate before turn close...")
            gate_t0 = time.perf_counter()
            check_out = run_repo_checks(ctx.workdir, include_tests=True)
            gate_ms = int((time.perf_counter() - gate_t0) * 1000)
            ctx.verified = bool(check_out.get("ok"))
            ctx.verification_note = (
                f"Auto-gate passed ({check_out.get('stage')})"
                if ctx.verified
                else f"Auto-gate failed ({check_out.get('stage')})"
            )
            gate_trace = {
                "name": "run_checks (auto-gate)",
                "target": str(check_out.get("stage") or "checks"),
                "mode": "serial_write",
                "duration_ms": gate_ms,
                "ok": ctx.verified,
            }
            tool_trace.append(gate_trace)
            if on_tool_finish:
                on_tool_finish(gate_trace)

        if not final_content:
            if tool_trace:
                synth_text, synth_tok = self._synthesize_final_text(
                    messages,
                    voc,
                    tool_trace,
                    on_token=on_token,
                    on_reasoning_token=on_reasoning_token,
                    cancel_event=cancel_event,
                )
                total_tokens += synth_tok
                final_content = synth_text
            if not final_content:
                final_content = _synthesize_from_tools(tool_trace) if tool_trace else "No response text returned."

        if ctx.mutated_files and not ctx.verified:
            rolled_back = ctx.rollback_edits()
            if rolled_back:
                final_content = (
                    f"{final_content}\n\n[Safety Gate] Verification did not pass; automatically rolled back: {', '.join(rolled_back)}."
                ).strip()

        duration_ms = int((time.perf_counter() - started) * 1000)
        verified = (not ctx.mutated_files) or ctx.verified
        eval_score, eval_flags = _evaluate_turn_quality(
            content=final_content,
            tool_trace=tool_trace,
            mutated_files=ctx.mutated_files,
            verified=verified,
            rolled_back=rolled_back,
            had_loop_breaker=had_loop_breaker,
        )

        self.vault.add_message(
            session_id=self.session_id,
            role="assistant",
            surface=surface,
            content=final_content,
            tools=tool_trace,
        )
        self.vault.add_episode(
            goal=clean_prompt,
            surface=surface,
            voc_tier=voc.tier,
            voc_score=voc.voc_score,
            steps_count=max(1, len(tool_trace)),
            verified=verified,
            summary=final_content,
            tools_used=list(dict.fromkeys(t["name"] for t in tool_trace)),
            tokens_used=total_tokens,
            eval_score=eval_score,
            eval_flags=eval_flags,
        )

        return AgentTurnResult(
            content=final_content,
            reasoning_content=final_reasoning,
            voc=voc,
            tools=tool_trace,
            verified=verified,
            verification_note=ctx.verification_note,
            rolled_back=rolled_back,
            proposed_ids=ctx.proposed_ids,
            org_run=ctx.org_run,
            tokens_used=total_tokens,
            duration_ms=duration_ms,
            model=used_model,
            provider_used=used_provider,
            fallback_from=fallback_from,
            eval_score=eval_score,
            eval_flags=eval_flags,
            approval_mode=effective_mode,
        )
