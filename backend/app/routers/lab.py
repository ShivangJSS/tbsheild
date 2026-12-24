"""TB Shield lab app: phone registration, voucher actions, offline sync. Lab Users only, limited to their own lab."""
import hashlib
import logging
import re
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field, ValidationError, field_validator, model_validator
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import models as m
from ..db import get_db
from ..deps import LAB, Caller, lab_user, mis_user, signed_in, super_admin
from ..device_auth import current_app, lab_actor, lab_device, parse_public_key
from ..errors import Problem
from ..security import local_today, utcnow
from ..services import lab as rules
from ..services.common import audit
from ..services.files import MAX_UPLOAD, UPLOADS, file_type
from ..services.lab import Refused

log = logging.getLogger("tbshield.lab")
router = APIRouter(tags=["Lab app"])
UUID = r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
MAX_FILES_PER_RESULT = 10
REGISTER_WINDOW_MINUTES = 10


def refused(e: Refused) -> Problem:
    return Problem(e.status, e.detail, e.code)


# ---------------------------------------------------------------- phones
class DeviceIn(BaseModel):
    device_id: str = Field(pattern=UUID)
    public_key: str = Field(max_length=200, description="ECDSA P-256 public key (X.509 SubjectPublicKeyInfo, base64), or for older apps Ed25519 (32 bytes, base64)")
    platform: str | None = Field(None, max_length=20)
    model: str | None = Field(None, max_length=80)
    app_version: str | None = Field(None, max_length=20)


@router.post("/devices/register", status_code=201, summary="Register this phone after sign-in (lab app)")
def register_device(body: DeviceIn, request: Request, caller: Caller = Depends(lab_user), db: Session = Depends(get_db)):
    """Ties the signed-in session to this phone's key. From then on every /lab request must be signed by the phone."""
    current_app(request)
    parse_public_key(body.public_key)
    # A token alone must not be enough to enrol a key (a stolen token could otherwise add its own "phone").
    # So: one registration per session, only in the first minutes after signing in with the password, and an existing key is never replaced.
    session = db.get(m.AuthSession, caller.session_id)
    d = db.get(m.Device, body.device_id)
    same_phone = d is not None and d.user_id == caller.user.user_id and not d.revoked_at and d.public_key == body.public_key
    if session.device_id:
        if session.device_id == body.device_id and same_phone:
            return {"device_id": d.device_id, "registered": True}
        raise Problem(409, "This session is already tied to a phone. Sign in again with your password to register another phone.", "device_refused")
    if utcnow() - session.issued_at > timedelta(minutes=REGISTER_WINDOW_MINUTES):
        raise Problem(409, "Sign in again with your password to register this phone.", "device_refused")
    if d and not same_phone:
        raise Problem(409, "This phone cannot be registered. Ask an administrator.", "device_refused")
    if d:
        d.platform, d.model, d.app_version, d.lab_id = body.platform, body.model, body.app_version, caller.user.lab_id
    else:
        d = m.Device(**body.model_dump(), user_id=caller.user.user_id, lab_id=caller.user.lab_id)
        db.add(d); db.flush()
        audit(db, caller, "User management", f"Registered phone {body.model or body.platform or ''}".strip(), "device", body.device_id)
    db.execute(update(m.AuthSession).where(m.AuthSession.session_id == caller.session_id).values(device_id=body.device_id))
    db.commit()
    return {"device_id": d.device_id, "registered": True}


@router.get("/devices", summary="Registered phones")
def devices(_: Caller = Depends(super_admin), db: Session = Depends(get_db)):
    rows = db.execute(select(m.Device, m.AppUser.name, m.Lab.name).join(m.AppUser, m.AppUser.user_id == m.Device.user_id).join(m.Lab, m.Lab.lab_id == m.Device.lab_id).order_by(m.Device.created_at.desc())).all()
    return [{"device_id": d.device_id, "user": user, "lab": lab, "platform": d.platform, "model": d.model, "app_version": d.app_version, "registered_at": d.created_at,
             "last_seen_at": d.last_seen_at, "revoked": d.revoked_at is not None} for d, user, lab in rows]


@router.delete("/devices/{device_id}", status_code=204, summary="Block a phone and end its sessions")
def revoke_device(device_id: str, caller: Caller = Depends(super_admin), db: Session = Depends(get_db)):
    d = db.get(m.Device, device_id)
    if not d: raise Problem(404, "Phone not found.", "not_found")
    d.revoked_at = utcnow()
    db.execute(update(m.AuthSession).where(m.AuthSession.device_id == device_id, m.AuthSession.revoked_at.is_(None)).values(revoked_at=utcnow()))
    audit(db, caller, "User management", "Blocked a registered phone", "device", device_id); db.commit()


# ---------------------------------------------------------------- live actions
class VerifyIn(BaseModel):
    code: str = Field(min_length=1, max_length=80, description="What the QR code holds (TBS:...) or the typed voucher number")


class TestDoneIn(BaseModel):
    client_uuid: str | None = Field(None, pattern=UUID)
    test_done_on: date | None = None


class ResultIn(BaseModel):
    option_id: int
    reported_on: date | None = None
    reading_mm: Decimal | None = Field(None, ge=0, le=99, decimal_places=1)
    remarks: str | None = Field(None, max_length=300)
    client_uuid: str | None = Field(None, pattern=UUID)
    test_done_on: date | None = None


class CorrectIn(BaseModel):
    option_id: int
    reason: str = Field(min_length=1, max_length=200)
    reading_mm: Decimal | None = Field(None, ge=0, le=99, decimal_places=1)
    remarks: str | None = Field(None, max_length=300)
    client_uuid: str | None = Field(None, pattern=UUID)
    keep_previous: bool = False


class RemarkIn(BaseModel):
    reason: str = Field(min_length=1, max_length=60, description="One of: " + ", ".join(rules.REMARK_REASONS))
    note: str | None = Field(None, max_length=300)
    client_uuid: str | None = Field(None, pattern=UUID)


class SetTestIn(BaseModel):
    """Only what is sent is changed: the test on or off, or home visits for it on or off."""
    doing_now: bool | None = None
    home_visit: bool | None = None

    @model_validator(mode="after")
    def something_to_change(self):
        if self.doing_now is None and self.home_visit is None:
            raise ValueError("Send doing_now or home_visit.")
        return self


@router.post("/lab/vouchers/verify", summary="Check a scanned or typed voucher")
def verify(body: VerifyIn, caller: Caller = Depends(lab_actor), db: Session = Depends(get_db)):
    v = rules.find_voucher(db, body.code)
    try:
        rules.check_usable(db, v, caller.user.lab_id)
    except Refused as e:
        # an already used voucher of this lab is returned with its details, so the app can open it
        if e.code == "already_used":
            raise Problem(e.status, e.detail, e.code, errors=[{"voucher_id": v.voucher_id}])
        raise refused(e)
    return rules.voucher_payload(db, v)


@router.post("/lab/vouchers/{voucher_id}/test-done", summary="Mark the test done; the report can follow later")
def test_done(voucher_id: str, body: TestDoneIn, caller: Caller = Depends(lab_actor), db: Session = Depends(get_db)):
    try:
        rules.test_done(db, caller, voucher_id, body.client_uuid, body.test_done_on)
    except Refused as e:
        raise refused(e)
    db.commit()
    return rules.voucher_payload(db, db.get(m.Voucher, voucher_id))


@router.post("/lab/vouchers/{voucher_id}/remark", status_code=201, summary="Note that the beneficiary did not come (report pending or home visit due); the status does not change")
def remark(voucher_id: str, body: RemarkIn, caller: Caller = Depends(lab_actor), db: Session = Depends(get_db)):
    try:
        rules.add_remark(db, caller, voucher_id, body.reason, body.note, body.client_uuid)
    except Refused as e:
        raise refused(e)
    db.commit()
    return rules.voucher_payload(db, db.get(m.Voucher, voucher_id))


@router.post("/lab/vouchers/{voucher_id}/result", summary="Submit the report (also marks the test done if it was not)")
def submit_result(voucher_id: str, body: ResultIn, caller: Caller = Depends(lab_actor), db: Session = Depends(get_db)):
    try:
        rules.submit_result(db, caller, voucher_id, body.option_id, reported_on=body.reported_on, reading_mm=body.reading_mm, remarks=body.remarks, client_uuid=body.client_uuid, done_on=body.test_done_on)
    except Refused as e:
        raise refused(e)
    db.commit()
    return rules.voucher_payload(db, db.get(m.Voucher, voucher_id))


@router.post("/lab/results/{result_id}/correct", summary="Correct a submitted result; a reason is required")
def correct(result_id: int, body: CorrectIn, caller: Caller = Depends(lab_device), db: Session = Depends(get_db)):
    try:
        r = rules.correct_result(db, caller, db.get(m.LabResult, result_id), body.option_id, body.reason, reading_mm=body.reading_mm, remarks=body.remarks, client_uuid=body.client_uuid, keep_previous=body.keep_previous)
    except Refused as e:
        raise refused(e)
    db.commit()
    return rules.voucher_payload(db, db.get(m.Voucher, r.voucher_id))


@router.put("/lab/tests/{test_id}", summary="Switch a test on or off at this lab")
def set_test(test_id: str, body: SetTestIn, caller: Caller = Depends(lab_actor), db: Session = Depends(get_db)):
    try:
        lt = rules.set_test(db, caller, test_id, body.doing_now, body.home_visit)
    except Refused as e:
        raise refused(e)
    q = select(m.Voucher.voucher_id).where(m.Voucher.lab_id == lt.lab_id, m.Voucher.test_id == test_id, m.Voucher.status == "Issued", m.Voucher.valid_till >= local_today())
    if body.doing_now is None: q = q.where(m.Voucher.visit_mode == "Home")      # only home visits were switched: count the home-visit vouchers
    unused = len(db.scalars(q).all())
    db.commit()
    return {"test_id": test_id, "doing_now": lt.doing_now, "home_visit": lt.home_visit, "unused_vouchers_at_this_lab": unused}


def _list(db: Session, lab_id: str, pending: bool):
    r = m.LabResult
    q = select(m.Voucher).join(r, r.voucher_id == m.Voucher.voucher_id).where(r.lab_id == lab_id)
    q = q.where(r.status == "Pending").order_by(r.test_done_on) if pending else q.order_by(r.updated_at.desc(), r.result_id.desc()).limit(300)
    return [rules.voucher_payload(db, v) for v in db.scalars(q)]


@router.get("/lab/pending", summary="Tests done whose report is still to be submitted, oldest first")
def pending(caller: Caller = Depends(lab_actor), db: Session = Depends(get_db)):
    return _list(db, caller.user.lab_id, True)


@router.get("/lab/history", summary="Everyone served at this lab (Pending, Complete, Edited), latest action first")
def history(caller: Caller = Depends(lab_actor), db: Session = Depends(get_db)):
    return _list(db, caller.user.lab_id, False)


# ---------------------------------------------------------------- attachments
@router.post("/lab/results/{result_id}/attachments", status_code=201, summary="Upload an X-ray image or report PDF (multipart: kind, file, client_uuid)")
async def add_attachment(result_id: int, request: Request, caller: Caller = Depends(lab_actor), db: Session = Depends(get_db)):
    # The form is read here, after the phone's signature over the whole body has been checked.
    form = await request.form()
    kind, client_uuid, file = form.get("kind"), form.get("client_uuid") or None, form.get("file")
    if kind not in m.ATTACHMENT_KINDS or not hasattr(file, "read") or (client_uuid and not re.match(UUID, str(client_uuid))):
        raise Problem(422, "Send kind (X-ray image or Report PDF) and file.", "invalid_input")
    r = db.get(m.LabResult, result_id)
    if not r or r.lab_id != caller.user.lab_id:
        raise Problem(404, "Result not found.", "not_found")
    if client_uuid and (old := db.scalar(select(m.ResultAttachment).where(m.ResultAttachment.client_uuid == client_uuid))):
        if old.result_id != result_id:
            raise Problem(409, "This upload id was already used for another result.", "upload_id_used")
        return JSONResponse({"attachment_id": old.attachment_id, "duplicate": True})        # the same upload sent twice is stored once
    test = db.get(m.TestType, db.get(m.Voucher, r.voucher_id).test_id)
    if kind == "X-ray image" and test.test_kind != "Imaging":
        raise Problem(422, f"An X-ray image cannot be attached to a {test.short_name} result. Attach the report as a PDF.", "bad_file_type")
    if len(db.scalars(select(m.ResultAttachment.attachment_id).where(m.ResultAttachment.result_id == result_id)).all()) >= MAX_FILES_PER_RESULT:
        raise Problem(409, f"This result already has {MAX_FILES_PER_RESULT} files.", "too_many_files")
    data = await file.read(MAX_UPLOAD + 1)
    if len(data) > MAX_UPLOAD: raise Problem(413, "The file is larger than 10 MB.", "file_too_large")
    found = file_type(data)
    if not found or (kind == "Report PDF") != (found[1] == "pdf"):
        raise Problem(422, "Attach a JPG or PNG image for an X-ray, or a PDF for a report. The file may be damaged.", "bad_file_type")
    folder = UPLOADS / str(result_id)
    folder.mkdir(parents=True, exist_ok=True)
    name = f"{uuid.uuid4().hex}.{found[1]}"                                     # the stored name never comes from the phone
    (folder / name).write_bytes(data)
    a = m.ResultAttachment(client_uuid=client_uuid, result_id=result_id, kind=kind, file_path=f"{result_id}/{name}", mime_type=found[0], size_bytes=len(data))
    db.add(a); audit(db, caller, "Lab result", f"Uploaded {kind} ({len(data) // 1024} KB)", "voucher", r.voucher_id); db.commit()
    return {"attachment_id": a.attachment_id, "kind": kind, "mime_type": found[0], "size_bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


@router.get("/attachments/{attachment_id}", summary="Download an attachment (web MIS or Lab Portal, in scope)", response_class=FileResponse)
def get_attachment(attachment_id: int, caller: Caller = Depends(signed_in), db: Session = Depends(get_db)):
    from .vouchers import get_result
    a = db.get(m.ResultAttachment, attachment_id)
    if not a: raise Problem(404, "Attachment not found.", "not_found")
    if caller.role == LAB:
        r = db.get(m.LabResult, a.result_id)
        if not r or r.lab_id != caller.user.lab_id:
            raise Problem(404, "Result not found.", "not_found")
    else:
        r = get_result(db, mis_user(caller), a.result_id)                       # scope check
    if not caller.is_super:
        atts = db.scalars(select(m.ResultAttachment).where(m.ResultAttachment.result_id == r.result_id).order_by(m.ResultAttachment.attachment_id)).all()
        corrs = db.scalars(select(m.ResultCorrection).where(m.ResultCorrection.result_id == r.result_id).order_by(m.ResultCorrection.corrected_at, m.ResultCorrection.correction_id)).all()
        _, discarded = rules.split_attachments(atts, corrs)
        if any(d.attachment_id == a.attachment_id for d in discarded):
            raise Problem(403, "Only Super Admin can view discarded attachments.", "forbidden")
    audit(db, caller, "Export", f"Opened {a.kind}", "voucher", r.voucher_id); db.commit()
    return FileResponse(UPLOADS / a.file_path, media_type=a.mime_type, headers={"Content-Disposition": "inline", "Cache-Control": "private, no-store"})


# ---------------------------------------------------------------- offline sync
class SyncAction(BaseModel):
    client_uuid: str = Field(pattern=UUID)
    action: str = Field(pattern="^(test_done|submit_result|correct_result|set_test|remark)$")
    ref_id: str = Field(max_length=40, description="voucher_id, or test_id for set_test")
    payload: dict = {}
    client_time: datetime | None = None


class SyncIn(BaseModel):
    actions: list[SyncAction] = Field(max_length=200)


# What each uploaded action may carry. The same types and limits as the live endpoints: nothing is guessed or silently cut.
class _Strict(BaseModel):
    model_config = {"extra": "ignore", "strict": True}


class TestDonePayload(_Strict):
    test_done_on: date | None = Field(None, strict=False)


class SubmitPayload(_Strict):
    option_id: int
    reported_on: date | None = Field(None, strict=False)
    test_done_on: date | None = Field(None, strict=False)
    reading_mm: Decimal | None = Field(None, ge=0, le=99, decimal_places=1, strict=False)
    remarks: str | None = Field(None, max_length=300)
    # The phone's own id for the result, used only when the result is created by this upload. For a test marked done
    # elsewhere the phone has no such id and sends a placeholder ("srv-26"); that was refused as unreadable until
    # 25 Nov 2026 (VCH-26-0135/0136 on a real phone). A value that is not an id is now ignored.
    result_uuid: str | None = None

    @field_validator("result_uuid", mode="before")
    @classmethod
    def _only_an_id(cls, v):
        return v if isinstance(v, str) and re.fullmatch(UUID, v) else None


class CorrectPayload(_Strict):
    option_id: int
    reason: str = Field(min_length=1, max_length=200)
    reading_mm: Decimal | None = Field(None, ge=0, le=99, decimal_places=1, strict=False)
    remarks: str | None = Field(None, max_length=300)
    keep_previous: bool = False


class RemarkPayload(_Strict):
    reason: str = Field(min_length=1, max_length=60)
    note: str | None = Field(None, max_length=300)


class SetTestPayload(_Strict):
    doing_now: bool | None = None
    home_visit: bool | None = None

    @model_validator(mode="after")
    def something_to_change(self):
        if self.doing_now is None and self.home_visit is None:
            raise ValueError("Send doing_now or home_visit.")
        return self


def _apply(db: Session, caller: Caller, a: SyncAction) -> None:
    if a.action == "test_done":
        p = TestDonePayload.model_validate(a.payload)
        rules.test_done(db, caller, a.ref_id, a.client_uuid, p.test_done_on)
    elif a.action == "submit_result":
        p = SubmitPayload.model_validate(a.payload)
        rules.submit_result(db, caller, a.ref_id, p.option_id, reported_on=p.reported_on, reading_mm=p.reading_mm, remarks=p.remarks, client_uuid=p.result_uuid or a.client_uuid, done_on=p.test_done_on)
    elif a.action == "correct_result":
        p = CorrectPayload.model_validate(a.payload)
        result = db.scalar(select(m.LabResult).where(m.LabResult.voucher_id == a.ref_id))
        rules.correct_result(db, caller, result, p.option_id, p.reason, reading_mm=p.reading_mm, remarks=p.remarks, client_uuid=a.client_uuid, keep_previous=p.keep_previous)
    elif a.action == "remark":
        p = RemarkPayload.model_validate(a.payload)
        rules.add_remark(db, caller, a.ref_id, p.reason, p.note, a.client_uuid, a.client_time)
    else:
        p = SetTestPayload.model_validate(a.payload)
        rules.set_test(db, caller, a.ref_id, p.doing_now, p.home_visit)


@router.get("/lab/sync", summary="Download: everything this lab needs, or what changed since the last sync")
def sync_down(since: datetime | None = None, caller: Caller = Depends(lab_actor), db: Session = Depends(get_db)):
    """First call (no `since`) returns the full set. Keep the returned `cursor` and send it as `since` next time."""
    if since is not None and since.tzinfo is not None:
        since = since.astimezone(timezone.utc).replace(tzinfo=None)       # "+05:30" and "Z" forms mean the same instant
    lab = db.get(m.Lab, caller.user.lab_id)
    cursor = utcnow().replace(microsecond=0) - timedelta(seconds=2)     # small overlap, so nothing written during this call is missed
    tests = db.scalars(select(m.TestType).where(m.TestType.test_id.in_(select(m.LabTest.test_id).where(m.LabTest.lab_id == lab.lab_id)))).all()
    return {
        "cursor": cursor,
        "full": since is None,
        "lab": {"lab_id": lab.lab_id, "name": lab.name, "district": db.get(m.District, lab.district_id).name, "phone": lab.phone,
                "user_id": caller.user.user_id, "user_name": caller.user.name, "username": caller.user.username},
        "tests": [{"test_id": t.test_id, "name": t.name, "short_name": t.short_name, "test_kind": t.test_kind, "is_skin_test": t.is_skin_test, "report_tat_days": t.report_tat_days,
                   "read_from_hours": t.read_from_hours, "read_by_hours": t.read_by_hours, "positive_cutoff_mm": t.positive_cutoff_mm,
                   "results": [{"option_id": o.option_id, "label": o.label, "is_positive": o.is_positive, "sort_order": o.sort_order}
                               for o in db.scalars(select(m.TestResultOption).where(m.TestResultOption.test_id == t.test_id).order_by(m.TestResultOption.sort_order))]} for t in tests],
        "lab_tests": [{"test_id": lt.test_id, "doing_now": lt.doing_now, "home_visit": lt.home_visit, "updated_at": lt.updated_at} for lt in db.scalars(select(m.LabTest).where(m.LabTest.lab_id == lab.lab_id))],
        "vouchers": [rules.voucher_payload(db, v) for v in rules.changed_vouchers(db, lab.lab_id, since)],
        "removed_voucher_ids": rules.moved_away(db, lab.lab_id, since),
    }


@router.post("/lab/sync", summary="Upload: replay actions taken offline, in order")
def sync_up(body: SyncIn, caller: Caller = Depends(lab_device), db: Session = Depends(get_db)):
    """Each action carries the phone's own id (client_uuid). An action already received is answered `Duplicate` and not applied again,
    so the phone can safely send the same batch twice. A refused action does not stop the ones after it."""
    session = db.get(m.AuthSession, caller.session_id)
    out = []
    for a in body.actions:
        seen = db.get(m.SyncReceipt, a.client_uuid)
        if seen:
            # Sent before: nothing is applied again. The first answer is repeated, with the voucher as it is now, so a phone
            # that never received that answer still learns that the action was refused.
            row = {"client_uuid": a.client_uuid, "outcome": "Duplicate", "first_outcome": seen.outcome, "message": seen.message, "code": seen.code}
            if a.action != "set_test" and (v := db.get(m.Voucher, a.ref_id)) and v.lab_id == caller.user.lab_id:
                row["voucher"] = rules.voucher_payload(db, v)
            out.append(row)
            continue
        outcome, message, code = "Applied", None, None
        try:
            with db.begin_nested():                                  # a refused action is undone on its own
                _apply(db, caller, a)
        except Refused as e:
            outcome, message, code = "Rejected", e.detail, e.code
        except (ValidationError, KeyError, ValueError, TypeError, AttributeError, ArithmeticError, IntegrityError) as e:
            outcome, message, code = "Rejected", "This action could not be read. Update the app and try again.", "bad_action"
            # what was wrong, without the values themselves (they can hold personal details)
            why = "; ".join(f"{'.'.join(map(str, x['loc']))}: {x['type']}" for x in e.errors()) if isinstance(e, ValidationError) else type(e).__name__
            log.warning("sync action %s %s for %s refused as unreadable: %s", a.action, a.client_uuid, a.ref_id, why[:300])
        db.add(m.SyncReceipt(client_uuid=a.client_uuid, device_id=session.device_id, user_id=caller.user.user_id, action=a.action, ref_id=a.ref_id, outcome=outcome, code=code,
                             message=(message or "")[:200] or None, client_time=a.client_time.replace(tzinfo=None) if a.client_time else None))
        db.flush()
        row = {"client_uuid": a.client_uuid, "outcome": outcome, "message": message, "code": code}
        if a.action != "set_test" and (v := db.get(m.Voucher, a.ref_id)) and v.lab_id == caller.user.lab_id:
            row["voucher"] = rules.voucher_payload(db, v)            # the server's version, so the phone ends up in step
        out.append(row)
    db.commit()
    return {"results": out, "applied": sum(r["outcome"] == "Applied" for r in out), "rejected": sum(r["outcome"] == "Rejected" for r in out), "duplicates": sum(r["outcome"] == "Duplicate" for r in out)}
