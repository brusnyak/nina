"""Nina standalone CLI entrypoint — runs the full Python agent kernel, VOC router, Elastic Org, and Vault."""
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

from .config import (
    PROVIDER_DEFAULTS,
    NinaConfig,
    get_api_key_for_provider,
    get_config_path,
    get_env_path,
    load_config,
    mask_secrets,
    save_config,
    save_env_key,
)
from .daemon import run_daemon_loop, run_pulse_sweep
from .kernel import AgentTurnResult, NinaKernel
from .providers import chat_completion, discover_models, resolve_model
from .telegram_bridge import TelegramBotBridge
from .tools import run_repo_checks
from .vault import NinaVault

try:
    import readline  # noqa: F401
except ImportError:
    pass

RESET = "\033[0m"
BOLD = "\033[1m"
DIM = "\033[2m"
AMBER = "\033[33m"
GREEN = "\033[32m"
RED = "\033[31m"
SLATE = "\033[90m"


def _print_banner(mode_label: str, cfg: NinaConfig, vault: NinaVault) -> None:
    resolved_model = cfg.model or "auto (chat-filtered)"
    stats = vault.stats()
    subtitle = (
        f"provider={cfg.provider} · model={resolved_model} · "
        f"facts={stats['active_facts']} · rules={stats['rules']} · /help"
    )
    try:
        from rich.console import Console
        from rich.panel import Panel

        Console().print(
            Panel.fit(
                f"[bold white]Nina[/bold white] [dim]· {mode_label}[/dim]\n[dim]{subtitle}[/dim]",
                border_style="bright_black",
            )
        )
        return
    except ImportError:
        pass

    print(f"\n{BOLD}Nina{RESET} {DIM}· {mode_label}{RESET}")
    print(f"{SLATE}{subtitle}{RESET}")
    print(f"{SLATE}{'─' * 68}{RESET}")


def _render_turn(res: AgentTurnResult, is_first: bool = True) -> None:
    sep = f"\n{SLATE}{'─' * 60}{RESET}" if not is_first else ""
    print(sep)
    parts = [
        res.voc.tier,
        f"VOC {res.voc.voc_score}",
        res.model,
        f"{len(res.tools)} tools",
        f"{res.tokens_used} tok" if res.tokens_used else "tok n/a",
        "Verified" if res.verified else "Unverified",
        f"{res.duration_ms}ms",
    ]
    print(f"{SLATE}nina  {' · '.join(parts)}{RESET}")

    if res.org_run and res.org_run.get("tickets"):
        for t in res.org_run["tickets"]:
            print(
                f"{SLATE}  ├─ [{t.get('role_name')}] {t.get('title')} "
                f"({t.get('status')}, {t.get('tokens_used', 0)}/{t.get('token_budget', 0)} tok){RESET}"
            )

    if res.rolled_back:
        print(f"{RED}  [rolled back] {', '.join(res.rolled_back)}{RESET}")

    try:
        from rich.console import Console
        from rich.markdown import Markdown

        Console().print(Markdown(res.content))
    except ImportError:
        print(f"\n{res.content}\n")


def _prompt_pending_proposals(vault: NinaVault) -> None:
    pending = vault.list_proposals(status="pending")
    if not pending:
        return
    for p in pending[:3]:
        print(f"{AMBER}[Evolution Proposal] {p['title']} ({p['expected_delta']}){RESET}")
        print(f"{GREEN}+ {p['proposed_value']}{RESET}")
        ans = input("Commit to Vault? [y/N]: ").strip().lower()
        decision = "approved" if ans in {"y", "yes"} else "rejected"
        vault.resolve_proposal(p["id"], decision)
        print(f"{SLATE}Proposal {decision}.{RESET}\n")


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
        print(f"\nRunning live {cfg.provider} kernel tool-calling smoke test...")
        kernel = NinaKernel(cfg, workdir=workdir, session_id="live_smoke")
        res = kernel.run_turn("Use fs_glob to list Python files in nina_pkg/nina and summarize in one sentence.")
        _render_turn(res)
        if not res.tools:
            print(f"{RED}Live smoke test failed: model did not invoke any tools.{RESET}")
            return 1
    print(f"{GREEN}All requested checks passed.{RESET}")
    return 0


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


def cmd_update() -> int:
    """Seamless self-update: re-install nina-agent into its own venv from the
    configured source (PyPI stable or git main), then verify the CLI still runs.
    No manual pull/reinstall required."""
    import shutil

    cfg = load_config()
    nina_exe = Path(sys.executable).parent / "nina"

    source = cfg.update_source.strip()
    if not source:
        spec = "nina-agent[tui]"
        source_label = "PyPI stable (nina-agent[tui])"
    else:
        # pipx needs a git+ spec for git URLs.
        spec = source if source.startswith("git+") else "git+" + source
        source_label = source

    print(f"Updating Nina from {source_label} ...")

    pipx_bin = shutil.which("pipx")
    if not pipx_bin:
        print(f"{RED}Update failed:{RESET} pipx not found on PATH.")
        return 1

    # When update_source is configured, reinstall directly from it (git/zipball).
    # Otherwise upgrade the pinned package from PyPI.
    try:
        if source:
            proc = subprocess.run(
                [pipx_bin, "install", "--force", spec],
                capture_output=True, text=True, timeout=120,
            )
        else:
            proc = subprocess.run(
                [pipx_bin, "upgrade", "nina-agent"],
                capture_output=True, text=True, timeout=120,
            )
        if proc.returncode != 0:
            print(f"{RED}Update failed:{RESET}")
            print(mask_secrets(proc.stderr[-2000:] or proc.stdout[-2000:]))
            return 1
    except Exception as err:
        print(f"{RED}Update failed:{RESET} {mask_secrets(str(err))}")
        return 1

    # Verify the CLI still runs after the self-update.
    try:
        probe = subprocess.run(
            [str(nina_exe), "--help"],
            capture_output=True, text=True, timeout=30,
        )
        if probe.returncode != 0:
            print(f"{RED}Update installed but `nina --help` failed.{RESET}")
            return 1
    except Exception as err:
        print(f"{RED}Update installed but CLI check failed:{RESET} {mask_secrets(str(err))}")
        return 1

    print(f"{GREEN}Nina updated successfully from {source_label}.{RESET}")
    print(f"  Run {BOLD}nina doctor{RESET} to verify provider and self-checks.")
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
        cmd = clean.split()[0].lower() if clean.startswith("/") else ""
        session_id = f"tg:{chat_id}"

        if cmd in {"/start", "/help"}:
            help_text = (
                "Nina Telegram Commands:\n"
                "/status - provider, model, workdir, and vault stats\n"
                "/doctor - run repo compile/tests and provider key check\n"
                "/pulse - run proactive EVI watcher sweep\n"
                "/sessions - list recent saved sessions\n"
                "/evolve - review pending evolution proposals\n"
                "/new or /clear - reset this Telegram chat session"
            )
            return help_text, "👍", None

        if cmd == "/status":
            st = vault.stats()
            resolved = cfg.model or "auto"
            body = (
                f"Provider: {cfg.provider} ({resolved})\n"
                f"Workdir: {cfg.resolved_workdir()}\n"
                f"Vault: {st['active_facts']} facts, {st['rules']} rules, {st['skills']} skills, "
                f"{st['watchers']} watchers, {st['pending_proposals']} pending proposals"
            )
            return body, "👍", None

        if cmd == "/doctor":
            pkg_root = Path(__file__).resolve().parent.parent
            checks = run_repo_checks(pkg_root, include_tests=True)
            has_key = bool(get_api_key_for_provider(cfg.provider))
            ok = bool(checks.get("ok")) and has_key
            body = (
                f"Provider key ({cfg.provider}): {'ok' if has_key else 'missing'}\n"
                f"Self-checks ({checks.get('stage')}): {'ok' if checks.get('ok') else 'failed'}"
            )
            return body, ("👍" if ok else "❌"), None

        if cmd == "/pulse":
            logs = run_pulse_sweep(cfg, vault, force=True, notify_telegram=False)
            lines = [f"Checked {len(logs)} watcher(s):"]
            for log in logs:
                flag = "DISPATCHED" if log.get("dispatched") else "ok"
                lines.append(f"- {log['watcher_label']}: EVI={log['evi_score']} ({flag}) - {log['summary'][:120]}")
            return "\n".join(lines), "👍", None

        if cmd == "/sessions":
            sessions = vault.list_sessions(limit=6)
            if not sessions:
                return f"No saved sessions yet (active: {session_id}).", "👍", None
            lines = [f"Sessions (active: {session_id}):"]
            for s in sessions:
                lines.append(f"- {s['session_id']}: {s['message_count']} msgs")
            return "\n".join(lines), "👍", None

        if cmd in {"/new", "/clear"}:
            vault.clear_session(session_id)
            return f"Session {session_id} cleared.", "👍", None

        if cmd == "/evolve":
            pending = vault.list_proposals(status="pending")
            if not pending:
                return "No pending evolution proposals.", "👍", None
            p = pending[0]
            kb = [[
                {"text": "Approve", "callback_data": f"evolve:approved:{p['id']}"},
                {"text": "Reject", "callback_data": f"evolve:rejected:{p['id']}"},
            ]]
            return f"Proposal: {p['title']}\nDelta: {p['expected_delta']}\n+ {p['proposed_value']}", "👍", kb

        kernel = NinaKernel(cfg, vault=vault, session_id=session_id)
        res = kernel.run_turn(text, surface="telegram")
        kb = None
        if res.proposed_ids:
            pid = res.proposed_ids[0]
            kb = [[
                {"text": "Approve", "callback_data": f"evolve:approved:{pid}"},
                {"text": "Reject", "callback_data": f"evolve:rejected:{pid}"},
            ]]
        emoji = "🔥" if (res.verified and len(res.tools) >= 2) else ("👍" if res.verified else "❌")
        return res.content, emoji, kb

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


def _get_prompt_fn():
    try:
        from prompt_toolkit import PromptSession
        from prompt_toolkit.completion import WordCompleter

        session = PromptSession(
            completer=WordCompleter(
                [
                    "/help",
                    "/sessions",
                    "/new",
                    "/resume",
                    "/restart",
                    "/vault",
                    "/org",
                    "/pulse",
                    "/evolve",
                    "/checks",
                    "/doctor",
                    "/model",
                    "/clear",
                    "/exit",
                ],
                ignore_case=True,
            )
        )
        return lambda: session.prompt("❯ ")
    except ImportError:
        return lambda: input(f"{AMBER}❯{RESET} ")


def run_repl(session_id: str = "cli_main") -> int:
    cfg = load_config()
    vault = NinaVault()
    current_session = session_id
    kernel = NinaKernel(cfg, vault=vault, session_id=current_session)
    _print_banner(f"standalone ({kernel.workdir.name}) · session={current_session}", cfg, vault)

    prompt_fn = _get_prompt_fn()
    while True:
        try:
            line = prompt_fn().strip()
        except EOFError:
            print()
            break
        except KeyboardInterrupt:
            print(f"\n{SLATE}Tip: type /exit to quit, /restart to reset session, or press Ctrl+D.{RESET}")
            continue
        if not line:
            continue
        if line in {"/exit", "/quit", "exit", "quit"}:
            break
        if line == "/help":
            print(
                "\nCommands:\n"
                "  /sessions         List saved conversation sessions\n"
                "  /new [name]       Start a fresh conversation session\n"
                "  /resume <id>      Switch to an existing session\n"
                "  /restart          Clear current session and reset kernel state\n"
                "  /vault            Show active facts, rules, skills, and episodes\n"
                "  /org              Show recent Elastic Budgeted Org runs & tickets\n"
                "  /pulse            Run proactive EVI watcher sweep\n"
                "  /evolve           Review and resolve pending evolution proposals\n"
                "  /checks           Run compileall + pytest/unittest verification gate\n"
                "  /doctor           Run provider, live chat, self-check, and GitHub diagnostics\n"
                "  /model            Select live chat model from active BYOK provider\n"
                "  /clear            Clear current CLI conversation session\n"
                "  /exit             Quit (Ctrl+C interrupts an active turn without losing session)\n"
            )
            continue
        if line == "/sessions":
            sessions = vault.list_sessions()
            if not sessions:
                print(f"\n{SLATE}No saved sessions yet (active: {current_session}).{RESET}\n")
            else:
                print(f"\nSaved sessions (active: {current_session}):")
                for s in sessions:
                    mark = "*" if s["session_id"] == current_session else " "
                    print(f"  {mark} {s['session_id']} ({s['message_count']} msgs, last={s['last_timestamp']})")
                print()
            continue
        if line == "/new" or line.startswith("/new "):
            arg = line[4:].strip()
            current_session = arg or f"cli_{int(os.getpid())}_{len(vault.list_sessions()) + 1}"
            kernel = NinaKernel(cfg, vault=vault, session_id=current_session)
            print(f"{GREEN}Switched to fresh session: {current_session}{RESET}")
            continue
        if line.startswith("/resume "):
            target = line[8:].strip()
            if target:
                current_session = target
                kernel = NinaKernel(cfg, vault=vault, session_id=current_session)
                recent = vault.get_recent_messages(current_session, limit=2)
                print(f"{GREEN}Resumed session: {current_session} ({len(recent)} recent msg shown){RESET}")
                for m in recent:
                    print(f"  {SLATE}[{m['role']}] {m['content'][:120]}{RESET}")
            continue
        if line == "/restart":
            vault.clear_session(current_session)
            cfg = load_config()
            kernel = NinaKernel(cfg, vault=vault, session_id=current_session)
            print(f"{GREEN}Session {current_session} restarted cleanly.{RESET}")
            continue
        if line == "/doctor":
            cmd_doctor()
            continue
        if line == "/pulse":
            cmd_pulse(force=True)
            continue
        if line == "/checks":
            cmd_test(live=False)
            continue
        if line == "/model":
            cmd_model()
            cfg = load_config()
            kernel = NinaKernel(cfg, vault=vault, session_id=current_session)
            continue
        if line == "/clear":
            vault.clear_session(current_session)
            print(f"{SLATE}Session history cleared.{RESET}")
            continue
        if line == "/vault":
            st = vault.stats()
            print(f"\nVault stats: {st}")
            for f in vault.query_active("", limit=8):
                print(f"  - {f['subject']} · {f['predicate']}: {f['object']}")
            print()
            continue
        if line == "/org":
            runs = vault.list_org_runs(limit=5)
            if not runs:
                print(f"\n{SLATE}No Elastic Org runs recorded yet.{RESET}\n")
            for run in runs:
                print(f"\nRun {run['id']}: {run['goal']} ({run['status']}, {run['tokens_used']}/{run['total_budget']} tok)")
                for t in run.get("tickets", []):
                    print(f"  ├─ [{t['role_name']}] {t['title']} ({t['status']}, {t['tokens_used']}/{t['token_budget']} tok)")
            print()
            continue
        if line == "/evolve":
            _prompt_pending_proposals(vault)
            continue

        try:
            print(f"{AMBER}you  {RESET}{line}\n")
            res = kernel.run_turn(
                line,
                surface="cli",
                on_status=lambda msg: print(f"{SLATE}  [{msg}]{RESET}"),
            )
            _render_turn(res, is_first=False)
            if res.proposed_ids:
                _prompt_pending_proposals(vault)
        except KeyboardInterrupt:
            print(f"\n{AMBER}[Interrupted via Ctrl+C — active turn stopped, unverified edits rolled back, session '{current_session}' preserved]{RESET}\n")
        except Exception as err:
            print(f"{RED}Error: {err}{RESET}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="nina", description="Nina Standalone Autonomous Agent CLI")
    parser.add_argument("-p", "--prompt", help="Run a single prompt non-interactively and exit")
    parser.add_argument("--workdir", help="Override working directory for file & check tools")
    parser.add_argument("--session", default="cli_main", help="Session ID for conversation memory")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("setup", help="Configure BYOK keys (~/.nina/.env) and provider (~/.nina/config.yaml)")
    sub.add_parser("model", help="Discover and select a live chat model from your provider")
    sub.add_parser("doctor", help="Check provider keys, live chat completion, self-checks, GitHub, and Telegram")
    test_p = sub.add_parser("test", help="Run syntax + pytest suite (add --live for direct API smoke test)")
    test_p.add_argument("--live", action="store_true", help="Also run a live provider tool-calling smoke test")
    sub.add_parser("pulse", help="Run a single proactive EVI watcher sweep")
    daemon_p = sub.add_parser("daemon", help="Run continuous proactive EVI watcher daemon")
    daemon_p.add_argument("--interval", type=int, default=300, help="Sweep interval in seconds (default 300)")
    sub.add_parser("telegram", help="Run standalone Telegram Bot API long-poller")
    merge_p = sub.add_parser("approve-merge", help="Review checks and merge a verified self-dev branch into main")
    merge_p.add_argument("branch", help="Feature branch name to merge (e.g. feature/nina-fix)")
    merge_p.add_argument("--yes", action="store_true", help="Skip interactive confirmation prompt")
    sub.add_parser("update", help="Sync Nina core via git or configured archive")
    chat_p = sub.add_parser("chat", help="Launch interactive Nina CLI (TUI by default)")
    chat_p.add_argument("--repl", action="store_true", help="Launch the plain REPL instead of the TUI")

    args = parser.parse_args(argv)
    if args.workdir:
        os.environ["NINA_WORKDIR"] = str(Path(args.workdir).expanduser().resolve())

    try:
        if args.command == "setup":
            return cmd_setup()
        if args.command == "model":
            return cmd_model()
        if args.command == "doctor":
            return cmd_doctor()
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
            return cmd_update()

        if args.command == "chat":
            cfg = load_config()
            vault = NinaVault()
            kernel = NinaKernel(cfg, vault=vault, session_id=args.session)
            if args.repl:
                return run_repl(session_id=args.session)
            from .tui import NinaTui  # noqa: PLC0415
            tui = NinaTui(kernel, vault, session_id=args.session)
            return tui.run()

        if args.prompt:
            cfg = load_config()
            kernel = NinaKernel(cfg, session_id=args.session)
            try:
                res = kernel.run_turn(args.prompt, surface="cli")
                _render_turn(res)
                return 0 if res.verified else 1
            except Exception as err:
                print(f"{RED}Error: {err}{RESET}")
                return 1

        return run_repl(session_id=args.session)
    except KeyboardInterrupt:
        print(f"\n{SLATE}Interrupted (Ctrl+C).{RESET}")
        return 130


if __name__ == "__main__":
    sys.exit(main())
