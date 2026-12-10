"""TB Shield API. Run locally:  uvicorn app.main:app --reload --port 8000   (docs at /api/docs)"""
import logging
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

from . import errors
from .config import settings
from .db import engine
from .hardening import Guard
from .routers import appointments, auth, beneficiaries, consults, documents, engage, lab, masters, pages, reports, tpt, users, vouchers, web, whatsapp

LOCAL = settings.environment == "local"


@asynccontextmanager
async def lifespan(_: FastAPI):
    """With RUN_JOBS=1 the timed work runs inside this process: the daily jobs, reminders (every minute) and the WhatsApp sender."""
    scheduler = None
    if os.environ.get("RUN_JOBS") == "1":
        from apscheduler.schedulers.background import BackgroundScheduler

        from . import jobs
        from .db import SessionLocal
        from .services import sender

        def run():
            with SessionLocal() as db:
                jobs.run_all(db)
        scheduler = BackgroundScheduler(timezone="UTC")
        scheduler.add_job(run, "cron", hour=0, minute=10, id="nightly")
        scheduler.add_job(run, "cron", hour=2, minute=30, id="morning")     # again at 08:00 India time, in case the server was down at night

        def reminders():
            with SessionLocal() as db:
                jobs.make_reminders(db)
        scheduler.add_job(reminders, "interval", minutes=1, id="reminders", max_instances=1, coalesce=True)
        scheduler.add_job(sender.tick, "interval", seconds=15, args=[SessionLocal], id="sender", max_instances=1, coalesce=True,
                          next_run_time=datetime.now(timezone.utc))      # at once: if the mode has changed, everything still waiting is held
        scheduler.start()
    yield
    if scheduler: scheduler.shutdown(wait=False)


class HidePictureLinks(logging.Filter):
    """The web address of a QR picture is its key, the webhook check has its token in the address, and the webhook's address may end in a key, so none of them is written in the access log."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(re.sub(r"(/media/|/webhooks/whatsapp/|verify_token=)[^/?&\s]+", r"\1***", a) if isinstance(a, str) else a for a in record.args)
        return True


logging.getLogger("uvicorn.access").addFilter(HidePictureLinks())

webhook_log = logging.getLogger("tbshield.webhook")          # what happened to each webhook call, with no personal details
webhook_log.setLevel(logging.INFO)
if not webhook_log.handlers:
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s WHATSAPP WEBHOOK %(message)s"))
    webhook_log.addHandler(handler)

app = FastAPI(lifespan=lifespan, redirect_slashes=False, title="TB Shield API", version="0.5.0", description="REACH TPT e-voucher and adherence system. Web MIS and TB Shield lab app.",
              docs_url="/api/docs" if LOCAL else None, redoc_url=None, openapi_url="/api/openapi.json" if LOCAL else None)
errors.install(app)

# Only the web MIS origin may call the API from a browser. The lab app is not a browser and sends no Origin.
ORIGINS = ["http://localhost:8765", "http://127.0.0.1:8765"] if LOCAL else settings.web_origin_list
app.add_middleware(CORSMiddleware, allow_origins=ORIGINS, allow_credentials=True, allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"], allow_headers=["Content-Type", "X-CSRF-Token"], max_age=600)
app.add_middleware(Guard)      # added last, so it runs first: rate and size limits in, security headers out


api = APIRouter(prefix="/api/v1")
for r in (auth.router, masters.router, users.router, beneficiaries.router, documents.router, vouchers.router, lab.router, tpt.router, consults.router, engage.router, appointments.router, reports.router, web.router, whatsapp.router, pages.router):
    api.include_router(r)


@api.get("/health", tags=["Service"], summary="Service and database check")
def health():
    with engine.connect() as c:
        c.execute(text("select 1"))
    return {"status": "ok"}


app.include_router(api)

# Local only: serve the web MIS from the same address as the API, so cookies and CSRF behave as in production
# (where the web server serves the pages and passes /api to this service).
WEB = Path(__file__).resolve().parents[2] / "web"
if LOCAL and WEB.is_dir():
    from fastapi import Depends, Request
    from fastapi.staticfiles import StaticFiles

    from .db import get_db

    # Pages pass the same gate as on the server (there the web server hands them to /api/v1/pages/<name>); only their assets are served as files.
    @app.get("/{name}.html", include_in_schema=False)
    def local_page(name: str, request: Request, db=Depends(get_db)):
        return pages.gate(name, request, db)

    @app.get("/", include_in_schema=False)
    def local_start(request: Request, db=Depends(get_db)):
        return pages.gate("index", request, db)

    app.mount("/", StaticFiles(directory=WEB, html=True), name="web")
