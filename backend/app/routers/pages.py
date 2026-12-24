"""The gate in front of the web MIS pages. A page file is sent only to a valid web session with the right role.
Without one, nothing of the page is sent: only a small neutral page that tries to continue the session and otherwise opens the sign-in page.
The data itself is protected separately, by every API route."""
import html
import re
from pathlib import Path

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_db
from ..deps import DISTRICT, LAB, STATE, SUPER, WEB_ROLES, _caller
from ..errors import Problem
from ..hardening import PAGE_CSP

router = APIRouter(tags=["Web MIS pages"])
WEB = Path(settings.web_dir) if settings.web_dir else Path(__file__).resolve().parents[3] / "web"
OPEN = {"login", "index"}                                             # sent to anyone: the sign-in page and the bare address
ADMIN = {"masters", "users", "templates", "settings", "activity"}     # sent to a Super Admin only
NAME = re.compile(r"[a-z][a-z0-9-]{0,40}")
HEADERS = {"Content-Security-Policy": PAGE_CSP.decode(), "Cache-Control": "no-store", "X-Robots-Tag": "noindex"}

# Sent when there is no valid session. It has no menu, label or data of the system. The access part of a session lasts 15 minutes and is
# renewed by the refresh call, which only a browser that is still signed in can make; then the same address is opened again.
WAIT = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><meta name="robots" content="noindex">
<title>TB Shield MIS</title></head>
<body data-gate="1"><p style="font-family:system-ui,sans-serif;color:#475569;margin:3rem;text-align:center">Checking your session…</p>
<noscript><p style="font-family:system-ui,sans-serif;text-align:center"><a href="login.html">Sign in</a></p></noscript>
<script>
(async () => {
  const here = location.pathname.split('/').pop() + location.search;
  const signIn = () => location.replace('login.html?next=' + encodeURIComponent(here) + (document.cookie.includes('tbs_csrf=') ? '&ended=1' : ''));
  let tried = 0;
  try { tried = Number(sessionStorage.getItem('tbs_gate') || 0); } catch (e) {}
  if (Date.now() - tried < 15000) return signIn();          // already renewed a moment ago and still refused: do not go round in circles
  const api = location.pathname.replace(/[^/]*$/, '') + 'api/v1/auth/refresh';
  const r = await fetch(api, { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' }, body: '{}' }).catch(() => null);
  if (!r || !r.ok) return signIn();
  try { sessionStorage.setItem('tbs_gate', String(Date.now())); } catch (e) {}
  location.reload();
})();
</script></body></html>"""

REFUSED = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><meta name="robots" content="noindex">
<title>Not available · TB Shield MIS</title></head>
<body style="font-family:system-ui,sans-serif;color:#1e293b;background:#f8fafc"><div style="max-width:28rem;margin:4rem auto;padding:2rem;background:#fff;border:1px solid #e2e8f0;border-radius:1rem;text-align:center">
<h1 style="font-size:1.1rem">%s</h1><p style="color:#475569;font-size:.9rem">%s</p><p><a href="%s" style="color:#0f766e;font-weight:600">%s</a></p></div></body></html>"""


def names() -> set[str]:
    """The pages that exist. Read each time: a release may add one while the service runs."""
    return {p.stem for p in WEB.glob("*.html") if NAME.fullmatch(p.stem)}


def _page(text: str, status: int = 200) -> HTMLResponse:
    return HTMLResponse(text, status_code=status, headers=HEADERS)


def gate(name: str, request: Request, db: Session) -> Response:
    if not NAME.fullmatch(name) or name not in names():
        return _page(REFUSED % ("Page not found", "This address is not a page of TB Shield MIS.", "dashboard.html", "Go to the dashboard"), 404)
    file = WEB / f"{name}.html"
    if name in OPEN:
        return _page(file.read_text(encoding="utf-8"))
    try:
        caller = _caller(request, db)
    except Problem:
        return _page(WAIT, 401)
    if caller.audience != "web" or caller.role not in (*WEB_ROLES, LAB):
        return _page(WAIT, 401)                                  # not a web MIS session: treated like no session
    if caller.must_change_password:
        return RedirectResponse("login.html?change=1", status_code=303, headers=HEADERS)
    if caller.role == LAB:
        if name != "lab":
            return _page(REFUSED % ("Lab Portal only", "Your Lab User account can access only the Lab Portal.", "lab.html", "Go to Lab Portal"), 403)
        return _page(file.read_text(encoding="utf-8"))
    if name == "lab":
        return _page(REFUSED % ("Lab User access only", "The Lab Portal is restricted to Lab Users.", "dashboard.html", "Back to the dashboard"), 403)
    if name in ("templates", "settings", "activity") and caller.role != SUPER:
        return _page(REFUSED % ("Super Admin access only", html.escape("Message templates, settings and the activity log are managed by the Super Admin."),
                                "dashboard.html", "Back to the dashboard"), 403)
    if name in ("masters", "users") and caller.role not in (SUPER, STATE, DISTRICT):
        return _page(REFUSED % ("Administration access only", html.escape("Master tables and users are managed by Super Admin, State User, or District User."),
                                "dashboard.html", "Back to the dashboard"), 403)
    return _page(file.read_text(encoding="utf-8"))


@router.get("/downloads/lab-app", summary="The TB Shield lab app file (APK). No sign-in is needed, so a lab can install it from the link", response_class=FileResponse)
def lab_app_file():
    """The newest .apk in the downloads folder, for anyone with the link (Kedar's decision, 7 Dec 2026: a lab phone has no web sign-in).
    The app holds no data or passwords and does nothing without a lab sign-in. The web server still sends nothing from that folder directly
    (see deploy/htaccess), so older builds kept there cannot be fetched."""
    files = sorted((WEB / "downloads").glob("*.apk"), key=lambda p: p.stat().st_mtime)
    if not files: raise Problem(404, "The app file has not been uploaded yet.", "not_found")
    return FileResponse(files[-1], media_type="application/vnd.android.package-archive", filename="TB-Shield.apk", headers={"Cache-Control": "private, no-store", "X-Robots-Tag": "noindex"})


@router.get("/pages/{name}", summary="One page of the web MIS, for a valid web session with the right role", response_class=HTMLResponse, include_in_schema=False)
def page(name: str, request: Request, db: Session = Depends(get_db)):
    """The web server passes every request for a page here (see deploy/htaccess), so a page file is never sent without this check."""
    return gate(name, request, db)
