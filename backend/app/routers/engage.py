"""Phone calls, tasks, message templates and the message log."""
import json
from datetime import date, datetime, time, timedelta

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from .. import models as m
from ..db import get_db
from ..deps import Caller, facility_ids_in_scope, mis_user, super_admin
from ..errors import Problem
from ..security import local_today, to_utc, utcnow
from ..services.common import audit, next_id, paged
from ..services.sender import REASONS
from .beneficiaries import get_ben

router = APIRouter(tags=["Calls, tasks and messages"])


def in_scope(q, db: Session, caller: Caller):
    scope = facility_ids_in_scope(db, caller)
    return q if scope is None else q.where(m.Beneficiary.facility_id.in_(scope))


CALL_REASONS = ("Follow-up", "Dose reminder", "Missed doses", "Voucher reminder", "Result explanation", "Pre-TPT counselling", "Adverse effect", "Other")


# ---------------------------------------------------------------- calls
class CallIn(BaseModel):
    beneficiary_id: str
    reason: str = Field(pattern="^(" + "|".join(CALL_REASONS) + ")$")
    outcome: str = Field(pattern="^(Connected|No answer|Busy|Call back requested)$")
    started_at: datetime | None = None
    duration_secs: int = Field(0, ge=0, le=14400)
    notes: str | None = Field(None, max_length=2000)
    follow_up_on: date | None = None


class DialIn(BaseModel):
    beneficiary_id: str
    reason: str = Field(pattern="^(" + "|".join(CALL_REASONS) + ")$")


def call_out(db: Session, c: m.CallLog) -> dict:
    b = db.get(m.Beneficiary, c.beneficiary_id)
    return {"call_id": c.call_id, "beneficiary_id": b.beneficiary_id, "beneficiary_name": b.name, "by": c.caller_name, "reason": c.reason, "started_at": c.started_at, "duration_secs": c.duration_secs,
            "outcome": c.outcome, "is_recorded": c.is_recorded, "notes": c.notes, "follow_up_on": c.follow_up_on}


@router.get("/calls", summary="Call log in scope")
def calls(beneficiary: str | None = None, outcome: str | None = None, page: int = Query(1, ge=1, le=100000), size: int = Query(25, ge=1, le=200), caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    q = in_scope(select(m.CallLog).join(m.Beneficiary, m.Beneficiary.beneficiary_id == m.CallLog.beneficiary_id), db, caller).order_by(m.CallLog.started_at.desc())
    if beneficiary: q = q.where(m.CallLog.beneficiary_id == beneficiary)
    if outcome: q = q.where(m.CallLog.outcome == outcome)
    return paged(db, q, page, size, lambda r: call_out(db, r[0]))


@router.post("/calls", status_code=201, summary="Record a phone call; a follow-up date creates a task")
def add_call(body: CallIn, caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    b = get_ben(db, caller, body.beneficiary_id)
    if body.outcome != "Connected" and body.duration_secs: raise Problem(422, "A call that did not connect has no duration.", "invalid_input")
    started = to_utc(body.started_at) if body.started_at else utcnow()
    if started > utcnow() or started < utcnow() - timedelta(days=30): raise Problem(422, "The call time must be within the last 30 days.", "invalid_input")
    if body.follow_up_on and (body.follow_up_on < local_today() or body.follow_up_on > local_today() + timedelta(days=366)): raise Problem(422, "The follow-up date must be from today to a year ahead.", "invalid_input")
    c = m.CallLog(call_id=next_id(db, m.CallLog.call_id, "CL-"), beneficiary_id=b.beneficiary_id, called_by=caller.user.user_id, caller_name=caller.user.name, reason=body.reason, started_at=started,
                  duration_secs=body.duration_secs, outcome=body.outcome, notes=body.notes, follow_up_on=body.follow_up_on)
    db.add(c); db.flush()
    if body.follow_up_on:
        db.add(m.Task(assigned_to=caller.user.user_id, facility_id=b.facility_id, beneficiary_id=b.beneficiary_id, kind="Follow-up call", title=f"Call {b.name} again ({body.reason})", due_on=body.follow_up_on, ref_type="call", ref_id=c.call_id))
    audit(db, caller, "Call", f"Call to {b.name}: {body.outcome}", "call", c.call_id); db.commit()
    return call_out(db, c)


@router.post("/calls/dial", status_code=202, summary="Start a call through the calling service")
def dial(body: DialIn, caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    """The calling service is not connected yet (its API is to be provided). The request is checked and logged; no call is placed."""
    b = get_ben(db, caller, body.beneficiary_id)
    audit(db, caller, "Call", f"Call to {b.name} requested ({body.reason}); calling service not connected", "beneficiary", b.beneficiary_id); db.commit()
    return {"status": "not_connected", "detail": "The calling service is not connected yet. Call from your phone and record the call here.", "beneficiary_id": b.beneficiary_id}


# ---------------------------------------------------------------- tasks
class TaskIn(BaseModel):
    beneficiary_id: str | None = None
    title: str = Field(min_length=3, max_length=200)
    due_on: date
    kind: str = Field("Manual", max_length=40)


class TaskPatch(BaseModel):
    status: str = Field(pattern="^(Open|Done)$")


def task_out(db: Session, t: m.Task) -> dict:
    b = db.get(m.Beneficiary, t.beneficiary_id) if t.beneficiary_id else None
    return {"task_id": t.task_id, "kind": t.kind, "title": t.title, "due_on": t.due_on, "status": t.status, "beneficiary_id": t.beneficiary_id, "beneficiary_name": b.name if b else None,
            "facility_id": t.facility_id, "assigned_to": t.assigned_to, "ref_type": t.ref_type, "ref_id": t.ref_id, "overdue": t.status == "Open" and t.due_on < local_today()}


def tasks_for(db: Session, caller: Caller, mine: bool):
    q = select(m.Task)
    if mine:
        own = [m.Task.assigned_to == caller.user.user_id]
        if caller.user.facility_id: own.append((m.Task.assigned_to.is_(None)) & (m.Task.facility_id == caller.user.facility_id))
        return q.where(or_(*own))
    scope = facility_ids_in_scope(db, caller)
    return q if scope is None else q.where(or_(m.Task.facility_id.in_(scope), m.Task.assigned_to == caller.user.user_id))


@router.get("/tasks", summary="My tasks (or every task in scope with mine=false), with a calendar range")
def tasks(mine: bool = True, status: str | None = Query(None, pattern="^(Open|Done)$"), date_from: date | None = Query(None, alias="from"), date_to: date | None = Query(None, alias="to"),
          page: int = Query(1, ge=1, le=100000), size: int = Query(50, ge=1, le=200), caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    q = tasks_for(db, caller, mine).order_by(m.Task.due_on, m.Task.task_id)
    if status: q = q.where(m.Task.status == status)
    if date_from: q = q.where(m.Task.due_on >= date_from)
    if date_to: q = q.where(m.Task.due_on <= date_to)
    return paged(db, q, page, size, lambda r: task_out(db, r[0]))


@router.post("/tasks", status_code=201, summary="Add a task for yourself")
def add_task(body: TaskIn, caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    b = get_ben(db, caller, body.beneficiary_id) if (body.beneficiary_id or "").strip() else None
    t = m.Task(assigned_to=caller.user.user_id, facility_id=b.facility_id if b else caller.user.facility_id, beneficiary_id=b.beneficiary_id if b else None, kind=body.kind, title=body.title, due_on=body.due_on)
    db.add(t); db.commit()
    return task_out(db, t)


@router.patch("/tasks/{task_id}", summary="Mark a task done or reopen it")
def change_task(task_id: int, body: TaskPatch, caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    t = db.scalar(tasks_for(db, caller, False).where(m.Task.task_id == task_id))
    if not t: raise Problem(404, "Task not found.", "not_found")
    t.status = body.status
    audit(db, caller, "Assignment", f"Task marked {body.status.lower()}: {t.title[:120]}", "task", str(task_id)); db.commit()
    return task_out(db, t)


# ---------------------------------------------------------------- templates and message log
class TemplateIn(BaseModel):
    template_id: str = Field(pattern=r"^[a-z0-9_]{3,40}$")
    name: str = Field(min_length=3, max_length=120)
    category: str
    languages: str | None = Field(None, max_length=60)
    body: str = Field(min_length=3, max_length=2000)
    buttons: list[str] | None = Field(None, max_length=3, description="Up to three reply buttons")


class TemplatePatch(BaseModel):
    name: str | None = Field(None, min_length=3, max_length=120)
    approval_status: str | None = None
    languages: str | None = Field(None, max_length=60)
    body: str | None = Field(None, min_length=3, max_length=2000)
    buttons: list[str] | None = Field(None, max_length=3)


def tpl_out(t: m.MessageTemplate) -> dict:
    return {"template_id": t.template_id, "name": t.name, "category": t.category, "approval_status": t.approval_status, "languages": t.languages, "body": t.body, "buttons": t.buttons}


@router.get("/templates", summary="Message templates")
def templates(_: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    return [tpl_out(t) for t in db.scalars(select(m.MessageTemplate).order_by(m.MessageTemplate.template_id))]


@router.post("/templates", status_code=201, summary="Add a message template")
def add_template(body: TemplateIn, caller: Caller = Depends(super_admin), db: Session = Depends(get_db)):
    if body.category not in m.TEMPLATE_CATEGORIES: raise Problem(422, "Unknown category.", "invalid_input")
    if db.get(m.MessageTemplate, body.template_id): raise Problem(409, "A template with this ID already exists.", "template_exists")
    t = m.MessageTemplate(**body.model_dump(exclude={"buttons"}), buttons=json.dumps(body.buttons, ensure_ascii=False)[:200] if body.buttons else None)
    db.add(t); audit(db, caller, "Settings", f"Added message template {t.template_id}"); db.commit()
    return tpl_out(t)


@router.patch("/templates/{template_id}", summary="Change a message template")
def change_template(template_id: str, body: TemplatePatch, caller: Caller = Depends(super_admin), db: Session = Depends(get_db)):
    t = db.get(m.MessageTemplate, template_id)
    if not t: raise Problem(404, "Template not found.", "not_found")
    data = body.model_dump(exclude_unset=True, exclude_none=True)
    if "approval_status" in data and data["approval_status"] not in m.TEMPLATE_STATUS: raise Problem(422, "Unknown status.", "invalid_input")
    if "body" in data and data["body"] != t.body and t.approval_status == "Approved":
        data.setdefault("approval_status", "Pending approval")      # changed wording must be approved by WhatsApp again
    if "buttons" in data: data["buttons"] = json.dumps(data["buttons"], ensure_ascii=False)[:200] if data["buttons"] else None
    for k, v in data.items(): setattr(t, k, v)
    audit(db, caller, "Settings", f"Changed message template {template_id}"); db.commit()
    return tpl_out(t)


@router.get("/messages", summary="Messages queued or sent, in scope")
def messages(beneficiary: str | None = None, template: str | None = None, status: str | None = None, date_from: date | None = Query(None, alias="from"), date_to: date | None = Query(None, alias="to"),
             page: int = Query(1, ge=1, le=100000), size: int = Query(25, ge=1, le=200), caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    q = in_scope(select(m.MessageLog).join(m.Beneficiary, m.Beneficiary.beneficiary_id == m.MessageLog.beneficiary_id), db, caller).order_by(m.MessageLog.message_id.desc())
    if beneficiary: q = q.where(m.MessageLog.beneficiary_id == beneficiary)
    if template: q = q.where(m.MessageLog.template_id == template)
    if status: q = q.where(m.MessageLog.delivery_status == status)
    if date_from: q = q.where(m.MessageLog.sent_at >= datetime.combine(date_from, time.min))
    if date_to: q = q.where(m.MessageLog.sent_at <= datetime.combine(date_to, time.max))
    return paged(db, q, page, size, lambda r: {"message_id": r[0].message_id, "template_id": r[0].template_id, "beneficiary_id": r[0].beneficiary_id, "recipient_mobile": "•••••• " + r[0].recipient_mobile[-4:],
                                               "channel": r[0].channel, "body": r[0].body, "ref_type": r[0].ref_type, "ref_id": r[0].ref_id, "sent_at": r[0].sent_at, "delivery_status": r[0].delivery_status, "recipient": r[0].recipient,
                                               "reason": REASONS.get(r[0].error_code or "", "WhatsApp could not deliver it" if r[0].delivery_status == "Failed" else None)})
