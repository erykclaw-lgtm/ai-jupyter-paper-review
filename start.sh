#!/usr/bin/env bash
# Start Paper Review JupyterLab with clean Python environment

# Use miniforge Python explicitly
PYTHON="/usr/local/bin/python3"
JUPYTER="/usr/local/bin/jupyter-lab"

# Clear any conflicting PYTHONPATH
unset PYTHONPATH

# Ensure miniforge bin is first in PATH
export PATH="/usr/local/bin:$PATH"

cd "$(dirname "$0")"

echo "Starting Paper Review..."
echo "  Python: $($PYTHON --version)"
echo "  JupyterLab: $($JUPYTER --version)"
echo ""

exec "$JUPYTER" "$@"
