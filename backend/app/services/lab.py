"""What a lab can do with a voucher. The same functions serve the live endpoints and the offline upload (sync),
so a result entered offline goes through exactly the same checks when it reaches the server."""
from datetime import date, datetime, timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from .. import models as m
from ..security import local_today, utcnow
from .common import audit, make_message, queue_message


MAX_CORRECTIONS = 5
REPORT_WAIT = 2          # minutes: the phone uploads the X-ray or photo just after the result, and it belongs in the report


def clean_text(value: str | None, limit: int) -> str | None:
    """Free text as people type it: control characters and invisible direction marks removed, line breaks kept as spaces."""
    if value is None:
        return None
    text = "".join(" " if c in "\r\n\t" else c for c in str(value) if c in "\r\n\t" or (ord(c) >= 32 and c not in "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\u200e\u200f\x7f"))
    return " ".join(text.split())[:limit] or None


def _locked(db: Session, voucher_id: str):
    """The voucher row, locked until this request ends: a second request for the same voucher waits, then sees the new state."""
    return db.scalar(select(m.Voucher).where(m.Voucher.voucher_id == voucher_id).with_for_update())


class Refused(Exception):
    """A lab action the rules do not allow. code is stable for the app; detail is shown to the lab user."""
    def __init__(self, code: str, detail: str, status: int = 409):
        self.code, self.detail, self.status = code, detail, status


def find_voucher(db: Session, code: str) -> m.Voucher | None:
    """Accepts what the QR holds (TBS:<token>) or a typed voucher number (VCH-26-0105, or just 105)."""
    code = code.strip()
    if code.upper().startswith("TBS:"):
        return db.scalar(select(m.Voucher).where(m.Voucher.qr_token == code[4:]))
    code = code.upper()
    if code.isdigit() and len(code) <= 4:
        code = f"VCH-{utcnow():%y}-{int(code):04d}"
    return db.get(m.Voucher, code)


def check_usable(db: Session, v: m.Voucher | None, lab_id: str, on: date | None = None) -> None:
    """Raises Refused unless this lab can do the test on this voucher now."""
    if not v:
        raise Refused("invalid_voucher", "This is not a TB Shield e-voucher. Ask the beneficiary to show the QR code received on WhatsApp or SMS.", 404)
    test = db.get(m.TestType, v.test_id)
    if v.lab_id != lab_id:
        # no personal data is given out for another lab's voucher
        raise Refused("other_lab", f"This {test.short_name} voucher is for {db.get(m.Lab, v.lab_id).name}. It works only there. Please guide the beneficiary to that lab, or ask them to call their care coordinator to change the lab.")
    if v.status in ("Report pending", "Used"):
        raise Refused("already_used", f"This {test.short_name} voucher was used at your lab on {v.used_at:%d %b %Y}. Each voucher can be used only once.")
    if v.status == "Cancelled":
        raise Refused("cancelled", "This voucher was cancelled by the facility.")
    if v.valid_till < (on or local_today()):     # by date, so a test done offline while the voucher was valid still counts
        raise Refused("expired", f"This voucher was valid till {v.valid_till:%d %b %Y}. The facility can issue a new voucher from the MIS.")
    if not db.get(m.LabTest, (lab_id, v.test_id)).doing_now:
        raise Refused("test_switched_off", f"Your lab has switched {test.name} off. If you can do it now, switch it on in Profile, then scan again.")


def _notify(db: Session, v: m.Voucher, r: m.LabResult, corrected: bool) -> None:
    """Report to the beneficiary (the result itself is not written in the message), alert + task for the care coordinator."""
    ben, lab, test = db.get(m.Beneficiary, v.beneficiary_id), db.get(m.Lab, r.lab_id), db.get(m.TestType, v.test_id)
    fac, label = db.get(m.Facility, ben.facility_id), db.get(m.TestResultOption, r.option_id).label
    values = {"name": ben.name, "ben_id": ben.beneficiary_id, "test": test.name, "test_date": f"{r.test_done_on:%d %b %Y}", "lab": lab.name, "facility": fac.name, "result": label, "coordinator": fac.coordinator_name or "at the clinic"}
    queue_message(db, "result_corrected" if corrected else "result_shared", ben, values, "voucher", v.voucher_id, v.channel,
                  send_after=utcnow() + timedelta(minutes=REPORT_WAIT))
    coordinator = db.get(m.AppUser, fac.coordinator_user_id) if fac.coordinator_user_id else None
    if coordinator and coordinator.mobile:
        make_message(db, "result_to_coordinator", ben, coordinator.mobile, values, "voucher", v.voucher_id, recipient="coordinator")
    db.add(m.Task(assigned_to=fac.coordinator_user_id, facility_id=fac.facility_id, beneficiary_id=ben.beneficiary_id, kind="Result corrected" if corrected else "New result",
                  title=f"{test.short_name} {label} – {ben.name}" + (" (corrected by the lab)" if corrected else ""), due_on=local_today(), ref_type="voucher", ref_id=v.voucher_id))


def _update_beneficiary_status(db: Session, ben: m.Beneficiary) -> None:
    """Moves the beneficiary along while testing is going on. Later stages (On TPT, Completed ...) are never changed from here."""
    if ben.status not in ("Enrolled", "Testing", "Report pending", "TBI positive", "Not eligible", "Referred for NAAT"):
        return
    rows = db.execute(select(m.Voucher, m.LabResult, m.TestResultOption, m.TestType).join(m.TestType, m.TestType.test_id == m.Voucher.test_id)
                      .outerjoin(m.LabResult, m.LabResult.voucher_id == m.Voucher.voucher_id).outerjoin(m.TestResultOption, m.TestResultOption.option_id == m.LabResult.option_id)
                      .where(m.Voucher.beneficiary_id == ben.beneficiary_id, m.Voucher.status.in_(("Issued", "Report pending", "Used")))).all()
    if any(opt and t.test_kind == "Imaging" and "suggestive of TB" in opt.label for v, r, opt, t in rows):
        ben.status = "Referred for NAAT"
    elif any(v.status == "Report pending" for v, *_ in rows):
        ben.status = "Report pending"
    elif any(v.status == "Issued" for v, *_ in rows):
        ben.status = "Testing"
    elif any(opt and t.test_kind == "TB infection" and opt.is_positive for v, r, opt, t in rows):
        ben.status = "TBI positive"
    elif rows:
        ben.status = "Not eligible"


def test_done(db: Session, caller, voucher_id: str, client_uuid: str | None = None, done_on: date | None = None, tell: bool = True) -> m.LabResult:
    lab_id, today = caller.user.lab_id, local_today()
    done_on = done_on or today
    if done_on > today:
        raise Refused("future_date", "The test date cannot be in the future.", 422)
    v = _locked(db, voucher_id)
    check_usable(db, v, lab_id, done_on)       # an offline test counts if the voucher was valid on the day it was done
    if done_on < v.issued_on:
        raise Refused("before_issue", "The test date is before the voucher was issued.", 422)
    v.status, v.used_at, v.used_by = "Report pending", datetime.combine(done_on, utcnow().time().replace(microsecond=0)), caller.user.user_id
    r = m.LabResult(client_uuid=client_uuid, voucher_id=v.voucher_id, lab_id=lab_id, entered_by=caller.user.user_id, test_done_on=done_on)
    db.add(r); db.flush()
    ben = db.get(m.Beneficiary, v.beneficiary_id)
    _update_beneficiary_status(db, ben)
    audit(db, caller, "Lab result", f"{v.test_id} test done for {ben.name}", "voucher", v.voucher_id)
    if tell:             # not when the result comes at the same time: that message says both
        queue_message(db, "test_done", ben, {"name": ben.name, "test": db.get(m.TestType, v.test_id).name, "test_date": f"{done_on:%d %b %Y}", "lab": db.get(m.Lab, lab_id).name}, "voucher", v.voucher_id, v.channel)
    return r


# What a lab user can say about a test that is still waiting. The app shows the same list.
REMARK_REASONS = ("Did not come", "Not at home", "Asked for another day", "Could not be reached by phone", "Other")


def add_remark(db: Session, caller, voucher_id: str, reason: str, note: str | None = None, client_uuid: str | None = None, at: datetime | None = None) -> m.LabRemark:
    """The beneficiary did not come back (test done, report or reading still to come) or was not at home (home visit still to be made).
    Only a note: the voucher and the result keep their status. The care coordinator gets one open task per voucher to follow up."""
    lab_id = caller.user.lab_id
    if client_uuid and (seen := db.scalar(select(m.LabRemark).where(m.LabRemark.client_uuid == client_uuid))):
        return seen
    v = _locked(db, voucher_id)
    if not v or v.lab_id != lab_id:
        raise Refused("not_found", "Voucher not found.", 404)
    if not (v.status == "Report pending" or (v.status == "Issued" and v.visit_mode == "Home")):
        raise Refused("not_waiting", "A remark can be added only while the report is pending or the home visit is still to be made.", 409)
    reason, note = (reason or "").strip(), clean_text(note, 300)
    if reason not in REMARK_REASONS:
        raise Refused("bad_reason", "Choose one of the reasons in the list.", 422)
    if reason == "Other" and not note:
        raise Refused("note_needed", "Write what happened.", 422)
    now = utcnow().replace(microsecond=0)
    when = at.replace(tzinfo=None, microsecond=0) if at and at.replace(tzinfo=None) <= now else now          # an offline remark keeps the time it was written
    x = m.LabRemark(client_uuid=client_uuid, voucher_id=v.voucher_id, lab_id=lab_id, reason=reason, note=note, remarked_by=caller.user.user_id, remarked_at=when)
    db.add(x)
    v.updated_at = utcnow()                    # so every phone of this lab, and the MIS, picks it up at the next sync
    ben, test = db.get(m.Beneficiary, v.beneficiary_id), db.get(m.TestType, v.test_id)
    fac = db.get(m.Facility, ben.facility_id)
    if not db.scalar(select(m.Task.task_id).where(m.Task.ref_type == "voucher", m.Task.ref_id == v.voucher_id, m.Task.kind == "Lab remark", m.Task.status == "Open")):
        db.add(m.Task(assigned_to=fac.coordinator_user_id, facility_id=fac.facility_id, beneficiary_id=ben.beneficiary_id, kind="Lab remark",
                      title=f"{test.short_name}: {reason.lower()} – {ben.name} ({db.get(m.Lab, lab_id).name})"[:200], due_on=local_today(), ref_type="voucher", ref_id=v.voucher_id))
    audit(db, caller, "Lab remark", f"{v.test_id} for {ben.name}: {reason}", "voucher", v.voucher_id)
    db.flush()
    return x


def remarks_of(db: Session, voucher_id: str) -> list[dict]:
    rows = db.execute(select(m.LabRemark, m.AppUser.name).outerjoin(m.AppUser, m.AppUser.user_id == m.LabRemark.remarked_by).where(m.LabRemark.voucher_id == voucher_id).order_by(m.LabRemark.remarked_at, m.LabRemark.remark_id)).all()
    return [{"remark_id": x.remark_id, "client_uuid": x.client_uuid, "reason": x.reason, "note": x.note, "by": name, "at": x.remarked_at} for x, name in rows]


def _check_outcome(db: Session, v: m.Voucher, option_id: int, reading_mm) -> m.TestResultOption:
    opt = db.get(m.TestResultOption, option_id)
    if not opt or opt.test_id != v.test_id:
        raise Refused("bad_result", "This result is not one of the choices for this test.", 422)
    test = db.get(m.TestType, v.test_id)
    if test.is_skin_test and reading_mm is None and "Not read" not in opt.label:
        raise Refused("reading_needed", "Enter the induration in mm.", 422)
    if reading_mm is not None and not test.is_skin_test:
        raise Refused("reading_not_allowed", f"A reading in mm is recorded only for skin tests, not for {test.short_name}.", 422)
    if reading_mm is not None and not (0 <= float(reading_mm) <= 99):
        raise Refused("reading_range", "The reading must be between 0 and 99 mm.", 422)
    # the reading and the chosen result must tell the same story
    if reading_mm is not None and test.positive_cutoff_mm is not None and "Not read" not in opt.label:
        if opt.is_positive != (float(reading_mm) >= float(test.positive_cutoff_mm)):
            raise Refused("reading_mismatch", f"{float(reading_mm):g} mm does not match \"{opt.label}\". For {test.short_name}, {float(test.positive_cutoff_mm):g} mm or more is positive.", 422)
    return opt


def submit_result(db: Session, caller, voucher_id: str, option_id: int, *, reported_on: date | None = None, reading_mm=None, remarks: str | None = None,
                  client_uuid: str | None = None, done_on: date | None = None) -> m.LabResult:
    """Submits the report. If the test was not marked done first, both happen together."""
    today = local_today()
    v = _locked(db, voucher_id)
    if not v or v.lab_id != caller.user.lab_id:
        check_usable(db, v, caller.user.lab_id)
    r = db.scalar(select(m.LabResult).where(m.LabResult.voucher_id == voucher_id))
    if r is None:
        r = test_done(db, caller, voucher_id, client_uuid, done_on, tell=False)
    elif r.status != "Pending":
        raise Refused("already_reported", "A report was already submitted for this voucher. Use Correct this result to change it.")
    opt = _check_outcome(db, v, option_id, reading_mm)
    reported_on = reported_on or today
    if reported_on > today or reported_on < r.test_done_on:
        raise Refused("report_date", "The report date must be on or after the test date, and not in the future.", 422)
    r.option_id, r.reported_on, r.reading_mm, r.remarks, r.status, r.entered_by = opt.option_id, reported_on, reading_mm, clean_text(remarks, 300), "Complete", caller.user.user_id
    v.status = "Used"
    db.flush()
    ben = db.get(m.Beneficiary, v.beneficiary_id)
    _update_beneficiary_status(db, ben)
    _notify(db, v, r, corrected=False)
    audit(db, caller, "Lab result", f"Submitted {v.test_id} result for {ben.name}", "voucher", v.voucher_id)
    return r


def correct_result(db: Session, caller, result: m.LabResult | None, option_id: int, reason: str, *, reading_mm=None, remarks: str | None = None, client_uuid: str | None = None, keep_previous: bool = False) -> m.LabResult:
    if not result or result.lab_id != caller.user.lab_id:
        raise Refused("not_found", "Result not found.", 404)
    if result.status == "Pending":
        raise Refused("not_reported", "This report has not been submitted yet.")
    reason = clean_text(reason, 200) or ""
    if not reason:
        raise Refused("reason_needed", "Give the reason for the correction.", 422)
    v = _locked(db, result.voucher_id)
    db.refresh(result)                          # as it is now, after any other request for this voucher has finished
    if db.scalar(select(func.count()).select_from(m.ResultCorrection).where(m.ResultCorrection.result_id == result.result_id)) >= MAX_CORRECTIONS:
        raise Refused("too_many_corrections", f"This result was already corrected {MAX_CORRECTIONS} times. Ask the care coordinator to issue a new voucher for a repeat test.")
    opt = _check_outcome(db, v, option_id, reading_mm)
    if opt.option_id == result.option_id and (reading_mm is None or result.reading_mm == reading_mm) and (remarks is None or clean_text(remarks, 300) == result.remarks):
        raise Refused("no_change", "The corrected result is the same as the submitted one.")
    db.add(m.ResultCorrection(client_uuid=client_uuid, result_id=result.result_id, old_option_id=result.option_id, new_option_id=opt.option_id, old_reading_mm=result.reading_mm,
                              new_reading_mm=reading_mm, reason=reason, kept_previous=keep_previous, corrected_by=caller.user.user_id))
    ben = db.get(m.Beneficiary, v.beneficiary_id)
    if not keep_previous:
        result.option_id, result.reading_mm, result.status = opt.option_id, reading_mm, "Edited"
        if remarks is not None:
            result.remarks = clean_text(remarks, 300)
        db.flush()
        _update_beneficiary_status(db, ben)
        _notify(db, v, result, corrected=True)
        audit(db, caller, "Lab result", f"Corrected {v.test_id} result for {ben.name}: {reason[:120]}", "voucher", v.voucher_id)
    else:
        result.status = "Edited"
        db.flush()
        audit(db, caller, "Lab result", f"Recorded correction for {v.test_id} ({ben.name}) and kept previous report as final: {reason[:100]}", "voucher", v.voucher_id)
    return result


def split_attachments(atts: list[m.ResultAttachment], corrs: list[m.ResultCorrection]) -> tuple[list[m.ResultAttachment], list[m.ResultAttachment]]:
    """Separates Final report attachments from Discarded ones using correction timestamps and kept_previous."""
    if not corrs or not atts:
        return list(atts), []
    active = [a for a in atts if a.uploaded_at < corrs[0].corrected_at]
    discarded: list[m.ResultAttachment] = []
    for idx, c in enumerate(corrs):
        next_t = corrs[idx + 1].corrected_at if idx + 1 < len(corrs) else None
        batch = [a for a in atts if a.uploaded_at >= c.corrected_at and (next_t is None or a.uploaded_at < next_t)]
        if not batch:
            continue
        if c.kept_previous:
            discarded.extend(batch)
        else:
            discarded.extend(active)
            active = batch
    return active, discarded


def report_pdf(db: Session, r: m.LabResult) -> bytes:
    """The lab report, the same for the web MIS and for WhatsApp."""
    from . import pdfs
    from .files import UPLOADS
    v = db.get(m.Voucher, r.voucher_id)
    b = db.get(m.Beneficiary, v.beneficiary_id)
    label = lambda i: db.get(m.TestResultOption, i).label  # noqa: E731
    corrs = db.scalars(select(m.ResultCorrection).where(m.ResultCorrection.result_id == r.result_id).order_by(m.ResultCorrection.corrected_at, m.ResultCorrection.correction_id)).all()
    corrections = [{"from": label(x.old_option_id), "to": label(x.new_option_id), "reason": x.reason, "at": x.corrected_at} for x in corrs]
    atts = db.scalars(select(m.ResultAttachment).where(m.ResultAttachment.result_id == r.result_id).order_by(m.ResultAttachment.attachment_id)).all()
    final_atts, _ = split_attachments(atts, corrs)
    doctor = db.scalar(select(m.Doctor.name).where(m.Doctor.facility_id == b.facility_id).order_by(m.Doctor.doctor_id).limit(1))
    return pdfs.lab_report(voucher_id=v.voucher_id, ben=b, facility=db.get(m.Facility, b.facility_id), doctor=doctor, test=db.get(m.TestType, v.test_id), lab=db.get(m.Lab, r.lab_id),
                           result={"label": label(r.option_id) if r.option_id else None, "test_done_on": r.test_done_on, "reported_on": r.reported_on, "reading_mm": r.reading_mm, "remarks": r.remarks}, corrections=corrections,
                           images=[(a.kind, UPLOADS / a.file_path) for a in final_atts if a.mime_type.startswith("image/")])


def set_test(db: Session, caller, test_id: str, doing_now: bool | None = None, home_visit: bool | None = None) -> m.LabTest:
    """The lab's own switches for one test: doing it now, and doing it at the person's home. Only what is sent is changed."""
    lt = db.get(m.LabTest, (caller.user.lab_id, test_id))
    if not lt:
        raise Refused("not_registered", "Your lab is not registered for this test.", 404)
    name = db.get(m.Lab, lt.lab_id).name
    if doing_now is not None:
        lt.doing_now = doing_now
        audit(db, caller, "Master tables", f"{test_id} switched {'on' if doing_now else 'off'} at {name}", "lab", lt.lab_id)
    if home_visit is not None:
        lt.home_visit = home_visit
        audit(db, caller, "Master tables", f"{test_id} home visits switched {'on' if home_visit else 'off'} at {name} (by the lab)", "lab", lt.lab_id)
    lt.changed_by = caller.user.user_id
    return lt


# ---------------------------------------------------------------- what the phone receives
def needs_home_contact(db: Session, v: m.Voucher) -> bool:
    """Does this voucher's lab still have to go to the person's home? Before the test, and for a skin test also after it:
    someone returns after 48 to 72 hours to read the result."""
    if v.visit_mode != "Home":
        return False
    if v.status == "Issued":
        return v.valid_till >= local_today()
    return v.status == "Report pending" and db.get(m.TestType, v.test_id).is_skin_test


def voucher_payload(db: Session, v: m.Voucher) -> dict:
    """Only what a lab needs to identify the person and do the test: no other results.
    The full mobile number and the address are sent only for a home visit, and only while the visit is still to be made."""
    ben = db.get(m.Beneficiary, v.beneficiary_id)
    fac = db.get(m.Facility, ben.facility_id)
    index = db.get(m.IndexPatient, ben.index_patient_id) if ben.index_patient_id else None
    doctor = db.scalar(select(m.Doctor.name).where(m.Doctor.facility_id == fac.facility_id, m.Doctor.is_active).order_by(m.Doctor.doctor_id).limit(1))
    conditions = db.scalars(select(m.RiskCondition.name).join(m.BeneficiaryCondition, m.BeneficiaryCondition.condition_id == m.RiskCondition.condition_id).where(m.BeneficiaryCondition.beneficiary_id == ben.beneficiary_id)).all()
    r = db.scalar(select(m.LabResult).where(m.LabResult.voucher_id == v.voucher_id))
    contact = needs_home_contact(db, v)
    result = None
    if r:
        corrections = db.scalars(select(m.ResultCorrection).where(m.ResultCorrection.result_id == r.result_id).order_by(m.ResultCorrection.corrected_at)).all()
        result = {"result_id": r.result_id, "client_uuid": r.client_uuid, "option_id": r.option_id, "test_done_on": r.test_done_on, "reported_on": r.reported_on, "reading_mm": r.reading_mm,
                  "remarks": r.remarks, "status": r.status, "updated_at": r.updated_at, "files": len(db.scalars(select(m.ResultAttachment.attachment_id).where(m.ResultAttachment.result_id == r.result_id)).all()),
                  "ben_type": ben.ben_type,
                  "corrections": [{"client_uuid": c.client_uuid, "old_option_id": c.old_option_id, "new_option_id": c.new_option_id, "old_reading_mm": c.old_reading_mm, "new_reading_mm": c.new_reading_mm,
                                   "reason": c.reason, "corrected_at": c.corrected_at} for c in corrections]}
    return {"voucher_id": v.voucher_id, "qr_token": v.qr_token, "test_id": v.test_id, "status": v.status, "issued_on": v.issued_on, "valid_till": v.valid_till, "used_at": v.used_at,
            "beneficiary_id": ben.beneficiary_id, "beneficiary_name": ben.name, "age": ben.age, "gender": ben.gender, "mobile_masked": "•••••• " + ben.mobile[-4:],
            "facility_name": fac.name, "doctor_name": doctor, "index_name": index.name if index else None, "relation_to_index": ben.relation_to_index,
            "condition_text": ", ".join(conditions) or None, "ben_type": ben.ben_type, "updated_at": max(v.updated_at, r.updated_at) if r else v.updated_at, "result": result,
            "visit_mode": v.visit_mode, "visit_on": v.visit_on, "visit_address": v.visit_address if contact else None, "contact_mobile": ben.mobile if contact else None,
            "remarks": remarks_of(db, v.voucher_id)}


def changed_vouchers(db: Session, lab_id: str, since: datetime | None):
    """First sync: unused vouchers still valid, reports pending, and the last 90 days of history. Later: whatever changed since."""
    v = m.Voucher
    q = select(v).where(v.lab_id == lab_id)
    if since is None:
        cutoff = datetime.combine(local_today(), datetime.min.time())
        from datetime import timedelta
        return db.scalars(q.where(or_(v.status == "Report pending", (v.status == "Issued") & (v.valid_till >= local_today()), (v.status == "Used") & (v.used_at >= cutoff - timedelta(days=90))))).all()
    by_result = select(m.LabResult.voucher_id).where(m.LabResult.lab_id == lab_id, m.LabResult.updated_at >= since)
    by_person = select(m.Beneficiary.beneficiary_id).where(m.Beneficiary.updated_at >= since)
    return db.scalars(q.where(or_(v.updated_at >= since, v.voucher_id.in_(by_result), v.beneficiary_id.in_(by_person)))).all()


def moved_away(db: Session, lab_id: str, since: datetime | None) -> list[str]:
    """Vouchers that were for this lab and have been moved to another one: the phone must drop them."""
    if since is None:
        return []
    c = m.VoucherLabChange
    ids = db.scalars(select(c.voucher_id).where(c.from_lab_id == lab_id, c.changed_at >= since)).all()
    still_here = set(db.scalars(select(m.Voucher.voucher_id).where(m.Voucher.voucher_id.in_(ids), m.Voucher.lab_id == lab_id))) if ids else set()
    return sorted(set(ids) - still_here)
