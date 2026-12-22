"""What happens when WhatsApp calls us: delivery news, button taps and typed replies.

A dose changes only when a tap answers a dose message we sent to that same number, so it is exactly that person's dose.
The phone number alone is never enough: family members share phones. Anything unclear becomes a task to call."""
import hashlib
import json
from datetime import timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import models as m
from ..config import settings
from ..security import local_today, to_local, utcnow
from .common import make_message, number_setting
from .sender import apply_status, said_not_taken
from .whatsapp import ACTIONS, CONSULT_ACTIONS, Event
from .whatsapp_auto import answer, topic

DOSE_MESSAGES = ("dose_reminder", "missed_dose", "dose_repeat")
# 10 Dec 2026: the first answer to a question stays. A different button tapped later changes nothing: the person is told so and asked to call the coordinator.
# "I feel unwell" and "Call me" are always taken, whatever was answered before.
ANSWER = {"taken": "Taken", "not_taken": "Not taken", "forgot": "Forgot", "medicine_finished": "Medicine finished", "well": "I am well", "call_me": "Call me", "side_effect": "Side effects"}


def handle(db: Session, events: list[Event]) -> dict:
    """Handles each event once. The caller commits. If something fails, nothing is kept, so the provider can safely send it again."""
    out = {"handled": 0, "duplicates": 0}
    for e in events:
        row = m.WebhookEvent(event_key=e.key, kind=e.kind, provider_message_id=e.provider_message_id, status=e.status, error_code=e.error_code, outcome="Ignored")
        try:
            with db.begin_nested():
                db.add(row)
        except IntegrityError:
            out["duplicates"] += 1
            continue
        if e.kind != "status": _keep(db, e, row)
        row.outcome = _status(db, e) if e.kind == "status" else _reply(db, e, row)
        if e.kind != "status": answer(db, e, row, row.outcome, _known(db, e))
        out["handled"] += 1
    return out


def _known(db: Session, e: Event) -> m.MessageLog | None:
    """Our message, if this tap has a meaning we set for it. Such a tap gets its own answer, or none if it was tapped twice."""
    msg = _message(db, e.provider_message_id)
    ok = msg and msg.recipient in ("beneficiary", "doctor") and msg.recipient_mobile == e.mobile and e.kind == "button"
    return msg if ok and json.loads(msg.buttons_json or "{}").get(e.button or "") in ACTIONS else None


def _ack(db: Session, template: str, ben: m.Beneficiary, msg: m.MessageLog, values: dict | None = None) -> None:
    """Our answer to a button tap, to the number that tapped. One of each kind for each message, however often it is tapped."""
    key = f"ack:{template}:{msg.message_id}"
    if settings.whatsapp_mode == "off" or db.scalar(select(m.MessageLog.message_id).where(m.MessageLog.auto_key == key)): return
    make_message(db, template, ben, msg.recipient_mobile, values or {}, msg.ref_type or "reply", msg.ref_id or str(msg.message_id), dose_id=msg.dose_id, auto_key=key, expires_at=utcnow() + timedelta(hours=1))
    db.flush()


def _first(db: Session, msg: m.MessageLog, row: m.WebhookEvent, among: tuple[str, ...]) -> str | None:
    """The first of these buttons that was tapped under this message, before this tap."""
    I = m.WhatsappIncoming  # noqa: E741
    return db.scalar(select(I.action).where(I.message_id == msg.message_id, I.action.in_(among), I.webhook_event_id < row.webhook_event_id).order_by(I.webhook_event_id).limit(1))


def _already(db: Session, ben: m.Beneficiary, msg: m.MessageLog, first: str, now: str) -> None:
    """Tells the person that their first answer stays, once for each question, and asks the coordinator to call."""
    who = db.get(m.AppUser, db.get(m.Facility, ben.facility_id).coordinator_user_id or 0)
    if who: _ack(db, "already_answered", ben, msg, {"name": ben.name, "answer": ANSWER[first], "coordinator": who.name})
    _task(db, "WhatsApp reply", f"{ben.name} tapped \"{ANSWER[now]}\" after answering \"{ANSWER[first]}\" – call. Nothing was changed", ben, ben.facility_id, "reply", str(msg.message_id))


def _keep(db: Session, e: Event, row: m.WebhookEvent) -> None:
    """Saves the message itself, for the WhatsApp Logs page. It has a person only if it answers our message to that person, at that number
    (WhatsApp can hide the number). It never changes a dose: _reply decides that."""
    msg = _message(db, e.provider_message_id)
    if msg and e.mobile and msg.recipient_mobile != e.mobile: msg = None
    if msg and not e.mobile and msg.recipient != "beneficiary": msg = None
    # Which of our buttons it was. Read from our own message that it answers, the same way _reply reads it.
    action = json.loads(msg.buttons_json or "{}").get(e.button or "") if msg and e.kind == "button" else None
    db.add(m.WhatsappIncoming(webhook_event_id=row.webhook_event_id, provider_message_id=e.own_id, message_id=msg.message_id if msg else None,
                              beneficiary_id=msg.beneficiary_id if msg and msg.recipient == "beneficiary" else None, mobile=e.mobile,
                              kind=e.message_kind or e.kind, body=e.words if settings.whatsapp_save_text else None, action=action if action in ACTIONS else None, written_at=e.written_at))
    db.flush()


def _message(db: Session, provider_id: str | None) -> m.MessageLog | None:
    return db.scalar(select(m.MessageLog).where(m.MessageLog.provider_message_id == provider_id).with_for_update()) if provider_id else None


def _status(db: Session, e: Event) -> str:
    msg = _message(db, e.provider_message_id)
    if msg is None:
        return "Waiting"           # it can arrive before we have saved the ID; the sender applies it later
    return "Applied" if apply_status(msg, e.status, e.error_code) else "No change"


def _task(db: Session, kind: str, title: str, ben: m.Beneficiary | None, facility_id: str, ref_type: str, ref_id: str) -> str:
    """One open task for each matter, however many replies come in."""
    if not db.scalar(select(m.Task.task_id).where(m.Task.kind == kind, m.Task.ref_type == ref_type, m.Task.ref_id == ref_id, m.Task.facility_id == facility_id, m.Task.status == "Open").limit(1)):
        db.add(m.Task(assigned_to=db.get(m.Facility, facility_id).coordinator_user_id, facility_id=facility_id, beneficiary_id=ben.beneficiary_id if ben else None,
                      kind=kind, title=title[:200], due_on=local_today(), ref_type=ref_type, ref_id=ref_id))
    return "Task"


def _about(e: Event) -> tuple[str, str]:
    """The kind of task for a typed reply, and what to add to its title. The words themselves are never put in a task."""
    return {"unwell": ("Side effect", " and may be unwell"), "call": ("Call back", " and asked for help or a call"),
            "stop": ("WhatsApp reply", " and asked us to stop messages")}.get(topic(e.words) if e.kind == "text" else None, ("WhatsApp reply", ""))


def _unclear(db: Session, mobile: str | None, about: tuple[str, str] = ("WhatsApp reply", "")) -> str:
    """We cannot tell which message this answers, so no dose is changed, even if only one person uses the number."""
    people = db.scalars(select(m.Beneficiary).where(~m.Beneficiary.is_deleted, or_(m.Beneficiary.whatsapp_no == mobile, m.Beneficiary.mobile == mobile))).all() if mobile else []
    if not people:
        return "Ignored"
    ref = hashlib.sha256(mobile.encode()).hexdigest()[:39]
    for facility_id in sorted({p.facility_id for p in people}):
        mine = [p for p in people if p.facility_id == facility_id]
        one = mine[0] if len(mine) == 1 and len(people) == 1 else None
        who = one.name if one else f"a number used by {len(people)} people (ending {mobile[-4:]})"
        _task(db, about[0], f"Unclear WhatsApp reply from {who}{about[1]} – call. No dose was changed", one, facility_id, "whatsapp", ref + ("s" if "stop" in about[1] else ""))
    return "Task"


def _reply(db: Session, e: Event, row: m.WebhookEvent) -> str:
    msg = _message(db, e.provider_message_id)
    if msg and msg.recipient == "doctor" and msg.ref_type == "consult" and e.kind == "button" and e.mobile and msg.recipient_mobile == e.mobile:
        return _doctor_tap(db, e, msg)
    if msg and not e.mobile and msg.recipient == "beneficiary":        # WhatsApp can hide the number of people with a username
        ben = db.get(m.Beneficiary, msg.beneficiary_id)
        return _task(db, "WhatsApp reply", f"WhatsApp reply to a message sent to {ben.name}, number not shown – call. No dose was changed", ben, ben.facility_id, "reply", str(msg.message_id))
    if msg is None or not e.mobile or msg.recipient != "beneficiary" or msg.recipient_mobile != e.mobile:
        return _unclear(db, e.mobile, _about(e))
    ben = db.get(m.Beneficiary, msg.beneficiary_id)
    action = json.loads(msg.buttons_json or "{}").get(e.button or "") if e.kind == "button" else None
    if action not in ACTIONS:      # a typed reply, or a button with no meaning set: a person has to read it
        kind, more = _about(e)
        return _task(db, kind, f"{ben.name} replied on WhatsApp{more} – call. No dose was changed", ben, ben.facility_id, "stop" if "stop" in more else "reply", str(msg.message_id))
    if action == "ok": return "No change"          # "Ok" or "Understood" under a message: nothing to do
    if action in CONSULT_ACTIONS:
        if CONSULT_ACTIONS[action] != msg.template_id: return "No change"
        if action in ("view_slots", "pick_slot", "no_slot"): return _slots(db, ben, msg, action, e.button or "")
        if action == "reschedule":
            return _task(db, "Call back", f"{ben.name} asked on WhatsApp to change the video consultation time ({msg.ref_id}) – call", ben, ben.facility_id, "consult", msg.ref_id or str(msg.message_id))
        return _task(db, "WhatsApp reply", f"{ben.name} asked on WhatsApp for the prescription file ({msg.ref_id}) – share it", ben, ben.facility_id, "reply", str(msg.message_id))
    if action in ("forgot", "medicine_finished"):
        if msg.template_id != "dose_not_taken_reply": return "No change"
        first = _first(db, msg, row, ("forgot", "medicine_finished"))
        if first and first != action:
            _already(db, ben, msg, first, action)
            return "No change"
        return _reason(db, ben, msg, action)
    if action == "well":
        if msg.template_id != "health_checkin": return "No change"
        if first := _first(db, msg, row, ("call_me", "side_effect")):       # they asked for a call or felt unwell: that stays, and the call is still made
            _already(db, ben, msg, first, action)
            return "No change"
        _ack(db, "checkin_well_reply", ben, msg, {"name": ben.name})
        db.add(m.ActivityLog(user_name=ben.name, app="WhatsApp", action="TPT", detail="Health check-in: I am well", ref_type="beneficiary", ref_id=ben.beneficiary_id))
        return "Applied"
    if action == "call_me":
        _ack(db, "call_me_reply", ben, msg)
        return _task(db, "Call back", f"{ben.name} asked for a call", ben, ben.facility_id, "reply", str(msg.message_id))
    dose = db.scalar(select(m.DoseLog).where(m.DoseLog.dose_id == msg.dose_id).with_for_update()) if msg.dose_id and msg.template_id in DOSE_MESSAGES else None
    course = db.get(m.TptCourse, dose.course_id) if dose else None
    if action == "side_effect":    # this does not say whether the dose was taken, so the dose stays as it is
        if dose and not dose.side_effect: dose.side_effect = "Reported on WhatsApp"
        ref = ("tpt", str(course.course_id)) if course else ("reply", str(msg.message_id))
        before = db.scalar(select(m.Task.task_id).where(m.Task.kind == "Side effect", m.Task.ref_type == ref[0], m.Task.ref_id == ref[1], m.Task.status == "Open").limit(1))
        if not before: make_message(db, "dose_side_effect", ben, msg.recipient_mobile, {"name": ben.name}, ref[0], ref[1])
        return _task(db, "Side effect", f"{ben.name} reported feeling unwell{' after a dose' if dose else ''} – call", ben, ben.facility_id, *ref)
    if not dose or not course or course.beneficiary_id != ben.beneficiary_id:
        return _unclear(db, e.mobile)
    wanted = "Taken" if action == "taken" else "Missed"
    if dose.status == wanted and dose.reason_not_taken != "No reply":
        return "No change"         # tapped twice
    marked_by_us = dose.status == "Missed" and dose.reason_not_taken == "No reply"
    # "Not taken" this morning, then "Taken" on today's second reminder: the later answer is the right one
    later = wanted == "Taken" and msg.template_id == "dose_repeat" and dose.due_date == local_today() and said_not_taken(dose)
    if course.status != "On treatment" or not (dose.status == "Pending" or marked_by_us or later):
        if dose.reported_via == "WhatsApp" and dose.status in ("Taken", "Missed") and not marked_by_us:        # their own earlier answer, not one that staff recorded
            who = db.get(m.AppUser, db.get(m.Facility, ben.facility_id).coordinator_user_id or 0)
            if who: _ack(db, "already_answered", ben, msg, {"name": ben.name, "answer": ANSWER["taken" if dose.status == "Taken" else "not_taken"], "coordinator": who.name})
        return _task(db, "WhatsApp reply", f"{ben.name}: reply \"{'taken' if action == 'taken' else 'not taken'}\" for dose {dose.dose_no} differs from the record ({dose.status.lower()}) – call. Nothing was changed",
                     ben, ben.facility_id, "dose", str(dose.dose_id))
    from ..routers.tpt import record_dose
    record_dose(db, course, dose, wanted, "WhatsApp", None if wanted == "Taken" else "Not taken", dose.side_effect)
    db.add(m.ActivityLog(user_name=ben.name, app="WhatsApp", action="TPT", detail=f"Dose {dose.dose_no}: {action.replace('_', ' ')}", ref_type="beneficiary", ref_id=ben.beneficiary_id))
    _dose_answer(db, ben, msg, course, dose, wanted)
    return "Applied"


def _reason(db: Session, ben: m.Beneficiary, msg: m.MessageLog, action: str) -> str:
    """Why the dose was not taken, tapped under our answer to "Not taken". It never changes the dose."""
    dose = db.get(m.DoseLog, msg.dose_id) if msg.dose_id else None
    if action == "medicine_finished":
        who = db.get(m.AppUser, db.get(m.Facility, ben.facility_id).coordinator_user_id or 0)
        if who: _ack(db, "refill_reply", ben, msg, {"coordinator": who.name})        # it says the coordinator has been told: that is the task below
        return _task(db, "Medicine finished", f"{ben.name} has no medicine left – arrange a refill today", ben, ben.facility_id, "reply", str(msg.message_id))
    # "Forgot": we promise a second reminder only if one will really be made today (see jobs.send_dose_repeats)
    hours = number_setting(db, "repeatReminderHours", 3)
    at = to_local(dose.reported_at + timedelta(hours=hours)) if dose and hours and dose.due_date == local_today() and said_not_taken(dose) else None
    made = at and db.scalar(select(m.MessageLog.message_id).where(m.MessageLog.auto_key == f"dose_repeat:{dose.dose_id}"))
    if at and not made and at.date() == local_today() and 8 <= at.hour < 21:
        _ack(db, "forgot_reply", ben, msg, {"time": f"{at:%I:%M %p}".lstrip("0")})
        return "Applied"
    return _task(db, "WhatsApp reply", f"{ben.name} forgot {'dose ' + str(dose.dose_no) if dose else 'a dose'} – call. No second reminder will go out today", ben, ben.facility_id, "reply", str(msg.message_id))


def _dose_answer(db: Session, ben: m.Beneficiary, msg: m.MessageLog, course: m.TptCourse, dose: m.DoseLog, wanted: str) -> None:
    """The next-day question ("we did not hear from you") has its own short answers."""
    reg, late = db.get(m.Regimen, course.regimen_id), msg.template_id == "missed_dose"
    from ..routers.tpt import actual_dose_no
    shown_no = actual_dose_no(db, dose)
    if wanted == "Missed":
        if late and reg.dose_interval_days > 1:         # it says "please take it today" and "we have informed your coordinator". With a dose every day, that would mean two doses today
            _task(db, "Dose not taken", f"{ben.name} did not take dose {shown_no} – call to help", ben, ben.facility_id, "dose", str(dose.dose_id))
            return _ack(db, "followup_not_taken_reply", ben, msg)
        return _ack(db, "dose_not_taken_reply", ben, msg, {"name": ben.name, "dose_no": shown_no, "facility": db.get(m.Facility, ben.facility_id).name})
    if late: return _ack(db, "followup_taken_reply", ben, msg)
    due = db.scalar(select(func.min(m.DoseLog.due_date)).where(m.DoseLog.course_id == course.course_id, m.DoseLog.status == "Pending", m.DoseLog.due_date > local_today()))
    _ack(db, "dose_taken_reply", ben, msg, {"name": ben.name, "dose_no": shown_no, "total": reg.total_doses, "next": f"Your next dose is on {due:%d %b %Y}." if due else "There are no more doses to come.",
                                            "next_date": f"{due:%d %b %Y}" if due else ""})        # empty after the last dose: a template that names the next date cannot be used


def _coordinator(db: Session, ben: m.Beneficiary, c: m.Teleconsult) -> str:
    """Who will act: the clinic's coordinator, who gets the task, or else the one who booked the consultation."""
    who = db.get(m.AppUser, db.get(m.Facility, ben.facility_id).coordinator_user_id or 0)
    return who.name if who else c.coordinator_name or "your coordinator"


def _doctor_ack(db: Session, template: str, ben: m.Beneficiary, msg: m.MessageLog, values: dict | None = None) -> None:
    """Our answer to the doctor's tap, to the doctor's number. One of each kind for each message."""
    key = f"ack:{template}:{msg.message_id}"
    if settings.whatsapp_mode == "off" or db.scalar(select(m.MessageLog.message_id).where(m.MessageLog.auto_key == key)): return
    make_message(db, template, ben, msg.recipient_mobile, values or {}, "consult", msg.ref_id, recipient="doctor", auto_key=key, expires_at=utcnow() + timedelta(hours=1))
    db.flush()


def _doctor_tap(db: Session, e: Event, msg: m.MessageLog) -> str:
    """A button the doctor tapped under our teleconsultation message, from the number we sent it to. It counts only while
    the consultation is still at that step and that doctor is still assigned; otherwise nothing changes."""
    from ..routers.consults import event, send_thanks
    action = json.loads(msg.buttons_json or "{}").get(e.button or "")
    c = db.scalar(select(m.Teleconsult).where(m.Teleconsult.consult_id == msg.ref_id).with_for_update())
    if not c or CONSULT_ACTIONS.get(action or "") != msg.template_id: return "No change"
    doctor, ben = db.get(m.Doctor, c.doctor_id), db.get(m.Beneficiary, c.beneficiary_id)
    if not doctor or doctor.mobile != msg.recipient_mobile or not ben or ben.is_deleted: return "No change"
    if action in ("share_times", "doctor_unavailable"):
        if c.status != "Awaiting doctor": return "No change"
        if action == "share_times":
            event(db, c.consult_id, doctor.name, "wa", "Doctor tapped \"Share my times\" on WhatsApp")
            return _task(db, "Teleconsultation", f"{doctor.name} is ready to give times for {ben.name} ({c.consult_id}) – call the doctor and enter the times", ben, ben.facility_id, "consult", c.consult_id)
        event(db, c.consult_id, doctor.name, "wa", "Doctor tapped \"Not available\" on WhatsApp")
        _doctor_ack(db, "consult_unavailable_reply", ben, msg, {"coordinator": _coordinator(db, ben, c)})
        return _task(db, "Teleconsultation", f"{doctor.name} is not available for {ben.name} ({c.consult_id}) – choose another doctor or ask again", ben, ben.facility_id, "consult", c.consult_id)
    if c.status != "Scheduled" or not c.scheduled_at or c.scheduled_at > utcnow(): return "No change"
    if action == "consult_done":
        c.status = "Completed"
        event(db, c.consult_id, doctor.name, "wa", "Doctor marked the consultation completed on WhatsApp")
        _doctor_ack(db, "consult_completed_reply", ben, msg)
        send_thanks(db, c, ben, doctor)
        return "Applied"
    c.status = "No-show"
    event(db, c.consult_id, doctor.name, "wa", f"Doctor said on WhatsApp that {ben.name} did not join")
    _doctor_ack(db, "consult_no_show_reply", ben, msg, {"coordinator": _coordinator(db, ben, c), "name": ben.name})
    return _task(db, "Call back", f"{ben.name} did not join the video consultation ({c.consult_id}) – call and book a new time", ben, ben.facility_id, "consult", c.consult_id)


SLOT_ROW, NONE_ROW = "slot:", "slot:none"


def _slots(db: Session, ben: m.Beneficiary, msg: m.MessageLog, action: str, row_id: str) -> str:
    """The person chooses the time on WhatsApp. "View Slots" under the approved template answers with a list of the doctor's
    times (an ordinary message: the tap has opened the 24-hour window). A time picked from that list is booked like the coordinator's
    confirm, after the same checks. Only while the consultation is waiting for the person, so the first choice stays."""
    from ..routers.consults import pick_slot, slot_label
    c = db.scalar(select(m.Teleconsult).where(m.Teleconsult.consult_id == msg.ref_id).with_for_update())
    if not c or c.beneficiary_id != ben.beneficiary_id or c.status != "Awaiting patient": return "No change"
    doctor = db.get(m.Doctor, c.doctor_id)
    slots = [x for x in db.scalars(select(m.ConsultSlot).where(m.ConsultSlot.consult_id == c.consult_id).order_by(m.ConsultSlot.proposed_at))
             if x.proposed_at > utcnow() + timedelta(minutes=30)][:9]
    if action == "view_slots":
        if not slots or not doctor:
            return _task(db, "Teleconsultation", f"{ben.name} tapped View Slots, but none of the doctor's times is still ahead ({c.consult_id}) – ask the doctor again and call", ben, ben.facility_id, "consult", c.consult_id)
        rows = [[f"{SLOT_ROW}{x.slot_id}", slot_label(x.proposed_at), "", "pick_slot"] for x in slots] + [[NONE_ROW, "None of these suit me", "Your coordinator will call you", "no_slot"]]
        _ack(db, "consult_slot_list", ben, msg, {"doctor": doctor.name, "_rows": rows, "_list_button": "Choose a time"})
        return "Applied"
    if action == "no_slot":
        _ack(db, "consult_noslot_reply", ben, msg, {"coordinator": _coordinator(db, ben, c)})
        return _task(db, "Call back", f"None of the doctor's times suit {ben.name} ({c.consult_id}) – call to find a time", ben, ben.facility_id, "consult", c.consult_id)
    chosen = next((x for x in slots if f"{SLOT_ROW}{x.slot_id}" == row_id), None)
    if not chosen or not doctor:
        return _task(db, "Teleconsultation", f"{ben.name} picked a time on WhatsApp that is no longer open ({c.consult_id}) – call", ben, ben.facility_id, "consult", c.consult_id)
    if not pick_slot(db, c, chosen, ben, doctor):
        return _task(db, "Teleconsultation", f"{ben.name} picked {slot_label(chosen.proposed_at)}, but {doctor.name} is now busy then ({c.consult_id}) – call", ben, ben.facility_id, "consult", c.consult_id)
    return "Applied"
