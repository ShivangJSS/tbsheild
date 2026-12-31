"""TPT courses and the dose calendar (adherence)."""
import json
import math
from datetime import date, timedelta

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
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
    taken_on: date | None = None
    reason_not_taken: str | None = Field(None, max_length=120)
    side_effect: str | None = Field(None, max_length=120)


def doses_needed(reg: m.Regimen) -> int:
    """Doses that count as a completed course: 90% for a weekly regimen (11 of 12), 80% for a daily one (144 of 180)."""
    return math.ceil(reg.total_doses * (0.9 if reg.frequency == "Weekly" else 0.8) - 1e-9)


def actual_dose_no(db: Session, dose: m.DoseLog) -> int:
    """1-based scheduled dose number; Missed boxes do not advance the dose number so replacement doses stay within the regimen total."""
    course = db.get(m.TptCourse, dose.course_id)
    doses = db.scalars(select(m.DoseLog).where(m.DoseLog.course_id == dose.course_id).order_by(m.DoseLog.dose_no)).all()
    if not doses:
        return dose.dose_no
    seq = 1
    for d in doses:
        if d.dose_id == dose.dose_id:
            return seq
        if d.status != "Missed":
            seq += 1
    return seq


def is_3hp_catchup(doses: list[m.DoseLog], idx: int) -> bool:
    """True when doses[idx] is the catch-up box placed immediately after a missed 3HP dose (1 day after its due_date)."""
    return idx > 0 and doses[idx - 1].status == "Missed" and (doses[idx].due_date - doses[idx - 1].due_date).days == 1


def is_recovered_within_2d(doses: list[m.DoseLog], idx: int) -> bool:
    """True when a missed 3HP dose was taken in its immediately following catch-up box within 2 days."""
    if idx + 1 >= len(doses):
        return False
    cu = doses[idx + 1]
    return (
        is_3hp_catchup(doses, idx + 1)
        and cu.status == "Taken"
        and cu.taken_on is not None
        and (cu.taken_on - doses[idx].due_date).days <= 2
    )


def count_missed(doses: list[m.DoseLog], reg: m.Regimen | None) -> int:
    """Counts missed doses, excluding 3HP catch-up boxes and 3HP doses recovered within 2 days."""
    weekly = bool(reg and reg.dose_interval_days == 7)
    return sum(
        1 for i, d in enumerate(doses)
        if d.status == "Missed" and not (weekly and (is_3hp_catchup(doses, i) or is_recovered_within_2d(doses, i)))
    )


def max_consecutive_missed(doses: list[m.DoseLog], reg: m.Regimen | None) -> int:
    """Longest run of consecutive missed scheduled doses (ignoring Missed 3HP catch-up boxes; a Taken catch-up resets the streak)."""
    weekly = bool(reg and reg.dose_interval_days == 7)
    best = cur = 0
    for i, d in enumerate(doses):
        if weekly and is_3hp_catchup(doses, i) and d.status == "Missed":
            continue
        if d.status == "Missed":
            cur += 1
            if cur > best:
                best = cur
        else:
            cur = 0
    return best


def adherence(db: Session, course: m.TptCourse) -> dict:
    today = local_today()
    reg = db.get(m.Regimen, course.regimen_id)
    weekly = bool(reg and reg.dose_interval_days == 7)
    doses = db.scalars(select(m.DoseLog).where(m.DoseLog.course_id == course.course_id).order_by(m.DoseLog.dose_no)).all()
    due = [d for d in doses if d.due_date <= today]
    taken = sum(d.status == "Taken" for d in doses)
    missed = count_missed(doses, reg)
    streak = 0
    for i in range(len(doses) - 1, -1, -1):       # consecutive misses up to now (ignoring catch-up boxes)
        d = doses[i]
        if d.due_date > today or d.status == "Pending": continue
        if weekly and is_3hp_catchup(doses, i) and d.status == "Missed": continue
        if d.status != "Missed": break
        streak += 1
    answered = taken + missed
    return {"total": len(doses), "due": len(due), "taken": taken, "missed": missed, "pending_today": any(d.due_date == today and d.status == "Pending" for d in doses),
            "percent": round(100 * taken / answered) if answered else None, "missed_in_a_row": streak,
            "next_due": next((d.due_date for d in doses if d.status == "Pending" and d.due_date >= today), None)}


def pmtpt_guidance(course: m.TptCourse, reg: m.Regimen, doses: list[m.DoseLog]) -> dict | None:
    """PMTPT 2021 missed-dose clinical guidance for a running TPT course."""
    if course.status != "On treatment":
        return None
    missed = count_missed(doses, reg)
    if not missed:
        return None
    taken = sum(d.status == "Taken" for d in doses)
    needed = doses_needed(reg)
    if reg.dose_interval_days == 1:
        max_streak = max_consecutive_missed(doses, reg)
        if max_streak >= 56:
            return {"level": "danger", "ltfu": True,
                    "text": f"6H Lost to follow-up ({max_streak} consecutive days / 8+ weeks missed): further doses are disabled. Please record the Lost to follow-up outcome or start a new TPT course if re-engaged."}
        max_end = course.start_date + timedelta(days=round(reg.total_doses * 1.33) - 1)
        if missed < 14:
            added = max(0, len(doses) - reg.total_doses)
            return {"level": "info", "ltfu": False, "text": f"6H (<2 weeks missed): {missed} missed day(s) added to duration ({added} replacement dose day(s) appended; must finish within 33% extra time by {max_end:%d %b %Y})."}
        if taken >= needed:
            return {"level": "warn", "ltfu": False, "text": "6H (>2 weeks missed, ≥80% doses already taken): complete only the remaining doses."}
        rem_needed = max(0, needed - taken)
        if local_today() + timedelta(days=rem_needed) <= max_end:
            return {"level": "warn", "ltfu": False, "text": f"6H (>2 weeks missed, <80% taken): can still complete within 33% extra time (by {max_end:%d %b %Y}) – continue and counsel."}
        return {"level": "danger", "ltfu": False, "text": "6H (>2 weeks missed, <80% taken): cannot finish within 33% additional time – consider restarting the full course."}
    # Weekly regimen (3HP)
    max_streak = max_consecutive_missed(doses, reg)
    if max_streak >= 4:
        return {"level": "danger", "ltfu": True,
                "text": f"3HP Lost to follow-up ({max_streak} consecutive doses missed): further doses are disabled. Please record the Lost to follow-up outcome or start a new TPT course if re-engaged."}
    max_end = course.start_date + timedelta(days=112)
    pending = sum(d.status == "Pending" for d in doses)
    if missed <= 3:
        added = max(0, len(doses) - reg.total_doses)
        extra = f" ({added} replacement dose(s) added within 16 weeks by {max_end:%d %b %Y})." if added else ""
        return {"level": "info", "ltfu": False, "text": f"3HP (1–3 missed doses): take within 2 days if possible; if >2 days late, remaining doses are shifted 7 days apart from the date taken (up to 16 weeks max).{extra}"}
    if taken + pending >= needed:
        return {"level": "warn", "ltfu": False,
                "text": f"3HP ({missed} non-consecutive missed doses): can still complete ≥{needed} of {reg.total_doses} doses within 16 weeks (by {max_end:%d %b %Y}) – continue and counsel."}
    return {"level": "danger", "ltfu": False, "text": f"3HP (>3 non-consecutive missed doses: {missed} missed, cannot complete {needed} doses within 16 weeks): consider restarting the full course, or offering daily 6H if adherence is difficult."}


def apply_pmtpt_rules(db: Session, course: m.TptCourse, reg: m.Regimen, changed_dose: m.DoseLog | None = None) -> None:
    """Applies PMTPT 2021 missed-dose rescheduling and escalation tasks when a dose is recorded or missed."""
    if course.status != "On treatment":
        return
    today = local_today()
    doses = db.scalars(select(m.DoseLog).where(m.DoseLog.course_id == course.course_id).order_by(m.DoseLog.dose_no)).all()
    if not doses:
        return
    missed = count_missed(doses, reg)
    taken = sum(d.status == "Taken" for d in doses)
    ben = db.get(m.Beneficiary, course.beneficiary_id)
    fac = db.get(m.Facility, ben.facility_id) if ben else None
    coord = fac.coordinator_user_id if fac else None
    coord_user = db.get(m.AppUser, coord) if coord else None
    coord_name = coord_user.name if coord_user else "your coordinator"
    ref = str(course.course_id)

    def _task_once(kind: str, title: str) -> None:
        if ben and not db.scalar(select(m.Task.task_id).where(m.Task.kind == kind, m.Task.ref_id == ref, m.Task.status == "Open").limit(1)):
            db.add(m.Task(assigned_to=coord, facility_id=ben.facility_id, beneficiary_id=ben.beneficiary_id,
                          kind=kind, title=title, due_on=today, ref_type="tpt", ref_id=ref))

    def _msg_once(template_id: str, key: str, values: dict) -> None:
        if ben and not db.scalar(select(m.MessageLog.message_id).where(m.MessageLog.auto_key == key).limit(1)):
            queue_message(db, template_id, ben, values, "tpt", ref, auto_key=key)

    if reg.dose_interval_days == 1:
        max_end = course.start_date + timedelta(days=round(reg.total_doses * 1.33) - 1)
        max_streak = max_consecutive_missed(doses, reg)
        pending = sum(d.status == "Pending" for d in doses)
        while taken + pending > reg.total_doses and doses and doses[-1].status == "Pending" and doses[-1].dose_no > reg.total_doses:
            db.delete(doses.pop())
            pending -= 1
        if max_streak < 56:
            for tk in db.scalars(select(m.Task).where(m.Task.kind == "Lost to follow-up", m.Task.ref_id == ref, m.Task.status == "Open")):
                tk.status = "Done"
        if missed < 14 or taken >= doses_needed(reg) or (today + timedelta(days=max(0, doses_needed(reg) - taken)) <= max_end):
            for tk in db.scalars(select(m.Task).where(m.Task.kind == "TPT restart review", m.Task.ref_id == ref, m.Task.status == "Open")):
                tk.status = "Done"
        if max_streak >= 56 and ben:
            _task_once("Lost to follow-up", f"{ben.name}: missed 8+ consecutive weeks on 6H – Lost to follow-up; record outcome")
        elif missed > 0:
            # Add missed days to total duration by appending replacement doses up to total_doses active (taken+pending) within 239 days
            need_extra = min(missed, max(0, reg.total_doses - (taken + pending)))
            next_no = doses[-1].dose_no + 1
            next_date = max(today, doses[-1].due_date) + timedelta(days=1)
            added = 0
            for _ in range(need_extra):
                if next_date > max_end:
                    break
                db.add(m.DoseLog(course_id=course.course_id, dose_no=next_no, due_date=next_date))
                next_no += 1
                next_date += timedelta(days=1)
                added += 1
            if added > 0 and changed_dose:
                next_due = next((d.due_date for d in doses if d.status == "Pending" and d.due_date >= today), next_date - timedelta(days=1))
                _msg_once("tpt_schedule_updated", f"tpt_sched:{course.course_id}:{changed_dose.dose_id}",
                          {"name": ben.name, "regimen": reg.regimen_id, "next_date": f"{next_due:%d %b %Y}"})
            if missed >= 14 and taken < doses_needed(reg):
                rem_needed = max(0, doses_needed(reg) - taken)
                if today + timedelta(days=rem_needed) > max_end and ben:
                    _task_once("TPT restart review", f"{ben.name}: missed >2 weeks on 6H and cannot finish in 33% extra time – consider restarting course")
                    _msg_once("tpt_missed_review", f"tpt_review:{course.course_id}",
                              {"name": ben.name, "missed_count": str(missed), "regimen": reg.regimen_id,
                               "coordinator": coord_name, "facility": fac.name if fac else "your clinic"})
    elif reg.dose_interval_days == 7:
        max_end = course.start_date + timedelta(days=112)
        # If a late dose is taken >2 days after its original scheduled due date, shift subsequent pending doses 7 days apart from taken_date (max 16 weeks)
        taken_date = (changed_dose.taken_on or today) if changed_dose else today
        changed_idx = next((i for i, d in enumerate(doses) if changed_dose and d.dose_id == changed_dose.dose_id), -1)
        ref_due = doses[changed_idx - 1].due_date if (changed_idx >= 0 and is_3hp_catchup(doses, changed_idx)) else (changed_dose.due_date if changed_dose else today)
        if changed_dose and changed_dose.status == "Taken" and (taken_date - ref_due).days > 2:
            later_pending = [d for d in doses if d.status == "Pending" and d.dose_no > changed_dose.dose_no]
            min_next = taken_date + timedelta(days=7) #changed 4->7
            shifted, to_drop = False, []
            for idx, d in enumerate(later_pending):
                target = min_next + timedelta(days=7 * idx)
                if target > max_end:
                    to_drop.append(d)
                elif target > d.due_date:
                    d.due_date = target
                    shifted = True
            for d in to_drop:
                db.delete(d)
            kept_pending = [d for d in later_pending if d not in to_drop]
            if shifted and kept_pending:
                _msg_once("tpt_schedule_updated", f"tpt_sched:{course.course_id}:{changed_dose.dose_id}",
                          {"name": ben.name, "regimen": reg.regimen_id, "next_date": f"{kept_pending[0].due_date:%d %b %Y}"})
        max_streak = max_consecutive_missed(doses, reg)
        if missed > 0 and max_streak < 4:
            pending = sum(d.status == "Pending" for d in doses)
            need_extra = min(missed, max(0, reg.total_doses - (taken + pending)))
            if need_extra > 0 and changed_dose and changed_dose.status == "Missed" and changed_idx >= 0:
                catchup_date = changed_dose.due_date + timedelta(days=1)
                has_gap = changed_idx + 1 < len(doses) and (doses[changed_idx + 1].due_date - changed_dose.due_date).days > 1
                if has_gap and not is_3hp_catchup(doses, changed_idx) and catchup_date <= max_end:
                    for d in doses[changed_idx + 1:]:
                        d.dose_no += 1000
                    db.flush()
                    for d in doses[changed_idx + 1:]:
                        d.dose_no -= 999
                    db.flush()
                    db.add(m.DoseLog(course_id=course.course_id, dose_no=changed_dose.dose_no + 1, due_date=catchup_date))
                    need_extra -= 1
            if need_extra > 0:
                next_no = max(d.dose_no for d in doses) + 1
                next_date = doses[-1].due_date + timedelta(days=7)
                added = 0
                for _ in range(need_extra):
                    if next_date > max_end:
                        break
                    db.add(m.DoseLog(course_id=course.course_id, dose_no=next_no, due_date=next_date))
                    next_no += 1
                    next_date += timedelta(days=7)
                    added += 1
                if added > 0 and changed_dose and changed_dose.status == "Missed":
                    next_due = next((d.due_date for d in doses if d.status == "Pending" and d.due_date >= today), next_date - timedelta(days=7))
                    _msg_once("tpt_schedule_updated", f"tpt_sched:{course.course_id}:{changed_dose.dose_id}",
                              {"name": ben.name, "regimen": reg.regimen_id, "next_date": f"{next_due:%d %b %Y}"})
        if max_streak >= 4 and ben:
            _task_once("Lost to follow-up", f"{ben.name}: missed {max_streak} consecutive doses on 3HP – Lost to follow-up; record outcome")
        elif missed > 3 and ben:
            db.flush()
            pending_after = db.scalar(select(func.count(m.DoseLog.dose_id)).where(m.DoseLog.course_id == course.course_id, m.DoseLog.status == "Pending")) or 0
            if taken + pending_after < doses_needed(reg):
                _task_once("TPT restart review", f"{ben.name}: missed >3 non-consecutive doses on 3HP – consider restarting course or switching to daily 6H")
                _msg_once("tpt_missed_review", f"tpt_review:{course.course_id}",
                      {"name": ben.name, "missed_count": str(missed), "regimen": reg.regimen_id,
                       "coordinator": coord_name, "facility": fac.name if fac else "your clinic"})


def course_out(db: Session, c: m.TptCourse, with_doses: bool = False) -> dict:
    b, reg = db.get(m.Beneficiary, c.beneficiary_id), db.get(m.Regimen, c.regimen_id)
    doc = db.get(m.Doctor, c.doctor_id) if c.doctor_id else None
    doses = db.scalars(select(m.DoseLog).where(m.DoseLog.course_id == c.course_id).order_by(m.DoseLog.dose_no)).all()
    out = {"course_id": c.course_id, "beneficiary_id": b.beneficiary_id, "beneficiary_name": b.name, "facility_id": b.facility_id, "regimen_id": c.regimen_id, "regimen_name": reg.name,
           "doctor": doc.name if doc else None, "start_date": c.start_date, "end_date": c.end_date, "status": c.status, "outcome": c.outcome, "outcome_remarks": c.outcome_remarks,
           "reminder_time": c.reminder_time, "decision_basis": c.decision_basis, "doses_needed": doses_needed(reg), "adherence": adherence(db, c),
           "guidance": pmtpt_guidance(c, reg, doses)}
    if with_doses:
        out["doses"] = [{"dose_no": d.dose_no, "due_date": d.due_date, "status": d.status, "reported_via": d.reported_via, "reported_at": d.reported_at, "taken_on": d.taken_on, "reason_not_taken": d.reason_not_taken,
                         "side_effect": d.side_effect} for d in doses]
    return out


def get_course(db: Session, caller: Caller, course_id: int) -> m.TptCourse:
    c = db.get(m.TptCourse, course_id)
    if not c: raise Problem(404, "TPT course not found.", "not_found")
    get_ben(db, caller, c.beneficiary_id)
    return c


def record_dose(db: Session, course: m.TptCourse, dose: m.DoseLog, status: str, via: str, reason: str | None = None, side_effect: str | None = None, taken_on: date | None = None) -> None:
    """Shared by the MIS and the WhatsApp reply handler. Finishes the course when enough doses are taken and none is left."""
    reg = db.get(m.Regimen, course.regimen_id)
    pre_doses = db.scalars(select(m.DoseLog).where(m.DoseLog.course_id == course.course_id).order_by(m.DoseLog.dose_no)).all()
    ltfu_limit = 4 if (reg and reg.dose_interval_days == 7) else 56
    if reg and max_consecutive_missed(pre_doses, reg) >= ltfu_limit and dose.status == "Pending":
        unit = "doses" if reg.dose_interval_days == 7 else "days"
        raise Problem(422, f"This {reg.regimen_id} course is Lost to follow-up ({ltfu_limit}+ consecutive {unit} missed). Further doses are disabled; please record the outcome.", "ltfu_locked")
    d_idx = next((i for i, x in enumerate(pre_doses) if x.dose_id == dose.dose_id), -1)
    is_cu = bool(reg and reg.dose_interval_days == 7 and d_idx >= 0 and is_3hp_catchup(pre_doses, d_idx))
    cu_dates = [x for x in (dose.reason_not_taken or "")[3:].split(",") if x] if (dose.reason_not_taken or "").startswith("cu:") else []

    if is_cu and status == "Missed" and taken_on is not None:
        iso_d = taken_on.isoformat()
        if iso_d not in cu_dates:
            cu_dates = sorted([*cu_dates, iso_d])
        dose.reason_not_taken = "cu:" + ",".join(cu_dates)
        dose.reported_via, dose.reported_at = via, utcnow()
        if len(cu_dates) < 6:
            dose.status = "Pending"
            db.flush()
            return

    dose.status, dose.reported_via = status, (via if status != "Pending" else None)
    dose.reported_at = utcnow() if status != "Pending" else None
    dose.taken_on = (taken_on or local_today()) if status == "Taken" else None
    if is_cu and cu_dates:
        dose.reason_not_taken = "cu:" + ",".join(cu_dates)
    else:
        dose.reason_not_taken = reason or (None if status == "Taken" else reason)
    dose.side_effect = side_effect
    if reg and reg.dose_interval_days == 1 and status == "Taken":
        now = utcnow()
        for prev in pre_doses:
            if prev.dose_no < dose.dose_no and prev.status == "Pending":
                prev.status = "Missed"
                prev.reported_via = via
                prev.reported_at = now
                prev.taken_on = None
                prev.reason_not_taken = "Auto-marked missed (skipped)"
    db.flush()
    apply_pmtpt_rules(db, course, reg, dose)
    db.flush()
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
    if not caller.can_tpt_care:
        raise Problem(403, "Super Admin cannot start TPT courses.", "forbidden")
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
    if ahead > 30: raise Problem(422, "The start date can be today or up to 30 days ahead.", "invalid_input")
    c = m.TptCourse(beneficiary_id=b.beneficiary_id, regimen_id=reg.regimen_id, doctor_id=body.doctor_id, prescription_id=body.prescription_id, start_date=start_date,
                    reminder_time=body.reminder_time, decision_basis=(body.decision_basis or "").strip() or None, assessment_json=json.dumps(body.assessment, ensure_ascii=False)[:4000] if body.assessment else None)
    db.add(c); db.flush()
    doses_list = [m.DoseLog(course_id=c.course_id, dose_no=n, due_date=start_date + timedelta(days=reg.dose_interval_days * (n - 1))) for n in range(1, reg.total_doses + 1)]
    db.add_all(doses_list)
    b.status = "On TPT"
    for t in db.scalars(select(m.Task).where(m.Task.beneficiary_id == b.beneficiary_id, m.Task.kind.in_(("Dose not confirmed", "Missed doses", "LTFU review", "TPT restart review")), m.Task.status == "Open")):
        t.status = "Done"
    r_time = c.reminder_time or get_setting(db, "reminderTime", "08:00")
    if start_date < local_today():
        next_due = next((d.due_date for d in doses_list if d.due_date >= local_today()), start_date)
        queue_message(db, "tpt_ongoing_enrolled", b, {"name": b.name, "regimen": reg.name, "doctor": doctor.name if doctor else "your doctor",
                                                      "reminder_time": r_time, "next_date": f"{next_due:%d %b %Y}"}, "tpt", str(c.course_id))
    else:
        queue_message(db, "tpt_start", b, {"name": b.name, "doctor": doctor.name if doctor else "your doctor", "regimen": reg.name, "frequency": reg.frequency.lower(), "duration": reg.duration_text or "",
                                           "reminder_time": r_time,
                                           "every_dose_weekly": "every dose" if reg.dose_interval_days == 7 else "each"},
                      "tpt", str(c.course_id))
    audit(db, caller, "TPT", f"Started {reg.regimen_id} for {b.name}", "beneficiary", b.beneficiary_id); db.commit()
    return course_out(db, c, with_doses=True)


@router.get("/tpt/{course_id}", summary="One course with adherence")
def one_course(course_id: int, caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    return course_out(db, get_course(db, caller, course_id))


@router.patch("/tpt/{course_id}", summary="Close or reopen a course (Completed, LTFU, Stopped)")
def change_course(course_id: int, body: CoursePatch, caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    c = get_course(db, caller, course_id)
    if c.status != "On treatment" and not caller.can_reopen_tpt:
        raise Problem(403, "Only a District User, State User, or Super Admin can edit or reopen a stopped TPT outcome.", "forbidden")
    if body.status == "On treatment" and db.scalar(select(m.TptCourse.course_id).where(m.TptCourse.beneficiary_id == c.beneficiary_id, m.TptCourse.status == "On treatment", m.TptCourse.course_id != course_id)):
        raise Problem(409, "Another TPT course is already running for this beneficiary.", "already_on_tpt")
    end = None if body.status == "On treatment" else (body.end_date or local_today())
    if end and (end < c.start_date or end > local_today()): raise Problem(422, "The end date must be between the start date and today.", "invalid_input")
    c.status, c.end_date = body.status, end
    c.outcome = None if body.status == "On treatment" else ((body.outcome or "").strip() or body.status)
    c.outcome_remarks = None if body.status == "On treatment" else ((body.remarks or "").strip() or None)
    if body.status != "On treatment":          # nothing is left to confirm
        for t in db.scalars(select(m.Task).where(m.Task.kind.in_(("Dose not confirmed", "Missed doses", "LTFU review", "TPT restart review")), m.Task.ref_id == str(course_id), m.Task.status == "Open")): t.status = "Done"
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
    shown_no = actual_dose_no(db, d)
    queue_message(db, "dose_reminder", b, {"name": b.name, "dose_no": shown_no, "total": reg.total_doses}, "dose", f"{course_id}:{d.dose_no}", dose_id=d.dose_id, expires_at=end_of_day(d.due_date))
    audit(db, caller, "Alert sent", f"Dose reminder saved again for {b.name} (dose {shown_no})", "beneficiary", b.beneficiary_id); db.commit()
    return {"course_id": course_id, "dose_no": shown_no, "messages_queued": 1}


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
    if not caller.can_tpt_care:
        raise Problem(403, "Super Admin cannot record TPT doses.", "forbidden")
    c = get_course(db, caller, course_id)
    # 25 Nov 2026: once an outcome is recorded the course is closed; the MIS no longer offers dose buttons
    if c.status != "On treatment": raise Problem(409, "This course has ended, so doses can no longer be recorded.", "not_on_treatment")
    d = db.scalar(select(m.DoseLog).where(m.DoseLog.course_id == course_id, m.DoseLog.dose_no == body.dose_no))
    if not d: raise Problem(404, "This course has no such dose.", "not_found")
    if d.due_date > local_today() and body.status != "Pending": raise Problem(409, "This dose is not due yet.", "dose_not_due")
    reg = db.get(m.Regimen, c.regimen_id)
    course_doses = db.scalars(select(m.DoseLog).where(m.DoseLog.course_id == course_id).order_by(m.DoseLog.dose_no)).all()
    d_idx = next((i for i, x in enumerate(course_doses) if x.dose_id == d.dose_id), -1)
    max_taken = min(local_today(), d.due_date + timedelta(days=6)) if (reg and reg.dose_interval_days == 7 and d_idx >= 0 and is_3hp_catchup(course_doses, d_idx)) else local_today()
    if body.taken_on is not None and (body.status == "Taken" or (reg and reg.dose_interval_days == 7 and d_idx >= 0 and is_3hp_catchup(course_doses, d_idx))) and (body.taken_on < d.due_date or body.taken_on > max_taken):
        raise Problem(422, f"The date must be between {d.due_date:%d %b %Y} and {max_taken:%d %b %Y}.", "invalid_taken_on")
    record_dose(db, c, d, body.status, body.reported_via, body.reason_not_taken,
                body.side_effect if "side_effect" in body.model_fields_set else d.side_effect,
                taken_on=body.taken_on)      # one reported on WhatsApp is kept unless staff change it
    b = db.get(m.Beneficiary, c.beneficiary_id)
    audit(db, caller, "TPT", f"Dose {d.dose_no} of {b.name} marked {body.status}", "beneficiary", b.beneficiary_id); db.commit()
    return course_out(db, c)
