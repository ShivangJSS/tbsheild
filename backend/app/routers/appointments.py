"""Clinic visits and follow-up calls at an agreed time. Each change saves a WhatsApp message for the beneficiary."""
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models as m
from ..db import get_db
from ..deps import Caller, mis_user
from ..errors import Problem
from ..security import local_today, to_local, to_utc, utcnow
from ..services.common import appointment_values, audit, queue_message
from ..services.lab import clean_text
from .beneficiaries import get_ben

router = APIRouter(tags=["Appointments"])


class AppointmentIn(BaseModel):
    kind: str = Field(pattern="^(Clinic visit|Follow-up call)$")
    starts_at: datetime = Field(description="India time, e.g. 2026-12-05T10:30")
    note: str | None = Field(None, max_length=160, description="For staff only. It is never put in a message")


class AppointmentPatch(BaseModel):
    starts_at: datetime | None = None
    status: str | None = Field(None, pattern="^(Done|Cancelled)$")

    @model_validator(mode="after")
    def one_change(self):
        if (self.starts_at is None) == (self.status is None): raise ValueError("Send a new time, or Done or Cancelled.")
        return self


def out(a: m.Appointment) -> dict:
    return {"appointment_id": a.appointment_id, "beneficiary_id": a.beneficiary_id, "kind": a.kind, "starts_at": to_local(a.starts_at), "status": a.status, "note": a.note}


def future(when: datetime) -> datetime:
    if when.tzinfo: raise Problem(422, "Send the time in India time, without a time zone.", "invalid_input")
    at = to_utc(when.replace(second=0, microsecond=0))
    if not utcnow() < at < utcnow() + timedelta(days=366): raise Problem(422, "Choose a time from now up to one year ahead.", "bad_time")
    return at


def tell(db: Session, template: str, b: m.Beneficiary, a: m.Appointment) -> None:
    expires = a.starts_at if template in ("appointment_booked", "appointment_changed") else None
    queue_message(db, template, b, appointment_values(db, b, a), "appointment", str(a.appointment_id), expires_at=expires)


@router.get("/beneficiaries/{beneficiary_id}/appointments", summary="Clinic visits and follow-up calls, latest first")
def listing(beneficiary_id: str, caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    b = get_ben(db, caller, beneficiary_id)
    return [out(a) for a in db.scalars(select(m.Appointment).where(m.Appointment.beneficiary_id == b.beneficiary_id).order_by(m.Appointment.starts_at.desc(), m.Appointment.appointment_id.desc()).limit(100))]


@router.post("/beneficiaries/{beneficiary_id}/appointments", status_code=201, summary="Book a clinic visit or a follow-up call")
def book(beneficiary_id: str, body: AppointmentIn, caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    b, at = get_ben(db, caller, beneficiary_id), future(body.starts_at)
    db.scalar(select(m.Beneficiary.beneficiary_id).where(m.Beneficiary.beneficiary_id == b.beneficiary_id).with_for_update())        # a double click books once
    if db.scalar(select(m.Appointment.appointment_id).where(m.Appointment.beneficiary_id == b.beneficiary_id, m.Appointment.kind == body.kind, m.Appointment.starts_at == at, m.Appointment.status == "Scheduled")):
        raise Problem(409, "This is already booked for that time.", "already_booked")
    a = m.Appointment(beneficiary_id=b.beneficiary_id, kind=body.kind, starts_at=at, status="Scheduled", note=clean_text(body.note, 160), created_by=caller.user.user_id)
    db.add(a); db.flush()
    tell(db, "appointment_booked", b, a)
    audit(db, caller, "Assignment", f"{a.kind} booked for {b.name}", "beneficiary", b.beneficiary_id); db.commit()
    return out(a)


@router.patch("/appointments/{appointment_id}", summary="Move it, or mark it done or cancelled")
def change(appointment_id: int, body: AppointmentPatch, caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    a = db.scalar(select(m.Appointment).where(m.Appointment.appointment_id == appointment_id).with_for_update())
    if not a: raise Problem(404, "Appointment not found.", "not_found")
    b = get_ben(db, caller, a.beneficiary_id)
    if a.status != "Scheduled": raise Problem(409, f"This is already {a.status.lower()}.", "already_closed")
    if body.starts_at:
        at = future(body.starts_at)
        if at == a.starts_at: raise Problem(409, "The time is the same.", "no_change")
        a.starts_at = at
        tell(db, "appointment_changed", b, a)
    else:
        if body.status == "Done" and to_local(a.starts_at).date() > local_today(): raise Problem(409, "This is not due yet. Move it or cancel it.", "not_due")
        a.status = body.status
        if body.status == "Cancelled": tell(db, "appointment_cancelled", b, a)
        elif a.kind == "Clinic visit": tell(db, "visit_confirmed", b, a)          # a call needs no confirmation
    audit(db, caller, "Assignment", f"{a.kind} of {b.name}: {'new time' if body.starts_at else body.status.lower()}", "beneficiary", b.beneficiary_id); db.commit()
    return out(a)
