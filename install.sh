#!/usr/bin/env bash
# ============================================================================
# Nina Agent Installer — Linux / macOS / WSL2
# ============================================================================
# One-command install:
#   curl -fsSL https://nina-agent.dev/install.sh | bash
#
# Stages:
#   1. Detect OS/arch and require Python 3.11+
#   2. Create isolated venv at ~/.nina/venv
#   3. Install nina-agent[tui] from PyPI (stable) or git main
#   4. Symlink ~/.local/bin/nina -> venv bin/nina
#
# 'nina update' (not reinstall) is the supported self-update path after install.
# ============================================================================
set -euo pipefail

REPO_URL="${NINA_REPO_URL:-https://github.com/brusnyak/nina.git}"
CHANNEL="${NINA_INSTALL_CHANNEL:-stable}"   # stable | main
INSTALL_DIR="${NINA_INSTALL_DIR:-}"
NINA_HOME="${NINA_HOME:-$HOME/.nina}"
VENV_DIR="$NINA_HOME/venv"
BIN_DIR="${NINA_BIN_DIR:-$HOME/.local/bin}"
NON_INTERACTIVE="${NINA_NON_INTERACTIVE:-false}"
VERBOSE="${NINA_VERBOSE:-false}"

case "$CHANNEL" in
    stable|main) ;;
    *) printf -- '--channel must be stable or main, not %s\n' "$CHANNEL" >&2; exit 2 ;;
esac

INSTALL_LOG="$NINA_HOME/logs/install.log"
mkdir -p "$NINA_HOME" "$BIN_DIR"

if [ -t 1 ] && [ -z "${NO_COLOR:-}" ]; then
    C_RED=$'\033[0;31m' C_GREEN=$'\033[0;32m' C_YELLOW=$'\033[0;33m'
    C_CYAN=$'\033[0;36m' C_BOLD=$'\033[1m' C_DIM=$'\033[2m' C_NC=$'\033[0m'
else
    C_RED="" C_GREEN="" C_YELLOW="" C_CYAN="" C_BOLD="" C_DIM="" C_NC=""
fi

log()     { printf '%s→%s %s\n' "$C_CYAN" "$C_NC" "$*"; }
log_ok()  { printf '%s✓%s %s\n' "$C_GREEN" "$C_NC" "$*"; }
log_warn(){ printf '%s⚠%s %s\n' "$C_YELLOW" "$C_NC" "$*"; }
log_err() { printf '%s✗%s %s\n' "$C_RED" "$C_NC" "$*" >&2; }
fail()    { log_err "$1"; exit 1; }

# --- Python requirement -------------------------------------------------------
if command -v python3 >/dev/null 2>&1; then
    PY_BIN="python3"
elif command -v python >/dev/null 2>&1; then
    PY_BIN="python"
else
    fail "Python 3.11+ is required to install Nina."
fi

py_version=$("$PY_BIN" -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')
"$PY_BIN" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' || {
    fail "Python 3.11+ is required (found $py_version)."
}

log "Python $py_version at $PY_BIN"

# --- OS/arch detection (mirrors Hermes target keys) --------------------------
detect_platform() {
    local _arch _os
    case "$(uname -m)" in
        arm64|aarch64) _arch="arm64" ;;
        x86_64|amd64)  _arch="x64" ;;
        *) _arch="$(uname -m)" ;;
    esac
    case "$(uname -s)" in
        Linux)  _os="linux" ;;
        Darwin) _os="darwin" ;;
        *)      _os="$(uname -s | tr '[:upper:]' '[:lower:]')" ;;
    esac
    echo "${_os}-${_arch}"
}

PLATFORM="$(detect_platform)"
log "Platform: $PLATFORM"

# --- Create isolated venv -----------------------------------------------------
if [ ! -d "$VENV_DIR" ]; then
    log "Creating isolated Nina environment at $VENV_DIR..."
    "$PY_BIN" -m venv "$VENV_DIR"
fi

VENV_PY="$VENV_DIR/bin/python"

# --- Install nina-agent -------------------------------------------------------
install_nina() {
    local spec="$1"
    log "Installing nina-agent from $spec..."
    "$VENV_PY" -m pip install --upgrade --quiet "$spec"
}

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ -d "$SCRIPT_DIR/nina_pkg" ]; then
    log "Installing local Nina package from $SCRIPT_DIR/nina_pkg..."
    "$VENV_PY" -m pip install --upgrade --quiet -e "$SCRIPT_DIR/nina_pkg[tui]"
elif [ "$CHANNEL" = stable ]; then
    install_nina "nina-agent[tui]"
else
    install_nina "git+${REPO_URL}@main#egg=nina-agent[tui]"
fi

ln -sf "$VENV_DIR/bin/nina" "$BIN_DIR/nina"

# --- Verify -------------------------------------------------------------------
log_ok "Nina installed at $BIN_DIR/nina"
"$BIN_DIR/nina" --help >/dev/null 2>&1 || fail "nina CLI did not install correctly"

cat <<EOF

${C_GREEN}Nina installed.${C_NC}
  binary : $BIN_DIR/nina
  venv   : $VENV_DIR
  home   : $NINA_HOME

Next steps:
  nina setup     # configure provider + API key (~/.nina/.env, chmod 600)
  nina doctor    # verify provider, key, and self-checks
  nina           # start interactive CLI

Update (seamless, no reinstall):
  nina update    # syncs from configured update_source or git remote

EOF
