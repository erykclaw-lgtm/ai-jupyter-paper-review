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
#   1. Installs the server + lab extension into the miniforge Python
#      (the same interpreter ./start.sh runs JupyterLab from).
#   2. Installs the optional openai-codex SDK from PyPI so GPT/Codex models
#      work.
#   3. Installs (or updates) the optional Antigravity CLI (agy) so Gemini
#      models work.
#   4. Installs JS deps and builds the frontend.
#   5. Creates the "paper-review" kernel venv (./create_kernel.sh).
#
# Requirements: either miniforge or a python3 on PATH.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR"

# Clear any conflicting PYTHONPATH (mirrors start.sh).
unset PYTHONPATH

# ── Pick the Python that runs the server ───────────────────────────────────
# Prefer miniforge (what start.sh uses) so the extension + Codex SDK land in
# the same interpreter that serves JupyterLab. Fall back to python3 on PATH.
MINIFORGE_PY="/usr/local/bin/python3"
if [ -x "$MINIFORGE_PY" ]; then
  PYTHON="$MINIFORGE_PY"
else
  PYTHON="$(command -v python3 || true)"
fi
if [ -z "$PYTHON" ]; then
  echo "ERROR: no python3 found (looked for miniforge and PATH)." >&2
  exit 1
fi

echo "=== Paper Review Setup ==="
echo "  Server Python: $PYTHON ($("$PYTHON" --version 2>&1))"
echo ""

# ── 1. Server + lab extension (editable) ───────────────────────────────────
echo "[1/5] Installing the extension (pip install -e .)..."
"$PYTHON" -m pip install -q --upgrade pip
"$PYTHON" -m pip install -q -e .
"$PYTHON" -m jupyter labextension develop . --overwrite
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
echo ""

# ── 5. Kernel venv ───────────────────────────────────────────────────────────
echo "[5/5] Creating the Paper Review kernel..."
bash "$SCRIPT_DIR/create_kernel.sh"
echo ""

echo "=== Setup complete ==="
echo "  Start the app with:  ./start.sh"
