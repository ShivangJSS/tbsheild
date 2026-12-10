"""7. Cross-lab and cross-role isolation. 8. Error quality."""
import re
import sys

import httpx

from common import BASE, Phone, Web, act, show
from t03_sync_upload import up, vouchers
from t06_attachments import rid_of  # noqa: F401

coord, p1, p2 = Web.get("coord"), Phone.get("lab1"), Phone.get("lab2")
a, t = vouchers("attach"), vouchers("text")
rid2 = rid_of(p2, a["IGRA"])
BAD = re.compile(r"Traceback|sqlalchemy|pymysql|mysql|SELECT |INSERT |File \"|/home/|/usr/|/var/|\.py\b|line \d+|Exception|errno", re.I)
flagged = []


def note(label, r):
    if r.status_code >= 500 or BAD.search(r.text[:5000]) and "application/pdf" not in r.headers.get("content-type", ""):
        flagged.append((label, r.status_code, r.text[:200]))


ONLY_ERRORS = "errors" in sys.argv


def isolation():
    print("== lab token on every non-/lab GET (unsigned, then signed). Expect 403 except the small reference lists")
    GETS = ["/auth/me", "/states", "/districts", "/tests", "/regimens", "/risk-conditions", "/facilities", "/doctors", "/labs", "/labs/available?test=CXR&facility=F01", "/labs/L02/tests", "/labs/L01/tests",
            "/beneficiaries", f"/beneficiaries/{t['ben']}", f"/beneficiaries/{t['ben']}/timeline", "/vouchers", f"/vouchers/{t['CXR']}", f"/vouchers/{t['CXR']}/qr", f"/vouchers/{a['IGRA']}", "/results", f"/results/{rid2}",
            f"/results/{rid2}/report.pdf", "/attachments/1", "/tpt", "/tpt/1", "/tpt/1/doses", "/consults", "/consults/1", "/prescriptions/1/pdf", "/calls", "/tasks", "/templates", "/messages", "/users", "/activity", "/settings",
            "/devices", "/imports/template", "/imports/1/errors", "/dashboard/summary", "/dashboard/export", "/alerts", "/web/data?parts=beneficiaries,vouchers", "/health"]
    rows = []
    for g in GETS:
        r1, r2 = p1.call("GET", g, signed=False), p1.call("GET", g)
        note("lab GET " + g, r1); note("lab GET signed " + g, r2)
        rows.append((g, r1.status_code, r2.status_code, len(r1.content)))
    print("   allowed (200):", [(g, n) for g, s1, s2, n in rows if s1 == 200 or s2 == 200])
    print("   other codes  :", sorted({(s1, s2) for g, s1, s2, n in rows if s1 != 200}), "count", sum(1 for g, s1, s2, n in rows if s1 != 200))
    me = p1.call("GET", "/auth/me", signed=False).json()
    print("   /auth/me for the lab user:", {k: me[k] for k in ("username", "role", "lab")})
    for g in ("/states", "/districts", "/tests", "/regimens", "/risk-conditions"):
        print("   ", g, "->", p1.call("GET", g, signed=False).text[:150])

    print("== lab token on non-/lab writes")
    for method, path, body in (("POST", "/beneficiaries", {"facility_id": "F01", "name": "Qacomm Shouldnotexist", "age": 30, "gender": "M", "mobile": "7000000001", "ben_type": "HHC", "consent_given": True}),
                               ("POST", f"/beneficiaries/{t['ben']}/vouchers", {"items": [{"test_id": "CXR", "lab_id": "L01"}]}), ("POST", f"/vouchers/{a['TST']}/cancel", {"reason": "lab tries"}),
                               ("POST", f"/vouchers/{a['TST']}/change-lab", {"lab_id": "L10"}), ("PUT", "/labs/L02/tests/IGRA", {"doing_now": False}), ("PUT", "/settings", {}), ("POST", "/jobs/run", {}),
                               ("DELETE", f"/devices/{p2.device_id}", None), ("POST", "/users", {}), ("POST", "/web/exported", {}), ("POST", f"/results/{rid2}/remind-lab", {}), ("PATCH", "/tasks/1", {})):
        r = p1.call(method, path, json=body) if body is not None else p1.call(method, path)
        note(f"lab {method} {path}", r)
        print(f"   {method:<6} {path:<42} -> {r.status_code} {r.json().get('code') if r.headers.get('content-type', '').startswith('application') else r.text[:60]}")
    show("lab token placed in the web cookie instead of the header", httpx.get(BASE + "/beneficiaries", cookies={"tbs_access": p1.token}, timeout=30))
    show("web cookie session calls /lab/sync", coord.call("GET", "/lab/sync"))
    show("web cookie session POST /lab/sync", coord.call("POST", "/lab/sync", json={"actions": []}))

    print("== qa.lab1 against lab L02's things")
    s1 = p1.call("GET", "/lab/sync").json()
    ids1 = {v["voucher_id"] for v in s1["vouchers"]} | {v["voucher_id"] for v in p1.call("GET", "/lab/history").json()} | {v["voucher_id"] for v in p1.call("GET", "/lab/pending").json()} | {v["voucher_id"] for v in p1.call("GET", "/lab/sync?since=2000-01-01T00:00:00").json()["vouchers"]}
    ids2 = {v["voucher_id"] for v in p2.call("GET", "/lab/sync?since=2000-01-01T00:00:00").json()["vouchers"]}
    print("   vouchers visible to lab1:", len(ids1), "to lab2:", len(ids2), "overlap:", sorted(ids1 & ids2))
    print("   tests listed for lab1:", [x["test_id"] for x in s1["tests"]], "lab_tests:", [x["test_id"] for x in s1["lab_tests"]])
    ben_name = coord.call("GET", f"/beneficiaries/{a['ben']}").json()["name"]
    for label, r in (("verify L02 voucher by number", p1.call("POST", "/lab/vouchers/verify", json={"code": a["TST"]})), ("verify L02 voucher by QR", p1.call("POST", "/lab/vouchers/verify", json={"code": a["qr"]["TST"]})),
                     ("verify L02 USED voucher", p1.call("POST", "/lab/vouchers/verify", json={"code": a["IGRA"]})),
                     ("test-done on L02 voucher", p1.call("POST", f"/lab/vouchers/{a['TST']}/test-done", json={})), ("result on L02 pending voucher", p1.call("POST", f"/lab/vouchers/{a['TST']}/result", json={"option_id": 7, "reading_mm": 12})),
                     ("correct L02 result", p1.call("POST", f"/lab/results/{rid2}/correct", json={"option_id": 4, "reason": "not mine"})), ("switch L02's IGRA off", p1.call("PUT", "/lab/tests/IGRA", json={"doing_now": False})),
                     ("switch unknown test", p1.call("PUT", "/lab/tests/NOPE", json={"doing_now": False}))):
        note(label, r)
        print(f"   {label:<34} -> {r.status_code} {r.json().get('code')} personal-data-leak={ben_name in r.text} :: {r.json().get('detail', '')[:110]}")
    up("sync: correct/submit on L02 pending voucher", p1, [act("submit_result", a["TST"], {"option_id": 7, "reading_mm": 12}), act("correct_result", a["IGRA"], {"option_id": 4, "reason": "x"})])
    print("   L02 state unchanged:", [(v["voucher_id"], v["status"], (v["result"] or {}).get("option_id")) for v in p2.call("GET", "/lab/history").json() if v["voucher_id"] in (a["TST"], a["IGRA"])], "IGRA still on:", [x for x in p2.call("GET", "/lab/sync?since=2099-01-01T00:00:00").json()["lab_tests"] if x["test_id"] == "IGRA"])
    for code in ("1", "0001", "9999", "TBS:", "TBS:%", "tbs:" + a["qr"]["TST"][4:], "vch-26-0001", " VCH-26-0001 ", "VCH-26-0001'--", "x" * 80, "x" * 81, "%", "_", ""):
        r = p1.call("POST", "/lab/vouchers/verify", json={"code": code}); note("verify " + code, r)
        print(f"   verify {code[:24]!r:<28} -> {r.status_code} {r.json().get('code')} {r.json().get('detail', '')[:80]}")


if not ONLY_ERRORS:
    isolation()

print("== error quality")
anon = httpx.Client(base_url=BASE, timeout=30)
checks = {
    "unknown API path": anon.get("/nope/nope"),
    "wrong method on /lab/sync (DELETE)": p1.call("DELETE", "/lab/sync"),
    "wrong method on /auth/login (GET)": anon.get("/auth/login"),
    "login with empty body": anon.post("/auth/login", content=b"", headers={"Content-Type": "application/json"}),
    "live result: body not JSON": p1.call("POST", f"/lab/vouchers/{a['TST']}/result", content=b"<xml/>", headers={"Content-Type": "application/xml"}),
    "live result: option_id huge": p2.call("POST", f"/lab/vouchers/{a['TST']}/result", json={"option_id": 10 ** 30, "reading_mm": 5}),
    "live result: option_id 2**63": p2.call("POST", f"/lab/vouchers/{a['TST']}/result", json={"option_id": 2 ** 63, "reading_mm": 5}),
    "live result: reading_mm 5.55 (2 decimals)": p2.call("POST", f"/lab/vouchers/{a['TST']}/result", json={"option_id": 7, "reading_mm": 5.55}),
    "live result: remarks number": p2.call("POST", f"/lab/vouchers/{a['TST']}/result", json={"option_id": 7, "reading_mm": 5, "remarks": 5}),
    "live result: date 0000-00-00": p2.call("POST", f"/lab/vouchers/{a['TST']}/result", json={"option_id": 7, "reading_mm": 5, "reported_on": "0000-00-00"}),
    "live correct: result id 2**63": p2.call("POST", f"/lab/results/{2 ** 63}/correct", json={"option_id": 4, "reason": "x"}),
    "live correct: result id 2**31": p2.call("POST", f"/lab/results/{2 ** 31}/correct", json={"option_id": 4, "reason": "x"}),
    "live correct: option 2**40": p2.call("POST", f"/lab/results/{rid2}/correct", json={"option_id": 2 ** 40, "reason": "x"}),
    "voucher id 500 chars in path": p1.call("POST", f"/lab/vouchers/{'V' * 500}/test-done", json={}),
    "voucher id with emoji in path": p1.call("POST", "/lab/vouchers/%F0%9F%98%80/test-done", json={}),
    "voucher id with %00 in path": p1.call("POST", "/lab/vouchers/VCH%00/test-done", json={}),
    "test id with emoji": p1.call("PUT", "/lab/tests/%F0%9F%98%80", json={"doing_now": True}),
    "set test doing_now = 'maybe'": p1.call("PUT", "/lab/tests/CXR", json={"doing_now": "maybe"}),
    "sync body 300 KB (allowed up to 2 MB)": p1.call("POST", "/lab/sync", json={"actions": [act("test_done", "VCH-99-9999", {"pad": "x" * 300000})]}),
    "sync body over 2 MB": p1.call("POST", "/lab/sync", json={"actions": [act("test_done", "VCH-99-9999", {"pad": "x" * 2200000})]}),
    "verify body over 256 KB": p1.call("POST", "/lab/vouchers/verify", json={"code": "x", "pad": "x" * 300000}),
    "refresh: token 1 MB": anon.post("/auth/refresh", json={"refresh_token": "x" * 1000000}),
    "X-Timestamp 5000 digits": p1.raw("GET", "/lab/pending", ts="9" * 5000),
    "X-Timestamp 4301 digits": p1.raw("GET", "/lab/pending", ts="1" * 4301),
    "X-Timestamp 4300 digits": p1.raw("GET", "/lab/pending", ts="1" * 4300),
    "Authorization 7000 chars": anon.get("/lab/pending", headers={"Authorization": "Bearer " + "a" * 7000}),
    "webhook without signature": anon.post("/webhooks/whatsapp", json={"type": "status"}),
}
for label, r in checks.items():
    note(label, r)
    body = r.text[:170].replace("\n", " ")
    print(f"   {label:<42} -> {r.status_code} [{r.headers.get('content-type', '')[:28]}] {body}")
print("\nFLAGGED (5xx or internals in the body):")
for f in flagged: print("  ", f)
