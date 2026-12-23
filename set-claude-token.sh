#!/usr/bin/env bash
# Store a long-lived Claude token so the Paper Review server doesn't depend on
# the CLI's interactive login (which can get wiped from the keychain).
#
#   ./set-claude-token.sh             # runs `claude setup-token`, then asks you to paste it
#   ./set-claude-token.sh --clipboard # use a token you already copied to the clipboard
#                                     # (handy where you can't type into the terminal)
#   ./set-claude-token.sh --remove    # go back to using the CLI's normal login
#
# The token is saved to ~/.config/paper-review/claude-oauth-token (mode 600),
# outside this repo. The server reads it on every request; no restart needed.
set -euo pipefail

TOKEN_FILE="$HOME/.config/paper-review/claude-oauth-token"

if [[ "${1:-}" == "--remove" ]]; then
  rm -f "$TOKEN_FILE"
  echo "Removed $TOKEN_FILE — the server will use the CLI's normal login again."
  exit 0
fi

if ! command -v claude >/dev/null 2>&1; then
  echo "claude CLI not found on PATH." >&2
  exit 1
fi

TOKEN=""
if [[ "${1:-}" == "--clipboard" ]]; then
  echo "Reading the token from the clipboard..."
  # Strip all whitespace so a token copied across wrapped lines still works.
  TOKEN="$(pbpaste | tr -d '[:space:]')"
else
  echo "Step 1: generating a long-lived token (follow the browser prompt)..."
  claude setup-token
  echo
  echo "Step 2: paste the token printed above (input is hidden)."
  echo "        The CLI may wrap it across two lines; paste all of it, then press"
  echo "        Enter on an empty line to finish."
  while IFS= read -rs LINE; do
    LINE="$(printf '%s' "$LINE" | tr -d '[:space:]')"
    [[ -z "$LINE" ]] && break
    TOKEN+="$LINE"
  done
  echo
fi
if [[ -z "$TOKEN" ]]; then
  echo "No token entered; nothing saved." >&2
  exit 1
fi
if [[ "$TOKEN" != sk-ant-oat* ]]; then
  echo "That doesn't look like a Claude OAuth token (should start with sk-ant-oat). Nothing saved." >&2
  exit 1
fi
echo "Got a ${#TOKEN}-character token."

echo "Step 3: checking it works before saving..."
if ! CLAUDE_CODE_OAUTH_TOKEN="$TOKEN" claude --model haiku --print "Reply with just OK" </dev/null; then
  echo "The token didn't authenticate, so nothing was saved." >&2
  echo "If it was cut off, re-run this script and paste the whole thing." >&2
  exit 1
fi

mkdir -p "$(dirname "$TOKEN_FILE")"
chmod 700 "$(dirname "$TOKEN_FILE")"
( umask 077; printf '%s\n' "$TOKEN" > "$TOKEN_FILE" )
echo "Saved to $TOKEN_FILE"
echo "Done. Claude chats in Paper Review will now use this token."
