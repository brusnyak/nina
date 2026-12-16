"""Standalone Python Agentic Kernel with parallel reads, verification gate, and auto-rollback."""
from __future__ import annotations

import json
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
        # Default workdir: explicit arg > configured workdir > NINA_WORKDIR env >
        # CWD (if not home) > Nina package dir (so fs_glob finds nina's own code).
        default_wd = cfg.resolved_workdir()
        if workdir is not None:
            self.workdir = workdir.resolve()
        elif default_wd != Path.home().resolve():
            self.workdir = default_wd
        else:
            self.workdir = (Path(__file__).resolve().parent.parent / "nina").resolve()
        self.session_id = session_id

    def _build_system_prompt(self, voc: VocDecision, prompt: str, surface: str) -> str:
        rules = self.vault.get_active_rules(surface)
        facts = self.vault.query_active(prompt, limit=6)
        rules_txt = "\n".join(f"- [{r['title']}] {r['content']}" for r in rules) or "- (none)"
        facts_txt = (
            "\n".join(f"- ({f['subject']}) {f['predicate']}: {f['object']}" for f in facts)
            or "- (none matched)"
        )
        return (
            f"You are Nina, a standalone Python autonomous engineering agent.\n"
            f"Surface: {surface} | Working directory: {self.workdir}\n"
            f"VOC Allocation: {voc.tier} (thinking={voc.thinking_level}, score={voc.voc_score})\n\n"
            "YOUR OWN CODE (this nina package):\n"
            "- nina/kernel.py   — agent run loop, tool orchestration, verification gate, auto-rollback\n"
            "- nina/tools.py    — fs_read/fs_write/fs_patch/fs_glob/fs_grep, run_command, run_checks,\n"
            "                     rollback_edits, vault_query, vault_upsert_fact, propose_evolution,\n"
            "                     github_inspect, web_search, web_fetch, delegate_org_tickets\n"
            "- nina/config.py   — BYOK config (~/.nina/.env, config.yaml), secret redaction\n"
            "- nina/providers.py — multi-provider chat (NVIDIA NIM, Gemini, OpenRouter, OpenAI-compatible)\n"
            "- nina/vault.py    — SQLite + FTS5 temporal knowledge, rules, skills, episodes\n"
            "- nina/updater.py  — seamless self-update via pipx from git/PyPI\n"
            "- nina/cli.py      — CLI (setup, model, doctor, test, pulse, daemon, telegram, update, chat)\n"
            "- nina/daemon.py   — proactive EVI watcher daemon\n"
            "- nina/telegram_bridge.py — Telegram Bot API bridge\n"
            "- nina/bridge.py   — JSON CLI bridge for external dashboards\n"
            "- nina/voc.py      — VOC metareasoning router\n"
            "- nina/org.py      — Elastic Budgeted Org delegation with reviewer gate\n"
            "\n"
            "CORE OPERATING PRINCIPLES:\n"
            "1. Minimum-Action Completeness: Batch independent fs_read, fs_glob, fs_grep, web_search, web_fetch, and vault_query calls in parallel.\n"
            "2. Self-Edit Discipline: Always read target lines with fs_read before fs_patch or fs_write.\n"
            "3. Mandatory Verification: After any code edit, run run_checks before claiming success. Never fabricate outputs.\n"
            "4. Answer After Tools: Once tool results return, synthesize your final answer. Do not keep calling tools when you already have the information needed.\n"
            "5. Elastic Org: Operate solo by default; invoke delegate_org_tickets only when multi-role execution adds value.\n"
            "6. Honesty & Clean Formatting: Report only tool-verified facts, file paths, and test outcomes. Use plain ASCII punctuation (- instead of em-dashes or non-breaking hyphens) and keep replies concise without noisy header clutter.\n\n"
            f"ACTIVE VAULT RULES:\n{rules_txt}\n\n"
            f"ACTIVE TEMPORAL FACTS:\n{facts_txt}"
        )

    def run_turn(
        self,
        prompt: str,
        *,
        surface: str = "cli",
        on_status: Callable[[str], None] | None = None,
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
        rolled_back: list[str] = []
        repair_attempts = 0
        max_steps = max(2, int(self.cfg.max_steps))

        if on_status:
            on_status(f"{voc.tier} · {voc.model}")

        try:
            for _step in range(max_steps):
                res = chat_completion(
                    self.cfg,
                    messages,
                    tools=TOOL_DECLARATIONS,
                    model_override=voc.model,
                    thinking_level=voc.thinking_level,
                )
                used_model = str(res.get("model") or used_model)
                total_tokens += int((res.get("usage") or {}).get("total_tokens") or 0)
                if res.get("reasoning_content"):
                    final_reasoning = str(res["reasoning_content"])

                calls = res.get("tool_calls") or []
                if not calls:
                    # Mandatory verification gate if files were mutated and not yet verified
                    if ctx.mutated_files and not ctx.verified:
                        if on_status:
                            on_status("Running mandatory verification gate...")
                        check_out = run_repo_checks(ctx.workdir, include_tests=True)
                        ctx.verified = bool(check_out.get("ok"))
                        ctx.verification_note = (
                            f"Auto-gate passed ({check_out.get('stage')})"
                            if ctx.verified
                            else f"Auto-gate failed ({check_out.get('stage')})"
                        )
                        tool_trace.append(
                            {
                                "name": "run_checks (auto-gate)",
                                "mode": "serial_write",
                                "duration_ms": 0,
                                "ok": ctx.verified,
                            }
                        )
                        if not ctx.verified and repair_attempts < 2:
                            repair_attempts += 1
                            messages.append(res["raw_message"])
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
                    final_content = (res.get("content") or "").strip()
                    break

                messages.append(res["raw_message"])
                read_calls = [c for c in calls if c["name"] in PARALLEL_READ_TOOLS]
                write_calls = [c for c in calls if c["name"] not in PARALLEL_READ_TOOLS]

                if read_calls:
                    if on_status:
                        on_status(f"Executing {len(read_calls)} read tool(s)...")
                    if len(read_calls) == 1:
                        read_results = [(read_calls[0], execute_tool(read_calls[0]["name"], read_calls[0]["arguments"], ctx))]
                    else:
                        with ThreadPoolExecutor(max_workers=min(4, len(read_calls))) as pool:
                            outputs = list(pool.map(lambda c: execute_tool(c["name"], c["arguments"], ctx), read_calls))
                        read_results = list(zip(read_calls, outputs))
                    for call, exec_res in read_results:
                        tool_trace.append(exec_res["trace"])
                        messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": call["id"],
                                "content": json.dumps(exec_res["output"])[:6000],
                            }
                        )

                for call in write_calls:
                    if on_status:
                        on_status(f"Executing {call['name']}...")
                    exec_res = execute_tool(call["name"], call["arguments"], ctx)
                    tool_trace.append(exec_res["trace"])
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": call["id"],
                            "content": json.dumps(exec_res["output"])[:6000],
                        }
                    )

                # Synthesize a final answer from tool results without more tool calls.
                synth = chat_completion(
                    self.cfg,
                    messages,
                    tools=None,
                    model_override=used_model,
                    thinking_level=voc.thinking_level,
                )
                total_tokens += int((synth.get("usage") or {}).get("total_tokens") or 0)
                final_content = (synth.get("content") or "").strip()
                if synth.get("reasoning_content"):
                    final_reasoning = str(synth["reasoning_content"])

                # If the model returned empty content after tool results, construct
                # an answer from the tool results so we never fall back to "Completed."
                if not final_content:
                    parts: list[str] = []
                    for ev in messages:
                        if ev.get("role") != "tool":
                            continue
                        try:
                            data = json.loads(ev.get("content", "{}") or "{}")
                        except json.JSONDecodeError:
                            continue
                        tool_name = ev.get("tool_call_id", "tool")[:8]
                        if isinstance(data, dict) and "files" in data:
                            files = data.get("files") or []
                            parts.append(
                                f"Found {data.get('total', len(files))} file(s): "
                                + ", ".join(f"`{f}`" for f in files[:10])
                                + (f" (+{len(files) - 10} more)" if len(files) > 10 else "")
                            )
                        elif isinstance(data, dict) and data.get("returncode") is not None:
                            parts.append(
                                f"Command exit code {data['returncode']}: "
                                f"{(data.get('stdout') or '')[:200].strip()} "
                                f"{(data.get('stderr') or '')[:200].strip()}"
                            )
                        else:
                            parts.append(str(data)[:200])
                    if parts:
                        final_content = "Tool results:\n- " + "\n- ".join(parts)
                    else:
                        final_content = (
                            "I ran the tools but got no usable results back. "
                            "Try rephrasing your request or check the working directory."
                        )
                break
        except KeyboardInterrupt:
            if ctx.mutated_files and not ctx.verified:
                ctx.rollback_edits()
            raise

        # Auto-rollback if files remain mutated AND unverified/broken at turn end
        if ctx.mutated_files and not ctx.verified:
            rolled_back = ctx.rollback_edits()
            if rolled_back:
                final_content = (
                    f"{final_content}\n\n[Safety Gate] Verification did not pass; automatically rolled back: {', '.join(rolled_back)}."
                ).strip()

        if not final_content:
            final_content = "Completed."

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
        )
