"""Loads the prototype's sample data into an empty database.

    python -m app.seed.load            (uses DATABASE_URL)

Sign-in: every seeded user gets the password in SEED_PASSWORD (backend/.env) and must change it
at first sign-in. Usernames are listed in docs/seed-users.md. Sample data only – never run on production.
"""
import json
import os
import re
import secrets
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from .. import models as m
from ..config import settings
from ..security import hash_password

DATA = json.loads((Path(__file__).parent / "prototype_data.json").read_text())
TODAY = date(2026, 11, 8)  # the prototype's "today"
D = lambda s: date.fromisoformat(s) if s else None  # noqa: E731
DT = lambda s: datetime.fromisoformat(s.replace(" ", "T")) if s else None  # noqa: E731

USERNAMES = {"U01": "sadhana", "U02": "itadmin", "U03": "prabhu", "U04": "annie", "U05": "hashita", "U06": "jothi",
             "U07": "priya.s", "U08": "ritu.sharma", "U09": "ramesh.lab", "U10": "divya.lab", "U11": "sanjay.lab"}
IN_HOUSE = {"L06": "F02", "L09": "F06"}   # in-house labs and the facility they belong to
TEST_EXTRA = {"CXR": dict(report_tat_days=2), "IGRA": dict(report_tat_days=3),
              "TST": dict(is_skin_test=True, read_from_hours=48, read_by_hours=72, positive_cutoff_mm=10),
              "CYTB": dict(is_skin_test=True, read_from_hours=48, read_by_hours=72, positive_cutoff_mm=5)}
VOUCHER_STATUS = {"Test done – report pending": "Report pending"}
BEN_STATUS = {"Referred – NAAT": "Referred for NAAT"}
RISK_CONDITIONS = ["Diabetes", "CKD / Dialysis", "HIV", "Silicosis", "On immunosuppressants", "Malnutrition", "Tobacco use", "Alcohol use"]


def seed(db: Session, password: str) -> dict:
    if db.scalar(select(m.State).limit(1)):
        raise SystemExit("Database already has data. Reset it first (scripts/reset_db.py + alembic upgrade head).")
    d = DATA

    # No ORM relationships are declared, so rows are written in the order given here (parents before children).
    def add(obj):
        db.add(obj); db.flush()

    def add_all(objs):
        db.add_all(list(objs)); db.flush()

    add_all(m.State(state_id=s["id"], name=s["name"]) for s in d["states"])
    add_all(m.District(district_id=x["id"], state_id=x["state"], name=x["name"]) for x in d["districts"])
    db.flush()
    add_all(m.Facility(facility_id=f["id"], district_id=f["district"], name=f["name"], facility_type=f["type"], coordinator_name=f["coordinator"]) for f in d["facilities"])
    db.flush()
    add_all(m.Doctor(doctor_id=x["id"], facility_id=x["facility"], name=x["name"], mobile=x["mobile"], specialty=x["specialty"]) for x in d["doctors"])
    add_all(m.Lab(lab_id=x["id"], district_id=x["district"], facility_id=IN_HOUSE.get(x["id"]), name=x["name"], lab_kind=x["kind"], phone=x["phone"]) for x in d["labs"])

    # tests, result options, regimens, conditions
    option = {}
    for t in d["tests"]:
        add(m.TestType(test_id=t["id"], name=t["name"], short_name=t["short"], test_kind=t["kind"], **TEST_EXTRA[t["id"]]))
        for i, label in enumerate(t["results"]):
            o = m.TestResultOption(test_id=t["id"], label=label, is_positive=bool(re.search("Positive|Abnormal", label)), sort_order=i)
            add(o); option[(t["id"], label)] = o
    add_all(m.Regimen(regimen_id=r["id"], name=r["name"], frequency=r["freq"], total_doses=r["doses"], dose_interval_days=r["step"],
                         duration_text=r["duration"], completion_rule=r["complete"], ltfu_rule=r["ltfu"], target_group=r["target"]) for r in d["regimens"])
    cond = {n: m.RiskCondition(name=n) for n in RISK_CONDITIONS}
    add_all(cond.values())
    db.flush()
    off = d.get("labOff", {})
    add_all(m.LabTest(lab_id=x["id"], test_id=t, doing_now=t not in off.get(x["id"], [])) for x in d["labs"] for t in x["tests"])

    # roles and users
    role = {n: m.Role(name=n) for n in m.ROLES}
    add_all(role.values()); db.flush()
    state_by_name = {s["name"]: s["id"] for s in d["states"]}
    lab_by_name = {x["name"]: x["id"] for x in d["labs"]}
    pw_hash = hash_password(password)
    user = {}
    for u in d["users"]:
        user[u["name"]] = m.AppUser(role_id=role[u["role"]].role_id, username=USERNAMES[u["id"]], password_hash=pw_hash, name=u["name"], mobile=u["mobile"],
                                    organisation=u["org"], scope_state_id=state_by_name.get(u["scope"]), lab_id=lab_by_name.get(u["scope"]), status=u["status"])
    add_all(user.values()); db.flush()
    fac = {f.facility_id: f for f in db.scalars(select(m.Facility))}
    for f in d["facilities"]:  # coordinators who also have a login
        if f["coordinator"] in user:
            fac[f["id"]].coordinator_user_id = user[f["coordinator"]].user_id
            user[f["coordinator"]].facility_id = f["id"]
    uid = lambda name: user[name].user_id if name in user else None  # noqa: E731
    admin = user["Dr. Sadhana"].user_id
    doctor_by_name = {x["name"]: x["id"] for x in d["doctors"]}
    district_of_fac = {f["id"]: f["district"] for f in d["facilities"]}
    state_of_district = {x["id"]: x["state"] for x in d["districts"]}

    # beneficiaries
    index = {}
    for b in d["beneficiaries"]:
        ip = None
        if b.get("index"):
            nk = b["index"]["nikshay"]
            ip = index.get(nk) or m.IndexPatient(nikshay_id=nk, name=b["index"]["name"], facility_id=b["facility"])
            if nk not in index:
                index[nk] = ip; add(ip); db.flush()
        coord = uid(next(f["coordinator"] for f in d["facilities"] if f["id"] == b["facility"]))
        add(m.Beneficiary(beneficiary_id=b["id"], facility_id=b["facility"], index_patient_id=ip.index_patient_id if ip else None, registered_by=coord,
                             name=b["name"], age=b["age"], gender=b["sex"], mobile=b["mobile"], whatsapp_no=b.get("whatsapp", b["mobile"]) or None, language=b["lang"],
                             ben_type=b["type"], relation_to_index=b.get("relation") or None, own_nikshay_id=b.get("nikshay"), symptoms=b.get("symptoms"),
                             status=BEN_STATUS.get(b["status"], b["status"]), enrolled_on=D(b["enrolled"])))
        db.flush()
        add_all(m.BeneficiaryCondition(beneficiary_id=b["id"], condition_id=cond[c].condition_id) for c in b.get("conditions", []))
        minor = b["age"] < 18
        add(m.Consent(beneficiary_id=b["id"], given_by="Guardian" if minor else "Self", guardian_name=(b.get("index") or {}).get("name", "Parent / guardian") if minor else None,
                         consent_text_version="v1", given_at=datetime.combine(D(b["enrolled"]), datetime.min.time()).replace(hour=10), recorded_by=coord))
    ben_fac = {b["id"]: b["facility"] for b in d["beneficiaries"]}

    # vouchers and results
    def lab_for(test, facility):  # same rule as the prototype: a lab in the same state, the facility's district first
        dist = district_of_fac[facility]
        labs = [x for x in d["labs"] if test in x["tests"] and state_of_district[x["district"]] == state_of_district[dist]]
        labs.sort(key=lambda x: (x["district"] != dist, x["id"]))
        return labs[0]["id"]
    lab_user = {u.lab_id: u.user_id for u in user.values() if u.lab_id}
    for v in d["vouchers"]:
        lab = v.get("lab") or lab_for(v["test"], ben_fac[v["ben"]])
        issued = D(v["issued"])
        add(m.Voucher(voucher_id=v["id"], beneficiary_id=v["ben"], test_id=v["test"], lab_id=lab, issued_by=fac[ben_fac[v["ben"]]].coordinator_user_id,
                         qr_token=secrets.token_hex(16), issued_on=issued, valid_till=issued + timedelta(days=d["settings"]["voucherValidityDays"]),
                         status=VOUCHER_STATUS.get(v["status"], v["status"]), channel=v.get("channel", "WhatsApp"),
                         used_at=datetime.combine(D(v["used"]), datetime.min.time()).replace(hour=11) if v.get("used") else None, used_by=lab_user.get(lab) if v.get("used") else None))
        db.flush()
        if v.get("used"):
            res = m.LabResult(voucher_id=v["id"], lab_id=lab, entered_by=lab_user.get(lab), test_done_on=D(v["used"]),
                              option_id=option[(v["test"], v["result"])].option_id if v.get("result") else None, reported_on=D(v.get("resultDate")),
                              status="Pending" if not v.get("result") else "Edited" if v.get("corrected") else "Complete")
            add(res); db.flush()
            if v.get("corrected"):
                c = v["corrected"]
                add(m.ResultCorrection(result_id=res.result_id, old_option_id=option[(v["test"], c["from"])].option_id, new_option_id=res.option_id, reason=c["reason"],
                                          corrected_by=lab_user.get(lab), corrected_at=datetime.combine(D(c["on"]), datetime.min.time()).replace(hour=15)))

    # teleconsultations and prescriptions
    rx_of = {}
    for c in d["consults"]:
        add(m.Teleconsult(consult_id=c["id"], beneficiary_id=c["ben"], doctor_id=doctor_by_name[c["doctor"]], coordinator_user_id=uid(c["coordinator"]), coordinator_name=c["coordinator"],
                             reason=c["reason"], status=c["status"], slot_minutes=c["slotMins"], scheduled_at=DT(c.get("when")), meet_link=c.get("meet") or None,
                             duration_min=int(re.sub(r"\D", "", c["duration"])) if c.get("duration") else None, summary=c.get("summary") or None, is_recorded=c["status"] == "Completed"))
        db.flush()
        add_all(m.ConsultSlot(consult_id=c["id"], proposed_at=DT(s), is_chosen=s == c.get("when")) for s in dict.fromkeys(c.get("slots", [])))
        add_all(m.ConsultEvent(consult_id=c["id"], at=DT(e["at"]), by_name=e.get("by"), kind=e.get("kind"), text=e["text"][:300]) for e in c.get("timeline", []))
        if c.get("rx"):
            r = c["rx"]
            p = m.Prescription(consult_id=c["id"], regimen_id=r.get("regimen") or None, rx_no=r["no"], weight_kg=r.get("weight") or None, medicines_json=json.dumps(r.get("meds", []), ensure_ascii=False),
                               advice_json=json.dumps(r.get("advice", []), ensure_ascii=False), note=r.get("note") or None, signed_by=doctor_by_name.get(r.get("signedBy")), signed_at=DT(r.get("signedAt")))
            add(p); db.flush(); rx_of[c["ben"]] = p.prescription_id

    # TPT courses with a dose calendar
    regimen = {r["id"]: r for r in d["regimens"]}
    for t in d["tpt"]:
        r = regimen[t["regimen"]]
        course = m.TptCourse(beneficiary_id=t["ben"], regimen_id=t["regimen"], doctor_id=doctor_by_name.get(t["doctor"]), prescription_id=rx_of.get(t["ben"]), start_date=D(t["start"]),
                             status=t["status"], end_date=D(t["start"]) + timedelta(days=r["step"] * (r["doses"] - 1)) if t["status"] == "Completed" else None)
        add(course); db.flush()
        for n in range(1, r["doses"] + 1):
            due = D(t["start"]) + timedelta(days=r["step"] * (n - 1))
            done = t["status"] == "Completed"
            if due > TODAY and not done: status = "Pending"
            elif due == TODAY and t.get("pendingToday") and not done: status = "Pending"
            else: status = "Missed" if n in t.get("missed", []) else "Taken"
            add(m.DoseLog(course_id=course.course_id, dose_no=n, due_date=due, status=status, reported_via="WhatsApp" if status == "Taken" else None,
                             reported_at=datetime.combine(due, datetime.min.time()).replace(hour=8, minute=20) if status == "Taken" else None))

    # calls, templates, settings, activity
    add_all(m.CallLog(call_id=c["id"], beneficiary_id=c["ben"], called_by=uid(c["by"]), caller_name=c["by"], reason=c["reason"], started_at=DT(c["when"]), duration_secs=c["secs"],
                         outcome=c["outcome"], is_recorded=bool(c.get("recorded")), notes=c.get("notes") or None, follow_up_on=D(c.get("followUp"))) for c in d["calls"])
    add_all(m.MessageTemplate(template_id=t["id"], name=t["name"], category=t["category"], approval_status=t["status"], languages=t.get("lang"), body=t["body"],
                                 buttons=json.dumps(t["buttons"], ensure_ascii=False) if t.get("buttons") else None) for t in d["templates"])
    add_all(m.Setting(setting_key=k, value=json.dumps(v, ensure_ascii=False) if not isinstance(v, str) else v, updated_by=admin) for k, v in d["settings"].items())
    add_all(m.ActivityLog(user_id=uid(a["user"]), user_name=a["user"], role_name=a.get("role"), at=DT(a["at"]), app=a["app"], ip_address=a.get("ip"), action=a["action"],
                             detail=(a.get("detail") or "")[:300], ref_type="ref" if a.get("ref") else None, ref_id=a.get("ref") or None) for a in d.get("activity", []))
    db.commit()
    return {t.name: db.execute(select(m.func.count()).select_from(t)).scalar() for t in m.Base.metadata.sorted_tables}


if __name__ == "__main__":
    password = os.environ.get("SEED_PASSWORD") or dict(line.split("=", 1) for line in Path(".env").read_text().splitlines() if "=" in line).get("SEED_PASSWORD")
    if not password:
        raise SystemExit("Set SEED_PASSWORD in backend/.env first.")
    url = sys.argv[1] if len(sys.argv) > 1 else settings.database_url
    with Session(create_engine(url)) as session:
        counts = seed(session, password)
    for name, n in counts.items():
        if n: print(f"{name:24}{n}")
