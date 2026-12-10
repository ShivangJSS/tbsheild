#!/bin/zsh
# Local only: drop everything, apply migrations, load the sample data.
set -e
cd "$(dirname "$0")/.."
.venv/bin/python scripts/reset_db.py
.venv/bin/alembic upgrade head 2>&1 | grep -E "pymysql.err|Running upgrade" || true
.venv/bin/python -m app.seed.load
