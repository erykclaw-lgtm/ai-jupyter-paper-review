#!/usr/bin/env bash
# setup.sh — One-shot environment setup for Paper Review.
#
# Usage:
#   ./setup.sh
#
# Idempotent: safe to re-run. It installs/links everything the dev server
# needs, then you start the app with ./start.sh.
#
# What it does:
#   1. Installs the server + lab extension into .venv-server, or into the Python
#      named by PAPER_REVIEW_PYTHON (the one ./start.sh runs JupyterLab from).
#   2. Installs the optional openai-codex SDK from PyPI so GPT/Codex models
#      work.
#   3. Installs (or updates) the optional Antigravity CLI (agy) so Gemini
#      models work.
#   4. Installs JS deps and builds the frontend.
#   5. Creates the "paper-review" kernel venv (./create_kernel.sh).
#
# Requirements: python3 (3.10+) and Node.js 18+ on PATH.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR"

# ── Pick the Python that runs the server ───────────────────────────────────
. "$SCRIPT_DIR/server-python.sh"
if ! find_server_python; then
  python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null \
    || { echo "ERROR: Python 3.10 or newer is needed." >&2; exit 1; }
  echo "Creating the server's Python environment in .venv-server..."
  python3 -m venv "$SCRIPT_DIR/.venv-server"
  PYTHON="$SCRIPT_DIR/.venv-server/bin/python"
fi
export PATH="$(dirname "$PYTHON"):$PATH"      # jlpm and jupyter come with it

echo "=== Paper Review Setup ==="
echo "  Server Python: $PYTHON ($("$PYTHON" --version 2>&1))"
echo ""

# ── 1. Server + lab extension (editable) ───────────────────────────────────
echo "[1/5] Installing the extension (pip install -e .)..."
"$PYTHON" -m pip install -q --upgrade pip
"$PYTHON" -m pip install -q -e .
echo ""

# ── 2. openai-codex SDK (optional GPT/Codex provider) ──────────────────────
echo "[2/5] Setting up the Codex SDK (GPT models)..."
# openai-codex is published on PyPI (>=0.144) with a matched cli-bin — no
# more git clone needed.
"$PYTHON" -m pip install -q --upgrade "openai-codex>=0.170"
# Verify so a broken install fails loudly here, not at runtime as an HTTP 409.
if "$PYTHON" -c "import openai_codex" 2>/dev/null; then
  echo "      Codex SDK ready."
else
  echo "      [warn] openai-codex still not importable — GPT models will be unavailable." >&2
fi
echo ""

# ── 3. Antigravity CLI (optional Gemini provider) ──────────────────────────
echo "[3/5] Setting up the Antigravity CLI (Gemini models)..."
AGY="$HOME/.local/bin/agy"
if [ -x "$AGY" ] || command -v agy >/dev/null 2>&1; then
  AGY="$(command -v agy 2>/dev/null || echo "$AGY")"
  "$AGY" update </dev/null || echo "      [warn] agy update failed; continuing." >&2
else
  # Google's official installer: verifies the download's checksum and
  # installs to ~/.local/bin/agy.
  curl -fsSL https://antigravity.google/cli/install.sh | bash \
    || echo "      [warn] Antigravity CLI install failed — Gemini models will be unavailable." >&2
fi
if [ -x "$AGY" ]; then
  echo "      agy $("$AGY" --version 2>/dev/null) ready. If you haven't signed in yet,"
  echo "      run 'agy' once in a terminal and choose Google sign-in."
fi
echo ""

# ── 4. Frontend ─────────────────────────────────────────────────────────────
echo "[4/5] Installing JS deps and building the frontend..."
jlpm install
jlpm build
"$PYTHON" -m jupyter labextension develop . --overwrite
echo ""

# ── 5. Kernel venv ───────────────────────────────────────────────────────────
echo "[5/5] Creating the Paper Review kernel..."
bash "$SCRIPT_DIR/create_kernel.sh"
echo ""

for tool in claude pandoc tectonic; do
  command -v "$tool" >/dev/null 2>&1 || echo "  [warn] $tool isn't installed; see Requirements in the README." >&2
done
echo "=== Setup complete ==="
echo "  Start the app with:  ./start.sh"
