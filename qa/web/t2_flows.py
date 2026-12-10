"""C + D + E (live): the calls the pages make, with the bodies the pages send. Creates only QA records (see README in the report)."""
import json, time, traceback
from datetime import datetime, timedelta, timezone
from common import *

stamp = str(int(time.time()))[-6:]
L = "".join(chr(97 + int(d)) for d in stamp)
nm = lambda p: f"Qaweb {p} {L}".title()
mob = lambda n: "9" + stamp + f"{n:03d}"
NOW_UTC = datetime.now(timezone.utc).replace(tzinfo=None)
NOW_IST = NOW_UTC + timedelta(hours=5, minutes=30)
TODAY = NOW_IST.date()
iso = lambda d: d.strftime("%Y-%m-%dT%H:%M:00")
NASTY = "QA \"quote\" 'apos' <script>alert(1)</script> <b>b</b> & 😀 தமிழ் हिंदी"
S = {}


def ex(name, r, want, also=lambda j: True):
    want = want if isinstance(want, tuple) else (want,)
    ok = r.status_code in want
    j = None
    try: j = r.json()
    except Exception: pass
    if ok and j is not None:
        try: ok = bool(also(j))
        except Exception as e: ok = False; name += f" (reply shape: {e!r})"
    check(name, ok, f"{r.status_code} {r.text[:260]}")
    return j


def section(fn):
    print(f"\n--- {fn.__name__}")
    try: fn()
    except Exception: print("ERROR in", fn.__name__); traceback.print_exc(limit=3)


coord, adm, dl = Web("qa.coord"), Web("qa.admin"), Web("qa.delhi")
D0 = adm.data()
state_of = lambda fid: next(x["state"] for x in D0["districts"] if x["id"] == next(f["district"] for f in D0["facilities"] if f["id"] == fid))
TN_FAC = [f["id"] for f in D0["facilities"] if state_of(f["id"]) == "TN"]; DL_FAC = [f["id"] for f in D0["facilities"] if state_of(f["id"]) == "DL"]
lab_state = lambda l: next(x["state"] for x in D0["districts"] if x["id"] == l["district"])
TN_DOC = [d for d in D0["doctors"] if d["facility"] in TN_FAC and d["active"]]; DL_DOC = [d for d in D0["doctors"] if d["facility"] in DL_FAC]
base = {"facility_id": "F01", "age": 41, "gender": "F", "has_whatsapp": True, "whatsapp_no": None, "language": "Tamil", "ben_type": "HHC", "index_patient": None, "own_nikshay_id": None, "consent_given": True}
reg = lambda w, **kw: w.call("POST", "/beneficiaries", json={**base, **kw})


def register():
    j = ex("register HHC with index patient (body as register.html sends it)", reg(coord, name=nm("Index"), mobile=mob(1), index_patient={"nikshay_id": "2026" + stamp, "name": "Qa Index Person"}), 201,
           lambda j: j["beneficiary_id"] and j["name"] and j["index_patient"]["nikshay_id"] and j["index_patient"]["name"])
    S["ben"] = j["beneficiary_id"]
    ex("register HHC without index patient", reg(coord, name=nm("Noindex"), mobile=mob(2)), 201)
    j = ex("register HR", reg(coord, name=nm("Highrisk"), mobile=mob(3), ben_type="HR"), 201); S["hr"] = j["beneficiary_id"]
    ex("HR with an index patient is refused", reg(coord, name=nm("Hrindex"), mobile=mob(4), ben_type="HR", index_patient={"nikshay_id": "202612345", "name": "Some One"}), 422)
    j = ex("minor: consent recorded as Guardian", reg(coord, name=nm("Minor"), mobile=mob(5), age=10), 201, lambda j: j["consent"][0]["given_by"] == "Guardian"); S["minor"] = j["beneficiary_id"]
    j = ex("no WhatsApp: whatsapp_no stays empty", reg(coord, name=nm("Nowa"), mobile=mob(6), has_whatsapp=False), 201, lambda j: j["whatsapp_no"] is None); S["nowa"] = j["beneficiary_id"]
    ex("WhatsApp on another number is stored", reg(coord, name=nm("Otherwa"), mobile=mob(7), whatsapp_no=mob(8)), 201, lambda j: j["whatsapp_no"] == mob(8))
    ex("duplicate name + mobile -> 409 duplicate_beneficiary", reg(coord, name=nm("Index"), mobile=mob(1)), 409, lambda j: j["code"] == "duplicate_beneficiary")
    r = reg(coord, name=nm("Index").upper(), mobile=mob(1)); note("same name in CAPITALS + same mobile ->", r.status_code)
    ex("consent No -> 422", reg(coord, name=nm("Noconsent"), mobile=mob(9), consent_given=False), 422)
    ex("Tamil name accepted (register.html allows it)", reg(coord, name="கவிதா செல்வம்", mobile=mob(10)), 201, lambda j: j["name"] == "கவிதா செல்வம்")
    ex("Hindi name accepted (register.html allows it)", reg(coord, name="सुनीता देवी", mobile=mob(11)), 201, lambda j: j["name"] == "सुनीता देवी")
    ex("name with apostrophe and hyphen accepted", reg(coord, name=f"D'Souza Mary-Ann {L}", mobile=mob(12)), 201)
    ex("name with digits -> 422", reg(coord, name="Ravi 123", mobile=mob(13)), 422)
    ex("name <script> -> 422", reg(coord, name="<script>alert(1)</script>", mobile=mob(13)), 422)
    ex("mobile starting with 5 -> 422", reg(coord, name=nm("Badmob"), mobile="5123456789"), 422)
    ex("age 121 -> 422", reg(coord, name=nm("Old"), mobile=mob(14), age=121), 422)
    ex("facility of another state -> 404", reg(coord, name=nm("Otherstate"), mobile=mob(15), facility_id=DL_FAC[0]), 404)
    ex("empty facility (district with no facility on the form) -> 404", reg(coord, name=nm("Nofac"), mobile=mob(16), facility_id=""), 404)
    ex("Ni-kshay id with 5 digits -> 422", reg(coord, name=nm("Badnk"), mobile=mob(17), own_nikshay_id="12345"), 422)
    j = ex("PATCH own Ni-kshay id (beneficiary.html saveOwnNk)", coord.call("PATCH", f"/beneficiaries/{S['ben']}", json={"own_nikshay_id": "2026" + stamp}), 200, lambda j: j["own_nikshay_id"] == "2026" + stamp)
    ex("PATCH index patient on the no-index HHC (confirmIndex)", coord.call("PATCH", f"/beneficiaries/{S['minor']}", json={"index_patient": {"nikshay_id": "2026" + stamp, "name": "Qa Index Person"}}), 200, lambda j: j["index_patient"]["nikshay_id"])
    ex("PATCH index patient on HR -> 409", coord.call("PATCH", f"/beneficiaries/{S['hr']}", json={"index_patient": {"nikshay_id": "2026" + stamp, "name": "Qa Index Person"}}), 409)
    ex("free text (symptoms) with quotes, tags, emoji, Tamil, Hindi is stored and returned intact", coord.call("PATCH", f"/beneficiaries/{S['hr']}", json={"symptoms": NASTY}), 200, lambda j: j["symptoms"] == NASTY)
    ex("PATCH unknown status -> 422", coord.call("PATCH", f"/beneficiaries/{S['hr']}", json={"status": "Bogus"}), 422)
    d = coord.data("beneficiaries")
    row = {b["id"]: b for b in d["beneficiaries"]}
    check("/web/data shows the no-WhatsApp person with whatsapp ''", row[S["nowa"]]["whatsapp"] == "", row[S["nowa"]])
    check("/web/data returns the nasty symptoms text intact", row[S["hr"]]["symptoms"] == NASTY)
    ex("GET profile + timeline", coord.call("GET", f"/beneficiaries/{S['ben']}/timeline"), 200, lambda j: j[0]["kind"])


def masters():
    fac = next((f for f in D0["facilities"] if f["name"].startswith("QA Temp")), None)
    if not fac:
        j = ex("add facility (masters.html body)", adm.call("POST", "/facilities", json={"name": "QA Temp Facility " + NASTY[3:30], "facility_type": "Satellite", "district_id": next(f["district"] for f in D0["facilities"] if f["id"] == "F01"), "coordinator_name": None}), 201, lambda j: j["name"] and j["facility_id"])
        S["fac"] = j["facility_id"]
    else:
        S["fac"] = fac["id"]; ex("switch QA Temp facility on again", adm.call("PATCH", f"/facilities/{S['fac']}", json={"is_active": True}), 200)
    ex("facility: name of 1 letter -> 422", adm.call("POST", "/facilities", json={"name": "Q", "facility_type": "Apex", "district_id": "x"}), 422)
    ex("facility: unknown district -> 404", adm.call("POST", "/facilities", json={"name": "QA Temp Nowhere", "facility_type": "Apex", "district_id": "NOPE", "coordinator_name": None}), 404)
    ex("switch facility off (setActive)", adm.call("PATCH", f"/facilities/{S['fac']}", json={"is_active": False}), 200, lambda j: j["is_active"] is False)
    r = reg(adm, name=nm("Offfac"), mobile=mob(30), facility_id=S["fac"])
    check("registering at a switched-off facility is refused", r.status_code in (404, 409, 422), f"{r.status_code} {r.text[:120]}")
    lab = next((l for l in D0["labs"] if l["name"].startswith("QA Temp")), None)
    tn_d = next(f["district"] for f in D0["facilities"] if f["id"] == "F01")
    if not lab:
        j = ex("add lab (masters.html body)", adm.call("POST", "/labs", json={"name": "QA Temp Lab O'Test", "lab_kind": "Standalone", "district_id": tn_d, "phone": None, "tests": ["CXR", "IGRA"]}), 201, lambda j: j["name"] and j["lab_id"])
        S["lab"] = j["lab_id"]
    else:
        S["lab"] = lab["id"]; ex("switch QA Temp lab on again", adm.call("PATCH", f"/labs/{S['lab']}", json={"is_active": True}), 200)
    ex("lab with no tests -> 422", adm.call("POST", "/labs", json={"name": "QA Temp X", "lab_kind": "Standalone", "district_id": tn_d, "phone": None, "tests": []}), 422)
    ex("lab phone of 5 digits -> 422", adm.call("POST", "/labs", json={"name": "QA Temp X", "lab_kind": "Standalone", "district_id": tn_d, "phone": "12345", "tests": ["CXR"]}), 422)
    ex("toggle lab test on (toggleLabTest)", adm.call("PUT", f"/labs/{S['lab']}/tests/CXR", json={"doing_now": True}), 200, lambda j: "unused_vouchers_at_this_lab" in j)
    ex("toggle a test the lab is not registered for -> 404", adm.call("PUT", f"/labs/{S['lab']}/tests/TST", json={"doing_now": True}), 404)


def vouchers():
    b = S["ben"]
    issue = lambda items, w=coord, ben=b, ch="WhatsApp": w.call("POST", f"/beneficiaries/{ben}/vouchers", json={"items": items, "channel": ch})
    j = ex("issue CXR@L01 + IGRA@L02 (confirmVouchers body)", issue([{"test_id": "CXR", "lab_id": "L01"}, {"test_id": "IGRA", "lab_id": "L02"}]), 201, lambda j: len(j["vouchers"]) == 2 and all(v["voucher_id"] for v in j["vouchers"]))
    S["cxr"], S["igra"] = [v["voucher_id"] for v in j["vouchers"]]
    d = coord.data("beneficiaries,vouchers"); rows = {v["id"]: v for v in d["vouchers"]}
    check("new vouchers are in /web/data with validTill, lab, channel, qr (what voucherCard reads)", all(rows[S[k]]["validTill"] and rows[S[k]]["lab"] and rows[S[k]]["channel"] for k in ("cxr", "igra")))
    check("beneficiary moved from Enrolled to Testing", next(x for x in d["beneficiaries"] if x["id"] == b)["status"] == "Testing")
    ex("second active voucher for the same test -> 409", issue([{"test_id": "CXR", "lab_id": "L01"}]), 409, lambda j: j["code"] == "active_voucher_exists")
    ex("same test twice in one request -> 422", issue([{"test_id": "TST", "lab_id": "L01"}, {"test_id": "TST", "lab_id": "L01"}]), 422)
    ex("unknown test -> 404", issue([{"test_id": "XXX", "lab_id": "L01"}]), 404)
    ex("no items -> 422", issue([]), 422)
    notreg = next(((l["id"], t["id"]) for l in D0["labs"] if lab_state(l) == "TN" and l["active"] for t in D0["tests"] if t["id"] not in l["tests"] and t["id"] not in ("CXR", "IGRA")), None)
    if notreg: ex(f"lab not registered for the test ({notreg}) -> 409 lab_not_registered", issue([{"test_id": notreg[1], "lab_id": notreg[0]}]), 409, lambda j: j["code"] == "lab_not_registered")
    dl_lab = next(l for l in D0["labs"] if lab_state(l) == "DL" and "TST" in l["tests"] or lab_state(l) == "DL")
    t_dl = next(t for t in dl_lab["tests"] if t not in ("CXR", "IGRA")) if any(t not in ("CXR", "IGRA") for t in dl_lab["tests"]) else None
    if t_dl: ex("lab in another state -> 409 lab_other_state", issue([{"test_id": t_dl, "lab_id": dl_lab["id"]}]), 409, lambda j: j["code"] in ("lab_other_state", "lab_stopped_test"))
    if "lab" in S:
        ex("switch CXR off at the QA lab", adm.call("PUT", f"/labs/{S['lab']}/tests/CXR", json={"doing_now": False}), 200)
        ex("issue to a lab that has switched the test off -> 409 lab_stopped_test", issue([{"test_id": "CXR", "lab_id": S["lab"]}], ben=S["hr"]), 409, lambda j: j["code"] == "lab_stopped_test")
        ex("change-lab to a lab that switched the test off -> 409", coord.call("POST", f"/vouchers/{S['cxr']}/change-lab", json={"lab_id": S["lab"]}), 409)
        d2 = coord.data("")
        check("/web/data labOff lists the switched-off test (what labsFor uses to hide the lab)", "CXR" in d2["labOff"].get(S["lab"], []), d2["labOff"])
        ex("change-lab IGRA voucher to the QA lab (saveLabChange body)", coord.call("POST", f"/vouchers/{S['igra']}/change-lab", json={"lab_id": S["lab"]}), 200, lambda j: j["lab"]["lab_id"] == S["lab"])
        ex("change-lab to the same lab -> 409", coord.call("POST", f"/vouchers/{S['igra']}/change-lab", json={"lab_id": S["lab"]}), 409)
        ex("switch the QA lab off", adm.call("PATCH", f"/labs/{S['lab']}", json={"is_active": False}), 200, lambda j: j["is_active"] is False)
        ex("issue to a switched-off lab -> 404", issue([{"test_id": "IGRA", "lab_id": S["lab"]}], ben=S["hr"]), 404)
        v = coord.call("GET", f"/vouchers/{S['igra']}").json()
        note("IGRA voucher now sits at the switched-off QA lab:", v["status"], v["lab"]["lab_id"], "lab_stopped_test flag:", v["lab_stopped_test"])
        al = coord.call("GET", "/alerts").json()
        check("an unused voucher stranded at a switched-off (inactive) lab raises an alert", any(i["ref_id"] == S["igra"] and i["title"].startswith("Change lab") for i in al["items"]), [i["title"] for i in al["items"] if i["ref_id"] == S["igra"]])
        ex("move the IGRA voucher back to L02", coord.call("POST", f"/vouchers/{S['igra']}/change-lab", json={"lab_id": "L02"}), 200)
    ex("resend (empty body as api() sends '{}')", coord.call("POST", f"/vouchers/{S['cxr']}/resend", json={}), 200, lambda j: j["messages_queued"] == 1)
    r = coord.call("GET", f"/vouchers/{S['cxr']}/qr"); check("QR svg served, not cacheable", r.status_code == 200 and b"<svg" in r.content and "no-store" in r.headers.get("cache-control", ""), r.headers.get("cache-control"))
    ex("cancel (doCancelVoucher body)", coord.call("POST", f"/vouchers/{S['cxr']}/cancel", json={"reason": "Cancelled from the MIS"}), 200, lambda j: j["status"] == "Cancelled")
    ex("cancel twice -> 409", coord.call("POST", f"/vouchers/{S['cxr']}/cancel", json={"reason": "Cancelled from the MIS"}), 409)
    ex("resend a cancelled voucher -> 409", coord.call("POST", f"/vouchers/{S['cxr']}/resend", json={}), 409)
    ex("new CXR voucher after the cancel", issue([{"test_id": "CXR", "lab_id": "L01"}], ch="SMS"), 201, lambda j: j["vouchers"][0]["channel"] == "SMS")
    j = ex("voucher for the person with no WhatsApp, sent as the page sends it (WhatsApp)", issue([{"test_id": "CXR", "lab_id": "L01"}], ben=S["nowa"]), 201)
    m = coord.call("GET", f"/messages?beneficiary={S['nowa']}").json()["items"]
    check("message to a person registered as 'No WhatsApp - send by SMS' is queued on SMS", m and m[0]["channel"] == "SMS", [x["channel"] for x in m])
    ex("cancel reason with nasty text stored intact", coord.call("POST", f"/vouchers/{j['vouchers'][0]['voucher_id']}/cancel", json={"reason": NASTY}), 200, lambda j: j["cancelled_reason"] == NASTY)


def tpt():
    b = S["minor"]
    body = {"regimen_id": "3HP", "start_date": (TODAY - timedelta(days=15)).isoformat(), "doctor_id": TN_DOC[0]["id"], "prescription_id": None}
    j = ex("start TPT (confirmTpt body), 15 days back", coord.call("POST", f"/beneficiaries/{b}/tpt", json=body), 201, lambda j: len(j["doses"]) == 12 and j["course_id"])
    c = S["course"] = j["course_id"]
    ex("start TPT twice -> 409", coord.call("POST", f"/beneficiaries/{b}/tpt", json=body), 409)
    ex("start TPT 40 days ahead -> 422", coord.call("POST", f"/beneficiaries/{S['hr']}/tpt", json={**body, "start_date": (TODAY + timedelta(days=40)).isoformat()}), 422)
    ex("start TPT with another state's doctor -> 404", coord.call("POST", f"/beneficiaries/{S['hr']}/tpt", json={**body, "doctor_id": DL_DOC[0]["id"]}), 404)
    ex("start TPT unknown regimen -> 404", coord.call("POST", f"/beneficiaries/{S['hr']}/tpt", json={**body, "regimen_id": "1HP"}), 404)
    row = next(t for t in coord.data("beneficiaries,tpt")["tpt"] if t["id"] == c)
    due = [x for x in row["doses"] if x["state"] == "due"]
    check("/web/data course has doses with i, n, date, state; 3 are due", len(due) == 3 and all(k in due[0] for k in ("i", "n", "date", "state")), row["doses"][:4])
    ex("record dose (markDose body: latest due, Taken, Call)", coord.call("POST", f"/tpt/{c}/doses", json={"dose_no": due[-1]["n"], "status": "Taken", "reported_via": "Call"}), 200, lambda j: j["adherence"]["taken"] == 1)
    ex("record a dose not yet due -> 409", coord.call("POST", f"/tpt/{c}/doses", json={"dose_no": 12, "status": "Taken", "reported_via": "Call"}), 409)
    ex("record dose 99 -> 404", coord.call("POST", f"/tpt/{c}/doses", json={"dose_no": 99, "status": "Taken", "reported_via": "Call"}), 404)
    ex("record Missed with nasty reason", coord.call("POST", f"/tpt/{c}/doses", json={"dose_no": 1, "status": "Missed", "reported_via": "Call", "reason_not_taken": NASTY[:120]}), 200)
    ex("outcome end date before start -> 422", coord.call("PATCH", f"/tpt/{c}", json={"status": "LTFU", "end_date": "2020-01-01"}), 422)
    ex("outcome 'Died' / 'Treatment failed' etc. as the page sends them: status Stopped", coord.call("PATCH", f"/tpt/{c}", json={"status": "Stopped"}), 200, lambda j: j["status"] == "Stopped" and j["end_date"])
    st = next(x for x in coord.data("beneficiaries")["beneficiaries"] if x["id"] == b)["status"]
    check("after the course is Stopped the beneficiary no longer shows status 'On TPT'", st != "On TPT", st)
    j = ex("a new course can start after a Stopped one (server allows)", coord.call("POST", f"/beneficiaries/{b}/tpt", json={**body, "regimen_id": "6H", "start_date": TODAY.isoformat()}), 201); S["course2"] = j["course_id"]
    r = coord.call("PATCH", f"/tpt/{c}", json={"status": "On treatment"})
    check("re-opening the old course while another is running is refused (else two courses 'On treatment')", r.status_code == 409, f"{r.status_code}")
    rows = [t for t in coord.data("beneficiaries,tpt")["tpt"] if t["ben"] == b]
    note("courses now for this person in /web/data order (tptOf() takes the first):", [(t["id"], t["regimen"], t["status"]) for t in rows])
    if r.status_code == 200: coord.call("PATCH", f"/tpt/{c}", json={"status": "Stopped"})


def consults():
    b, doc = S["ben"], TN_DOC[0]
    j = ex("request consultation (saveNewConsult body)", coord.call("POST", "/consults", json={"beneficiary_id": b, "doctor_id": doc["id"], "reason": "Pre-TPT counselling"}), 201, lambda j: j["consult_id"] and j["status"] == "Awaiting doctor")
    c = S["consult"] = j["consult_id"]; P = lambda body, w=coord, cid=None: w.call("PATCH", f"/consults/{cid or c}", json=body)
    ex("second open consultation -> 409", coord.call("POST", "/consults", json={"beneficiary_id": b, "doctor_id": doc["id"], "reason": "Other"}), 409)
    ex("doctor of another state -> 404", coord.call("POST", "/consults", json={"beneficiary_id": S["hr"], "doctor_id": DL_DOC[0]["id"], "reason": "Other"}), 404)
    t1, t2 = NOW_IST + timedelta(days=1, hours=1), NOW_IST + timedelta(days=2)
    ex("complete before it is scheduled -> 409", P({"action": "complete", "duration_min": 11, "summary": "x"}), 409)
    ex("doctor times entered by the coordinator (saveManualSlots body)", P({"action": "doctor_times", "slots": [iso(t1), iso(t2)], "manual": True, "note": "Doctor told me by phone"}), 200, lambda j: j["status"] == "Awaiting patient" and len(j["slots"]) == 2)
    row = next(x for x in coord.data("beneficiaries,consults")["consults"] if x["id"] == c)
    check("/web/data slots come back as the same wall-clock 'YYYY-MM-DD HH:MM' the page sent", row["slots"] == [t1.strftime("%Y-%m-%d %H:%M"), t2.strftime("%Y-%m-%d %H:%M")], row["slots"])
    ex("confirm a time that was not offered, not manual -> 409", P({"action": "confirm", "slot": iso(t1 + timedelta(hours=3))}), 409)
    ex("confirm an offered time (saveManualConfirm body)", P({"action": "confirm", "slot": iso(t1), "manual": True, "note": "Beneficiary agreed by phone"}), 200, lambda j: j["status"] == "Scheduled" and j["meet_link"] and j["scheduled_at"])
    ex("remind (resendLink)", P({"action": "remind"}), 200)
    ex("reschedule to a set time (saveReschedule body)", P({"action": "reschedule", "slot": iso(t2), "note": NASTY[:150]}), 200, lambda j: j["status"] == "Scheduled")
    if len(TN_DOC) > 1:
        ex("change doctor (saveDoctor body)", P({"action": "change_doctor", "doctor_id": TN_DOC[1]["id"]}), 200, lambda j: j["status"] == "Awaiting doctor" and j["doctor"]["doctor_id"] == TN_DOC[1]["id"])
        ex("change to the same doctor -> 409", P({"action": "change_doctor", "doctor_id": TN_DOC[1]["id"]}), 409)
    ex("change to another state's doctor -> 404", P({"action": "change_doctor", "doctor_id": DL_DOC[0]["id"]}), 404)
    past = NOW_IST - timedelta(hours=2)
    r = P({"action": "confirm", "slot": iso(past), "manual": True, "note": "QA: time 2 hours ago (India time)"})
    check("a consultation time 2 hours in the PAST (India time, as the page sends it) is refused", r.status_code == 422, f"{r.status_code} status={r.json().get('status')} scheduled_at={r.json().get('scheduled_at')}")
    if r.status_code != 200: ex("confirm manually for tomorrow", P({"action": "confirm", "slot": iso(t1), "manual": True, "note": "x"}), 200)
    r = P({"action": "reschedule", "slot": "9999-12-31T23:59:00", "note": "QA far future"}); check("year-9999 time does not give a server error", r.status_code < 500, r.status_code)
    r = P({"action": "confirm", "slot": "9999-12-31T23:59:00", "manual": True}); check("confirm with year-9999 time does not give a server error", r.status_code < 500, r.status_code)
    P({"action": "reschedule", "slot": iso(t1), "note": "back to a sane time"})
    ex("note longer than 200 -> 422", P({"action": "remind", "note": "x" * 201}), 422)
    ex("unknown action -> 422", P({"action": "explode"}), 422)
    summ = "Counselled – agreed to start TPT. " + NASTY
    ex("complete (saveComplete body)", P({"action": "complete", "duration_min": 11, "summary": summ}), 200, lambda j: j["status"] == "Completed" and j["summary"] == summ)
    ex("any step after completion -> 409", P({"action": "remind"}), 409)
    rx = {"regimen_id": "3HP", "weight_kg": 58, "medicines": [["Isoniazid + Rifapentine FDC 300/300 mg", "3 tablets (900/900 mg)", "Once a week", "12 weeks"]], "advice": ["Avoid alcohol during treatment"], "note": NASTY}
    r = coord.call("POST", f"/consults/{c}/prescription", json={**rx, "regimen_id": "none"})
    check("e-prescription with 'No TPT - advice only' (page sends regimen_id 'none') is accepted", r.status_code == 201, f"{r.status_code} {r.text[:120]}")
    if r.status_code != 201:
        r2 = coord.call("POST", f"/consults/{c}/prescription", json={**rx, "weight_kg": 58.25}); note("weight 58.25 (number input has no step) ->", r2.status_code, r2.text[:150])
        j = ex("e-prescription (saveRx body)", coord.call("POST", f"/consults/{c}/prescription", json=rx) if r2.status_code != 201 else r2, 201, lambda j: j["rx_no"] and j["prescription_id"])
    else: j = r.json()
    S["rx"] = j["prescription_id"]
    ex("'Edit' on a signed prescription posts again -> 409 (there is no update call)", coord.call("POST", f"/consults/{c}/prescription", json=rx), 409)
    row = next(x for x in coord.data("beneficiaries,consults")["consults"] if x["id"] == c)
    check("/web/data consult has rx {id,no,regimen,weight,signedBy,signedAt,meds,advice,note} and note intact", row["rx"] and row["rx"]["id"] == S["rx"] and row["rx"]["note"] == NASTY and row["rx"]["signedBy"] and row["summary"] == summ, row["rx"])
    ev = row["timeline"][-1]["at"]; gap = (NOW_IST - datetime.strptime(ev, "%Y-%m-%d %H:%M")).total_seconds() / 3600
    check("timeline time of a step done just now is India time (pages show it as is, next to India-time slots)", abs(gap) < 0.5, f"timeline says {ev}; India time now {NOW_IST:%Y-%m-%d %H:%M}; off by {gap:.1f} h")
    r = coord.call("GET", f"/prescriptions/{S['rx']}/pdf"); check("prescription PDF", r.status_code == 200 and r.content.startswith(b"%PDF") and "no-store" in r.headers.get("cache-control", ""), r.status_code)
    # non-atomic 'already agreed a time' path + cancel
    j = ex("request for another person", coord.call("POST", "/consults", json={"beneficiary_id": S["hr"], "doctor_id": doc["id"], "reason": "Other"}), 201); c2 = S["consult2"] = j["consult_id"]
    r = P({"action": "confirm", "slot": iso(NOW_IST - timedelta(days=2)), "manual": True, "note": "Time agreed with doctor and beneficiary by phone"}, cid=c2)
    left = coord.call("GET", f"/consults/{c2}").json()
    note(f"'already agreed a time' with a past date: PATCH -> {r.status_code}; the request stays as '{left['status']}' and the doctor was messaged: {[e['text'] for e in left['timeline']][-1]!r}")
    ex("cancel (saveCancel body)", P({"action": "cancel", "note": "Duplicate request"}, cid=c2), 200, lambda j: j["status"] == "Cancelled")
    ex("no-show on a cancelled one -> 409", P({"action": "no_show"}, cid=c2), 409)


def calls():
    b = S["ben"]
    j = ex("record a call with follow-up (saveCall body)", coord.call("POST", "/calls", json={"beneficiary_id": b, "reason": "Follow-up", "outcome": "Connected", "duration_secs": 180, "notes": NASTY, "follow_up_on": (TODAY + timedelta(days=1)).isoformat()}), 201,
           lambda j: j["call_id"] and j["follow_up_on"] and j["notes"] == NASTY)
    S["call"] = j["call_id"]; note("is_recorded on a call typed in by hand:", j["is_recorded"])
    ex("not connected but with a duration -> 422", coord.call("POST", "/calls", json={"beneficiary_id": b, "reason": "Follow-up", "outcome": "Busy", "duration_secs": 60, "notes": None, "follow_up_on": None}), 422)
    ex("outcome not on the list -> 422", coord.call("POST", "/calls", json={"beneficiary_id": b, "reason": "Follow-up", "outcome": "Wrong number", "duration_secs": 0}), 422)
    d = coord.data("beneficiaries,calls,tasks")
    row = next(x for x in d["calls"] if x["id"] == S["call"])
    gap = (NOW_IST - datetime.strptime(row["when"], "%Y-%m-%d %H:%M")).total_seconds() / 3600
    check("call time shown by the pages (DATA.calls.when) is India time", abs(gap) < 0.5, f"when={row['when']} India now={NOW_IST:%Y-%m-%d %H:%M} off by {gap:.1f} h")
    check("call row has what callCard reads (by, kind, secs, outcome, recorded, notes, followUp)", row["by"] and row["kind"] == "voice" and row["secs"] == 180 and row["notes"] == NASTY and row["followUp"])
    t = [x for x in d["tasks"] if x["refType"] == "call" and x["ref"] == S["call"]]
    check("the follow-up created a task in /web/data.tasks", len(t) == 1 and t[0]["kind"] == "Follow-up call", t)
    if t:
        S["task"] = t[0]["id"]
        ex("mark the task done (no page does this)", coord.call("PATCH", f"/tasks/{S['task']}", json={"status": "Done"}), 200, lambda j: j["status"] == "Done")
    ex("add a manual task (no page does this)", coord.call("POST", "/tasks", json={"beneficiary_id": b, "title": "QA task " + NASTY, "due_on": TODAY.isoformat()}), 201, lambda j: j["title"].endswith(NASTY))
    ex("task for another state's beneficiary -> 404", coord.call("POST", "/tasks", json={"beneficiary_id": next(x["id"] for x in D0["beneficiaries"] if x["facility"] in DL_FAC), "title": "QA task", "due_on": TODAY.isoformat()}), 404)
    r = coord.call("POST", "/calls", json={"beneficiary_id": S["hr"], "reason": "QA O'Neil \"x\"", "outcome": "No answer", "duration_secs": 0, "notes": None, "follow_up_on": TODAY.isoformat()})
    check("a call reason outside the page's list (with ' and \") is refused by the server", r.status_code == 422, f"{r.status_code} stored reason={r.json().get('reason')!r}")
    if r.status_code == 201:   # take it off the 'Suggested calls' list again: the list uses the latest call per person
        coord.call("POST", "/calls", json={"beneficiary_id": S["hr"], "reason": "Follow-up", "outcome": "No answer", "duration_secs": 0, "notes": "QA: supersedes the call above", "follow_up_on": None})
    ex("dial -> 202 not_connected", coord.call("POST", "/calls/dial", json={"beneficiary_id": b, "reason": "Follow-up"}), 202)


def imports():
    r = coord.call("GET", "/imports/template"); head = r.text.lstrip("﻿").splitlines()[0]
    check("template downloads as CSV with attachment name", r.status_code == 200 and "text/csv" in r.headers["content-type"] and "attachment" in r.headers.get("content-disposition", ""), r.headers)
    rows = [head,
            f"Qaimp Good {L},34,F,{mob(50)},Tamil,HHC,Qa Index Person,2026{stamp},,F01,Yes,",
            f"Qaimp Hr {L},61,m,{mob(51)},Tamil,hr,,,Diabetes,F01,yes,",
            f"கவிதா {L},29,F,{mob(52)},Tamil,HHC,,,,F01,Yes,",
            f"Qaimp Badmobile {L},30,F,12345,Tamil,HHC,,,,F01,Yes,",
            f"Qaimp Nofac {L},30,F,{mob(53)},Tamil,HHC,,,,F99,Yes,",
            f"Qaimp Otherstate {L},30,F,{mob(54)},Hindi,HHC,,,,{DL_FAC[0]},Yes,",
            f"Qaimp Good {L},34,F,{mob(50)},Tamil,HHC,,,,F01,Yes,",
            f"Qaimp Noconsent {L},30,F,{mob(55)},Tamil,HHC,,,,F01,No,",
            f"Qaimp Hrindex {L},30,F,{mob(56)},Tamil,HR,Some One,202612345,,F01,Yes,",
            f"Qaimp Badcond {L},30,F,{mob(57)},Tamil,HR,,,Nonsense,F01,Yes,",
            f"=cmd|' /C calc'!A0,30,F,{mob(58)},Tamil,HHC,,,,F01,Yes,",
            f"Qaimp Minor {L},9,F,{mob(59)},Tamil,HHC,,,,F01,Yes,Qa Guardian",
            f"Qaimp Offfac {L},30,F,{mob(60)},Tamil,HHC,,,,{S.get('fac', 'F98')},Yes,",
            f"{nm('Index')},41,F,{mob(1)},Tamil,HHC,,,,F01,Yes,"]
    up = lambda text, w=coord, name="qa.csv": w.call("POST", "/imports", files={"file": (name, text if isinstance(text, bytes) else text.encode("utf-8-sig"), "text/csv")})
    j = ex("upload: good and bad rows are told apart (validate() reads import_id, rows_total, rows_ready, rows_with_issues, rows[].issues)", up("\r\n".join(rows)), 201,
           lambda j: j["import_id"] and j["rows_total"] == 14 and j["rows_ready"] + j["rows_with_issues"] == 14 and all({"row", "name", "age", "gender", "mobile", "type", "facility", "issues"} <= set(x) for x in j["rows"]))
    S["imp"] = j["import_id"]
    for x in j["rows"]: print("      row", x["row"], "|", x["name"][:22], "|", "; ".join(x["issues"]) or "READY")
    ready = [x["row"] for x in j["rows"] if not x["issues"]]
    check("exactly the 4 good rows are ready (2,3,4,13)", ready == [2, 3, 4, 13], ready)
    ex("another user cannot import this file -> 404", dl.call("POST", f"/imports/{S['imp']}/commit", json={}), 404)
    r = dl.call("GET", f"/imports/{S['imp']}/errors"); check("another user cannot download its error rows -> 404", r.status_code == 404, r.status_code)
    j = ex("commit (doImport reads imported, beneficiary_ids)", coord.call("POST", f"/imports/{S['imp']}/commit", json={}), 200, lambda j: j["imported"] == len(ready) and len(j["beneficiary_ids"]) == len(ready))
    ex("commit twice -> 409", coord.call("POST", f"/imports/{S['imp']}/commit", json={}), 409)
    r = coord.call("GET", f"/imports/{S['imp']}/errors"); lines = r.text.lstrip("﻿").splitlines()
    check("error rows CSV: one line per bad row, formula cell made safe", r.status_code == 200 and len(lines) == 1 + 14 - len(ready) and "'=cmd" in r.text, f"{r.status_code} lines={len(lines)}")
    if j and j.get("beneficiary_ids"):
        p = coord.call("GET", f"/beneficiaries/{j['beneficiary_ids'][-1]}").json()
        check("imported minor has guardian consent with the guardian's name", p["consent"][0]["given_by"] == "Guardian" and p["consent"][0]["guardian_name"] == "Qa Guardian", p["consent"])
    ex("file with a different header -> 422 bad_template", up("Name,Age\r\nA,1"), 422, lambda j: j["code"] == "bad_template")
    ex("header only -> 422 empty_file", up(head), 422)
    ex("binary file -> 422", up(b"\xff\xd8\xff\xe0" + b"\x00\x81" * 300), 422)
    r = up(head + f"\r\nQaimp Sup {L},²,F,{mob(61)},Tamil,HHC,,,,F01,Yes,"); check("age typed as '²' does not give a server error", r.status_code < 500, r.status_code)
    r = up(head + f"\r\nQaimp Quote {L},30,F,{mob(62)},Tamil,HHC,,,,F01,Yes,\r\n\"unclosed quote,30,F"); check("damaged CSV (unclosed quote) does not give a server error", r.status_code < 500, r.status_code)


def users_templates():
    cur = next((u for u in D0["users"] if u["username"].startswith("qa.temp")), None)
    if cur: uid = cur["id"]; ex("switch existing qa.temp user on", adm.call("PATCH", f"/users/{uid}", json={"status": "Active"}), 200)
    else:
        j = ex("add user (saveUser body); temporary password returned once", adm.call("POST", "/users", json={"name": "Qa Temp User", "mobile": None, "organisation": "QA", "scope_state_id": "TN", "lab_id": None, "username": "qa.temp" + stamp, "role": "Program User"}), 201,
               lambda j: j["username"] and len(j["temporary_password"]) >= 10 and j["status"] == "Invited" and j["must_change_password"])
        uid = j["user_id"]
        ex("same username again -> 409", adm.call("POST", "/users", json={"name": "Qa Temp User", "mobile": None, "organisation": None, "scope_state_id": None, "lab_id": None, "username": "qa.temp" + stamp, "role": "Program User"}), 409)
    ex("Lab User without a lab -> 422", adm.call("POST", "/users", json={"name": "Qa X", "mobile": None, "organisation": None, "scope_state_id": None, "lab_id": "", "username": "qa.tempx" + stamp, "role": "Lab User"}), 422)
    ex("username with capitals -> 422", adm.call("POST", "/users", json={"name": "Qa X", "username": "QA.Temp", "role": "Program User"}), 422)
    ex("edit user (saveUser PATCH body)", adm.call("PATCH", f"/users/{uid}", json={"name": "Qa Temp User " + NASTY[3:40], "mobile": None, "organisation": "QA team", "scope_state_id": "DL", "lab_id": None}), 200, lambda j: j["scope_state_id"] == "DL" and j["organisation"] == "QA team")
    ex("edit: unknown state -> 404", adm.call("PATCH", f"/users/{uid}", json={"name": "Qa Temp User", "mobile": None, "organisation": None, "scope_state_id": "ZZ", "lab_id": None}), 404)
    ex("reset password (reply has username, temporary_password)", adm.call("POST", f"/users/{uid}/reset-password", json={}), 200, lambda j: j["username"] and j["temporary_password"])
    ex("switch the account off (setUserStatus)", adm.call("PATCH", f"/users/{uid}", json={"status": "Inactive"}), 200, lambda j: j["status"] == "Inactive")
    u = next(x for x in adm.data("users")["users"] if x["id"] == uid)
    check("/web/data.users row has what users.html reads; scope label follows the edit", u["status"] == "Inactive" and u["scope"] == "Delhi" and u["mobile"] == "" and u["last"], u)
    tid = next((t["id"] for t in D0["templates"] if t["id"].startswith("qa_tmp_")), None)
    body = "Dear {{name}}, QA <b>bold</b> <img src=x onerror=1> " + NASTY
    if not tid:
        tid = "qa_tmp_" + stamp
        ex("add template (saveTemplate body)", adm.call("POST", "/templates", json={"template_id": tid, "name": "QA temp template", "category": "Utility", "languages": "English, <i>Tamil</i>", "body": body}), 201, lambda j: j["template_id"] == tid and j["approval_status"] == "Pending approval" and j["body"] == body)
    ex("same template id -> 409", adm.call("POST", "/templates", json={"template_id": tid, "name": "QA temp template", "category": "Utility", "languages": None, "body": "abc"}), 409)
    ex("unknown category -> 422", adm.call("POST", "/templates", json={"template_id": "qa_tmp_x", "name": "QA temp", "category": "Marketing", "languages": None, "body": "abc"}), 422)
    ex("template id with capitals -> 422", adm.call("POST", "/templates", json={"template_id": "QA_TMP", "name": "QA temp", "category": "Utility", "body": "abc"}), 422)
    r = adm.call("PATCH", f"/templates/{tid}", json={"buttons": "Yes, No"})
    t = next(x for x in adm.data("templates")["templates"] if x["id"] == tid)
    check("template buttons saved as plain text still reach the page as a list (templates.html calls t.buttons.map)", isinstance(t["buttons"], list), f"PATCH {r.status_code}; /web/data buttons={t['buttons']!r}")
    adm.call("PATCH", f"/templates/{tid}", json={"buttons": "[]"})
    r = adm.call("PATCH", f"/templates/{tid}", json={"buttons": "{\"a\": 1}"}); t = next(x for x in adm.data("templates")["templates"] if x["id"] == tid)
    check("template buttons saved as a JSON object still reach the page as a list", isinstance(t["buttons"], list), f"PATCH {r.status_code}; buttons={t['buttons']!r}")
    ex("put the QA template's buttons back to a list", adm.call("PATCH", f"/templates/{tid}", json={"buttons": "[\"OK\"]"}), 200)
    ex("settings read (Super Admin)", adm.call("GET", "/settings"), 200, lambda j: j["voucherValidityDays"])
    r = adm.call("GET", "/activity?size=5"); ex("activity log pages", r, 200, lambda j: j["total"] > 5 and {"at", "user", "action", "detail"} <= set(j["items"][0]))
    r = adm.call("GET", "/activity?format=csv&from=" + TODAY.isoformat()); check("activity CSV", r.status_code == 200 and "text/csv" in r.headers["content-type"], r.status_code)
    acts = {a["action"] for a in adm.data("activity")["activity"][:400]}
    check("today's QA actions are in the activity log (registration, voucher, TPT, consult, call, masters, users, settings)", {"Registration", "Voucher", "TPT", "Teleconsultation", "Call", "Master tables", "User management", "Settings"} <= acts, acts)


def scope():
    b, dl_ben = S["ben"], next(x["id"] for x in D0["beneficiaries"] if x["facility"] in DL_FAC)
    tn = coord.data("beneficiaries,vouchers,tpt,consults,calls,tasks")
    res = next((v for v in tn["vouchers"] if v["resultId"]), None); att = next((f["id"] for v in tn["vouchers"] for f in v["files"]), None)
    G = lambda p: dl.call("GET", p).status_code
    got = {"profile": G(f"/beneficiaries/{b}"), "timeline": G(f"/beneficiaries/{b}/timeline"), "voucher": G(f"/vouchers/{S['igra']}"), "qr": G(f"/vouchers/{S['igra']}/qr"), "consult": G(f"/consults/{S['consult']}"),
           "rx pdf": G(f"/prescriptions/{S['rx']}/pdf"), "course": G(f"/tpt/{S['course']}"), "doses": G(f"/tpt/{S['course']}/doses")}
    if res: got |= {"result": G(f"/results/{res['resultId']}"), "result pdf": G(f"/results/{res['resultId']}/report.pdf")}
    if att: got["attachment"] = G(f"/attachments/{att}")
    check("Delhi user, direct ids of Tamil Nadu records: all 404", all(v == 404 for v in got.values()), got)
    W = lambda m, p, body: dl.call(m, p, json=body).status_code
    wr = {"patch ben": W("PATCH", f"/beneficiaries/{b}", {"own_nikshay_id": "999999"}), "issue": W("POST", f"/beneficiaries/{b}/vouchers", {"items": [{"test_id": "TST", "lab_id": "L01"}], "channel": "WhatsApp"}),
          "change-lab": W("POST", f"/vouchers/{S['igra']}/change-lab", {"lab_id": "L01"}), "cancel": W("POST", f"/vouchers/{S['igra']}/cancel", {"reason": "QA scope"}), "resend": W("POST", f"/vouchers/{S['igra']}/resend", {}),
          "start tpt": W("POST", f"/beneficiaries/{S['hr']}/tpt", {"regimen_id": "3HP"}), "dose": W("POST", f"/tpt/{S['course2']}/doses", {"dose_no": 1, "status": "Taken"}), "outcome": W("PATCH", f"/tpt/{S['course2']}", {"status": "Stopped"}),
          "consult": W("POST", "/consults", {"beneficiary_id": b, "doctor_id": DL_DOC[0]["id"], "reason": "Other"}), "consult step": W("PATCH", f"/consults/{S['consult2']}", {"action": "remind"}),
          "rx": W("POST", f"/consults/{S['consult']}/prescription", {"medicines": [["a", "b", "c", "d"]]}), "call": W("POST", "/calls", {"beneficiary_id": b, "reason": "Other", "outcome": "Busy"}),
          "dial": W("POST", "/calls/dial", {"beneficiary_id": b, "reason": "Other"}), "task": W("PATCH", f"/tasks/{S.get('task', 1)}", {"status": "Open"})}
    if res: wr["remind-lab"] = W("POST", f"/results/{res['resultId']}/remind-lab", {})
    check("Delhi user cannot change Tamil Nadu records: all 404", all(v == 404 for v in wr.values()), wr)
    lists = {p: dl.call("GET", p).json() for p in (f"/beneficiaries?facility=F01", f"/beneficiaries?state=TN", f"/beneficiaries?q={b}", f"/vouchers?beneficiary={b}", f"/vouchers?lab=L01", "/results?lab=L01", "/tpt?facility=F01", f"/consults?beneficiary={b}", f"/calls?beneficiary={b}", f"/messages?beneficiary={b}", "/tasks?mine=false")}
    check("Delhi user: list filters pointed at Tamil Nadu return nothing", all(v.get("total") == 0 for v in lists.values()), {k: v.get("total") for k, v in lists.items()})
    s = dl.call("GET", "/dashboard/summary?state=TN").json(); check("Delhi user: dashboard for state=TN is empty", s["cards"]["registered"] == 0 and s["cards"]["vouchers_issued"] == 0, s["cards"])
    r = dl.call("GET", "/beneficiaries?format=csv"); check("Delhi user: CSV export has no Tamil Nadu person", r.status_code == 200 and b not in r.text and "Chennai" not in r.text, r.status_code)
    r = dl.call("GET", "/dashboard/export"); check("Delhi user: dashboard export names no Tamil Nadu facility", r.status_code == 200 and not any(f["name"] in r.text for f in D0["facilities"] if f["id"] in TN_FAC), r.status_code)
    r1, r2, r3 = dl.call("GET", "/labs/available?test=CXR&facility=F01"), dl.call("GET", "/labs/L01/tests"), dl.call("GET", "/doctors?facility=F01")
    check("Delhi user: /labs/available for a Tamil Nadu facility is refused or empty", r1.status_code == 404 or r1.json() == [], f"{r1.status_code}: {len(r1.json())} labs with phone numbers")
    note("Delhi user: /labs/L01/tests ->", r2.status_code, "| /doctors?facility=F01 ->", r3.status_code, r3.json())
    al = dl.call("GET", "/alerts").json(); tn_ids = {x["id"] for x in tn["beneficiaries"]}
    check("Delhi user: no alert about a Tamil Nadu person", not any(i["beneficiary_id"] in tn_ids for i in al["items"]))
    adm_only = {"GET /users": coord.call("GET", "/users"), "POST /users": coord.call("POST", "/users", json={}), "PATCH /users/x": coord.call("PATCH", "/users/99999999", json={}), "reset": coord.call("POST", "/users/99999999/reset-password", json={}),
                "GET /activity": coord.call("GET", "/activity"), "activity csv": coord.call("GET", "/activity?format=csv"), "PUT /settings": coord.call("PUT", "/settings", json={"values": {}}), "POST /facilities": coord.call("POST", "/facilities", json={}),
                "PATCH /facilities": coord.call("PATCH", "/facilities/NOPE", json={}), "POST /labs": coord.call("POST", "/labs", json={}), "PATCH /labs": coord.call("PATCH", "/labs/NOPE", json={}), "PUT lab test": coord.call("PUT", "/labs/NOPE/tests/CXR", json={"doing_now": True}),
                "POST /doctors": coord.call("POST", "/doctors", json={}), "PATCH /doctors": coord.call("PATCH", "/doctors/NOPE", json={}), "POST /templates": coord.call("POST", "/templates", json={}), "PATCH /templates": coord.call("PATCH", "/templates/nope", json={}),
                "GET /devices": coord.call("GET", "/devices"), "DELETE /devices": coord.call("DELETE", "/devices/nope")}
    check("Program User on Super Admin endpoints: all 403", all(r.status_code == 403 for r in adm_only.values()), {k: r.status_code for k, r in adm_only.items() if r.status_code != 403})
    check("Program User may read /settings (used by nothing on the pages; values are not secret)", coord.call("GET", "/settings").status_code == 200)
    r = coord.c.post("/calls/dial", json={"beneficiary_id": b, "reason": "Other"}); check("a change without the CSRF header -> 403", r.status_code == 403, r.status_code)
    r = coord.c.post("/calls/dial", json={"beneficiary_id": b, "reason": "Other"}, headers={"X-CSRF-Token": "wrong"}); check("a change with a wrong CSRF value -> 403", r.status_code == 403, r.status_code)
    anon = httpx.Client(base_url=BASE, timeout=30)
    check("no session: /web/data, /beneficiaries, PDF, attachment, template all 401", all(anon.get(p).status_code == 401 for p in ("/web/data", "/beneficiaries", f"/prescriptions/{S['rx']}/pdf", "/attachments/1", "/imports/template", "/alerts", "/dashboard/summary")))
    r = anon.post("/auth/login", json={"username": "&quot;+&quot;qa&quot;+&quot;", "password": "x" * 12}); time.sleep(1)
    hit = [a for a in adm.data("activity")["activity"][:50] if "&quot;" in a["user"]]
    check("a failed sign-in with HTML entities in the username is not put in the activity log's user column as typed (activity.html:107 builds an onclick from it)", r.status_code == 401 and not hit, f"login {r.status_code}; activity user={hit[0]['user']!r}" if hit else r.status_code)


def robustness():
    odd = {"page=0": "/beneficiaries?page=0", "size=1000": "/beneficiaries?size=1000", "from=bad": "/beneficiaries?from=bad", "q=%": "/beneficiaries?q=%25%27%22%3Cscript%3E", "q=emoji": "/beneficiaries?q=%F0%9F%98%80", "q=NUL": "/beneficiaries?q=%00",
           "result abc": "/results/abc", "result big": "/results/99999999999999999999", "tpt 0": "/tpt/0", "voucher odd": "/vouchers/%27%20OR%201=1", "status odd": "/vouchers?status=%27", "parts odd": "/web/data?parts=%3Cscript%3E,users,,",
           "summary from>to": "/dashboard/summary?from=2026-12-01&to=2026-01-01", "summary bad": "/dashboard/summary?from=x", "tasks": "/tasks?from=0001-01-01&to=9999-12-31&size=200", "messages": "/messages?from=0001-01-01&to=9999-12-31",
           "activity": "/activity?q=%25&from=0001-01-01&to=9999-12-31", "labs avail": "/labs/available?test=CXR&facility=NOPE", "labs avail missing": "/labs/available", "ben long id": "/beneficiaries/" + "A" * 3000}
    got = {k: adm.call("GET", p).status_code for k, p in odd.items()}
    check("odd query strings: no server error", all(v < 500 for v in got.values()), got); note("odd queries ->", got)
    bodies = [("POST", "/beneficiaries", []), ("POST", "/beneficiaries", {"name": None}), ("POST", "/beneficiaries", {**base, "name": "A" * 5000, "mobile": mob(70)}), ("POST", "/beneficiaries", {**base, "name": nm("Agestr"), "mobile": mob(71), "age": "abc"}),
              ("POST", "/beneficiaries", {**base, "name": nm("Cond"), "mobile": mob(72), "condition_ids": [999999]}), ("POST", "/beneficiaries", {**base, "name": nm("Lang"), "mobile": mob(73), "language": "😀" * 10}),
              ("POST", "/calls", {"beneficiary_id": S["ben"], "reason": "Other", "outcome": "Connected", "started_at": "0001-01-01T00:00:00"}), ("POST", "/calls", {"beneficiary_id": S["ben"], "reason": "Other", "outcome": "Connected", "started_at": "2026-11-24T10:00:00+14:00"}),
              ("POST", "/tasks", {"title": "QA odd date", "due_on": "0001-01-01", "kind": "😀" * 40}), ("POST", "/consults", {"beneficiary_id": S["minor"], "doctor_id": TN_DOC[0]["id"], "reason": "QA", "slots": ["9999-12-31T23:59:00"]}),
              ("PATCH", f"/tpt/{S['course2']}", {"status": "Stopped", "end_date": "9999-12-31"}), ("POST", f"/tpt/{S['course2']}/doses", {"dose_no": 2 ** 70, "status": "Taken"}), ("POST", "/web/exported", {"what": "x", "rows": -1}),
              ("PATCH", f"/beneficiaries/{S['hr']}", {"name": None, "mobile": None}), ("PATCH", f"/beneficiaries/{S['hr']}", {"age": 0, "language": "x" * 21})]
    got = []
    for m, p, body in bodies:
        r = coord.call(m, p, json=body); got.append((m, p[:28], r.status_code))
        if p == "/consults" and r.status_code == 201: coord.call("PATCH", f"/consults/{r.json()['consult_id']}", json={"action": "cancel", "note": "QA odd input"})
    check("odd bodies: no server error", all(s < 500 for *_, s in got), [g for g in got if g[2] >= 500]); note("odd bodies ->", got)
    r = coord.call("POST", "/beneficiaries", content=b"{not json", headers=None); check("broken JSON -> 422", r.status_code == 422, r.status_code)
    r = coord.call("POST", "/calls", content=b"x" * (300 * 1024)); check("body over 256 KB -> 413", r.status_code == 413, r.status_code)


def dashboard():
    for name, w in (("qa.admin", adm), ("qa.coord", coord), ("qa.delhi", dl)):
        d, s = w.data("beneficiaries,vouchers,tpt"), w.call("GET", "/dashboard/summary").json()["cards"]
        live = [v for v in d["vouchers"] if v["status"] != "Cancelled"]
        mine = {"registered": len(d["beneficiaries"]), "household_contacts": sum(b["type"] == "HHC" for b in d["beneficiaries"]), "high_risk": sum(b["type"] == "HR" for b in d["beneficiaries"]), "vouchers_issued": len(live),
                "tests_done": sum(v["status"] == "Used" for v in d["vouchers"]), "reports_pending": sum(v["status"].startswith("Test done") for v in d["vouchers"]),
                "tbi_positive": len({v["ben"] for v in live if v["test"] != "CXR" and "Positive" in (v["result"] or "")}), "on_tpt": len({t["ben"] for t in d["tpt"] if t["status"] == "On treatment"}), "tpt_completed": len({t["ben"] for t in d["tpt"] if t["status"] == "Completed"})}
        diff = {k: (s[k], v) for k, v in mine.items() if s[k] != v}
        check(f"{name}: /dashboard/summary cards agree with counts from /web/data", not diff, f"(summary, derived) {diff}")
        page_v = len(d["vouchers"])
        check(f"{name}: the 'Vouchers issued' number dashboard.html computes equals the API's vouchers_issued", page_v == s["vouchers_issued"], f"page counts {page_v} (cancelled included), API says {s['vouchers_issued']}")
        fs = w.call("GET", "/dashboard/summary?from=" + TODAY.isoformat() + "&to=" + TODAY.isoformat()).json()["cards"]
        check(f"{name}: summary for today only = people enrolled today", fs["registered"] == sum(b["enrolled"] == TODAY.isoformat() for b in d["beneficiaries"]), fs["registered"])


for f in (register, masters, vouchers, tpt, consults, calls, imports, users_templates, scope, robustness, dashboard): section(f)
json.dump(S, open(str(JAR.parent / "qa_ids.json"), "w")); print("\nIDs:", S)
summary()
