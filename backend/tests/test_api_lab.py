"""The lab app's endpoints, driven by simulated phones that sign their requests."""
import uuid

from sqlalchemy import select

from app import models as m
from tests.conftest import NEW_PW, Phone
from tests.test_api_mis import new_ben

U = lambda: str(uuid.uuid4())  # noqa: E731


def session_db():
    from app.db import get_db
    from app.main import app
    return next(app.dependency_overrides[get_db]())


def issue(web, items, **ben):
    """A coordinator registers someone and issues fresh vouchers. Returns (beneficiary_id, [voucher dicts])."""
    a = web("priya.s")
    b = a.post("/beneficiaries", json=new_ben(**ben)).json()["beneficiary_id"]
    r = a.post(f"/beneficiaries/{b}/vouchers", json={"advised_by": "Dr. Priya Raman", "items": [{"test_id": t, "lab_id": l} for t, l in items]})
    assert r.status_code == 201, r.text
    return b, r.json()["vouchers"]


def option(p, test, label):
    tests = {t["test_id"]: t for t in p.get("/lab/sync").json()["tests"]}
    return next(o["option_id"] for o in tests[test]["results"] if o["label"].startswith(label))


# ---------------------------------------------------------------- only a registered phone gets in
def test_requests_must_be_signed_by_the_registered_phone(lab, web):
    c = lab("ramesh.lab")
    assert c.get("/lab/pending").status_code == 401                              # a valid token alone is not enough
    stranger = Phone(c, register=False)
    assert stranger.get("/lab/pending").status_code == 401                       # signed, but by a phone that was never registered
    p = Phone(c)
    assert p.get("/lab/pending").status_code == 200
    p.clock_offset = 3600
    assert p.get("/lab/pending").status_code == 401                              # an old or replayed timestamp
    p.clock_offset = 0
    req = c.build_request("GET", "/lab/history")
    good = p.request("GET", "/lab/pending").request.headers
    req.headers.update({k: good[k] for k in ("x-device-id", "x-timestamp", "x-nonce", "x-signature")})
    assert c.send(req).status_code == 401                                        # a signature made for one request does not open another
    other = Phone(lab("divya.lab"))
    other.device_id = p.device_id
    assert other.get("/lab/pending").status_code == 401                          # another user's token with this phone's id
    admin = web("sadhana")
    listed = admin.get("/devices").json()
    assert any(d["device_id"] == p.device_id and d["lab"] == "Anna Nagar Imaging Centre" for d in listed)
    assert admin.delete(f"/devices/{p.device_id}").status_code == 204
    assert p.get("/lab/pending").status_code == 401                              # blocked phone: session ended
    assert c.get("/auth/me").status_code == 401


def test_mis_users_cannot_use_lab_endpoints(web):
    a = web("sadhana")
    assert a.get("/lab/pending").status_code == 403
    assert a.post("/lab/sync", json={"actions": []}).status_code == 403
    assert a.post("/devices/register", json={"device_id": U(), "public_key": "x"}).status_code == 403


# ---------------------------------------------------------------- the main flow, online
def test_scan_test_done_report_and_correction(web, phone):
    ben, (cxr, igra) = issue(web, [("CXR", "L01"), ("IGRA", "L02")])
    p = phone("ramesh.lab")                                                       # Anna Nagar Imaging Centre (L01)

    first = p.get("/lab/sync").json()
    mine = {v["voucher_id"]: v for v in first["vouchers"]}
    assert first["full"] and cxr["voucher_id"] in mine and igra["voucher_id"] not in mine
    seen = mine[cxr["voucher_id"]]
    assert seen["beneficiary_name"] == "Lakshmi Narayanan" and seen["mobile_masked"].endswith("7001") and "9840777001" not in str(seen)
    assert {t["test_id"] for t in first["tests"]} == {"CXR"} and first["lab"]["name"] == "Anna Nagar Imaging Centre"

    assert p.post("/lab/vouchers/verify", json={"code": cxr["qr_payload"]}).json()["voucher_id"] == cxr["voucher_id"]
    assert p.post("/lab/vouchers/verify", json={"code": cxr["voucher_id"]}).status_code == 200            # typed number works too
    other = p.post("/lab/vouchers/verify", json={"code": igra["qr_payload"]})
    assert other.json()["code"] == "other_lab" and "Chennai Diagnostics" in other.json()["detail"] and "Lakshmi" not in other.text
    assert p.post("/lab/vouchers/verify", json={"code": "https://example.com/promo"}).json()["code"] == "invalid_voucher"

    done = p.post(f"/lab/vouchers/{cxr['voucher_id']}/test-done", json={"client_uuid": U()})
    assert done.status_code == 200 and done.json()["status"] == "Report pending" and done.json()["result"]["status"] == "Pending"
    assert p.post("/lab/vouchers/verify", json={"code": cxr["qr_payload"]}).json()["code"] == "already_used"
    assert p.post(f"/lab/vouchers/{cxr['voucher_id']}/test-done", json={}).json()["code"] == "already_used"
    assert cxr["voucher_id"] in [v["voucher_id"] for v in p.get("/lab/pending").json()]
    a = web("priya.s")
    assert a.get(f"/beneficiaries/{ben}").json()["status"] == "Report pending"

    normal, abnormal = option(p, "CXR", "Normal"), option(p, "CXR", "Abnormal – other")
    rid = done.json()["result"]["result_id"]
    assert p.post(f"/lab/results/{rid}/correct", json={"option_id": abnormal, "reason": "x"}).json()["code"] == "not_reported"
    sub = p.post(f"/lab/vouchers/{cxr['voucher_id']}/result", json={"option_id": normal, "remarks": "Clear lung fields"})
    assert sub.status_code == 200 and sub.json()["status"] == "Used" and sub.json()["result"]["status"] == "Complete"
    assert p.post(f"/lab/vouchers/{cxr['voucher_id']}/result", json={"option_id": normal}).json()["code"] == "already_reported"
    assert p.get("/lab/pending").json() == [] or cxr["voucher_id"] not in [v["voucher_id"] for v in p.get("/lab/pending").json()]
    assert p.get("/lab/history").json()[0]["voucher_id"] == cxr["voucher_id"]                               # latest action on top

    db = session_db()
    msgs = db.execute(select(m.MessageLog.template_id, m.MessageLog.body).where(m.MessageLog.ref_id == cxr["voucher_id"]).order_by(m.MessageLog.message_id)).all()
    assert [t for t, _ in msgs] == ["voucher_issued", "test_done", "result_shared", "result_to_coordinator"]
    assert "Normal" not in msgs[1][1] + msgs[2][1] and "Normal" in msgs[3][1]                                            # the beneficiary's message does not state the result
    assert db.scalar(select(m.Task.title).where(m.Task.ref_id == cxr["voucher_id"])).startswith("CXR Normal")
    listed = a.get(f"/results?facility=F01&status=Complete&size=100").json()["items"]
    assert any(r["voucher_id"] == cxr["voucher_id"] and r["result"] == "Normal" for r in listed)

    assert p.post(f"/lab/results/{rid}/correct", json={"option_id": abnormal, "reason": "  "}).status_code in (409, 422)
    assert p.post(f"/lab/results/{rid}/correct", json={"option_id": normal, "reason": "Same again"}).json()["code"] == "no_change"
    fix = p.post(f"/lab/results/{rid}/correct", json={"option_id": abnormal, "reason": "Wrong film read", "client_uuid": U()})
    assert fix.status_code == 200 and fix.json()["result"]["status"] == "Edited" and fix.json()["result"]["corrections"][0]["reason"] == "Wrong film read"
    detail = a.get(f"/results/{rid}").json()
    assert detail["status"] == "Edited" and detail["corrections"][0]["from"] == "Normal" and detail["remarks"] == "Clear lung fields"
    assert db.scalar(select(m.MessageLog.template_id).where(m.MessageLog.ref_id == cxr["voucher_id"]).order_by(m.MessageLog.message_id.desc()).limit(1)) == "result_to_coordinator"
    assert phone("divya.lab").post(f"/lab/results/{rid}/correct", json={"option_id": abnormal, "reason": "Not mine"}).status_code == 404   # another lab cannot touch it


def test_result_rules_and_beneficiary_status(web, phone):
    ben, (tst,) = issue(web, [("TST", "L02")])
    p = phone("divya.lab")
    pos, neg, cxr_normal = option(p, "TST", "Positive"), option(p, "TST", "Negative"), 1
    url = f"/lab/vouchers/{tst['voucher_id']}/result"
    assert p.post(url, json={"option_id": pos}).json()["code"] == "reading_needed"                           # skin test needs the mm
    assert p.post(url, json={"option_id": 999999, "reading_mm": 12}).json()["code"] == "bad_result"
    assert p.post(url, json={"option_id": pos, "reading_mm": 150}).status_code == 422
    assert p.post(url, json={"option_id": pos, "reading_mm": 12, "test_done_on": "2030-01-01"}).json()["code"] == "future_date"
    assert p.post(url, json={"option_id": pos, "reading_mm": 12, "reported_on": "2020-01-01"}).json()["code"] == "report_date"
    assert web("priya.s").get(f"/vouchers/{tst['voucher_id']}").json()["status"] == "Issued"                 # nothing was half-saved by the refusals
    ok = p.post(url, json={"option_id": pos, "reading_mm": 12.5})                                            # test done + report in one step
    assert ok.status_code == 200 and ok.json()["status"] == "Used" and float(ok.json()["result"]["reading_mm"]) == 12.5
    assert web("priya.s").get(f"/beneficiaries/{ben}").json()["status"] == "TBI positive"


def test_switching_a_test_off(web, phone):
    _, (igra,) = issue(web, [("IGRA", "L02")])
    p = phone("divya.lab")
    off = p.put("/lab/tests/IGRA", json={"doing_now": False})
    assert off.json() == {"test_id": "IGRA", "doing_now": False, "home_visit": False, "unused_vouchers_at_this_lab": 1}
    assert p.post("/lab/vouchers/verify", json={"code": igra["qr_payload"]}).json()["code"] == "test_switched_off"
    a = web("priya.s")
    assert "L02" not in [x["lab_id"] for x in a.get("/labs/available?test=IGRA&facility=F01").json()]
    assert a.get(f"/vouchers/{igra['voucher_id']}").json()["lab_stopped_test"] is True                        # the MIS flags it: change lab
    assert p.put("/lab/tests/CXR", json={"doing_now": False}).status_code == 404                              # not registered for X-ray
    assert p.put("/lab/tests/IGRA", json={"doing_now": True}).json()["doing_now"] is True
    assert p.post("/lab/vouchers/verify", json={"code": igra["qr_payload"]}).status_code == 200


def test_the_lab_switches_home_visits_from_the_app(web, phone):
    """Point 3 of 9 Dec: the lab's own switch decides whether a home visit can be chosen for it on a voucher."""
    a, p = web("sadhana"), phone("divya.lab")                                                # divya.lab: L02, registered for IGRA
    homes = lambda: [x["lab_id"] for x in a.get("/labs/available", params={"test": "IGRA", "facility": "F01", "visit_mode": "Home"}).json()]  # noqa: E731
    mine = lambda: next(t for t in p.get("/lab/sync").json()["lab_tests"] if t["test_id"] == "IGRA")  # noqa: E731
    assert mine()["home_visit"] is False and "L02" not in homes() and "L02" not in a.get("/web/data").json()["labHome"]
    assert p.put("/lab/tests/IGRA", json={}).status_code == 422                               # nothing to change
    on = p.put("/lab/tests/IGRA", json={"home_visit": True})
    assert on.json() == {"test_id": "IGRA", "doing_now": True, "home_visit": True, "unused_vouchers_at_this_lab": 0}   # the test's own switch is untouched
    assert mine()["home_visit"] is True and "L02" in homes() and a.get("/web/data").json()["labHome"]["L02"] == ["IGRA"]
    assert p.put("/lab/tests/CXR", json={"home_visit": True}).status_code == 404              # not registered for X-ray
    ben = a.post("/beneficiaries", json={"facility_id": "F01", "name": "Home Switch Person", "age": 41, "gender": "F", "mobile": "9840555077", "ben_type": "HR", "consent_given": True,
                                         "test_location": "Home", "address": "12 Long Street, Anna Nagar, Chennai 600040"}).json()["beneficiary_id"]
    v = a.post(f"/beneficiaries/{ben}/vouchers", json={"advised_by": "Dr. Priya Raman", "items": [{"test_id": "IGRA", "lab_id": "L02", "visit_mode": "Home"}]})
    assert v.status_code == 201, v.text
    vid = v.json()["vouchers"][0]["voucher_id"]
    # switched off offline and uploaded later: the unused home-visit voucher is flagged for a change of lab
    up = p.post("/lab/sync", json={"actions": [{"client_uuid": U(), "action": "set_test", "ref_id": "IGRA", "payload": {"home_visit": False}, "client_time": "2026-12-09T10:00:00+05:30"}]})
    assert up.status_code == 200 and up.json()["applied"] == 1, up.text
    assert mine()["home_visit"] is False and mine()["doing_now"] is True and "L02" not in homes()
    assert a.get(f"/vouchers/{vid}").json()["lab_stopped_test"] is True
    again = a.post(f"/beneficiaries/{ben}/vouchers", json={"advised_by": "Dr. Priya Raman", "items": [{"test_id": "TST", "lab_id": "L02", "visit_mode": "Home"}]})
    assert again.json()["code"] == "home_visit_not_offered"
    assert any("home visits switched off" in x["detail"] and "by the lab" in x["detail"] for x in a.get("/activity?size=20").json()["items"])


def test_attachments(web, phone, tmp_path, monkeypatch):
    from app.routers import lab as lab_router
    monkeypatch.setattr(lab_router, "UPLOADS", tmp_path)
    _, (cxr,) = issue(web, [("CXR", "L01")])
    p = phone("ramesh.lab")
    rid = p.post(f"/lab/vouchers/{cxr['voucher_id']}/test-done", json={}).json()["result"]["result_id"]
    jpg, pdf, cid = b"\xff\xd8\xff\xe0" + b"x" * 2000 + b"\xff\xd9", b"%PDF-1.7 " + b"y" * 500 + b"\n%%EOF\n", U()
    up = p.post(f"/lab/results/{rid}/attachments", data={"kind": "X-ray image", "client_uuid": cid}, files={"file": ("../../evil.jpg", jpg, "image/jpeg")})
    assert up.status_code == 201 and up.json()["mime_type"] == "image/jpeg" and up.json()["size_bytes"] == len(jpg)
    stored = [f for f in tmp_path.rglob("*") if f.is_file()]
    assert len(stored) == 1 and stored[0].parent.name == str(rid) and "evil" not in stored[0].name           # stored under the server's own name
    again = p.post(f"/lab/results/{rid}/attachments", data={"kind": "X-ray image", "client_uuid": cid}, files={"file": ("a.jpg", jpg, "image/jpeg")})
    assert again.json()["duplicate"] is True and len([f for f in tmp_path.rglob("*") if f.is_file()]) == 1   # sent twice, stored once
    assert p.post(f"/lab/results/{rid}/attachments", data={"kind": "Report PDF"}, files={"file": ("r.pdf", pdf, "application/pdf")}).status_code == 201
    bad = lambda kind, name, data: p.post(f"/lab/results/{rid}/attachments", data={"kind": kind}, files={"file": (name, data, "image/jpeg")}).status_code  # noqa: E731
    assert bad("X-ray image", "virus.jpg", b"MZ this is a program, not a picture") == 422                      # judged by content, not by name
    assert bad("X-ray image", "r.jpg", pdf) == 422 and bad("Report PDF", "x.pdf", jpg) == 422
    assert phone("divya.lab").post(f"/lab/results/{rid}/attachments", data={"kind": "X-ray image"}, files={"file": ("a.jpg", jpg, "image/jpeg")}).status_code == 404
    a = web("priya.s")
    files = a.get(f"/results/{rid}").json()["attachments"]
    assert [f["kind"] for f in files] == ["X-ray image", "Report PDF"]
    got = a.get(f"/attachments/{files[0]['attachment_id']}")
    assert got.status_code == 200 and got.content == jpg and got.headers["content-type"] == "image/jpeg"
    assert web("jothi").get(f"/attachments/{files[0]['attachment_id']}").status_code == 404                   # Delhi user, Tamil Nadu result


# ---------------------------------------------------------------- offline: two phones, same lab
def second_phone(web, api, lab_id="L01"):
    """A second lab user of the same lab, on another phone."""
    r = web("sadhana").post("/users", json={"username": "kumar.lab", "name": "Kumar (Lab Tech)", "role": "Lab User", "lab_id": lab_id})
    c = api()
    t = c.post("/auth/login", json={"username": "kumar.lab", "password": r.json()["temporary_password"], "app": "Lab app"}).json()
    c.headers["Authorization"] = "Bearer " + t["access_token"]
    t = c.post("/auth/change-password", json={"current_password": r.json()["temporary_password"], "new_password": NEW_PW}).json()
    c.headers["Authorization"] = "Bearer " + t["access_token"]
    return Phone(c)


def test_offline_work_uploads_once_and_conflicts_are_reported(web, api, phone):
    v1 = issue(web, [("CXR", "L01")])[1][0]
    v2 = issue(web, [("CXR", "L01")], name="Second Person", mobile="9840777050")[1][0]
    a_phone, b_phone = phone("ramesh.lab"), second_phone(web, api)
    cursor = a_phone.get("/lab/sync").json()["cursor"]
    normal = option(a_phone, "CXR", "Normal")

    # Phone A worked offline: test done + report on voucher 1, test done on voucher 2, one nonsense action, and a switch change
    r1 = U()
    batch = {"actions": [
        {"client_uuid": r1, "action": "test_done", "ref_id": v1["voucher_id"], "payload": {}, "client_time": "2026-11-24T09:00:00Z"},
        {"client_uuid": U(), "action": "submit_result", "ref_id": v1["voucher_id"], "payload": {"option_id": normal, "result_uuid": r1}},
        {"client_uuid": U(), "action": "submit_result", "ref_id": "VCH-26-9999", "payload": {"option_id": normal}},      # no such voucher
        {"client_uuid": U(), "action": "submit_result", "ref_id": v2["voucher_id"], "payload": {}},                       # broken: no result given
        {"client_uuid": U(), "action": "test_done", "ref_id": v2["voucher_id"], "payload": {}},
    ]}
    up = a_phone.post("/lab/sync", json=batch).json()
    assert [r["outcome"] for r in up["results"]] == ["Applied", "Applied", "Rejected", "Rejected", "Applied"]         # a refused action does not stop the rest
    assert up["results"][2]["code"] == "invalid_voucher" and up["results"][3]["code"] == "bad_action"
    assert up["results"][1]["voucher"]["status"] == "Used" and up["results"][1]["voucher"]["result"]["client_uuid"] == r1
    assert up["results"][4]["voucher"]["status"] == "Report pending"

    # The same batch sent again (the phone lost the reply): nothing is applied twice
    db = session_db()
    count = lambda: len(db.scalars(select(m.MessageLog.message_id).where(m.MessageLog.ref_id == v1["voucher_id"])).all())  # noqa: E731
    before = count()
    again = a_phone.post("/lab/sync", json=batch).json()
    assert again["duplicates"] == 5 and again["applied"] == 0 and count() == before
    assert len(db.scalars(select(m.LabResult.result_id).where(m.LabResult.voucher_id == v1["voucher_id"])).all()) == 1

    # Phone B was offline too and did the same person: the server keeps the first, tells B, and sends B the server's version
    late = b_phone.post("/lab/sync", json={"actions": [{"client_uuid": U(), "action": "test_done", "ref_id": v1["voucher_id"], "payload": {}},
                                                        {"client_uuid": U(), "action": "submit_result", "ref_id": v2["voucher_id"], "payload": {"option_id": normal}}]}).json()
    assert late["results"][0]["outcome"] == "Rejected" and late["results"][0]["code"] == "already_used" and late["results"][0]["voucher"]["status"] == "Used"
    assert late["results"][1]["outcome"] == "Applied"                                                                  # B finishing what A started is fine

    # B's next download brings only what changed since its cursor
    changed = b_phone.get("/lab/sync", params={"since": cursor}).json()
    assert not changed["full"] and {v1["voucher_id"], v2["voucher_id"]} <= {v["voucher_id"] for v in changed["vouchers"]}
    assert all(v["status"] == "Used" for v in changed["vouchers"] if v["voucher_id"] in (v1["voucher_id"], v2["voucher_id"]))


def test_a_voucher_moved_to_another_lab_is_removed_from_the_phone(web, phone):
    _, (cxr,) = issue(web, [("CXR", "L01")])
    p = phone("ramesh.lab")
    first = p.get("/lab/sync").json()
    assert cxr["voucher_id"] in [v["voucher_id"] for v in first["vouchers"]]
    web("priya.s").post(f"/vouchers/{cxr['voucher_id']}/change-lab", json={"lab_id": "L06"})
    later = p.get("/lab/sync", params={"since": first["cursor"]}).json()
    assert later["removed_voucher_ids"] == [cxr["voucher_id"]] and cxr["voucher_id"] not in [v["voucher_id"] for v in later["vouchers"]]
    assert p.post("/lab/vouchers/verify", json={"code": cxr["qr_payload"]}).json()["code"] == "other_lab"


def test_a_test_done_offline_before_expiry_still_counts(web, phone):
    _, (cxr,) = issue(web, [("CXR", "L01")])
    p = phone("ramesh.lab")
    db = session_db()
    v = db.get(m.Voucher, cxr["voucher_id"])
    from datetime import timedelta
    v.issued_on, v.valid_till, v.status = v.issued_on - timedelta(days=30), v.valid_till - timedelta(days=20), "Expired"   # expired while the phone was offline
    db.commit()
    on_time, too_late = (v.valid_till - timedelta(days=1)).isoformat(), (v.valid_till + timedelta(days=1)).isoformat()
    late = p.post("/lab/sync", json={"actions": [{"client_uuid": U(), "action": "test_done", "ref_id": v.voucher_id, "payload": {"test_done_on": too_late}}]}).json()
    assert late["results"][0]["code"] == "expired"
    ok = p.post("/lab/sync", json={"actions": [{"client_uuid": U(), "action": "test_done", "ref_id": v.voucher_id, "payload": {"test_done_on": on_time}}]}).json()
    assert ok["results"][0]["outcome"] == "Applied" and ok["results"][0]["voucher"]["status"] == "Report pending"


def test_report_for_a_test_marked_done_elsewhere_is_accepted_from_the_phone(web, phone):
    """25 Nov 2026, real phone: the test had been marked done without the phone's id, so the phone sent its placeholder
    "srv-<result id>" as result_uuid and every report upload was refused as "could not be read"."""
    v = issue(web, [("CXR", "L01")], name="Placeholder Case", mobile="9840777070")[1][0]
    p = phone("ramesh.lab")
    rid = p.post(f"/lab/vouchers/{v['voucher_id']}/test-done", json={}).json()["result"]["result_id"]
    up = p.post("/lab/sync", json={"actions": [{"client_uuid": U(), "action": "submit_result", "ref_id": v["voucher_id"],
                                                "payload": {"option_id": option(p, "CXR", "Normal"), "reported_on": v["issued_on"], "reading_mm": None, "remarks": None,
                                                            "test_done_on": v["issued_on"], "result_uuid": f"srv-{rid}"}}]}).json()
    assert up["results"][0]["outcome"] == "Applied", up
    assert up["results"][0]["voucher"]["status"] == "Used" and up["results"][0]["voucher"]["result"]["result_id"] == rid


def test_a_lab_remark_is_kept_and_changes_no_status(web, phone):
    """Point 16: the lab notes that the person did not come. The test stays pending; the coordinator gets one task."""
    ben, (tst, cxr) = issue(web, [("TST", "L02"), ("CXR", "L01")])
    p, other = phone("divya.lab"), phone("ramesh.lab")                    # L02 and L01
    say = lambda who, v, **kw: who.post(f"/lab/vouchers/{v}/remark", json=kw)  # noqa: E731
    assert say(p, tst["voucher_id"], reason="Did not come").json()["code"] == "not_waiting"          # an unused lab-visit voucher: nothing is waiting yet
    assert p.post(f"/lab/vouchers/{tst['voucher_id']}/test-done", json={}).status_code == 200        # skin test placed; the person must return for the reading
    assert say(other, tst["voucher_id"], reason="Did not come").status_code == 404                   # another lab
    assert say(p, tst["voucher_id"], reason="Fell asleep").json()["code"] == "bad_reason"
    assert say(p, tst["voucher_id"], reason="Other").json()["code"] == "note_needed"
    one = U()
    r = say(p, tst["voucher_id"], reason="Did not come", note="  Did not return for the reading on day 3  ", client_uuid=one)
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["status"] == "Report pending" and out["result"]["status"] == "Pending"                # nothing moved
    assert [(x["reason"], x["note"], x["by"]) for x in out["remarks"]] == [("Did not come", "Did not return for the reading on day 3", "Divya (Lab Tech)")]
    assert len(say(p, tst["voucher_id"], reason="Did not come", client_uuid=one).json()["remarks"]) == 1          # the same remark sent twice
    # a second remark, written offline and uploaded later
    late = p.post("/lab/sync", json={"actions": [{"client_uuid": U(), "action": "remark", "ref_id": tst["voucher_id"], "payload": {"reason": "Could not be reached by phone"}, "client_time": "2026-11-24T09:00:00Z"},
                                                 {"client_uuid": U(), "action": "remark", "ref_id": tst["voucher_id"], "payload": {"reason": "Nope"}}]}).json()
    assert [x["outcome"] for x in late["results"]] == ["Applied", "Rejected"] and late["results"][1]["code"] == "bad_reason"
    assert [x["reason"] for x in late["results"][0]["voucher"]["remarks"]] == ["Could not be reached by phone", "Did not come"]   # oldest first: the offline one keeps its own time
    assert tst["voucher_id"] in [v["voucher_id"] for v in p.get("/lab/pending").json()]
    db = session_db()
    tasks = db.scalars(select(m.Task).where(m.Task.ref_id == tst["voucher_id"], m.Task.kind == "Lab remark")).all()
    assert len(tasks) == 1 and "did not come" in tasks[0].title and tasks[0].status == "Open"        # one open task, not one per remark
    a = web("priya.s")
    seen = next(v for v in a.get("/web/data?parts=beneficiaries,vouchers").json()["vouchers"] if v["id"] == tst["voucher_id"])
    assert seen["status"] != "Used" and [x["reason"] for x in seen["labRemarks"]] == ["Could not be reached by phone", "Did not come"]
    assert a.get(f"/beneficiaries/{ben}").json()["status"] == "Report pending"
    # a home visit that is still to be made
    v = db.get(m.Voucher, cxr["voucher_id"]); v.visit_mode, v.visit_address = "Home", "14 Check Street, Anna Nagar, Chennai 600040"; db.commit()
    home = say(other, cxr["voucher_id"], reason="Not at home")
    assert home.status_code == 201 and home.json()["status"] == "Issued" and home.json()["remarks"][0]["reason"] == "Not at home"
    # once the report is in, there is nothing left to remark on
    assert p.post(f"/lab/vouchers/{tst['voucher_id']}/result", json={"option_id": option(p, "TST", "Not read")}).status_code == 200
    assert say(p, tst["voucher_id"], reason="Did not come").json()["code"] == "not_waiting"
