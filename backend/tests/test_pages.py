"""The gate in front of the web MIS pages: a page file is sent only to a valid web session with the right role."""
import re
from pathlib import Path

from app.routers import pages
from conftest import SEED_PW

ROOT = Path(__file__).resolve().parents[2]
ALL = sorted(p.stem for p in (ROOT / "web").glob("*.html"))
CLOSED = [n for n in ALL if n not in pages.OPEN]
MARK = "Checking your session"


def is_the_page(r, name):
    return r.status_code == 200 and r.text == (ROOT / "web" / f"{name}.html").read_text(encoding="utf-8")


def shows_nothing(r):
    """No menu, label, script or data of the system: only the small neutral page."""
    return MARK in r.text and len(r.text) < 2500 and "assets/" not in r.text and "page-code" not in r.text


def test_every_page_file_is_behind_the_gate_and_the_admin_list_matches_the_menu():
    assert len(ALL) >= 19 and pages.OPEN == {"login", "index"} and pages.names() == set(ALL)
    assert pages.ADMIN <= set(ALL)
    menu = (ROOT / "web/assets/app.js").read_text(encoding="utf-8")
    assert {m for m in re.findall(r"href: '([a-z-]+)\.html', admin: true", menu)} == pages.ADMIN       # a new admin page must be added to the gate too
    asks = {p.stem for p in (ROOT / "web").glob("*.html") if "adminOnly()" in p.read_text(encoding="utf-8")}
    assert asks == pages.ADMIN
    for name in ("login", "index"):
        assert "page-code" not in (ROOT / "web" / f"{name}.html").read_text(encoding="utf-8")            # the open pages hold nothing of the system


def test_without_a_session_no_page_is_sent(api):
    stranger = api()
    for name in CLOSED:
        r = stranger.get(f"/pages/{name}")
        assert r.status_code == 401 and shows_nothing(r), name
        assert r.headers["cache-control"] == "no-store" and "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert is_the_page(stranger.get("/pages/login"), "login") and is_the_page(stranger.get("/pages/index"), "index")
    forged = api()
    forged.cookies.set("tbs_access", "not-a-real-token"); forged.cookies.set("tbs_csrf", "x")
    for name in CLOSED:
        r = forged.get(f"/pages/{name}")
        assert r.status_code == 401 and shows_nothing(r), name


def test_each_role_gets_only_its_own_pages(web, lab):
    admin, program = web("sadhana"), web("priya.s")
    for name in CLOSED:
        assert is_the_page(admin.get(f"/pages/{name}"), name), name
        r = program.get(f"/pages/{name}")
        if name in pages.ADMIN:
            assert r.status_code == 403 and "Super Admin access only" in r.text and "page-code" not in r.text and "assets/" not in r.text, name
        else:
            assert is_the_page(r, name), name
    phone = lab("divya.lab")                                           # a lab app sign-in is not a web session
    for name in CLOSED:
        r = phone.get(f"/pages/{name}")
        assert r.status_code == 401 and shows_nothing(r), name


def test_a_session_that_ended_or_is_not_ready_gets_no_page(api, web):
    c = web("priya.s")
    assert is_the_page(c.get("/pages/dashboard"), "dashboard")
    kept = dict(c.cookies)
    assert c.post("/auth/logout").status_code in (200, 204)
    again = api()
    for k, v in kept.items(): again.cookies.set(k, v)                  # a copied cookie from before the sign-out
    r = again.get("/pages/dashboard")
    assert r.status_code == 401 and shows_nothing(r)
    first = api()                                                      # signed in, but the first password change is still due
    assert first.post("/auth/login", json={"username": "hashita", "password": SEED_PW}).status_code == 200
    r = first.get("/pages/dashboard", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "login.html?change=1"


def test_odd_names_never_reach_a_file(web):
    c = web("sadhana")
    for name in ("Dashboard", "dashboard.html", "..", "%2e%2e%2fbackend%2f.env", "assets", "login.html", "x" * 60, "dashboard%00", "-x", "../web/dashboard"):
        r = c.get(f"/pages/{name}")
        assert r.status_code == 404 and "page-code" not in r.text, name


def test_the_web_server_rules_send_pages_through_the_gate_and_sign_in_returns_to_the_page():
    rules = (ROOT / "deploy/htaccess").read_text(encoding="utf-8")
    gate = rules.index("api/v1/pages/$1 [P,L]")
    assert gate < rules.index("RewriteRule ^api/(.*)$") and "RewriteRule \\.html?$ - [F,NC]" in rules
    assert rules.count("RewriteCond %{REQUEST_URI} !/(login|index)\\.html$") == 2
    login = (ROOT / "web/login.html").read_text(encoding="utf-8")
    m = re.search(r"const landing = (/.+?/)\.test\(asked\)", login)
    ok = re.compile(m.group(1)[1:-1])
    for good in ("beneficiary.html?id=BEN-0001", "tpt.html", "vouchers.html?status=Issued&q=a.b"):
        assert ok.fullmatch(good), good
    for bad in ("https://evil.example/x.html", "//evil.example/a.html", "/etc/passwd", "a.html#x", "javascript:alert(1)", "sub/a.html", "..%2fa.html", "a.html?x=<script>", "a.htm", ""):
        assert not ok.fullmatch(bad), bad
