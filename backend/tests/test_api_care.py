"""TPT, teleconsultation, calls, tasks, messages, bulk import, dashboard, alerts, daily jobs."""
import json
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select

from app import models as m
from tests.test_api_lab import session_db
from tests.test_api_mis import new_ben

from app.security import local_today as _today  # noqa: E402

TODAY = _today()        # the programme's local date, as the server sees it
soon = lambda days, hour=10: (datetime.now(timezone.utc) + timedelta(days=days)).replace(hour=hour, minute=0, second=0, microsecond=0).strftime("%Y-%m-%dT%H:%M:%S")  # noqa: E731


def register(a, **kw):
    r = a.post("/beneficiaries", json=new_ben(**kw))
    assert r.status_code == 201, r.text
    return r.json()["beneficiary_id"]


# ---------------------------------------------------------------- TPT
def started_days_ago(course_id: int, days: int) -> None:
    """A course cannot be started in the past through the API, so a test that needs an older course moves it and its dose calendar back."""
    s = session_db()
    c = s.get(m.TptCourse, course_id); c.start_date -= timedelta(days=days)
    for d in s.scalars(select(m.DoseLog).where(m.DoseLog.course_id == course_id)): d.due_date -= timedelta(days=days)
    s.commit()


def test_tpt_course_doses_and_completion(web):
    a = web("priya.s")
    ben = register(a)
    for days, code in ((1, "start_in_past"), (400, "start_in_past")):       # point 15: never a past date
        r = a.post(f"/beneficiaries/{ben}/tpt", json={"regimen_id": "3HP", "doctor_id": "D01", "start_date": (TODAY - timedelta(days=days)).isoformat()})
        assert r.status_code == 422 and r.json()["code"] == code
    assert a.post(f"/beneficiaries/{ben}/tpt", json={"regimen_id": "3HP", "doctor_id": "D01", "start_date": (TODAY + timedelta(days=31)).isoformat()}).status_code == 422
    assert a.post(f"/beneficiaries/{ben}/tpt", json={"regimen_id": "NOPE"}).status_code == 404
    other = a.post(f"/beneficiaries/{ben}/tpt", json={"regimen_id": "3HP", "doctor_id": "D02", "start_date": TODAY.isoformat()})   # only a doctor of the beneficiary's facility
    assert other.status_code == 409 and other.json()["code"] == "doctor_other_facility", other.text
    r = a.post(f"/beneficiaries/{ben}/tpt", json={"regimen_id": "3HP", "doctor_id": "D01", "start_date": TODAY.isoformat()})
    assert r.status_code == 201, r.text
    cid = r.json()["course_id"]
    assert len(r.json()["doses"]) == 12
    started_days_ago(cid, 77)                                                # 3HP weekly: the 12th dose is due today
    c = a.get(f"/tpt/{cid}").json()
    assert c["doses_needed"] == 11 and c["adherence"]["due"] == 12 and c["status"] == "On treatment"
    assert a.get(f"/beneficiaries/{ben}").json()["status"] == "On TPT"
    assert a.post(f"/beneficiaries/{ben}/tpt", json={"regimen_id": "6H"}).json()["code"] == "already_on_tpt"
    dose = lambda n, status, **kw: a.post(f"/tpt/{cid}/doses", json={"dose_no": n, "status": status, **kw})  # noqa: E731
    assert dose(13, "Taken").status_code == 404
    assert dose(1, "Missed", reason_not_taken="Travelling").json()["adherence"]["missed"] == 1
    for n in range(2, 12):
        assert dose(n, "Taken").status_code == 200
    mid = a.get(f"/tpt/{cid}").json()
    assert mid["status"] == "On treatment" and mid["adherence"] == mid["adherence"] | {"taken": 10, "missed": 1, "percent": 91, "pending_today": True}
    done = dose(12, "Taken", reported_via="Call").json()                     # 11 of 12 taken and none left: the course completes
    assert done["status"] == "Completed" and done["end_date"] == TODAY.isoformat()
    assert a.get(f"/beneficiaries/{ben}").json()["status"] == "Completed"
    db = session_db()
    assert db.scalars(select(m.MessageLog.template_id).where(m.MessageLog.beneficiary_id == ben).order_by(m.MessageLog.message_id)).all() == ["welcome", "tpt_start", "tpt_complete"]
    assert a.patch(f"/tpt/{cid}", json={"status": "On treatment"}).json()["end_date"] is None
    stopped = a.patch(f"/tpt/{cid}", json={"status": "Stopped", "outcome": "Discontinued (adverse event or drug interaction)", "remarks": "Rash"}).json()
    assert stopped["outcome"].startswith("Discontinued") and a.get(f"/beneficiaries/{ben}").json()["status"] == "TPT stopped"
    assert a.patch(f"/tpt/{cid}", json={"status": "Stopped", "end_date": "9999-12-31"}).status_code == 422
    second = a.post(f"/beneficiaries/{ben}/tpt", json={"regimen_id": "6H", "reminder_time": "07:30", "decision_basis": "IGRA positive", "assessment": {"activeTbRuledOut": True}})
    assert second.status_code == 201 and second.json()["reminder_time"] == "07:30"            # a new course after a stopped one
    started_msg = db.scalars(select(m.MessageLog.body).where(m.MessageLog.beneficiary_id == ben, m.MessageLog.template_id == "tpt_start").order_by(m.MessageLog.message_id.desc())).first()
    assert "07:30" in started_msg                                             # the start message names the time the beneficiary chose
    assert a.patch(f"/tpt/{cid}", json={"status": "On treatment"}).json()["code"] == "already_on_tpt"   # the old one cannot be reopened beside it
    assert a.post(f"/tpt/{second.json()['course_id']}/remind").json()["messages_queued"] == 1
    assert web("jothi").get(f"/tpt/{cid}").status_code == 404                # another state
    listed = a.get("/tpt?size=100").json()
    assert any(x["course_id"] == cid for x in listed["items"]) and all(x["facility_id"] in ("F01", "F02", "F03", "F04", "F05") for x in listed["items"])


def test_a_future_dose_cannot_be_recorded(web):
    a = web("priya.s")
    cid = a.post(f"/beneficiaries/{register(a)}/tpt", json={"regimen_id": "3HP"}).json()["course_id"]
    assert a.post(f"/tpt/{cid}/doses", json={"dose_no": 2, "status": "Taken"}).json()["code"] == "dose_not_due"
    assert a.post(f"/tpt/{cid}/doses", json={"dose_no": 1, "status": "Taken"}).json()["adherence"]["taken"] == 1


# ---------------------------------------------------------------- teleconsultation and e-prescription
def test_teleconsultation_to_prescription(web):
    a = web("priya.s")
    ben = register(a)
    r = a.post("/consults", json={"beneficiary_id": ben, "doctor_id": "D01", "reason": "Pre-TPT counselling"})
    assert r.status_code == 201, r.text
    cid = r.json()["consult_id"]
    assert r.json()["status"] == "Awaiting doctor" and r.json()["coordinator"] == "Priya S"
    assert a.post("/consults", json={"beneficiary_id": ben, "doctor_id": "D01", "reason": "Second one"}).json()["code"] == "consult_in_progress"
    assert a.post("/consults", json={"beneficiary_id": ben, "doctor_id": "D06", "reason": "Wrong state"}).status_code == 404
    move = lambda **kw: a.patch(f"/consults/{cid}", json=kw)  # noqa: E731
    assert move(action="complete").json()["code"] == "not_scheduled"
    assert move(action="doctor_times", slots=["2020-01-01T10:00:00"]).status_code == 422          # in the past
    offered = move(action="doctor_times", slots=[soon(2), soon(2, 16), soon(3)]).json()
    assert offered["status"] == "Awaiting patient" and len(offered["slots"]) == 3
    assert move(action="confirm", slot=soon(5)).json()["code"] == "slot_not_offered"
    assert move(action="confirm", slot=soon(5), manual=True, note="Beneficiary agreed by phone").json()["code"] == "slot_not_offered"   # also when entered by the coordinator
    sched = move(action="confirm", slot=soon(2, 16)).json()
    assert sched["status"] == "Scheduled" and sched["meet_link"] and sum(s["is_chosen"] for s in sched["slots"]) == 1
    # the same doctor cannot be booked for an overlapping time
    other = a.post("/consults", json={"beneficiary_id": register(a, name="Other Person", mobile="9840777060"), "doctor_id": "D01", "reason": "Follow-up", "slots": [soon(2, 16)]}).json()
    assert other["status"] == "Awaiting patient"
    assert a.patch(f"/consults/{other['consult_id']}", json={"action": "confirm", "slot": soon(2, 16)}).json()["code"] == "doctor_busy"
    assert a.patch(f"/consults/{other['consult_id']}", json={"action": "cancel"}).json()["status"] == "Cancelled"
    rx_body = {"regimen_id": "3HP", "weight_kg": 58, "medicines": [["Isoniazid + Rifapentine FDC 300/300 mg", "3 tablets", "Once a week", "12 weeks"]], "advice": ["Take after food"], "note": "Review after 4 weeks"}
    assert a.post(f"/consults/{cid}/prescription", json=rx_body).json()["code"] == "not_completed"
    done = move(action="complete", duration_min=9, summary="Explained TB infection and the weekly regimen.").json()
    assert done["status"] == "Completed" and done["duration_min"] == 9
    assert move(action="cancel").json()["code"] == "consult_closed"
    assert a.post(f"/consults/{cid}/prescription", json={**rx_body, "medicines": [["Only a name"]]}).status_code == 422
    rx = a.post(f"/consults/{cid}/prescription", json=rx_body)
    assert rx.status_code == 201 and rx.json()["rx_no"] == "RX-0013" and rx.json()["signed_by"] == "D01"
    assert a.post(f"/consults/{cid}/prescription", json=rx_body).json()["code"] == "prescription_exists"
    full = a.get(f"/consults/{cid}").json()
    assert full["prescription"]["medicines"][0][0].startswith("Isoniazid") and len(full["timeline"]) >= 5
    pdf = a.get(f"/prescriptions/{rx.json()['prescription_id']}/pdf")
    assert pdf.status_code == 200 and pdf.headers["content-type"] == "application/pdf" and pdf.content.startswith(b"%PDF") and len(pdf.content) > 5000
    assert web("jothi").get(f"/prescriptions/{rx.json()['prescription_id']}/pdf").status_code == 404
    db = session_db()
    sent = db.scalars(select(m.MessageLog.template_id).where(m.MessageLog.ref_id == cid).order_by(m.MessageLog.message_id)).all()
    assert sent == ["consult_doctor_times", "consult_choose_time", "consult_link_patient", "consult_link_doctor", "consult_thanks", "eprescription"]
    # advice only (no medicines), and a time already agreed by phone in one step
    other_ben = register(a, name="Advice Only", mobile="9840777061")
    agreed = a.post("/consults", json={"beneficiary_id": other_ben, "doctor_id": "D02", "reason": "Result explanation", "agreed_at": soon(4, 9)})
    assert agreed.status_code == 201 and agreed.json()["status"] == "Scheduled" and agreed.json()["meet_link"]
    assert a.post("/consults", json={"beneficiary_id": register(a, name="Far Future", mobile="9840777062"), "doctor_id": "D02", "reason": "Result explanation", "agreed_at": "9999-12-31T23:59:00"}).status_code == 422
    aid = agreed.json()["consult_id"]
    a.patch(f"/consults/{aid}", json={"action": "complete", "duration_min": 5})
    assert a.post(f"/consults/{aid}/prescription", json={"medicines": []}).status_code == 422
    assert a.post(f"/consults/{aid}/prescription", json={"medicines": [], "advice": ["No TPT needed now. Come back if you have a cough for two weeks."]}).status_code == 201
    assert a.post(f"/beneficiaries/{ben}/tpt", json={"regimen_id": "3HP", "doctor_id": "D01", "prescription_id": rx.json()["prescription_id"]}).status_code == 201


def test_consultation_coordinator_steps_in(web):
    a = web("priya.s")
    ben = register(a)
    cid = a.post("/consults", json={"beneficiary_id": ben, "doctor_id": "D01", "reason": "Result explanation"}).json()["consult_id"]
    move = lambda **kw: a.patch(f"/consults/{cid}", json=kw)  # noqa: E731
    assert move(action="remind").json()["timeline"][-1]["text"].startswith("Message saved again for Dr. Priya Raman")
    assert move(action="change_doctor", doctor_id="D01").json()["code"] == "same_doctor"
    assert move(action="change_doctor", doctor_id="D06").status_code == 404                        # a Delhi doctor
    changed = move(action="change_doctor", doctor_id="D02").json()
    assert changed["doctor"]["doctor_id"] == "D02" and changed["status"] == "Awaiting doctor"
    assert move(action="confirm", slot=soon(3)).json()["code"] == "slot_not_offered"
    agreed = move(action="confirm", slot=soon(3), manual=True, note="Agreed with both by phone").json()   # a time agreed by phone
    assert agreed["status"] == "Scheduled" and "Agreed with both by phone" in agreed["timeline"][-1]["text"]
    link = agreed["meet_link"]
    moved = move(action="reschedule", slot=soon(4, 15), note="Doctor in surgery").json()
    assert moved["status"] == "Scheduled" and moved["meet_link"] == link and len(moved["slots"]) == 1 and moved["scheduled_at"].endswith("09:30:00")   # 15:00 India time, stored in UTC
    assert "Messages saved again for" in move(action="remind").json()["timeline"][-1]["text"]
    back = move(action="reschedule").json()
    assert back["status"] == "Awaiting doctor" and back["slots"] == [] and back["scheduled_at"] is None
    again = move(action="doctor_times", slots=[soon(5)], manual=True, note="Doctor told me by phone").json()
    assert again["status"] == "Awaiting patient"
    assert move(action="ask_again").json()["status"] == "Awaiting doctor"
    assert move(action="cancel", note="Beneficiary travelling").json()["timeline"][-1]["text"] == "Marked cancelled – Beneficiary travelling"


def test_lab_report_pdf(web):
    a = web("sadhana")
    edited = a.get("/results?status=Edited").json()["items"][0]
    pdf = a.get(f"/results/{edited['result_id']}/report.pdf")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF") and "IGRA-report-VCH-26-0110.pdf" in pdf.headers["content-disposition"]
    pending = a.get("/results?status=Pending").json()["items"][0]
    assert a.get(f"/results/{pending['result_id']}/report.pdf").status_code == 200
    assert web("jothi").get(f"/results/{edited['result_id']}/report.pdf").status_code == 404


# ---------------------------------------------------------------- calls, tasks, templates, messages
def test_calls_and_tasks(web):
    a = web("priya.s")
    follow = (TODAY + timedelta(days=3)).isoformat()
    c = a.post("/calls", json={"beneficiary_id": "BEN-0004", "reason": "Missed doses", "outcome": "Connected", "duration_secs": 240, "notes": "Will resume today", "follow_up_on": follow})
    assert c.status_code == 201 and c.json()["call_id"] == "CL-0042" and c.json()["by"] == "Priya S"
    assert a.post("/calls", json={"beneficiary_id": "BEN-0004", "reason": "Missed doses", "outcome": "No answer", "duration_secs": 60}).status_code == 422
    assert a.post("/calls", json={"beneficiary_id": "BEN-0014", "reason": "Missed doses", "outcome": "Busy"}).status_code == 404       # a Delhi beneficiary
    assert a.post("/calls", json={"beneficiary_id": "BEN-0004", "reason": "x');alert(1);('", "outcome": "Busy"}).status_code == 422    # reasons come from a fixed list
    assert a.post("/calls", json={"beneficiary_id": "BEN-0004", "reason": "Other", "outcome": "Busy", "started_at": "0001-01-01T00:00:00"}).status_code == 422
    assert a.get("/calls?beneficiary=BEN-0004").json()["items"][0]["call_id"] == "CL-0042"
    dial = a.post("/calls/dial", json={"beneficiary_id": "BEN-0004", "reason": "Missed doses"})
    assert dial.status_code == 202 and dial.json()["status"] == "not_connected"
    mine = a.get(f"/tasks?status=Open&from={follow}&to={follow}").json()["items"]
    task = next(t for t in mine if t["kind"] == "Follow-up call")
    assert task["beneficiary_name"] == "Fathima A" and task["overdue"] is False
    assert a.patch(f"/tasks/{task['task_id']}", json={"status": "Done"}).json()["status"] == "Done"
    own = a.post("/tasks", json={"title": "Collect consent forms", "due_on": (TODAY - timedelta(days=1)).isoformat()}).json()
    assert own["overdue"] is True
    assert web("jothi").patch(f"/tasks/{task['task_id']}", json={"status": "Open"}).status_code == 404
    assert all(t["task_id"] != own["task_id"] for t in web("hashita").get("/tasks").json()["items"])            # my tasks are mine


def test_templates_and_message_log(web):
    a, p = web("sadhana"), web("priya.s")
    assert len(p.get("/templates").json()) == 57
    assert p.patch("/templates/dose_reminder", json={"body": "Changed"}).status_code == 403
    approved = next(t for t in a.get("/templates").json() if t["approval_status"] == "Approved")
    changed = a.patch(f"/templates/{approved['template_id']}", json={"body": approved["body"] + " Thank you."}).json()
    assert changed["approval_status"] == "Pending approval"                    # new wording needs approval again
    assert a.post("/templates", json={"template_id": "clinic_closed", "name": "Clinic closed", "category": "Utility", "body": "Dear {{name}}, the clinic is closed today.", "buttons": ["OK"]}).status_code == 201
    assert a.post("/templates", json={"template_id": "bad_buttons", "name": "Bad buttons", "category": "Utility", "body": "Hello there", "buttons": "not a list"}).status_code == 422
    assert a.post("/templates", json={"template_id": "clinic_closed", "name": "Clinic closed", "category": "Utility", "body": "Again"}).status_code == 409
    ben = register(p)
    p.post(f"/beneficiaries/{ben}/vouchers", json={"advised_by": "Dr. Priya Raman", "items": [{"test_id": "CXR", "lab_id": "L01"}]})
    log = p.get(f"/messages?beneficiary={ben}").json()
    assert [x["template_id"] for x in log["items"]] == ["voucher_issued", "welcome"] and log["items"][0]["delivery_status"] == "Queued" and "9840777001" not in str(log)   # numbers are masked in the log
    assert web("jothi").get(f"/messages?beneficiary={ben}").json()["total"] == 0


# ---------------------------------------------------------------- bulk import
def test_bulk_import(web):
    a = web("priya.s")
    tpl = a.get("/imports/template")
    head = tpl.text.lstrip("﻿").splitlines()[0]
    assert tpl.status_code == 200 and head.startswith("Name,Age,Gender") and "Facility code F01" in tpl.text and "Facility code F06" not in tpl.text   # only this user's state
    rows = [
        "Jayanthi Raman,44,F,9840555201,Tamil,HHC,Ravi Kumar,202605301,,F01,Yes,",
        "Karthik Raman,17,M,9840555202,Tamil,HHC,Ravi Kumar,202605301,,F01,Yes,Ravi Kumar",
        "Saroja Vel,70,F,98405,Tamil,HHC,Ravi Kumar,202605301,,F01,Yes,",                       # bad mobile
        "Ganesan Thiru,56,M,9840555204,Tamil,HR,,,Diabetes,F04,Yes,",
        "Kavitha M,36,F,9840123401,Tamil,HHC,Murugan S,202604581,,F01,Yes,",                    # already registered
        "Bhuvana Sekar,33,F,9840555207,Tamil,HR,,,Diabetes,F06,Yes,",                           # Delhi facility
        "Dinesh Prabhu,29,M,9840555208,Tamil,HHC,Prabhu P,202605777,,F02,No,",                  # no consent
        "Jayanthi Raman,44,F,9840555201,Tamil,HHC,Ravi Kumar,202605301,,F01,Yes,",              # repeated
        "Odd Age,²,F,9840555211,Tamil,HR,,,Diabetes,F01,Yes,",                                  # age is not a plain number
        "Minor Child,9,M,9840555209,Tamil,HHC,Ravi Kumar,202605301,,F01,Yes,",                  # minor, guardian name not given: accepted (row 11)
    ]
    up = a.post("/imports", files={"file": ("export.csv", ("﻿" + head + "\r\n" + "\r\n".join(rows)).encode(), "text/csv")})
    assert up.status_code == 201, up.text
    out = up.json()
    assert (out["rows_total"], out["rows_ready"], out["rows_with_issues"]) == (10, 4, 6)
    issues = {r["row"]: " | ".join(r["issues"]) for r in out["rows"] if r["issues"]}
    assert "Mobile number 98405 has 5 digits" in issues[4] and "Already registered" in issues[6] and "outside your state" in issues[7] and "Consent" in issues[8] and "Repeated" in issues[9] and "Age must be a number" in issues[10] and 11 not in issues
    assert a.get("/beneficiaries?q=Jayanthi").json()["total"] == 0                               # nothing saved before the commit
    err = a.get(f"/imports/{out['import_id']}/errors")
    assert len(err.text.strip().splitlines()) == 7 and "What to fix" in err.text
    done = a.post(f"/imports/{out['import_id']}/commit").json()
    assert done["imported"] == 4 and done["beneficiary_ids"] == ["BEN-0031", "BEN-0032", "BEN-0033", "BEN-0034"]
    assert a.post(f"/imports/{out['import_id']}/commit").json()["code"] == "already_imported"
    minor = a.get("/beneficiaries/BEN-0032").json()
    assert minor["consent"][0]["guardian_name"] == "Ravi Kumar" and minor["index_patient"]["nikshay_id"] == "202605301"
    assert a.get("/beneficiaries/BEN-0033").json()["conditions"][0]["name"] == "Diabetes"
    assert web("hashita").get(f"/imports/{out['import_id']}/errors").status_code == 404           # someone else's upload
    assert a.post("/imports", files={"file": ("x.csv", b"Wrong,Columns\r\n1,2", "text/csv")}).json()["code"] == "bad_template"
    assert a.post("/imports", files={"file": ("x.xlsx", b"PK\x03\x04\xff\xfe\x00binary", "application/octet-stream")}).status_code == 422
    assert a.post("/imports", files={"file": ("broken.csv", b'Name,Age\r"unclosed\rquote', "text/csv")}).status_code == 422          # damaged file: refused, not a crash
    assert a.get("/vouchers?page=99999999999999999999").status_code == 422                                                     # absurd page number
    assert a.post("/tasks", json={"title": "No person", "due_on": "2026-12-01", "beneficiary_id": ""}).status_code == 201


# ---------------------------------------------------------------- dashboard, alerts, daily jobs
def test_dashboard_numbers_filters_and_scope(web):
    a = web("sadhana")
    everything = a.get("/dashboard/summary").json()
    cards = everything["cards"]
    assert cards["registered"] == 30 and cards["household_contacts"] + cards["high_risk"] == 30 and cards["vouchers_issued"] == 60
    assert cards["tests_done"] == 23 and cards["reports_pending"] == 8 and cards["on_tpt"] + cards["tpt_completed"] == 6
    assert [c["step"] for c in everything["cascade"]][0] == "Registered" and everything["cascade"][0]["count"] >= everything["cascade"][2]["count"]
    assert sum(t["issued"] for t in everything["by_test"]) == 60 and sum(f["registered"] for f in everything["by_facility"]) == 30
    assert sum(w["count"] for w in everything["registrations_by_week"]) == 30
    tn, dl = a.get("/dashboard/summary?state=TN").json()["cards"], a.get("/dashboard/summary?state=DL").json()["cards"]
    assert tn["registered"] + dl["registered"] == 30 and tn["vouchers_issued"] + dl["vouchers_issued"] == 60
    one = a.get("/dashboard/summary?facility=F01").json()
    assert [f["facility_id"] for f in one["by_facility"]] == ["F01"]
    october = a.get("/dashboard/summary?from=2026-10-01&to=2026-10-31").json()["cards"]
    assert 0 < october["registered"] < 30
    assert a.get("/dashboard/summary?from=2026-11-10&to=2026-11-01").status_code == 422
    assert web("hashita").get("/dashboard/summary").json()["cards"]["registered"] == tn["registered"]          # a state user's dashboard is their state
    assert web("hashita").get("/dashboard/summary?state=DL").json()["cards"]["registered"] == 0
    csv = a.get("/dashboard/export?state=TN")
    assert csv.status_code == 200 and "Care cascade,Registered" in csv.text


def test_alerts(web):
    a = web("priya.s")
    ben = register(a)
    v = a.post(f"/beneficiaries/{ben}/vouchers", json={"advised_by": "Dr. Priya Raman", "items": [{"test_id": "IGRA", "lab_id": "L02"}]}).json()["vouchers"][0]
    web("sadhana").put("/labs/L02/tests/IGRA", json={"doing_now": False})
    web("sadhana").post("/jobs/run")
    out = a.get("/alerts").json()
    titles = [i["title"] for i in out["items"]]
    assert out["count"] == len(titles) and any(t.startswith("Change lab: IGRA voucher for Lakshmi") for t in titles)
    assert any(t.startswith("Report pending") for t in titles)
    assert [i["level"] for i in out["items"]] == sorted((i["level"] for i in out["items"]), key=["high", "medium", "low"].index)
    assert not any(v["voucher_id"] == i["ref_id"] for i in web("jothi").get("/alerts").json()["items"])


def test_daily_jobs(web):
    a = web("sadhana")
    assert web("priya.s").post("/jobs/run").status_code == 403
    p = web("priya.s")
    ben = register(p)
    cid = p.post(f"/beneficiaries/{ben}/tpt", json={"regimen_id": "6H"}).json()["course_id"]
    started_days_ago(cid, 3)
    first = a.post("/jobs/run").json()
    assert first["vouchers_expired"] > 20 and first["missed"] == 0 and first["not_confirmed"] >= 3 and first["overdue_report_tasks"] == 8
    doses = p.get(f"/tpt/{cid}/doses").json()
    assert [d["status"] for d in doses[:4]] == ["Pending"] * 4      # no reminder reached the phone, so silence proves nothing (the rest of this rule is in test_whatsapp.py)
    db = session_db()
    assert db.scalar(select(m.Task.title).where(m.Task.kind == "Dose not confirmed", m.Task.beneficiary_id == ben)) == "Lakshmi Narayanan: 3 doses not confirmed – call and record"
    second = a.post("/jobs/run").json()                                        # running again repeats nothing
    assert second == {**first, "vouchers_expired": 0, "overdue_report_tasks": 0}


def test_consultation_meeting_link_pasted_by_coordinator(web):
    """Google Meet is not connected: the coordinator pastes the link of a meeting they created."""
    a = web("priya.s")
    ben = register(a)
    new = {"beneficiary_id": ben, "doctor_id": "D01", "reason": "Result explanation", "agreed_at": soon(3)}
    assert a.post("/consults", json={**new, "meet_link": "https://example.com/abc-defg-hij"}).json()["code"] == "invalid_meet_link"
    c = a.post("/consults", json=new).json()
    cid = c["consult_id"]
    assert c["status"] == "Scheduled" and c["meet_link"] and not c["meet_link_real"]                 # a placeholder code until a link is pasted
    move = lambda **kw: a.patch(f"/consults/{cid}", json=kw)  # noqa: E731
    assert move(action="set_link").status_code == 422
    for bad in ("hello", "https://meet.google.com/", "https://meet.google.com.evil.example/abc-defg-hij", "https://zoom.us/j/123", "meet.google.com/abcd-efg-hij"):
        assert move(action="set_link", meet_link=bad).json()["code"] == "invalid_meet_link", bad
    added = move(action="set_link", meet_link="  Meet.google.com/abc-defg-hij?authuser=0 ").json()
    assert added["meet_link"] == "https://meet.google.com/abc-defg-hij" and added["meet_link_real"]
    assert added["timeline"][-1]["text"].startswith("Google Meet link added by the coordinator") and added["timeline"][-1]["kind"] == "meet"
    changed = move(action="set_link", meet_link="https://meet.google.com/xyz-abcd-efg").json()
    assert changed["meet_link"].endswith("xyz-abcd-efg") and "changed" in changed["timeline"][-1]["text"]
    assert move(action="reschedule", slot=soon(4, 15)).json()["meet_link"].endswith("xyz-abcd-efg")   # a new time keeps the link
    db = session_db()
    links = [json.loads(p)["meet_link"] for p in db.scalars(select(m.MessageLog.params_json).where(m.MessageLog.ref_id == cid, m.MessageLog.template_id == "consult_link_patient").order_by(m.MessageLog.message_id))]
    assert links[1:] == ["https://meet.google.com/abc-defg-hij", "https://meet.google.com/xyz-abcd-efg", "https://meet.google.com/xyz-abcd-efg"]
    assert move(action="complete", duration_min=8).json()["status"] == "Completed"
    assert move(action="set_link", meet_link="https://meet.google.com/abc-defg-hij").json()["code"] == "consult_closed"
    # the link can also be given when the time is confirmed
    other = a.post("/consults", json={"beneficiary_id": register(a, name="Link At Confirm", mobile="9840777063"), "doctor_id": "D02", "reason": "Follow-up"}).json()["consult_id"]
    ok = a.patch(f"/consults/{other}", json={"action": "confirm", "slot": soon(5), "manual": True, "meet_link": "https://meet.google.com/qrs-tuvw-xyz"}).json()
    assert ok["status"] == "Scheduled" and ok["meet_link"] == "https://meet.google.com/qrs-tuvw-xyz"


def test_lab_results_can_stop_a_tpt_start(web):
    """Point 14: an X-ray suggestive of TB always stops TPT; a negative TB infection test stops it unless the doctor decides clinically. A Normal X-ray stops nothing."""
    a = web("priya.s")
    db = session_db()
    option = lambda test_id, starts: next(o.option_id for o in db.scalars(select(m.TestResultOption).where(m.TestResultOption.test_id == test_id)) if o.label.startswith(starts))  # noqa: E731
    start = lambda ben, **kw: a.post(f"/beneficiaries/{ben}/tpt", json={"regimen_id": "3HP", "doctor_id": "D01", **kw})  # noqa: E731

    def result(ben, test_id, lab_id, starts):
        v = a.post(f"/beneficiaries/{ben}/vouchers", json={"advised_by": "Dr. Priya Raman", "items": [{"test_id": test_id, "lab_id": lab_id}]}).json()["vouchers"][0]["voucher_id"]
        s = session_db()
        s.add(m.LabResult(voucher_id=v, lab_id=lab_id, option_id=option(test_id, starts), test_done_on=_today(), reported_on=_today(), status="Complete"))
        s.get(m.Voucher, v).status = "Used"; s.commit()
        return v

    neg = register(a, name="Negative Test", mobile="9840777110")
    result(neg, "IGRA", "L02", "Negative"); result(neg, "CXR", "L01", "Normal")
    assert start(neg).json()["code"] == "tbi_negative"
    assert start(neg, decision_basis="TB infection test positive").json()["code"] == "tbi_negative"
    assert start(neg, decision_basis="Clinical decision (treat without test)").status_code == 201          # the doctor's decision, recorded as the basis
    pos = register(a, name="Positive Test", mobile="9840777111")
    result(pos, "IGRA", "L02", "Positive"); result(pos, "CXR", "L01", "Normal")
    assert start(pos).status_code == 201                                                                  # a Normal X-ray is what permits TPT
    tb = register(a, name="Xray Suggestive", mobile="9840777112")
    result(tb, "IGRA", "L02", "Positive"); v = result(tb, "CXR", "L01", "Abnormal – suggestive")
    assert start(tb).json()["code"] == "xray_suggests_tb"
    assert start(tb, decision_basis="Clinical decision (treat without test)").json()["code"] == "xray_suggests_tb"
    s = session_db(); s.scalar(select(m.LabResult).where(m.LabResult.voucher_id == v)).option_id = option("CXR", "Abnormal – other"); s.commit()   # corrected by the lab
    assert start(tb).status_code == 201
    mixed = register(a, name="Two Tests", mobile="9840777113")
    result(mixed, "TST", "L02", "Negative"); result(mixed, "IGRA", "L10", "Positive")
    assert start(mixed).status_code == 201                                                                # one positive infection test is enough
    unread = register(a, name="Not Read", mobile="9840777114")
    result(unread, "TST", "L02", "Not read")
    assert start(unread).status_code == 201
