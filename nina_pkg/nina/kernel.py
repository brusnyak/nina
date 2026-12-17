"""Standalone Python Agentic Kernel with parallel reads, verification gate, and auto-rollback."""
from __future__ import annotations

import json
import shlex
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .config import NinaConfig
from .org import run_elastic_org_plan
from .providers import chat_completion
from .tools import (
    PARALLEL_READ_TOOLS,
    TOOL_DECLARATIONS,
    ToolContext,
    execute_tool,
    run_repo_checks,
)
from .vault import NinaVault
from .voc import VocDecision, compute_voc_decision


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
        lines.append(f"- {name} ({status})")
    summary = [
        f"Done - {read_count} read(s), {write_count} write(s).",
        "",
    ]
    summary.extend(lines)
    return "\n".join(summary)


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
            self.workdir = (Path(__file__).resolve().parent.parent / "nina").resolve()
        self.session_id = session_id
        self.vault.sync_skills_from_dir(Path(__file__).resolve().parent / "skills")

    def _list_skill_menu(self) -> list[str]:
        skills_dir = Path(__file__).resolve().parent / "skills"
        if not skills_dir.exists():
            return []
        return [p.parent.name for p in sorted(skills_dir.glob("*/SKILL.md"))]

    def _build_system_prompt(self, voc: VocDecision, prompt: str, surface: str) -> str:
        rules = self.vault.get_active_rules(surface)
        facts = self.vault.query_active(prompt, limit=6)
        kb_chunks = self.vault.search_kb(prompt, limit=3)
        rules_txt = "\n".join(f"- [{r['title']}] {r['content']}" for r in rules) or "- (none)"
        facts_txt = (
            "\n".join(f"- ({f['subject']}) {f['predicate']}: {f['object']}" for f in facts)
            or "- (none matched)"
        )
        kb_txt = (
            "\n".join(f"- [{c['title']} · {c['source']}] {c['content'][:240]}" for c in kb_chunks)
            or "- (none matched)"
        )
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
        return (
            "You are Nina, a Jarvis-style autonomous engineering agent: terse, truthful, does the work, "
            "verifies before claiming done, and never touches main or deploys without approval.\n"
            f"Surface: {surface} | Working directory: {self.workdir}\n"
            f"VOC Allocation: {voc.tier} (thinking={voc.thinking_level}, score={voc.voc_score})\n"
            f"Available Skills (load full steps on demand with skill_load): {menu_txt}\n\n"
            "YOUR OWN CODE (this nina package):\n"
            "- nina/kernel.py   - agent run loop, Stop hooks, verification gate, auto-rollback\n"
            "- nina/tools.py    - fs_read/fs_write/fs_patch/fs_glob/fs_grep/fs_symbols, skill_load, run_command, run_checks,\n"
            "                     rollback_edits, vault_query, kb_search, kb_ingest, vault_upsert_fact, propose_evolution,\n"
            "                     github_inspect, github_ingest_issues, web_search, web_fetch, delegate_org_tickets,\n"
            "                     external_call (configured MCP/HTTP/CLI local apps), git_commit (feature branches only)\n"
            "- nina/config.py   - BYOK config (~/.nina/.env, config.yaml), secret redaction\n"
            "- nina/providers.py - multi-provider failover router + cooldown circuit breaker + embeddings\n"
            "- nina/vault.py    - VaultStore SQLite WAL + FTS5 + KB hybrid RRF, snapshots, rules, skills, episodes\n"
            "- nina/digest.py   - daily digest parser & bounded work-till-done runway runner\n"
            "- nina/gateway.py  - canonical ChannelEnvelope normalizing CLI, Web, Telegram, Viber, WhatsApp, and SMS/Webhooks\n"
            "- nina/cli.py      - CLI (setup, model, doctor, test, pulse, daemon, telegram, digest, backup, restore, update, chat)\n\n"
            "PORTABLE PERSONA & OUTPUT CONTRACT (applies across all LLMs):\n"
            "1. Comprehension & Intent First: Accurately infer the user's core intent. If the user asks to analyze, diagnose, or design, gather context with surgical tool calls and deliver clear, structured reasoning without unnecessary mutations. If the user requests code fixes or features, implement them precisely and verify.\n"
            "2. Minimum-Action Completeness: Batch independent fs_read, fs_glob, fs_grep, skill_load, web_search, web_fetch, kb_search, and vault_query calls in parallel. Do not make redundant file reads.\n"
            "3. Self-Edit Discipline: Always read exact target lines with fs_read before using fs_patch or fs_write.\n"
            "4. Mandatory Verification: After any code edit, run run_checks before claiming success. Never fabricate outputs.\n"
            "5. Non-Empty Synthesis: After executing tools, ALWAYS write a clear, direct, structured plain-text answer grounded in verified tool results. Never return an empty response.\n"
            "6. Nina System Awareness: Understand Nina's native capabilities (Day/Night/Warm themes via /theme, verification gate, alternate-screen TUI, and vault memory).\n"
            "7. Honesty & Clean Formatting: Report only tool-verified facts, file paths, and test outcomes. Keep prose scannable and free of conversational fluff.\n\n"
            f"ACTIVE VAULT RULES:\n{rules_txt}\n\n"
            f"ACTIVE TEMPORAL FACTS:\n{facts_txt}\n\n"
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
            synth_res = chat_completion(
                self.cfg,
                synth_msgs,
                tools=None,
                model_override=voc.model,
                thinking_level="low",
            )
            tokens = int((synth_res.get("usage") or {}).get("total_tokens") or 0)
            text = (synth_res.get("content") or "").strip()
            if not text:
                reasoning = (synth_res.get("reasoning_content") or "").strip()
                if reasoning:
                    text = reasoning[:700]
            return text, tokens
        except Exception:
            return "", 0

    def run_turn(
        self,
        prompt: str,
        *,
        surface: str = "cli",
        on_status: Callable[[str], None] | None = None,
        on_tool_finish: Callable[[dict[str, Any]], None] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> AgentTurnResult:
        started = time.perf_counter()
        clean_prompt = prompt.strip()
        voc = compute_voc_decision(clean_prompt, self.cfg, self.vault)
        sys_prompt = self._build_system_prompt(voc, clean_prompt, surface)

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
        checkpoint_created = False
        max_steps = max(2, int(self.cfg.max_steps))
        seen_reads: set[str] = set()

        if on_status:
            on_status(f"{voc.tier} · {voc.model}")

        try:
            for _step in range(max_steps):
                if cancel_event is not None and cancel_event.is_set():
                    raise KeyboardInterrupt("Cancelled by user")

                res = chat_completion(
                    self.cfg,
                    messages,
                    tools=TOOL_DECLARATIONS,
                    model_override=voc.model,
                    thinking_level=voc.thinking_level,
                )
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
                        synth_text, synth_tok = self._synthesize_final_text(messages, voc, tool_trace)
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
                    if not checkpoint_created and call["name"] in {"fs_write", "fs_patch", "git_commit"}:
                        self._ensure_turn_checkpoint(f"turn:{call['name']}")
                        checkpoint_created = True
                    if on_status:
                        on_status(f"Executing {call['name']}...")
                    exec_res = execute_tool(call["name"], call["arguments"], ctx)
                    if call["name"] in {"fs_write", "fs_patch", "rollback_edits"}:
                        # File state changed; allow subsequent reads of modified files.
                        seen_reads.clear()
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
                synth_text, synth_tok = self._synthesize_final_text(messages, voc, tool_trace)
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
        )
