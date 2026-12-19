"""Nina standalone CLI entrypoint — unified runtime on nina.core, nina.agent, and NinaVault."""
from __future__ import annotations

import argparse
import getpass
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from . import get_version_info
from .config import (
    PROVIDER_DEFAULTS,
    NinaConfig,
    get_api_key_for_provider,
    get_config_path,
    get_env_path,
    load_config,
    mask_secrets,
    normalize_approval_mode,
    save_config,
    save_env_key,
)
from .agent.checks import external_call_target, run_repo_checks
from .agent.runner import run_headless_turn
from .daemon import run_daemon_loop, run_pulse_sweep
from .gateway import SLASH_SPECS, dispatch_slash_command
from .presenter import format_status_footer, format_telegram_turn
from .providers import chat_completion, discover_models, get_provider_cooldowns, resolve_model
from .telegram_bridge import TelegramBotBridge
from .updater import perform_self_update
from .theme import THEMES, cycle_theme, get_theme, normalize_theme_name
from .vault import NinaVault

try:
    import readline  # noqa: F401
except ImportError:
    pass

# Terminal ANSI constants
RESET = "\033[0m"
BOLD = "\033[1m"
DIM = "\033[2m"
AMBER = "\033[33m"
GREEN = "\033[32m"
RED = "\033[31m"
SLATE = "\033[90m"


def _render_headless_turn(res: Any) -> None:
    try:
        from rich.console import Console
        from rich.markdown import Markdown

        Console().print(Markdown(res.content))
    except ImportError:
        print(f"\n{res.content}\n")
    print(f"{SLATE}{format_status_footer(res, include_voc=True)}{RESET}\n")


def cmd_setup() -> int:
    cfg = load_config()
    env_path = get_env_path()
    cfg_path = get_config_path()
    print(f"\n{BOLD}Nina BYOK Setup{RESET} {SLATE}(secrets -> {env_path}, routing -> {cfg_path}){RESET}\n")

    providers = list(PROVIDER_DEFAULTS.keys())
    for idx, name in enumerate(providers, 1):
        print(f"  {idx}. {name}")
    choice = input(f"\nSelect provider [1-{len(providers)}] ({cfg.provider}): ").strip()
    if choice.isdigit() and 1 <= int(choice) <= len(providers):
        cfg.provider = providers[int(choice) - 1]

    meta = PROVIDER_DEFAULTS[cfg.provider]
    default_url = cfg.base_url or str(meta["base_url"])
    if cfg.provider == "openai_compatible":
        entered_url = input(f"OpenAI-compatible base_url ({default_url}): ").strip()
        cfg.base_url = entered_url or default_url
    else:
        cfg.base_url = str(meta["base_url"])

    existing_key = get_api_key_for_provider(cfg.provider)
    masked = f"set ({existing_key[:4]}...)" if existing_key else "not set"
    key_input = getpass.getpass(f"Enter {meta['env_key']} [{masked}, Enter to keep]: ").strip()
    if key_input:
        save_env_key(str(meta["env_key"]), key_input)
        print(f"{GREEN}Saved {meta['env_key']} to {env_path}{RESET}")

    try:
        models = discover_models(cfg, chat_only=True)
        if models:
            print(f"\nDiscovered {len(models)} chat models from {cfg.provider}:")
            for idx, m in enumerate(models[:15], 1):
                print(f"  {idx:2d}. {m}")
            m_pick = input(f"\nPick model number, type ID, or 'auto' ({cfg.model or 'auto'}): ").strip()
            if m_pick.lower() == "auto":
                cfg.model = ""
            elif m_pick.isdigit() and 1 <= int(m_pick) <= min(15, len(models)):
                cfg.model = models[int(m_pick) - 1]
            elif m_pick:
                cfg.model = m_pick
    except Exception as err:
        print(f"{AMBER}Could not fetch /models live ({err}); enter model ID manually or leave auto.{RESET}")
        manual = input(f"Default model ID ({cfg.model or 'auto'}): ").strip()
        if manual:
            cfg.model = "" if manual.lower() == "auto" else manual

    tg_key = getpass.getpass("Optional TELEGRAM_BOT_TOKEN [Enter to skip]: ").strip()
    if tg_key:
        save_env_key("TELEGRAM_BOT_TOKEN", tg_key)

    workdir_in = input(f"Working directory ({cfg.workdir or str(cfg.resolved_workdir())}): ").strip()
    if workdir_in:
        cfg.workdir = workdir_in

    save_config(cfg)
    print(f"\n{GREEN}Configuration saved.{RESET} Run {BOLD}nina doctor{RESET} or {BOLD}nina{RESET} to begin.\n")
    return 0


def cmd_model() -> int:
    cfg = load_config()
    try:
        models = discover_models(cfg, chat_only=True)
    except Exception as err:
        print(f"{RED}Failed to query {cfg.provider} /models: {err}{RESET}")
        return 1
    if not models:
        print(f"{AMBER}No chat models returned by {cfg.provider}.{RESET}")
        return 1
    print(f"\n{BOLD}Chat models for {cfg.provider}{RESET} (current: {cfg.model or 'auto'}):\n")
    for idx, m in enumerate(models[:25], 1):
        print(f"  {idx:2d}. {m}")
    pick = input("\nSelect model number, ID, or 'auto' (Enter to cancel): ").strip()
    if not pick:
        return 0
    if pick.lower() == "auto":
        cfg.model = ""
    elif pick.isdigit() and 1 <= int(pick) <= min(25, len(models)):
        cfg.model = models[int(pick) - 1]
    else:
        cfg.model = pick
    save_config(cfg)
    print(f"{GREEN}Default model set to {cfg.model or 'auto'}{RESET}")
    return 0


def cmd_theme(name: str = "") -> int:
    cfg = load_config()
    raw = (name or "").strip().lower()
    if not raw:
        current = normalize_theme_name(getattr(cfg, "theme", "night"))
        theme = get_theme(current)
        print(f"\n{BOLD}Nina Theme{RESET}: {theme.display_name} ({current})")
        print(f"{SLATE}Available: {', '.join(THEMES.keys())}{RESET}\n")
        return 0
    if raw == "cycle":
        chosen = cycle_theme(getattr(cfg, "theme", "night"))
    else:
        if raw not in {"night", "day", "warm", "dark", "light", "white", "bright", "sepia", "amber", "ink", "black"}:
            print(f"{RED}Unknown theme '{name}'. Choose from: night, day, warm.{RESET}")
            return 1
        chosen = normalize_theme_name(raw)
    cfg.theme = chosen
    save_config(cfg)
    theme = get_theme(chosen)
    print(f"{GREEN}Theme set to {theme.display_name}{RESET} ({chosen})")
    return 0


def cmd_soul(action: str = "show", target: str = "") -> int:
    from .agent.persona import SOUL_PRESETS, load_soul, render_soul_markdown, reset_soul
    from .config import core_home

    home = core_home()
    act = (action or "show").strip().lower()
    if act == "show":
        print(render_soul_markdown(load_soul(home)).strip())
        return 0
    if act in {"preset", "reset"}:
        preset = (target or ("jarvis" if act == "reset" else "")).strip().lower()
        if preset not in SOUL_PRESETS:
            print(f"{RED}Unknown soul preset '{preset}'. Options: {', '.join(sorted(SOUL_PRESETS))}{RESET}")
            return 1
        soul = reset_soul(home, preset=preset, vault=NinaVault())
        print(f"{GREEN}Soul {act} to '{soul.preset}' (v{soul.version}):{RESET} {soul.tagline}")
        return 0
    print("Usage: nina soul [show|preset <name>|reset [preset]]")
    return 1


def cmd_env(force: bool = False, json_out: bool = False) -> int:
    from .agent.env_probe import format_env_summary, probe_environment

    cfg = load_config()
    snap = probe_environment(cfg.resolved_workdir(), cfg=cfg, force=force)
    if json_out:
        print(json.dumps(snap, indent=2))
    else:
        print(format_env_summary(snap))
        print(f"Workdir  : {snap.get('workdir', '')}")
        print(f"Runtimes : {snap.get('runtimes', {})}")
    return 0


def cmd_connectors(json_out: bool = False) -> int:
    from .presets import probe_connectors

    cfg = load_config()
    rows = probe_connectors(cfg)
    if json_out:
        print(json.dumps(rows, indent=2))
    else:
        for r in rows:
            inst = f"{GREEN}installed{RESET}" if r["installed"] else f"{SLATE}available{RESET}"
            env = f"{GREEN}env-ready{RESET}" if r["env_ready"] else f"{AMBER}env-unset{RESET}"
            print(f"  - {r['name']:<17} [{inst} · {env}] {r['description']}")
    return 0


def cmd_doctor(ping_chat: bool = True) -> int:
    cfg = load_config()
    vault = NinaVault()
    # Default workdir: config/NINA_WORKDIR if set and not home; otherwise Nina's
    # own package dir (avoids scanning the operator's entire home tree).
    raw_wd = cfg.resolved_workdir()
    if raw_wd == Path.home().resolve():
        workdir = Path(__file__).resolve().parent.parent / "nina"
    else:
        workdir = raw_wd
    pkg_root = Path(__file__).resolve().parent.parent
    pkg_dir = pkg_root / "nina"
    print(f"\n{BOLD}Nina Diagnostics{RESET}\n")
    print(f"  Config file : {get_config_path()} ({'exists' if get_config_path().exists() else 'defaults'})")
    print(f"  Env secrets : {get_env_path()} ({'exists' if get_env_path().exists() else 'fallback to .env / env'})")
    print(f"  Workdir     : {workdir}")
    print(f"  Nina package: {pkg_dir}")
    print(f"  Provider    : {cfg.provider} (configured={cfg.model or 'auto'})")
    print(f"  Vault DB    : {vault.db_path} ({vault.stats()})")

    key = get_api_key_for_provider(cfg.provider)
    if key:
        try:
            models = discover_models(cfg, chat_only=True)
            resolved = resolve_model(cfg, thinking_level="low")
            print(f"  BYOK /models: {GREEN}ok{RESET} ({len(models)} chat models; resolved={resolved})")
            if ping_chat:
                ping = chat_completion(
                    cfg,
                    [{"role": "user", "content": "Reply with exactly: OK"}],
                    model_override=resolved,
                    max_tokens=128,
                    timeout=30.0,
                )
                sample = (ping.get("content") or ping.get("reasoning_content") or "").strip()[:40]
                print(f"  BYOK /chat  : {GREEN}ok{RESET} ({ping.get('model')} -> {sample or 'responded'})")
        except Exception as err:
            print(f"  BYOK check  : {RED}error{RESET} ({mask_secrets(str(err))})")
    else:
        env_name = PROVIDER_DEFAULTS.get(cfg.provider, {}).get("env_key", "API_KEY")
        print(f"  BYOK key    : {AMBER}missing {env_name}{RESET}")

    checks = run_repo_checks(pkg_root, include_tests=True)
    if checks.get("ok"):
        print(f"  Self-checks : {GREEN}ok{RESET} ({checks.get('stage')})")
    else:
        print(f"  Self-checks : {RED}failed{RESET} ({mask_secrets(checks.get('stderr') or checks.get('stdout') or '')})")

    try:
        req = urllib.request.Request("https://api.github.com/rate_limit", headers={"User-Agent": "nina-doctor"})
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            gh = json.loads(resp.read().decode("utf-8"))
            rem = gh.get("resources", {}).get("core", {}).get("remaining", "?")
            print(f"  GitHub API  : {GREEN}ok{RESET} ({rem} core requests remaining)")
    except Exception as err:
        print(f"  GitHub API  : {AMBER}unreachable ({err}){RESET}")

    tg_token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if tg_token:
        try:
            me = TelegramBotBridge(tg_token).get_me()
            print(f"  Telegram    : {GREEN}ok{RESET} (@{me.get('username')})")
        except Exception as err:
            print(f"  Telegram    : {RED}error{RESET} ({err})")
    else:
        print(f"  Telegram    : {SLATE}not configured (optional){RESET}")
    print()
    return 0


def cmd_test(live: bool = False) -> int:
    cfg = load_config()
    workdir = cfg.resolved_workdir()
    print(f"Running Nina verification checks in {workdir}...")
    checks = run_repo_checks(workdir, include_tests=True)
    if checks.get("stdout"):
        print(checks["stdout"].strip())
    if checks.get("stderr"):
        print(checks["stderr"].strip())
    if not checks.get("ok"):
        print(f"{RED}Checks failed at stage: {checks.get('stage')}{RESET}")
        return 1

    if live:
        print(f"\nRunning live {cfg.provider} core tool-calling smoke test...")
        res = run_headless_turn(
            "Use fs_glob to list Python files in nina_pkg/nina and summarize in one sentence.",
            cfg=cfg,
            workdir=workdir,
            session_id="live_smoke",
            surface="cli",
        )
        _render_headless_turn(res)
        if not res.tools:
            print(f"{RED}Live smoke test failed: model did not invoke any tools.{RESET}")
            return 1
    print(f"{GREEN}All requested checks passed.{RESET}")
    return 0


def cmd_eval(limit: int = 20, json_out: bool = False, strict: bool = False) -> int:
    cfg = load_config()
    vault = NinaVault()
    ev = vault.eval_summary(limit=max(1, min(100, int(limit))))
    episodes = vault.list_episodes(limit=min(10, max(1, int(limit))))
    pkg_root = Path(__file__).resolve().parent.parent
    workdir = cfg.resolved_workdir()
    check_root = pkg_root if workdir == Path.home().resolve() else workdir
    syntax_chk = run_repo_checks(check_root, include_tests=False)

    if json_out:
        print(
            json.dumps(
                {
                    "eval_summary": ev,
                    "episodes": episodes,
                    "syntax_check": syntax_chk,
                },
                indent=2,
            )
        )
    else:
        flags_hist = ev.get("recent_flags") or {}
        flags_text = ", ".join(f"{k}={v}" for k, v in sorted(flags_hist.items())) if flags_hist else "none"
        print(f"\n{BOLD}Nina Self-Eval (window={ev['total']} episodes){RESET}\n")
        print(f"  Pass rate           : {round(ev['pass_rate'] * 100)}% ({ev.get('verified_count', 0)}/{ev['total']} verified)")
        print(f"  Avg eval score      : {ev['avg_eval_score']:.2f}")
        print(f"  Consecutive failures: {ev['consecutive_failures']}")
        print(f"  Flag histogram      : {flags_text}")
        print(f"  Repo syntax         : {'PASS' if syntax_chk.get('ok') else 'FAIL'} ({syntax_chk.get('stage')})")
        flagged = [ep for ep in episodes if ep.get("eval_flags") or not ep.get("verified")]
        if flagged:
            print("\n  Recent flagged/unverified episodes:")
            for ep in flagged[:5]:
                fl = ",".join(ep.get("eval_flags") or []) or "UNVERIFIED"
                print(f"    - [{ep.get('eval_score', 0.0):.2f} · {fl}] {str(ep.get('goal') or '')[:80]}")
        print()

    if not syntax_chk.get("ok"):
        return 1
    if strict and (ev.get("consecutive_failures", 0) > 0 or bool(ev.get("recent_flags"))):
        return 1
    return 0 if int(ev.get("consecutive_failures") or 0) < 3 else 1


def cmd_pulse(force: bool = True) -> int:
    cfg = load_config()
    vault = NinaVault()
    logs = run_pulse_sweep(cfg, vault, force=force, notify_telegram=True)
    print(f"\nChecked {len(logs)} watcher(s).")
    for log in logs:
        status = f"{GREEN}dispatched{RESET}" if log["dispatched"] else f"{SLATE}suppressed{RESET}"
        print(f"  - {log['watcher_label']}: EVI={log['evi_score']} ({status}) — {log['summary']}")
    print()
    return 0


def cmd_daemon(interval: int = 300) -> int:
    cfg = load_config()
    vault = NinaVault()
    run_daemon_loop(cfg, vault, interval_seconds=interval)
    return 0


def cmd_update(source: str = "", method: str = "") -> int:
    """Seamless self-update across npm, git checkouts, editable venvs, pipx, and PyPI/URLs."""
    cfg = load_config()
    theme = get_theme(getattr(cfg, "theme", "night"))
    bar = f"{theme.ansi_muted}│{theme.ansi_reset}"

    print(f"\n{theme.ansi_muted}┌{theme.ansi_reset}  {theme.ansi_bold}Upgrade{theme.ansi_reset}")
    print(bar)
    try:
        res = perform_self_update(cfg, source_override=source, method_override=method)
    except Exception as err:
        print(f"{theme.ansi_error}✗  Update failed:{theme.ansi_reset} {mask_secrets(str(err))}")
        print(f"{theme.ansi_muted}└{theme.ansi_reset}\n")
        return 1

    mode_label = res.get("mode", "auto")
    print(f"{theme.ansi_accent}●{theme.ansi_reset}  Using method: {theme.ansi_bold}{mode_label}{theme.ansi_reset}")
    print(bar)

    # Verify the CLI still runs cleanly in the active Python environment after self-update.
    try:
        probe_env = dict(os.environ)
        pkg_root = str(Path(__file__).resolve().parent.parent)
        probe_env["PYTHONPATH"] = f"{pkg_root}:{probe_env.get('PYTHONPATH', '')}".rstrip(":")
        probe = subprocess.run(
            [sys.executable, "-m", "nina.cli", "--version"],
            capture_output=True,
            text=True,
            timeout=30,
            env=probe_env,
        )
        if probe.returncode != 0:
            print(f"{theme.ansi_error}✗  Update installed but `nina --version` failed.{theme.ansi_reset}")
            if probe.stderr or probe.stdout:
                print(mask_secrets((probe.stderr or probe.stdout)[-800:]))
            print(f"{theme.ansi_muted}└{theme.ansi_reset}\n")
            return 1
    except Exception as err:
        print(f"{theme.ansi_error}✗  CLI check failed:{theme.ansi_reset} {mask_secrets(str(err))}")
        print(f"{theme.ansi_muted}└{theme.ansi_reset}\n")
        return 1

    before_v = res.get("before_version", "?")
    after_v = res.get("after_version", "?")
    if res.get("already_up_to_date"):
        print(f"{theme.ansi_secondary}●{theme.ansi_reset}  Already up to date ({after_v})")
    else:
        print(f"{theme.ansi_accent}●{theme.ansi_reset}  From {before_v} → {after_v}")
    print(bar)
    print(f"{theme.ansi_ok}◇{theme.ansi_reset}  Upgrade complete")
    print(bar)
    print(f"{theme.ansi_muted}└{theme.ansi_reset}  Done  {theme.ansi_muted}(run `nina doctor` to verify){theme.ansi_reset}\n")
    return 0


def cmd_approve_merge(branch: str, yes: bool = False) -> int:
    """Human-approved merge gate for Nina self-dev feature branches."""
    cfg = load_config()
    workdir = cfg.resolved_workdir()
    target = (branch or "").strip()
    if not target or target.lower() in {"main", "master", "head"}:
        print(f"{RED}Refusing invalid or protected branch '{target}'.{RESET}")
        return 1

    root_proc = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"],
        cwd=str(workdir), capture_output=True, text=True, timeout=10,
    )
    if root_proc.returncode != 0:
        print(f"{RED}Workdir {workdir} is not a git repository.{RESET}")
        return 1

    verify_proc = subprocess.run(
        ["git", "rev-parse", "--verify", f"refs/heads/{target}"],
        cwd=str(workdir), capture_output=True, text=True, timeout=10,
    )
    if verify_proc.returncode != 0:
        print(f"{RED}Feature branch '{target}' does not exist locally.{RESET}")
        return 1

    dirty_proc = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=str(workdir), capture_output=True, text=True, timeout=10,
    )
    if (dirty_proc.stdout or "").strip():
        print(f"{RED}Working tree has uncommitted changes. Commit or clean before merging.{RESET}")
        return 1

    base_branch = "main"
    if subprocess.run(
        ["git", "rev-parse", "--verify", "refs/heads/main"],
        cwd=str(workdir), capture_output=True, text=True, timeout=10,
    ).returncode != 0:
        base_branch = "master"

    stat_proc = subprocess.run(
        ["git", "diff", "--stat", f"{base_branch}...{target}"],
        cwd=str(workdir), capture_output=True, text=True, timeout=15,
    )
    log_proc = subprocess.run(
        ["git", "log", "--oneline", f"{base_branch}..{target}"],
        cwd=str(workdir), capture_output=True, text=True, timeout=15,
    )
    print(f"\n{BOLD}Approve-Merge Review:{RESET} {target} -> {base_branch}\n")
    if (log_proc.stdout or "").strip():
        print(log_proc.stdout.strip())
    if (stat_proc.stdout or "").strip():
        print(stat_proc.stdout.strip())

    checks = run_repo_checks(workdir, include_tests=True)
    if not checks.get("ok"):
        print(f"{RED}Verification gate failed ({checks.get('stage')}). Aborting merge.{RESET}")
        return 1
    print(f"{GREEN}Verification gate passed ({checks.get('stage')}).{RESET}")

    if not yes:
        try:
            ans = input(f"Merge '{target}' into '{base_branch}'? [y/N]: ").strip().lower()
        except EOFError:
            ans = ""
        if ans not in {"y", "yes"}:
            print(f"{SLATE}Merge cancelled.{RESET}")
            return 1

    co_proc = subprocess.run(
        ["git", "checkout", base_branch],
        cwd=str(workdir), capture_output=True, text=True, timeout=15,
    )
    if co_proc.returncode != 0:
        print(f"{RED}Failed to checkout {base_branch}: {(co_proc.stderr or co_proc.stdout).strip()}{RESET}")
        return 1

    merge_proc = subprocess.run(
        ["git", "merge", "--no-ff", target, "-m", f"Merge verified branch {target}"],
        cwd=str(workdir), capture_output=True, text=True, timeout=20,
    )
    if merge_proc.returncode != 0:
        print(f"{RED}Merge failed: {(merge_proc.stderr or merge_proc.stdout).strip()}{RESET}")
        return 1

    subprocess.run(["git", "branch", "-d", target], cwd=str(workdir), capture_output=True, text=True, timeout=10)
    print(f"{GREEN}Merged '{target}' into '{base_branch}' and cleaned up branch.{RESET}")
    return 0


def build_telegram_handlers(cfg: NinaConfig, vault: NinaVault):
    def handle_msg(chat_id: int | str, _msg_id: int, text: str):
        vault.set_setting("telegram_owner_chat_id", str(chat_id))
        clean = text.strip()
        session_id = f"tg:{chat_id}"

        if clean.startswith("/"):
            slash_res = dispatch_slash_command(
                clean,
                cfg=cfg,
                vault=vault,
                surface="telegram",
                session_id=session_id,
            )
            if slash_res.handled:
                return slash_res.text, slash_res.emoji, slash_res.keyboard

        res = run_headless_turn(text, cfg=cfg, vault=vault, session_id=session_id, surface="telegram")
        kb = None
        if res.proposed_ids:
            pid = res.proposed_ids[0]
            kb = [[
                {"text": "Approve", "callback_data": f"evolve:approved:{pid}"},
                {"text": "Reject", "callback_data": f"evolve:rejected:{pid}"},
            ]]
        turn_ok = (res.stop == "final") and (res.verified is not False)
        emoji = "🔥" if (turn_ok and len(res.tools) >= 2) else ("👍" if turn_ok else "❌")
        return format_telegram_turn(res), emoji, kb

    def handle_cb(data: str) -> str:
        parts = data.split(":")
        if len(parts) == 3 and parts[0] == "evolve":
            decision, pid = parts[1], parts[2]
            out = vault.resolve_proposal(pid, decision)
            if out:
                return f"Evolution {out['proposal']['status']}."
        elif data == "daemon:pulse":
            logs = run_pulse_sweep(cfg, vault, force=True, notify_telegram=False)
            disp = sum(1 for item in logs if item.get("dispatched"))
            return f"Pulse checked {len(logs)} watcher(s), dispatched {disp}."
        elif data == "daemon:ack":
            return "Alert acknowledged."
        return "Acknowledged."

    return handle_msg, handle_cb


def cmd_telegram() -> int:
    cfg = load_config()
    vault = NinaVault()
    bridge = TelegramBotBridge()
    handle_msg, handle_cb = build_telegram_handlers(cfg, vault)

    try:
        bridge.poll_forever(handle_msg, handle_cb)
    except KeyboardInterrupt:
        print(f"\n{SLATE}Telegram poller stopped cleanly.{RESET}")
    return 0


def run_core(argv: list[str]) -> int:
    """Unified interactive & headless runtime entry point."""
    from .agent.runner import main as core_main

    return core_main(argv)


def _core_argv(args: argparse.Namespace) -> list[str]:
    out: list[str] = ["--session", str(getattr(args, "session", "cli_main") or "cli_main")]
    if getattr(args, "prompt", None):
        out += ["-p", str(args.prompt)]
    if getattr(args, "workdir", None):
        out += ["--workdir", str(args.workdir)]
    if getattr(args, "home", None):
        out += ["--home", str(args.home)]
    if getattr(args, "model", None):
        out += ["--model", str(args.model)]
    if int(getattr(args, "max_steps", 40) or 40) != 40:
        out += ["--max-steps", str(args.max_steps)]
    if getattr(args, "json", False):
        out.append("--json")
    if getattr(args, "list_models", False):
        out.append("--list-models")
    for flag in ("goals", "idle_once", "proposals", "yes_outbound"):
        if getattr(args, flag, False):
            out.append("--" + flag.replace("_", "-"))
    for flag in ("goal_add", "acceptance", "provenance", "approve", "reject", "reason"):
        if flag == "approve" and getattr(args, flag, "") in {"auto", "prompt", "plan"}:
            continue
        if getattr(args, flag, None):
            out += ["--" + flag.replace("_", "-"), str(getattr(args, flag))]
    if getattr(args, "daily_tokens", None):
        out += ["--daily-tokens", str(args.daily_tokens)]
    return out


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["chat"]:
        argv = argv[1:]
    parser = argparse.ArgumentParser(
        prog="nina",
        description="Nina Standalone Autonomous Agent CLI. Run nina to start an interactive session.",
    )
    parser.add_argument("-v", "--version", action="store_true", help="Print installed Nina version and commit")
    parser.add_argument("-p", "--prompt", help="Run a single prompt non-interactively and exit")
    parser.add_argument("--workdir", help="Override working directory for file & check tools")
    parser.add_argument("--session", default="cli_main", help="Session ID for conversation memory")
    parser.add_argument("--approve", default="", help="Override tool approval mode (auto, prompt, or read-only plan)")
    parser.add_argument("--json", action="store_true", help="JSONL events on stdout (core runtime)")
    parser.add_argument("--home", default=None, help="Nina home directory (default: NINA_HOME or ~/.nina)")
    parser.add_argument("--model", default=None, help="Model id, or 'auto' (core runtime)")
    parser.add_argument("--max-steps", type=int, default=40, help="Max steps per core turn (default 40)")
    parser.add_argument("--list-models", action="store_true", help="Print core model catalog and measured stats")
    parser.add_argument("--proposals", action="store_true")
    parser.add_argument("--reject", type=int)
    parser.add_argument("--reason", default="")
    parser.add_argument("--yes-outbound", action="store_true")
    parser.add_argument("--goals", action="store_true", help="List durable goals (core runtime)")
    parser.add_argument("--goal-add", metavar="TITLE", help="Add a durable goal; needs --acceptance and --provenance")
    parser.add_argument("--acceptance", default="", help="How the goal is proven done; 'cmd: <command>' is checked by the supervisor")
    parser.add_argument("--provenance", default="", help="Who or what authorised the goal")
    parser.add_argument("--idle-once", action="store_true", help="Work one durable goal under the daily token budget, then exit")
    parser.add_argument("--daily-tokens", type=int, default=0, help="Idle-mode token budget per day (default 300000)")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("setup", help="Configure BYOK keys (~/.nina/.env) and provider (~/.nina/config.yaml)")
    sub.add_parser("model", help="Discover and select a live chat model from your provider")
    sub.add_parser("doctor", help="Check provider keys, live chat completion, self-checks, GitHub, and Telegram")
    eval_p = sub.add_parser("eval", help="Inspect turn self-eval scores, failure flags, and repo syntax checks")
    eval_p.add_argument("--limit", type=int, default=20, help="Number of recent episodes to summarize")
    eval_p.add_argument("--json", action="store_true", help="Output JSON eval report")
    eval_p.add_argument("--strict", action="store_true", help="Exit non-zero if recent eval flags or failures exist")
    test_p = sub.add_parser("test", help="Run syntax + pytest suite (add --live for direct API smoke test)")
    test_p.add_argument("--live", action="store_true", help="Also run a live provider tool-calling smoke test")
    sub.add_parser("pulse", help="Run a single proactive EVI watcher sweep")
    daemon_p = sub.add_parser("daemon", help="Run continuous proactive EVI watcher daemon")
    daemon_p.add_argument("--interval", type=int, default=300, help="Sweep interval in seconds (default 300)")
    sub.add_parser("telegram", help="Run standalone Telegram Bot API long-poller")
    merge_p = sub.add_parser("approve-merge", help="Review checks and merge a verified self-dev branch into main")
    merge_p.add_argument("branch", help="Feature branch name to merge (e.g. feature/nina-fix)")
    merge_p.add_argument("--yes", action="store_true", help="Skip interactive confirmation prompt")
    update_p = sub.add_parser("update", help="Self-update Nina from npm, local git checkout, --from source, or PyPI")
    update_p.add_argument("--from", dest="update_from", default="", help="Optional local path, git URL, or zipball URL")
    update_p.add_argument("--method", choices=["auto", "npm", "pipx", "git"], default="", help="Preferred upgrade channel")
    sub.add_parser("backup", help="Export vault snapshot to JSON for backup or Postgres migration")
    restore_p = sub.add_parser("restore", help="Restore vault rows from a JSON snapshot file")
    restore_p.add_argument("snapshot", help="Path to vault_snapshot_*.json")
    digest_p = sub.add_parser("digest", help="Parse raw thoughts into backlog tickets or run next ticket end-to-end")
    digest_sub = digest_p.add_subparsers(dest="digest_action", required=True)
    dp_parse = digest_sub.add_parser("parse", help="Parse raw text or markdown file into Runway backlog tickets")
    dp_parse.add_argument("source", help="File path (e.g. thoughts.md) or raw text string")
    dp_parse.add_argument("--title", default="Daily Digest")
    dp_parse.add_argument("--no-llm", action="store_true")
    dp_run = digest_sub.add_parser("run", help="Work the next (or specified) backlog ticket to verified completion")
    dp_run.add_argument("--id", default="", help="Optional specific backlog ticket ID")
    dp_run.add_argument("--all", action="store_true", help="Work queued tickets sequentially until empty, capped, or blocked")
    dp_run.add_argument("--max-tickets", type=int, default=5, help="Maximum queued tickets for --all (default 5)")
    kb_p = sub.add_parser("kb", help="Search Knowledge Base or reindex missing embeddings")
    kb_sub = kb_p.add_subparsers(dest="kb_action", required=True)
    kb_search_p = kb_sub.add_parser("search", help="Hybrid FTS5 + embedding search over kb_chunks")
    kb_search_p.add_argument("query", help="Search query")
    kb_search_p.add_argument("--limit", type=int, default=6)
    kb_reindex_p = kb_sub.add_parser("reindex", help="Backfill embeddings for kb_chunks missing vectors")
    kb_reindex_p.add_argument("--limit", type=int, default=80)
    mig_p = sub.add_parser("migrate", help="Generate or apply Vault migration to PostgreSQL + pgvector")
    mig_p.add_argument("--to", choices=["postgres"], default="postgres")
    mig_p.add_argument("--url", default="", help="PostgreSQL connection string (or set NINA_POSTGRES_URL)")
    mig_p.add_argument("--sql-only", action="store_true", help="Write SQL migration script without executing")
    mcp_p = sub.add_parser("mcp", help="List, install, or test curated MCP presets")
    mcp_sub = mcp_p.add_subparsers(dest="mcp_action", required=True)
    mcp_sub.add_parser("list", help="List curated MCP/external app presets")
    mcp_add_p = mcp_sub.add_parser("add", help="Install a curated preset into ~/.nina/config.yaml")
    mcp_add_p.add_argument("name", help="Preset name (github, filesystem, fetch, sqlite, memory, ollama)")
    mcp_test_p = mcp_sub.add_parser("test", help="Probe a configured MCP or external target via external_call")
    mcp_test_p.add_argument("target", help="Configured target name (e.g. github)")
    svc_p = sub.add_parser("service", help="Manage user-level launchd/systemd background daemon")
    svc_sub = svc_p.add_subparsers(dest="svc_action", required=True)
    svc_inst_p = svc_sub.add_parser("install", help="Install launchd plist or systemd --user daemon unit")
    svc_inst_p.add_argument("--interval", type=int, default=300)
    svc_sub.add_parser("uninstall", help="Uninstall background daemon unit")
    svc_sub.add_parser("status", help="Show background daemon service status")
    sub.add_parser("channels", help="Show inbound verification and outbound delivery readiness per channel")
    soul_p = sub.add_parser("soul", help="Inspect or switch Nina's Soul/Persona preset")
    soul_p.add_argument("soul_action", nargs="?", default="show", choices=["show", "preset", "reset"])
    soul_p.add_argument("soul_target", nargs="?", default="")
    env_p = sub.add_parser("env", help="Inspect detected IDE/ADE, OS, shell, git, and runtimes")
    env_p.add_argument("--force", action="store_true")
    env_p.add_argument("--json", action="store_true")
    conn_p = sub.add_parser("connectors", help="Inspect external connectors, MCP servers, and API key readiness")
    conn_p.add_argument("--json", action="store_true")
    theme_p = sub.add_parser("theme", help="Inspect or switch terminal palette theme (night, day, warm)")
    theme_p.add_argument("theme_name", nargs="?", default="", help="night, day, or warm")
    # Accept the old spelling after global flags without advertising it.
    sub.metavar = "COMMAND"
    chat_p = sub.add_parser("chat")

    args = parser.parse_args(argv)
    if args.version:
        print(f"nina {get_version_info()['display']}")
        return 0
    if args.workdir:
        os.environ["NINA_WORKDIR"] = str(Path(args.workdir).expanduser().resolve())
    if getattr(args, "approve", "") in {"auto", "prompt", "plan"}:
        os.environ["NINA_APPROVAL_MODE"] = str(args.approve)

    try:
        if args.command in (None, "chat"):
            return run_core(_core_argv(args))

        if args.command == "theme":
            return cmd_theme(getattr(args, "theme_name", "") or "")
        if args.command == "setup":
            return cmd_setup()
        if args.command == "model":
            return cmd_model()
        if args.command == "doctor":
            return cmd_doctor()
        if args.command == "eval":
            return cmd_eval(
                limit=int(getattr(args, "limit", 20)),
                json_out=bool(getattr(args, "json", False)),
                strict=bool(getattr(args, "strict", False)),
            )
        if args.command == "test":
            return cmd_test(live=bool(args.live))
        if args.command == "pulse":
            return cmd_pulse(force=True)
        if args.command == "daemon":
            return cmd_daemon(interval=int(args.interval))
        if args.command == "telegram":
            return cmd_telegram()
        if args.command == "approve-merge":
            return cmd_approve_merge(args.branch, yes=bool(args.yes))
        if args.command == "update":
            return cmd_update(
                source=getattr(args, "update_from", "") or "",
                method=getattr(args, "method", "") or "",
            )
        if args.command == "backup":
            snap = NinaVault().export_snapshot()
            print(f"{GREEN}Vault snapshot saved:{RESET} {snap['path']}")
            return 0
        if args.command == "restore":
            counts = NinaVault().import_snapshot(Path(args.snapshot).expanduser().resolve())
            print(f"{GREEN}Vault snapshot restored:{RESET} {counts}")
            return 0
        if args.command == "kb":
            from .providers import embed_text
            from .storage_backends import reindex_kb_embeddings

            cfg = load_config()
            vault = NinaVault()
            if args.kb_action == "reindex":
                res = reindex_kb_embeddings(vault, cfg, limit=int(args.limit))
                print(
                    f"{GREEN if res.get('ok') else AMBER}KB reindex:{RESET} "
                    f"checked={res.get('checked', 0)} updated={res.get('updated', 0)} skipped={res.get('skipped', 0)}"
                )
                return 0 if res.get("ok") else 1
            q_vec = embed_text(cfg, args.query, input_type="query") if os.environ.get("NINA_NO_NET") != "1" else None
            hits = vault.search_kb(args.query, limit=int(args.limit), query_embedding=q_vec)
            for h in hits:
                print(f"- [{h['match_mode']} · {h['score']}] {h['title']} ({h['source']}): {h['content'][:140]}")
            return 0
        if args.command == "migrate":
            from .storage_backends import migrate_vault_to_postgres

            vault = NinaVault()
            res = migrate_vault_to_postgres(
                vault,
                postgres_url=args.url,
                sql_only=bool(args.sql_only),
            )
            print(f"{GREEN}Postgres migration ready ({res['mode']}):{RESET} {res['sql_path']} ({res['rows_exported']} rows)")
            if res.get("hint"):
                print(f"  Next: {res['hint']}")
            return 0
        if args.command == "mcp":
            from .presets import install_preset, list_presets

            cfg = load_config()
            if args.mcp_action == "list":
                for p in list_presets(cfg):
                    mark = f"{GREEN}installed{RESET}" if p["installed"] else f"{SLATE}available{RESET}"
                    print(f"  - {p['name']:<12} [{mark}] {p['description']}")
                return 0
            if args.mcp_action == "add":
                res = install_preset(args.name, cfg)
                if not res.get("ok"):
                    print(f"{RED}{res.get('error')}{RESET}")
                    return 1
                print(f"{GREEN}Configured '{res['name']}'{RESET} ({res['section']})")
                if res.get("env_hint"):
                    print(f"  Remember to set {res['env_hint']} in ~/.nina/.env")
                return 0
            probe = external_call_target(cfg, target=args.target, action="tools/list")
            print(json.dumps(probe, indent=2))
            return 0 if "error" not in probe else 1
        if args.command == "service":
            from .service import install_service, service_status, uninstall_service

            if args.svc_action == "install":
                res = install_service(interval_seconds=int(args.interval))
                print(f"{GREEN}Service installed:{RESET} {res['manifest_path']} ({res['note']})")
                return 0
            if args.svc_action == "uninstall":
                res = uninstall_service()
                print(f"{GREEN}Service uninstalled:{RESET} {res['manifest_path']}")
                return 0
            st = service_status()
            print(f"Service ({st['platform']}): {st['detail']} — {st['manifest_path']}")
            return 0
        if args.command == "channels":
            from .channels import channels_status

            load_config()
            st = channels_status()
            for ch, info in st.items():
                inb = f"{GREEN}verified{RESET}" if info["inbound_verified"] else f"{SLATE}unverified{RESET}"
                outb = f"{GREEN}ready{RESET}" if info["outbound_ready"] else f"{SLATE}unset{RESET}"
                print(f"  - {ch:<10} inbound={inb} · outbound={outb}")
            return 0
        if args.command == "soul":
            return cmd_soul(getattr(args, "soul_action", "show"), getattr(args, "soul_target", ""))
        if args.command == "env":
            return cmd_env(force=bool(getattr(args, "force", False)), json_out=bool(getattr(args, "json", False)))
        if args.command == "connectors":
            return cmd_connectors(json_out=bool(getattr(args, "json", False)))
        if args.command == "digest":
            from .digest import parse_daily_digest, run_digest_all, run_digest_ticket

            cfg = load_config()
            vault = NinaVault()
            if args.digest_action == "parse":
                src_path = Path(args.source).expanduser()
                raw = src_path.read_text(encoding="utf-8", errors="replace") if src_path.exists() and src_path.is_file() else args.source
                res = parse_daily_digest(raw, vault, cfg=cfg, title=args.title, use_llm=not bool(args.no_llm))
                print(f"{GREEN}Digest [{res['digest']['id']}] ({res['mode']}):{RESET} {res['digest']['summary']}")
                for t in res["tickets"]:
                    print(f"  - [{t['id']}] ({t['pillar']} · p{t['priority']}) {t['title']}")
                return 0
            if getattr(args, "all", False):
                out = run_digest_all(cfg, vault, max_tickets=int(args.max_tickets))
                if not out.get("ok"):
                    print(f"{RED}Digest --all stopped:{RESET} {out.get('error') or out.get('content')}")
                    return 1
                print(f"{GREEN}Digest --all:{RESET} {out.get('content')}")
                return 0
            out = run_digest_ticket(cfg, vault, ticket_id=args.id.strip() or None)
            if not out.get("ok"):
                print(f"{RED}Digest run blocked:{RESET} {out.get('error') or out.get('verification_note')}")
                return 1
            print(f"{GREEN}Verified [{out['ticket']['id']}]:{RESET} {out['ticket']['title']}")
            print(out.get("content", ""))
            return 0

        return run_core(_core_argv(args))
    except KeyboardInterrupt:
        print(f"\n{SLATE}Interrupted (Ctrl+C).{RESET}")
        return 130


if __name__ == "__main__":
    sys.exit(main())
