"""Bulk import, dashboard, alerts, and the manual trigger for the daily jobs."""
import csv
import io
import json
from collections import Counter
from datetime import date, timedelta

from fastapi import APIRouter, Depends, File, Query, UploadFile
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import jobs
from .. import models as m
from ..db import get_db
from ..deps import Caller, facility_ids_in_scope, mis_user, super_admin
from ..errors import Problem, friendly, mobile_problem
from ..security import local_today, utcnow
from ..services.common import audit, csv_response, get_setting, next_id
from .beneficiaries import CONSENT_VERSION, BeneficiaryIn
from .tpt import adherence

router = APIRouter(tags=["Import, dashboard and alerts"])
HEAD = ["Name", "Age", "Gender (M/F/T)", "Mobile (10 digits)", "Language", "Type (HHC / HR)", "Index patient name (HHC)", "Index Ni-kshay ID (HHC)", "Condition (HR)", "Facility code", "Consent taken (Yes)", "Guardian name (under 18)"]
# Added on 30 Nov 2026. Optional, and read only when the file has both headings, so templates filled before then still work.
VISIT_HEAD = ["Test at (Lab / Home)", "Home address"]
HEAD += VISIT_HEAD
MAX_ROWS = 5000


# ---------------------------------------------------------------- bulk import
@router.get("/imports/template", summary="Bulk import template (CSV, opens in Excel)")
def template(caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    scope = facility_ids_in_scope(db, caller)
    facs = db.scalars(select(m.Facility).where(m.Facility.is_active).order_by(m.Facility.facility_id)).all()
    facs = [f for f in facs if scope is None or f.facility_id in scope]
    code = facs[0].facility_id if facs else "F01"
    rows = [["Example Person", 34, "F", "9840000000", "Tamil", "HHC", "Index Person", "202600001", "", code, "Yes", "", "Lab", ""],
            ["Example Elder", 61, "M", "9840000001", "Tamil", "HR", "", "", "Diabetes", code, "Yes", "", "Home", "12 Example Street, Example Nagar, 600001"],
            [], ["Delete the example rows and everything below this line before uploading."]]
    rows += [[f"Facility code {f.facility_id} = {f.name}"] for f in facs] + [[f"Condition: {c}"] for c in db.scalars(select(m.RiskCondition.name).order_by(m.RiskCondition.name))]
    return csv_response("TB-Shield-beneficiary-import-template.csv", HEAD, rows)


def _check_rows(db: Session, caller: Caller, text: str) -> list[dict]:
    scope = facility_ids_in_scope(db, caller)
    facilities = set(db.scalars(select(m.Facility.facility_id).where(m.Facility.is_active)))
    conditions = {n.lower(): i for i, n in db.execute(select(m.RiskCondition.condition_id, m.RiskCondition.name))}
    existing = {(n.lower(), mob, t) for n, mob, t in db.execute(select(m.Beneficiary.name, m.Beneficiary.mobile, m.Beneficiary.ben_type))}
    try:
        reader = iter(list(csv.reader(io.StringIO(text.lstrip("\ufeff"), newline=""))))     # read fully here, so a damaged file is refused cleanly
    except csv.Error:
        raise Problem(422, "The file is not a readable CSV. Save it as CSV (UTF-8) from the template and upload it again.", "bad_file_type")
    header = next(reader, None)
    if not header or [h.strip().lower() for h in header[:10]] != [h.lower() for h in HEAD[:10]]:
        raise Problem(422, "The first row does not match the template. Download the template and use its columns.", "bad_template")
    with_visit = [h.strip().lower() for h in header[12:14]] == [h.lower() for h in VISIT_HEAD]
    out, seen = [], set()
    for line, cells in enumerate(reader, start=2):
        cells = [c.strip() for c in cells[:14 if with_visit else 12]] + [""] * 14
        if not any(cells): continue
        if len(out) >= MAX_ROWS: raise Problem(422, f"The file has more than {MAX_ROWS} rows.", "too_many_rows")
        name, age, gender, mobile, lang, typ, iname, inik, cond, fac, consent, guardian, place, address = cells[:14]
        issues, data = [], None
        age_n = int(age) if age.isascii() and age.isdigit() and len(age) <= 3 else None
        if age_n is None: issues.append("Age must be a number")
        if fac not in facilities: issues.append(f"Unknown facility code {fac or '(blank)'}")
        elif scope is not None and fac not in scope: issues.append("Facility is outside your state")
        cond_ids = [conditions[c.strip().lower()] for c in cond.split(";") if c.strip().lower() in conditions]
        if cond and len(cond_ids) != len([c for c in cond.split(";") if c.strip()]): issues.append("Unknown condition")
        if consent.lower() not in ("yes", "y"): issues.append("Consent not recorded")
        if why := mobile_problem(mobile): issues.append(why)
        if place.capitalize() not in ("", "Lab", "Home"): issues.append("Test at must be Lab or Home, or left empty")
        if not issues:
            try:
                data = BeneficiaryIn(facility_id=fac, name=name, age=age_n, gender=gender.upper(), mobile=mobile, language=lang or "English", ben_type=typ.upper(),
                                     index_patient={"nikshay_id": inik, "name": iname} if (iname or inik) else None, condition_ids=cond_ids, consent_given=True,
                                     consent_by="Guardian" if age_n < 18 else "Self", guardian_name=guardian or None,
                                     test_location=place.capitalize() or None, address=address or None).model_dump(mode="json")
            except ValidationError as e:
                issues += [(str(x["loc"][-1]).replace("_", " ").capitalize() + ": " if x["loc"] else "") + friendly(".".join(str(p) for p in x["loc"]), x["msg"]) for x in e.errors()]
        key = (" ".join(name.split()).lower(), mobile, typ.upper())
        if key in existing: issues.append(f"Already registered as a {'household contact' if typ.upper() == 'HHC' else 'high-risk individual'} with this name and mobile number")
        elif key in seen: issues.append("Repeated in this file")
        seen.add(key)
        out.append({"row": line, "name": name, "age": age, "gender": gender, "mobile": mobile, "type": typ, "facility": fac, "issues": issues, "data": data if not issues else None, "cells": cells[:14]})
    if not out: raise Problem(422, "The file has no rows to import.", "empty_file")
    return out


def _batch(db: Session, caller: Caller, import_id: int) -> m.ImportBatch:
    b = db.get(m.ImportBatch, import_id)
    if not b or (b.uploaded_by != caller.user.user_id and not caller.is_super): raise Problem(404, "Import not found.", "not_found")
    return b


@router.post("/imports", status_code=201, summary="Upload a filled template; every row is checked, nothing is saved yet")
async def upload(file: UploadFile = File(...), caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    raw = await file.read(5 * 1024 * 1024 + 1)
    if len(raw) > 5 * 1024 * 1024: raise Problem(413, "The file is larger than 5 MB.", "file_too_large")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise Problem(422, "Save the file as CSV (UTF-8) and upload it again.", "bad_file_type")
    rows = _check_rows(db, caller, text)
    ok = sum(not r["issues"] for r in rows)
    batch = m.ImportBatch(uploaded_by=caller.user.user_id, file_name=(file.filename or "upload.csv")[-120:], rows_total=len(rows), rows_rejected=len(rows) - ok, rows_json=json.dumps(rows, ensure_ascii=False))
    db.add(batch); db.flush()
    audit(db, caller, "Registration", f"Uploaded {batch.file_name} for import: {ok} ready, {len(rows) - ok} need attention", "import", str(batch.import_batch_id)); db.commit()
    return {"import_id": batch.import_batch_id, "file_name": batch.file_name, "rows_total": len(rows), "rows_ready": ok, "rows_with_issues": len(rows) - ok,
            "rows": [{k: r[k] for k in ("row", "name", "age", "gender", "mobile", "type", "facility", "issues")} for r in rows]}


@router.post("/imports/{import_id}/commit", summary="Import the rows that passed the check")
def commit(import_id: int, caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    batch = _batch(db, caller, import_id)
    if batch.committed_at: raise Problem(409, "This file was already imported.", "already_imported")
    made = []
    for r in json.loads(batch.rows_json):
        d = r["data"]
        if not d: continue
        name = " ".join(d["name"].split())
        if db.scalar(select(m.Beneficiary.beneficiary_id).where(m.Beneficiary.name == name, m.Beneficiary.mobile == d["mobile"], m.Beneficiary.ben_type == d["ben_type"])): continue     # registered since the upload
        index = None
        if d["index_patient"]:
            index = db.scalar(select(m.IndexPatient).where(m.IndexPatient.nikshay_id == d["index_patient"]["nikshay_id"]))
            if not index:
                index = m.IndexPatient(nikshay_id=d["index_patient"]["nikshay_id"], name=d["index_patient"]["name"], facility_id=d["facility_id"]); db.add(index); db.flush()
        b = m.Beneficiary(beneficiary_id=next_id(db, m.Beneficiary.beneficiary_id, "BEN-"), facility_id=d["facility_id"], index_patient_id=index.index_patient_id if index else None, import_batch_id=batch.import_batch_id,
                          registered_by=caller.user.user_id, name=name, age=d["age"], gender=d["gender"], mobile=d["mobile"], whatsapp_no=d["mobile"], language=d["language"], ben_type=d["ben_type"], enrolled_on=local_today(),
                          address=d.get("address"), test_location=d.get("test_location"))
        db.add(b); db.flush()
        db.add_all(m.BeneficiaryCondition(beneficiary_id=b.beneficiary_id, condition_id=c) for c in set(d["condition_ids"]))
        db.add(m.Consent(beneficiary_id=b.beneficiary_id, given_by=d["consent_by"], guardian_name=d["guardian_name"], consent_text_version=CONSENT_VERSION, given_at=utcnow(), recorded_by=caller.user.user_id))
        made.append(b.beneficiary_id)
    batch.rows_imported, batch.committed_at, batch.rows_json = len(made), utcnow(), json.dumps([r for r in json.loads(batch.rows_json) if r["issues"]], ensure_ascii=False)
    audit(db, caller, "Registration", f"Imported {len(made)} beneficiaries from {batch.file_name}", "import", str(import_id)); db.commit()
    return {"import_id": import_id, "imported": len(made), "beneficiary_ids": made}


@router.get("/imports/{import_id}/errors", summary="Rows that need attention, as CSV, with what to fix")
def errors(import_id: int, caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    bad = [r for r in json.loads(_batch(db, caller, import_id).rows_json or "[]") if r["issues"]]
    return csv_response(f"import-{import_id}-error-rows.csv", ["Row in file"] + HEAD + ["What to fix"], [[r["row"]] + (r["cells"] + [""] * len(HEAD))[:len(HEAD)] + ["; ".join(r["issues"])] for r in bad])


# ---------------------------------------------------------------- dashboard
def _snapshot(db: Session, caller: Caller, state, district, facility, date_from, date_to) -> dict:
    facs = db.execute(select(m.Facility, m.District.state_id).join(m.District, m.District.district_id == m.Facility.district_id)).all()
    scope = facility_ids_in_scope(db, caller)
    fac = {f.facility_id: f for f, s in facs if (scope is None or f.facility_id in scope) and (not state or s == state) and (not district or f.district_id == district) and (not facility or f.facility_id == facility)}
    within = lambda d: d is not None and (not date_from or d >= date_from) and (not date_to or d <= date_to)  # noqa: E731
    all_bens = {b.beneficiary_id: b for b in db.scalars(select(m.Beneficiary).where(~m.Beneficiary.is_deleted)) if b.facility_id in fac}
    bens = {i: b for i, b in all_bens.items() if within(b.enrolled_on)}
    vouchers = [v for v in db.scalars(select(m.Voucher)) if v.beneficiary_id in all_bens and within(v.issued_on) and v.status != "Cancelled"]
    vid = {v.voucher_id: v for v in vouchers}
    options = {o.option_id: o for o in db.scalars(select(m.TestResultOption))}
    kinds = {t.test_id: t for t in db.scalars(select(m.TestType))}
    results = [r for r in db.scalars(select(m.LabResult)) if r.voucher_id in vid]
    courses = [c for c in db.scalars(select(m.TptCourse)) if c.beneficiary_id in all_bens and within(c.start_date)]
    positive = lambda r: r.option_id and options[r.option_id].is_positive  # noqa: E731
    tbi_pos = {vid[r.voucher_id].beneficiary_id for r in results if positive(r) and kinds[vid[r.voucher_id].test_id].test_kind == "TB infection"}
    tested = {vid[r.voucher_id].beneficiary_id for r in results if r.status != "Pending"}
    adh = [a["percent"] for a in (adherence(db, c) for c in courses) if a["percent"] is not None]
    by_test = []
    for t in kinds.values():
        vs = [v for v in vouchers if v.test_id == t.test_id]
        rs = [r for r in results if vid[r.voucher_id].test_id == t.test_id]
        by_test.append({"test_id": t.test_id, "name": t.short_name, "issued": len(vs), "done": sum(r.status != "Pending" for r in rs), "report_pending": sum(r.status == "Pending" for r in rs),
                        "unused": sum(v.status == "Issued" for v in vs), "expired": sum(v.status == "Expired" for v in vs), "positive": sum(bool(positive(r)) for r in rs)})
    labs = {x.lab_id: x for x in db.scalars(select(m.Lab))}
    by_lab = []
    for lab_id, rs in sorted({k: [r for r in results if r.lab_id == k] for k in {r.lab_id for r in results}}.items()):
        days = [(r.reported_on - r.test_done_on).days for r in rs if r.reported_on]
        by_lab.append({"lab_id": lab_id, "name": labs[lab_id].name, "tests_done": sum(r.status != "Pending" for r in rs), "report_pending": sum(r.status == "Pending" for r in rs), "edited": sum(r.status == "Edited" for r in rs),
                       "average_days_to_report": round(sum(days) / len(days), 1) if days else None})
    weeks = Counter((b.enrolled_on - timedelta(days=b.enrolled_on.weekday())) for b in bens.values())
    on_tpt, done = {c.beneficiary_id for c in courses if c.status == "On treatment"}, {c.beneficiary_id for c in courses if c.status == "Completed"}
    return {
        "filters": {"state": state, "district": district, "facility": facility, "from": date_from, "to": date_to},
        "cards": {"registered": len(bens), "household_contacts": sum(b.ben_type == "HHC" for b in bens.values()), "high_risk": sum(b.ben_type == "HR" for b in bens.values()), "vouchers_issued": len(vouchers),
                  "tests_done": sum(r.status != "Pending" for r in results), "reports_pending": sum(r.status == "Pending" for r in results), "tbi_positive": len(tbi_pos), "on_tpt": len(on_tpt),
                  "tpt_completed": len(done), "average_adherence_percent": round(sum(adh) / len(adh)) if adh else None},
        "cascade": [{"step": s, "count": n} for s, n in (("Registered", len(bens)), ("Voucher issued", len({v.beneficiary_id for v in vouchers})), ("Tested", len(tested)), ("TB infection positive", len(tbi_pos)),
                                                         ("Started TPT", len({c.beneficiary_id for c in courses})), ("Completed TPT", len(done)))],
        "by_test": by_test, "by_lab": by_lab,
        "by_facility": [{"facility_id": f.facility_id, "name": f.name, "registered": sum(b.facility_id == f.facility_id for b in bens.values()), "tested": sum(all_bens[i].facility_id == f.facility_id for i in tested),
                         "on_tpt": sum(all_bens[i].facility_id == f.facility_id for i in on_tpt)} for f in fac.values()],
        "registrations_by_week": [{"week_starting": w, "count": n} for w, n in sorted(weeks.items())],
        "status_counts": dict(Counter(b.status for b in bens.values())),
    }


@router.get("/dashboard/summary", summary="Dashboard numbers and chart series, filtered by place and period")
def summary(state: str | None = None, district: str | None = None, facility: str | None = None, date_from: date | None = Query(None, alias="from"), date_to: date | None = Query(None, alias="to"),
            caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    """The period applies to beneficiaries by registration date, vouchers by issue date and TPT by start date."""
    if date_from and date_to and date_from > date_to: raise Problem(422, "The From date is after the To date.", "invalid_input")
    return _snapshot(db, caller, state, district, facility, date_from, date_to)


@router.get("/dashboard/export", summary="Dashboard figures as CSV")
def export(state: str | None = None, district: str | None = None, facility: str | None = None, date_from: date | None = Query(None, alias="from"), date_to: date | None = Query(None, alias="to"),
           caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    s = _snapshot(db, caller, state, district, facility, date_from, date_to)
    rows = [["Summary", k.replace("_", " ").capitalize(), v] for k, v in s["cards"].items()] + [["Care cascade", c["step"], c["count"]] for c in s["cascade"]]
    rows += [[f"Test: {t['name']}", k.replace("_", " ").capitalize(), t[k]] for t in s["by_test"] for k in ("issued", "done", "report_pending", "unused", "expired", "positive")]
    rows += [[f"Facility: {f['name']}", k.replace("_", " ").capitalize(), f[k]] for f in s["by_facility"] for k in ("registered", "tested", "on_tpt")]
    rows += [[f"Lab: {x['name']}", k.replace("_", " ").capitalize(), x[k]] for x in s["by_lab"] for k in ("tests_done", "report_pending", "edited", "average_days_to_report")]
    audit(db, caller, "Export", "Exported dashboard figures to CSV"); db.commit()
    return csv_response("dashboard.csv", ["Section", "Measure", "Value"], rows)


# ---------------------------------------------------------------- alerts (the bell)
@router.get("/alerts", summary="Things that need attention now, most urgent first")
def alerts(caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    scope, today, items = facility_ids_in_scope(db, caller), local_today(), []
    bens = {b.beneficiary_id: b for b in db.scalars(select(m.Beneficiary).where(~m.Beneficiary.is_deleted)) if scope is None or b.facility_id in scope}
    add = lambda level, title, detail, ben, ref_type, ref_id: items.append({"level": level, "title": title, "detail": detail, "beneficiary_id": ben, "ref_type": ref_type, "ref_id": ref_id})  # noqa: E731
    limit = int(get_setting(db, "escalateAfterMissed", "3"))
    for c in db.scalars(select(m.TptCourse).where(m.TptCourse.status == "On treatment")):
        if c.beneficiary_id in bens and (a := adherence(db, c))["missed_in_a_row"] >= limit:
            add("high", f"{bens[c.beneficiary_id].name} missed {a['missed_in_a_row']} doses in a row", "Call the beneficiary", c.beneficiary_id, "tpt", str(c.course_id))
    labs = {x.lab_id: x.name for x in db.scalars(select(m.Lab))}
    off = {(lt.lab_id, lt.test_id) for lt in db.scalars(select(m.LabTest).where(~m.LabTest.doing_now))}
    closed = set(db.scalars(select(m.Lab.lab_id).where(~m.Lab.is_active)))
    for v in db.scalars(select(m.Voucher).where(m.Voucher.status == "Issued")):
        if v.beneficiary_id not in bens: continue
        if (v.lab_id, v.test_id) in off or v.lab_id in closed:
            add("high", f"Change lab: {v.test_id} voucher for {bens[v.beneficiary_id].name}", f"{labs[v.lab_id]} has stopped this test for now", v.beneficiary_id, "voucher", v.voucher_id)
        elif 0 <= (left := (v.valid_till - today).days) <= 5:
            add("medium", f"Voucher {v.voucher_id} expires in {left} day(s)", f"{bens[v.beneficiary_id].name} · {v.test_id}", v.beneficiary_id, "voucher", v.voucher_id)
    rows = db.execute(select(m.LabResult, m.Voucher).join(m.Voucher, m.Voucher.voucher_id == m.LabResult.voucher_id)).all()
    opts = {o.option_id: o for o in db.scalars(select(m.TestResultOption))}
    for r, v in rows:
        if v.beneficiary_id not in bens: continue
        name = bens[v.beneficiary_id].name
        if r.status == "Pending":
            add("medium", f"Report pending: {v.test_id} for {name}", f"{labs[r.lab_id]} · test done {r.test_done_on:%d %b}", v.beneficiary_id, "voucher", v.voucher_id)
        elif r.updated_at.date() >= today - timedelta(days=3):
            o = opts[r.option_id]
            add("high" if o.is_positive else "low", f"{'Corrected' if r.status == 'Edited' else 'New'} result: {v.test_id} {o.label} – {name}", f"Uploaded by {labs[r.lab_id]}", v.beneficiary_id, "voucher", v.voucher_id)
    nudge = timedelta(hours=int(get_setting(db, "consultDoctorNudgeHours", "4")))
    for c in db.scalars(select(m.Teleconsult).where(m.Teleconsult.status.in_(("Awaiting doctor", "Awaiting patient")))):
        if c.beneficiary_id in bens and utcnow() - c.updated_at > nudge:
            add("medium", f"Teleconsultation {c.consult_id}: {c.status.lower()}", bens[c.beneficiary_id].name, c.beneficiary_id, "consult", c.consult_id)
    for b in bens.values():
        if b.status == "TBI positive":
            add("medium", f"TPT decision pending for {b.name}", "TB infection positive – awaiting the doctor's decision", b.beneficiary_id, "beneficiary", b.beneficiary_id)
    order = {"high": 0, "medium": 1, "low": 2}
    items.sort(key=lambda i: order[i["level"]])
    return {"count": len(items), "items": items}


@router.post("/jobs/run", summary="Run the daily jobs now (expiry, missed doses, reminders, overdue reports)")
def run_jobs(caller: Caller = Depends(super_admin), db: Session = Depends(get_db)):
    return jobs.run_all(db)
