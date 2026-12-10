"""Changes from the MIS testing feedback of 25 Nov 2026."""
from datetime import date
from types import SimpleNamespace

from PIL import Image

from app.services import pdfs

FORGOT_TEXT = "a Super Admin has been asked to reset the password"


def test_sign_out_works_after_the_access_token_has_run_out(web):
    c = web("annie")
    for ck in list(c.cookies.jar):            # the 15-minute access cookie is gone; the refresh cookie is still there
        if ck.name == "tbs_access":
            c.cookies.jar.clear(ck.domain, ck.path, ck.name)
    assert c.post("/auth/logout").status_code == 204
    assert c.post("/auth/refresh", json={}).status_code == 401          # Forward to the dashboard cannot sign in again


def test_web_sign_in_cookies_end_with_the_browser(api):
    from tests.conftest import SEED_PW
    r = api().post("/auth/login", json={"username": "prabhu", "password": SEED_PW})
    cookies = [h for k, h in r.headers.multi_items() if k == "set-cookie" and h.startswith("tbs_")]
    assert len(cookies) == 3 and not any("max-age" in h.lower() or "expires" in h.lower() for h in cookies)


def test_forgot_password_becomes_one_task_for_a_super_admin(api, web):
    anon = api()
    unknown = anon.post("/auth/forgot-password", json={"username": "nobody.here", "mobile": "9840000999"})
    wrong_mobile = anon.post("/auth/forgot-password", json={"username": "hashita", "mobile": "9840000999"})
    assert unknown.status_code == wrong_mobile.status_code == 202
    assert unknown.json() == wrong_mobile.json() and FORGOT_TEXT in unknown.json()["detail"]   # nothing tells which usernames exist
    admin = web("sadhana")
    reset_tasks = lambda: [t for t in admin.get("/tasks?mine=false&size=200").json()["items"] if t["kind"] == "Password reset"]  # noqa: E731
    assert reset_tasks() == []

    for _ in range(2):                                                    # asking twice still makes one task
        assert anon.post("/auth/forgot-password", json={"username": "Hashita ", "mobile": "98400 00105"}).status_code == 202
    tasks = [t for t in reset_tasks() if t["status"] == "Open"]
    assert len(tasks) == 1 and "hashita" in tasks[0]["title"]

    hashita = next(u for u in admin.get("/users").json() if u["username"] == "hashita")
    assert admin.post(f"/users/{hashita['user_id']}/reset-password").status_code == 200
    assert [t["status"] for t in reset_tasks()] == ["Done"]                # the reset closes the request


def test_doses_cannot_be_recorded_after_an_outcome(web):
    a = web("sadhana")
    course = next(c for c in a.get("/tpt?size=200").json()["items"] if c["status"] == "On treatment")
    due = next(d for d in a.get(f"/tpt/{course['course_id']}/doses").json() if d["due_date"] <= date.today().isoformat())
    assert a.patch(f"/tpt/{course['course_id']}", json={"status": "Stopped", "outcome": "Stopped – side effects"}).status_code == 200
    r = a.post(f"/tpt/{course['course_id']}/doses", json={"dose_no": due["dose_no"], "status": "Taken", "reported_via": "Call"})
    assert r.status_code == 409 and r.json()["code"] == "not_on_treatment"
    assert a.post(f"/tpt/{course['course_id']}/remind").status_code == 409


def test_report_pdf_shows_the_labs_image_and_skips_a_damaged_one(tmp_path):
    good, bad = tmp_path / "xray.png", tmp_path / "broken.jpg"
    Image.new("RGB", (800, 600), (40, 40, 40)).save(good)
    bad.write_bytes(b"\xff\xd8\xff\xe0" + b"0" * 2000 + b"\xff\xd9")     # looks like a JPEG, is not a picture
    kw = dict(voucher_id="VCH-26-9999", ben=SimpleNamespace(name="Test Person", beneficiary_id="BEN-9999", age=40, gender="F"),
              facility=SimpleNamespace(name="Test Clinic"), doctor="Dr. Test", test=SimpleNamespace(name="Chest X-ray"), lab=SimpleNamespace(name="Test Lab"),
              result={"label": "Normal", "test_done_on": date(2026, 11, 24), "reported_on": date(2026, 11, 25), "reading_mm": None, "remarks": None}, corrections=[])
    plain = pdfs.lab_report(**kw)
    with_image = pdfs.lab_report(**kw, images=[("X-ray image", good), ("X-ray image", bad), ("X-ray image", tmp_path / "missing.jpg")])
    assert with_image.count(b"/Subtype /Image") == plain.count(b"/Subtype /Image") + 1     # the good picture only
    assert len(with_image) > len(plain) and with_image.startswith(b"%PDF")
