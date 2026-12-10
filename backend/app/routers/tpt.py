"""TPT courses and the dose calendar (adherence)."""
import json
import math
from datetime import date, timedelta

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models as m
from ..db import get_db
from ..deps import Caller, check_facility, facility_ids_in_scope, mis_user
from ..errors import Problem
from ..security import local_today, to_local, utcnow
from ..services.common import audit, end_of_day, get_setting, paged, queue_message
from ..services.sender import REASONS, label
from .beneficiaries import get_ben

router = APIRouter(tags=["TPT and adherence"])


class StartIn(BaseModel):
    regimen_id: str
    doctor_id: str | None = None
    start_date: date | None = None
    prescription_id: int | None = None
    reminder_time: str | None = Field(None, pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")
    decision_basis: str | None = Field(None, max_length=200)
    assessment: dict | None = None


class CoursePatch(BaseModel):
    status: str = Field(pattern="^(On treatment|Completed|LTFU|Stopped)$")
    end_date: date | None = None
    outcome: str | None = Field(None, max_length=80)
    remarks: str | None = Field(None, max_length=300)


class DoseIn(BaseModel):
    dose_no: int = Field(ge=1)
    status: str = Field(pattern="^(Taken|Missed|Pending)$")
    reported_via: str = Field("Web MIS", pattern="^(WhatsApp|SMS|Call|Web MIS)$")
    reason_not_taken: str | None = Field(None, max_length=120)
    side_effect: str | None = Field(None, max_length=120)


def doses_needed(reg: m.Regimen) -> int:
    """Doses that count as a completed course: 90% for a weekly regimen (11 of 12), 80% for a daily one (144 of 180)."""
    return math.ceil(reg.total_doses * (0.9 if reg.frequency == "Weekly" else 0.8) - 1e-9)


def adherence(db: Session, course: m.TptCourse) -> dict:
    today = local_today()
    doses = db.scalars(select(m.DoseLog).where(m.DoseLog.course_id == course.course_id).order_by(m.DoseLog.dose_no)).all()
    due = [d for d in doses if d.due_date <= today]
    taken, missed = sum(d.status == "Taken" for d in doses), sum(d.status == "Missed" for d in doses)
    streak = 0
    for d in reversed([d for d in due if d.status != "Pending"]):       # consecutive misses up to now
        if d.status != "Missed": break
        streak += 1
    answered = taken + missed
    return {"total": len(doses), "due": len(due), "taken": taken, "missed": missed, "pending_today": any(d.due_date == today and d.status == "Pending" for d in doses),
            "percent": round(100 * taken / answered) if answered else None, "missed_in_a_row": streak,
            "next_due": next((d.due_date for d in doses if d.status == "Pending" and d.due_date >= today), None)}


def course_out(db: Session, c: m.TptCourse, with_doses: bool = False) -> dict:
    b, reg = db.get(m.Beneficiary, c.beneficiary_id), db.get(m.Regimen, c.regimen_id)
    doc = db.get(m.Doctor, c.doctor_id) if c.doctor_id else None
    out = {"course_id": c.course_id, "beneficiary_id": b.beneficiary_id, "beneficiary_name": b.name, "facility_id": b.facility_id, "regimen_id": c.regimen_id, "regimen_name": reg.name,
           "doctor": doc.name if doc else None, "start_date": c.start_date, "end_date": c.end_date, "status": c.status, "outcome": c.outcome, "outcome_remarks": c.outcome_remarks,
           "reminder_time": c.reminder_time, "decision_basis": c.decision_basis, "doses_needed": doses_needed(reg), "adherence": adherence(db, c)}
    if with_doses:
        out["doses"] = [{"dose_no": d.dose_no, "due_date": d.due_date, "status": d.status, "reported_via": d.reported_via, "reported_at": d.reported_at, "reason_not_taken": d.reason_not_taken,
                         "side_effect": d.side_effect} for d in db.scalars(select(m.DoseLog).where(m.DoseLog.course_id == c.course_id).order_by(m.DoseLog.dose_no))]
    return out


def get_course(db: Session, caller: Caller, course_id: int) -> m.TptCourse:
    c = db.get(m.TptCourse, course_id)
    if not c: raise Problem(404, "TPT course not found.", "not_found")
    get_ben(db, caller, c.beneficiary_id)
    return c


def record_dose(db: Session, course: m.TptCourse, dose: m.DoseLog, status: str, via: str, reason: str | None = None, side_effect: str | None = None) -> None:
    """Shared by the MIS and the WhatsApp reply handler. Finishes the course when enough doses are taken and none is left."""
    dose.status, dose.reported_via = status, (via if status != "Pending" else None)
    dose.reported_at = utcnow() if status != "Pending" else None
    dose.reason_not_taken, dose.side_effect = (reason if status == "Missed" else None), side_effect
    db.flush()
    reg = db.get(m.Regimen, course.regimen_id)
    doses = db.scalars(select(m.DoseLog).where(m.DoseLog.course_id == course.course_id)).all()
    if not any(d.status == "Pending" and d.due_date < local_today() for d in doses):      # every past dose is answered: the task to call is done
        for t in db.scalars(select(m.Task).where(m.Task.kind == "Dose not confirmed", m.Task.ref_id == str(course.course_id), m.Task.status == "Open")): t.status = "Done"
    taken = sum(d.status == "Taken" for d in doses)
    if course.status == "On treatment" and taken >= doses_needed(reg) and not any(d.status == "Pending" for d in doses):
        course.status, course.end_date = "Completed", local_today()
        ben = db.get(m.Beneficiary, course.beneficiary_id)
        ben.status = "Completed"
        queue_message(db, "tpt_complete", ben, {"name": ben.name, "taken": taken, "total": reg.total_doses}, "tpt", str(course.course_id))


@router.get("/tpt", summary="TPT courses in scope with adherence")
def list_courses(status: str | None = None, regimen: str | None = None, facility: str | None = None, page: int = Query(1, ge=1, le=100000), size: int = Query(25, ge=1, le=200),
                 caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    q = select(m.TptCourse).join(m.Beneficiary, m.Beneficiary.beneficiary_id == m.TptCourse.beneficiary_id).order_by(m.TptCourse.start_date.desc(), m.TptCourse.course_id.desc())
    scope = facility_ids_in_scope(db, caller)
    if scope is not None: q = q.where(m.Beneficiary.facility_id.in_(scope))
    if status: q = q.where(m.TptCourse.status == status)
    if regimen: q = q.where(m.TptCourse.regimen_id == regimen)
    if facility: q = q.where(m.Beneficiary.facility_id == facility)
    return paged(db, q, page, size, lambda r: course_out(db, r[0]))


CLINICAL_DECISION = "Clinical decision (treat without test)"


def results_stop_tpt(db: Session, beneficiary_id: str, decision_basis: str | None) -> None:
    """Lab results that stop a TPT start (PMTPT 2021), judged on the latest reported result of each test:
    - chest X-ray "Abnormal – suggestive of TB": active TB must be excluded first, whatever the basis;
    - TB infection test(s) Negative with none Positive: only on the doctor's clinical decision to treat without a test.
    A Normal chest X-ray, or no result at all, stops nothing."""
    rows = db.execute(select(m.Voucher.test_id, m.TestResultOption.label, m.TestResultOption.is_positive)
                      .join(m.LabResult, m.LabResult.voucher_id == m.Voucher.voucher_id).join(m.TestResultOption, m.TestResultOption.option_id == m.LabResult.option_id)
                      .where(m.Voucher.beneficiary_id == beneficiary_id, m.LabResult.status != "Pending").order_by(m.LabResult.reported_on, m.LabResult.result_id)).all()
    latest = {test_id: (label, positive) for test_id, label, positive in rows}
    xray = latest.pop("CXR", None)
    if xray and "suggestive of tb" in xray[0].lower():
        raise Problem(409, "The chest X-ray is abnormal and suggestive of TB. TPT cannot be started until active TB is ruled out and a new X-ray result is recorded.", "xray_suggests_tb")
    if latest and not any(positive for _, positive in latest.values()) and any(label.lower().startswith("negative") for label, _ in latest.values()) and (decision_basis or "").strip() != CLINICAL_DECISION:
        raise Problem(409, f"The TB infection test is negative. TPT can be started only on the doctor's clinical decision: choose \"{CLINICAL_DECISION}\" as the basis.", "tbi_negative")


@router.post("/beneficiaries/{beneficiary_id}/tpt", status_code=201, summary="Start TPT: creates the course and its dose calendar")
def start(beneficiary_id: str, body: StartIn, caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    b = get_ben(db, caller, beneficiary_id)
    reg = db.get(m.Regimen, body.regimen_id)
    if not reg: raise Problem(404, "Regimen not found.", "not_found")
    if db.scalar(select(m.TptCourse.course_id).where(m.TptCourse.beneficiary_id == b.beneficiary_id, m.TptCourse.status == "On treatment")):
        raise Problem(409, f"{b.name} is already on TPT.", "already_on_tpt")
    results_stop_tpt(db, b.beneficiary_id, body.decision_basis)
    doctor = db.get(m.Doctor, body.doctor_id) if body.doctor_id else None
    if body.doctor_id and not doctor: raise Problem(404, "Doctor not found.", "not_found")
    if doctor: check_facility(db, caller, doctor.facility_id)
    if doctor and doctor.facility_id != b.facility_id:
        raise Problem(409, f"{doctor.name} is not a doctor of this beneficiary's facility. Choose a doctor of the beneficiary's facility.", "doctor_other_facility")
    if body.prescription_id and not db.get(m.Prescription, body.prescription_id): raise Problem(404, "Prescription not found.", "not_found")
    start_date = body.start_date or local_today()
    ahead = (start_date - local_today()).days
    if ahead < 0: raise Problem(422, "The start date cannot be in the past. Choose today or a later date.", "start_in_past")
    if ahead > 30: raise Problem(422, "The start date can be today or up to 30 days ahead.", "invalid_input")
    c = m.TptCourse(beneficiary_id=b.beneficiary_id, regimen_id=reg.regimen_id, doctor_id=body.doctor_id, prescription_id=body.prescription_id, start_date=start_date,
                    reminder_time=body.reminder_time, decision_basis=(body.decision_basis or "").strip() or None, assessment_json=json.dumps(body.assessment, ensure_ascii=False)[:4000] if body.assessment else None)
    db.add(c); db.flush()
    db.add_all(m.DoseLog(course_id=c.course_id, dose_no=n, due_date=start_date + timedelta(days=reg.dose_interval_days * (n - 1))) for n in range(1, reg.total_doses + 1))
    b.status = "On TPT"
    queue_message(db, "tpt_start", b, {"name": b.name, "doctor": doctor.name if doctor else "your doctor", "regimen": reg.name, "frequency": reg.frequency.lower(), "duration": reg.duration_text or "",
                                       "reminder_time": c.reminder_time or get_setting(db, "reminderTime", "08:00"),
                                       "every_dose_weekly": "every dose" if reg.dose_interval_days == 7 else ""},      # empty for daily treatment: the approved template says "once a week"
                  "tpt", str(c.course_id))
    audit(db, caller, "TPT", f"Started {reg.regimen_id} for {b.name}", "beneficiary", b.beneficiary_id); db.commit()
    return course_out(db, c, with_doses=True)


@router.get("/tpt/{course_id}", summary="One course with adherence")
def one_course(course_id: int, caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    return course_out(db, get_course(db, caller, course_id))


@router.patch("/tpt/{course_id}", summary="Close or reopen a course (Completed, LTFU, Stopped)")
def change_course(course_id: int, body: CoursePatch, caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    c = get_course(db, caller, course_id)
    if body.status == "On treatment" and db.scalar(select(m.TptCourse.course_id).where(m.TptCourse.beneficiary_id == c.beneficiary_id, m.TptCourse.status == "On treatment", m.TptCourse.course_id != course_id)):
        raise Problem(409, "Another TPT course is already running for this beneficiary.", "already_on_tpt")
    end = None if body.status == "On treatment" else (body.end_date or local_today())
    if end and (end < c.start_date or end > local_today()): raise Problem(422, "The end date must be between the start date and today.", "invalid_input")
    c.status, c.end_date = body.status, end
    c.outcome = None if body.status == "On treatment" else ((body.outcome or "").strip() or body.status)
    c.outcome_remarks = None if body.status == "On treatment" else ((body.remarks or "").strip() or None)
    if body.status != "On treatment":          # nothing is left to confirm
        for t in db.scalars(select(m.Task).where(m.Task.kind == "Dose not confirmed", m.Task.ref_id == str(course_id), m.Task.status == "Open")): t.status = "Done"
    b = db.get(m.Beneficiary, c.beneficiary_id)
    b.status = {"On treatment": "On TPT", "Completed": "Completed", "LTFU": "Lost to follow-up", "Stopped": "TPT stopped"}[body.status]
    audit(db, caller, "TPT", f"TPT of {b.name} marked {body.status}", "beneficiary", b.beneficiary_id); db.commit()
    return course_out(db, c)


@router.post("/tpt/{course_id}/remind", summary="Save today's dose reminder again")
def remind(course_id: int, caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    c = get_course(db, caller, course_id)
    if c.status != "On treatment": raise Problem(409, "This course is not running.", "not_on_treatment")
    d = db.scalar(select(m.DoseLog).where(m.DoseLog.course_id == course_id, m.DoseLog.status == "Pending", m.DoseLog.due_date == local_today()).limit(1))
    if not d: raise Problem(409, "No dose is due today. For an earlier dose, please call.", "nothing_due")
    b, reg = db.get(m.Beneficiary, c.beneficiary_id), db.get(m.Regimen, c.regimen_id)
    queue_message(db, "dose_reminder", b, {"name": b.name, "dose_no": d.dose_no, "total": reg.total_doses}, "dose", f"{course_id}:{d.dose_no}", dose_id=d.dose_id, expires_at=end_of_day(d.due_date))
    audit(db, caller, "Alert sent", f"Dose reminder saved again for {b.name} (dose {d.dose_no})", "beneficiary", b.beneficiary_id); db.commit()
    return {"course_id": course_id, "dose_no": d.dose_no, "messages_queued": 1}


@router.get("/tpt/{course_id}/doses", summary="Dose calendar of a course, with its reminders and answers (times in India time)")
def doses(course_id: int, caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    c = get_course(db, caller, course_id)
    out, L, last = course_out(db, c, with_doses=True)["doses"], m.MessageLog, {}
    rows = db.execute(select(m.DoseLog.dose_no, L).join(L, L.dose_id == m.DoseLog.dose_id).where(m.DoseLog.course_id == course_id, L.template_id.in_(("dose_reminder", "dose_repeat"))).order_by(L.message_id)).all()
    for n, x in rows: last.setdefault(n, []).append({"label": label(x), "status": x.delivery_status, "repeat": x.template_id == "dose_repeat", "reason": REASONS.get(x.error_code or ""),
                                                     "at": to_local(x.sent_to_provider_at or x.sent_at)})
    return [d | {"reported_at": to_local(d["reported_at"]), "reminders": last.get(d["dose_no"], [])} for d in out]


@router.post("/tpt/{course_id}/doses", summary="Record a dose as taken or missed")
def set_dose(course_id: int, body: DoseIn, caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    c = get_course(db, caller, course_id)
    # 25 Nov 2026: once an outcome is recorded the course is closed; the MIS no longer offers dose buttons
    if c.status != "On treatment": raise Problem(409, "This course has ended, so doses can no longer be recorded.", "not_on_treatment")
    d = db.scalar(select(m.DoseLog).where(m.DoseLog.course_id == course_id, m.DoseLog.dose_no == body.dose_no))
    if not d: raise Problem(404, "This course has no such dose.", "not_found")
    if d.due_date > local_today() and body.status != "Pending": raise Problem(409, "This dose is not due yet.", "dose_not_due")
    record_dose(db, c, d, body.status, body.reported_via, body.reason_not_taken,
                body.side_effect if "side_effect" in body.model_fields_set else d.side_effect)      # one reported on WhatsApp is kept unless staff change it
    b = db.get(m.Beneficiary, c.beneficiary_id)
    audit(db, caller, "TPT", f"Dose {d.dose_no} of {b.name} marked {body.status}", "beneficiary", b.beneficiary_id); db.commit()
    return course_out(db, c)
