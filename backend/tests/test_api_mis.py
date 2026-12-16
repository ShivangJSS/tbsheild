from sqlalchemy import select, text

from app import models as m


def new_ben(**kw):
    base = {"facility_id": "F01", "name": "Lakshmi Narayanan", "age": 34, "gender": "F", "mobile": "9840777001", "language": "Tamil", "ben_type": "HHC",
            "index_patient": {"nikshay_id": "202609991", "name": "Narayanan K"}, "relation_to_index": "Wife", "consent_given": True}
    return {**base, **kw}


# ---------------------------------------------------------------- scope and roles
def test_program_user_sees_only_their_state(web):
    tn = web("hashita")
    facs = tn.get("/facilities").json()
    assert facs and {f["district_id"] for f in facs} <= {"CHN", "MDU", "CBE"}
    bens = tn.get("/beneficiaries?size=200").json()
    assert 0 < bens["total"] < 30 and all(b["facility_id"] in {f["facility_id"] for f in facs} for b in bens["items"])
    everyone = web("sadhana").get("/beneficiaries?size=200").json()
    assert everyone["total"] == 30
    delhi = next(b for b in everyone["items"] if b["facility_id"] not in {f["facility_id"] for f in facs})
    assert tn.get(f"/beneficiaries/{delhi['beneficiary_id']}").status_code == 404          # outside the state: as if it does not exist
    assert tn.post("/beneficiaries", json=new_ben(facility_id=delhi["facility_id"])).status_code == 404
    assert {x["district_id"] for x in tn.get("/labs").json()} <= {"CHN", "MDU", "CBE"}


def test_admin_pages_are_super_admin_only(web):
    p = web("hashita")
    assert p.get("/users").status_code == 403
    assert p.get("/activity").status_code == 403
    assert p.put("/settings", json={"values": {"voucherValidityDays": 20}}).status_code == 403
    assert p.post("/facilities", json={"district_id": "CHN", "name": "X Clinic", "facility_type": "Apex"}).status_code == 403
    assert p.get("/settings").status_code == 200


# ---------------------------------------------------------------- masters
def test_masters(web):
    a = web("sadhana")
    assert len(a.get("/states").json()) == 2 and len(a.get("/districts?state=TN").json()) == 3
    tests = a.get("/tests").json()
    assert {t["test_id"] for t in tests} == {"CXR", "IGRA", "TST", "CYTB"} and all(t["results"] for t in tests)
    f = a.post("/facilities", json={"district_id": "CHN", "name": "Velachery Chest Clinic", "facility_type": "Satellite", "coordinator_name": "Mala"})
    assert f.status_code == 201 and f.json()["facility_id"] == "F09"
    assert a.patch("/facilities/F09", json={"is_active": False}).json()["is_active"] is False
    assert a.post("/facilities", json={"district_id": "NOPE", "name": "X Clinic", "facility_type": "Apex"}).status_code == 404
    assert a.post("/doctors", json={"facility_id": "F09", "name": "Dr. Test", "mobile": "12345"}).status_code == 422
    # a doctor added in Master Tables is offered for that facility straight away ("Advised by" on a voucher reads this list)
    assert a.post("/doctors", json={"facility_id": "F09", "name": "Dr. Test"}).json()["code"] == "facility_inactive"
    assert a.post("/doctors", json={"facility_id": "Anna Nagar Chest & Diabetes Clinic", "name": "Dr. Test"}).status_code == 404   # a typed name is not a facility
    new = a.post("/doctors", json={"facility_id": "F02", "name": "Dr.  New  Doctor", "specialty": "Pulmonology"})
    assert new.status_code == 201 and new.json()["name"] == "Dr. New Doctor" and new.json()["is_active"] is True
    assert a.post("/doctors", json={"facility_id": "F02", "name": "dr. new doctor"}).json()["code"] == "doctor_exists"
    listed = [d for d in a.get("/web/data?parts=").json()["doctors"] if d["id"] == new.json()["doctor_id"]]
    assert listed == [{"id": new.json()["doctor_id"], "name": "Dr. New Doctor", "facility": "F02", "mobile": None, "specialty": "Pulmonology", "active": True}]
    assert a.patch(f"/doctors/{new.json()['doctor_id']}", json={"is_active": False}).json()["is_active"] is False
    lab = a.post("/labs", json={"district_id": "CHN", "name": "Velachery Labs", "lab_kind": "Standalone", "phone": "9840011011", "tests": ["CXR", "IGRA"]})
    assert lab.status_code == 201 and [t["test_id"] for t in lab.json()["tests"]] == ["CXR", "IGRA"]


def test_labs_available_follows_the_lab_switch(web):
    a = web("sadhana")
    ids = lambda t: [x["lab_id"] for x in a.get(f"/labs/available?test={t}&facility=F01").json()]  # noqa: E731
    assert "L02" not in ids("CYTB") and "L10" in ids("CYTB")      # L02 has Cy-TB switched off in the sample data
    assert "L02" in ids("IGRA")
    assert a.put("/labs/L02/tests/IGRA", json={"doing_now": False}).json()["doing_now"] is False
    assert "L02" not in ids("IGRA")
    assert a.put("/labs/L02/tests/IGRA", json={"doing_now": True}).status_code == 200
    assert a.put("/labs/L01/tests/IGRA", json={"doing_now": True}).status_code == 404      # L01 is not registered for IGRA
    assert web("hashita").put("/labs/L02/tests/IGRA", json={"doing_now": False}).status_code == 403


# ---------------------------------------------------------------- users
def test_user_lifecycle(web, api):
    a = web("sadhana")
    r = a.post("/users", json={"username": "meena.tn", "name": "Meena", "role": "Program User", "mobile": "9840000199", "scope_state_id": "TN"})
    assert r.status_code == 201
    uid, temp = r.json()["user_id"], r.json()["temporary_password"]
    assert a.post("/users", json={"username": "meena.tn", "name": "Meena 2", "role": "Program User"}).status_code == 409
    assert a.post("/users", json={"username": "Bad Name", "name": "Meena", "role": "Program User"}).status_code == 422
    assert a.post("/users", json={"username": "lab.nolab", "name": "No Lab", "role": "Lab User"}).status_code == 422
    assert "password" not in str(a.get("/users").json()).replace("must_change_password", "")   # hashes never leave the server
    u = api()
    lr = u.post("/auth/login", json={"username": "meena.tn", "password": temp})
    assert lr.status_code == 200 and lr.json()["user"]["must_change_password"] is True
    assert u.get("/auth/me").status_code == 200
    assert a.patch(f"/users/{uid}", json={"status": "Inactive"}).json()["status"] == "Inactive"
    assert u.get("/auth/me").status_code == 401                    # switched off: the open session ends at once
    assert u.post("/auth/login", json={"username": "meena.tn", "password": temp}).status_code == 401
    assert a.patch(f"/users/{uid}", json={"name": None, "facility_id": "", "lab_id": None}).status_code == 200                 # nulls and blanks do not crash or blank the name
    assert a.patch(f"/users/{uid}", json={"facility_id": "F99"}).status_code == 404
    me = a.get("/auth/me").json()["user_id"]
    assert a.patch(f"/users/{me}", json={"status": "Inactive"}).status_code == 409
    reset = a.post(f"/users/{uid}/reset-password")
    assert reset.status_code == 200 and reset.json()["temporary_password"] != temp


def test_activity_log_and_settings(web):
    a = web("sadhana")
    assert a.put("/settings", json={"values": {"voucherValidityDays": 20}}).json()["voucherValidityDays"] == "20"
    assert a.put("/settings", json={"values": {"voucherValidityDays": 500}}).status_code == 422
    assert a.put("/settings", json={"values": {"madeUp": 1}}).status_code == 422
    log = a.get("/activity?size=5").json()
    assert log["total"] > 385 and log["items"][0]["action"] == "Settings" and log["items"][0]["user"] == "Dr. Sadhana"
    assert a.get("/activity?action=Login failed").json()["total"] >= 1
    csv = a.get("/activity?format=csv")
    assert csv.headers["content-type"].startswith("text/csv") and "Application" in csv.text.splitlines()[0]


# ---------------------------------------------------------------- beneficiaries
def test_whatsapp_on_another_number_must_be_another_number(web):
    a = web("priya.s")
    same = a.post("/beneficiaries", json=new_ben(name="Same Number", mobile="9840777021", whatsapp_no="9840777021"))
    assert same.status_code == 422 and same.json()["code"] == "whatsapp_same_as_mobile" and "same as the contact's mobile number" in same.json()["detail"]
    assert a.get("/beneficiaries?q=Same Number").json()["total"] == 0, "nothing was registered"
    other = a.post("/beneficiaries", json=new_ben(name="Other Number", mobile="9840777021", whatsapp_no="9840777022"))
    assert other.status_code == 201 and other.json()["mobile"] == "9840777021" and other.json()["whatsapp_no"] == "9840777022"
    yes = a.post("/beneficiaries", json=new_ben(name="Yes Same", mobile="9840777023"))
    assert yes.status_code == 201 and yes.json()["whatsapp_no"] == "9840777023", "\"Yes, same number\" still stores the mobile as the WhatsApp number"
    none = a.post("/beneficiaries", json=new_ben(name="No Whatsapp", mobile="9840777024", has_whatsapp=False))
    assert none.status_code == 201 and none.json()["whatsapp_no"] is None


def test_register_beneficiary(web):
    a = web("priya.s")
    r = a.post("/beneficiaries", json=new_ben())
    assert r.status_code == 201, r.text
    b = r.json()
    assert b["beneficiary_id"] == "BEN-0031" and b["status"] == "Enrolled" and b["whatsapp_no"] == "9840777001" and b["consent"][0]["given_by"] == "Self"
    dup = a.post("/beneficiaries", json=new_ben())
    assert dup.status_code == 409 and "already registered as a household contact with this mobile number" in dup.json()["detail"]
    # 25 Nov 2026: the same name and mobile may be registered once more as the other type
    other = a.post("/beneficiaries", json=new_ben(ben_type="HR", index_patient=None, relation_to_index=None))
    assert other.status_code == 201, other.text
    assert a.post("/beneficiaries", json=new_ben(ben_type="HR", index_patient=None, relation_to_index=None)).status_code == 409
    wrong = a.post("/beneficiaries", json=new_ben(name="Short Number", mobile="98407")).json()
    assert any("has 5 digits" in e["message"] for e in wrong["errors"]), wrong
    wrong = a.post("/beneficiaries", json=new_ben(name="Wrong Start", mobile="1840777001")).json()
    assert any("starts with 1" in e["message"] for e in wrong["errors"]), wrong
    assert a.post("/beneficiaries", json=new_ben(name="Another Person", address="12 Lake Road, Chennai")).json()["address"] == "12 Lake Road, Chennai"   # same mobile, different name is fine
    for bad in (new_ben(name="Lakshmi 123"), new_ben(mobile="12345"), new_ben(mobile="98407770AB"), new_ben(consent_given=False),
                new_ben(index_patient={"nikshay_id": "ABC123", "name": "Narayanan K"}), new_ben(ben_type="HR", mobile="9840777002")):
        res = a.post("/beneficiaries", json=bad)
        assert res.status_code == 422, bad
    minor = a.post("/beneficiaries", json=new_ben(name="Karthik Narayanan", age=12, consent_by="Guardian", guardian_name="Narayanan K"))
    assert minor.status_code == 201 and minor.json()["consent"][0]["guardian_name"] == "Narayanan K"
    # as on the approved form: index patient and guardian name may come later; a minor's consent is recorded as a guardian's
    later = a.post("/beneficiaries", json=new_ben(name="Small Child", age=9, index_patient=None, has_whatsapp=False))
    assert later.status_code == 201 and later.json()["consent"][0]["given_by"] == "Guardian" and later.json()["index_patient"] is None and later.json()["whatsapp_no"] is None
    linked = a.patch(f"/beneficiaries/{later.json()['beneficiary_id']}", json={"index_patient": {"nikshay_id": "202609991", "name": "Narayanan K"}, "own_nikshay_id": "202611111"})
    assert linked.status_code == 200 and linked.json()["index_patient"]["nikshay_id"] == "202609991" and linked.json()["own_nikshay_id"] == "202611111"
    conds = a.get("/risk-conditions").json()
    hr = a.post("/beneficiaries", json=new_ben(name="Ganga Devi", mobile="9840777003", ben_type="HR", index_patient=None, condition_ids=[conds[0]["condition_id"]]))
    assert hr.status_code == 201 and hr.json()["conditions"][0]["name"] == conds[0]["name"]


def test_list_search_export_and_profile(web):
    a = web("sadhana")
    assert a.get("/beneficiaries?q=Kavitha").json()["items"][0]["beneficiary_id"] == "BEN-0001"
    assert a.get("/beneficiaries?type=HR").json()["total"] + a.get("/beneficiaries?type=HHC").json()["total"] == 30
    assert a.get("/beneficiaries?state=DL").json()["total"] == 30 - a.get("/beneficiaries?state=TN").json()["total"]
    page = a.get("/beneficiaries?size=10&page=3").json()
    assert len(page["items"]) == 10 and page["page"] == 3
    csv = a.get("/beneficiaries?format=csv&state=TN")
    assert csv.status_code == 200 and csv.text.splitlines()[0].lstrip("﻿").startswith("Beneficiary ID,Name")
    assert a.patch("/beneficiaries/BEN-0001", json={"language": "English"}).json()["language"] == "English"
    assert a.patch("/beneficiaries/BEN-0001", json={"name": "Arun M"}).status_code == 409        # would collide with Arun M on the same mobile
    kinds = {e["kind"] for e in a.get("/beneficiaries/BEN-0001/timeline").json()}
    assert {"registration", "voucher", "result", "tpt", "consult"} <= kinds
    assert a.get("/beneficiaries/BEN-9999").status_code == 404


# ---------------------------------------------------------------- vouchers and results
def test_issue_vouchers_one_per_test_each_for_a_lab(web, engine):
    a = web("priya.s")
    ben = a.post("/beneficiaries", json=new_ben()).json()["beneficiary_id"]
    r = a.post(f"/beneficiaries/{ben}/vouchers", json={"advised_by": "Dr. Priya Raman", "items": [{"test_id": "CXR", "lab_id": "L01"}, {"test_id": "IGRA", "lab_id": "L10"}]})
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["messages_queued"] == 2 and [v["lab"]["lab_id"] for v in out["vouchers"]] == ["L01", "L10"]
    assert all(v["qr_payload"].startswith("TBS:") and v["status"] == "Issued" for v in out["vouchers"])
    sms = a.post("/beneficiaries", json=new_ben(name="No Whatsapp", mobile="9840777090", has_whatsapp=False)).json()["beneficiary_id"]
    by_sms = a.post(f"/beneficiaries/{sms}/vouchers", json={"items": [{"test_id": "CXR", "lab_id": "L01"}], "advised_by": "Dr. Priya Raman", "repeat_reason": "Symptoms"}).json()["vouchers"][0]
    assert by_sms["channel"] == "SMS" and by_sms["advised_by"] == "Dr. Priya Raman" and by_sms["repeat_reason"] == "Symptoms"   # no WhatsApp: SMS, whatever the dialog said
    web("sadhana").patch("/facilities/F05", json={"is_active": False})
    assert a.post("/beneficiaries", json=new_ben(name="Closed Clinic", mobile="9840777091", facility_id="F05")).json()["code"] == "facility_inactive"
    assert a.get(f"/beneficiaries/{ben}").json()["status"] == "Testing"
    vid = out["vouchers"][0]["voucher_id"]
    again = a.post(f"/beneficiaries/{ben}/vouchers", json={"advised_by": "Dr. Priya Raman", "items": [{"test_id": "CXR", "lab_id": "L01"}]})
    assert again.status_code == 409 and again.json()["code"] == "active_voucher_exists"
    code = lambda items: a.post(f"/beneficiaries/{ben}/vouchers", json={"advised_by": "Dr. Priya Raman", "items": items}).json().get("code")  # noqa: E731
    assert code([{"test_id": "TST", "lab_id": "L01"}]) == "lab_not_registered"
    assert code([{"test_id": "CYTB", "lab_id": "L02"}]) == "lab_stopped_test"
    assert code([{"test_id": "TST", "lab_id": "L04"}]) == "lab_other_state"
    assert code([{"test_id": "TST", "lab_id": "L02"}, {"test_id": "TST", "lab_id": "L10"}]) == "duplicate_test"
    qr = a.get(f"/vouchers/{vid}/qr")
    assert qr.status_code == 200 and qr.headers["content-type"] == "image/svg+xml" and b"<svg" in qr.content
    moved = a.post(f"/vouchers/{vid}/change-lab", json={"lab_id": "L06", "reason": "Closer to home"})
    assert moved.status_code == 200 and moved.json()["lab"]["lab_id"] == "L06"
    assert a.post(f"/vouchers/{vid}/change-lab", json={"lab_id": "L06"}).status_code == 409
    assert a.get(f"/vouchers/{vid}").json()["lab_changes"][0]["from_lab_id"] == "L01"
    assert a.post(f"/vouchers/{vid}/resend").json()["messages_queued"] == 1
    assert a.post(f"/vouchers/{vid}/cancel", json={"reason": "Issued by mistake"}).json()["status"] == "Cancelled"
    assert a.post(f"/vouchers/{vid}/cancel", json={"reason": "Again please"}).status_code == 409
    assert a.post(f"/beneficiaries/{ben}/vouchers", json={"advised_by": "Dr. Priya Raman", "items": [{"test_id": "CXR", "lab_id": "L01"}]}).status_code == 201   # cancelled: a new one is allowed
    listed = a.get(f"/vouchers?beneficiary={ben}").json()
    assert listed["total"] == 3 and {v["status"] for v in listed["items"]} == {"Issued", "Cancelled"}
    assert web("jothi").get(f"/vouchers/{vid}").status_code == 404                                    # Delhi user, Tamil Nadu voucher


def test_each_voucher_is_a_separate_message_naming_its_lab(web, api):
    a = web("priya.s")
    ben = a.post("/beneficiaries", json=new_ben()).json()["beneficiary_id"]
    a.post(f"/beneficiaries/{ben}/vouchers", json={"advised_by": "Dr. Priya Raman", "items": [{"test_id": "CXR", "lab_id": "L01"}, {"test_id": "IGRA", "lab_id": "L02"}]})
    from app.db import get_db
    from app.main import app
    db = next(app.dependency_overrides[get_db]())
    bodies = db.scalars(select(m.MessageLog.body).where(m.MessageLog.beneficiary_id == ben, m.MessageLog.ref_type == "voucher").order_by(m.MessageLog.message_id)).all()
    assert len(bodies) == 2 and "Anna Nagar Imaging Centre" in bodies[0] and "Chennai Diagnostics" in bodies[1] and "{{" not in bodies[0]


def test_old_unused_vouchers_expire(web):
    a = web("sadhana")
    a.get("/vouchers")                                              # sample vouchers were issued in early November: past their 15 days
    assert a.get("/vouchers?status=Issued").json()["total"] == 0
    assert a.get("/vouchers?status=Expired").json()["total"] > 20


def test_results_list_and_detail(web):
    a = web("sadhana")
    assert a.get("/results?size=100").json()["total"] == 31
    assert a.get("/results?status=Pending").json()["total"] == 8
    edited = a.get("/results?status=Edited").json()["items"]
    assert len(edited) == 1 and edited[0]["beneficiary_name"] == "Imran A"
    one = a.get(f"/results/{edited[0]['result_id']}").json()
    assert one["corrections"][0] == one["corrections"][0] | {"from": "Indeterminate", "to": "Negative", "reason": "Typing mistake"}
    assert all(r["is_positive"] for r in a.get("/results?outcome=positive").json()["items"])
    pending = a.get("/results?status=Pending").json()["items"][0]
    assert a.post(f"/results/{pending['result_id']}/remind-lab").status_code == 200
    assert a.post(f"/results/{edited[0]['result_id']}/remind-lab").status_code == 409
    assert web("jothi").get(f"/results/{edited[0]['result_id']}").status_code == 404             # Imran is in Tamil Nadu


# ---------------------------------------------------------------- data for the web pages
def test_page_data_is_shaped_and_scoped(web):
    a = web("sadhana")
    d = a.get("/web/data?parts=beneficiaries,vouchers,tpt,consults,calls,templates,users,activity,tasks").json()
    assert d["me"]["key"] == "superadmin" and d["me"]["username"] == "sadhana" and d["me"]["scope"] is None
    assert len(d["beneficiaries"]) == 30 and len(d["vouchers"]) == 60 and len(d["users"]) == 11 and len(d["templates"]) == 57 and d["activity"]
    assert all(isinstance(t["buttons"], list) for t in d["templates"])
    v = next(x for x in d["vouchers"] if x["id"] == "VCH-26-0110")
    assert v["corrected"] == {"from": "Indeterminate", "reason": "Typing mistake", "on": "2026-10-06"} and v["result"] == "Negative" and v["qr"].startswith("TBS:")
    assert any(x["status"] == "Test done – report pending" for x in d["vouchers"])           # the wording the pages use
    course = d["tpt"][0]
    assert {"i", "n", "date", "state"} <= set(course["doses"][0]) and course["doses"][0]["state"] in ("taken", "missed", "due", "upcoming")
    assert d["labOff"] == {"L02": ["CYTB"]} and d["settings"]["voucherValidityDays"] == 15
    tn = web("hashita").get("/web/data?parts=beneficiaries,vouchers,users,activity").json()
    assert {f["district"] for f in tn["facilities"]} <= {"CHN", "MDU", "CBE"} and {x["district"] for x in tn["labs"]} <= {"CHN", "MDU", "CBE"}   # master lists of the user's own state only
    assert all(d["facility"] in {f["id"] for f in tn["facilities"]} for d in tn["doctors"]) and [s["id"] for s in tn["states"]] == ["TN"]
    assert web("hashita").get("/labs/available?test=CXR&facility=F06").status_code == 404 and web("hashita").get("/labs/L04/tests").status_code == 404
    assert tn["me"]["key"] == "program" and tn["me"]["scope"] == "TN" and 0 < len(tn["beneficiaries"]) < 30
    assert "users" not in tn and "activity" not in tn                                         # admin-only parts are simply not given
    ids = {b["id"] for b in tn["beneficiaries"]}
    assert all(x["ben"] in ids for x in tn["vouchers"])
    assert a.post("/web/exported", json={"what": "beneficiaries list", "rows": 30}).status_code == 204


def test_a_voucher_needs_an_active_doctor_of_the_issuing_facility(web):
    """Points 6 and 7 of 9 Dec: "Advised by" is required, and only an active doctor of the facility the voucher is issued at is accepted."""
    a = web("sadhana")
    ben = a.post("/beneficiaries", json=new_ben(name="Doctor Rule Person", mobile="9840777140")).json()["beneficiary_id"]      # F01
    issue = lambda **more: a.post(f"/beneficiaries/{ben}/vouchers", json={"items": [{"test_id": "CXR", "lab_id": "L01"}], **more})  # noqa: E731
    for blank in ({}, {"advised_by": None}, {"advised_by": "   "}):
        r = issue(**blank)
        assert r.status_code == 422 and r.json()["code"] == "advised_by_required", r.text
    assert issue(advised_by="Dr. K. Balaji").json()["code"] == "doctor_not_at_facility"            # a doctor of F02
    assert issue(advised_by="Dr. Nobody").json()["code"] == "doctor_not_at_facility"
    assert issue(advised_by="Dr. S. Venkatesh", issuing_facility_id="F03").json()["code"] != "doctor_not_at_facility"   # issued at F03: its doctor is accepted (the lab is then refused)
    assert issue(advised_by="Dr. Priya Raman", issuing_facility_id="F03").json()["code"] == "doctor_not_at_facility"  # and the person's own facility's doctor is not
    assert a.patch("/doctors/D01", json={"is_active": False}).status_code == 200                   # every doctor of F01 switched off
    assert issue(advised_by="Dr. Priya Raman").json()["code"] == "doctor_not_at_facility"
    assert a.get(f"/vouchers?beneficiary={ben}").json()["total"] == 0
    assert a.patch("/doctors/D01", json={"is_active": True}).status_code == 200
    made = issue(advised_by="  dr. priya   raman ")
    assert made.status_code == 201 and made.json()["vouchers"][0]["advised_by"] == "Dr. Priya Raman"   # stored as in the master


def test_voucher_lab_must_be_in_the_facility_district_unless_it_has_none(web):
    """Point 11: a facility's service area is its district. Another district's lab is allowed only when the district has no lab for the test."""
    a = web("priya.s")
    by = {"F01": "Dr. Priya Raman", "F03": "Dr. S. Venkatesh", "F05": "Dr. R. Karthik"}       # the doctor of the facility the voucher is issued at
    issue = lambda ben, items, at="F01", **more: a.post(f"/beneficiaries/{ben}/vouchers", json={"advised_by": by[at], "items": items, **more})  # noqa: E731
    chennai = a.post("/beneficiaries", json=new_ben(name="Chennai Person", mobile="9840777101")).json()["beneficiary_id"]                    # F01, Chennai
    for test_id, lab in (("CXR", "L03"), ("TST", "L07")):                                     # Madurai labs, though Chennai has its own
        assert issue(chennai, [{"test_id": test_id, "lab_id": lab}]).json()["code"] == "lab_other_district"
    cbe = a.post("/beneficiaries", json=new_ben(name="Coimbatore Person", mobile="9840777102", facility_id="F05")).json()["beneficiary_id"]
    assert issue(cbe, [{"test_id": "CXR", "lab_id": "L01"}], "F05").json()["code"] == "lab_other_district"   # Coimbatore has an X-ray lab (L08)
    made = issue(cbe, [{"test_id": "CXR", "lab_id": "L08"}, {"test_id": "TST", "lab_id": "L07"}], "F05")     # but no TST lab: the state's labs are allowed
    assert made.status_code == 201 and [v["lab"]["lab_id"] for v in made.json()["vouchers"]] == ["L08", "L07"]
    cxr, tst = (v["voucher_id"] for v in made.json()["vouchers"])
    assert a.post(f"/vouchers/{cxr}/change-lab", json={"lab_id": "L03"}).json()["code"] == "lab_other_district"
    assert a.post(f"/vouchers/{tst}/change-lab", json={"lab_id": "L02"}).status_code == 200
    # issued at another facility: that facility's district decides
    away = issue(chennai, [{"test_id": "CXR", "lab_id": "L03"}], "F03", issuing_facility_id="F03")
    assert away.status_code == 201 and away.json()["vouchers"][0]["lab"]["lab_id"] == "L03"
    assert issue(chennai, [{"test_id": "TST", "lab_id": "L02"}], "F03", issuing_facility_id="F03").json()["code"] == "lab_other_district"
    # a voucher made before this rule keeps its lab when only the visit details change
    from tests.test_api_lab import session_db
    s = session_db()
    old = s.get(m.Voucher, cxr); old.lab_id = "L01"; s.commit()
    assert a.post(f"/vouchers/{cxr}/change-visit", json={"visit_mode": "Lab", "lab_id": "L01"}).json()["code"] == "no_change"
