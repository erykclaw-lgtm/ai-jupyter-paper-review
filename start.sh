#!/usr/bin/env bash
# Start Paper Review JupyterLab with clean Python environment

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR"
. "$SCRIPT_DIR/server-python.sh"
find_server_python || { echo "Run ./setup.sh first."; exit 1; }
JUPYTER="$(dirname "$PYTHON")/jupyter-lab"
export PATH="$(server_path):$PATH"

echo "Starting Paper Review..."
echo "  Python: $("$PYTHON" --version)"
echo "  JupyterLab: $("$JUPYTER" --version)"
echo ""

NEWEST_SRC=$(find src style -name "*.ts" -o -name "*.tsx" -o -name "*.css" 2>/dev/null | xargs ls -t 2>/dev/null | head -1)
NEWEST_LIB=$(find lib -name "*.js" 2>/dev/null | xargs ls -t 2>/dev/null | head -1)

if [ -z "$NEWEST_LIB" ] || [ -n "$NEWEST_SRC" ] && [ "$NEWEST_SRC" -nt "$NEWEST_LIB" ]; then
  echo "Building extension..."
  jlpm build || { echo "Build failed"; exit 1; }
  echo ""
else
  echo "Extension up to date, skipping build."
  echo ""
fi

echo "Linking extension..."
jupyter labextension develop . --overwrite || { echo "Extension link failed"; exit 1; }
echo ""

if [ -n "${TMUX:-}" ] || ! command -v tmux >/dev/null 2>&1; then
  echo "Starting JupyterLab here..."
  exec "$JUPYTER" "$@"
fi

SESSION="paper-review"

if tmux has-session -t "$SESSION" 2>/dev/null; then
  echo "Restarting existing tmux session '$SESSION'..."
  tmux send-keys -t "$SESSION" C-c ""
  sleep 1
  tmux send-keys -t "$SESSION" "unset PYTHONPATH && export PATH=\"$PATH\" && cd \"$SCRIPT_DIR\" && \"$JUPYTER\"" Enter
else
  echo "Creating tmux session '$SESSION'..."
  tmux new-session -d -s "$SESSION" \
    "unset PYTHONPATH; export PATH=\"$PATH\"; cd \"$SCRIPT_DIR\"; \"$JUPYTER\""
fi

echo "JupyterLab running in tmux session '$SESSION'"
echo "  Attach: tmux attach -t $SESSION"
echo "  Stop:   tmux kill-session -t $SESSION"
