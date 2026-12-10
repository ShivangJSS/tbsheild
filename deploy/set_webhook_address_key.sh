#!/bin/bash
# For a gateway that cannot send a header: makes a new random key for the end of the webhook address, saves it in the iStage settings
# and restarts the TB Shield API so that it takes effect. The key is never shown: the full address is written to
# deploy/whatsapp-webhook.local.md (not in Git), to be pasted into the gateway's "Whatsapp Callbackurl" box.
# Running it again makes a new key: the old address stops working at once. It sends no message and changes nothing else.
set -u
cd "$(dirname "$0")"
NOTE=whatsapp-webhook.local.md
BASE="https://istage.indevconsultancy.com/tbshield/api/v1/webhooks/whatsapp"
KEY=$(openssl rand -hex 32) && [[ "$KEY" =~ ^[0-9a-f]{64}$ ]] || { echo "Nothing saved: could not make a key."; exit 1; }

REMOTE='set -eu; umask 077; F="${ENV_FILE:-$HOME/tbshield-app/.env}"; IFS= read -r K; test -n "$K"; test -s "$F"
if [ -z "${ENV_FILE:-}" ]; then
  grep -q whatsapp_webhook_path_key "$HOME/tbshield-app/backend/app/config.py" || { echo "Nothing saved: this version of TB Shield on iStage does not have the address key yet. Release first."; exit 1; }
fi
T=$(mktemp "$F.XXXXXX"); trap "rm -f \"$T\"" EXIT
awk "!/^WHATSAPP_WEBHOOK_PATH_KEY=/" "$F" > "$T"; printf "WHATSAPP_WEBHOOK_PATH_KEY=%s\n" "$K" >> "$T"; chmod 600 "$T"; mv "$T" "$F"
if [ -z "${ENV_FILE:-}" ]; then
  systemctl --user restart tbshield-api
  n=0; until curl -sf -o /dev/null http://127.0.0.1:${API_PORT:-8017}/api/v1/health || [ $n -ge 40 ]; do n=$((n+1)); sleep 1; done
  [ $n -lt 40 ] || { echo "Saved, but TB Shield did not answer after the restart. Check it."; exit 3; }
fi
echo "Saved (${#K} characters)."'

note() {
  [ -n "${ENV_FILE:-}" ] && NOTE="${NOTE_FILE:-/dev/null}"
  umask 077
  { [ -f "$NOTE" ] && awk '/^## Callback address with a key/{exit} {print}' "$NOTE"
    printf '## Callback address with a key (made %s)\n\nPaste this whole line into the gateway portal, "Whatsapp Callbackurl", with "No Selected":\n\n%s/%s\n' "$(date '+%d %b %Y %H:%M')" "$BASE" "$KEY"; } > "$NOTE.tmp" && mv "$NOTE.tmp" "$NOTE"
  echo "The full address is in deploy/$NOTE (last line). Do not paste it into chat or email."
}

if [ -n "${ENV_FILE:-}" ]; then printf '%s\n' "$KEY" | ENV_FILE="$ENV_FILE" bash -c "$REMOTE" && note; exit; fi      # for testing on a copy
for _ in 1 2 3 4 5; do
  printf '%s\n' "$KEY" | ssh istage "bash -c $(printf %q "$REMOTE")"; r=$?
  if [ $r -eq 0 ] || [ $r -eq 3 ]; then note; exit $r; fi
  [ $r -ne 255 ] && exit $r                                       # 255: the connection dropped. Saving the same key twice is harmless
  sleep 4
done
echo "Could not connect to iStage. Please try again."; exit 1
