#!/bin/zsh
# Fuzz test: throws thousands of generated requests at every endpoint and fails on any server error (HTTP 5xx).
# Uses the TEST database (rebuilt first) and its own API process on port 8001. Never point this at real data.
# Needs ../.venv-tools with schemathesis:  python3 -m venv ../.venv-tools && ../.venv-tools/bin/pip install schemathesis
set -e
cd "$(dirname "$0")/.."
TEST_URL=$(grep '^TEST_DATABASE_URL=' .env | cut -d= -f2-)
SEED=Test-only-password-1; NEW=Maroon-Lantern-22        # test-only values, same as tests/conftest.py
.venv/bin/python scripts/reset_db.py "$TEST_URL" >/dev/null
ALEMBIC_DATABASE_URL="$TEST_URL" .venv/bin/alembic upgrade head >/dev/null 2>&1
SEED_PASSWORD=$SEED .venv/bin/python -m app.seed.load "$TEST_URL" >/dev/null
DATABASE_URL="$TEST_URL" RATE_LIMIT=off .venv/bin/uvicorn app.main:app --port 8001 --log-level warning > /tmp/tbshield-fuzz-api.log 2>&1 &
API=$!; trap "kill $API 2>/dev/null" EXIT
for i in {1..40}; do curl -s -o /dev/null http://127.0.0.1:8001/api/v1/health && break; sleep 0.5; done
B=http://127.0.0.1:8001/api/v1; JAR=$(mktemp)
CSRF=$(curl -s -c $JAR -H 'Content-Type: application/json' -d "{\"username\":\"sadhana\",\"password\":\"$SEED\"}" $B/auth/login | sed -E 's/.*"csrf_token":"([^"]+)".*/\1/')
CSRF=$(curl -s -b $JAR -c $JAR -H 'Content-Type: application/json' -H "X-CSRF-Token: $CSRF" -d "{\"current_password\":\"$SEED\",\"new_password\":\"$NEW\"}" $B/auth/change-password | sed -E 's/.*"csrf_token":"([^"]+)".*/\1/')
ACCESS=$(grep tbs_access $JAR | awk '{print $NF}'); rm -f $JAR
# Signed in as a Super Admin so every MIS endpoint is reached. Left out: endpoints that would end this very session,
# and the WhatsApp webhook (it answers 503 by design until its secret is set, and has its own signature tests).
../.venv-tools/bin/st run http://127.0.0.1:8001/api/openapi.json \
  -H "Cookie: tbs_access=$ACCESS; tbs_csrf=$CSRF" -H "X-CSRF-Token: $CSRF" \
  --checks not_a_server_error --max-examples ${FUZZ_EXAMPLES:-25} --workers 4 --continue-on-failure \
  --exclude-path-regex 'auth/(logout|change-password|refresh)|reset-password|webhooks/' "$@"
