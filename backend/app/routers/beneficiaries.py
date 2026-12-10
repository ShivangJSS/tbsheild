"""Beneficiaries: register with consent, list, profile, timeline."""
from datetime import date

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from .. import models as m
from ..db import get_db
from ..deps import Caller, check_facility, facility_ids_in_scope, mis_user
from ..errors import Problem
from ..security import local_today, utcnow
from ..services.common import audit, csv_response, next_id, paged, queue_message
from ..services.lab import clean_text

router = APIRouter(tags=["Beneficiaries"])
MOBILE = r"^[6-9][0-9]{9}$"
NAME = r"^[^\W\d_]+(?:[ .'-]+[^\W\d_]+)*\.?$"     # letters in any language, with spaces . ' - between words; no digits
CONSENT_VERSION = "v1"
TYPE_LABEL = {"HHC": "Household contact", "HR": "High-risk"}
MIN_ADDRESS = 10        # a home visit needs an address someone can find
TYPE_NOUN = {"HHC": "household contact", "HR": "high-risk individual"}


class IndexIn(BaseModel):
    nikshay_id: str = Field(pattern=r"^[0-9]{6,12}$")
    name: str = Field(min_length=2, max_length=100, pattern=NAME)


class BeneficiaryIn(BaseModel):
    facility_id: str
    name: str = Field(min_length=2, max_length=100, pattern=NAME)
    age: int = Field(ge=0, le=120)
    gender: str = Field(pattern="^[MFT]$")
    mobile: str = Field(pattern=MOBILE)
    whatsapp_no: str | None = Field(None, pattern=MOBILE)
    has_whatsapp: bool = True                      # False: no WhatsApp at all, messages go by SMS
    language: str = Field("English", max_length=20)
    ben_type: str = Field(pattern="^(HHC|HR)$")
    index_patient: IndexIn | None = None
    relation_to_index: str | None = Field(None, max_length=40)
    condition_ids: list[int] = []
    own_nikshay_id: str | None = Field(None, pattern=r"^[0-9]{6,12}$")
    symptoms: str | None = Field(None, max_length=120)
    address: str | None = Field(None, max_length=200)
    test_location: str | None = Field(None, pattern="^(Lab|Home)$", description="Where the test is to be done; left out when no test is planned")
    consent_given: bool
    consent_by: str = Field("Self", pattern="^(Self|Guardian)$")
    guardian_name: str | None = Field(None, max_length=100)

    @model_validator(mode="after")
    def rules(self):
        if not self.consent_given:
            raise ValueError("Registration cannot continue without consent.")
        # As on the approved registration form: the index patient and the conditions can be added later from the profile,
        # and for a minor the consent is recorded as given by a guardian (the name is optional).
        if self.ben_type == "HR" and self.index_patient:
            raise ValueError("An index patient is recorded only for a household contact.")
        self.address = clean_text(self.address, 200)
        if self.test_location == "Home" and len(self.address or "") < MIN_ADDRESS:
            raise ValueError("Enter the full address for the home visit (at least 10 characters).")
        if self.age < 18:
            self.consent_by = "Guardian"
        return self


class BeneficiaryPatch(BaseModel):
    name: str | None = Field(None, min_length=2, max_length=100, pattern=NAME)
    age: int | None = Field(None, ge=0, le=120)
    gender: str | None = Field(None, pattern="^[MFT]$")
    mobile: str | None = Field(None, pattern=MOBILE)
    whatsapp_no: str | None = Field(None, pattern=MOBILE)
    language: str | None = Field(None, max_length=20)
    relation_to_index: str | None = Field(None, max_length=40)
    own_nikshay_id: str | None = Field(None, pattern=r"^[0-9]{6,12}$")
    symptoms: str | None = Field(None, max_length=120)
    status: str | None = None
    address: str | None = Field(None, max_length=200)
    test_location: str | None = Field(None, pattern="^(Lab|Home)$")
    index_patient: IndexIn | None = None           # link (or change) the index patient of a household contact


def scoped(db: Session, caller: Caller):
    q = select(m.Beneficiary).where(~m.Beneficiary.is_deleted)
    scope = facility_ids_in_scope(db, caller)
    return q if scope is None else q.where(m.Beneficiary.facility_id.in_(scope))


def get_ben(db: Session, caller: Caller, beneficiary_id: str) -> m.Beneficiary:
    b = db.get(m.Beneficiary, beneficiary_id)
    if not b or b.is_deleted:
        raise Problem(404, "Beneficiary not found.", "not_found")
    check_facility(db, caller, b.facility_id)
    return b


def ben_out(db: Session, b: m.Beneficiary, full: bool = False) -> dict:
    index = db.get(m.IndexPatient, b.index_patient_id) if b.index_patient_id else None
    out = {"beneficiary_id": b.beneficiary_id, "name": b.name, "age": b.age, "gender": b.gender, "mobile": b.mobile, "whatsapp_no": b.whatsapp_no, "language": b.language,
           "ben_type": b.ben_type, "facility_id": b.facility_id, "status": b.status, "enrolled_on": b.enrolled_on,
           "index_patient": {"nikshay_id": index.nikshay_id, "name": index.name} if index else None, "relation_to_index": b.relation_to_index}
    if full:
        fac = db.get(m.Facility, b.facility_id)
        out |= {"own_nikshay_id": b.own_nikshay_id, "symptoms": b.symptoms, "address": b.address, "test_location": b.test_location, "facility_name": fac.name, "district_id": fac.district_id,
                "conditions": [{"condition_id": c.condition_id, "name": c.name} for c in db.scalars(select(m.RiskCondition).join(m.BeneficiaryCondition, m.BeneficiaryCondition.condition_id == m.RiskCondition.condition_id).where(m.BeneficiaryCondition.beneficiary_id == b.beneficiary_id))],
                "consent": [{"given_by": c.given_by, "guardian_name": c.guardian_name, "version": c.consent_text_version, "given_at": c.given_at} for c in db.scalars(select(m.Consent).where(m.Consent.beneficiary_id == b.beneficiary_id))]}
    return out


@router.get("/beneficiaries", summary="Beneficiaries in scope with search and filters; format=csv downloads the list")
def list_beneficiaries(q: str | None = None, status: str | None = None, ben_type: str | None = Query(None, alias="type", pattern="^(HHC|HR)$"), facility: str | None = None, district: str | None = None,
                       state: str | None = None, date_from: date | None = Query(None, alias="from"), date_to: date | None = Query(None, alias="to"),
                       page: int = Query(1, ge=1, le=100000), size: int = Query(25, ge=1, le=200), format: str | None = Query(None, pattern="^csv$"),
                       caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    b = m.Beneficiary
    query = scoped(db, caller).order_by(b.enrolled_on.desc(), b.beneficiary_id.desc())
    if q: query = query.where(or_(b.name.contains(q), b.beneficiary_id.contains(q), b.mobile.contains(q)))
    if status: query = query.where(b.status == status)
    if ben_type: query = query.where(b.ben_type == ben_type)
    if facility: query = query.where(b.facility_id == facility)
    if district or state:
        query = query.join(m.Facility, m.Facility.facility_id == b.facility_id).join(m.District, m.District.district_id == m.Facility.district_id)
        if district: query = query.where(m.District.district_id == district)
        if state: query = query.where(m.District.state_id == state)
    if date_from: query = query.where(b.enrolled_on >= date_from)
    if date_to: query = query.where(b.enrolled_on <= date_to)
    if format == "csv":
        rows = [ben_out(db, r, full=True) for r in db.scalars(query.limit(20000))]
        audit(db, caller, "Export", f"Exported {len(rows)} beneficiaries to CSV"); db.commit()
        return csv_response("beneficiaries.csv", ["Beneficiary ID", "Name", "Age", "Gender", "Mobile", "WhatsApp number", "Language", "Type", "Index patient", "Index Ni-kshay ID", "Own Ni-kshay ID", "Facility", "Registered on", "Status"],
                            [[r["beneficiary_id"], r["name"], r["age"], r["gender"], r["mobile"], r["whatsapp_no"], r["language"], TYPE_LABEL[r["ben_type"]], (r["index_patient"] or {}).get("name"),
                              (r["index_patient"] or {}).get("nikshay_id"), r["own_nikshay_id"], r["facility_name"], r["enrolled_on"].isoformat(), r["status"]] for r in rows])
    return paged(db, query, page, size, lambda r: ben_out(db, r[0]))


@router.post("/beneficiaries", status_code=201, summary="Register a beneficiary with consent")
def register(body: BeneficiaryIn, caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    fac = db.get(m.Facility, body.facility_id)
    if not fac:
        raise Problem(404, "Facility not found.", "not_found")
    check_facility(db, caller, body.facility_id)
    if not fac.is_active:
        raise Problem(409, f"{fac.name} is switched off. Choose another facility.", "facility_inactive")
    # "WhatsApp is on another number" must really be another number. When it is the same one, the form sends no WhatsApp number at all.
    if body.has_whatsapp and body.whatsapp_no and body.whatsapp_no == body.mobile:
        raise Problem(422, "The WhatsApp number is the same as the contact's mobile number. Enter a different WhatsApp number, or choose \"Yes – same number\".", "whatsapp_same_as_mobile")
    name = " ".join(body.name.split())
    if db.scalar(select(m.Beneficiary.beneficiary_id).where(m.Beneficiary.name == name, m.Beneficiary.mobile == body.mobile, m.Beneficiary.ben_type == body.ben_type)):
        raise Problem(409, f"{name} is already registered as a {TYPE_NOUN[body.ben_type]} with this mobile number.", "duplicate_beneficiary")
    found = db.scalars(select(m.RiskCondition.condition_id).where(m.RiskCondition.condition_id.in_(body.condition_ids))).all() if body.condition_ids else []
    if len(found) != len(set(body.condition_ids)):
        raise Problem(404, "One of the conditions was not found.", "not_found")
    index = None
    if body.index_patient:
        index = db.scalar(select(m.IndexPatient).where(m.IndexPatient.nikshay_id == body.index_patient.nikshay_id))
        if not index:
            index = m.IndexPatient(nikshay_id=body.index_patient.nikshay_id, name=body.index_patient.name, facility_id=body.facility_id)
            db.add(index); db.flush()
    b = m.Beneficiary(beneficiary_id=next_id(db, m.Beneficiary.beneficiary_id, "BEN-"), facility_id=body.facility_id, index_patient_id=index.index_patient_id if index else None,
                      registered_by=caller.user.user_id, name=name, age=body.age, gender=body.gender, mobile=body.mobile, whatsapp_no=(body.whatsapp_no or body.mobile) if body.has_whatsapp else None, language=body.language,
                      ben_type=body.ben_type, relation_to_index=body.relation_to_index, own_nikshay_id=body.own_nikshay_id, symptoms=body.symptoms, address=body.address, test_location=body.test_location, enrolled_on=local_today())
    db.add(b); db.flush()
    db.add_all(m.BeneficiaryCondition(beneficiary_id=b.beneficiary_id, condition_id=c) for c in set(body.condition_ids))
    db.add(m.Consent(beneficiary_id=b.beneficiary_id, given_by=body.consent_by, guardian_name=(body.guardian_name or "").strip() or None, consent_text_version=CONSENT_VERSION,
                     given_at=utcnow(), recorded_by=caller.user.user_id))
    db.flush()
    queue_message(db, "welcome", b, {"name": b.name, "facility": fac.name}, "beneficiary", b.beneficiary_id)
    audit(db, caller, "Registration", f"Registered {b.name} ({TYPE_LABEL[b.ben_type]})", "beneficiary", b.beneficiary_id); db.commit()
    return ben_out(db, b, full=True)


@router.get("/beneficiaries/{beneficiary_id}", summary="Beneficiary profile")
def profile(beneficiary_id: str, caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    return ben_out(db, get_ben(db, caller, beneficiary_id), full=True)


@router.patch("/beneficiaries/{beneficiary_id}", summary="Change a beneficiary's details")
def change(beneficiary_id: str, body: BeneficiaryPatch, caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    b = get_ben(db, caller, beneficiary_id)
    data = body.model_dump(exclude_unset=True, exclude_none=True)
    if "status" in data and data["status"] not in m.BEN_STATUS:
        raise Problem(422, "Unknown status.", "invalid_input")
    if "address" in data: data["address"] = clean_text(data["address"], 200)
    if {"address", "test_location"} & set(data) and data.get("test_location", b.test_location) == "Home" and len(data.get("address", b.address) or "") < MIN_ADDRESS:
        raise Problem(422, "Enter the full address for the home visit (at least 10 characters).", "home_address_required")
    name, mobile = " ".join(data.get("name", b.name).split()), data.get("mobile", b.mobile)
    if (name, mobile) != (b.name, b.mobile) and db.scalar(select(m.Beneficiary.beneficiary_id).where(m.Beneficiary.name == name, m.Beneficiary.mobile == mobile, m.Beneficiary.ben_type == b.ben_type, m.Beneficiary.beneficiary_id != b.beneficiary_id)):
        raise Problem(409, f"{name} is already registered as a {TYPE_NOUN[b.ben_type]} with this mobile number.", "duplicate_beneficiary")
    if link := data.pop("index_patient", None):
        if b.ben_type != "HHC": raise Problem(409, "An index patient is recorded only for a household contact.", "not_a_contact")
        index = db.scalar(select(m.IndexPatient).where(m.IndexPatient.nikshay_id == link["nikshay_id"]))
        if not index:
            index = m.IndexPatient(nikshay_id=link["nikshay_id"], name=link["name"], facility_id=b.facility_id); db.add(index); db.flush()
        b.index_patient_id = index.index_patient_id
        data["index patient"] = None
    for k, v in data.items():
        if k != "index patient": setattr(b, k, name if k == "name" else v)
    audit(db, caller, "Registration", f"Changed details of {b.name}: {', '.join(data)}", "beneficiary", b.beneficiary_id); db.commit()
    return ben_out(db, b, full=True)


@router.get("/beneficiaries/{beneficiary_id}/timeline", summary="Everything recorded for a beneficiary, newest first")
def timeline(beneficiary_id: str, caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    b = get_ben(db, caller, beneficiary_id)
    events = [{"at": b.created_at, "kind": "registration", "text": f"Registered at {db.get(m.Facility, b.facility_id).name}", "ref_id": b.beneficiary_id}]
    for v in db.scalars(select(m.Voucher).where(m.Voucher.beneficiary_id == b.beneficiary_id)):
        events.append({"at": v.created_at, "kind": "voucher", "text": f"{v.test_id} voucher issued for {db.get(m.Lab, v.lab_id).name}", "ref_id": v.voucher_id})
        r = db.scalar(select(m.LabResult).where(m.LabResult.voucher_id == v.voucher_id))
        if r:
            label = db.get(m.TestResultOption, r.option_id).label if r.option_id else None
            events.append({"at": r.updated_at, "kind": "result", "text": f"{v.test_id}: {label or 'test done, report pending'} ({r.status})", "ref_id": v.voucher_id})
    for t in db.scalars(select(m.TptCourse).where(m.TptCourse.beneficiary_id == b.beneficiary_id)):
        events.append({"at": t.created_at, "kind": "tpt", "text": f"TPT {t.regimen_id} from {t.start_date.isoformat()} ({t.status})", "ref_id": str(t.course_id)})
    for c in db.scalars(select(m.Teleconsult).where(m.Teleconsult.beneficiary_id == b.beneficiary_id)):
        events.append({"at": c.scheduled_at or c.created_at, "kind": "consult", "text": f"Teleconsultation: {c.reason} ({c.status})", "ref_id": c.consult_id})
    for c in db.scalars(select(m.CallLog).where(m.CallLog.beneficiary_id == b.beneficiary_id)):
        events.append({"at": c.started_at, "kind": "call", "text": f"Call by {c.caller_name}: {c.outcome}", "ref_id": c.call_id})
    return sorted(events, key=lambda e: e["at"], reverse=True)
