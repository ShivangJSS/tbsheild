#!/bin/zsh
# Runs the lab app's data layer (real SQLite + real signed requests) against a real server on the TEST database.
# Usage: backend/scripts/app_live_test.sh [extra flutter test arguments]
set -e
cd "$(dirname "$0")/.."
TEST_URL=$(grep '^TEST_DATABASE_URL=' .env | cut -d= -f2-)
.venv/bin/python scripts/reset_db.py "$TEST_URL" >/dev/null
ALEMBIC_DATABASE_URL="$TEST_URL" .venv/bin/alembic upgrade head >/dev/null 2>&1
SEED_PASSWORD=Test-only-password-1 .venv/bin/python -m app.seed.load "$TEST_URL" >/dev/null
DATABASE_URL="$TEST_URL" RATE_LIMIT=off UPLOADS_DIR=$(mktemp -d) .venv/bin/uvicorn app.main:app --port ${PORT:-8001} --log-level warning > /tmp/tbshield-app-live-api.log 2>&1 &
API=$!; trap "kill $API 2>/dev/null" EXIT
for i in {1..40}; do curl -s -o /dev/null http://127.0.0.1:${PORT:-8001}/api/v1/health && break; sleep 0.5; done
cd ../mobile/app && API_BASE=http://127.0.0.1:${PORT:-8001}/api/v1 flutter test test/live "$@"
