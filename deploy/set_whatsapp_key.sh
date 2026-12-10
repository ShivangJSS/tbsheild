#!/bin/bash
# Saves the WhatsApp API key in the iStage settings. A person runs this and pastes the key, which stays hidden.
# The key goes through stdin only: not into the command history, the process list or Git.
# It does not switch sending on, restart TB Shield or send any message.
set -u
read -rsp "Paste the WhatsApp API key (it stays hidden), then press Enter: " KEY; echo
[[ "$KEY" =~ ^[A-Za-z0-9._=+/-]{8,200}$ ]] || { echo "Nothing saved: the key is blank, too short or has spaces or unusual characters."; exit 1; }

REMOTE='set -eu; umask 077; F="${ENV_FILE:-$HOME/tbshield-app/.env}"; IFS= read -r K; test -n "$K"; test -s "$F"
grep -qx "WHATSAPP_MODE=off" "$F" || { echo "Nothing saved: sending is not off."; exit 1; }
T=$(mktemp "$F.XXXXXX"); trap "rm -f \"$T\"" EXIT
awk "!/^WHATSAPP_API_KEY=/" "$F" > "$T"; printf "WHATSAPP_API_KEY=%s\n" "$K" >> "$T"; chmod 600 "$T"; mv "$T" "$F"
echo "Saved (${#K} characters). Sending is still off."'

if [ -n "${ENV_FILE:-}" ]; then printf '%s\n' "$KEY" | ENV_FILE="$ENV_FILE" bash -c "$REMOTE"; exit; fi      # for testing on a copy
for _ in 1 2 3 4 5; do
  printf '%s\n' "$KEY" | ssh istage "bash -c $(printf %q "$REMOTE")"; r=$?
  [ $r -ne 255 ] && exit $r                                       # 255: the connection dropped. Saving twice is harmless
  sleep 4
done
echo "Could not connect to iStage. Please try again."; exit 1
