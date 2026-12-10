#!/bin/zsh
# Local only: the MIS with sample data in its own database (tbshield_review), for trying out changes before they go to staging.
# The normal local database (tbshield) is not touched. Open http://127.0.0.1:8010/
# Usage: backend/scripts/review_site.sh [fresh]      "fresh" starts again with new sample data
# Sign-in details: deploy/local-review-access.local.md (not in Git)
set -e
cd "$(dirname "$0")/.."
scripts/localdb.sh start >/dev/null
URL=$(grep '^DATABASE_URL=' .env | cut -d= -f2- | sed 's#/tbshield?#/tbshield_review?#')
NOTES=../deploy/local-review-access.local.md
export UPLOADS_DIR="$PWD/../.localdb/review-uploads"
NEW=$(scripts/localdb.sh shell -N -e "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='tbshield_review' AND table_name='app_user'")
scripts/localdb.sh shell -e "CREATE DATABASE IF NOT EXISTS tbshield_review; GRANT ALL PRIVILEGES ON tbshield_review.* TO 'tbshield'@'localhost'"
if [ "$1" = "fresh" ] || [ "$NEW" = "0" ]; then
  .venv/bin/python scripts/reset_db.py "$URL" >/dev/null
  ALEMBIC_DATABASE_URL="$URL" .venv/bin/alembic upgrade head >/dev/null 2>&1
  export REVIEW_PASSWORD="Review-$(openssl rand -hex 4)-$((RANDOM % 90 + 10))"
  SEED_PASSWORD="$REVIEW_PASSWORD" .venv/bin/python -m app.seed.load "$URL" >/dev/null
  .venv/bin/python scripts/review_setup.py "$URL"
  umask 077
  cat > $NOTES <<TXT
# Local review site (this Mac only)

Address: http://127.0.0.1:8010/ · Password for all these users: \`$REVIEW_PASSWORD\`

- \`sadhana\`: Super Admin (Master Tables, Users)
- \`hashita\`: Program User, Tamil Nadu, with a clinic (the form is filled in)
- \`jothi\`: Program User, without a clinic (the form shows "Choose…")
- \`ramesh.lab\`, \`divya.lab\`: Lab Users (lab app)

Home visits are on for: L01 chest X-ray, L02 IGRA and TST, L10 IGRA.
TXT
else
  ALEMBIC_DATABASE_URL="$URL" .venv/bin/alembic upgrade head >/dev/null 2>&1
fi
DATABASE_URL="$URL" exec .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8010 --log-level warning
