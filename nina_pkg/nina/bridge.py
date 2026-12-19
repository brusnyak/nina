"""JSON bridge entrypoint allowing external UIs/servers to execute the unified nina.core runtime."""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

from . import get_version_info
from .agent.checks import run_repo_checks
from .agent.goals import GoalStore
from .agent.runner import run_headless_turn
from .config import core_home, get_api_key_for_provider, load_config, mask_secrets
from .core.models import load_catalog
from .core.types import Event
from .daemon import run_idle_cycle, run_pulse_sweep
from .gateway import SLASH_SPECS, dispatch_slash_command
from .presenter import turn_presentation_meta
from .providers import (
    chat_completion,
    clear_provider_cooldowns,
    configured_fallback_chain,
    discover_models,
    embed_text,
    get_provider_cooldowns,
    resolve_model,
)
from .telegram_bridge import TelegramBotBridge
from .vault import NinaVault

_PROVIDERS = {"nim", "gemini", "openrouter", "litellm", "anthropic", "openai_compatible"}


def _goal_state_payload(daily_cap: int = 300_000) -> dict[str, Any]:
    store = GoalStore(core_home() / "goals.db")
    day = time.strftime("%Y-%m-%d")
    remaining = store.remaining(day, daily_cap)
    return {
        "goals": store.list_goals(),
        "goal_proposals": store.proposals(),
        "daily_budget": {
            "day": day,
            "cap": daily_cap,
            "remaining": remaining,
            "used": max(0, daily_cap - remaining),
        },
    }


def _run_doctor_json(provider_override: str = "") -> dict[str, Any]:
    cfg = load_config()
    if provider_override in _PROVIDERS:
        cfg.provider = provider_override
    vault = NinaVault()
    workdir = cfg.resolved_workdir()
    key = get_api_key_for_provider(cfg.provider)
    models: list[str] = []
    resolved = ""
    chat_ok = False
    chat_sample = ""
    provider_err = ""

    if key:
        try:
            models = discover_models(cfg, chat_only=True)
            resolved = resolve_model(cfg, thinking_level="low")
            ping = chat_completion(
                cfg,
                [{"role": "user", "content": "Reply with exactly: OK"}],
                model_override=resolved,
                max_tokens=128,
                timeout=30.0,
            )
            chat_ok = True
            chat_sample = (ping.get("content") or ping.get("reasoning_content") or "responded").strip()[:120]
        except Exception as err:
            provider_err = mask_secrets(str(err))

    checks = run_repo_checks(workdir, include_tests=True)
    return {
        "provider": cfg.provider,
        "has_key": bool(key),
        "resolved_model": resolved,
        "chat_models_count": len(models),
        "chat_models_sample": models[:10],
        "chat_ok": chat_ok,
        "chat_sample": chat_sample,
        "provider_error": provider_err,
        "checks": checks,
        "vault_stats": vault.stats(),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="nina-bridge")
    sub = parser.add_subparsers(dest="action", required=True)

    turn_p = sub.add_parser("turn")
    turn_p.add_argument("--prompt", required=True)
    turn_p.add_argument("--surface", default="terminal")
    turn_p.add_argument("--provider", default="")
    turn_p.add_argument("--model", default="")
    turn_p.add_argument("--session", default="studio_main")
    turn_p.add_argument("--approve", choices=["auto", "prompt", "plan"], default="")
    turn_p.add_argument("--stream", action="store_true")

    doc_p = sub.add_parser("doctor")
    doc_p.add_argument("--provider", default="")

    test_p = sub.add_parser("test")
    test_p.add_argument("--live", action="store_true")
    test_p.add_argument("--provider", default="")

    pulse_p = sub.add_parser("pulse")
    pulse_p.add_argument("--force", action="store_true")

    clear_p = sub.add_parser("clear-session")
    clear_p.add_argument("--session", default="studio_terminal")

    msg_p = sub.add_parser("session-messages")
    msg_p.add_argument("--session", default="studio_main")
    msg_p.add_argument("--limit", type=int, default=30)

    prop_p = sub.add_parser("resolve-proposal")
    prop_p.add_argument("--id", required=True)
    prop_p.add_argument("--decision", choices=["approved", "rejected"], required=True)

    watch_p = sub.add_parser("toggle-watcher")
    watch_p.add_argument("--id", required=True)

    sub.add_parser("vault-details")
    sub.add_parser("telegram-status")
    sub.add_parser("state")
    sub.add_parser("backup")
    sub.add_parser("backlog")
    bu_p = sub.add_parser("backlog-update")
    bu_p.add_argument("--id", required=True)
    bu_p.add_argument("--status", choices=["queued", "in_progress", "done", "blocked"], required=True)
    bu_p.add_argument("--evidence", default="")
    sub.add_parser("clear-cooldowns")
    restore_p = sub.add_parser("restore")
    restore_p.add_argument("--snapshot", required=True)
    dparse_p = sub.add_parser("digest-parse")
    dparse_p.add_argument("--text", required=True)
    dparse_p.add_argument("--title", default="Daily Digest")
    dparse_p.add_argument("--no-llm", action="store_true")
    drun_p = sub.add_parser("digest-run")
    drun_p.add_argument("--id", default="")
    drun_p.add_argument("--provider", default="")
    drun_p.add_argument("--all", action="store_true")
    drun_p.add_argument("--max-tickets", type=int, default=5)
    kb_p = sub.add_parser("kb-search")
    kb_p.add_argument("--query", required=True)
    kb_p.add_argument("--limit", type=int, default=6)
    kbr_p = sub.add_parser("kb-reindex")
    kbr_p.add_argument("--limit", type=int, default=80)
    wh_p = sub.add_parser("webhook")
    wh_p.add_argument("--channel", required=True)
    wh_p.add_argument("--raw-body", default="")
    wh_p.add_argument("--headers-json", default="{}")
    wh_p.add_argument("--request-url", default="")
    wh_p.add_argument("--provider", default="")
    wh_p.add_argument("--send-reply", action="store_true")
    models_p = sub.add_parser("models")
    models_p.add_argument("--provider", default="")
    sub.add_parser("models-catalog")

    sub.add_parser("goals-list")
    ga_p = sub.add_parser("goal-add")
    ga_p.add_argument("--title", required=True)
    ga_p.add_argument("--acceptance", required=True)
    ga_p.add_argument("--provenance", default="web")
    ga_p.add_argument("--priority", type=int, default=0)
    gap_p = sub.add_parser("goal-approve")
    gap_p.add_argument("--id", type=int, required=True)
    gap_p.add_argument("--yes-outbound", action="store_true")
    grj_p = sub.add_parser("goal-reject")
    grj_p.add_argument("--id", type=int, required=True)
    grj_p.add_argument("--reason", required=True)
    idle_p = sub.add_parser("idle-once")
    idle_p.add_argument("--daily-tokens", type=int, default=300_000)
    idle_p.add_argument("--provider", default="")

    slash_p = sub.add_parser("slash")
    slash_p.add_argument("--command", required=True)
    slash_p.add_argument("--surface", default="terminal")
    slash_p.add_argument("--session", default="studio_main")
    slash_p.add_argument("--provider", default="")

    sub.add_parser("persona-get")
    ps_p = sub.add_parser("persona-save")
    ps_p.add_argument("--json", dest="payload_json", required=True)
    pr_p = sub.add_parser("persona-reset")
    pr_p.add_argument("--preset", default="jarvis")
    pp_p = sub.add_parser("persona-preview")
    pp_p.add_argument("--surface", default="cli")
    env_p = sub.add_parser("environment")
    env_p.add_argument("--force", action="store_true")
    sub.add_parser("connectors")
    wf_p = sub.add_parser("workspace-files")
    wf_p.add_argument("--prefix", default="")
    wf_p.add_argument("--limit", type=int, default=40)
    ef_p = sub.add_parser("evi-feedback")
    ef_p.add_argument("--id", required=True)
    ef_p.add_argument("--decision", choices=["act", "dismiss"], required=True)

    args = parser.parse_args(argv)

    if args.action == "doctor":
        print(json.dumps(_run_doctor_json(args.provider)))
        return 0

    if args.action == "test":
        cfg = load_config()
        if args.provider in _PROVIDERS:
            cfg.provider = args.provider
        workdir = cfg.resolved_workdir()
        checks = run_repo_checks(workdir, include_tests=True)
        payload: dict[str, Any] = {"provider": cfg.provider, "checks": checks}
        if args.live and checks.get("ok"):
            res = run_headless_turn(
                "Use fs_glob to list Python files in nina_pkg/nina and summarize in one sentence.",
                cfg=cfg,
                workdir=workdir,
                session_id="studio_live_test",
                surface="cli",
            )
            payload["live"] = {
                "model": res.model,
                "content": res.content,
                "tools": res.tools,
                "verified": res.verified,
                "tier": res.tier,
                "stop": res.stop,
                "tokens_used": res.tokens_used,
                "duration_ms": res.duration_ms,
            }
        print(json.dumps(payload))
        return 0

    if args.action == "pulse":
        cfg = load_config()
        vault = NinaVault()
        logs = run_pulse_sweep(cfg, vault, force=bool(args.force), notify_telegram=False)
        print(json.dumps({"checked": len(logs), "logs": logs}))
        return 0

    if args.action == "clear-session":
        vault = NinaVault()
        vault.clear_session(args.session)
        print(json.dumps({"ok": True, "session": args.session}))
        return 0

    if args.action == "session-messages":
        vault = NinaVault()
        limit = max(1, min(100, int(args.limit)))
        msgs = vault.get_recent_messages(args.session, limit=limit)
        print(json.dumps({"session": args.session, "messages": msgs}))
        return 0

    if args.action == "resolve-proposal":
        vault = NinaVault()
        out = vault.resolve_proposal(args.id, args.decision)
        if not out:
            print(json.dumps({"ok": False, "error": "Proposal not found"}))
            return 1
        print(json.dumps({"ok": True, **out}))
        return 0

    if args.action == "toggle-watcher":
        vault = NinaVault()
        updated = vault.toggle_watcher(args.id)
        if not updated:
            print(json.dumps({"ok": False, "error": "Watcher not found"}))
            return 1
        print(json.dumps({"ok": True, "watcher": updated}))
        return 0

    if args.action == "vault-details":
        vault = NinaVault()
        with vault._connect() as conn:
            skills = [dict(r) for r in conn.execute("SELECT id, name, description, usage_count, verification_assertion, created_at FROM skills ORDER BY usage_count DESC").fetchall()]
            episodes = [dict(r) for r in conn.execute("SELECT id, goal, surface, voc_tier, voc_score, steps_count, verified, summary, tokens_used, timestamp FROM episodes ORDER BY timestamp DESC LIMIT 25").fetchall()]
        print(
            json.dumps(
                {
                    "facts": vault.query_active("", limit=25),
                    "rules": vault.get_active_rules(),
                    "skills": skills,
                    "episodes": episodes,
                    "org_runs": vault.list_org_runs(limit=10),
                    "proposals": vault.list_proposals(),
                    "backlog": vault.list_backlog(),
                }
            )
        )
        return 0

    if args.action == "telegram-status":
        load_config()
        vault = NinaVault()
        token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
        chat_id_set = bool(
            os.environ.get("TELEGRAM_CHAT_ID", "").strip()
            or (vault.get_setting("telegram_owner_chat_id") or "").strip()
        )
        if not token:
            print(json.dumps({"configured": False, "chat_id_set": chat_id_set}))
            return 0
        try:
            me = TelegramBotBridge(token).get_me()
            print(
                json.dumps(
                    {
                        "configured": True,
                        "ok": True,
                        "username": me.get("username"),
                        "first_name": me.get("first_name"),
                        "chat_id_set": chat_id_set,
                    }
                )
            )
        except Exception as err:
            print(json.dumps({"configured": True, "ok": False, "error": mask_secrets(str(err)), "chat_id_set": chat_id_set}))
        return 0

    if args.action == "backup":
        vault = NinaVault()
        snap = vault.export_snapshot()
        print(json.dumps({"ok": True, **snap}))
        return 0

    if args.action == "restore":
        vault = NinaVault()
        snap_path = Path(args.snapshot).expanduser().resolve()
        if not snap_path.exists() or not snap_path.is_file():
            print(json.dumps({"ok": False, "error": f"Snapshot not found: {args.snapshot}"}))
            return 1
        restored = vault.import_snapshot(snap_path)
        print(json.dumps({"ok": True, "path": str(snap_path), "restored": restored}))
        return 0

    if args.action == "clear-cooldowns":
        clear_provider_cooldowns()
        print(json.dumps({"ok": True}))
        return 0

    if args.action == "digest-parse":
        from .digest import parse_daily_digest

        cfg = load_config()
        vault = NinaVault()
        res = parse_daily_digest(args.text, vault, cfg=cfg, title=args.title, use_llm=not bool(args.no_llm))
        print(json.dumps({"ok": True, **res}))
        return 0

    if args.action == "digest-run":
        from .digest import run_digest_all, run_digest_ticket

        cfg = load_config()
        if args.provider in _PROVIDERS:
            cfg.provider = args.provider
        vault = NinaVault()
        if getattr(args, "all", False):
            res = run_digest_all(
                cfg,
                vault,
                max_tickets=max(1, min(20, int(args.max_tickets))),
                surface="terminal",
            )
        else:
            res = run_digest_ticket(cfg, vault, ticket_id=args.id.strip() or None, surface="terminal")
        print(json.dumps(res))
        return 0

    if args.action == "kb-search":
        cfg = load_config()
        vault = NinaVault()
        q_emb = None
        if os.environ.get("NINA_NO_NET") != "1":
            q_emb = embed_text(cfg, args.query, input_type="query")
        chunks = vault.search_kb(args.query, limit=max(1, min(20, int(args.limit))), query_embedding=q_emb)
        print(json.dumps({"ok": True, "chunks": chunks}))
        return 0

    if args.action == "kb-reindex":
        from .storage_backends import reindex_kb_embeddings

        cfg = load_config()
        vault = NinaVault()
        res = reindex_kb_embeddings(vault, cfg, limit=int(args.limit))
        print(json.dumps(res))
        return 0

    if args.action == "webhook":
        from .channels import send_channel_reply, verify_webhook_signature
        from .gateway import normalize_webhook_envelope

        cfg = load_config()
        if args.provider in _PROVIDERS:
            cfg.provider = args.provider
        try:
            headers = json.loads(args.headers_json) if args.headers_json else {}
        except json.JSONDecodeError:
            headers = {}
        raw_body = args.raw_body or ""
        try:
            payload = json.loads(raw_body) if raw_body.strip() else {}
        except json.JSONDecodeError:
            payload = {}
        if not isinstance(payload, dict):
            payload = {}

        sig_res = verify_webhook_signature(
            args.channel,
            headers if isinstance(headers, dict) else {},
            raw_body,
            request_url=args.request_url,
            form_params={str(k): str(v) for k, v in payload.items()},
        )
        if not sig_res.get("ok"):
            print(json.dumps({"ok": False, "status_code": 401, "error": sig_res.get("reason", "Unauthorized webhook")}))
            return 1

        if args.channel.strip().lower() == "slack" and payload.get("type") == "url_verification" and payload.get("challenge"):
            print(json.dumps({"ok": True, "challenge": str(payload["challenge"]), "signature": sig_res}))
            return 0

        env = normalize_webhook_envelope(args.channel, payload)
        if not env.text.strip():
            print(json.dumps({"ok": True, "ignored": True, "reason": "no text payload", "signature": sig_res}))
            return 0

        vault = NinaVault()
        session = env.resolved_session_id()[:64]
        clean_text = env.text.strip()
        if clean_text.startswith("/"):
            slash_res = dispatch_slash_command(clean_text, cfg=cfg, vault=vault, surface=env.channel, session_id=session)
            reply_text = slash_res.text
            out_payload: dict[str, Any] = {
                "ok": slash_res.ok,
                "handled": slash_res.handled,
                "channel": env.channel,
                "session": session,
                "signature": sig_res,
                "title": slash_res.title,
                "text": slash_res.text,
            }
        else:
            res = run_headless_turn(clean_text, cfg=cfg, vault=vault, session_id=session, surface=env.channel)
            reply_text = res.content
            out_payload = {
                "ok": True,
                "channel": env.channel,
                "session": session,
                "signature": sig_res,
                "content": res.content,
                "verified": res.verified,
                "tier": res.tier,
                "stop": res.stop,
                "model": res.model,
                "provider_used": res.provider_used or cfg.provider,
                "tokens_used": res.tokens_used,
            }

        if args.send_reply:
            try:
                out_payload["outbound"] = send_channel_reply(env.channel, env.peer_id, reply_text, metadata=env.metadata)
            except Exception as err:
                out_payload["outbound"] = {"sent": False, "error": mask_secrets(str(err))}

        print(json.dumps(out_payload))
        return 0

    if args.action == "backlog":
        vault = NinaVault()
        print(json.dumps({"backlog": vault.list_backlog()}))
        return 0

    if args.action == "backlog-update":
        vault = NinaVault()
        updated = vault.update_backlog_ticket(
            args.id,
            status=args.status,
            verification_evidence=args.evidence or None,
        )
        if not updated:
            print(json.dumps({"ok": False, "error": "Backlog ticket not found"}))
            return 1
        print(json.dumps({"ok": True, "ticket": updated}))
        return 0

    if args.action == "models":
        cfg = load_config()
        if args.provider in _PROVIDERS:
            cfg.provider = args.provider
        try:
            models = discover_models(cfg, chat_only=True)
            print(json.dumps({"ok": True, "provider": cfg.provider, "models": models[:30]}))
        except Exception as err:
            print(json.dumps({"ok": False, "provider": cfg.provider, "models": [], "error": mask_secrets(str(err))}))
        return 0

    if args.action == "models-catalog":
        print(json.dumps(load_catalog(core_home())))
        return 0

    if args.action == "goals-list":
        print(json.dumps({"ok": True, **_goal_state_payload()}))
        return 0

    if args.action == "goal-add":
        store = GoalStore(core_home() / "goals.db")
        try:
            gid = store.add(
                title=args.title,
                acceptance=args.acceptance,
                provenance=args.provenance,
                priority=int(args.priority),
            )
            print(json.dumps({"ok": True, "goal_id": gid, **_goal_state_payload()}))
            return 0
        except ValueError as err:
            print(json.dumps({"ok": False, "error": str(err)}))
            return 1

    if args.action == "goal-approve":
        store = GoalStore(core_home() / "goals.db")
        try:
            store.approve(int(args.id), yes_outbound=bool(args.yes_outbound))
            print(json.dumps({"ok": True, **_goal_state_payload()}))
            return 0
        except ValueError as err:
            print(json.dumps({"ok": False, "error": str(err)}))
            return 1

    if args.action == "goal-reject":
        store = GoalStore(core_home() / "goals.db")
        try:
            store.reject(int(args.id), args.reason)
            print(json.dumps({"ok": True, **_goal_state_payload()}))
            return 0
        except ValueError as err:
            print(json.dumps({"ok": False, "error": str(err)}))
            return 1

    if args.action == "idle-once":
        cfg = load_config()
        if args.provider in _PROVIDERS:
            cfg.provider = args.provider
        vault = NinaVault()
        rep = run_idle_cycle(cfg, vault, daily_tokens=max(1000, int(args.daily_tokens)), execute_goals=True)
        print(json.dumps({"ok": True, "report": rep, **_goal_state_payload(max(1000, int(args.daily_tokens)))}))
        return 0

    if args.action == "slash":
        cfg = load_config()
        if args.provider in _PROVIDERS:
            cfg.provider = args.provider
        vault = NinaVault()
        res = dispatch_slash_command(
            args.command,
            cfg=cfg,
            vault=vault,
            surface=args.surface,
            session_id=args.session,
        )
        print(
            json.dumps(
                {
                    "handled": res.handled,
                    "ok": res.ok,
                    "title": res.title,
                    "text": res.text,
                    "session_id": res.session_id,
                    "cleared": res.cleared,
                    "data": res.data,
                }
            )
        )
        return 0

    if args.action == "persona-get":
        from .agent.env_probe import format_env_summary, probe_environment
        from .agent.persona import SOUL_PRESETS, SURFACES, compile_soul_block, estimate_tokens, load_soul, render_soul_markdown

        cfg = load_config()
        soul = load_soul(core_home())
        env_snap = probe_environment(cfg.resolved_workdir(), cfg=cfg)
        env_summary = format_env_summary(env_snap)
        compiled = compile_soul_block(soul, surface="cli", env_summary=env_summary)
        print(
            json.dumps(
                {
                    "ok": True,
                    "soul": soul.to_dict(),
                    "presets": [{"id": k, **v} for k, v in SOUL_PRESETS.items()],
                    "surfaces": list(SURFACES),
                    "markdown": render_soul_markdown(soul),
                    "compiled_preview": compiled,
                    "token_estimate": estimate_tokens(compiled),
                    "environment": env_snap,
                }
            )
        )
        return 0

    if args.action == "persona-save":
        from .agent.env_probe import format_env_summary, probe_environment
        from .agent.persona import SOUL_PRESETS, compile_soul_block, estimate_tokens, render_soul_markdown, save_soul

        try:
            payload = json.loads(args.payload_json)
        except json.JSONDecodeError as err:
            print(json.dumps({"ok": False, "error": f"Invalid persona JSON: {err}"}))
            return 1
        if not isinstance(payload, dict):
            print(json.dumps({"ok": False, "error": "Persona payload must be a JSON object."}))
            return 1
        cfg = load_config()
        vault = NinaVault()
        soul = save_soul(core_home(), payload, vault=vault)
        env_snap = probe_environment(cfg.resolved_workdir(), cfg=cfg)
        compiled = compile_soul_block(soul, surface="cli", env_summary=format_env_summary(env_snap))
        print(
            json.dumps(
                {
                    "ok": True,
                    "soul": soul.to_dict(),
                    "presets": [{"id": k, **v} for k, v in SOUL_PRESETS.items()],
                    "markdown": render_soul_markdown(soul),
                    "compiled_preview": compiled,
                    "token_estimate": estimate_tokens(compiled),
                }
            )
        )
        return 0

    if args.action == "persona-reset":
        from .agent.env_probe import format_env_summary, probe_environment
        from .agent.persona import SOUL_PRESETS, compile_soul_block, estimate_tokens, render_soul_markdown, reset_soul

        preset = str(args.preset or "jarvis").strip().lower()
        if preset not in SOUL_PRESETS:
            print(json.dumps({"ok": False, "error": f"Unknown preset '{preset}'."}))
            return 1
        cfg = load_config()
        vault = NinaVault()
        soul = reset_soul(core_home(), preset=preset, vault=vault)
        env_snap = probe_environment(cfg.resolved_workdir(), cfg=cfg)
        compiled = compile_soul_block(soul, surface="cli", env_summary=format_env_summary(env_snap))
        print(
            json.dumps(
                {
                    "ok": True,
                    "soul": soul.to_dict(),
                    "presets": [{"id": k, **v} for k, v in SOUL_PRESETS.items()],
                    "markdown": render_soul_markdown(soul),
                    "compiled_preview": compiled,
                    "token_estimate": estimate_tokens(compiled),
                }
            )
        )
        return 0

    if args.action == "persona-preview":
        from .agent.env_probe import format_env_summary, probe_environment
        from .agent.persona import SURFACES, compile_soul_block, estimate_tokens, load_soul

        surface = str(args.surface or "cli").strip().lower()
        if surface not in SURFACES:
            surface = "cli"
        cfg = load_config()
        soul = load_soul(core_home())
        env_snap = probe_environment(cfg.resolved_workdir(), cfg=cfg)
        compiled = compile_soul_block(soul, surface=surface, env_summary=format_env_summary(env_snap))
        print(
            json.dumps(
                {
                    "ok": True,
                    "surface": surface,
                    "compiled_preview": compiled,
                    "token_estimate": estimate_tokens(compiled),
                }
            )
        )
        return 0

    if args.action == "environment":
        from .agent.env_probe import format_env_summary, probe_environment

        cfg = load_config()
        snap = probe_environment(cfg.resolved_workdir(), cfg=cfg, force=bool(args.force))
        print(json.dumps({"ok": True, "environment": snap, "summary": format_env_summary(snap)}))
        return 0

    if args.action == "connectors":
        from .presets import probe_connectors

        cfg = load_config()
        print(json.dumps({"ok": True, "connectors": probe_connectors(cfg)}))
        return 0

    if args.action == "workspace-files":
        cfg = load_config()
        root = cfg.resolved_workdir()
        prefix = str(args.prefix or "").strip().lstrip("./").lower()
        limit = max(1, min(100, int(args.limit)))
        skip_dirs = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", ".pytest_cache", ".mypy_cache"}
        files: list[str] = []
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted(d for d in dirnames if d not in skip_dirs and not d.startswith(".nina"))
            for fname in sorted(filenames):
                if fname == ".env" or fname.startswith(".env."):
                    continue
                rel = os.path.relpath(os.path.join(dirpath, fname), root).replace(os.sep, "/")
                if prefix and prefix not in rel.lower():
                    continue
                files.append(rel)
                if len(files) >= limit:
                    break
            if len(files) >= limit:
                break
        print(json.dumps({"ok": True, "files": files}))
        return 0

    if args.action == "evi-feedback":
        vault = NinaVault()
        fb = vault.record_evi_feedback(args.id, args.decision)
        if not fb:
            print(json.dumps({"ok": False, "error": "EVI log entry not found"}))
            return 1
        print(json.dumps({"ok": True, "feedback": fb, "evi_feedback": vault.list_evi_feedback_map()}))
        return 0

    if args.action == "state":
        from .channels import channels_status
        from .service import service_status
        from .storage_backends import detect_kb_backends

        cfg = load_config()
        vault = NinaVault()
        print(
            json.dumps(
                {
                    "version": get_version_info()["display"],
                    "provider": cfg.provider,
                    "model": cfg.model or "auto",
                    "approval_mode": getattr(cfg, "approval_mode", "auto"),
                    "theme": getattr(cfg, "theme", "night"),
                    "available_themes": ["night", "day", "warm"],
                    "workdir": str(cfg.resolved_workdir()),
                    "evi_threshold": cfg.evi_threshold,
                    "has_nvidia_key": bool(get_api_key_for_provider("nim")),
                    "has_gemini_key": bool(get_api_key_for_provider("gemini")),
                    "has_openrouter_key": bool(get_api_key_for_provider("openrouter")),
                    "has_litellm_key": bool(get_api_key_for_provider("litellm")),
                    "has_anthropic_key": bool(get_api_key_for_provider("anthropic")),
                    "has_telegram_token": bool(os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()),
                    "fallback_chain": configured_fallback_chain(cfg),
                    "provider_cooldowns": get_provider_cooldowns(),
                    "channels": channels_status(),
                    "kb_backends": detect_kb_backends(),
                    "service": service_status(),
                    "slash_commands": SLASH_SPECS,
                    "stats": vault.stats(),
                    "eval_summary": vault.eval_summary(limit=20),
                    "watchers": vault.list_watchers(),
                    "evi_logs": vault.list_evi_logs(limit=15),
                    "evi_feedback": vault.list_evi_feedback_map(),
                    "proposals": vault.list_proposals(),
                    "sessions": vault.list_sessions(),
                    "backlog": vault.list_backlog(),
                    "digests": vault.list_digests(limit=10),
                    "checkpoints": vault.list_checkpoints(limit=10),
                    "models_catalog": load_catalog(core_home()),
                    **_goal_state_payload(),
                }
            )
        )
        return 0

    if args.action == "turn":
        cfg = load_config()
        if args.provider in _PROVIDERS:
            cfg.provider = args.provider
        if getattr(args, "model", ""):
            cfg.model = args.model
        if getattr(args, "approve", ""):
            cfg.approval_mode = args.approve
        vault = NinaVault()
        stream_mode = bool(getattr(args, "stream", False))

        def _emit_stream(ev: dict[str, Any]) -> None:
            print(json.dumps(ev), flush=True)

        tool_starts: dict[str, float] = {}
        tool_targets: dict[str, str] = {}

        def _on_core_event(ev: Event) -> None:
            if not stream_mode:
                return
            k, d = ev.kind, ev.data
            if k == "planner_decision":
                _emit_stream({"type": "planner_decision", **d})
                _emit_stream({"type": "status", "message": f"tier={d.get('tier', 'mid')} · plan={d.get('planned')}"})
            elif k == "plan":
                _emit_stream({"type": "plan", **d})
            elif k == "reasoning":
                _emit_stream({"type": "reasoning", "delta": str(d.get("text") or "")})
            elif k == "text_delta":
                _emit_stream({"type": "token", "delta": str(d.get("text") or "")})
            elif k == "tool_start":
                cid = str(d.get("id") or "")
                tool_starts[cid] = time.perf_counter()
                a = d.get("args") or {}
                tool_targets[cid] = str(a.get("path") or a.get("cmd") or a.get("query") or a.get("url") or a.get("pattern") or "")[:80]
                _emit_stream({"type": "tool_start", **d})
            elif k == "tool_end":
                cid = str(d.get("id") or "")
                dur = int(round((time.perf_counter() - tool_starts.pop(cid, time.perf_counter())) * 1000))
                tr = {"name": str(d.get("name") or "?"), "target": tool_targets.pop(cid, ""), "ok": bool(d.get("ok", False)), "duration_ms": dur}
                _emit_stream({"type": "tool", "trace": tr})
                _emit_stream({"type": "tool_end", **d})
            elif k in {"checkpoint", "auto_check", "repair_round", "budget_extension", "verification", "turn_end"}:
                _emit_stream({"type": k, **d})

        if stream_mode:
            _emit_stream({"type": "status", "message": f"running core turn ({cfg.provider})"})

        try:
            res = run_headless_turn(
                args.prompt,
                cfg=cfg,
                vault=vault,
                session_id=args.session,
                surface=args.surface,
                requested_model=getattr(args, "model", "") or None,
                on_event=_on_core_event if stream_mode else None,
            )
        except KeyboardInterrupt:
            if stream_mode:
                _emit_stream({"type": "error", "error": "Aborted", "aborted": True})
            else:
                print(json.dumps({"aborted": True}))
            return 130
        except Exception as err:
            err_msg = mask_secrets(str(err))
            if stream_mode:
                _emit_stream({"type": "error", "error": err_msg})
            else:
                print(json.dumps({"error": err_msg}))
            return 1

        new_proposals = [
            p for p in vault.list_proposals(status="pending") if p.get("id") in set(res.proposed_ids)
        ]
        pres = turn_presentation_meta(res)
        out = {
            "content": res.content,
            "reasoning_content": res.reasoning_content,
            "model": res.model,
            "provider_used": res.provider_used or cfg.provider,
            "fallback_from": res.fallback_from,
            "tier": res.tier,
            "stop": res.stop,
            "verified": res.verified,
            "verification_note": res.verification_note,
            "edited": res.edited,
            "steps": res.steps,
            "rolled_back": res.rolled_back,
            "proposed_ids": res.proposed_ids,
            "new_proposals": new_proposals,
            "org_run": res.org_run,
            "tokens_used": res.tokens_used,
            "duration_ms": res.duration_ms,
            "tools": res.tools,
            "trace": res.trace,
            "eval_score": res.eval_score,
            "eval_flags": res.eval_flags,
            "approval_mode": res.approval_mode,
            **pres,
        }
        if stream_mode:
            _emit_stream({"type": "result", "data": out})
        else:
            print(json.dumps(out))
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
