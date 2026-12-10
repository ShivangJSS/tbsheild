# TB Shield

Working system behind the REACH TPT prototype: MySQL + FastAPI (Python) backend, web MIS, and the TB Shield lab app (Flutter, SQLite on the phone). Build plan: `../deliverables/plan/TB-Shield-Build-Plan.md`.

Status: Phases 1 to 4 and 5a done. The web MIS (all 17 pages) signs in with username and password and reads and saves through the API. Next: the TB Shield lab app on SQLite and the API (5b), then the accessibility audit and staging deploy (6).

## Layout

| Path | What |
|---|---|
| `backend/app/models.py` | All MySQL tables, keys and rules |
| `backend/migrations/` | Alembic migrations (how the schema is created) |
| `backend/app/routers/` | API endpoints, one file per subject |
| `backend/app/deps.py`, `security.py` | Who is calling, roles and scope, passwords and tokens |
| `backend/app/jobs.py` | Daily jobs: voucher expiry, missed doses, reminders, overdue reports (set `RUN_JOBS=1` to schedule them) |
| `backend/app/services/pdfs.py` | Lab report and e-prescription PDFs |
| `backend/app/seed/` | Sample data from the prototype and its loader |
| `backend/tests/` | Tests that try to break each database rule |
| `web/` | Web MIS pages (the approved prototype screens, now reading and saving through the API) |
| `web-build/` | Tailwind CSS build for the web pages (`./build.sh`) |
| `mobile/db/schema.sql` | SQLite schema for the lab app |
| `docs/erd/` | ERD generator and the A0 drawing (read from `models.py`) |
| `docs/lab-app-api.md` | How the lab app signs in, signs requests and syncs |
| `docs/security.md` | Security controls, what was scanned, known limits |
| `docs/seed-users.md` | Sample sign-in names |

## Local set-up

A project-local MySQL 8 runs from `.localdb/` on `127.0.0.1:3307`. It is separate from any other MySQL on this machine and is not in Git.

```bash
backend/scripts/localdb.sh start
```

```bash
backend/scripts/rebuild_local.sh
```

```bash
cd backend && .venv/bin/python -m pytest -q
```

`rebuild_local.sh` drops the local database, applies the migrations and loads the sample data. Connection details and the sample password are in `backend/.env` (not in Git; see `.env.example`).

To use another MySQL server, change `DATABASE_URL` in `backend/.env` and run `alembic upgrade head`.

## Run the API

```bash
cd backend && .venv/bin/uvicorn app.main:app --reload --port 8000
```

Web MIS: http://localhost:8000/ (sign in with a username from `docs/seed-users.md` and the password in `SEED_PASSWORD`)

Interactive API page (local only): http://localhost:8000/api/docs

## Regenerate the ERD

```bash
cd docs/erd && ../../backend/.venv/bin/python build_erd.py && rsvg-convert -f pdf -o TB-Shield-ERD-v2-A0.pdf TB-Shield-ERD-v2-A0.svg
```
