#!/bin/bash
# Runs ON THE SERVER (started by push_staging.sh). Installs the release waiting in ~/tbshield-app/next.
#  1. backs up the database, uploads, code, web pages and web server rules, and checks that the database backup is complete
#  2. updates the database from the NEW code while the old code stays live; if that fails, it stops and no live file is changed
#  3. puts the new files in place, restarts the API and checks it; if it does not answer, the previous files are put back
# The database is never downgraded: each update only adds to it, so the previous code can run on the updated database.
set -uo pipefail
umask 077
APP=${APP:-$HOME/tbshield-app}
WEB=${WEB:-/var/www/html/istage.indevconsultancy.com/new/tbshield}
NEXT=$APP/next
PY=$APP/backend/.venv/bin
HEALTH=${HEALTH:-http://127.0.0.1:8017/api/v1/health}
STAMP=$(date +%Y%m%d-%H%M%S)
B=$APP/backups/release-$STAMP
say() { echo "$(date '+%H:%M:%S') $*"; }
stop() { say "STOPPED: $*"; exit 1; }

# These three can be replaced in tests (deploy/test_remote_release.sh).
declare -F dump >/dev/null || dump() { LD_LIBRARY_PATH=$APP/mysql/lib "$APP/mysql/base/bin/mysqldump" --defaults-extra-file="$APP/mysql/root.cnf" --single-transaction --no-tablespaces --set-gtid-purged=OFF --routines --triggers tbshield; }
declare -F migrate >/dev/null || migrate() { (cd "$NEXT/backend" && "$PY/alembic" upgrade head); }
declare -F restart >/dev/null || restart() { systemctl --user restart tbshield-api; }
KEEP=(--exclude=.venv --exclude=.env --exclude=uploads --exclude=__pycache__ --exclude=.pytest_cache)

put() {   # put <folder with backend/ and web/>: makes the live files the same as that folder; the server's own files are kept
  # --checksum: compares the contents, so a changed file with the same size and time is never skipped
  rsync -a --checksum --delete "${KEEP[@]}" "$1/backend/" "$APP/backend/" && rsync -a --checksum --delete --chmod=D755,F644 --exclude=downloads "$1/web/" "$WEB/"
}
# Healthy: the API answers, and the page gate can send the sign-in page (the web server passes every page to the gate, so without it nobody could sign in).
healthy() { for _ in $(seq 1 "${TRIES:-20}"); do [ "$(curl -s -o /dev/null -m 5 -w '%{http_code}' "$HEALTH")" = 200 ] && [ "$(curl -s -o /dev/null -m 5 -w '%{http_code}' "${HEALTH%/health}/pages/login")" = 200 ] && return 0; sleep "${WAIT:-1}"; done; return 1; }

exec 9>"$APP/.release.lock"
flock -n 9 || stop "another release is running"
[ -s "$NEXT/backend/app/main.py" ] && [ -s "$NEXT/web/index.html" ] && [ -s "$NEXT/web/.htaccess" ] || stop "the uploaded release is not complete"

say "1. Backup in $B"
mkdir -p "$B" || stop "could not make the backup folder"
dump > "$B/tbshield.sql" || stop "the database backup failed"
tail -n 1 "$B/tbshield.sql" | grep -q "Dump completed" || stop "the database backup is not complete"
gzip "$B/tbshield.sql" || stop "the database backup could not be compressed"
rsync -a "${KEEP[@]}" "$APP/backend/" "$B/backend/" && rsync -a --exclude=downloads "$WEB/" "$B/web/" && rsync -a "$APP/uploads/" "$B/uploads/" || stop "the file backup failed"
[ -s "$B/backend/app/main.py" ] && [ -s "$B/web/.htaccess" ] || stop "the file backup is not complete"

say "2. Database update"
ln -sfn "$APP/.env" "$NEXT/backend/.env"
if ! cmp -s "$NEXT/backend/requirements.txt" "$APP/backend/requirements.txt"; then
  "$PY/pip" install -q -r "$NEXT/backend/requirements.txt" || stop "the Python packages could not be installed"
fi
migrate || stop "the database update failed. No live file was changed; the old version is still running. Database backup: $B/tbshield.sql.gz"

# The page gate reads the pages from the web folder; the setting is added once and never changed afterwards.
grep -q '^WEB_DIR=' "$APP/.env" 2>/dev/null || echo "WEB_DIR=$WEB" >> "$APP/.env"

say "3. New files, restart and check"
if put "$NEXT" && restart && healthy; then
  say "RELEASED. Backup: $B"
  exit 0
fi
say "The new version did not start. Putting the previous files back."
if put "$B" && restart && healthy; then say "ROLLED BACK: the previous version is running. Backup: $B"; exit 2; fi
say "ROLLBACK FAILED: the API does not answer. Backup: $B"
exit 3
