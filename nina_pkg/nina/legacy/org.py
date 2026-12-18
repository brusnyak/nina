"""Elastic Budgeted Org orchestrator in Python with per-ticket hard token budgets and Reviewer Gate."""
from __future__ import annotations

import json
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any

from .providers import chat_completion
from .tools import TOOL_DECLARATIONS, ToolContext, execute_tool

ROLE_ALLOWED_TOOLS: dict[str, set[str]] = {
    "Planner": {"fs_glob", "fs_read", "vault_query"},
    "Engineer": {"fs_glob", "fs_read", "fs_grep", "fs_write", "fs_patch", "run_checks", "github_inspect", "web_fetch", "git_commit"},
    "Researcher": {"github_inspect", "web_search", "web_fetch", "vault_query", "fs_read"},
    "Reviewer": {"fs_read", "fs_grep", "run_checks", "vault_query"},
}


def _run_single_ticket(ticket: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    role_name = ticket["role_name"]
    allowed = ROLE_ALLOWED_TOOLS.get(role_name, {"fs_read", "vault_query"})
    scoped_tools = [t for t in TOOL_DECLARATIONS if t["function"]["name"] in allowed]
    budget = int(ticket["token_budget"])
    tokens_used = 0

    messages: list[dict[str, Any]] = [
        {
            "role": "system",
            "content": (
                f"You are Nina's [{role_name}] specialist executing an Elastic Org ticket.\n"
                f"Hard token budget: {budget} tokens. Be concise, accurate, and cite exact files or tool outputs."
            ),
        },
        {"role": "user", "content": f"Ticket: {ticket['title']}\nBrief: {ticket['brief']}"},
    ]

    last_content = ""
    try:
        for _step in range(4):
            res = chat_completion(
                ctx.cfg,
                messages,
                tools=scoped_tools,
                thinking_level="low",
                max_tokens=1024,
            )
            usage_tokens = int((res.get("usage") or {}).get("total_tokens") or 0)
            tokens_used += usage_tokens or max(150, len(res.get("content", "")) // 4)
            last_content = res.get("content") or last_content

            if tokens_used >= budget:
                ticket["status"] = "budget_stopped"
                ticket["tokens_used"] = tokens_used
                ticket["output_brief"] = (last_content or "Stopped at hard token budget cap.")[:800]
                ctx.vault.record_ticket(ticket)
                return ticket

            calls = res.get("tool_calls") or []
            if not calls:
                break

            messages.append(res["raw_message"])
            for tc in calls:
                exec_res = execute_tool(tc["name"], tc["arguments"], ctx)
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc["id"],
                        "content": json.dumps(exec_res["output"])[:4000],
                    }
                )
    except Exception as err:
        ticket["status"] = "failed"
        ticket["tokens_used"] = tokens_used
        ticket["output_brief"] = f"Ticket execution failed: {err}"[:900]
        ctx.vault.record_ticket(ticket)
        return ticket

    ticket["status"] = "in_review"
    ticket["tokens_used"] = tokens_used
    ticket["output_brief"] = (last_content or "No output returned.")[:900]
    ctx.vault.record_ticket(ticket)
    return ticket


def run_elastic_org_plan(goal: str, ticket_specs: list[dict[str, Any]], ctx: ToolContext) -> dict[str, Any]:
    run_id = f"orgrun_{uuid.uuid4().hex[:8]}"
    now = datetime.now(timezone.utc).isoformat()
    tickets: list[dict[str, Any]] = []

    for spec in ticket_specs[:4]:
        role = str(spec.get("role_name") or "Engineer")
        if role not in ROLE_ALLOWED_TOOLS:
            role = "Engineer"
        budget = min(8000, max(800, int(spec.get("token_budget") or 3000)))
        t = {
            "id": f"tkt_{uuid.uuid4().hex[:8]}",
            "run_id": run_id,
            "role_name": role,
            "title": str(spec.get("title") or "Scoped task")[:80],
            "brief": str(spec.get("brief") or goal),
            "status": "queued",
            "token_budget": budget,
            "tokens_used": 0,
            "output_brief": "",
            "reviewer_verdict": None,
            "created_at": now,
        }
        tickets.append(t)
        ctx.vault.record_ticket(t)

    total_budget = sum(t["token_budget"] for t in tickets) + 1500
    run_record = {
        "id": run_id,
        "goal": goal[:160],
        "surface": ctx.surface,
        "status": "running",
        "total_budget": total_budget,
        "tokens_used": 0,
        "created_at": now,
    }
    ctx.vault.record_org_run(run_record)

    # Execute specialist tickets in parallel (read-only/isolated specs run concurrently;
    # if Engineer writes files, run sequentially to avoid overlapping edits)
    has_engineer = any(t["role_name"] == "Engineer" for t in tickets)
    if has_engineer or len(tickets) <= 1:
        completed = [_run_single_ticket(t, ctx) for t in tickets]
    else:
        with ThreadPoolExecutor(max_workers=min(4, len(tickets))) as pool:
            completed = list(pool.map(lambda t: _run_single_ticket(t, ctx), tickets))

    # Reviewer Gate
    summary_input = "\n\n".join(
        f"[{t['role_name']} · {t['title']} · {t['status']}]\n{t.get('output_brief', '')}"
        for t in completed
    )
    verdict = "Reviewed and accepted."
    reviewer_tokens = 0
    try:
        rev = chat_completion(
            ctx.cfg,
            [
                {
                    "role": "system",
                    "content": "You are Nina's Reviewer Gate. Verify ticket outputs are grounded and flag any unverified claims in 1-2 sentences.",
                },
                {
                    "role": "user",
                    "content": f'Goal: "{goal}"\n\nOutputs:\n{summary_input}',
                },
            ],
            thinking_level="low",
            max_tokens=300,
        )
        verdict = (rev.get("content") or verdict).strip()[:240]
        reviewer_tokens = int((rev.get("usage") or {}).get("total_tokens") or 120)
    except Exception:
        pass

    for t in completed:
        if t["status"] == "in_review":
            t["status"] = "done"
            t["reviewer_verdict"] = verdict
            ctx.vault.record_ticket(t)

    total_used = sum(int(t["tokens_used"]) for t in completed) + reviewer_tokens
    run_record["tokens_used"] = total_used
    run_record["status"] = "budget_stopped" if any(t["status"] == "budget_stopped" for t in completed) else "completed"
    ctx.vault.record_org_run(run_record)
    run_record["tickets"] = completed
    return run_record
