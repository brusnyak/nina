"""Daily Digest parser & bounded Work-Till-Done Runway runner for Nina."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .agent.runner import run_headless_turn
from .config import NinaConfig, get_api_key_for_provider, mask_secrets
from .providers import chat_completion, embed_text
from .vault import NinaVault

PILLAR_KEYWORDS: dict[str, tuple[str, ...]] = {
    "routing": ("model", "provider", "litellm", "router", "failover", "limit", "claude", "sonnet", "nim", "openrouter"),
    "harness": ("hook", "skill", "sandbox", "backup", "revert", "rollback", "truncate", "harness", "cli", "test", "eval"),
    "memory": ("database", "vault", "embedding", "vector", "fts", "retrieve", "kb", "knowledge", "sqlite", "postgres", "lancedb"),
    "channels": ("telegram", "viber", "whatsapp", "slack", "sms", "discord", "reddit", "browser", "ui", "chat"),
    "personal": ("health", "money", "wealth", "trading", "music", "color", "habit", "goal", "daily", "digest", "agriculture", "robotics"),
    "research": ("research", "benchmark", "compare", "evaluate", "paper", "palantir", "ecosystem"),
}

ACTION_VERBS = (
    "need to",
    "have to",
    "should",
    "must",
    "build",
    "set up",
    "setup",
    "configure",
    "fix",
    "determine",
    "research",
    "evaluate",
    "parse",
    "ensure",
    "add",
    "create",
    "test",
    "verify",
    "connect",
    "backup",
)


def _infer_pillar(text: str) -> str:
    lower = text.lower()
    best_pillar = "harness"
    best_hits = 0
    for pillar, kws in PILLAR_KEYWORDS.items():
        hits = sum(1 for kw in kws if kw in lower)
        if hits > best_hits:
            best_hits = hits
            best_pillar = pillar
    return best_pillar


def _heuristic_extract_items(raw_text: str, max_items: int = 8) -> tuple[str, list[dict[str, Any]]]:
    cleaned = re.sub(r"\s+", " ", raw_text).strip()
    lines = [ln.strip(" -*•\t") for ln in raw_text.splitlines() if ln.strip()]
    candidates: list[str] = []

    for ln in lines:
        if ln.lower() in {"thoughts", "notes", "digest"}:
            continue
        if len(ln) <= 140 and (any(v in ln.lower() for v in ACTION_VERBS) or ln.startswith(("#", "-", "*"))):
            candidates.append(ln.lstrip("# "))
        else:
            for sent in re.split(r"(?<=[.!?])\s+", ln):
                s = sent.strip()
                if 22 <= len(s) <= 220 and any(v in s.lower() for v in ACTION_VERBS):
                    candidates.append(s)

    if not candidates and cleaned:
        for sent in re.split(r"(?<=[.!?])\s+", cleaned):
            s = sent.strip()
            if len(s) >= 20:
                candidates.append(s[:180])

    deduped: list[str] = []
    seen: set[str] = set()
    for cand in candidates:
        norm = re.sub(r"[^a-z0-9]+", " ", cand.lower()).strip()[:60]
        if norm and norm not in seen:
            seen.add(norm)
            deduped.append(cand)
        if len(deduped) >= max_items:
            break

    items: list[dict[str, Any]] = []
    for idx, text in enumerate(deduped, 1):
        pillar = _infer_pillar(text)
        short_title = text.rstrip(".")
        if len(short_title) > 95:
            short_title = short_title[:92].rstrip() + "..."
        items.append(
            {
                "title": short_title,
                "pillar": pillar,
                "category": "research" if pillar == "research" else "task",
                "priority": 1 if idx <= 2 else 2,
                "rationale": text[:300],
                "acceptance_criteria": f"Produce verified outcome or documented decision for: {short_title[:120]}",
            }
        )

    summary = f"Extracted {len(items)} actionable item(s) across {', '.join(sorted({i['pillar'] for i in items})) or 'general'}."
    return summary, items


def _llm_extract_items(raw_text: str, cfg: NinaConfig, max_items: int = 8) -> tuple[str, list[dict[str, Any]]] | None:
    if not get_api_key_for_provider(cfg.provider):
        return None
    prompt = (
        "Parse the following raw thoughts / daily digest into concrete, non-duplicative engineering or research backlog tickets.\n"
        f"Return ONLY valid JSON with shape: "
        '{"summary": "<1-2 sentence digest summary>", "items": [{"title": "<concise imperative title>", '
        '"pillar": "harness|routing|memory|channels|research|personal", "category": "task|research|integration", '
        '"priority": 1|2|3, "rationale": "<why this matters>", "acceptance_criteria": "<how to verify done>"}]}\n'
        f"Limit to at most {max_items} high-signal items.\n\n"
        f"RAW DIGEST:\n{raw_text[:12000]}"
    )
    try:
        res = chat_completion(
            cfg,
            [{"role": "user", "content": prompt}],
            thinking_level="low",
            max_tokens=1200,
            timeout=35.0,
        )
        raw = (res.get("content") or "").strip()
        start = raw.find("{")
        end = raw.rfind("}")
        if start < 0 or end <= start:
            return None
        parsed = json.loads(raw[start : end + 1])
        raw_items = parsed.get("items") if isinstance(parsed, dict) else None
        if not isinstance(raw_items, list) or not raw_items:
            return None
        normalized: list[dict[str, Any]] = []
        for item in raw_items[:max_items]:
            if not isinstance(item, dict) or not str(item.get("title", "")).strip():
                continue
            normalized.append(
                {
                    "title": str(item["title"]).strip()[:140],
                    "pillar": str(item.get("pillar") or _infer_pillar(str(item["title"]))).strip().lower(),
                    "category": str(item.get("category") or "task").strip().lower(),
                    "priority": max(1, min(3, int(item.get("priority") or 2))),
                    "rationale": str(item.get("rationale") or "").strip()[:450],
                    "acceptance_criteria": str(item.get("acceptance_criteria") or "Verified via tests or explicit evidence.").strip()[:350],
                }
            )
        if not normalized:
            return None
        summary = str(parsed.get("summary") or f"Extracted {len(normalized)} item(s).").strip()[:800]
        return summary, normalized
    except Exception:
        return None


def parse_daily_digest(
    raw_text: str,
    vault: NinaVault,
    *,
    cfg: NinaConfig | None = None,
    title: str = "Daily Digest",
    use_llm: bool = True,
    max_items: int = 8,
) -> dict[str, Any]:
    """Ingest raw thoughts into Knowledge Base, extract structured backlog tickets, and record digest."""
    import os

    clean = (raw_text or "").strip()
    if not clean:
        raise ValueError("Digest text cannot be empty.")

    embed_fn = None
    if cfg is not None and os.environ.get("NINA_NO_NET") != "1":
        embed_fn = lambda chunk: embed_text(cfg, chunk, input_type="passage")

    kb_res = vault.ingest_document(
        source=f"digest:{title.lower().replace(' ', '_')}",
        title=title,
        text=clean,
        embed_fn=embed_fn,
    )

    extracted: tuple[str, list[dict[str, Any]]] | None = None
    if use_llm and cfg is not None:
        extracted = _llm_extract_items(clean, cfg, max_items=max_items)
    if extracted is None:
        extracted = _heuristic_extract_items(clean, max_items=max_items)

    summary, items = extracted
    digest_row = vault.create_digest(title=title, raw_text=clean, summary=summary, items_count=len(items))

    created_tickets: list[dict[str, Any]] = []
    for item in items:
        tkt = vault.upsert_backlog_ticket(
            title=item["title"],
            category=item["category"],
            rationale=item["rationale"],
            priority=item["priority"],
            pillar=item["pillar"],
            acceptance_criteria=item["acceptance_criteria"],
            source_digest_id=digest_row["id"],
        )
        created_tickets.append(tkt)

    return {
        "digest": digest_row,
        "kb": kb_res,
        "tickets": created_tickets,
        "mode": "llm" if (use_llm and cfg is not None and get_api_key_for_provider(cfg.provider)) else "deterministic",
    }


def run_digest_ticket(
    cfg: NinaConfig,
    vault: NinaVault,
    *,
    ticket_id: str | None = None,
    workdir: Path | None = None,
    surface: str = "cli",
) -> dict[str, Any]:
    """Work a queued Runway/Digest ticket end-to-end with checkpoint, verification gate, and status update."""
    import subprocess

    target: dict[str, Any] | None = None
    if ticket_id:
        for t in vault.list_backlog():
            if t["id"] == ticket_id:
                target = t
                break
    else:
        target = vault.get_next_backlog_ticket()

    if not target:
        return {"ok": False, "error": "No queued backlog tickets available."}

    snap = vault.export_snapshot()
    vault.record_checkpoint(f"digest:{target['id']}", snap["path"])
    vault.update_backlog_ticket(target["id"], status="in_progress")

    prompt = (
        f"Execute Runway ticket [{target['id']}] ({target.get('pillar', 'harness')} / {target.get('category', 'task')}):\n"
        f"Title: {target['title']}\n"
        f"Rationale: {target.get('rationale', '')}\n"
        f"Acceptance Criteria: {target.get('acceptance_criteria') or 'Verify any changes with run_checks or concrete tool evidence.'}\n\n"
        "Work this ticket thoroughly to completion. Read relevant files or search KB/web first, verify any edits with run_checks, "
        f"and if editing code commit to feature/{target['id']} (never main). Report exact verified evidence."
    )

    resolved_wd = (workdir or cfg.resolved_workdir()).resolve()
    try:
        res = run_headless_turn(
            prompt,
            cfg=cfg,
            vault=vault,
            workdir=resolved_wd,
            session_id=f"digest_{target['id']}",
            surface=surface,
        )
    except Exception as err:
        err_msg = mask_secrets(str(err))
        vault.update_backlog_ticket(target["id"], status="blocked", verification_evidence=f"Error: {err_msg}"[:400])
        return {"ok": False, "ticket_id": target["id"], "error": err_msg}

    branch_name = None
    try:
        br = subprocess.run(
            ["git", "symbolic-ref", "--short", "HEAD"],
            cwd=str(resolved_wd),
            capture_output=True,
            text=True,
            timeout=5,
        )
        if br.returncode == 0:
            cur_branch = br.stdout.strip()
            if cur_branch and cur_branch not in {"main", "master"}:
                branch_name = cur_branch
    except Exception:
        branch_name = None

    passed = (res.stop == "final") and (res.verified is not False) and not res.rolled_back and bool(res.content.strip())
    new_status = "done" if passed else "blocked"
    evidence = f"{res.verification_note or res.stop} | {res.content[:260]}"
    updated = vault.update_backlog_ticket(
        target["id"],
        status=new_status,
        verification_evidence=evidence,
        branch_name=branch_name,
    )
    return {
        "ok": passed,
        "ticket": updated,
        "content": res.content,
        "verified": res.verified,
        "verification_note": res.verification_note,
        "rolled_back": res.rolled_back,
        "tools": res.tools,
        "tokens_used": res.tokens_used,
        "duration_ms": res.duration_ms,
        "model": res.model,
        "provider_used": res.provider_used,
        "tier": res.tier,
        "stop": res.stop,
    }


def run_digest_all(
    cfg: NinaConfig,
    vault: NinaVault,
    *,
    max_tickets: int = 5,
    workdir: Path | None = None,
    surface: str = "cli",
) -> dict[str, Any]:
    """Bounded work-till-done loop advancing queued Runway tickets sequentially until empty, capped, or blocked."""
    cap = max(1, min(20, int(max_tickets)))
    results: list[dict[str, Any]] = []
    completed = 0
    blocked = 0
    total_tokens = 0

    for _ in range(cap):
        nxt = vault.get_next_backlog_ticket()
        if not nxt:
            break
        out = run_digest_ticket(
            cfg,
            vault,
            ticket_id=nxt["id"],
            workdir=workdir,
            surface=surface,
        )
        results.append(out)
        total_tokens += int(out.get("tokens_used") or 0)
        if out.get("ok"):
            completed += 1
        else:
            blocked += 1
            break

    if not results:
        return {"ok": False, "error": "No queued backlog tickets available.", "results": [], "completed": 0, "blocked": 0}

    return {
        "ok": blocked == 0 and completed > 0,
        "completed": completed,
        "blocked": blocked,
        "total_tokens": total_tokens,
        "results": results,
        "ticket": results[-1].get("ticket"),
        "content": f"Ran {len(results)} ticket(s): {completed} verified done, {blocked} blocked.",
    }

