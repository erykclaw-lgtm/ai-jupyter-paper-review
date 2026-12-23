# Sourced by setup.sh, start.sh and service.sh. Sets PYTHON to the interpreter that runs JupyterLab:
# PAPER_REVIEW_PYTHON if set, else .venv-server (made by setup.sh), else python3 if the
# extension is already installed there.
find_server_python() {
  unset PYTHONPATH
  PYTHON="${PAPER_REVIEW_PYTHON:-}"
  if [ -z "$PYTHON" ] && [ -x "$SCRIPT_DIR/.venv-server/bin/python" ]; then
    PYTHON="$SCRIPT_DIR/.venv-server/bin/python"
  fi
  if [ -z "$PYTHON" ] && python3 -c 'import jupyterlab, jupyter_paper_review' 2>/dev/null; then
    PYTHON="$(command -v python3)"
  fi
  [ -n "$PYTHON" ]
}

# PATH for the server: its own Python first, then wherever the claude CLI lives.
server_path() {
  local claude_dir="" nvm="${NVM_DIR:-$HOME/.nvm}/versions/node" ver
  if command -v claude >/dev/null 2>&1; then
    claude_dir="$(dirname "$(command -v claude)")"
  elif [ -d "$nvm" ]; then
    for ver in $(ls -r "$nvm"); do
      if [ -x "$nvm/$ver/bin/claude" ]; then claude_dir="$nvm/$ver/bin"; break; fi
    done
  fi
  echo "$(dirname "$PYTHON")${claude_dir:+:$claude_dir}:$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
}
