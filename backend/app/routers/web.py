"""Data for the web MIS pages, in the shape the pages were built around (the approved prototype).

One call brings the master tables plus the parts a page asks for, already limited to the caller's scope.
The detailed endpoints (/beneficiaries, /vouchers, ...) remain the way to change data.
"""
import json

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import models as m
from ..config import settings
from ..db import get_db
from ..deps import DISTRICT, PROGRAM, STATE, SUPER, Caller, district_id_in_scope, facility_ids_in_scope, mis_user, state_id_in_scope
from ..security import local_today, to_local, utcnow
from ..services import sender

router = APIRouter(prefix="/web", tags=["Web MIS pages"])
PARTS = {"beneficiaries", "vouchers", "tpt", "consults", "calls", "templates", "users", "activity", "tasks"}
COLOURS = {"CXR": "brand", "IGRA": "tifa", "TST": "accent", "CYTB": "info"}
VOUCHER_STATUS = {"Report pending": "Test done – report pending"}     # wording used on the pages
d10 = lambda d: d.isoformat()[:10] if d else None  # noqa: E731
dt16 = lambda d: to_local(d).strftime("%Y-%m-%d %H:%M") if d else None  # noqa: E731   (stored in UTC, shown in India time)


def _as_list(value):
    """Reply buttons as a list of words, whatever shape was stored."""
    if not value: return []
    got = _setting(value)
    return got if isinstance(got, list) else [str(got)]


def _setting(value: str):
    try:
        return json.loads(value)
    except ValueError:
        return value


@router.get("/data", summary="Master tables plus the requested parts, scoped to the caller")
def data(parts: str = Query("", description="Comma-separated: " + ", ".join(sorted(PARTS))), caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    want = {p.strip() for p in parts.split(",") if p.strip()} & PARTS
    scope = facility_ids_in_scope(db, caller)
    state = state_id_in_scope(db, caller)
    dist = district_id_in_scope(db, caller)
    today = local_today()
    all_states = db.scalars(select(m.State).order_by(m.State.name)).all()
    districts = db.scalars(select(m.District).order_by(m.District.name)).all()
    facilities = db.scalars(select(m.Facility).order_by(m.Facility.facility_id)).all()
    doctors = db.scalars(select(m.Doctor).order_by(m.Doctor.doctor_id)).all()
    labs = db.scalars(select(m.Lab).order_by(m.Lab.lab_id)).all()
    lab_tests = db.scalars(select(m.LabTest).order_by(m.LabTest.test_id)).all()
    options = db.scalars(select(m.TestResultOption).order_by(m.TestResultOption.sort_order)).all()
    opt = {o.option_id: o for o in options}
    doc_name = {d.doctor_id: d.name for d in doctors}
    first_doc = {}
    for d in doctors: first_doc.setdefault(d.facility_id, d.name)
    if state:       # non-super users get the master lists of their own state/district/facility only
        mine = {d.district_id for d in districts if d.state_id == state}
        if dist:
            mine = {d_id for d_id in mine if d_id == dist}
        districts = [d for d in districts if d.district_id in mine]
        if scope is not None:
            scope_set = set(scope)
            facilities = [f for f in facilities if f.facility_id in scope_set]
        else:
            facilities = [f for f in facilities if f.district_id in mine]
        labs = [x for x in labs if x.district_id in mine]
        fac_ids = {f.facility_id for f in facilities}
        doctors = [d for d in doctors if d.facility_id in fac_ids]
    elif not caller.is_super:
        districts, facilities, labs, doctors = [], [], [], []
    u = caller.user
    role_key = {SUPER: "superadmin", STATE: "state", DISTRICT: "district", PROGRAM: "program"}.get(caller.role, "program")
    scope_label = next((s.name for s in all_states if s.state_id == state), "All states")
    if caller.is_district and dist:
        scope_label = next((d.name for d in districts if d.district_id == dist), scope_label)
    elif caller.is_program and u.facility_id:
        scope_label = next((f.name for f in facilities if f.facility_id == u.facility_id), scope_label)
    out = {
        "today": today.isoformat(),
        "me": {"id": u.user_id, "username": u.username, "name": u.name, "label": caller.role, "key": role_key, "org": u.organisation or "",
               "scope": state, "scopeDistrict": dist, "scopeLabel": scope_label, "facility": u.facility_id},
        "states": [{"id": s.state_id, "name": s.name} for s in all_states if not state or s.state_id == state],
        "districts": [{"id": d.district_id, "name": d.name, "state": d.state_id} for d in districts],
        "facilities": [{"id": f.facility_id, "name": f.name, "type": f.facility_type, "district": f.district_id, "doctor": first_doc.get(f.facility_id, ""), "coordinator": f.coordinator_name or "", "clientCode": f.client_code or "", "active": f.is_active} for f in facilities],
        "doctors": [{"id": d.doctor_id, "name": d.name, "facility": d.facility_id, "mobile": d.mobile, "specialty": d.specialty, "active": d.is_active} for d in doctors],
        "labs": [{"id": x.lab_id, "name": x.name, "kind": x.lab_kind, "district": x.district_id, "facility": x.facility_id, "phone": x.phone or "", "active": x.is_active, "tests": [t.test_id for t in lab_tests if t.lab_id == x.lab_id]} for x in labs],
        "labOff": {x.lab_id: [t.test_id for t in lab_tests if t.lab_id == x.lab_id and not t.doing_now] for x in labs if any(t.lab_id == x.lab_id and not t.doing_now for t in lab_tests)},
        "whatsapp": {"mode": settings.whatsapp_mode, "session": settings.whatsapp_session_messages, "reports": settings.whatsapp_send_reports, "meet": settings.meet_connected, "open": bool(sender.open_from(db))},
        "labHome": {x.lab_id: [t.test_id for t in lab_tests if t.lab_id == x.lab_id and t.home_visit] for x in labs if any(t.lab_id == x.lab_id and t.home_visit for t in lab_tests)},
        "tests": [{"id": t.test_id, "name": t.name, "short": t.short_name, "kind": t.test_kind, "color": COLOURS.get(t.test_id, "brand"), "results": [o.label for o in options if o.test_id == t.test_id],
                   "options": [{"id": o.option_id, "label": o.label} for o in options if o.test_id == t.test_id]} for t in db.scalars(select(m.TestType).order_by(m.TestType.test_id))],
        "regimens": [{"id": r.regimen_id, "name": r.name, "freq": r.frequency, "duration": r.duration_text, "doses": r.total_doses, "step": r.dose_interval_days, "complete": r.completion_rule, "ltfu": r.ltfu_rule, "target": r.target_group} for r in db.scalars(select(m.Regimen))],
        "conditions": [{"id": c.condition_id, "name": c.name} for c in db.scalars(select(m.RiskCondition).order_by(m.RiskCondition.name))],
        "settings": {s.setting_key: _setting(s.value) for s in db.scalars(select(m.Setting)) if caller.is_super or s.setting_key != "whatsappTestNumbers"},
    }
    bens = {b.beneficiary_id: b for b in db.scalars(select(m.Beneficiary).where(~m.Beneficiary.is_deleted).order_by(m.Beneficiary.beneficiary_id)) if scope is None or b.facility_id in scope}
    if want & {"beneficiaries", "vouchers", "tpt", "consults", "calls", "tasks"}:
        index = {i.index_patient_id: i for i in db.scalars(select(m.IndexPatient))}
        cond_name = {c["id"]: c["name"] for c in out["conditions"]}
        conds = {}
        for bc in db.scalars(select(m.BeneficiaryCondition)): conds.setdefault(bc.beneficiary_id, []).append(cond_name[bc.condition_id])
        out["beneficiaries"] = [{"id": b.beneficiary_id, "name": b.name, "age": b.age, "sex": b.gender, "mobile": b.mobile, "whatsapp": b.whatsapp_no or "", "lang": b.language, "type": b.ben_type,
                                 "index": {"nikshay": index[b.index_patient_id].nikshay_id, "name": index[b.index_patient_id].name} if b.index_patient_id else None, "relation": b.relation_to_index or "",
                                 "conditions": conds.get(b.beneficiary_id, []), "facility": b.facility_id, "enrolled": d10(b.enrolled_on), "status": b.status, "symptoms": b.symptoms or "", "nikshay": b.own_nikshay_id, "address": b.address or "", "testLocation": b.test_location} for b in bens.values()]
    if "vouchers" in want:
        from ..services.lab import split_attachments
        results = {r.voucher_id: r for r in db.scalars(select(m.LabResult))}
        fixes = {}
        for c in db.scalars(select(m.ResultCorrection).order_by(m.ResultCorrection.corrected_at, m.ResultCorrection.correction_id)): fixes.setdefault(c.result_id, []).append(c)
        raw_files = {}
        for a in db.scalars(select(m.ResultAttachment).order_by(m.ResultAttachment.attachment_id)): raw_files.setdefault(a.result_id, []).append(a)
        files, discarded_files = {}, {}
        for rid, atts in raw_files.items():
            final_atts, disc_atts = split_attachments(atts, fixes.get(rid, []))
            files[rid] = [{"id": a.attachment_id, "kind": a.kind, "mime": a.mime_type} for a in final_atts]
            discarded_files[rid] = [{"id": a.attachment_id, "kind": a.kind, "mime": a.mime_type} for a in disc_atts]
        lab_remarks = {}
        for x, who in db.execute(select(m.LabRemark, m.AppUser.name).outerjoin(m.AppUser, m.AppUser.user_id == m.LabRemark.remarked_by).order_by(m.LabRemark.remarked_at, m.LabRemark.remark_id)):
            lab_remarks.setdefault(x.voucher_id, []).append({"reason": x.reason, "note": x.note, "by": who, "at": dt16(x.remarked_at)})
        rows = []
        for v in db.scalars(select(m.Voucher).order_by(m.Voucher.voucher_id)):
            if v.beneficiary_id not in bens: continue
            r = results.get(v.voucher_id)
            first = fixes.get(r.result_id, [None])[0] if r else None
            last = fixes[r.result_id][-1] if r and r.result_id in fixes else None
            rows.append({"id": v.voucher_id, "ben": v.beneficiary_id, "test": v.test_id, "issued": d10(v.issued_on), "validTill": d10(v.valid_till), "status": VOUCHER_STATUS.get(v.status, v.status), "lab": v.lab_id, "advisedBy": v.advised_by, "repeatReason": v.repeat_reason, "facility": v.issuing_facility_id,
                         "visitMode": v.visit_mode, "visitAddress": v.visit_address, "visitOn": d10(v.visit_on),
                         "channel": v.channel, "qr": "TBS:" + v.qr_token, "used": d10(r.test_done_on) if r else None, "result": opt[r.option_id].label if r and r.option_id else None,
                         "resultDate": d10(r.reported_on) if r else None, "resultId": r.result_id if r else None, "readingMm": float(r.reading_mm) if r and r.reading_mm is not None else None, "remarks": r.remarks if r else None,
                         "files": files.get(r.result_id, []) if r else [],
                         "discardedFiles": (discarded_files.get(r.result_id, []) if (r and caller.is_super) else []),
                         "updated": dt16(r.updated_at) if r else None,
                         "corrected": {"from": opt[first.old_option_id].label, "reason": last.reason, "on": d10(last.corrected_at)} if (first and caller.is_super) else None,
                         "discardedReports": [{"result": opt[c.new_option_id if c.kept_previous else c.old_option_id].label,
                                               "readingMm": float(c.new_reading_mm if c.kept_previous else c.old_reading_mm) if (c.new_reading_mm if c.kept_previous else c.old_reading_mm) is not None else None,
                                               "reason": c.reason, "on": d10(c.corrected_at),
                                               "choice": "Previous kept as final" if c.kept_previous else "New kept as final"}
                                              for c in fixes.get(r.result_id, [])] if (r and caller.is_super) else [],
                         "cancelledReason": v.cancelled_reason, "labRemarks": lab_remarks.get(v.voucher_id, [])})
        out["vouchers"] = rows
    if "tpt" in want:
        from .tpt import pmtpt_guidance
        regs = {r.regimen_id: r for r in db.scalars(select(m.Regimen))}
        rows = []
        for c in db.scalars(select(m.TptCourse).order_by(m.TptCourse.course_id)):
            if c.beneficiary_id not in bens: continue
            doses = db.scalars(select(m.DoseLog).where(m.DoseLog.course_id == c.course_id).order_by(m.DoseLog.dose_no)).all()
            state = lambda d: "taken" if d.status == "Taken" else "missed" if d.status == "Missed" else ("due" if d.due_date <= today else "upcoming")  # noqa: E731
            rows.append({"id": c.course_id, "ben": c.beneficiary_id, "regimen": c.regimen_id, "start": d10(c.start_date), "end": d10(c.end_date), "doctor": doc_name.get(c.doctor_id, ""), "status": c.status, "outcome": c.outcome, "reminderTime": c.reminder_time,
                         "guidance": pmtpt_guidance(c, regs[c.regimen_id], doses) if c.regimen_id in regs else None,
                         "missed": [d.dose_no - 1 for d in doses if d.status == "Missed"], "pendingToday": any(d.due_date == today and d.status == "Pending" for d in doses),
                         "doses": [{"i": d.dose_no - 1, "n": d.dose_no, "date": d10(d.due_date), "state": state(d), "via": d.reported_via, "takenOn": d10(d.taken_on), "reason": d.reason_not_taken, "sideEffect": d.side_effect} for d in doses]})
        out["tpt"] = rows
    if "consults" in want:
        rows = []
        for c in db.scalars(select(m.Teleconsult).order_by(m.Teleconsult.consult_id)):
            if c.beneficiary_id not in bens: continue
            rx = db.scalar(select(m.Prescription).where(m.Prescription.consult_id == c.consult_id))
            rows.append({"id": c.consult_id, "ben": c.beneficiary_id, "reason": c.reason, "doctor": doc_name.get(c.doctor_id, ""), "doctorId": c.doctor_id, "coordinator": c.coordinator_name or "", "status": c.status,
                         "slotMins": c.slot_minutes, "slots": [dt16(s.proposed_at) for s in db.scalars(select(m.ConsultSlot).where(m.ConsultSlot.consult_id == c.consult_id).order_by(m.ConsultSlot.proposed_at))],
                         "when": dt16(c.scheduled_at) or "", "meet": c.meet_link or "", "meetReal": (c.meet_link or "").startswith("https://"), "duration": f"{c.duration_min} min" if c.duration_min else "", "summary": c.summary or "", "updated": dt16(c.updated_at),
                         "rx": {"id": rx.prescription_id, "no": rx.rx_no, "regimen": rx.regimen_id, "weight": str(rx.weight_kg) if rx.weight_kg is not None else "", "signedBy": doc_name.get(rx.signed_by, ""),
                                "signedAt": dt16(rx.signed_at), "meds": json.loads(rx.medicines_json), "advice": json.loads(rx.advice_json or "[]"), "note": rx.note or ""} if rx else None,
                         "timeline": [{"at": dt16(e.at), "by": e.by_name, "kind": e.kind, "text": e.text} for e in db.scalars(select(m.ConsultEvent).where(m.ConsultEvent.consult_id == c.consult_id).order_by(m.ConsultEvent.at, m.ConsultEvent.event_id))]})
        out["consults"] = rows
    if "calls" in want:
        out["calls"] = [{"id": c.call_id, "ben": c.beneficiary_id, "by": c.caller_name or "", "kind": "voice", "reason": c.reason, "when": dt16(c.started_at), "secs": c.duration_secs, "outcome": c.outcome,
                         "recorded": False, "notes": c.notes or "", "followUp": d10(c.follow_up_on)} for c in db.scalars(select(m.CallLog).order_by(m.CallLog.started_at.desc())) if c.beneficiary_id in bens]
    if "tasks" in want:
        rows = db.scalars(select(m.Task).order_by(m.Task.due_on, m.Task.task_id)).all()
        mine = lambda t: t.assigned_to == u.user_id or (t.assigned_to is None and t.facility_id == u.facility_id) or (caller.is_super) or (scope is not None and t.facility_id in scope)  # noqa: E731
        out["tasks"] = [{"id": t.task_id, "kind": t.kind, "title": t.title, "due": d10(t.due_on), "status": t.status, "ben": t.beneficiary_id, "facility": t.facility_id, "mine": t.assigned_to == u.user_id,
                         "refType": t.ref_type, "ref": t.ref_id} for t in rows if mine(t)]
    if "templates" in want:
        out["templates"] = [{"id": t.template_id, "name": t.name, "category": t.category, "status": t.approval_status, "lang": t.languages or "", "body": t.body,
                             "buttons": [str(x) for x in _as_list(t.buttons)]} for t in db.scalars(select(m.MessageTemplate).order_by(m.MessageTemplate.template_id))]
    if caller.can_manage_users and "users" in want:
        from .users import _user_in_caller_scope
        labs_by = {x.lab_id: x.name for x in labs}
        states_by = {s.state_id: s.name for s in all_states}
        dists_by = {d.district_id: d.name for d in districts}
        facs_by = {f.facility_id: f.name for f in facilities}
        out["users"] = [{"id": x.user_id, "username": x.username, "name": x.name, "role": r,
                         "scope": labs_by.get(x.lab_id) or facs_by.get(x.facility_id) or dists_by.get(x.scope_district_id) or states_by.get(x.scope_state_id) or "All states",
                         "scopeState": x.scope_state_id, "scopeDistrict": x.scope_district_id, "lab": x.lab_id,
                         "facility": x.facility_id, "mobile": x.mobile or "", "org": x.organisation or "", "status": x.status, "last": to_local(x.last_login_at).strftime("%d %b %Y, %H:%M") if x.last_login_at else "—",
                         "mustChange": x.must_change_password, "locked": bool(x.locked_until and x.locked_until > utcnow())}
                        for x, r in db.execute(select(m.AppUser, m.Role.name).join(m.Role, m.Role.role_id == m.AppUser.role_id).order_by(m.AppUser.user_id))
                        if _user_in_caller_scope(db, caller, x, r)]
    if caller.is_super and "activity" in want:
        out["activity"] = [{"at": to_local(a.at).strftime("%Y-%m-%d %H:%M:%S"), "user": a.user_name or "", "role": a.role_name or "", "app": a.app, "ip": a.ip_address or "", "action": a.action, "detail": a.detail or "", "ref": a.ref_id or ""}
                           for a in db.scalars(select(m.ActivityLog).order_by(m.ActivityLog.at.desc(), m.ActivityLog.activity_id.desc()).limit(2000))]
    return out


from pydantic import BaseModel, Field  # noqa: E402

from ..services.common import audit  # noqa: E402


class ExportNote(BaseModel):
    what: str = Field(min_length=3, max_length=60)
    rows: int = Field(ge=0, le=1_000_000)


@router.post("/exported", status_code=204, summary="Record that a list shown on a page was downloaded as CSV")
def exported(body: ExportNote, caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    audit(db, caller, "Export", f"Exported {body.rows} rows: {body.what}"); db.commit()
