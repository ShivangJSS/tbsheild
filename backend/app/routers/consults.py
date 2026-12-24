"""Teleconsultation (video call), e-prescription, and the PDF documents."""
import json
import logging
import re
import secrets
from datetime import datetime, timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models as m
from ..db import get_db
from ..deps import LAB, Caller, check_facility, facility_ids_in_scope, mis_user, signed_in
from ..errors import Problem
from ..security import to_local, to_utc, utcnow
from ..services import pdfs
from ..services.common import audit, get_setting, has_real_link, make_message, meet_url, next_id, paged, pasted_meet_link, queue_message
from ..services.google_meet import MeetError, create_open_meet_space, is_google_meet_configured
from ..services.lab import report_pdf
from .beneficiaries import get_ben
from .vouchers import get_result

log = logging.getLogger("tbshield.consults")
CONSULT_MINUTES = 15      # the doctor is asked for 15-minute calls; the end time in the doctor's message is the start plus this
router = APIRouter(tags=["Teleconsultation"])
OPEN = ("Awaiting doctor", "Awaiting patient", "Scheduled")


class ConsultIn(BaseModel):
    beneficiary_id: str
    doctor_id: str
    reason: str = Field(min_length=3, max_length=120)
    slots: list[datetime] = Field([], max_length=6, description="Times the doctor has offered, if already known")
    agreed_at: datetime | None = Field(None, description="A time already agreed with both by phone: the consultation is scheduled in the same step")
    meet_link: str | None = Field(None, max_length=120, description="With agreed_at: the link of a meeting the coordinator created in Google Meet")


class ConsultPatch(BaseModel):
    action: str = Field(pattern="^(doctor_times|confirm|complete|no_show|cancel|ask_again|change_doctor|reschedule|remind|set_link)$")
    slots: list[datetime] = Field([], max_length=6)
    slot: datetime | None = None
    manual: bool = False               # the coordinator agreed this time by phone; it need not be one of the offered times
    doctor_id: str | None = None       # for change_doctor
    note: str | None = Field(None, max_length=200, description="How or why, written to the timeline")
    duration_min: int | None = Field(None, ge=1, le=240)
    summary: str | None = Field(None, max_length=4000)
    meet_link: str | None = Field(None, max_length=120, description="For set_link, confirm and reschedule: the link of a meeting the coordinator created in Google Meet")


class RxIn(BaseModel):
    regimen_id: str | None = None
    weight_kg: Decimal | None = Field(None, ge=1, le=300, decimal_places=1)
    medicines: list[list[str]] = Field([], max_length=12, description="Rows of [medicine, dose, frequency, duration]; may be empty for advice only")
    advice: list[str] = Field([], max_length=12)
    note: str | None = Field(None, max_length=1000)


def naive(d: datetime) -> datetime:
    """A consultation time as typed (India time unless it carries its own offset) -> UTC, to the minute."""
    when = to_utc(d).replace(second=0, microsecond=0)
    if when > utcnow() + timedelta(days=366):
        raise Problem(422, "The time is more than a year away.", "invalid_input")
    return when


def local(d: datetime) -> datetime:
    return to_local(d)


def _room() -> str:
    """Placeholder room code. The Google Meet connection (added with the Meet account) will create the real meeting."""
    return "-".join("".join(secrets.choice("abcdefghijkmnopqrstuvwxyz") for _ in range(n)) for n in (3, 4, 3))


def set_room(c: m.Teleconsult, pasted: str | None) -> bool:
    """Gives the consultation its link: the one the coordinator pasted, else the real link it already has,
    else a new Google Meet room (when Meet is connected), else a placeholder code. True if a pasted link was stored.
    If Google fails, the consultation still goes ahead with a placeholder: the coordinator can paste a link, and a placeholder is never sent."""
    if (pasted or "").strip():
        link = pasted_meet_link(pasted)
        if not link: raise Problem(422, "This is not a Google Meet link. Paste the whole link, like https://meet.google.com/abc-defg-hij.", "invalid_meet_link")
        c.meet_link = link
        return True
    if has_real_link(c): return False
    if is_google_meet_configured():
        try:
            c.meet_link = create_open_meet_space()
            return False
        except MeetError as exc:
            log.warning("Google Meet room not made for %s: %s", c.consult_id, exc)
    c.meet_link = c.meet_link or _room()
    return False


def event(db, consult_id, by, kind, text):
    db.add(m.ConsultEvent(consult_id=consult_id, at=utcnow(), by_name=by, kind=kind, text=text[:300]))


def to_doctor(db, template_id, doctor: m.Doctor, ben: m.Beneficiary, values: dict, consult_id: str, **more) -> None:
    if doctor.mobile:
        make_message(db, template_id, ben, doctor.mobile, values, "consult", consult_id, recipient="doctor", **more)


def link_values(c: m.Teleconsult, b: m.Beneficiary, d: m.Doctor) -> dict:
    """_at is not shown: the sender uses it to see whether the time has changed since."""
    start = local(c.scheduled_at)
    return {"name": b.name, "doctor": d.name, "date": f"{start:%d %b %Y}", "time": f"{start:%H:%M}",
            "date_time": f"{start:%d %b %Y, %H:%M}", "end_time": f"{start + timedelta(minutes=CONSULT_MINUTES):%H:%M}",
            "meet_link": meet_url(c), "_at": c.scheduled_at.isoformat()}


def send_links(db: Session, c: m.Teleconsult, b: m.Beneficiary, d: m.Doctor) -> None:
    """Saves the link messages. Without a link pasted by the coordinator the link is a placeholder, and the sender holds these messages (see sender.py)."""
    values = link_values(c, b, d)
    queue_message(db, "consult_link_patient", b, values, "consult", c.consult_id, expires_at=c.scheduled_at)
    to_doctor(db, "consult_link_doctor", d, b, values, c.consult_id, expires_at=c.scheduled_at)


def last_test(db: Session, b: m.Beneficiary) -> str:
    """The short name of the person's latest reported test (e.g. "IGRA"), for the approved wording "about your {{3}} result".
    Never the result itself. Empty if no test has been reported: the message is then held and the coordinator calls."""
    return db.scalar(select(m.TestType.short_name).join(m.Voucher, m.Voucher.test_id == m.TestType.test_id).join(m.LabResult, m.LabResult.voucher_id == m.Voucher.voucher_id)
                     .where(m.Voucher.beneficiary_id == b.beneficiary_id, m.LabResult.status.in_(("Complete", "Edited")))
                     .order_by(m.LabResult.reported_on.desc(), m.LabResult.result_id.desc()).limit(1)) or ""


def choose_values(db: Session, b: m.Beneficiary, d: m.Doctor, reason: str) -> dict:
    return {"name": b.name, "doctor": d.name, "reason": reason, "test": last_test(db, b)}


def slot_label(at: datetime) -> str:
    """A time as shown in the WhatsApp list: at most 24 letters, e.g. "Tue 16 Dec, 11:00 AM"."""
    return f"{local(at):%a %d %b, %I:%M %p}".replace(" 0", " ")


def pick_slot(db: Session, c: m.Teleconsult, slot: m.ConsultSlot, b: m.Beneficiary, d: m.Doctor) -> bool:
    """The person picked one of the doctor's times on WhatsApp. Booked as when the coordinator confirms it; False if the doctor is busy then."""
    clash = db.scalar(select(m.Teleconsult.consult_id).where(m.Teleconsult.doctor_id == c.doctor_id, m.Teleconsult.status == "Scheduled", m.Teleconsult.consult_id != c.consult_id,
                                                              m.Teleconsult.scheduled_at > slot.proposed_at - timedelta(minutes=c.slot_minutes),
                                                              m.Teleconsult.scheduled_at < slot.proposed_at + timedelta(minutes=c.slot_minutes)))
    if clash: return False
    for s_ in db.scalars(select(m.ConsultSlot).where(m.ConsultSlot.consult_id == c.consult_id)): s_.is_chosen = s_ is slot
    c.status, c.scheduled_at = "Scheduled", slot.proposed_at
    set_room(c, None)
    send_links(db, c, b, d)
    event(db, c.consult_id, b.name, "wa", f"Time chosen on WhatsApp: {local(slot.proposed_at):%d %b %Y, %H:%M}; messages saved for both")
    return True


def plain_doctor(name: str) -> str:
    """The approved thank-you says "Dr. {{1}}", so a name saved as "Dr. Priya Raman" is given without its "Dr."."""
    return re.sub(r"^\s*dr\.?\s+", "", name or "", flags=re.I).strip() or name


def send_thanks(db: Session, c: m.Teleconsult, b: m.Beneficiary, d: m.Doctor) -> None:
    """Once, when the consultation is completed: in the screens or by the doctor's tap on WhatsApp."""
    fac = db.get(m.Facility, b.facility_id)
    who = db.get(m.AppUser, fac.coordinator_user_id) if fac and fac.coordinator_user_id else None
    key = f"consult_thanks:{c.consult_id}"
    if db.scalar(select(m.MessageLog.message_id).where(m.MessageLog.auto_key == key)): return
    queue_message(db, "consult_thanks", b, {"doctor_plain": plain_doctor(d.name), "coordinator": who.name if who else c.coordinator_name or "your coordinator"},
                  "consult", c.consult_id, auto_key=key, expires_at=utcnow() + timedelta(hours=24))
    db.flush()


def consult_out(db: Session, c: m.Teleconsult, full: bool = False) -> dict:
    b, d = db.get(m.Beneficiary, c.beneficiary_id), db.get(m.Doctor, c.doctor_id)
    rx = db.scalar(select(m.Prescription).where(m.Prescription.consult_id == c.consult_id))
    out = {"consult_id": c.consult_id, "beneficiary_id": b.beneficiary_id, "beneficiary_name": b.name, "facility_id": b.facility_id, "doctor": {"doctor_id": d.doctor_id, "name": d.name},
           "coordinator": c.coordinator_name, "reason": c.reason, "status": c.status, "slot_minutes": c.slot_minutes, "scheduled_at": c.scheduled_at, "meet_link": c.meet_link, "meet_link_real": has_real_link(c),
           "duration_min": c.duration_min, "prescription_id": rx.prescription_id if rx else None}
    if full:
        out |= {"summary": c.summary, "is_recorded": c.is_recorded,
                "slots": [{"proposed_at": s.proposed_at, "is_chosen": s.is_chosen} for s in db.scalars(select(m.ConsultSlot).where(m.ConsultSlot.consult_id == c.consult_id).order_by(m.ConsultSlot.proposed_at))],
                "timeline": [{"at": e.at, "by": e.by_name, "kind": e.kind, "text": e.text} for e in db.scalars(select(m.ConsultEvent).where(m.ConsultEvent.consult_id == c.consult_id).order_by(m.ConsultEvent.at, m.ConsultEvent.event_id))],
                "prescription": rx_out(rx) if rx else None}
    return out


def rx_out(rx: m.Prescription) -> dict:
    return {"prescription_id": rx.prescription_id, "rx_no": rx.rx_no, "regimen_id": rx.regimen_id, "weight_kg": rx.weight_kg, "medicines": json.loads(rx.medicines_json), "advice": json.loads(rx.advice_json or "[]"),
            "note": rx.note, "signed_by": rx.signed_by, "signed_at": rx.signed_at}


def get_consult(db: Session, caller: Caller, consult_id: str) -> m.Teleconsult:
    c = db.get(m.Teleconsult, consult_id)
    if not c: raise Problem(404, "Consultation not found.", "not_found")
    get_ben(db, caller, c.beneficiary_id)
    return c


def _set_slots(db: Session, c: m.Teleconsult, slots: list[datetime]) -> None:
    times = sorted({naive(s) for s in slots})
    if any(t <= utcnow() for t in times): raise Problem(422, "Offered times must be in the future.", "invalid_input")
    have = set(db.scalars(select(m.ConsultSlot.proposed_at).where(m.ConsultSlot.consult_id == c.consult_id)))
    db.add_all(m.ConsultSlot(consult_id=c.consult_id, proposed_at=t) for t in times if t not in have)


@router.get("/consults", summary="Teleconsultations in scope")
def list_consults(status: str | None = None, doctor: str | None = None, beneficiary: str | None = None, page: int = Query(1, ge=1, le=100000), size: int = Query(25, ge=1, le=200),
                  caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    q = select(m.Teleconsult).join(m.Beneficiary, m.Beneficiary.beneficiary_id == m.Teleconsult.beneficiary_id).order_by(m.Teleconsult.created_at.desc(), m.Teleconsult.consult_id.desc())
    scope = facility_ids_in_scope(db, caller)
    if scope is not None: q = q.where(m.Beneficiary.facility_id.in_(scope))
    if status: q = q.where(m.Teleconsult.status == status)
    if doctor: q = q.where(m.Teleconsult.doctor_id == doctor)
    if beneficiary: q = q.where(m.Teleconsult.beneficiary_id == beneficiary)
    return paged(db, q, page, size, lambda r: consult_out(db, r[0]))


@router.post("/consults", status_code=201, summary="Request a teleconsultation")
def request_consult(body: ConsultIn, caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    """Without times: the doctor is asked for available times. With times: the beneficiary is asked to choose one."""
    b = get_ben(db, caller, body.beneficiary_id)
    d = db.get(m.Doctor, body.doctor_id)
    if not d or not d.is_active: raise Problem(404, "Doctor not found.", "not_found")
    check_facility(db, caller, d.facility_id)
    if db.scalar(select(m.Teleconsult.consult_id).where(m.Teleconsult.beneficiary_id == b.beneficiary_id, m.Teleconsult.status.in_(OPEN))):
        raise Problem(409, f"{b.name} already has a consultation in progress.", "consult_in_progress")
    c = m.Teleconsult(consult_id=next_id(db, m.Teleconsult.consult_id, "TC-"), beneficiary_id=b.beneficiary_id, doctor_id=d.doctor_id, coordinator_user_id=caller.user.user_id,
                      coordinator_name=caller.user.name, reason=body.reason, slot_minutes=int(get_setting(db, "consultSlotMins", "15")), is_recorded=get_setting(db, "recordConsults", "true") == "true")
    db.add(c); db.flush()
    event(db, c.consult_id, caller.user.name, "sys", f"Consultation requested ({body.reason})")
    if body.agreed_at:
        when = naive(body.agreed_at)
        if when <= utcnow(): raise Problem(422, "The agreed time must be in the future.", "invalid_input")
        if db.scalar(select(m.Teleconsult.consult_id).where(m.Teleconsult.doctor_id == d.doctor_id, m.Teleconsult.status == "Scheduled", m.Teleconsult.scheduled_at > when - timedelta(minutes=c.slot_minutes), m.Teleconsult.scheduled_at < when + timedelta(minutes=c.slot_minutes))):
            raise Problem(409, f"{d.name} already has a consultation at that time.", "doctor_busy")
        db.add(m.ConsultSlot(consult_id=c.consult_id, proposed_at=when, is_chosen=True))
        c.status, c.scheduled_at = "Scheduled", when
        pasted = set_room(c, body.meet_link)
        send_links(db, c, b, d)
        event(db, c.consult_id, caller.user.name, "manual", f"Time agreed with doctor and beneficiary by phone: {local(when):%d %b %Y, %H:%M}; messages saved for both")
        if pasted: event(db, c.consult_id, caller.user.name, "meet", "Google Meet link added by the coordinator")
    elif body.slots:
        _set_slots(db, c, body.slots); c.status = "Awaiting patient"
        queue_message(db, "consult_choose_time", b, choose_values(db, b, d, body.reason), "consult", c.consult_id)
        event(db, c.consult_id, "System", "wa", f"Message saved for {b.name}: time options")
    else:
        to_doctor(db, "consult_doctor_times", d, b, {"doctor": d.name, "name": b.name, "age_sex": f"{b.age}{b.gender}", "ben_id": b.beneficiary_id, "reason": body.reason, "coordinator": caller.user.name}, c.consult_id)
        event(db, c.consult_id, "System", "wa", f"Message saved for {d.name}: asking for available times")
    audit(db, caller, "Teleconsultation", f"Requested consultation for {b.name} with {d.name}", "consult", c.consult_id); db.commit()
    return consult_out(db, c, full=True)


@router.get("/consults/{consult_id}", summary="One consultation with times, timeline and prescription")
def one_consult(consult_id: str, caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    return consult_out(db, get_consult(db, caller, consult_id), full=True)


@router.patch("/consults/{consult_id}", summary="Move a consultation on: doctor_times, confirm, complete, no_show, cancel")
def move_consult(consult_id: str, body: ConsultPatch, caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    c = get_consult(db, caller, consult_id)
    b, d, who = db.get(m.Beneficiary, c.beneficiary_id), db.get(m.Doctor, c.doctor_id), caller.user.name
    if c.status not in OPEN: raise Problem(409, f"This consultation is already {c.status.lower()}.", "consult_closed")
    note = (body.note or "").strip()
    if body.action == "doctor_times":
        if not body.slots: raise Problem(422, "Give at least one time.", "invalid_input")
        _set_slots(db, c, body.slots); c.status = "Awaiting patient"
        queue_message(db, "consult_choose_time", b, choose_values(db, b, d, c.reason), "consult", consult_id)
        event(db, consult_id, who, "manual" if body.manual else "sys", (f"{note} – " if note else "") + f"{len(body.slots)} time(s) from {d.name}; message with the time options saved")
    elif body.action == "confirm":
        if not body.slot: raise Problem(422, "Give the chosen time.", "invalid_input")
        when = naive(body.slot)
        slots = db.scalars(select(m.ConsultSlot).where(m.ConsultSlot.consult_id == consult_id)).all()
        chosen = next((s for s in slots if s.proposed_at == when), None)
        # Once the doctor has given times, only one of those can be confirmed (other times: ask the doctor again).
        # With no times from the doctor yet, the coordinator may enter the time agreed with both by phone.
        if not chosen and body.manual and not slots:
            if when <= utcnow(): raise Problem(422, "The time must be in the future.", "invalid_input")
            chosen = m.ConsultSlot(consult_id=consult_id, proposed_at=when); db.add(chosen); slots.append(chosen)
        if not chosen: raise Problem(409, "This is not one of the times the doctor gave. Choose one of the doctor's times, or ask the doctor for other times.", "slot_not_offered")
        clash = db.scalar(select(m.Teleconsult.consult_id).where(m.Teleconsult.doctor_id == c.doctor_id, m.Teleconsult.status == "Scheduled", m.Teleconsult.consult_id != consult_id,
                                                                  m.Teleconsult.scheduled_at > when - timedelta(minutes=c.slot_minutes), m.Teleconsult.scheduled_at < when + timedelta(minutes=c.slot_minutes)))
        if clash: raise Problem(409, f"{d.name} already has a consultation at that time.", "doctor_busy")
        for s in slots: s.is_chosen = s is chosen
        c.status, c.scheduled_at = "Scheduled", when
        # The coordinator's pasted link, or a placeholder room code until one is added (action set_link).
        pasted = set_room(c, body.meet_link)
        send_links(db, c, b, d)
        event(db, consult_id, who, "manual" if body.manual else "sys", (f"{note} – " if note else "") + f"Confirmed for {local(when):%d %b %Y, %H:%M}; messages saved for both")
        if pasted: event(db, consult_id, who, "meet", "Google Meet link added by the coordinator")
    elif body.action == "set_link":
        if c.status != "Scheduled": raise Problem(409, "A link can be added only to a scheduled consultation.", "not_scheduled")
        if not (body.meet_link or "").strip(): raise Problem(422, "Paste the Google Meet link.", "invalid_input")
        had = has_real_link(c)
        set_room(c, body.meet_link)
        send_links(db, c, b, d)
        event(db, consult_id, who, "meet", f"Google Meet link {'changed' if had else 'added'} by the coordinator; messages saved for both")
    elif body.action == "complete":
        if c.status != "Scheduled": raise Problem(409, "Only a scheduled consultation can be completed.", "not_scheduled")
        c.status, c.duration_min, c.summary = "Completed", body.duration_min, (body.summary or "").strip() or None
        event(db, consult_id, who, "sys", "Consultation completed" + (f" ({body.duration_min} min)" if body.duration_min else ""))
        send_thanks(db, c, b, d)
    elif body.action in ("ask_again", "change_doctor", "reschedule"):
        # back to the start: earlier times are dropped and the doctor is asked for new ones (or a new time is set directly)
        if body.action == "change_doctor":
            new = db.get(m.Doctor, body.doctor_id or "")
            if not new or not new.is_active: raise Problem(404, "Doctor not found.", "not_found")
            check_facility(db, caller, new.facility_id)
            if new.doctor_id == c.doctor_id: raise Problem(409, "This doctor is already assigned.", "same_doctor")
            event(db, consult_id, who, "manual", f"Doctor changed from {d.name} to {new.name}")
            c.doctor_id, d = new.doctor_id, new
        for s_ in db.scalars(select(m.ConsultSlot).where(m.ConsultSlot.consult_id == consult_id)): db.delete(s_)
        db.flush()
        if body.action == "reschedule" and body.slot:
            when = naive(body.slot)
            if when <= utcnow(): raise Problem(422, "The new time must be in the future.", "invalid_input")
            db.add(m.ConsultSlot(consult_id=consult_id, proposed_at=when, is_chosen=True))
            c.status, c.scheduled_at = "Scheduled", when
            set_room(c, body.meet_link)
            send_links(db, c, b, d)
            event(db, consult_id, who, "manual", f"Rescheduled{' – ' + note if note else ''}: new time {local(when):%d %b %Y, %H:%M}; messages saved for both")
        else:
            c.status, c.scheduled_at = "Awaiting doctor", None
            to_doctor(db, "consult_doctor_times", d, b, {"doctor": d.name, "name": b.name, "age_sex": f"{b.age}{b.gender}", "ben_id": b.beneficiary_id, "reason": c.reason, "coordinator": who}, consult_id)
            label = {"ask_again": "Asked the doctor for other times", "change_doctor": f"Message saved for {d.name}: asking for available times", "reschedule": "Rescheduled"}[body.action]
            event(db, consult_id, who, "manual", label + (f" – {note}" if note and body.action != "change_doctor" else ""))
    elif body.action == "remind":
        if c.status == "Awaiting doctor":
            to_doctor(db, "consult_doctor_times", d, b, {"doctor": d.name, "name": b.name, "age_sex": f"{b.age}{b.gender}", "ben_id": b.beneficiary_id, "reason": c.reason, "coordinator": who}, consult_id)
            event(db, consult_id, who, "wa", f"Message saved again for {d.name}: asking for available times")
        elif c.status == "Awaiting patient":
            queue_message(db, "consult_choose_time", b, choose_values(db, b, d, c.reason), "consult", consult_id)
            event(db, consult_id, who, "wa", f"Message saved again for {b.name}: time options")
        else:
            send_links(db, c, b, d)
            event(db, consult_id, who, "wa", f"Messages saved again for {b.name} and {d.name}")
    else:
        c.status = "No-show" if body.action == "no_show" else "Cancelled"
        event(db, consult_id, who, "manual" if note else "sys", f"Marked {c.status.lower()}" + (f" – {note}" if note else ""))
    audit(db, caller, "Teleconsultation", f"{consult_id} for {b.name}: {c.status}", "consult", consult_id); db.commit()
    return consult_out(db, c, full=True)


@router.post("/consults/{consult_id}/prescription", status_code=201, summary="Create the e-prescription for a completed consultation")
def prescribe(consult_id: str, body: RxIn, caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    c = get_consult(db, caller, consult_id)
    if c.status != "Completed": raise Problem(409, "A prescription can be written after the consultation is completed.", "not_completed")
    if db.scalar(select(m.Prescription.prescription_id).where(m.Prescription.consult_id == consult_id)): raise Problem(409, "This consultation already has a prescription.", "prescription_exists")
    if body.regimen_id and not db.get(m.Regimen, body.regimen_id): raise Problem(404, "Regimen not found.", "not_found")
    if any(len(row) != 4 or not row[0].strip() for row in body.medicines): raise Problem(422, "Each medicine needs: medicine, dose, frequency, duration.", "invalid_input")
    if not body.medicines and not body.advice and not (body.note or "").strip(): raise Problem(422, "Write at least one medicine, advice or a note.", "invalid_input")
    b, d = db.get(m.Beneficiary, c.beneficiary_id), db.get(m.Doctor, c.doctor_id)
    rx = m.Prescription(consult_id=consult_id, regimen_id=body.regimen_id, rx_no=next_id(db, m.Prescription.rx_no, "RX-"), weight_kg=body.weight_kg, medicines_json=json.dumps(body.medicines, ensure_ascii=False),
                        advice_json=json.dumps(body.advice, ensure_ascii=False), note=body.note, signed_by=d.doctor_id, signed_at=utcnow())
    db.add(rx); db.flush()
    queue_message(db, "eprescription", b, {"name": b.name, "doctor": d.name}, "consult", consult_id)
    event(db, consult_id, caller.user.name, "rx", f"e-Prescription {rx.rx_no} signed; message saved for {b.name}")
    audit(db, caller, "Teleconsultation", f"e-Prescription {rx.rx_no} for {b.name}", "consult", consult_id); db.commit()
    return rx_out(rx)


def pdf_response(data: bytes, filename: str) -> Response:
    return Response(data, media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="{filename}"', "Cache-Control": "private, no-store"})


@router.get("/prescriptions/{prescription_id}/pdf", summary="e-Prescription as a PDF", response_class=Response)
def prescription_pdf(prescription_id: int, caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    rx = db.get(m.Prescription, prescription_id)
    if not rx: raise Problem(404, "Prescription not found.", "not_found")
    c = get_consult(db, caller, rx.consult_id)
    b, d = db.get(m.Beneficiary, c.beneficiary_id), db.get(m.Doctor, c.doctor_id)
    data = pdfs.prescription(rx=rx, ben=b, facility=db.get(m.Facility, b.facility_id), doctor=d, regimen=db.get(m.Regimen, rx.regimen_id) if rx.regimen_id else None, consult=c)
    audit(db, caller, "Export", f"Opened e-prescription {rx.rx_no}", "consult", c.consult_id); db.commit()
    return pdf_response(data, f"{rx.rx_no}.pdf")


@router.get("/results/{result_id}/report.pdf", summary="Lab report as a PDF", response_class=Response, tags=["Vouchers and results"])
def result_pdf(result_id: int, caller: Caller = Depends(signed_in), db: Session = Depends(get_db)):
    if caller.role == LAB:
        r = db.get(m.LabResult, result_id)
        if not r or r.lab_id != caller.user.lab_id:
            raise Problem(404, "Result not found.", "not_found")
    else:
        r = get_result(db, mis_user(caller), result_id)
    v = db.get(m.Voucher, r.voucher_id)
    b, data = db.get(m.Beneficiary, v.beneficiary_id), report_pdf(db, r)
    audit(db, caller, "Export", f"Opened {v.test_id} report of {b.name}", "voucher", v.voucher_id); db.commit()
    return pdf_response(data, f"{v.test_id}-report-{v.voucher_id}.pdf")
