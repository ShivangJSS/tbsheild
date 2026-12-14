"""Master tables: places, facilities, doctors, labs, tests, regimens."""
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import models as m
from ..db import get_db
from ..deps import Caller, check_facility, facility_ids_in_scope, mis_user, signed_in, state_of_facility, state_of_lab, super_admin
from ..errors import Problem
from ..services.common import audit, next_id

router = APIRouter(tags=["Master tables"])
MOBILE = r"^[6-9][0-9]{9}$"


def cols(row, *names) -> dict:
    return {n: getattr(row, n) for n in names}


# ---------------------------------------------------------------- reference lists
@router.get("/states", summary="States")
def states(_: Caller = Depends(signed_in), db: Session = Depends(get_db)):
    return [cols(s, "state_id", "name") for s in db.scalars(select(m.State).order_by(m.State.name))]


@router.get("/districts", summary="Districts, optionally of one state")
def districts(state: str | None = None, _: Caller = Depends(signed_in), db: Session = Depends(get_db)):
    q = select(m.District).order_by(m.District.name)
    if state: q = q.where(m.District.state_id == state)
    return [cols(d, "district_id", "state_id", "name") for d in db.scalars(q)]


class DistrictIn(BaseModel):
    state_id: str = Field(min_length=2, max_length=4)
    name: str = Field(min_length=2, max_length=60)
    district_id: str | None = Field(None, max_length=6, description="Optional short code, e.g. VNS")


@router.post("/districts", status_code=201, summary="Add a district")
def add_district(body: DistrictIn, caller: Caller = Depends(super_admin), db: Session = Depends(get_db)):
    state = _exists(db, m.State, body.state_id, "State")
    name = body.name.strip()
    if len(name) < 2:
        raise Problem(422, "District name must be at least 2 characters.", "invalid_input")
    if db.scalar(select(m.District.district_id).where(m.District.state_id == state.state_id, func.lower(m.District.name) == name.lower())):
        raise Problem(409, f"{name} already exists in {state.name}.", "duplicate_district")
    code = (body.district_id or "").strip().upper()
    if code:
        if not code.isalnum() or len(code) < 2 or len(code) > 6:
            raise Problem(422, "District code must be 2–6 letters or digits.", "invalid_input")
        if db.get(m.District, code):
            raise Problem(409, f"District code {code} is already used.", "duplicate_code")
    else:
        code = next_id(db, m.District.district_id, "D-", 3)
    row = m.District(district_id=code, state_id=state.state_id, name=name)
    db.add(row)
    audit(db, caller, "Master tables", f"Added district {name} ({code}) in {state.name}", "district", code)
    db.commit()
    return cols(row, "district_id", "state_id", "name")


@router.get("/tests", summary="Tests with their allowed results")
def tests(_: Caller = Depends(signed_in), db: Session = Depends(get_db)):
    options = {}
    for o in db.scalars(select(m.TestResultOption).order_by(m.TestResultOption.sort_order)):
        options.setdefault(o.test_id, []).append(cols(o, "option_id", "label", "is_positive"))
    return [cols(t, "test_id", "name", "short_name", "test_kind", "is_skin_test", "report_tat_days", "read_from_hours", "read_by_hours", "positive_cutoff_mm") | {"results": options.get(t.test_id, [])}
            for t in db.scalars(select(m.TestType).order_by(m.TestType.test_id))]


@router.get("/regimens", summary="TPT regimens")
def regimens(_: Caller = Depends(signed_in), db: Session = Depends(get_db)):
    return [cols(r, "regimen_id", "name", "frequency", "total_doses", "dose_interval_days", "duration_text", "completion_rule", "ltfu_rule", "target_group") for r in db.scalars(select(m.Regimen))]


@router.get("/risk-conditions", summary="High-risk conditions")
def risk_conditions(_: Caller = Depends(signed_in), db: Session = Depends(get_db)):
    return [cols(c, "condition_id", "name") for c in db.scalars(select(m.RiskCondition).order_by(m.RiskCondition.name))]


# ---------------------------------------------------------------- facilities
class FacilityIn(BaseModel):
    district_id: str
    name: str = Field(min_length=2, max_length=120)
    facility_type: str = Field(pattern="^(Apex|Satellite)$")
    coordinator_name: str | None = Field(None, max_length=100)
    coordinator_user_id: int | None = None
    client_code: str | None = Field(None, max_length=30, description="The client's own code for this clinic")


class FacilityPatch(BaseModel):
    district_id: str | None = None
    name: str | None = Field(None, min_length=2, max_length=120)
    facility_type: str | None = Field(None, pattern="^(Apex|Satellite)$")
    coordinator_name: str | None = Field(None, max_length=100)
    coordinator_user_id: int | None = None
    client_code: str | None = Field(None, max_length=30, description="An empty value removes the code")
    is_active: bool | None = None


def facility_out(f: m.Facility) -> dict:
    return cols(f, "facility_id", "district_id", "name", "facility_type", "coordinator_name", "coordinator_user_id", "client_code", "is_active")


def _check_client_code(db: Session, code: str | None, facility_id: str | None = None) -> str | None:
    code = (code or "").strip() or None
    if code and (other := db.scalar(select(m.Facility).where(m.Facility.client_code == code, m.Facility.facility_id != (facility_id or "")))):
        raise Problem(409, f"{other.name} already has the client code {code}.", "client_code_taken")
    return code


def _exists(db, model, key, what):
    row = db.get(model, key)
    if not row:
        raise Problem(404, f"{what} not found.", "not_found")
    return row


@router.get("/facilities", summary="Facilities in the caller's scope")
def facilities(state: str | None = None, district: str | None = None, caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    q = select(m.Facility).join(m.District, m.District.district_id == m.Facility.district_id).order_by(m.Facility.facility_id)
    scope = facility_ids_in_scope(db, caller)
    if scope is not None: q = q.where(m.Facility.facility_id.in_(scope))
    if state: q = q.where(m.District.state_id == state)
    if district: q = q.where(m.Facility.district_id == district)
    return [facility_out(f) for f in db.scalars(q)]


@router.post("/facilities", status_code=201, summary="Add a facility")
def add_facility(body: FacilityIn, caller: Caller = Depends(super_admin), db: Session = Depends(get_db)):
    _exists(db, m.District, body.district_id, "District")
    if body.coordinator_user_id: _exists(db, m.AppUser, body.coordinator_user_id, "User")
    data = body.model_dump() | {"client_code": _check_client_code(db, body.client_code)}
    f = m.Facility(facility_id=next_id(db, m.Facility.facility_id, "F", 2), **data)
    db.add(f); audit(db, caller, "Master tables", f"Added facility {f.name}", "facility", f.facility_id); db.commit()
    return facility_out(f)


@router.patch("/facilities/{facility_id}", summary="Change a facility")
def change_facility(facility_id: str, body: FacilityPatch, caller: Caller = Depends(super_admin), db: Session = Depends(get_db)):
    f = _exists(db, m.Facility, facility_id, "Facility")
    data = body.model_dump(exclude_unset=True, exclude_none=True)
    if data.get("district_id"): _exists(db, m.District, data["district_id"], "District")
    if data.get("coordinator_user_id"): _exists(db, m.AppUser, data["coordinator_user_id"], "User")
    if "client_code" in data: data["client_code"] = _check_client_code(db, data["client_code"], facility_id)
    for k, v in data.items(): setattr(f, k, v)
    audit(db, caller, "Master tables", f"Changed facility {f.name}", "facility", f.facility_id); db.commit()
    return facility_out(f)


@router.delete("/facilities/{facility_id}", summary="Delete a facility")
def delete_facility(facility_id: str, caller: Caller = Depends(super_admin), db: Session = Depends(get_db)):
    f = _exists(db, m.Facility, facility_id, "Facility")
    if (
        db.scalar(select(m.Doctor.doctor_id).where(m.Doctor.facility_id == facility_id).limit(1))
        or db.scalar(select(m.Beneficiary.beneficiary_id).where(m.Beneficiary.facility_id == facility_id).limit(1))
        or db.scalar(select(m.AppUser.user_id).where(m.AppUser.facility_id == facility_id).limit(1))
    ):
        raise Problem(409, f"Cannot delete {f.name} because doctors, beneficiaries, or users are linked to it. Switch Active off instead.", "facility_in_use")
    name = f.name
    db.delete(f)
    audit(db, caller, "Master tables", f"Deleted facility {name}", "facility", facility_id)
    db.commit()
    return {"deleted": True, "facility_id": facility_id}


# ---------------------------------------------------------------- doctors
class DoctorIn(BaseModel):
    facility_id: str
    name: str = Field(min_length=2, max_length=100)
    mobile: str | None = Field(None, pattern=MOBILE)
    specialty: str | None = Field(None, max_length=60)
    registration_no: str | None = Field(None, max_length=30)


class DoctorPatch(BaseModel):
    name: str | None = Field(None, min_length=2, max_length=100)
    mobile: str | None = Field(None, pattern=MOBILE)
    specialty: str | None = Field(None, max_length=60)
    registration_no: str | None = Field(None, max_length=30)
    is_active: bool | None = None


def doctor_out(d: m.Doctor) -> dict:
    return cols(d, "doctor_id", "facility_id", "name", "mobile", "specialty", "registration_no", "is_active")


@router.get("/doctors", summary="Doctors in the caller's scope")
def doctors(facility: str | None = None, caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    q = select(m.Doctor).order_by(m.Doctor.doctor_id)
    scope = facility_ids_in_scope(db, caller)
    if scope is not None: q = q.where(m.Doctor.facility_id.in_(scope))
    if facility: q = q.where(m.Doctor.facility_id == facility)
    return [doctor_out(d) for d in db.scalars(q)]


@router.post("/doctors", status_code=201, summary="Add a doctor")
def add_doctor(body: DoctorIn, caller: Caller = Depends(super_admin), db: Session = Depends(get_db)):
    f = _exists(db, m.Facility, body.facility_id, "Facility")
    if not f.is_active: raise Problem(409, f"{f.name} is switched off. Choose an active facility.", "facility_inactive")
    body.name = " ".join(body.name.split())
    if db.scalar(select(m.Doctor.doctor_id).where(m.Doctor.facility_id == f.facility_id, func.lower(m.Doctor.name) == body.name.lower())):
        raise Problem(409, f"{body.name} is already in the list for {f.name}.", "doctor_exists")
    d = m.Doctor(doctor_id=next_id(db, m.Doctor.doctor_id, "D", 2), **body.model_dump())
    db.add(d); audit(db, caller, "Master tables", f"Added doctor {d.name}", "doctor", d.doctor_id); db.commit()
    return doctor_out(d)


@router.patch("/doctors/{doctor_id}", summary="Change a doctor")
def change_doctor(doctor_id: str, body: DoctorPatch, caller: Caller = Depends(super_admin), db: Session = Depends(get_db)):
    d = _exists(db, m.Doctor, doctor_id, "Doctor")
    for k, v in body.model_dump(exclude_unset=True, exclude_none=True).items(): setattr(d, k, v)
    audit(db, caller, "Master tables", f"Changed doctor {d.name}", "doctor", d.doctor_id); db.commit()
    return doctor_out(d)


# ---------------------------------------------------------------- labs
class LabIn(BaseModel):
    district_id: str
    facility_id: str | None = None
    name: str = Field(min_length=2, max_length=120)
    lab_kind: str = Field(pattern="^(Standalone|In-house)$")
    phone: str | None = Field(None, pattern=MOBILE)
    address: str | None = Field(None, max_length=200)
    tests: list[str] = Field(min_length=1)


class LabPatch(BaseModel):
    name: str | None = Field(None, min_length=2, max_length=120)
    phone: str | None = Field(None, pattern=MOBILE)
    address: str | None = Field(None, max_length=200)
    is_active: bool | None = None


class LabTestIn(BaseModel):
    """Only what is sent is changed, so switching a test on or off never touches its home-visit setting, and the other way round."""
    doing_now: bool | None = None
    home_visit: bool | None = None

    @model_validator(mode="after")
    def something_to_change(self):
        if self.doing_now is None and self.home_visit is None:
            raise ValueError("Send doing_now or home_visit.")
        return self


def lab_out(db: Session, lab: m.Lab) -> dict:
    tests_ = db.scalars(select(m.LabTest).where(m.LabTest.lab_id == lab.lab_id).order_by(m.LabTest.test_id)).all()
    return cols(lab, "lab_id", "district_id", "facility_id", "name", "lab_kind", "phone", "address", "is_active") | {
        "tests": [{"test_id": t.test_id, "doing_now": t.doing_now, "home_visit": t.home_visit} for t in tests_]}


def labs_in_scope(db: Session, caller: Caller):
    q = select(m.Lab).join(m.District, m.District.district_id == m.Lab.district_id).order_by(m.Lab.lab_id)
    if not caller.is_super and caller.user.scope_state_id:
        q = q.where(m.District.state_id == caller.user.scope_state_id)
    return q


@router.get("/labs", summary="Labs in the caller's scope, with the tests each does")
def labs(district: str | None = None, caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    q = labs_in_scope(db, caller)
    if district: q = q.where(m.Lab.district_id == district)
    return [lab_out(db, x) for x in db.scalars(q)]


@router.get("/labs/available", summary="Labs that can take a voucher for this test now")
def labs_available(test: str, facility: str, visit_mode: str = Query("Lab", pattern="^(Lab|Home)$"), caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    """Active labs in the facility's state that are registered for the test and have it switched on. Labs in the facility's own district come first."""
    fac = _exists(db, m.Facility, facility, "Facility")
    check_facility(db, caller, facility)        # a state user asks only about facilities in their state
    state = state_of_facility(db, facility)
    q = (select(m.Lab).join(m.District, m.District.district_id == m.Lab.district_id).join(m.LabTest, m.LabTest.lab_id == m.Lab.lab_id)
         .where(m.District.state_id == state, m.Lab.is_active, m.LabTest.test_id == test, m.LabTest.doing_now))
    home = set(db.scalars(select(m.LabTest.lab_id).where(m.LabTest.test_id == test, m.LabTest.home_visit)))
    if visit_mode == "Home": q = q.where(m.Lab.lab_id.in_(home))
    found = sorted(db.scalars(q), key=lambda x: (x.district_id != fac.district_id, x.lab_id))
    return [cols(x, "lab_id", "name", "district_id", "phone", "lab_kind") | {"same_district": x.district_id == fac.district_id, "home_visit": x.lab_id in home} for x in found]


@router.post("/labs", status_code=201, summary="Add a lab with the tests it is registered for")
def add_lab(body: LabIn, caller: Caller = Depends(super_admin), db: Session = Depends(get_db)):
    _exists(db, m.District, body.district_id, "District")
    if body.facility_id: _exists(db, m.Facility, body.facility_id, "Facility")
    for t in body.tests: _exists(db, m.TestType, t, f"Test {t}")
    lab = m.Lab(lab_id=next_id(db, m.Lab.lab_id, "L", 2), **body.model_dump(exclude={"tests"}))
    db.add(lab); db.flush()
    db.add_all(m.LabTest(lab_id=lab.lab_id, test_id=t) for t in dict.fromkeys(body.tests))
    audit(db, caller, "Master tables", f"Added lab {lab.name}", "lab", lab.lab_id); db.commit()
    return lab_out(db, lab)


@router.patch("/labs/{lab_id}", summary="Change a lab")
def change_lab(lab_id: str, body: LabPatch, caller: Caller = Depends(super_admin), db: Session = Depends(get_db)):
    lab = _exists(db, m.Lab, lab_id, "Lab")
    for k, v in body.model_dump(exclude_unset=True, exclude_none=True).items(): setattr(lab, k, v)
    audit(db, caller, "Master tables", f"Changed lab {lab.name}", "lab", lab.lab_id); db.commit()
    return lab_out(db, lab)


@router.get("/labs/{lab_id}/tests", summary="Tests a lab is registered for and doing now")
def lab_tests(lab_id: str, caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    lab = db.scalar(labs_in_scope(db, caller).where(m.Lab.lab_id == lab_id))
    if not lab: raise Problem(404, "Lab not found.", "not_found")
    return lab_out(db, lab)["tests"]


@router.put("/labs/{lab_id}/tests/{test_id}", summary="For one test at a lab: switch it on or off, and say whether the lab does it at home (Super Admin)")
def set_lab_test(lab_id: str, test_id: str, body: LabTestIn, caller: Caller = Depends(super_admin), db: Session = Depends(get_db)):
    """Returns how many unused vouchers this change leaves without a lab that can do them."""
    lt = db.get(m.LabTest, (lab_id, test_id))
    if not lt:
        raise Problem(404, "This lab is not registered for this test.", "not_found")
    name = db.get(m.Lab, lab_id).name
    unused = select(m.Voucher.voucher_id).where(m.Voucher.lab_id == lab_id, m.Voucher.test_id == test_id, m.Voucher.status == "Issued")
    stranded = set()
    if body.doing_now is not None:
        lt.doing_now = body.doing_now
        audit(db, caller, "Master tables", f"{test_id} switched {'on' if body.doing_now else 'off'} at {name}", "lab", lab_id)
        if not body.doing_now: stranded |= set(db.scalars(unused))
    if body.home_visit is not None:
        lt.home_visit = body.home_visit
        audit(db, caller, "Master tables", f"{test_id} home visits switched {'on' if body.home_visit else 'off'} at {name}", "lab", lab_id)
        if not body.home_visit: stranded |= set(db.scalars(unused.where(m.Voucher.visit_mode == "Home")))
    lt.changed_by = caller.user.user_id
    db.commit()
    return {"lab_id": lab_id, "test_id": test_id, "doing_now": lt.doing_now, "home_visit": lt.home_visit, "unused_vouchers_at_this_lab": len(stranded)}
