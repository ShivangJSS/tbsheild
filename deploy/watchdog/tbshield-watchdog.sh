#!/bin/bash
# TB Shield watchdog, run every minute by the user timer tbshield-watchdog.timer.
# 1. The API on this server: if /health fails 3 minutes in a row, restart tbshield-api (Restart=always only covers crashes, not hangs).
# 2. The public address through the office front server (192.168.3.112, HTTPS): logged only, so outages have timestamps.
LOG=~/tbshield-app/logs/uptime.log; STATE=~/tbshield-app/logs/.watchdog-fails
now=$(date '+%F %T')
api=$(curl -s -o /dev/null -m 10 -w '%{http_code}' http://127.0.0.1:8017/api/v1/health)
db=$(systemctl --user is-active tbshield-mysql)
pub=$(curl -sk -o /dev/null -m 15 -w '%{http_code} %{time_total}s' --resolve istage.indevconsultancy.com:443:192.168.3.112 https://istage.indevconsultancy.com/tbshield/api/v1/health)
fails=$(cat "$STATE" 2>/dev/null || echo 0)
if [ "$api" = 200 ]; then fails=0; else fails=$((fails + 1)); fi
action=""
if [ "$fails" -ge 3 ]; then systemctl --user restart tbshield-api; action=" RESTARTED tbshield-api"; fails=0; fi
[ "$db" = active ] || { systemctl --user start tbshield-mysql; action="$action STARTED tbshield-mysql"; }
echo "$fails" > "$STATE"
echo "$now api=$api db=$db public_https=[$pub]$action" >> "$LOG"
# keep about 30 days
[ "$(wc -l < "$LOG")" -gt 45000 ] && tail -n 43200 "$LOG" > "$LOG.tmp" && mv "$LOG.tmp" "$LOG"
exit 0
