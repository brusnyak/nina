"""JSON bridge entrypoint allowing external UIs/servers to execute the canonical Python Nina kernel."""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

from .config import get_api_key_for_provider, load_config, save_config
from .daemon import run_pulse_sweep
from .kernel import NinaKernel
from .providers import chat_completion, discover_models, resolve_model
from .telegram_bridge import TelegramBotBridge
from .tools import run_repo_checks
from .vault import NinaVault


def _run_doctor_json(provider_override: str = "") -> dict[str, Any]:
    cfg = load_config()
    if provider_override in {"nim", "gemini", "openrouter", "openai_compatible"}:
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
            provider_err = str(err)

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
    turn_p.add_argument("--session", default="studio_main")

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

    args = parser.parse_args(argv)

    if args.action == "doctor":
        print(json.dumps(_run_doctor_json(args.provider)))
        return 0

    if args.action == "test":
        cfg = load_config()
        if args.provider in {"nim", "gemini", "openrouter", "openai_compatible"}:
            cfg.provider = args.provider
        workdir = cfg.resolved_workdir()
        checks = run_repo_checks(workdir, include_tests=True)
        payload: dict[str, Any] = {"provider": cfg.provider, "checks": checks}
        if args.live and checks.get("ok"):
            kernel = NinaKernel(cfg, workdir=workdir, session_id="studio_live_test")
            res = kernel.run_turn(
                "Use fs_glob to list Python files in nina_pkg/nina and summarize in one sentence.",
                surface="cli",
            )
            payload["live"] = {
                "model": res.model,
                "content": res.content,
                "tools": res.tools,
                "verified": res.verified,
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
            print(json.dumps({"configured": True, "ok": False, "error": str(err), "chat_id_set": chat_id_set}))
        return 0

    if args.action == "state":
        cfg = load_config()
        vault = NinaVault()
        print(
            json.dumps(
                {
                    "provider": cfg.provider,
                    "model": cfg.model or "auto",
                    "workdir": str(cfg.resolved_workdir()),
                    "evi_threshold": cfg.evi_threshold,
                    "has_nvidia_key": bool(get_api_key_for_provider("nim")),
                    "has_gemini_key": bool(get_api_key_for_provider("gemini")),
                    "has_openrouter_key": bool(get_api_key_for_provider("openrouter")),
                    "has_telegram_token": bool(os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()),
                    "stats": vault.stats(),
                    "watchers": vault.list_watchers(),
                    "evi_logs": vault.list_evi_logs(limit=15),
                    "proposals": vault.list_proposals(),
                    "sessions": vault.list_sessions(),
                }
            )
        )
        return 0

    if args.action == "turn":
        from .config import mask_secrets

        cfg = load_config()
        if args.provider in {"nim", "gemini", "openrouter", "openai_compatible"}:
            cfg.provider = args.provider
        vault = NinaVault()
        kernel = NinaKernel(cfg, vault=vault, session_id=args.session)
        try:
            res = kernel.run_turn(args.prompt, surface=args.surface)
        except KeyboardInterrupt:
            print(json.dumps({"aborted": True}))
            return 130
        except Exception as err:
            print(json.dumps({"error": mask_secrets(str(err))}))
            return 1
        new_proposals = [
            p for p in vault.list_proposals(status="pending") if p.get("id") in set(res.proposed_ids)
        ]
        out = {
            "content": res.content,
            "model": res.model,
            "verified": res.verified,
            "verification_note": res.verification_note,
            "rolled_back": res.rolled_back,
            "proposed_ids": res.proposed_ids,
            "new_proposals": new_proposals,
            "org_run": res.org_run,
            "tokens_used": res.tokens_used,
            "duration_ms": res.duration_ms,
            "tools": res.tools,
            "voc": {
                "tier": res.voc.tier,
                "thinking_level": res.voc.thinking_level,
                "provider": "nvidia" if res.voc.provider == "nim" else res.voc.provider,
                "model": res.voc.model,
                "voc_score": res.voc.voc_score,
                "ambiguity": res.voc.ambiguity,
                "mutation_risk": res.voc.mutation_risk,
                "skill_match_score": res.voc.skill_match_score,
                "matched_skill_name": res.voc.matched_skill_name,
                "rationale": res.voc.rationale,
            },
        }
        print(json.dumps(out))
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
