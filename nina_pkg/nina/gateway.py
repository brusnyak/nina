"""Canonical multi-channel gateway normalizing CLI, TUI, Telegram, SMS, and Web turns + slash commands."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .config import (
    APPROVAL_MODES,
    PROVIDER_DEFAULTS,
    NinaConfig,
    get_api_key_for_provider,
    load_config,
    normalize_approval_mode,
    save_config,
)
from .agent.checks import run_repo_checks
from .agent.runner import HeadlessTurnResult, run_headless_turn
from .daemon import run_pulse_sweep
from .providers import (
    clear_provider_cooldowns,
    configured_fallback_chain,
    discover_models,
    embed_text,
    get_provider_cooldowns,
    resolve_model,
)
from .vault import NinaVault

SLASH_SPECS: list[dict[str, str]] = [
    {"cmd": "/help", "usage": "/help", "description": "List universal commands"},
    {"cmd": "/status", "usage": "/status", "description": "Show provider, model, approval mode, cooldowns, and vault"},
    {"cmd": "/approve", "usage": "/approve [auto|prompt|plan]", "description": "Set tool approval mode (auto, prompt, or read-only plan)"},
    {"cmd": "/eval", "usage": "/eval [limit]", "description": "Inspect turn self-eval scores, flags, and syntax health"},
    {"cmd": "/doctor", "usage": "/doctor", "description": "Run provider key, model, and repo verification checks"},
    {"cmd": "/checks", "usage": "/checks", "description": "Run compileall + pytest/unittest verification suite"},
    {"cmd": "/pulse", "usage": "/pulse", "description": "Run proactive EVI watcher sweep"},
    {"cmd": "/vault", "usage": "/vault [query]", "description": "Inspect vault facts, rules, skills, or search"},
    {"cmd": "/kb", "usage": "/kb <query|reindex>", "description": "Search Knowledge Base or backfill missing embeddings"},
    {"cmd": "/mcp", "usage": "/mcp [list|add <name>]", "description": "List or install curated MCP/external app presets"},
    {"cmd": "/digest", "usage": "/digest [run|text]", "description": "Parse raw thoughts into tickets or run next item"},
    {"cmd": "/runway", "usage": "/runway", "description": "Show Runway milestones, open backlog, and checkpoints"},
    {"cmd": "/backlog", "usage": "/backlog", "description": "Show queued deferred research tickets"},
    {"cmd": "/backup", "usage": "/backup", "description": "Export portable JSON vault snapshot"},
    {"cmd": "/restore", "usage": "/restore <snapshot_path>", "description": "Restore vault rows from JSON snapshot"},
    {"cmd": "/cooldowns", "usage": "/cooldowns [clear]", "description": "Inspect or reset persisted provider cooldowns"},
    {"cmd": "/model", "usage": "/model [id|auto]", "description": "List or set live chat model"},
    {"cmd": "/provider", "usage": "/provider [name]", "description": "Show or switch active provider"},
    {"cmd": "/org", "usage": "/org", "description": "Show recent Elastic Org runs and tickets"},
    {"cmd": "/evolve", "usage": "/evolve", "description": "Review pending evolution proposals"},
    {"cmd": "/sessions", "usage": "/sessions", "description": "List recent sessions across all surfaces"},
    {"cmd": "/new", "usage": "/new [session_id]", "description": "Start or switch to a clean session"},
    {"cmd": "/resume", "usage": "/resume <session_id>", "description": "Resume an existing session"},
    {"cmd": "/restart", "usage": "/restart", "description": "Clear active session and reload config"},
    {"cmd": "/theme", "usage": "/theme [night|day|warm]", "description": "Switch Night (ink), Day (light), or Warm theme"},
    {"cmd": "/soul", "usage": "/soul [show|preset <name>|reset]", "description": "Inspect or switch Nina's persona preset"},
    {"cmd": "/env", "usage": "/env [refresh]", "description": "Inspect ADE, OS, shell, git, and runtime environment"},
    {"cmd": "/connectors", "usage": "/connectors", "description": "Show external connector & MCP readiness"},
    {"cmd": "/clear", "usage": "/clear", "description": "Clear active session history"},
]


@dataclass
class ChannelEnvelope:
    channel: str
    peer_id: str
    text: str
    session_id: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    def resolved_session_id(self) -> str:
        if self.session_id.strip():
            return self.session_id.strip()
        clean_peer = self.peer_id.strip() or "default"
        return f"{self.channel}:{clean_peer}"


@dataclass
class SlashResult:
    handled: bool
    ok: bool = True
    title: str = "command"
    text: str = ""
    emoji: str = "👍"
    session_id: str = ""
    cleared: bool = False
    keyboard: list[list[dict[str, str]]] | None = None
    data: dict[str, Any] = field(default_factory=dict)


def normalize_webhook_envelope(channel: str, payload: dict[str, Any]) -> ChannelEnvelope:
    """Normalize inbound webhook payloads from Telegram, Viber, WhatsApp, Slack, Discord, or SMS."""
    ch = channel.strip().lower()
    if ch == "telegram":
        msg = payload.get("message") if isinstance(payload.get("message"), dict) else {}
        chat = msg.get("chat") if isinstance(msg.get("chat"), dict) else {}
        peer = str(chat.get("id") or payload.get("peer_id") or payload.get("user_id") or "default")
        text = str(msg.get("text") or payload.get("text") or "")
        return ChannelEnvelope(channel="telegram", peer_id=peer, text=text, metadata={"raw": payload})
    if ch == "viber":
        sender = payload.get("sender") if isinstance(payload.get("sender"), dict) else {}
        msg = payload.get("message") if isinstance(payload.get("message"), dict) else {}
        peer = str(sender.get("id") or payload.get("user_id") or payload.get("peer_id") or "default")
        text = str(msg.get("text") or payload.get("text") or "")
        return ChannelEnvelope(channel="viber", peer_id=peer, text=text, metadata={"raw": payload})
    if ch == "whatsapp":
        peer = str(payload.get("From") or payload.get("from") or payload.get("peer_id") or "default")
        text = str(payload.get("Body") or payload.get("body") or payload.get("text") or "")
        return ChannelEnvelope(channel="whatsapp", peer_id=peer, text=text, metadata={"raw": payload})
    if ch == "sms":
        peer = str(payload.get("From") or payload.get("from") or payload.get("peer_id") or "default")
        text = str(payload.get("Body") or payload.get("body") or payload.get("text") or "")
        return ChannelEnvelope(channel="sms", peer_id=peer, text=text, metadata={"raw": payload})
    if ch == "slack":
        event = payload.get("event") if isinstance(payload.get("event"), dict) else {}
        peer = str(event.get("user") or payload.get("user_id") or payload.get("peer_id") or "default")
        text = str(event.get("text") or payload.get("text") or "")
        meta = {
            "channel_id": str(event.get("channel") or payload.get("channel_id") or ""),
            "thread_ts": str(event.get("thread_ts") or event.get("ts") or ""),
            "raw": payload,
        }
        return ChannelEnvelope(channel="slack", peer_id=peer, text=text, metadata=meta)
    if ch == "discord":
        author = payload.get("author") if isinstance(payload.get("author"), dict) else {}
        peer = str(payload.get("channel_id") or author.get("id") or payload.get("peer_id") or "default")
        text = str(payload.get("content") or payload.get("text") or "")
        return ChannelEnvelope(channel="discord", peer_id=peer, text=text, metadata={"raw": payload})
    peer = str(payload.get("peer_id") or payload.get("user_id") or "default")
    text = str(payload.get("text") or "")
    return ChannelEnvelope(channel=ch, peer_id=peer, text=text, metadata={"raw": payload})


def dispatch_envelope(
    envelope: ChannelEnvelope,
    cfg: NinaConfig | None = None,
    vault: NinaVault | None = None,
) -> HeadlessTurnResult:
    """Route any normalized channel message through the unified nina.core runtime."""
    active_cfg = cfg or load_config()
    active_vault = vault or NinaVault()
    return run_headless_turn(
        envelope.text,
        cfg=active_cfg,
        vault=active_vault,
        session_id=envelope.resolved_session_id(),
        surface=envelope.channel,
    )


def dispatch_slash_command(
    raw_text: str,
    *,
    cfg: NinaConfig | None = None,
    vault: NinaVault | None = None,
    surface: str = "cli",
    session_id: str = "cli_main",
) -> SlashResult:
    """Universal slash command handler shared by CLI, TUI, Telegram, SMS/Webhooks, and Web Terminal."""
    clean = (raw_text or "").strip()
    if not clean.startswith("/"):
        return SlashResult(handled=False, session_id=session_id)

    parts = clean.split()
    cmd = parts[0].lower()
    arg = clean[len(parts[0]):].strip()

    active_cfg = cfg or load_config()
    active_vault = vault or NinaVault()

    if cmd in {"/start", "/help"}:
        lines = [f"Nina Universal Commands ({surface}):"]
        for spec in SLASH_SPECS:
            lines.append(f"{spec['usage']:<24} {spec['description']}")
        return SlashResult(
            handled=True,
            ok=True,
            title="help",
            text="\n".join(lines),
            session_id=session_id,
        )

    if cmd == "/status":
        st = active_vault.stats()
        ev = active_vault.eval_summary(limit=20)
        chain = configured_fallback_chain(active_cfg)
        cooldowns = get_provider_cooldowns()
        cd_text = (
            ", ".join(f"{p} ({info['remaining_s']}s)" for p, info in cooldowns.items())
            if cooldowns
            else "none"
        )
        mode_str = normalize_approval_mode(getattr(active_cfg, "approval_mode", "auto"))
        lines = [
            f"Provider: {active_cfg.provider} (model={active_cfg.model or 'auto'}) | Approval mode: {mode_str}",
            f"Failover: {' -> '.join(chain) if chain else active_cfg.provider} | cooldowns: {cd_text}",
            f"Session: {session_id} | surface: {surface}",
            f"Workdir: {active_cfg.resolved_workdir()}",
            (
                f"Vault: {st['active_facts']} facts · {st['rules']} rules · {st['skills']} skills · "
                f"{st['watchers']} watchers · {st['pending_proposals']} pending proposals"
            ),
            (
                f"Self-eval (last {ev['total']}): avg_score={ev['avg_eval_score']:.2f} · "
                f"pass_rate={round(ev['pass_rate'] * 100)}% · consecutive_failures={ev['consecutive_failures']}"
            ),
        ]
        return SlashResult(
            handled=True,
            ok=True,
            title="status",
            text="\n".join(lines),
            session_id=session_id,
            data={
                "stats": st,
                "approval_mode": mode_str,
                "eval_summary": ev,
                "fallback_chain": chain,
                "cooldowns": cooldowns,
            },
        )

    if cmd == "/approve":
        current_mode = normalize_approval_mode(getattr(active_cfg, "approval_mode", "auto"))
        if not arg:
            return SlashResult(
                handled=True,
                ok=True,
                title="approve",
                text=(
                    f"Approval mode: {current_mode}\n"
                    "Options: auto (unattended safe edits), prompt (ask before mutating tools), plan (read-only)\n"
                    "Usage: /approve <auto|prompt|plan>"
                ),
                session_id=session_id,
                data={"approval_mode": current_mode, "available_modes": list(APPROVAL_MODES)},
            )
        cand = arg.strip().lower()
        if cand not in APPROVAL_MODES:
            return SlashResult(
                handled=True,
                ok=False,
                title="approve",
                text=f"Invalid approval mode '{cand}'. Choose one of: {', '.join(APPROVAL_MODES)}",
                emoji="❌",
                session_id=session_id,
            )
        active_cfg.approval_mode = cand
        save_config(active_cfg)
        return SlashResult(
            handled=True,
            ok=True,
            title="approve",
            text=f"Approval mode set to {cand}.",
            session_id=session_id,
            data={"approval_mode": cand},
        )

    if cmd == "/eval":
        try:
            limit = max(1, min(100, int(arg))) if arg else 20
        except ValueError:
            limit = 20
        ev = active_vault.eval_summary(limit=limit)
        episodes = active_vault.list_episodes(limit=min(8, limit))
        pkg_root = Path(__file__).resolve().parent.parent
        workdir = active_cfg.resolved_workdir()
        check_root = pkg_root if workdir == Path.home().resolve() else workdir
        syntax_chk = run_repo_checks(check_root, include_tests=False)
        flags_hist = ev.get("recent_flags") or {}
        flags_text = (
            ", ".join(f"{k}={v}" for k, v in sorted(flags_hist.items()))
            if flags_hist
            else "none"
        )
        lines = [
            f"Nina Self-Eval (window={ev['total']} episodes):",
            f"  Pass rate: {round(ev['pass_rate'] * 100)}% ({ev.get('verified_count', 0)}/{ev['total']} verified)",
            f"  Avg score: {ev['avg_eval_score']:.2f} | Consecutive failures: {ev['consecutive_failures']}",
            f"  Flags: {flags_text}",
            f"  Repo syntax ({syntax_chk.get('stage')}): {'PASS' if syntax_chk.get('ok') else 'FAIL'}",
        ]
        flagged_eps = [ep for ep in episodes if ep.get("eval_flags") or not ep.get("verified")]
        if flagged_eps:
            lines.append("")
            lines.append("Recent flagged or unverified episodes:")
            for ep in flagged_eps[:5]:
                fl = ",".join(ep.get("eval_flags") or []) or "UNVERIFIED"
                lines.append(
                    f"  - [{ep.get('eval_score', 0.0):.2f} · {fl}] {str(ep.get('goal') or '')[:80]}"
                )
        eval_ok = bool(syntax_chk.get("ok")) and int(ev.get("consecutive_failures") or 0) < 2
        return SlashResult(
            handled=True,
            ok=eval_ok,
            title="eval",
            text="\n".join(lines),
            emoji="👍" if eval_ok else "⚠️",
            session_id=session_id,
            data={"eval_summary": ev, "episodes": episodes, "syntax_check": syntax_chk},
        )

    if cmd in {"/doctor", "/checks", "/test"}:
        pkg_root = Path(__file__).resolve().parent.parent
        workdir = active_cfg.resolved_workdir()
        check_root = pkg_root if workdir == Path.home().resolve() else workdir
        checks = run_repo_checks(check_root, include_tests=True)
        has_key = bool(get_api_key_for_provider(active_cfg.provider))
        if cmd == "/doctor":
            resolved = ""
            models_count = 0
            provider_err = ""
            if has_key:
                try:
                    models_count = len(discover_models(active_cfg, chat_only=True))
                    resolved = resolve_model(active_cfg, thinking_level="low")
                except Exception as err:
                    provider_err = str(err)
            ok = bool(checks.get("ok")) and has_key and not provider_err
            lines = [
                f"Provider ({active_cfg.provider}): key={'ok' if has_key else 'missing'}"
                + (f" · resolved={resolved} ({models_count} chat models)" if resolved else ""),
                f"Self-checks ({checks.get('stage')}): {'PASS' if checks.get('ok') else 'FAIL'}",
            ]
            if provider_err:
                lines.append(f"Provider error: {provider_err}")
            return SlashResult(
                handled=True,
                ok=ok,
                title="doctor",
                text="\n".join(lines),
                emoji="👍" if ok else "❌",
                session_id=session_id,
                data={"checks": checks, "has_key": has_key, "resolved_model": resolved},
            )

        ok = bool(checks.get("ok"))
        tail = (checks.get("stdout") or checks.get("stderr") or "").strip().splitlines()[-6:]
        return SlashResult(
            handled=True,
            ok=ok,
            title=f"checks ({checks.get('stage')})",
            text="\n".join([f"Checks ({checks.get('stage')}): {'PASS' if ok else 'FAIL'}", *tail]),
            emoji="👍" if ok else "❌",
            session_id=session_id,
            data={"checks": checks},
        )

    if cmd == "/pulse":
        logs = run_pulse_sweep(active_cfg, active_vault, force=True, notify_telegram=False)
        lines = [f"Checked {len(logs)} watcher(s):"]
        for log in logs:
            flag = "ALERT" if log.get("dispatched") else "ok"
            lines.append(
                f"- {log['watcher_label']}: EVI={log['evi_score']:.2f} ({flag}) — {str(log['summary'])[:140]}"
            )
        return SlashResult(
            handled=True,
            ok=True,
            title="pulse",
            text="\n".join(lines),
            session_id=session_id,
            data={"logs": logs},
        )

    if cmd == "/vault":
        st = active_vault.stats()
        facts = active_vault.query_active(arg, limit=8)
        with active_vault._connect() as conn:
            skills = [
                dict(r)
                for r in conn.execute(
                    "SELECT name, description, usage_count FROM skills ORDER BY usage_count DESC LIMIT 8"
                ).fetchall()
            ]
        lines = [
            f"Vault: {st['active_facts']} facts · {st['rules']} rules · {st['skills']} skills · {st['episodes']} episodes · {st['pending_proposals']} pending proposals",
            "",
            f"Facts{f' matching {arg!r}' if arg else ''}:",
            *(
                [f"  ({f['subject']}) {f['predicate']}: {f['object']}" for f in facts]
                or ["  (none)"]
            ),
            "",
            "Skills:",
            *([f"  {s['name']} (uses={s['usage_count']}) — {s['description']}" for s in skills] or ["  (none)"]),
        ]
        return SlashResult(
            handled=True,
            ok=True,
            title="vault",
            text="\n".join(lines),
            session_id=session_id,
            data={"stats": st, "facts": facts, "skills": skills},
        )

    if cmd == "/kb":
        import os

        if not arg:
            return SlashResult(
                handled=True,
                ok=False,
                title="kb",
                text="Usage: /kb <search query>  OR  /kb reindex",
                emoji="❌",
                session_id=session_id,
            )
        if arg.strip().lower() == "reindex":
            from .storage_backends import reindex_kb_embeddings

            res = reindex_kb_embeddings(active_vault, active_cfg)
            return SlashResult(
                handled=True,
                ok=bool(res.get("ok")),
                title="kb",
                text=f"KB embedding reindex: checked={res.get('checked', 0)}, updated={res.get('updated', 0)}, skipped={res.get('skipped', 0)}.",
                session_id=session_id,
                data=res,
            )
        q_vec = embed_text(active_cfg, arg, input_type="query") if os.environ.get("NINA_NO_NET") != "1" else None
        hits = active_vault.search_kb(arg, limit=6, query_embedding=q_vec)
        lines = [f"Knowledge Base matches for {arg!r} ({len(hits)}):"]
        for h in hits:
            lines.append(f"- [{h['match_mode']} · {h['score']}] {h['title']} ({h['source']}): {h['content'][:140]}")
        if not hits:
            lines.append("  (no chunks indexed yet — parse a digest or use kb_ingest)")
        return SlashResult(
            handled=True,
            ok=True,
            title="kb",
            text="\n".join(lines),
            session_id=session_id,
            data={"chunks": hits},
        )

    if cmd == "/mcp":
        from .presets import install_preset, list_presets

        sub_parts = arg.split()
        sub_act = sub_parts[0].lower() if sub_parts else "list"
        if sub_act == "add" and len(sub_parts) >= 2:
            res = install_preset(sub_parts[1], active_cfg)
            if not res.get("ok"):
                return SlashResult(
                    handled=True,
                    ok=False,
                    title="mcp",
                    text=str(res.get("error") or "Failed to install MCP preset"),
                    emoji="❌",
                    session_id=session_id,
                )
            msg = (
                f"Preset '{res['name']}' is already configured."
                if res.get("already_installed")
                else f"Installed MCP preset '{res['name']}' into ~/.nina/config.yaml ({res['section']})."
            )
            return SlashResult(handled=True, ok=True, title="mcp", text=msg, session_id=session_id, data=res)

        presets = list_presets(active_cfg)
        lines = ["MCP & External App Presets:"]
        for p in presets:
            mark = "installed" if p["installed"] else "available"
            lines.append(f"- {p['name']} [{mark}] ({p['section']}): {p['description']}")
        lines.append("Usage: /mcp add <name>")
        return SlashResult(handled=True, ok=True, title="mcp", text="\n".join(lines), session_id=session_id, data={"presets": presets})

    if cmd == "/digest":
        from .digest import parse_daily_digest, run_digest_all, run_digest_ticket

        if not arg:
            digests = active_vault.list_digests(limit=5)
            lines = [f"Recent Digests ({len(digests)}):"]
            for d in digests:
                lines.append(f"- [{d['id']}] {d['title']} ({d['items_count']} items) — {d['summary']}")
            lines.append("Usage: /digest <raw notes text>  OR  /digest run [ticket_id|all]")
            return SlashResult(handled=True, ok=True, title="digest", text="\n".join(lines), session_id=session_id, data={"digests": digests})
        if arg.lower() == "run" or arg.lower().startswith("run "):
            tid = arg[3:].strip() or None
            if tid and tid.lower() == "all":
                out = run_digest_all(active_cfg, active_vault, surface=surface)
                return SlashResult(
                    handled=True,
                    ok=bool(out.get("ok")),
                    title="digest",
                    text=str(out.get("content") or out.get("error") or "Done"),
                    emoji="👍" if out.get("ok") else "❌",
                    session_id=session_id,
                    data=out,
                )
            out = run_digest_ticket(active_cfg, active_vault, ticket_id=tid, surface=surface)
            if not out.get("ok"):
                return SlashResult(
                    handled=True,
                    ok=False,
                    title="digest",
                    text=out.get("error") or f"Ticket blocked: {out.get('verification_note', '')}",
                    emoji="❌",
                    session_id=session_id,
                    data=out,
                )
            t = out.get("ticket") or {}
            return SlashResult(
                handled=True,
                ok=True,
                title="digest",
                text=f"Verified [{t.get('id')}] {t.get('title')}\n{out.get('content', '')[:500]}",
                session_id=session_id,
                data=out,
            )
        parsed = parse_daily_digest(arg, active_vault, cfg=active_cfg)
        lines = [f"Parsed Digest [{parsed['digest']['id']}] ({parsed['mode']}): {parsed['digest']['summary']}"]
        for t in parsed["tickets"]:
            lines.append(f"- [{t['id']}] ({t['pillar']} · p{t['priority']}) {t['title']}")
        return SlashResult(handled=True, ok=True, title="digest", text="\n".join(lines), session_id=session_id, data=parsed)

    if cmd == "/runway":
        items = active_vault.list_backlog()
        chks = active_vault.list_checkpoints(limit=3)
        lines = [f"Nina Runway Queue ({len(items)} tickets):"]
        for item in items[:10]:
            lines.append(f"- [{item['status']}] ({item.get('pillar', 'harness')} · p{item.get('priority', 2)}) {item['id']}: {item['title']}")
        if chks:
            lines.append("")
            lines.append("Recent Checkpoints:")
            for c in chks:
                lines.append(f"- {c['id']} ({c['label']}) -> {c['snapshot_path']}")
        return SlashResult(
            handled=True,
            ok=True,
            title="runway",
            text="\n".join(lines),
            session_id=session_id,
            data={"backlog": items, "checkpoints": chks},
        )

    if cmd == "/backlog":
        items = active_vault.list_backlog()
        lines = [f"Research & Integration Backlog ({len(items)}):"]
        for item in items:
            lines.append(f"- [{item['status']}] ({item.get('pillar', item['category'])}) {item['title']} — {item['rationale']}")
        return SlashResult(
            handled=True,
            ok=True,
            title="backlog",
            text="\n".join(lines),
            session_id=session_id,
            data={"backlog": items},
        )

    if cmd == "/backup":
        snap = active_vault.export_snapshot()
        counts = ", ".join(f"{k}={v}" for k, v in snap["counts"].items() if v > 0)
        return SlashResult(
            handled=True,
            ok=True,
            title="backup",
            text=f"Snapshot exported: {snap['path']}\nRows: {counts or 'empty'}",
            session_id=session_id,
            data=snap,
        )

    if cmd == "/restore":
        if not arg:
            return SlashResult(
                handled=True,
                ok=False,
                title="restore",
                text="Usage: /restore <snapshot_path>",
                emoji="❌",
                session_id=session_id,
            )
        target_path = Path(arg).expanduser().resolve()
        if not target_path.exists() or not target_path.is_file():
            return SlashResult(
                handled=True,
                ok=False,
                title="restore",
                text=f"Snapshot not found: {arg}",
                emoji="❌",
                session_id=session_id,
            )
        restored = active_vault.import_snapshot(target_path)
        return SlashResult(
            handled=True,
            ok=True,
            title="restore",
            text=f"Restored snapshot from {target_path.name}: {restored}",
            session_id=session_id,
            data={"restored": restored, "path": str(target_path)},
        )

    if cmd == "/cooldowns":
        if arg.lower() == "clear":
            clear_provider_cooldowns()
            return SlashResult(
                handled=True,
                ok=True,
                title="cooldowns",
                text="Cleared all persisted provider cooldowns.",
                session_id=session_id,
            )
        cds = get_provider_cooldowns()
        if not cds:
            return SlashResult(handled=True, ok=True, title="cooldowns", text="No active provider cooldowns.", session_id=session_id)
        lines = ["Active Provider Cooldowns:"]
        for p, info in cds.items():
            lines.append(f"- {p}: {info['remaining_s']}s remaining ({info['reason']})")
        return SlashResult(handled=True, ok=True, title="cooldowns", text="\n".join(lines), session_id=session_id, data={"cooldowns": cds})

    if cmd == "/model":
        if arg:
            active_cfg.model = "" if arg.lower() == "auto" else arg
            save_config(active_cfg)
            return SlashResult(
                handled=True,
                ok=True,
                title="model",
                text=f"Default model set to {active_cfg.model or 'auto'} (provider={active_cfg.provider}).",
                session_id=session_id,
                data={"provider": active_cfg.provider, "model": active_cfg.model or "auto"},
            )
        try:
            models = discover_models(active_cfg, chat_only=True)
            lines = [f"Models for {active_cfg.provider} (current={active_cfg.model or 'auto'}):"]
            lines.extend(f"  {m}" for m in models[:20])
            lines.append("Usage: /model <model_id|auto>")
            return SlashResult(
                handled=True,
                ok=True,
                title="model",
                text="\n".join(lines),
                session_id=session_id,
                data={"provider": active_cfg.provider, "models": models[:20]},
            )
        except Exception as err:
            return SlashResult(
                handled=True,
                ok=False,
                title="model",
                text=f"Could not discover models for {active_cfg.provider}: {err}",
                emoji="❌",
                session_id=session_id,
            )

    if cmd == "/provider":
        if not arg:
            chain = configured_fallback_chain(active_cfg)
            return SlashResult(
                handled=True,
                ok=True,
                title="provider",
                text=(
                    f"Active provider: {active_cfg.provider} (model={active_cfg.model or 'auto'})\n"
                    f"Fallback chain: {' -> '.join(chain) if chain else active_cfg.provider}\n"
                    f"Available: {', '.join(PROVIDER_DEFAULTS.keys())}"
                ),
                session_id=session_id,
            )
        cand = arg.lower()
        if cand not in PROVIDER_DEFAULTS:
            return SlashResult(
                handled=True,
                ok=False,
                title="provider",
                text=f"Unsupported provider '{cand}'. Choose one of: {', '.join(PROVIDER_DEFAULTS.keys())}",
                emoji="❌",
                session_id=session_id,
            )
        active_cfg.provider = cand
        active_cfg.base_url = str(PROVIDER_DEFAULTS[cand]["base_url"])
        active_cfg.model = ""
        save_config(active_cfg)
        return SlashResult(
            handled=True,
            ok=True,
            title="provider",
            text=f"Active provider switched to {cand} (model=auto).",
            session_id=session_id,
            data={"provider": cand, "model": "auto"},
        )

    if cmd == "/org":
        runs = active_vault.list_org_runs(limit=5)
        if not runs:
            return SlashResult(handled=True, ok=True, title="org", text="No Elastic Org runs recorded yet.", session_id=session_id)
        lines: list[str] = []
        for run in runs:
            lines.append(f"Run {run['id']}: {run['goal']} ({run['status']}, {run['tokens_used']}/{run['total_budget']} tok)")
            for t in run.get("tickets", []):
                lines.append(f"  ├─ [{t['role_name']}] {t['title']} ({t['status']}, {t['tokens_used']}/{t['token_budget']} tok)")
        return SlashResult(handled=True, ok=True, title="org", text="\n".join(lines), session_id=session_id, data={"org_runs": runs})

    if cmd == "/evolve":
        pending = active_vault.list_proposals(status="pending")
        if not pending:
            return SlashResult(handled=True, ok=True, title="evolve", text="No pending evolution proposals.", session_id=session_id)
        p = pending[0]
        kb = [[
            {"text": "Approve", "callback_data": f"evolve:approved:{p['id']}"},
            {"text": "Reject", "callback_data": f"evolve:rejected:{p['id']}"},
        ]]
        lines = [
            f"Proposal [{p['id']}]: {p['title']} ({p['target_type']}, {p['expected_delta']})",
            f"+ {p['proposed_value']}",
        ]
        if len(pending) > 1:
            lines.append(f"({len(pending) - 1} more pending)")
        return SlashResult(
            handled=True,
            ok=True,
            title="evolve",
            text="\n".join(lines),
            session_id=session_id,
            keyboard=kb,
            data={"proposals": pending},
        )

    if cmd == "/sessions":
        sessions = active_vault.list_sessions(limit=12)
        if not sessions:
            return SlashResult(
                handled=True,
                ok=True,
                title="sessions",
                text=f"No saved sessions yet (active: {session_id}).",
                session_id=session_id,
            )
        lines = [f"Sessions (active: {session_id}):"]
        for s in sessions:
            mark = "*" if s["session_id"] == session_id else " "
            lines.append(f" {mark} {s['session_id']:<26} {s['message_count']} msgs · {s['last_timestamp']}")
        return SlashResult(
            handled=True,
            ok=True,
            title="sessions",
            text="\n".join(lines),
            session_id=session_id,
            data={"sessions": sessions},
        )

    if cmd == "/new":
        if surface == "telegram":
            active_vault.clear_session(session_id)
            return SlashResult(
                handled=True,
                ok=True,
                title="session",
                text=f"Session {session_id} cleared.",
                session_id=session_id,
                cleared=True,
            )
        next_sid = arg or f"{surface}_{len(active_vault.list_sessions()) + 1}"
        return SlashResult(
            handled=True,
            ok=True,
            title="session",
            text=f"Switched to fresh session: {next_sid}",
            session_id=next_sid,
            cleared=True,
        )

    if cmd == "/resume":
        if not arg:
            return SlashResult(
                handled=True,
                ok=False,
                title="session",
                text="Usage: /resume <session_id>",
                emoji="❌",
                session_id=session_id,
            )
        recent = active_vault.get_recent_messages(arg, limit=3)
        lines = [f"Resumed session: {arg} ({len(recent)} recent msg shown)"]
        for m in recent:
            lines.append(f"  [{m['role']}] {m['content'][:120]}")
        return SlashResult(
            handled=True,
            ok=True,
            title="session",
            text="\n".join(lines),
            session_id=arg,
            data={"messages": recent},
        )

    if cmd == "/restart":
        active_vault.clear_session(session_id)
        return SlashResult(
            handled=True,
            ok=True,
            title="restart",
            text=f"Session {session_id} restarted cleanly.",
            session_id=session_id,
            cleared=True,
        )

    if cmd == "/theme":
        from .theme import cycle_theme, get_theme, normalize_theme_name
        current_theme = getattr(active_cfg, "theme", "night") or "night"
        if not arg:
            target_theme = cycle_theme(current_theme)
        else:
            target_theme = normalize_theme_name(arg)
        active_cfg.theme = target_theme
        save_config(active_cfg)
        theme_obj = get_theme(target_theme)
        return SlashResult(
            handled=True,
            ok=True,
            title="theme",
            text=f"Theme set to {theme_obj.display_name}. (Options: /theme night, /theme day, /theme warm)",
            session_id=session_id,
            data={"theme": target_theme, "is_dark": theme_obj.is_dark},
        )

    if cmd == "/soul":
        from .agent.persona import SOUL_PRESETS, load_soul, render_soul_markdown, reset_soul
        from .config import core_home

        home = core_home()
        sub_parts = arg.split()
        sub_act = sub_parts[0].lower() if sub_parts else "show"
        if sub_act == "preset" and len(sub_parts) >= 2:
            preset_name = sub_parts[1].lower()
            if preset_name not in SOUL_PRESETS:
                return SlashResult(
                    handled=True,
                    ok=False,
                    title="soul",
                    text=f"Unknown preset '{preset_name}'. Options: {', '.join(sorted(SOUL_PRESETS))}",
                    session_id=session_id,
                )
            soul = reset_soul(home, preset=preset_name, vault=active_vault)
            return SlashResult(
                handled=True,
                ok=True,
                title="soul",
                text=f"Soul reset to preset '{soul.preset}' (v{soul.version}): {soul.tagline}",
                session_id=session_id,
                data={"soul": soul.to_dict()},
            )
        if sub_act == "reset":
            soul = reset_soul(home, preset="jarvis", vault=active_vault)
            return SlashResult(
                handled=True,
                ok=True,
                title="soul",
                text=f"Soul reset to default 'jarvis' (v{soul.version}).",
                session_id=session_id,
                data={"soul": soul.to_dict()},
            )
        soul = load_soul(home)
        return SlashResult(
            handled=True,
            ok=True,
            title="soul",
            text=render_soul_markdown(soul),
            session_id=session_id,
            data={"soul": soul.to_dict()},
        )

    if cmd == "/env":
        from .agent.env_probe import format_env_summary, probe_environment

        force = arg.strip().lower() in {"refresh", "force", "--force"}
        snap = probe_environment(active_cfg.resolved_workdir(), cfg=active_cfg, force=force)
        lines = [
            format_env_summary(snap),
            f"Workspace: {snap.get('workdir', '')}",
            f"Python: {snap.get('python', '?')} · Terminal: {snap.get('terminal', '?')} · TTY: {snap.get('tty', False)}",
        ]
        return SlashResult(
            handled=True,
            ok=True,
            title="env",
            text="\n".join(lines),
            session_id=session_id,
            data={"environment": snap},
        )

    if cmd == "/connectors":
        from .presets import probe_connectors

        rows = probe_connectors(active_cfg)
        lines = [
            f"- {r['name']}: {'installed' if r['installed'] else 'available'} (env={'ready' if r['env_ready'] else 'missing'}) — {r['description']}"
            for r in rows
        ]
        return SlashResult(
            handled=True,
            ok=True,
            title="connectors",
            text="\n".join(lines),
            session_id=session_id,
            data={"connectors": rows},
        )

    if cmd == "/clear":
        active_vault.clear_session(session_id)
        return SlashResult(
            handled=True,
            ok=True,
            title="clear",
            text=f"Session {session_id} cleared.",
            session_id=session_id,
            cleared=True,
        )

    return SlashResult(handled=False, session_id=session_id)
