"""End-to-end check of the deployed staging system over HTTPS, using the test accounts in staging-access.local.md.
Coordinator (web) -> vouchers -> lab phone (signed requests, upload queue) -> results -> MIS, plus scope and security checks.

Run:  backend/.venv/bin/python deploy/e2e_staging.py
"""
import base64
import hashlib
import re
import secrets
import sys
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ACCESS = Path(__file__).parent / "staging-access.local.md"
TEXT = ACCESS.read_text()
BASE = re.search(r"API: (\S+)", TEXT).group(1)
PW = dict(re.findall(r"- `([\w.]+)` = `([^`]+)`", TEXT))
PREFIX_PATH = urlsplit(BASE).path
results = []
FRESH = httpx.Limits(keepalive_expiry=1)       # an idle connection is not used again: the web servers in front may be closing it just then


def check(name, ok, detail=""):
    results.append((name, bool(ok), detail))
    print(("PASS  " if ok else "FAIL  ") + name + (f"  [{detail}]" if detail and not ok else ""))


def polite(r):
    """Waits out the sign-in rate limit instead of failing on it."""
    return int(r.headers.get("retry-after", "0")) + 1 if r.status_code == 429 else 0


class Web:
    def __init__(self, username):
        self.c = httpx.Client(base_url=BASE, timeout=40, limits=FRESH)
        r = self.call("POST", "/auth/login", json={"username": username, "password": PW[username]})
        assert r.status_code == 200, (username, r.text)

    def call(self, method, path, **kw):
        while True:
            r = self.c.request(method, path, headers={"X-CSRF-Token": self.c.cookies.get("tbs_csrf", "")}, **kw)
            if not polite(r): return r
            time.sleep(polite(r))


class Phone:
    """What the TB Shield app does: bearer token + Ed25519 signature over method, full path, time, nonce and body."""
    def __init__(self, username, register=True):
        self.c = httpx.Client(base_url=BASE, timeout=40, limits=FRESH)
        while True:
            r = self.c.post("/auth/login", json={"username": username, "password": PW[username], "app": "Lab app"})
            if not polite(r): break
            time.sleep(polite(r))
        assert r.status_code == 200, (username, r.text)
        self.token, self.refresh = r.json()["access_token"], r.json()["refresh_token"]
        self.key, self.device_id = Ed25519PrivateKey.generate(), str(uuid.uuid4())
        if register:
            pub = base64.b64encode(self.key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()
            r = self.c.post("/devices/register", json={"device_id": self.device_id, "public_key": pub, "platform": "e2e-test", "model": "Python phone", "app_version": "1.0.0"}, headers={"Authorization": "Bearer " + self.token})
            assert r.status_code == 201, r.text

    def call(self, method, path, signed=True, **kw):
        req = self.c.build_request(method, path, **kw)
        req.headers["Authorization"] = "Bearer " + self.token
        if signed:
            ts, nonce = str(int(time.time())), secrets.token_urlsafe(16)
            text = f"{method}\n{req.url.raw_path.decode()}\n{ts}\n{nonce}\n{hashlib.sha256(req.read()).hexdigest()}".encode()
            req.headers.update({"X-Device-Id": self.device_id, "X-Timestamp": ts, "X-Nonce": nonce, "X-Signature": base64.b64encode(self.key.sign(text)).decode()})
        return self.c.send(req)


def main():
    stamp = str(int(time.time()))[-6:]
    name = "Etoe " + "".join(chr(97 + int(d)) for d in stamp).capitalize()       # letters only, unique per run
    r = httpx.get(BASE + "/health", timeout=30)
    check("service answers over HTTPS", r.status_code == 200 and BASE.startswith("https://"))
    check("no data without sign-in", httpx.get(BASE + "/beneficiaries", timeout=30).status_code == 401)
    check("API description page is off outside local", httpx.get(BASE.replace("/api/v1", "/api/docs"), timeout=30).status_code == 404)

    coord = Web("qa.coord")
    me = coord.call("GET", "/auth/me").json()
    check("coordinator signed in, scoped to Tamil Nadu", me["scope_state"]["state_id"] == "TN", str(me))
    cookie = next(c for c in coord.c.cookies.jar if c.name == "tbs_access")
    check("session cookie is limited to the app's own path and marked Secure", cookie.path == PREFIX_PATH.replace("/api/v1", "/") and cookie.secure, f"{cookie.path} secure={cookie.secure}")

    b = coord.call("POST", "/beneficiaries", json={"facility_id": "F01", "name": name, "age": 41, "gender": "F", "mobile": "98" + stamp + "11", "ben_type": "HHC", "consent_given": True})
    check("coordinator registers a beneficiary", b.status_code == 201, b.text)
    ben = b.json()["beneficiary_id"]
    check("same name and mobile again is refused", coord.call("POST", "/beneficiaries", json={"facility_id": "F01", "name": name, "age": 41, "gender": "F", "mobile": "98" + stamp + "11", "ben_type": "HHC", "consent_given": True}).status_code == 409)
    DOCTOR = next(d["name"] for d in coord.call("GET", "/doctors?facility=F01").json() if d["is_active"])     # 9 Dec: a voucher needs an active doctor of its facility
    none = coord.call("POST", f"/beneficiaries/{ben}/vouchers", json={"items": [{"test_id": "CXR", "lab_id": "L01"}]})
    check("a voucher without a doctor is refused", none.status_code == 422 and none.json()["code"] == "advised_by_required", none.text[:200])
    wrong = coord.call("POST", f"/beneficiaries/{ben}/vouchers", json={"advised_by": "Dr. Not At This Facility", "items": [{"test_id": "CXR", "lab_id": "L01"}]})
    check("a doctor who is not of the facility is refused", wrong.status_code == 409 and wrong.json()["code"] == "doctor_not_at_facility", wrong.text[:200])
    v = coord.call("POST", f"/beneficiaries/{ben}/vouchers", json={"advised_by": DOCTOR, "items": [{"test_id": "CXR", "lab_id": "L01"}, {"test_id": "IGRA", "lab_id": "L02"}]})
    check("two vouchers issued, one per test, each for its own lab", v.status_code == 201 and v.json()["messages_queued"] == 2, v.text)
    cxr, igra = v.json()["vouchers"]
    qr = coord.call("GET", f"/vouchers/{cxr['voucher_id']}/qr")
    check("QR image is served", qr.status_code == 200 and b"<svg" in qr.content)
    check("Delhi user cannot see a Tamil Nadu beneficiary", Web("qa.delhi").call("GET", f"/beneficiaries/{ben}").status_code == 404)

    # ---- the lab phone
    unregistered = Phone("qa.lab1", register=False)
    check("signed-in phone that is not registered is refused", unregistered.call("GET", "/lab/pending").status_code == 401)
    p = Phone("qa.lab1")
    check("a valid token without a signature is refused", p.call("GET", "/lab/pending", signed=False).status_code == 401)
    check("lab token cannot open MIS data", p.call("GET", "/beneficiaries", signed=False).status_code == 403)
    s = p.call("GET", "/lab/sync")
    check("phone downloads its lab's data", s.status_code == 200 and s.json()["lab"]["lab_id"] == "L01", s.text[:200])
    mine = {x["voucher_id"]: x for x in s.json()["vouchers"]}
    check("the X-ray voucher is on the phone, the IGRA voucher (another lab) is not", cxr["voucher_id"] in mine and igra["voucher_id"] not in mine)
    check("phone gets a masked mobile number only", "98" + stamp + "11" not in s.text and mine[cxr["voucher_id"]]["mobile_masked"].endswith(stamp[-2:] + "11"))
    other = p.call("POST", "/lab/vouchers/verify", json={"code": igra["qr_payload"]})
    check("scanning another lab's voucher names that lab and shows no personal data", other.status_code == 409 and other.json()["code"] == "other_lab" and name not in other.text)
    normal = next(o["option_id"] for t in s.json()["tests"] for o in t["results"] if o["label"] == "Normal")
    u1, u2 = str(uuid.uuid4()), str(uuid.uuid4())
    batch = {"actions": [{"client_uuid": u1, "action": "test_done", "ref_id": cxr["voucher_id"], "payload": {}},
                         {"client_uuid": u2, "action": "submit_result", "ref_id": cxr["voucher_id"], "payload": {"option_id": normal, "result_uuid": u1, "remarks": "E2E check"}}]}
    up = p.call("POST", "/lab/sync", json=batch)
    check("work done offline uploads: test done + report", up.status_code == 200 and up.json()["applied"] == 2, up.text[:300])
    again = p.call("POST", "/lab/sync", json=batch)
    check("the same upload sent twice is applied once", again.status_code == 200 and again.json()["duplicates"] == 2 and again.json()["applied"] == 0)
    rid = up.json()["results"][1]["voucher"]["result"]["result_id"]
    jpg = b"\xff\xd8\xff\xe0" + b"e2e" * 800 + b"\xff\xd9"
    att = p.call("POST", f"/lab/results/{rid}/attachments", data={"kind": "X-ray image", "client_uuid": str(uuid.uuid4())}, files={"file": ("xray.jpg", jpg, "image/jpeg")})
    check("X-ray image uploads", att.status_code == 201, att.text[:200])
    bad = p.call("POST", f"/lab/results/{rid}/attachments", data={"kind": "X-ray image"}, files={"file": ("x.jpg", b"MZ not an image", "image/jpeg")})
    check("a file that is not an image is refused", bad.status_code == 422)
    fix = p.call("POST", f"/lab/results/{rid}/correct", json={"option_id": next(o["option_id"] for t in s.json()["tests"] for o in t["results"] if o["label"].startswith("Abnormal – other")), "reason": "E2E correction"})
    check("lab corrects the result with a reason", fix.status_code == 200 and fix.json()["result"]["status"] == "Edited", fix.text[:200])
    check("another lab cannot correct it", Phone("qa.lab2").call("POST", f"/lab/results/{rid}/correct", json={"option_id": normal, "reason": "not mine"}).status_code == 404)
    inc = p.call("GET", "/lab/sync", params={"since": s.json()["cursor"]})
    check("next download brings only what changed", inc.status_code == 200 and not inc.json()["full"] and cxr["voucher_id"] in [x["voucher_id"] for x in inc.json()["vouchers"]])

    # ---- back in the MIS
    res = coord.call("GET", f"/results/{rid}").json()
    check("MIS shows the result as Edited with the earlier value kept", res["status"] == "Edited" and res["corrections"][0]["from"] == "Normal" and res["attachments"][0]["kind"] == "X-ray image", str(res)[:300])
    img = coord.call("GET", f"/attachments/{res['attachments'][0]['attachment_id']}")
    check("MIS opens the uploaded X-ray image", img.status_code == 200 and img.content == jpg)
    pdf = coord.call("GET", f"/results/{rid}/report.pdf")
    check("report PDF is produced", pdf.status_code == 200 and pdf.content.startswith(b"%PDF"))
    msgs = coord.call("GET", f"/messages?beneficiary={ben}").json()["items"]
    kinds = sorted(m["template_id"] for m in msgs)
    check("messages queued: 2 vouchers, report, coordinator alert, corrected report", kinds.count("voucher_issued") == 2 and "result_shared" in kinds and "result_corrected" in kinds, str(kinds))
    web = httpx.get(BASE.replace("/api/v1", "/login.html"), timeout=30)
    check("web sign-in page loads with no outside scripts or styles", web.status_code == 200 and not re.findall(r'(?:src|href)="https?://', web.text))
    data = coord.call("GET", "/web/data?parts=beneficiaries,vouchers").json()
    check("page data is scoped to the coordinator's state", ben in [x["id"] for x in data["beneficiaries"]] and all(d["state"] == "TN" for d in data["districts"]) and all(f["district"] in {d["id"] for d in data["districts"]} for f in data["facilities"]) and all(x["facility"] in {f["id"] for f in data["facilities"]} for x in data["beneficiaries"]))
    # ---- 30 Nov 2026: home visits, existing reports, clinics. Home visits are off for every lab on staging until the labs are ready,
    # so this switches one on for a moment, only if it was off, and always puts it back.
    from datetime import date, timedelta
    admin, home_addr = Web("qa.admin"), "14 Check Street, Anna Nagar, Chennai 600040"
    igra = next(t for t in admin.call("GET", "/labs/L02/tests").json() if t["test_id"] == "IGRA")
    hb = coord.call("POST", "/beneficiaries", json={"facility_id": "F01", "name": "Home " + name, "age": 37, "gender": "M", "mobile": "97" + stamp + "22", "ben_type": "HR", "consent_given": True, "test_location": "Home", "address": home_addr})
    check("registration keeps the home visit choice and address", hb.status_code == 201 and hb.json()["test_location"] == "Home" and hb.json()["address"] == home_addr, hb.text[:200])
    hben = hb.json()["beneficiary_id"]
    no_addr = coord.call("POST", "/beneficiaries", json={"facility_id": "F01", "name": "No Address", "age": 37, "gender": "M", "mobile": "97" + stamp + "33", "ben_type": "HR", "consent_given": True, "test_location": "Home"})
    check("a home visit without an address is refused", no_addr.status_code == 422)
    item = {"advised_by": DOCTOR, "items": [{"test_id": "IGRA", "lab_id": "L02", "visit_mode": "Home", "visit_on": (date.today() + timedelta(days=2)).isoformat()}]}
    # 9 Dec 2026: the lab's own switch for the test decides home visits; the list of names in Settings is no longer used.
    try:
        if not igra["home_visit"]:
            off = coord.call("POST", f"/beneficiaries/{hben}/vouchers", json=item)
            check("a lab that does not do home visits is refused", off.status_code == 409 and off.json()["code"] == "home_visit_not_offered", off.text[:200])
            admin.call("PUT", "/labs/L02/tests/IGRA", json={"home_visit": True})
        hv = coord.call("POST", f"/beneficiaries/{hben}/vouchers", json=item)
        check("home-visit voucher is issued", hv.status_code == 201 and hv.json()["vouchers"][0]["visit_address"] == home_addr, hv.text[:200])
        hid = hv.json()["vouchers"][0]["voucher_id"]
        p2 = Phone("qa.lab2")
        seen = next((x for x in p2.call("GET", "/lab/sync").json()["vouchers"] if x["voucher_id"] == hid), {})
        check("its lab gets the address and number", seen.get("visit_address") == home_addr and seen.get("contact_mobile") == "97" + stamp + "22", str(seen)[:200])
        check("another lab gets nothing about it", home_addr not in p.call("GET", "/lab/sync").text)
        sw = coord.call("POST", f"/vouchers/{hid}/change-visit", json={"visit_mode": "Lab"})
        check("switched to a lab visit, the address is removed", sw.status_code == 200 and sw.json()["visit_address"] is None, sw.text[:200])
        coord.call("POST", f"/vouchers/{hid}/change-visit", json={"visit_mode": "Home", "visit_address": home_addr})
        done = p2.call("POST", f"/lab/vouchers/{hid}/test-done", json={})
        check("once the sample is collected, the lab no longer gets the address", done.status_code == 200 and done.json()["visit_address"] is None and done.json()["contact_mobile"] is None and done.json()["visit_mode"] == "Home", done.text[:200])
    finally:
        if not igra["home_visit"]: admin.call("PUT", "/labs/L02/tests/IGRA", json={"home_visit": False})
    check("the lab's home visit setting is as it was", next(t for t in admin.call("GET", "/labs/L02/tests").json() if t["test_id"] == "IGRA")["home_visit"] == igra["home_visit"])
    hm = coord.call("GET", f"/messages?beneficiary={hben}").json()["items"]
    check("home visit messages are right and never show the address", {"voucher_issued_home", "voucher_visit_changed"} <= {x["template_id"] for x in hm} and not any(home_addr in x["body"] or "{{" in x["body"] for x in hm), str([x["template_id"] for x in hm]))

    report, uid = b"%PDF-1.4\n" + b"e2e " * 100_000 + b"\n%%EOF\n", str(uuid.uuid4())       # 400 KB: more than the normal request limit
    send = lambda data: coord.call("POST", f"/beneficiaries/{hben}/documents", data={"title": "Earlier report", "client_uuid": uid}, files={"file": ("r.pdf", data, "application/pdf")})  # noqa: E731
    d1, d2 = send(report), send(report)
    check("an existing report uploads, and the same upload is stored once", d1.status_code == 201 and d2.json().get("document_id") == d1.json()["document_id"], d1.text[:200])
    doc = d1.json()["document_id"]
    check("the report opens exactly as uploaded", coord.call("GET", f"/documents/{doc}").content == report)
    uid = str(uuid.uuid4())
    check("a file that is not a report is refused", send(b"MZ" + b"0" * 500).status_code == 422)
    check("a user of another state cannot open it", Web("qa.delhi").call("GET", f"/documents/{doc}").status_code == 404)
    check("the report can be removed", coord.call("DELETE", f"/documents/{doc}").status_code == 204 and coord.call("GET", f"/beneficiaries/{hben}/documents").json() == [])
    wd = coord.call("GET", "/web/data").json()
    check("clinic and home visit details reach the pages", all("clientCode" in f for f in wd["facilities"]) and "labHome" in wd and "facility" in wd["me"])

    out = coord.call("POST", "/auth/logout")
    check("sign-out ends the session", out.status_code == 204 and coord.call("GET", "/auth/me").status_code == 401)

    # Pages: none is sent without a session; each role gets only its own (see backend/app/routers/pages.py).
    site = BASE[: -len("/api/v1")]
    names = ["dashboard", "beneficiaries", "beneficiary", "register", "vouchers", "results", "tpt", "teleconsult", "calls", "tasks", "import", "whatsapp", "masters", "users", "templates", "settings", "activity"]
    admin_only = {"masters", "users", "templates", "settings", "activity"}
    with httpx.Client(timeout=40, limits=FRESH) as stranger:
        got = {n: stranger.get(f"{site}/{n}.html") for n in names}
        check("no page is sent without a session", all(r.status_code == 401 and "Checking your session" in r.text and "page-code" not in r.text for r in got.values()),
              str({n: r.status_code for n, r in got.items() if r.status_code != 401}))
        check("the sign-in page is open, and odd page addresses are refused", stranger.get(f"{site}/login.html").status_code == 200
              and all(stranger.get(f"{site}/{odd}").status_code in (403, 404) for odd in ("Dashboard.HTML", "dashboard.htm", "x/dashboard.html", "dashboard.html/x")))
    page = lambda who, n: who.c.get(f"{site}/{n}.html")  # noqa: E731
    boss, user = Web("qa.admin"), Web("qa.coord")
    check("a Super Admin gets every page", all(page(boss, n).status_code == 200 and "page-code" in page(boss, n).text for n in names))
    seen = {n: page(user, n) for n in names}
    check("a Program User gets the work pages but not the admin pages", all((r.status_code == 403 and "page-code" not in r.text) if n in admin_only else (r.status_code == 200 and "page-code" in r.text) for n, r in seen.items()),
          str({n: r.status_code for n, r in seen.items()}))
    user.call("POST", "/auth/logout"); boss.call("POST", "/auth/logout")
    check("after sign-out the same browser gets no page", page(user, "dashboard").status_code == 401)

    failed = [n for n, ok, _ in results if not ok]
    print(f"\n{len(results) - len(failed)} of {len(results)} checks passed" + (f"; FAILED: {failed}" if failed else ""))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
