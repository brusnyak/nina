# Nina

Standalone Python autonomous engineering agent with:

- **BYOK Multi-Provider Config** (`~/.nina/.env` + `~/.nina/config.yaml`): NVIDIA NIM (auto-discovered chat-filtered Nemotron models), Gemini, OpenRouter, or any OpenAI-compatible endpoint.
- **VOC Metareasoning Router**: Routes between `skill_direct`, `bounded_tactical`, and `deep_escalation` based on complexity, mutation risk, skill match, and historical failure rate.
- **Elastic Budgeted Org**: Decomposes multi-domain goals into scoped role tickets (`Planner`, `Engineer`, `Researcher`, `Reviewer`) with hard token budgets and a reviewer gate.
- **Temporal SQLite + FTS5 Vault** (`~/.nina/vault.db`): Stores superseding temporal facts, active rules, procedural skills, episodes, evolution proposals, watchers, and EVI logs.
- **Verified Self-Development Tools**: Path-confined file reads/patches/writes, allowlisted commands, mandatory `compileall` + unit test verification, and automatic snapshot rollback on failure.
- **Proactive EVI Daemon**: Computes Expected Value of Information (`(Novelty * Actionability * Urgency) - Interruption_Cost`) across local repo checks and GitHub releases/commits, optionally dispatching alerts to Telegram.

---

## 1. Push to a New GitHub Repo

React/UI files and `.env` are already excluded in `.gitignore`. Verify before your first commit:

```bash
git init
git status        # Confirm only nina_pkg/, pyproject.toml, install.sh, npm/, README.md, .env.example appear
git add .
git commit -m "Initial standalone Python Nina core"
git branch -M main
git remote add origin https://github.com/<your-user>/nina.git
git push -u origin main
```

---

## 2. One-Command Install

Choose whichever workflow you prefer:

### Option A — `npx` / `npm` Launcher (zero JS dependencies)

```bash
# Run directly from a cloned checkout
npx ./npm setup
npx ./npm doctor

# Or install globally as the `nina` command
npm install -g ./npm
nina setup
```

*(Once published to npm as `nina-agent`, anyone can run `npx nina-agent setup` directly.)*

### Option B — `pipx` or `uv` (recommended for GitHub)

```bash
pipx install "git+https://github.com/<your-user>/nina.git"
# or
uv tool install "git+https://github.com/<your-user>/nina.git"
```

### Option C — `install.sh` (creates isolated `~/.nina/venv` + `~/.local/bin/nina`)

```bash
# From local clone:
bash install.sh

# Or remotely from GitHub:
NINA_REPO_SPEC="git+https://github.com/<your-user>/nina.git" bash -c "$(curl -fsSL https://raw.githubusercontent.com/<your-user>/nina/main/install.sh)"
```

---

## 3. Setup & Verify

```bash
# 1. Configure provider & API key (NVIDIA NIM, Gemini, OpenRouter, or custom)
nina setup

# 2. Verify provider discovery, live chat ping, and Python self-checks
nina doctor

# 3. Run unit tests + live tool-calling smoke test
nina test --live

# 4. Run proactive EVI watcher sweep (or continuous background daemon)
nina pulse
nina daemon --interval 300

# 5. Launch interactive Nina REPL
nina
```

### Environment Variables

See `.env.example`. Keys resolve in precedence order:
1. Explicit shell export (`export NVIDIA_API_KEY=...`)
2. `~/.nina/.env` (created by `nina setup`)
3. Current workspace `.env`

---

## Package Layout

```text
nina_pkg/
  nina/
    cli.py              # CLI commands (setup, doctor, test, pulse, daemon, chat, telegram, update)
    kernel.py           # Agentic tool loop with parallel reads, verification gate, auto-rollback
    providers.py        # NVIDIA NIM / OpenRouter / Gemini / OpenAI-compatible client & chat filter
    voc.py              # Rational Value-of-Computation router
    org.py              # Elastic Budgeted Org delegation & Reviewer Gate
    vault.py            # SQLite + FTS5 temporal knowledge, rules, skills, watchers, EVI logs
    tools.py            # Path-confined self-dev tools & allowlisted command runner
    daemon.py           # Proactive EVI watcher daemon (local checks, GitHub, Telegram)
    telegram_bridge.py  # Telegram Bot API bridge
    bridge.py           # JSON CLI bridge for external dashboards
    config.py           # Layered .env + YAML/JSON config loader
    updater.py          # Git/archive sync updater with compileall validation
  tests/                # Standalone unittest suite
npm/                    # Zero-dependency Node CLI launcher
pyproject.toml          # Root Python package definition
install.sh              # Isolated venv installer
```
