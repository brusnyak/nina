#!/usr/bin/env bash
set -euo pipefail

NINA_HOME="${NINA_HOME:-$HOME/.nina}"
VENV_DIR="$NINA_HOME/venv"
BIN_DIR="$HOME/.local/bin"
REPO_SPEC="${NINA_REPO_SPEC:-}"

if command -v python3 >/dev/null 2>&1; then
  PY_BIN="python3"
elif command -v python >/dev/null 2>&1; then
  PY_BIN="python"
else
  echo "Error: Python 3.11+ is required." >&2
  exit 1
fi

"$PY_BIN" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' || {
  echo "Error: Python 3.11+ is required (found $("$PY_BIN" --version))." >&2
  exit 1
}

mkdir -p "$NINA_HOME" "$BIN_DIR"

if [ ! -d "$VENV_DIR" ]; then
  echo "Creating isolated Nina environment at $VENV_DIR..."
  "$PY_BIN" -m venv "$VENV_DIR"
fi

if [ -f "./pyproject.toml" ] && [ -d "./nina_pkg/nina" ]; then
  echo "Installing Nina from local checkout..."
  "$VENV_DIR/bin/python" -m pip install --upgrade --quiet -e ".[tui]"
elif [ -n "$REPO_SPEC" ]; then
  echo "Installing Nina from $REPO_SPEC..."
  "$VENV_DIR/bin/python" -m pip install --upgrade --quiet "$REPO_SPEC"
else
  echo "Installing Nina from PyPI..."
  "$VENV_DIR/bin/python" -m pip install --upgrade --quiet "nina-agent[tui]"
fi

ln -sf "$VENV_DIR/bin/nina" "$BIN_DIR/nina"

echo ""
echo "Nina installed at $BIN_DIR/nina"
echo "Next steps:"
echo "  nina setup         # Configure NVIDIA NIM / Gemini / OpenRouter API key"
echo "  nina doctor        # Verify model discovery, chat ping, and self-checks"
echo "  nina test --live   # Run live tool-calling smoke test"
echo "  nina pulse         # Run proactive EVI watcher sweep"
echo "  nina               # Start interactive Nina CLI"
