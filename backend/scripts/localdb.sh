#!/bin/zsh
# Project-local MySQL 8 for development. Separate from any other MySQL on this machine:
# own data folder (tbshield/.localdb), port 3307, listens on 127.0.0.1 only.
# Usage: backend/scripts/localdb.sh start | stop | status | shell
set -e
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
DB="$ROOT/.localdb"
BIN=/usr/local/mysql/bin
case "$1" in
  start)
    if $BIN/mysqladmin --no-defaults -S "$DB/mysql.sock" -uroot ping >/dev/null 2>&1 || [ -S "$DB/mysql.sock" ] && $BIN/mysqladmin --defaults-extra-file="$DB/root.cnf" ping >/dev/null 2>&1; then echo "already running"; exit 0; fi
    nohup $BIN/mysqld --no-defaults --basedir=/usr/local/mysql --datadir="$DB/data" --socket="$DB/mysql.sock" \
      --pid-file="$DB/mysql.pid" --port=3307 --bind-address=127.0.0.1 --mysqlx=OFF \
      --character-set-server=utf8mb4 --collation-server=utf8mb4_0900_ai_ci --default-time-zone=+00:00 \
      --log-error="$DB/error.log" >/dev/null 2>&1 &
    for i in {1..40}; do [ -S "$DB/mysql.sock" ] && break; sleep 0.5; done
    echo "started on 127.0.0.1:3307" ;;
  stop)   $BIN/mysqladmin --defaults-extra-file="$DB/root.cnf" shutdown && echo stopped ;;
  status) $BIN/mysqladmin --defaults-extra-file="$DB/root.cnf" status ;;
  shell)  shift; $BIN/mysql --defaults-extra-file="$DB/root.cnf" "$@" ;;
  *) echo "usage: $0 start|stop|status|shell"; exit 1 ;;
esac
