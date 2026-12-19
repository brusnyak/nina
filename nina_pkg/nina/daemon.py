"""Standalone Proactive EVI Watcher Daemon for Nina (local checks, GitHub releases/commits, Telegram alerts)."""
from __future__ import annotations

import json
import os
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .agent.checks import run_repo_checks
from .agent.web import web_search
from .config import NinaConfig, core_home, get_api_key_for_provider, mask_secrets
from .core.types import ToolCtx
from .providers import chat_completion
from .telegram_bridge import TelegramBotBridge
from .vault import NinaVault


def _fetch_watcher_snapshot(
    watcher: dict[str, Any],
    workdir: Path,
    vault: NinaVault | None = None,
) -> tuple[str, str | None, bool] | None:
    """Return (digest, url, is_urgent_failure) or None if unavailable."""
    kind = watcher["kind"]
    target = watcher["target"]

    if kind == "local_checks":
        res = run_repo_checks(workdir, include_tests=True)
        ok = bool(res.get("ok"))
        stage = str(res.get("stage", "checks"))
        if ok:
            return (f"LOCAL_OK:{stage}", None, False)
        err_snip = (res.get("stderr") or res.get("stdout") or "check failed").strip()[:260]
        return (f"LOCAL_FAIL:{stage}:{err_snip}", None, True)

    if kind == "daily_checkin":
        active_vault = vault or NinaVault()
        open_items = [t for t in active_vault.list_backlog() if t.get("status") in {"queued", "in_progress"}]
        top = ", ".join(t["title"][:48] for t in open_items[:3]) or "no queued items"
        eval_info = active_vault.eval_summary(limit=15)
        drift_note = ""
        urgent = False
        if eval_info.get("consecutive_failures", 0) >= 2:
            drift_note = f" | Alert: {eval_info['consecutive_failures']} consecutive low-score/unverified turns (run /eval)."
            urgent = True
        digest = (
            f"Open Runway items ({len(open_items)}): {top}.{drift_note} "
            "Reply with today's wins or run /digest to queue next."
        )
        return (digest[:280], None, urgent)

    if kind == "workspace_drift":
        active_vault = vault or NinaVault()
        marker_hits = 0
        file_count = 0
        skip = {".git", "node_modules", "__pycache__", "dist", ".venv", "venv"}
        for dirpath, dirnames, filenames in os.walk(workdir):
            dirnames[:] = [d for d in dirnames if d not in skip and not d.startswith(".nina")]
            for fname in filenames:
                if not fname.endswith((".py", ".ts", ".tsx", ".js")):
                    continue
                file_count += 1
                if file_count > 1200:
                    break
                try:
                    txt = Path(dirpath, fname).read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                if any(tok in txt for tok in ("FIXME:", "BUG:", "XXX:")):
                    marker_hits += 1
            if file_count > 1200:
                break
        eval_info = active_vault.eval_summary(limit=12)
        consec = int(eval_info.get("consecutive_failures", 0) or 0)
        pending_props = len(active_vault.list_proposals(status="pending"))
        if marker_hits == 0 and consec == 0 and pending_props == 0:
            return (f"WORKSPACE_STEADY:{file_count}files", None, False)
        parts = [f"files={file_count}"]
        if marker_hits:
            parts.append(f"markers={marker_hits}")
        if consec:
            parts.append(f"eval_failures={consec}")
        if pending_props:
            parts.append(f"pending_proposals={pending_props}")
        urgent = consec >= 2
        return ("DRIFT:" + " ".join(parts), None, urgent)

    if kind == "ai_topic" and target.strip():
        search_res = web_search(ToolCtx(workdir=workdir), {"query": target, "max_results": 3})
        items = search_res.get("results") or []
        if items:
            top = items[0]
            digest = f"{top.get('title', '')}: {top.get('snippet', '')}"[:280]
            return (digest, str(top.get("url") or ""), False)
        return None

    if kind == "github_repo" and "/" in target:
        headers = {"Accept": "application/vnd.github+json", "User-Agent": "nina-evi-daemon/0.4"}
        gh_tok = os.environ.get("GITHUB_TOKEN", "").strip()
        if gh_tok:
            headers["Authorization"] = f"Bearer {gh_tok}"

        try:
            req = urllib.request.Request(f"https://api.github.com/repos/{target}/releases?per_page=1", headers=headers)
            with urllib.request.urlopen(req, timeout=8.0) as resp:
                releases = json.loads(resp.read().decode("utf-8"))
            if isinstance(releases, list) and releases:
                latest = releases[0]
                digest = f"Release {latest.get('tag_name')} ({latest.get('name', '')}) {latest.get('published_at', '')}: {str(latest.get('body') or '')[:260]}"
                return (digest, str(latest.get("html_url") or ""), False)
        except Exception:
            pass

        try:
            req = urllib.request.Request(f"https://api.github.com/repos/{target}/commits?per_page=1", headers=headers)
            with urllib.request.urlopen(req, timeout=8.0) as resp:
                commits = json.loads(resp.read().decode("utf-8"))
            if isinstance(commits, list) and commits:
                c = commits[0]
                sha = str(c.get("sha") or "")[:7]
                commit_info = c.get("commit") or {}
                msg = str(commit_info.get("message") or "").splitlines()[0][:180]
                date = (commit_info.get("author") or {}).get("date", "")
                return (f"Commit {sha} ({date}): {msg}", str(c.get("html_url") or ""), False)
        except Exception:
            return None

    return None


def _score_evi(
    cfg: NinaConfig,
    vault: NinaVault,
    watcher: dict[str, Any],
    digest: str,
    is_unchanged: bool,
    is_urgent_failure: bool,
) -> dict[str, Any]:
    if is_unchanged and not is_urgent_failure:
        return {
            "novelty": 0.05,
            "actionability": 0.15,
            "urgency": 0.10,
            "interruption_cost": 0.25,
            "summary": f"No new changes on {watcher['label']}.",
        }

    if is_urgent_failure:
        return {
            "novelty": 0.95,
            "actionability": 0.95,
            "urgency": 0.90,
            "interruption_cost": 0.15,
            "summary": f"Self-checks failed: {digest[:240]}",
        }

    if not get_api_key_for_provider(cfg.provider):
        return {
            "novelty": 0.72,
            "actionability": 0.75,
            "urgency": 0.65,
            "interruption_cost": 0.22,
            "summary": digest[:220],
        }

    try:
        facts = "; ".join(f"{f['subject']} {f['predicate']}: {f['object']}" for f in vault.query_active("", limit=4))
        prompt = (
            "Score this proactive watcher update for a developer running Nina (a standalone Python autonomous agent).\n"
            f"User context: {facts}\n"
            f"Watcher: {watcher['label']} ({watcher['kind']})\n"
            f"New digest: {digest}\n"
            f"Previous digest: {watcher.get('last_digest') or '(first check)'}\n\n"
            "Return ONLY a JSON object with keys: novelty (0-1), actionability (0-1), urgency (0-1), "
            "interruption_cost (0-1, default ~0.22), summary (1 concise actionable sentence)."
        )
        res = chat_completion(
            cfg,
            [{"role": "user", "content": prompt}],
            thinking_level="low",
            max_tokens=220,
            timeout=25.0,
        )
        raw = (res.get("content") or "").strip()
        start = raw.find("{")
        end = raw.rfind("}")
        parsed = json.loads(raw[start : end + 1]) if start >= 0 and end > start else {}

        def _clamp(val: Any, default: float) -> float:
            try:
                num = float(val)
                return max(0.0, min(1.0, num))
            except (TypeError, ValueError):
                return default

        return {
            "novelty": _clamp(parsed.get("novelty"), 0.7),
            "actionability": _clamp(parsed.get("actionability"), 0.75),
            "urgency": _clamp(parsed.get("urgency"), 0.65),
            "interruption_cost": _clamp(parsed.get("interruption_cost"), 0.22),
            "summary": str(parsed.get("summary") or digest)[:260],
        }
    except Exception:
        return {
            "novelty": 0.7,
            "actionability": 0.75,
            "urgency": 0.65,
            "interruption_cost": 0.22,
            "summary": digest[:220],
        }


def run_pulse_sweep(
    cfg: NinaConfig,
    vault: NinaVault,
    *,
    force: bool = False,
    notify_telegram: bool = True,
) -> list[dict[str, Any]]:
    """Evaluate enabled watchers once and emit proactive alerts when EVI > threshold."""
    workdir = cfg.resolved_workdir()
    now_ts = datetime.now(timezone.utc).timestamp()
    logs: list[dict[str, Any]] = []

    for watcher in vault.list_watchers():
        if not watcher.get("enabled"):
            continue
        cooldown_until = watcher.get("cooldown_until")
        if not force and cooldown_until:
            try:
                if datetime.fromisoformat(cooldown_until).timestamp() > now_ts:
                    continue
            except ValueError:
                pass

        try:
            if watcher["kind"] in {"daily_checkin", "workspace_drift"}:
                snap = _fetch_watcher_snapshot(watcher, workdir, vault=vault)
            else:
                snap = _fetch_watcher_snapshot(watcher, workdir)
            if snap is None:
                continue
            digest, url, is_urgent_failure = snap
            is_unchanged = bool(watcher.get("last_digest") and watcher["last_digest"] == digest)
            scored = _score_evi(cfg, vault, watcher, digest, is_unchanged, is_urgent_failure)
        except Exception:
            continue

        bias = vault.get_evi_bias(watcher["id"]) if hasattr(vault, "get_evi_bias") else 0.0
        evi_score = round(
            scored["novelty"] * scored["actionability"] * scored["urgency"] - scored["interruption_cost"] + bias,
            3,
        )
        threshold = float(cfg.evi_threshold)
        dispatched = evi_score > threshold

        log_entry = vault.add_evi_log(
            watcher_id=watcher["id"],
            watcher_label=watcher["label"],
            novelty=scored["novelty"],
            actionability=scored["actionability"],
            urgency=scored["urgency"],
            interruption_cost=scored["interruption_cost"],
            evi_score=evi_score,
            threshold=threshold,
            dispatched=dispatched,
            summary=scored["summary"],
            url=url,
        )
        logs.append(log_entry)
        vault.update_watcher_digest(watcher["id"], digest, cooldown_minutes=180 if dispatched else 30)

        if dispatched:
            alert_text = f"[Pulse · {watcher['label']} · EVI {evi_score:.2f}] {scored['summary']}"
            if url:
                alert_text += f"\nSource: {url}"
            vault.add_message(
                session_id="cli_main",
                role="system_alert",
                surface="daemon",
                content=alert_text,
            )
            tg_chat_id = (
                os.environ.get("TELEGRAM_CHAT_ID", "").strip()
                or (vault.get_setting("telegram_owner_chat_id") or "").strip()
            )
            tg_token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
            if notify_telegram and tg_chat_id and tg_token:
                alert_kb = [[
                    {"text": "Run Pulse", "callback_data": "daemon:pulse"},
                    {"text": "Acknowledge", "callback_data": "daemon:ack"},
                ]]
                try:
                    TelegramBotBridge(tg_token).send_reply(tg_chat_id, alert_text, inline_keyboard=alert_kb)
                except Exception:
                    pass

    return logs


def run_idle_cycle(
    cfg: NinaConfig,
    vault: NinaVault | None = None,
    *,
    daily_tokens: int = 300_000,
    execute_goals: bool = True,
) -> dict[str, Any]:
    """Run proactive goal intake (to proposals) and at most one bounded GoalStore step."""
    from .agent.goals import GoalStore
    from .agent.idle import make_verifier, run_once
    from .agent.intake import run_intake
    from .agent.runner import run_headless_turn

    home = core_home()
    workdir = cfg.resolved_workdir()
    active_vault = vault or NinaVault()
    store = GoalStore(home / "goals.db")
    import inspect
    params = inspect.signature(run_intake).parameters
    if "vault" in params or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
        proposed = run_intake(store, workdir, vault=active_vault)
    else:
        proposed = run_intake(store, workdir)
    if not execute_goals or not get_api_key_for_provider(cfg.provider):
        return {"ran": False, "why": "intake_only" if execute_goals else "skipped", "new_proposals": proposed}

    def goal_turn(g: dict[str, Any]) -> tuple[str, int]:
        prompt = (
            f"Work on this goal. Title: {g['title']}\n"
            f"Acceptance (checked by supervisor, not by you): {g['acceptance']}\n"
            f"Next action hint: {g.get('next_action') or 'none'}\n"
            "Do the work with your tools, then report in 3 lines."
        )
        res = run_headless_turn(
            prompt,
            cfg=cfg,
            vault=vault,
            workdir=workdir,
            home=home,
            session_id=f"goal-{g['id']}",
            surface="daemon",
            token_budget=60_000,
        )
        return res.content, res.tokens_used

    rep = run_once(store, time.time(), daily_tokens, time.strftime("%Y-%m-%d"), goal_turn, make_verifier(workdir))
    rep["new_proposals"] = proposed
    return rep


def run_daemon_loop(cfg: NinaConfig, vault: NinaVault, interval_seconds: int = 300) -> None:
    print(f"Nina proactive EVI + Goal daemon active (interval={interval_seconds}s, threshold={cfg.evi_threshold}). Ctrl+C to stop.")
    while True:
        try:
            logs = run_pulse_sweep(cfg, vault, force=False, notify_telegram=True)
            dispatched = sum(1 for item in logs if item.get("dispatched"))
            idle_rep = run_idle_cycle(cfg, vault, execute_goals=True)
            if logs or idle_rep.get("ran") or idle_rep.get("new_proposals"):
                print(
                    f"[{datetime.now().strftime('%H:%M:%S')}] Checked {len(logs)} watcher(s), "
                    f"dispatched {dispatched} alert(s), idle={idle_rep.get('why')}."
                )
            time.sleep(max(15, interval_seconds))
        except KeyboardInterrupt:
            print("\nNina daemon stopped.")
            break
        except Exception as err:
            print(f"[daemon retry] {mask_secrets(str(err))}")
            time.sleep(10)
