"""Users and roles, password resets, activity log, programme settings. Super Admin only."""
import re
import secrets
from datetime import date, datetime, time

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from .. import models as m
from ..db import get_db
from ..deps import DISTRICT, LAB, PROGRAM, STATE, SUPER, Caller, district_id_in_scope, mis_user, state_id_in_scope, state_of_facility, state_of_lab, super_admin, users_manager
from ..errors import Problem
from ..security import hash_password, utcnow
from ..services.common import audit, csv_response, paged

router = APIRouter(tags=["Users and audit"])
USERNAME = r"^[a-z0-9._-]{3,40}$"


class UserIn(BaseModel):
    username: str = Field(pattern=USERNAME)
    name: str = Field(min_length=2, max_length=100)
    role: str = Field(pattern=f"^({SUPER}|{STATE}|{DISTRICT}|{PROGRAM}|{LAB})$")
    mobile: str | None = Field(None, pattern=r"^[6-9][0-9]{9}$")
    organisation: str | None = Field(None, max_length=80)
    scope_state_id: str | None = None
    scope_district_id: str | None = None
    facility_id: str | None = None
    lab_id: str | None = None


class UserPatch(BaseModel):
    name: str | None = Field(None, min_length=2, max_length=100)
    mobile: str | None = Field(None, pattern=r"^[6-9][0-9]{9}$")
    organisation: str | None = Field(None, max_length=80)
    scope_state_id: str | None = None
    scope_district_id: str | None = None
    facility_id: str | None = None
    lab_id: str | None = None
    status: str | None = Field(None, pattern="^(Active|Inactive)$")


def user_row(u: m.AppUser, role: str) -> dict:
    return {"user_id": u.user_id, "username": u.username, "name": u.name, "role": role, "mobile": u.mobile, "organisation": u.organisation,
            "scope_state_id": u.scope_state_id, "scope_district_id": u.scope_district_id,
            "facility_id": u.facility_id, "lab_id": u.lab_id, "status": u.status, "must_change_password": u.must_change_password,
            "locked": bool(u.locked_until and u.locked_until > utcnow()), "last_login_at": u.last_login_at}


def temp_password() -> str:
    """Random, shown once to the manager, must be changed at first sign-in."""
    return secrets.token_urlsafe(9) + "7a"


def _allowed_roles(caller: Caller) -> tuple[str, ...]:
    if caller.is_super: return (SUPER, STATE, DISTRICT, PROGRAM, LAB)
    if caller.is_state: return (DISTRICT, PROGRAM, LAB)
    if caller.is_district: return (PROGRAM, LAB)
    return ()


def _user_in_caller_scope(db: Session, caller: Caller, u: m.AppUser, role: str) -> bool:
    if caller.is_super: return True
    if role not in _allowed_roles(caller): return False
    if caller.is_state:
        st = state_id_in_scope(db, caller)
        if not st: return True
        if u.scope_state_id == st: return True
        if u.scope_district_id and (d := db.get(m.District, u.scope_district_id)) and d.state_id == st: return True
        if u.facility_id and state_of_facility(db, u.facility_id) == st: return True
        if u.lab_id and state_of_lab(db, u.lab_id) == st: return True
        return False
    if caller.is_district:
        dist = district_id_in_scope(db, caller)
        if not dist: return False
        if u.facility_id and (f := db.get(m.Facility, u.facility_id)) and f.district_id == dist: return True
        if u.lab_id and (l := db.get(m.Lab, u.lab_id)) and l.district_id == dist: return True
        return u.scope_district_id == dist
    return False


def _check_scope(db: Session, role: str, data: dict, caller: Caller) -> None:
    if role not in _allowed_roles(caller):
        raise Problem(403, f"Your role cannot create or edit {role} accounts.", "forbidden")
    for key, model, what in (("scope_state_id", m.State, "State"), ("scope_district_id", m.District, "District"), ("facility_id", m.Facility, "Facility"), ("lab_id", m.Lab, "Lab")):
        if data.get(key) and not db.get(model, data[key]):
            raise Problem(404, f"{what} not found.", "not_found")
    if caller.is_state and (st := state_id_in_scope(db, caller)):
        data["scope_state_id"] = st
    if caller.is_district and (dist := district_id_in_scope(db, caller)):
        data["scope_district_id"] = dist
        d = db.get(m.District, dist)
        if d: data["scope_state_id"] = d.state_id
    if role == STATE and not data.get("scope_state_id"):
        raise Problem(422, "A State User must belong to a state.", "state_required")
    if role == DISTRICT and not data.get("scope_district_id"):
        raise Problem(422, "A District User must belong to a district.", "district_required")
    if role == PROGRAM:
        if not data.get("scope_district_id"):
            raise Problem(422, "Select a district for the Program User (TBCC).", "district_required")
        if not data.get("facility_id"):
            raise Problem(422, "Select a health facility for the Program User (TBCC).", "facility_required")
    if data.get("scope_district_id"):
        d = db.get(m.District, data["scope_district_id"])
        if d:
            if data.get("scope_state_id") and d.state_id != data["scope_state_id"]:
                raise Problem(422, "Choose a district in the user's state.", "district_other_state")
            data["scope_state_id"] = d.state_id
    if data.get("facility_id") and data.get("scope_state_id") and state_of_facility(db, data["facility_id"]) != data["scope_state_id"]:
        raise Problem(422, "Choose a clinic in the user's state.", "facility_other_state")
    if data.get("facility_id") and data.get("scope_district_id"):
        f = db.get(m.Facility, data["facility_id"])
        if f and f.district_id != data["scope_district_id"]:
            raise Problem(422, "Choose a clinic in the user's district.", "facility_other_district")
    if data.get("lab_id") and data.get("scope_state_id") and state_of_lab(db, data["lab_id"]) != data["scope_state_id"]:
        raise Problem(422, "Choose a lab in the user's state.", "lab_other_state")
    if data.get("lab_id") and data.get("scope_district_id"):
        l = db.get(m.Lab, data["lab_id"])
        if l and l.district_id != data["scope_district_id"]:
            raise Problem(422, "Choose a lab in the user's district.", "lab_other_district")
    if role == LAB and not data.get("lab_id"):
        raise Problem(422, "A Lab User must belong to a lab.", "lab_required")
    if role != LAB and data.get("lab_id"):
        raise Problem(422, "Only a Lab User can belong to a lab.", "lab_not_allowed")


@router.get("/users", summary="Users in scope")
def users(caller: Caller = Depends(users_manager), db: Session = Depends(get_db)):
    rows = db.execute(select(m.AppUser, m.Role.name).join(m.Role, m.Role.role_id == m.AppUser.role_id).order_by(m.AppUser.user_id)).all()
    return [user_row(u, r) for u, r in rows if _user_in_caller_scope(db, caller, u, r)]


@router.post("/users", status_code=201, summary="Add a user; returns a temporary password once")
def add_user(body: UserIn, caller: Caller = Depends(users_manager), db: Session = Depends(get_db)):
    if db.scalar(select(m.AppUser.user_id).where(m.AppUser.username == body.username)):
        raise Problem(409, "This username is already taken.", "username_taken")
    if body.mobile and db.scalar(select(m.AppUser.user_id).where(m.AppUser.mobile == body.mobile)):
        raise Problem(409, "Another user already has this mobile number.", "mobile_taken")
    data = body.model_dump(exclude={"role"})
    for key in ("scope_state_id", "scope_district_id", "facility_id", "lab_id"):
        if not (data[key] or "").strip(): data[key] = None
    _check_scope(db, body.role, data, caller)
    password = temp_password()
    u = m.AppUser(**data, role_id=db.scalar(select(m.Role.role_id).where(m.Role.name == body.role)), password_hash=hash_password(password), must_change_password=True, status="Invited")
    db.add(u); db.flush()
    audit(db, caller, "User management", f"Added {body.role} {u.name} ({u.username})", "user", str(u.user_id)); db.commit()
    return user_row(u, body.role) | {"temporary_password": password}


@router.patch("/users/{user_id}", summary="Change a user or switch the account off")
def change_user(user_id: int, body: UserPatch, caller: Caller = Depends(users_manager), db: Session = Depends(get_db)):
    u = db.get(m.AppUser, user_id)
    if not u: raise Problem(404, "User not found.", "not_found")
    role = db.get(m.Role, u.role_id).name
    if not _user_in_caller_scope(db, caller, u, role):
        raise Problem(403, "You cannot edit this user.", "forbidden")
    data = body.model_dump(exclude_unset=True)
    for key in ("scope_state_id", "scope_district_id", "facility_id", "lab_id", "mobile", "organisation"):      # an empty value clears the field
        if key in data and not (data[key] or "").strip(): data[key] = None
    data = {k: v for k, v in data.items() if v is not None or k in ("scope_state_id", "scope_district_id", "facility_id", "lab_id", "mobile", "organisation")}   # name and status cannot be emptied
    if data.get("status") == "Inactive" and u.user_id == caller.user.user_id:
        raise Problem(409, "You cannot switch off your own account.", "own_account")
    if data.get("mobile") and db.scalar(select(m.AppUser.user_id).where(m.AppUser.mobile == data["mobile"], m.AppUser.user_id != user_id)):
        raise Problem(409, "Another user already has this mobile number.", "mobile_taken")
    merged = {"scope_state_id": u.scope_state_id, "scope_district_id": u.scope_district_id, "facility_id": u.facility_id, "lab_id": u.lab_id} | data
    _check_scope(db, role, merged, caller)
    for k, v in data.items(): setattr(u, k, v)
    if data.get("status") == "Inactive":   # switched off: every session ends at once
        db.execute(update(m.AuthSession).where(m.AuthSession.user_id == user_id, m.AuthSession.revoked_at.is_(None)).values(revoked_at=utcnow()))
    audit(db, caller, "User management", f"Changed user {u.name}" + (f" (status {data['status']})" if "status" in data else ""), "user", str(user_id)); db.commit()
    return user_row(u, role)


@router.post("/users/{user_id}/reset-password", summary="Set a temporary password; returns it once")
def reset_password(user_id: int, caller: Caller = Depends(users_manager), db: Session = Depends(get_db)):
    u = db.get(m.AppUser, user_id)
    if not u: raise Problem(404, "User not found.", "not_found")
    role = db.get(m.Role, u.role_id).name
    if not _user_in_caller_scope(db, caller, u, role):
        raise Problem(403, "You cannot reset this user's password.", "forbidden")
    password = temp_password()
    u.password_hash, u.must_change_password, u.failed_attempts, u.locked_until = hash_password(password), True, 0, None
    db.execute(update(m.AuthSession).where(m.AuthSession.user_id == user_id, m.AuthSession.revoked_at.is_(None)).values(revoked_at=utcnow()))
    db.add(m.PasswordReset(user_id=user_id, issued_by=caller.user.user_id))
    # a "forgot password" request for this user is now dealt with, for every Super Admin who was asked
    db.execute(update(m.Task).where(m.Task.kind == "Password reset", m.Task.ref_type == "user", m.Task.ref_id == str(user_id), m.Task.status == "Open").values(status="Done"))
    audit(db, caller, "User management", f"Reset password of {u.name}", "user", str(user_id)); db.commit()
    return {"user_id": user_id, "username": u.username, "temporary_password": password}


# ---------------------------------------------------------------- activity log
@router.get("/activity", summary="Activity log with filters; format=csv downloads it")
def activity(q: str | None = None, app: str | None = None, action: str | None = None, user: str | None = None, date_from: date | None = Query(None, alias="from"), date_to: date | None = Query(None, alias="to"),
             page: int = Query(1, ge=1, le=100000), size: int = Query(50, ge=1, le=200), format: str | None = Query(None, pattern="^csv$"),
             caller: Caller = Depends(super_admin), db: Session = Depends(get_db)):
    a = m.ActivityLog
    query = select(a).order_by(a.at.desc(), a.activity_id.desc())
    if q: query = query.where(or_(a.detail.contains(q), a.user_name.contains(q), a.ref_id.contains(q)))
    if app: query = query.where(a.app == app)
    if action: query = query.where(a.action == action)
    if user: query = query.where(a.user_name == user)
    if date_from: query = query.where(a.at >= datetime.combine(date_from, time.min))
    if date_to: query = query.where(a.at <= datetime.combine(date_to, time.max))
    row = lambda r: {"activity_id": r[0].activity_id, "at": r[0].at, "user": r[0].user_name, "role": r[0].role_name, "app": r[0].app, "ip_address": r[0].ip_address,  # noqa: E731
                     "action": r[0].action, "detail": r[0].detail, "ref_type": r[0].ref_type, "ref_id": r[0].ref_id}
    if format == "csv":
        rows = [row(r) for r in db.execute(query.limit(20000)).all()]
        audit(db, caller, "Export", f"Exported {len(rows)} activity entries to CSV"); db.commit()
        return csv_response("activity-log.csv", ["Date and time (UTC)", "User", "Role", "Application", "IP address", "Action", "Details", "Reference"],
                            [[r["at"].isoformat(sep=" "), r["user"], r["role"], r["app"], r["ip_address"], r["action"], r["detail"], r["ref_id"]] for r in rows])
    return paged(db, query, page, size, row)


# ---------------------------------------------------------------- settings
class SettingsIn(BaseModel):
    values: dict[str, str | int | bool]


MAX_TEST_NUMBERS = 15       # the value column holds 200 characters
ADMIN_ONLY = {"whatsappTestNumbers"}      # phone numbers: not shown to other staff


@router.get("/settings", summary="Programme settings")
def settings_get(caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    return {s.setting_key: s.value for s in db.scalars(select(m.Setting)) if caller.is_super or s.setting_key not in ADMIN_ONLY}


@router.put("/settings", summary="Change programme settings")
def settings_put(body: SettingsIn, caller: Caller = Depends(super_admin), db: Session = Depends(get_db)):
    known = {s.setting_key: s for s in db.scalars(select(m.Setting))}
    unknown = [k for k in body.values if k not in known]
    if unknown:
        raise Problem(422, f"Unknown setting: {', '.join(unknown)}.", "unknown_setting")
    for k, v in body.values.items():
        value = ("true" if v else "false") if isinstance(v, bool) else str(v)
        if k == "voucherValidityDays" and not (value.isdigit() and 1 <= int(value) <= 90):
            raise Problem(422, "Voucher validity must be 1 to 90 days.", "invalid_setting")
        if (limit := {"repeatReminderHours": 12, "checkInDays": 90}.get(k)) and not (value.isascii() and value.isdigit() and int(value) <= limit):
            raise Problem(422, f"Enter a number from 0 (off) to {limit}.", "invalid_setting")
        if k == "homeVisitLabs" and len(value) > 200: raise Problem(422, "The list of home-visit labs is too long (200 characters at most).", "invalid_setting")
        if k == "whatsappOpenFrom":         # on: from this moment. Switching it on again keeps the first moment
            value = (known[k].value or utcnow().isoformat(timespec="seconds")) if value.lower() not in ("", "false", "0") else ""
        if k == "whatsappTestNumbers":
            numbers = list(dict.fromkeys(n for n in re.split(r"[\s,;]+", value.strip('"')) if n))
            if any(not re.fullmatch(r"[6-9][0-9]{9}", n) for n in numbers) or len(numbers) > MAX_TEST_NUMBERS:
                raise Problem(422, f"Enter 10-digit mobile numbers separated by commas, {MAX_TEST_NUMBERS} at most.", "invalid_setting")
            value = ", ".join(numbers)
        known[k].value, known[k].updated_by = value[:200], caller.user.user_id
    audit(db, caller, "Settings", f"Changed settings: {', '.join(body.values)}"); db.commit()
    return {s.setting_key: s.value for s in known.values()}
