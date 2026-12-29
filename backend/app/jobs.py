"""Work done on a timer (nightly and each morning). Each function is safe to run more than once."""
import re
from datetime import datetime, time, timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import models as m
from .security import local_today, to_local, to_utc, utcnow
from .services.common import appointment_values, end_of_day, get_setting, make_message, meet_url, number_setting, queue_message
from .services.sender import said_not_taken


def expire_vouchers(db: Session) -> int:
    rows = db.scalars(select(m.Voucher).where(m.Voucher.status == "Issued", m.Voucher.valid_till < local_today())).all()
    for v in rows: v.status = "Expired"
    return len(rows)


def reminder_time(db: Session, course: m.TptCourse) -> time:
    """The time the person chose, or the programme's usual time."""
    for value in (course.reminder_time, get_setting(db, "reminderTime", "08:00").strip('"')):
        if re.fullmatch(r"([01][0-9]|2[0-3]):[0-5][0-9]", value or ""): return time(int(value[:2]), int(value[3:]))
    return time(8, 0)


def _once(db: Session, key: str, make) -> int:
    """Makes a reminder unless one with this key was already made, even by another process at the same moment."""
    if db.scalar(select(m.MessageLog.message_id).where(m.MessageLog.auto_key == key)): return 0
    try:
        with db.begin_nested():
            make(key)
            db.flush()
        return 1
    except IntegrityError:
        return 0


def send_dose_reminders(db: Session, now: datetime | None = None) -> int:
    """One reminder for each dose due today, at the time the person chose. It can still go later the same day if the server was down, but not after that."""
    here, n = to_local(now or utcnow()), 0
    rows = db.execute(select(m.DoseLog, m.TptCourse, m.Beneficiary, m.Regimen).join(m.TptCourse, m.TptCourse.course_id == m.DoseLog.course_id).join(m.Beneficiary, m.Beneficiary.beneficiary_id == m.TptCourse.beneficiary_id)
                      .join(m.Regimen, m.Regimen.regimen_id == m.TptCourse.regimen_id)
                      .where(m.TptCourse.status == "On treatment", m.DoseLog.status == "Pending", m.DoseLog.due_date == here.date(), ~m.Beneficiary.is_deleted)).all()
    for dose, course, ben, reg in rows:
        if here.time() < reminder_time(db, course): continue
        if reg.dose_interval_days == 7:
            prev_d = db.scalar(select(m.DoseLog).where(m.DoseLog.course_id == course.course_id, m.DoseLog.dose_no == dose.dose_no - 1))
            if prev_d and prev_d.status == "Missed" and (dose.due_date - prev_d.due_date).days == 1:
                continue
        from .routers.tpt import actual_dose_no
        shown_no = actual_dose_no(db, dose)
        n += _once(db, f"dose_reminder:{dose.dose_id}", lambda key: queue_message(db, "dose_reminder", ben, {"name": ben.name, "dose_no": shown_no, "total": reg.total_doses}, "dose",  # noqa: B023
                                                                                  f"{course.course_id}:{dose.dose_no}", dose_id=dose.dose_id, auto_key=key, expires_at=end_of_day(dose.due_date)))  # noqa: B023
    return n


def send_consult_reminders(db: Session, now: datetime | None = None) -> int:
    """To the beneficiary and the doctor, 1 day and 15 minutes before. The day-before one is left out when the time was agreed less than a day
    before, because both have just been told. A new time gets its own reminders."""
    now, n = now or utcnow(), 0
    for c in db.scalars(select(m.Teleconsult).where(m.Teleconsult.status == "Scheduled", m.Teleconsult.scheduled_at > now, m.Teleconsult.scheduled_at <= now + timedelta(hours=24))):
        ben, doctor, left = db.get(m.Beneficiary, c.beneficiary_id), db.get(m.Doctor, c.doctor_id), c.scheduled_at - now
        if left <= timedelta(minutes=15): kind, starts_in, until = "15m", "15 minutes", c.scheduled_at
        elif left > timedelta(hours=23):
            told = db.scalar(select(func.max(m.MessageLog.sent_at)).where(m.MessageLog.ref_type == "consult", m.MessageLog.ref_id == c.consult_id, m.MessageLog.template_id == "consult_link_patient"))
            if told and told > c.scheduled_at - timedelta(hours=24): continue
            kind, starts_in, until = "1d", "1 day", c.scheduled_at - timedelta(hours=20)
        else: continue
        values = {"time": f"{to_local(c.scheduled_at):%d %b %Y, %H:%M}", "starts_in": starts_in, "meet_link": meet_url(c), "_at": c.scheduled_at.isoformat()}
        for who, mobile, other in (("beneficiary", ben.whatsapp_no, doctor.name), ("doctor", doctor.mobile, ben.name)):
            if not mobile: continue
            n += _once(db, f"consult:{c.consult_id}:{c.scheduled_at:%Y%m%d%H%M}:{kind}:{who}:{c.doctor_id}", lambda key: make_message(db, "consult_reminder", ben, mobile, values | {"other_party": other},  # noqa: B023
                       "consult", c.consult_id, recipient=who, auto_key=key, expires_at=until))  # noqa: B023
    return n


OUTCOME_ASK_AFTER = timedelta(minutes=15)       # after the planned end of the call


def send_consult_outcome_asks(db: Session, now: datetime | None = None) -> int:
    """After the call, the doctor is asked how it went (Completed / No-show), unless someone has already recorded it.
    Only for calls of the last day: a consultation left open for longer is for the coordinator to close."""
    now, n = now or utcnow(), 0
    for c in db.scalars(select(m.Teleconsult).where(m.Teleconsult.status == "Scheduled", m.Teleconsult.scheduled_at > now - timedelta(hours=24), m.Teleconsult.scheduled_at <= now)):
        if c.scheduled_at + timedelta(minutes=c.slot_minutes or 15) + OUTCOME_ASK_AFTER > now: continue
        ben, doctor = db.get(m.Beneficiary, c.beneficiary_id), db.get(m.Doctor, c.doctor_id)
        if not doctor or not doctor.mobile or not ben or ben.is_deleted: continue
        n += _once(db, f"consult_outcome:{c.consult_id}:{c.scheduled_at:%Y%m%d%H%M}:{c.doctor_id}", lambda key: make_message(db, "consult_outcome_ask", ben, doctor.mobile,  # noqa: B023
                   {"name": ben.name, "_at": c.scheduled_at.isoformat()}, "consult", c.consult_id, recipient="doctor", auto_key=key, expires_at=c.scheduled_at + timedelta(hours=24)))  # noqa: B023
    return n


def send_dose_repeats(db: Session, now: datetime | None = None) -> int:
    """One more reminder the same day, some hours after the first one was handed over with no answer, or after "Not taken". Never after 21:00."""
    now, n = now or utcnow(), 0
    here, hours = to_local(now), number_setting(db, "repeatReminderHours", 3)
    if not hours or not 8 <= here.hour < 21: return 0
    rows = db.execute(select(m.DoseLog, m.TptCourse, m.Beneficiary, m.Regimen).join(m.TptCourse, m.TptCourse.course_id == m.DoseLog.course_id).join(m.Beneficiary, m.Beneficiary.beneficiary_id == m.TptCourse.beneficiary_id)
                      .join(m.Regimen, m.Regimen.regimen_id == m.TptCourse.regimen_id)
                      .where(m.TptCourse.status == "On treatment", m.DoseLog.status.in_(("Pending", "Missed")), m.DoseLog.due_date == here.date(), ~m.Beneficiary.is_deleted)).all()
    for dose, course, ben, reg in rows:
        told = db.scalar(select(func.max(m.MessageLog.sent_to_provider_at)).where(m.MessageLog.dose_id == dose.dose_id, m.MessageLog.template_id == "dose_reminder", m.MessageLog.delivery_status.in_(("Sent", "Delivered", "Read"))))
        since = told if dose.status == "Pending" else dose.reported_at if said_not_taken(dose) else None
        if not since or now < since + timedelta(hours=hours): continue
        from .routers.tpt import actual_dose_no
        shown_no = actual_dose_no(db, dose)
        n += _once(db, f"dose_repeat:{dose.dose_id}", lambda key: queue_message(db, "dose_repeat", ben, {"name": ben.name, "dose_no": shown_no, "total": reg.total_doses}, "dose",  # noqa: B023
                   f"{course.course_id}:{dose.dose_no}", dose_id=dose.dose_id, auto_key=key, expires_at=end_of_day(dose.due_date)))  # noqa: B023
    return n


def send_check_ins(db: Session, now: datetime | None = None) -> int:
    """How are you feeling? Every so many days of treatment, at 11:00."""
    here, n = to_local(now or utcnow()), 0
    every = number_setting(db, "checkInDays", 14)
    if not every or here.hour < 11: return 0
    for course, ben in db.execute(select(m.TptCourse, m.Beneficiary).join(m.Beneficiary, m.Beneficiary.beneficiary_id == m.TptCourse.beneficiary_id)
                                  .where(m.TptCourse.status == "On treatment", m.TptCourse.start_date < here.date(), ~m.Beneficiary.is_deleted)).all():
        if (here.date() - course.start_date).days % every: continue
        n += _once(db, f"checkin:{course.course_id}:{here:%Y%m%d}", lambda key: queue_message(db, "health_checkin", ben, {"name": ben.name}, "tpt", str(course.course_id), auto_key=key,  # noqa: B023
                   expires_at=end_of_day(here.date())))
    return n


def send_appointment_reminders(db: Session, now: datetime | None = None) -> int:
    """1 day and 2 hours before. Left out if the person was told about this time less than 3 hours ago. A new time gets its own reminders."""
    now, n, L = now or utcnow(), 0, m.MessageLog
    for a in db.scalars(select(m.Appointment).where(m.Appointment.status == "Scheduled", m.Appointment.starts_at > now, m.Appointment.starts_at <= now + timedelta(hours=24))).all():
        ben, left = db.get(m.Beneficiary, a.beneficiary_id), a.starts_at - now
        if ben.is_deleted or timedelta(hours=2) < left <= timedelta(hours=20): continue
        told = db.scalar(select(func.max(L.sent_at)).where(L.ref_type == "appointment", L.ref_id == str(a.appointment_id), L.template_id.in_(("appointment_booked", "appointment_changed"))))
        if told and told > now - timedelta(hours=3): continue
        kind = "2h" if left <= timedelta(hours=2) else "1d"
        n += _once(db, f"appt:{a.appointment_id}:{a.starts_at:%Y%m%d%H%M}:{kind}", lambda key: queue_message(db, "appointment_reminder", ben, appointment_values(db, ben, a), "appointment",  # noqa: B023
                   str(a.appointment_id), auto_key=key, expires_at=a.starts_at if kind == "2h" else a.starts_at - timedelta(hours=18)))  # noqa: B023
    return n


def send_voucher_reminders(db: Session, now: datetime | None = None) -> int:
    """From 09:00: for a test at the lab, 2 days before the voucher ends; for a home visit, the day before the preferred date."""
    here, n, V = to_local(now or utcnow()), 0, m.Voucher
    if here.hour < 9: return 0
    day = here.date()
    for v, ben, lab, test in db.execute(select(V, m.Beneficiary, m.Lab, m.TestType).join(m.Beneficiary, m.Beneficiary.beneficiary_id == V.beneficiary_id).join(m.Lab, m.Lab.lab_id == V.lab_id)
                                        .join(m.TestType, m.TestType.test_id == V.test_id).where(V.status == "Issued", V.issued_on < day, ~m.Beneficiary.is_deleted, or_(
                                            (V.visit_mode == "Lab") & (V.valid_till == day + timedelta(days=2)), (V.visit_mode == "Home") & (V.visit_on == day + timedelta(days=1))))).all():
        home = v.visit_mode == "Home"
        values = {"name": ben.name, "test": test.name, "lab": lab.name, "lab_phone": lab.phone or "not given", "expiry": f"{v.valid_till:%d %b %Y}", "voucher_id": v.voucher_id, "_on": v.visit_on.isoformat() if home else ""}
        n += _once(db, f"voucher:{v.voucher_id}:{day:%Y%m%d}", lambda key: queue_message(db, "voucher_reminder_home" if home else "voucher_reminder", ben, values, "voucher", v.voucher_id, v.channel,  # noqa: B023
                   auto_key=key, expires_at=end_of_day(day)))
    return n


def make_reminders(db: Session, now: datetime | None = None) -> dict:
    """Every minute. The messages are only saved here; the sender decides whether they may go out."""
    out = {"dose": send_dose_reminders(db, now), "consult": send_consult_reminders(db, now), "consult_outcome": send_consult_outcome_asks(db, now), "repeat": send_dose_repeats(db, now),
           "check_in": send_check_ins(db, now), "appointment": send_appointment_reminders(db, now), "voucher": send_voucher_reminders(db, now)}
    db.commit()
    return out


def mark_missed_doses(db: Session) -> dict:
    """A dose with no answer is Missed only if its reminder reached the phone. If it did not (or nothing was sent), silence proves nothing:
    the dose stays open and the care coordinator gets one task to call. After N misses in a row there is a task as well."""
    today, limit = local_today(), int(get_setting(db, "escalateAfterMissed", "3"))
    rows = db.execute(select(m.DoseLog, m.TptCourse, m.Beneficiary).join(m.TptCourse, m.TptCourse.course_id == m.DoseLog.course_id).join(m.Beneficiary, m.Beneficiary.beneficiary_id == m.TptCourse.beneficiary_id)
                      .where(m.TptCourse.status == "On treatment", m.DoseLog.status == "Pending", m.DoseLog.due_date < today).order_by(m.DoseLog.due_date)).all()
    reached = set(db.scalars(select(m.MessageLog.dose_id).where(m.MessageLog.dose_id.in_([d.dose_id for d, _, _ in rows]), m.MessageLog.template_id == "dose_reminder",
                                                                m.MessageLog.delivery_status.in_(("Delivered", "Read"))))) if rows else set()
    escalated, missed, open_doses = 0, 0, {}
    for dose, course, ben in rows:
        if dose.dose_id not in reached:
            open_doses.setdefault(course.course_id, [ben, 0])[1] += 1
            continue
        dose.status, dose.reason_not_taken = "Missed", "No reply"
        missed += 1
        db.flush()
        reg = db.get(m.Regimen, course.regimen_id)
        if reg:
            from .routers.tpt import apply_pmtpt_rules
            apply_pmtpt_rules(db, course, reg, dose)
        if dose.due_date == today - timedelta(days=1):       # asked at the person's own time, not when this job runs before dawn
            queue_message(db, "missed_dose", ben, {"name": ben.name}, "dose", f"{course.course_id}:{dose.dose_no}", dose_id=dose.dose_id,
                          send_after=to_utc(datetime.combine(today, reminder_time(db, course))), expires_at=end_of_day(today))
        ltfu_limit = 4 if (reg and reg.dose_interval_days == 7) else 57
        from .routers.tpt import is_3hp_catchup
        all_doses = db.scalars(select(m.DoseLog).where(m.DoseLog.course_id == course.course_id).order_by(m.DoseLog.dose_no)).all()
        sched_statuses = [d.status for i, d in enumerate(all_doses) if d.due_date < today and not (reg and reg.dose_interval_days == 7 and is_3hp_catchup(all_doses, i))]
        last_all = list(reversed(sched_statuses))[:max(limit, ltfu_limit)]
        last = last_all[:limit]
        ref = str(course.course_id)
        if len(last) == limit and all(s == "Missed" for s in last) and not db.scalar(select(m.Task.task_id).where(m.Task.kind == "Missed doses", m.Task.ref_id == ref, m.Task.status == "Open")):
            db.add(m.Task(assigned_to=db.get(m.Facility, ben.facility_id).coordinator_user_id, facility_id=ben.facility_id, beneficiary_id=ben.beneficiary_id, kind="Missed doses",
                          title=f"{ben.name} missed {limit} doses in a row – call", due_on=today, ref_type="tpt", ref_id=ref)); escalated += 1
        if len(last_all) == ltfu_limit and all(s == "Missed" for s in last_all) and not db.scalar(select(m.Task.task_id).where(m.Task.kind == "LTFU review", m.Task.ref_id == ref, m.Task.status == "Open")):
            weeks = "≥4 consecutive weeks" if (reg and reg.dose_interval_days == 7) else ">8 consecutive weeks"
            db.add(m.Task(assigned_to=db.get(m.Facility, ben.facility_id).coordinator_user_id, facility_id=ben.facility_id, beneficiary_id=ben.beneficiary_id, kind="LTFU review",
                          title=f"{ben.name} interrupted {weeks} on {course.regimen_id} – review for Lost to follow-up", due_on=today, ref_type="tpt", ref_id=ref))
    for course_id, (ben, n) in open_doses.items():
        title = f"{ben.name}: {n} dose{'s' if n > 1 else ''} not confirmed – call and record"
        task = db.scalar(select(m.Task).where(m.Task.kind == "Dose not confirmed", m.Task.ref_id == str(course_id), m.Task.status == "Open").limit(1))
        if task: task.title = title
        else: db.add(m.Task(assigned_to=db.get(m.Facility, ben.facility_id).coordinator_user_id, facility_id=ben.facility_id, beneficiary_id=ben.beneficiary_id, kind="Dose not confirmed",
                            title=title, due_on=today, ref_type="tpt", ref_id=str(course_id)))
    return {"missed": missed, "not_confirmed": sum(n for _, n in open_doses.values()), "escalated": escalated}


def flag_overdue_reports(db: Session) -> int:
    """A task for the coordinator when a lab report is later than the test's turnaround time."""
    today, n = local_today(), 0
    rows = db.execute(select(m.LabResult, m.Voucher, m.TestType, m.Beneficiary).join(m.Voucher, m.Voucher.voucher_id == m.LabResult.voucher_id).join(m.TestType, m.TestType.test_id == m.Voucher.test_id)
                      .join(m.Beneficiary, m.Beneficiary.beneficiary_id == m.Voucher.beneficiary_id).where(m.LabResult.status == "Pending")).all()
    for r, v, t, ben in rows:
        allowed = t.report_tat_days if t.report_tat_days is not None else (3 if t.is_skin_test else 3)
        if (today - r.test_done_on).days <= allowed: continue
        if db.scalar(select(m.Task.task_id).where(m.Task.kind == "Report overdue", m.Task.ref_id == v.voucher_id)): continue
        db.add(m.Task(assigned_to=db.get(m.Facility, ben.facility_id).coordinator_user_id, facility_id=ben.facility_id, beneficiary_id=ben.beneficiary_id, kind="Report overdue",
                      title=f"{t.short_name} report of {ben.name} is overdue at {db.get(m.Lab, r.lab_id).name}", due_on=today, ref_type="voucher", ref_id=v.voucher_id)); n += 1
    return n


def housekeeping(db: Session) -> int:
    """Removes sign-in sessions that ended more than 30 days ago."""
    from sqlalchemy import delete, or_
    cutoff = utcnow() - timedelta(days=30)
    done = db.execute(delete(m.AuthSession).where(or_(m.AuthSession.expires_at < cutoff, m.AuthSession.revoked_at < cutoff)))
    return done.rowcount or 0


def run_all(db: Session) -> dict:
    out = {"vouchers_expired": expire_vouchers(db), **mark_missed_doses(db), "overdue_report_tasks": flag_overdue_reports(db)}
    housekeeping(db)
    db.add(m.ActivityLog(user_name="System", app="System", action="Alert sent", detail="Daily jobs: " + ", ".join(f"{k} {v}" for k, v in out.items())))
    db.commit()
    return out
