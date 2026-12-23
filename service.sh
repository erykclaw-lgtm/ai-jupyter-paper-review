#!/usr/bin/env bash
# Optional, macOS: keep Paper Review running in the background, now and at every login,
# and open it from your own devices over Tailscale.
#
#   ./service.sh                 install or restart
#   ./service.sh --tailscale     the same, and share it with your own Tailscale devices
#   ./service.sh --print         show the launchd job without installing it (hides the token)
#   ./service.sh --stop          stop it and remove it from login
#
# PAPER_REVIEW_PORT changes the port (default 8888). The sign-in token is made on first use
# and kept in remote/.remote-token, which git ignores.
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR"
. "$SCRIPT_DIR/server-python.sh"
[ "$(uname)" = Darwin ] || { echo "This script is for macOS. Use ./start.sh instead."; exit 1; }

LABEL=com.paperreview.jupyter         # the auto-updater looks for this name before it restarts the server
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
PORT="${PAPER_REVIEW_PORT:-8888}"
MODE="${1:-}"

if [ "$MODE" = --stop ]; then
  launchctl bootout "gui/$UID/$LABEL" 2>/dev/null || true
  rm -f "$PLIST"
  echo "Stopped. If you shared it, also run: tailscale serve --http=$PORT off"
  exit 0
fi

find_server_python || { echo "Run ./setup.sh first."; exit 1; }
HOSTS="localhost,127.0.0.1"
if command -v tailscale >/dev/null 2>&1; then
  NAME=$(tailscale status --json 2>/dev/null | "$PYTHON" -c "import json,sys; print(json.load(sys.stdin)['Self']['DNSName'].rstrip('.'))" 2>/dev/null || true)
  [ -z "$NAME" ] || HOSTS="$HOSTS,$NAME,${NAME%%.*}"
fi
TOKEN_FILE=remote/.remote-token
if [ "$MODE" != --print ]; then
  mkdir -p remote/logs
  [ -s "$TOKEN_FILE" ] || ( umask 077; "$PYTHON" -c "import secrets; print(secrets.token_hex(24))" > "$TOKEN_FILE" )
fi

make_plist() {
  "$PYTHON" - "$1" "$LABEL" "$SCRIPT_DIR" "$PYTHON" "$PORT" "$HOSTS" "$(server_path)" "$TOKEN_FILE" <<'PY'
import os, plistlib, sys
dest, label, root, python, port, hosts, path, token_file = sys.argv[1:]
token = "(hidden)" if dest == "-" else open(token_file).read().strip()
job = plistlib.dumps({
    "Label": label,
    # caffeinate keeps the Mac from idle-sleeping while the server runs
    "ProgramArguments": ["/usr/bin/caffeinate", "-is", os.path.join(os.path.dirname(python), "jupyter-lab"), "--no-browser",
                         f"--ServerApp.port={port}", f"--ServerApp.local_hostnames={hosts.split(',')}"],
    "WorkingDirectory": root,
    "EnvironmentVariables": {"HOME": os.path.expanduser("~"), "PATH": path, "JUPYTER_TOKEN": token},
    "RunAtLoad": True, "KeepAlive": True,
    "StandardOutPath": f"{root}/remote/logs/server.log", "StandardErrorPath": f"{root}/remote/logs/server.err.log",
})
if dest == "-":
    sys.stdout.buffer.write(job)
else:
    with open(os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as f:
        f.write(job)
PY
}
if [ "$MODE" = --print ]; then make_plist -; exit 0; fi

mkdir -p "$(dirname "$PLIST")"
make_plist "$PLIST"
launchctl bootout "gui/$UID/$LABEL" 2>/dev/null || true
for _ in 1 2 3 4 5; do launchctl bootstrap "gui/$UID" "$PLIST" 2>/dev/null && break; sleep 1; done
for _ in $(seq 40); do curl -s -o /dev/null "http://127.0.0.1:$PORT/" && UP=1 && break; sleep 0.5; done
[ -n "${UP:-}" ] || { echo "The server didn't start. See remote/logs/server.err.log"; exit 1; }
echo "Paper Review is running at http://localhost:$PORT"
echo "Sign in with the token in $TOKEN_FILE"
if [ "$MODE" = --tailscale ]; then
  # Your own devices only. Never `tailscale funnel`: this server runs code on your Mac.
  tailscale serve --bg --http="$PORT" "http://127.0.0.1:$PORT" >/dev/null
  echo "On your other Tailscale devices: http://${NAME:-<this Mac>}:$PORT"
fi
