"""E-vouchers (one test, one named lab, used once) and lab results as seen in the MIS."""
import io
import secrets
from datetime import date, timedelta

import segno
from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import models as m
from ..db import get_db
from ..deps import Caller, check_facility, facility_ids_in_scope, mis_user, state_of_facility, state_of_lab
from ..errors import Problem
from ..security import local_today, utcnow
from ..services.common import audit, end_of_day, get_setting, next_id, paged, queue_message
from ..services.lab import clean_text
from .beneficiaries import MIN_ADDRESS, get_ben

router = APIRouter(tags=["Vouchers and results"])
ACTIVE = ("Issued", "Report pending")


class TestAtLab(BaseModel):
    test_id: str
    lab_id: str
    visit_mode: str = Field("Lab", pattern="^(Lab|Home)$", description="Lab: the person goes to the lab. Home: the lab visits the person")
    visit_on: date | None = Field(None, description="Preferred date of a home visit")


class IssueIn(BaseModel):
    items: list[TestAtLab] = Field(min_length=1, max_length=4)
    channel: str = Field("WhatsApp", pattern="^(WhatsApp|SMS)$")
    advised_by: str | None = Field(None, max_length=100)
    repeat_reason: str | None = Field(None, max_length=160)
    issuing_facility_id: str | None = None
    visit_address: str | None = Field(None, max_length=200, description="For home visits. If left out, the address on the profile is used")


class ChangeVisitIn(BaseModel):
    """The whole choice as it should be after the change."""
    visit_mode: str = Field(pattern="^(Lab|Home)$")
    lab_id: str | None = Field(None, description="Another lab, if it changes too")
    visit_address: str | None = Field(None, max_length=200)
    visit_on: date | None = None
    reason: str | None = Field(None, max_length=160)


class ChangeLabIn(BaseModel):
    lab_id: str
    reason: str | None = Field(None, max_length=160)


class CancelIn(BaseModel):
    reason: str = Field(min_length=3, max_length=160)


def voucher_out(db: Session, v: m.Voucher, with_token: bool = False) -> dict:
    b, lab = db.get(m.Beneficiary, v.beneficiary_id), db.get(m.Lab, v.lab_id)
    lt = db.get(m.LabTest, (v.lab_id, v.test_id))
    out = {"voucher_id": v.voucher_id, "beneficiary_id": v.beneficiary_id, "beneficiary_name": b.name, "facility_id": b.facility_id, "test_id": v.test_id,
           "lab": {"lab_id": lab.lab_id, "name": lab.name, "phone": lab.phone}, "status": v.status, "channel": v.channel, "issued_on": v.issued_on, "valid_till": v.valid_till,
           "used_at": v.used_at, "cancelled_reason": v.cancelled_reason,
           # an unused voucher whose lab has switched the test off needs another lab
           "lab_stopped_test": v.status == "Issued" and (not lt.doing_now or not lab.is_active or (v.visit_mode == "Home" and not lt.home_visit)),
           "visit_mode": v.visit_mode, "visit_address": v.visit_address, "visit_on": v.visit_on,
           "advised_by": v.advised_by, "repeat_reason": v.repeat_reason, "issuing_facility_id": v.issuing_facility_id}
    if with_token:
        out["qr_payload"] = "TBS:" + v.qr_token    # what the QR code holds: an opaque token, no personal data
    return out


def scoped_vouchers(db: Session, caller: Caller):
    q = select(m.Voucher).join(m.Beneficiary, m.Beneficiary.beneficiary_id == m.Voucher.beneficiary_id)
    scope = facility_ids_in_scope(db, caller)
    return q if scope is None else q.where(m.Beneficiary.facility_id.in_(scope))


def get_voucher(db: Session, caller: Caller, voucher_id: str, lock: bool = False) -> m.Voucher:
    """lock=True for a change: a lab phone acting on the same voucher at the same moment waits, then sees the new state."""
    v = db.scalar(select(m.Voucher).where(m.Voucher.voucher_id == voucher_id).with_for_update()) if lock else db.get(m.Voucher, voucher_id)
    if not v: raise Problem(404, "Voucher not found.", "not_found")
    get_ben(db, caller, v.beneficiary_id)   # scope check
    return v


def lab_can_take(db: Session, lab_id: str, test_id: str, facility_id: str, visit_mode: str = "Lab", area_facility_id: str | None = None, same_district_only: bool = False) -> m.Lab:
    """Checks the lab for a voucher. area_facility_id: the facility the voucher is issued at; when given, the lab must also be in its service area."""
    lab, lt = db.get(m.Lab, lab_id), db.get(m.LabTest, (lab_id, test_id))
    if not lab or not lab.is_active: raise Problem(404, "Lab not found.", "not_found")
    if not lt: raise Problem(409, f"{lab.name} is not registered for {test_id}.", "lab_not_registered")
    if not lt.doing_now: raise Problem(409, f"{lab.name} is not doing {test_id} at present. Choose another lab.", "lab_stopped_test")
    if visit_mode == "Home" and not lt.home_visit:
        raise Problem(409, f"{lab.name} does not do home visits for {test_id}. Choose another lab, or a visit to the lab.", "home_visit_not_offered")
    if state_of_lab(db, lab_id) != state_of_facility(db, facility_id): raise Problem(409, "Choose a lab in the beneficiary's state.", "lab_other_state")
    if area_facility_id:
        area = db.get(m.Facility, area_facility_id)
        if area and lab.district_id != area.district_id and (same_district_only or labs_in_district(db, area.district_id, test_id, visit_mode)):
            raise Problem(409, f"{lab.name} is outside {db.get(m.District, area.district_id).name}. Choose a lab in the same city/district.", "lab_other_district")
    return lab


def labs_in_district(db: Session, district_id: str, test_id: str, visit_mode: str = "Lab") -> list[str]:
    """The service area of a facility is its district: the active labs there doing this test now (and, for a home visit, doing it at home).
    Only when this is empty may a voucher go to another lab in the same state."""
    q = select(m.Lab.lab_id).join(m.LabTest, m.LabTest.lab_id == m.Lab.lab_id).where(m.Lab.district_id == district_id, m.Lab.is_active, m.LabTest.test_id == test_id, m.LabTest.doing_now)
    return list(db.scalars(q if visit_mode != "Home" else q.where(m.LabTest.home_visit)))


def visit_details(b: m.Beneficiary, mode: str, address: str | None, on: date | None, valid_till: date) -> dict:
    """What is saved on the voucher about the visit. A lab visit carries no address and no date."""
    if mode == "Lab":
        if on: raise Problem(422, "A visit date is only for a home visit.", "bad_visit_date")
        return {"visit_mode": "Lab", "visit_address": None, "visit_on": None}
    address = clean_text(address, 200) or clean_text(b.address, 200) or ""
    if len(address) < MIN_ADDRESS:
        raise Problem(422, "Enter the full address for the home visit (at least 10 characters).", "home_address_required")
    if on and not local_today() <= on <= valid_till:
        raise Problem(422, f"Choose a visit date from today to {valid_till:%d %b %Y}, when the voucher ends.", "bad_visit_date")
    return {"visit_mode": "Home", "visit_address": address, "visit_on": on}


def expire_overdue(db: Session) -> None:
    """Unused vouchers past their date become Expired (also run by the nightly job)."""
    for v in db.scalars(select(m.Voucher).where(m.Voucher.status == "Issued", m.Voucher.valid_till < local_today())):
        v.status = "Expired"


def _message_values(db, b, v, lab) -> dict:
    out = {"name": b.name, "facility": db.get(m.Facility, b.facility_id).name, "test": db.get(m.TestType, v.test_id).name, "lab": lab.name,
            "lab_area": db.get(m.District, lab.district_id).name, "lab_phone": lab.phone or "", "voucher_id": v.voucher_id, "expiry": v.valid_till.strftime("%d %b %Y"),
            "visit_date": f" (preferred date: {v.visit_on:%d %b %Y})" if v.visit_on else ""}      # the home address is never put in a message
    place = f"at your home by {out['lab']}" if v.visit_mode == "Home" else f"{out['lab']}, {out['lab_area']}"
    # One line for an approved template that has a single free value for the test, the lab and the voucher number
    return out | {"voucher_details": f"{out['test']}: {place}" + (f" (phone {out['lab_phone']})" if out["lab_phone"] else "") + f". Voucher {out['voucher_id']}"}


def _visit_text(values: dict, mode: str) -> str:
    if mode == "Home":
        return f"*{values['lab']}* (phone {values['lab_phone']}) will do this test at your home{values['visit_date']}. The lab will call you before coming."
    return f"Please go to *{values['lab']}* ({values['lab_area']}, phone {values['lab_phone']}) for this test."


def _template(name: str, v: m.Voucher) -> str:
    return name + ("_home" if v.visit_mode == "Home" else "")


@router.get("/vouchers", summary="Vouchers in scope with filters")
def list_vouchers(status: str | None = None, test: str | None = None, lab: str | None = None, facility: str | None = None, beneficiary: str | None = None,
                  visit_mode: str | None = Query(None, pattern="^(Lab|Home)$"), date_from: date | None = Query(None, alias="from"), date_to: date | None = Query(None, alias="to"),
                  page: int = Query(1, ge=1, le=100000), size: int = Query(25, ge=1, le=200), caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    expire_overdue(db); db.commit()
    v = m.Voucher
    q = scoped_vouchers(db, caller).order_by(v.issued_on.desc(), v.voucher_id.desc())
    if status: q = q.where(v.status == status)
    if test: q = q.where(v.test_id == test)
    if lab: q = q.where(v.lab_id == lab)
    if facility: q = q.where(m.Beneficiary.facility_id == facility)
    if beneficiary: q = q.where(v.beneficiary_id == beneficiary)
    if visit_mode: q = q.where(v.visit_mode == visit_mode)
    if date_from: q = q.where(v.issued_on >= date_from)
    if date_to: q = q.where(v.issued_on <= date_to)
    return paged(db, q, page, size, lambda r: voucher_out(db, r[0]))


@router.post("/beneficiaries/{beneficiary_id}/vouchers", status_code=201, summary="Issue vouchers: one per test, each for a named lab")
def issue(beneficiary_id: str, body: IssueIn, caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    """Each voucher is sent as its own message. A beneficiary can hold only one active voucher per test."""
    if not caller.can_manage_vouchers:
        raise Problem(403, "Only a District User or Program User can issue e-vouchers.", "forbidden")
    b = get_ben(db, caller, beneficiary_id)
    expire_overdue(db)
    tests = [i.test_id for i in body.items]
    if len(set(tests)) != len(tests): raise Problem(422, "Each test can be chosen once.", "duplicate_test")
    today = local_today()
    valid_till = today + timedelta(days=int(get_setting(db, "voucherValidityDays", "15")))
    if body.issuing_facility_id and body.issuing_facility_id != b.facility_id:
        if not db.get(m.Facility, body.issuing_facility_id): raise Problem(404, "Facility not found.", "not_found")
        check_facility(db, caller, body.issuing_facility_id)
    # Points 6, 7 (9 Dec): a voucher is always advised by an active doctor of the facility it is issued at.
    at = body.issuing_facility_id or b.facility_id
    advised = " ".join((body.advised_by or "").split())
    if not advised:
        raise Problem(422, "Select the doctor who advised the test in \"Advised by\".", "advised_by_required")
    doctor = db.scalar(select(m.Doctor).where(m.Doctor.facility_id == at, m.Doctor.is_active, func.lower(m.Doctor.name) == advised.lower()))
    if not doctor:
        raise Problem(409, f"{advised} is not an active doctor of {db.get(m.Facility, at).name}. Choose a doctor of this facility, or ask a Super Admin to add one in Master Tables.", "doctor_not_at_facility")
    channel = body.channel if b.whatsapp_no else "SMS"
    made = []
    for item in body.items:
        if not db.get(m.TestType, item.test_id): raise Problem(404, f"Test {item.test_id} not found.", "not_found")
        lab = lab_can_take(db, item.lab_id, item.test_id, b.facility_id, item.visit_mode, area_facility_id=body.issuing_facility_id or b.facility_id)
        visit = visit_details(b, item.visit_mode, body.visit_address, item.visit_on, valid_till)
        if db.scalar(select(m.Voucher.voucher_id).where(m.Voucher.beneficiary_id == b.beneficiary_id, m.Voucher.test_id == item.test_id, m.Voucher.status.in_(ACTIVE))):
            raise Problem(409, f"{b.name} already has an active {item.test_id} voucher.", "active_voucher_exists")
        v = m.Voucher(voucher_id=next_id(db, m.Voucher.voucher_id, f"VCH-{today:%y}-"), beneficiary_id=b.beneficiary_id, test_id=item.test_id, lab_id=item.lab_id, issued_by=caller.user.user_id,
                      qr_token=secrets.token_urlsafe(24), issued_on=today, valid_till=valid_till, channel=channel, advised_by=doctor.name,
                      repeat_reason=(body.repeat_reason or "").strip() or None, issuing_facility_id=body.issuing_facility_id if body.issuing_facility_id != b.facility_id else None, **visit)
        db.add(v); db.flush()
        queue_message(db, _template("voucher_issued", v), b, _message_values(db, b, v, lab), "voucher", v.voucher_id, channel, expires_at=end_of_day(v.valid_till))
        audit(db, caller, "Voucher", f"Issued {item.test_id} voucher to {b.name} for {lab.name}" + (" (home visit)" if v.visit_mode == "Home" else ""), "voucher", v.voucher_id)
        made.append(v)
    if b.status == "Enrolled": b.status = "Testing"
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise Problem(409, "Another user issued a voucher at the same moment. Please try again.", "try_again")
    return {"vouchers": [voucher_out(db, v, with_token=True) for v in made], "messages_queued": len(made)}


@router.get("/vouchers/{voucher_id}", summary="One voucher")
def one_voucher(voucher_id: str, caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    v = get_voucher(db, caller, voucher_id)
    changes = db.scalars(select(m.VoucherLabChange).where(m.VoucherLabChange.voucher_id == voucher_id).order_by(m.VoucherLabChange.changed_at)).all()
    return voucher_out(db, v, with_token=True) | {"lab_changes": [{"from_lab_id": c.from_lab_id, "to_lab_id": c.to_lab_id, "changed_at": c.changed_at, "reason": c.reason} for c in changes]}


@router.get("/vouchers/{voucher_id}/qr", summary="QR code of a voucher as an SVG image", response_class=Response)
def voucher_qr(voucher_id: str, caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    v = get_voucher(db, caller, voucher_id)
    buf = io.BytesIO()
    segno.make("TBS:" + v.qr_token, error="m").save(buf, kind="svg", scale=6, border=2, dark="#102D68")
    return Response(buf.getvalue(), media_type="image/svg+xml", headers={"Cache-Control": "private, no-store"})


@router.post("/vouchers/{voucher_id}/change-lab", summary="Move an unused voucher to another lab")
def change_lab(voucher_id: str, body: ChangeLabIn, caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    if not caller.can_manage_vouchers:
        raise Problem(403, "Only a District User or Program User can reassign e-vouchers.", "forbidden")
    v = get_voucher(db, caller, voucher_id, lock=True)
    if v.status != "Issued": raise Problem(409, "Only an unused voucher can be moved to another lab.", "voucher_not_unused")
    if body.lab_id == v.lab_id: raise Problem(409, "The voucher is already for this lab.", "same_lab")
    b = db.get(m.Beneficiary, v.beneficiary_id)
    lab = lab_can_take(db, body.lab_id, v.test_id, b.facility_id, v.visit_mode, area_facility_id=v.issuing_facility_id or b.facility_id, same_district_only=True)
    db.add(m.VoucherLabChange(voucher_id=voucher_id, from_lab_id=v.lab_id, to_lab_id=body.lab_id, changed_by=caller.user.user_id, reason=body.reason))
    v.lab_id = body.lab_id
    queue_message(db, _template("voucher_lab_changed", v), b, _message_values(db, b, v, lab), "voucher", voucher_id, v.channel, expires_at=end_of_day(v.valid_till))
    audit(db, caller, "Voucher", f"Moved {v.test_id} voucher of {b.name} to {lab.name}", "voucher", voucher_id); db.commit()
    return voucher_out(db, v)


@router.post("/vouchers/{voucher_id}/change-visit", summary="Switch an unused voucher between a lab visit and a home visit, or change the home visit")
def change_visit(voucher_id: str, body: ChangeVisitIn, caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    """The lab can be changed in the same step, because the present lab may not do home visits."""
    if not caller.can_manage_vouchers:
        raise Problem(403, "Only a District User or Program User can change e-vouchers.", "forbidden")
    v = get_voucher(db, caller, voucher_id, lock=True)
    if v.status != "Issued" or v.valid_till < local_today():
        raise Problem(409, "Only an unused voucher that is still valid can be changed.", "voucher_not_unused")
    b = db.get(m.Beneficiary, v.beneficiary_id)
    lab_id, old_lab = body.lab_id or v.lab_id, v.lab_id
    lab = lab_can_take(db, lab_id, v.test_id, b.facility_id, body.visit_mode, area_facility_id=(v.issuing_facility_id or b.facility_id) if lab_id != old_lab else None, same_district_only=(lab_id != old_lab))   # a voucher may keep the lab it already has
    visit = visit_details(b, body.visit_mode, body.visit_address or v.visit_address, body.visit_on, v.valid_till)
    visit_changed = any(getattr(v, k) != x for k, x in visit.items())
    if not visit_changed and lab_id == old_lab:
        raise Problem(409, "Nothing was changed.", "no_change")
    if lab_id != old_lab:       # the old lab's phones drop the voucher at their next sync
        db.add(m.VoucherLabChange(voucher_id=voucher_id, from_lab_id=old_lab, to_lab_id=lab_id, changed_by=caller.user.user_id, reason=body.reason))
        v.lab_id = lab_id
    for k, x in visit.items(): setattr(v, k, x)
    values = _message_values(db, b, v, lab)
    queue_message(db, "voucher_visit_changed" if visit_changed else _template("voucher_lab_changed", v), b, values | {"visit_text": _visit_text(values, v.visit_mode)}, "voucher", voucher_id, v.channel, expires_at=end_of_day(v.valid_till))
    audit(db, caller, "Voucher", f"Changed {v.test_id} voucher of {b.name} to a {'home' if v.visit_mode == 'Home' else 'lab'} visit, {lab.name}", "voucher", voucher_id); db.commit()
    return voucher_out(db, v)


@router.post("/vouchers/{voucher_id}/cancel", summary="Cancel an unused voucher")
def cancel(voucher_id: str, body: CancelIn, caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    if not caller.can_manage_vouchers:
        raise Problem(403, "Only a District User or Program User can cancel e-vouchers.", "forbidden")
    v = get_voucher(db, caller, voucher_id, lock=True)
    if v.status != "Issued": raise Problem(409, "Only an unused voucher can be cancelled.", "voucher_not_unused")
    v.status, v.cancelled_reason = "Cancelled", body.reason
    audit(db, caller, "Voucher", f"Cancelled voucher: {body.reason}", "voucher", voucher_id); db.commit()
    return voucher_out(db, v)


@router.post("/vouchers/{voucher_id}/resend", summary="Send the voucher message again")
def resend(voucher_id: str, caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    v = get_voucher(db, caller, voucher_id, lock=True)
    if v.status != "Issued": raise Problem(409, "Only an unused voucher can be sent again.", "voucher_not_unused")
    b = db.get(m.Beneficiary, v.beneficiary_id)
    queue_message(db, _template("voucher_issued", v), b, _message_values(db, b, v, db.get(m.Lab, v.lab_id)), "voucher", voucher_id, v.channel, expires_at=end_of_day(v.valid_till))
    audit(db, caller, "Voucher", f"Sent {v.test_id} voucher again to {b.name}", "voucher", voucher_id); db.commit()
    return {"voucher_id": voucher_id, "messages_queued": 1}


# ---------------------------------------------------------------- lab results (read side; labs write through /lab)
def result_out(db: Session, r: m.LabResult, full: bool = False, include_discarded: bool = False) -> dict:
    v = db.get(m.Voucher, r.voucher_id)
    b, lab = db.get(m.Beneficiary, v.beneficiary_id), db.get(m.Lab, r.lab_id)
    opt = db.get(m.TestResultOption, r.option_id) if r.option_id else None
    out = {"result_id": r.result_id, "voucher_id": r.voucher_id, "beneficiary_id": b.beneficiary_id, "beneficiary_name": b.name, "facility_id": b.facility_id, "test_id": v.test_id,
           "lab": {"lab_id": lab.lab_id, "name": lab.name}, "test_done_on": r.test_done_on, "reported_on": r.reported_on, "result": opt.label if opt else None,
           "is_positive": opt.is_positive if opt else None, "status": r.status}
    if full or include_discarded:
        label = lambda i: db.get(m.TestResultOption, i).label  # noqa: E731
        corrs = db.scalars(select(m.ResultCorrection).where(m.ResultCorrection.result_id == r.result_id).order_by(m.ResultCorrection.corrected_at)).all()
        if full:
            from ..services.lab import split_attachments
            atts = db.scalars(select(m.ResultAttachment).where(m.ResultAttachment.result_id == r.result_id).order_by(m.ResultAttachment.attachment_id)).all()
            final_atts, _ = split_attachments(atts, corrs)
            out |= {"reading_mm": r.reading_mm, "remarks": r.remarks,
                    "attachments": [{"attachment_id": a.attachment_id, "kind": a.kind, "mime_type": a.mime_type, "size_bytes": a.size_bytes} for a in final_atts],
                    "corrections": [{"from": label(c.old_option_id), "to": label(c.new_option_id), "reason": c.reason, "kept_previous": c.kept_previous, "corrected_at": c.corrected_at} for c in corrs]}
        if include_discarded:
            out["discarded_reports"] = [{"result": label(c.old_option_id if c.kept_previous else c.old_option_id) if not c.kept_previous else label(c.new_option_id),
                                         "reading_mm": c.new_reading_mm if c.kept_previous else c.old_reading_mm,
                                         "reason": c.reason, "corrected_at": c.corrected_at,
                                         "choice": "Previous kept as final" if c.kept_previous else "New kept as final"} for c in corrs]
    return out


def scoped_results(db: Session, caller: Caller):
    q = select(m.LabResult).join(m.Voucher, m.Voucher.voucher_id == m.LabResult.voucher_id).join(m.Beneficiary, m.Beneficiary.beneficiary_id == m.Voucher.beneficiary_id)
    scope = facility_ids_in_scope(db, caller)
    return q if scope is None else q.where(m.Beneficiary.facility_id.in_(scope))


@router.get("/results", summary="Lab results in scope: Pending, Complete or Edited, latest first")
def list_results(status: str | None = Query(None, pattern="^(Pending|Complete|Edited)$"), test: str | None = None, lab: str | None = None, facility: str | None = None,
                 outcome: str | None = Query(None, pattern="^(positive|negative)$"), page: int = Query(1, ge=1, le=100000), size: int = Query(25, ge=1, le=200),
                 caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    r = m.LabResult
    q = scoped_results(db, caller).order_by(r.updated_at.desc(), r.result_id.desc())
    if status: q = q.where(r.status == status)
    if test: q = q.where(m.Voucher.test_id == test)
    if lab: q = q.where(r.lab_id == lab)
    if facility: q = q.where(m.Beneficiary.facility_id == facility)
    if outcome: q = q.join(m.TestResultOption, m.TestResultOption.option_id == r.option_id).where(m.TestResultOption.is_positive == (outcome == "positive"))
    return paged(db, q, page, size, lambda row: result_out(db, row[0], include_discarded=caller.is_super))


def get_result(db: Session, caller: Caller, result_id: int) -> m.LabResult:
    r = db.get(m.LabResult, result_id)
    if not r: raise Problem(404, "Result not found.", "not_found")
    get_voucher(db, caller, r.voucher_id)
    return r


@router.get("/results/{result_id}", summary="One result with attachments and corrections")
def one_result(result_id: int, caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    return result_out(db, get_result(db, caller, result_id), full=True, include_discarded=caller.is_super)


@router.post("/results/{result_id}/remind-lab", summary="Remind the lab of a pending report")
def remind_lab(result_id: int, caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    r = get_result(db, caller, result_id)
    if r.status != "Pending": raise Problem(409, "This report has already been submitted.", "not_pending")
    lab = db.get(m.Lab, r.lab_id)
    audit(db, caller, "Alert sent", f"Reminded {lab.name} about the pending report", "voucher", r.voucher_id); db.commit()
    return {"result_id": result_id, "reminded": lab.name}
