#!/bin/bash
# Tests remote_release.sh in a temporary folder: no live files, database or service is used.
# Run it on the server (Linux rsync). On a Mac two checks fail, because Apple's rsync skips changed files with the same size and time.
cd "$(dirname "$0")" || exit 1
SCRIPT=$PWD/remote_release.sh; fails=0
check() { if eval "$2"; then echo "PASS  $1"; else echo "FAIL  $1"; fails=$((fails + 1)); fi; }
setup() {
  T=$(mktemp -d); export APP=$T/app WEB=$T/web TRIES=2 WAIT=0 HEALTH=file:///none
  mkdir -p "$APP"/{backend/app,backend/.venv/bin,uploads,backups,next/backend/app,next/web} "$WEB/downloads"
  echo old > "$APP/backend/app/main.py"; echo old > "$APP/backend/app/removed_later.py"; echo same > "$APP/backend/requirements.txt"; echo venv > "$APP/backend/.venv/keep"
  echo old > "$WEB/index.html"; echo oldrules > "$WEB/.htaccess"; echo apk > "$WEB/downloads/app.apk"; echo scan > "$APP/uploads/1.jpg"; echo secret > "$APP/.env"; ln -s ../.env "$APP/backend/.env"
  echo new > "$APP/next/backend/app/main.py"; echo new > "$APP/next/backend/app/added.py"; echo same > "$APP/next/backend/requirements.txt"; echo new > "$APP/next/web/index.html"; echo newrules > "$APP/next/web/.htaccess"
  dump() { echo "data"; echo "-- Dump completed"; }; migrate() { echo migrated >> "$APP/migrated"; }; restart() { echo r >> "$APP/restarts"; }
  curl() { if [ "$(cat "$APP/backend/app/main.py")" = "${BROKEN:-none}" ] || [ "${BROKEN:-}" = both ]; then echo -n 000; else echo -n 200; fi; }
  flock() { return "${LOCKED:-0}"; }
  export -f dump migrate restart curl flock; unset BROKEN LOCKED
}
run() { bash "$SCRIPT" > "$T/out" 2>&1; code=$?; }
live() { cat "$APP/backend/app/main.py" "$WEB/index.html" "$WEB/.htaccess" | tr '\n' ' '; }

setup; run
check "normal release" '[ $code = 0 ] && [ "$(live)" = "new new newrules " ] && [ -f "$APP/backend/app/added.py" ] && [ ! -f "$APP/backend/app/removed_later.py" ]'
check "the server's own files are kept" '[ "$(cat "$APP/backend/.venv/keep")" = venv ] && [ "$(head -1 "$APP/backend/.env")" = secret ] && [ "$(grep -c "^WEB_DIR=$WEB\$" "$APP/.env")" = 1 ] && [ "$(wc -l < "$APP/.env" | tr -d " ")" = 2 ] && [ "$(cat "$WEB/downloads/app.apk")" = apk ] && [ "$(cat "$APP/uploads/1.jpg")" = scan ]'
check "backup has the database, code, pages, rules and uploads" 'b=$(ls -d "$APP"/backups/release-*) && gunzip -c "$b/tbshield.sql.gz" | grep -q data && [ "$(cat "$b/backend/app/main.py" "$b/web/index.html" "$b/web/.htaccess" "$b/uploads/1.jpg" | tr "\n" " ")" = "old old oldrules scan " ]'
check "pages can be read by the web server, the backup only by us" '[ "$(ls -l "$WEB/index.html" | cut -c1-10)" = "-rw-r--r--" ] && [ "$(ls -ld "$APP"/backups/release-* | cut -c1-10)" = "drwx------" ]'

setup; migrate() { return 1; }; export -f migrate; run
check "database update fails: live files unchanged and no restart" '[ $code = 1 ] && [ "$(live)" = "old old oldrules " ] && [ ! -f "$APP/restarts" ] && [ -f "$APP/backend/app/removed_later.py" ]'
setup; dump() { echo partial; }; export -f dump; run
check "incomplete backup: stops before the database update" '[ $code = 1 ] && [ ! -f "$APP/migrated" ] && [ "$(live)" = "old old oldrules " ]'
setup; dump() { return 1; }; export -f dump; run
check "failed backup: stops before the database update" '[ $code = 1 ] && [ ! -f "$APP/migrated" ]'
setup; export BROKEN=new; run
check "new version does not start: previous files are back and running" '[ $code = 2 ] && [ "$(live)" = "old old oldrules " ] && [ -f "$APP/backend/app/removed_later.py" ] && [ ! -f "$APP/backend/app/added.py" ] && [ "$(wc -l < "$APP/restarts" | tr -d " ")" = 2 ] && [ "$(cat "$APP/backend/.env" "$WEB/downloads/app.apk" | tr "\n" " ")" = "secret apk " ]'
setup; export BROKEN=both; run
check "nothing starts: says so clearly" '[ $code = 3 ] && grep -q "ROLLBACK FAILED" "$T/out"'
setup; rm "$APP/next/web/.htaccess"; run
check "incomplete upload: nothing happens" '[ $code = 1 ] && [ ! -d "$(ls -d "$APP"/backups/release-* 2>/dev/null)" ] && [ "$(live)" = "old old oldrules " ]'
setup; export LOCKED=1; run
check "a second release at the same time is refused" '[ $code = 1 ] && grep -q "another release" "$T/out" && [ ! -f "$APP/migrated" ]'
echo; [ $fails = 0 ] && echo "All release tests passed" || { echo "$fails failed"; cat "$T/out"; exit 1; }
