"""Who is calling, and what they may see."""
from dataclasses import dataclass

from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models as m
from .db import get_db
from .errors import Problem
from .security import read_access_token

ACCESS_COOKIE, REFRESH_COOKIE, CSRF_COOKIE = "tbs_access", "tbs_refresh", "tbs_csrf"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
SUPER, STATE, DISTRICT, PROGRAM, LAB = "Super Admin", "State User", "District User", "Program User", "Lab User"
WEB_ROLES = (SUPER, STATE, DISTRICT, PROGRAM)


@dataclass
class Caller:
    user: m.AppUser
    role: str
    audience: str        # "web" or "lab"
    session_id: str
    must_change_password: bool
    ip: str

    @property
    def app(self) -> str:
        return "Web MIS" if self.audience == "web" else "Lab app"

    @property
    def is_super(self) -> bool:
        return self.role == SUPER

    @property
    def is_state(self) -> bool:
        return self.role == STATE

    @property
    def is_district(self) -> bool:
        return self.role == DISTRICT

    @property
    def is_program(self) -> bool:
        return self.role == PROGRAM

    @property
    def can_manage_users(self) -> bool:
        return self.role in (SUPER, STATE, DISTRICT)

    @property
    def can_manage_masters(self) -> bool:
        return self.role in (SUPER, STATE, DISTRICT)

    @property
    def can_reopen_tpt(self) -> bool:
        return self.role in (SUPER, STATE, DISTRICT)

    @property
    def can_tpt_care(self) -> bool:
        return self.role in (STATE, DISTRICT, PROGRAM)

    @property
    def can_manage_vouchers(self) -> bool:
        return self.role in (DISTRICT, PROGRAM)


def client_ip(request: Request) -> str:
    from .hardening import client_ip as resolve
    return resolve((request.client.host, 0) if request.client else None, {k.lower(): v for k, v in request.headers.items()})


def _caller(request: Request, db: Session) -> Caller:
    header = request.headers.get("authorization", "")
    from_cookie = False
    token = header[7:] if header.lower().startswith("bearer ") else None
    if not token:
        token, from_cookie = request.cookies.get(ACCESS_COOKIE), True
    claims = read_access_token(token) if token else None
    if not claims:
        raise Problem(401, "Please sign in.", "not_signed_in")
    # A browser sends cookies by itself, so a request that changes data must also carry the CSRF value in a header.
    if from_cookie and request.method not in SAFE_METHODS and request.headers.get("x-csrf-token") != claims.get("csrf"):
        raise Problem(403, "This request could not be verified. Reload the page and try again.", "csrf")
    session = db.get(m.AuthSession, claims["sid"])
    user = db.get(m.AppUser, int(claims["sub"]))
    if not session or session.revoked_at or not user or user.status == "Inactive":
        raise Problem(401, "Your session has ended. Please sign in again.", "session_ended")
    return Caller(user=user, role=claims["role"], audience=claims["aud"], session_id=claims["sid"], must_change_password=bool(claims.get("pwd")), ip=client_ip(request))


def any_caller(request: Request, db: Session = Depends(get_db)) -> Caller:
    """Signed in; allowed even while a password change is still due (sign-in endpoints only)."""
    return _caller(request, db)


def signed_in(caller: Caller = Depends(any_caller)) -> Caller:
    if caller.must_change_password:
        raise Problem(403, "Change your password before continuing.", "password_change_required")
    return caller


def mis_user(caller: Caller = Depends(signed_in)) -> Caller:
    """Web MIS users: Super Admin, State User, District User, and Program User."""
    if caller.audience != "web" or caller.role not in WEB_ROLES:
        raise Problem(403, "This is available only in the web MIS.", "wrong_app")
    return caller


def super_admin(caller: Caller = Depends(mis_user)) -> Caller:
    if not caller.is_super:
        raise Problem(403, "Only a Super Admin can do this.", "super_admin_only")
    return caller


def users_manager(caller: Caller = Depends(mis_user)) -> Caller:
    if not caller.can_manage_users:
        raise Problem(403, "Only Super Admin, State User, or District User can manage users.", "forbidden")
    return caller


def masters_manager(caller: Caller = Depends(mis_user)) -> Caller:
    if not caller.can_manage_masters:
        raise Problem(403, "Only Super Admin, State User, or District User can change master tables.", "forbidden")
    return caller


def lab_user(caller: Caller = Depends(signed_in)) -> Caller:
    """TB Shield lab app only. A web token never works here, and a lab token never works on MIS endpoints."""
    if caller.audience != "lab" or caller.role != LAB or not caller.user.lab_id:
        raise Problem(403, "This is available only in the TB Shield lab app.", "wrong_app")
    return caller


def lab_portal_user(caller: Caller = Depends(signed_in)) -> Caller:
    """Lab User on the Web MIS Lab Portal or the TB Shield lab app (never non-Lab roles)."""
    if caller.role != LAB or not caller.user.lab_id:
        raise Problem(403, "This is available only to Lab Users.", "wrong_app")
    return caller


# ---------------------------------------------------------------- scope
def state_id_in_scope(db: Session, caller: Caller) -> str | None:
    if caller.is_super:
        return None
    if caller.is_district and caller.user.scope_district_id:
        d = db.get(m.District, caller.user.scope_district_id)
        return d.state_id if d else caller.user.scope_state_id
    if caller.is_program and caller.user.facility_id:
        f = db.get(m.Facility, caller.user.facility_id)
        if f:
            d = db.get(m.District, f.district_id)
            return d.state_id if d else caller.user.scope_state_id
    return caller.user.scope_state_id


def district_id_in_scope(db: Session, caller: Caller) -> str | None:
    if caller.is_district:
        return caller.user.scope_district_id
    if caller.is_program and caller.user.facility_id:
        f = db.get(m.Facility, caller.user.facility_id)
        return f.district_id if f else None
    return None


def facility_ids_in_scope(db: Session, caller: Caller) -> list[str] | None:
    """None = every facility (Super Admin only). Otherwise the facilities in the caller's facility, district, or state."""
    if caller.is_super:
        return None
    if caller.is_program:
        if caller.user.facility_id:
            return [caller.user.facility_id]
        if caller.user.scope_district_id:
            return list(db.scalars(select(m.Facility.facility_id).where(m.Facility.district_id == caller.user.scope_district_id)))
        if caller.user.scope_state_id:
            return list(db.scalars(select(m.Facility.facility_id).join(m.District, m.District.district_id == m.Facility.district_id).where(m.District.state_id == caller.user.scope_state_id)))
        return []
    if caller.is_district:
        if caller.user.scope_district_id:
            return list(db.scalars(select(m.Facility.facility_id).where(m.Facility.district_id == caller.user.scope_district_id)))
        return []
    if caller.is_state:
        if caller.user.scope_state_id:
            return list(db.scalars(select(m.Facility.facility_id).join(m.District, m.District.district_id == m.Facility.district_id).where(m.District.state_id == caller.user.scope_state_id)))
        return []
    return []


def check_facility(db: Session, caller: Caller, facility_id: str) -> None:
    allowed = facility_ids_in_scope(db, caller)
    if allowed is not None and facility_id not in allowed:
        raise Problem(404, "Not found.", "not_found")   # outside the caller's state: answer as if it does not exist


def state_of_facility(db: Session, facility_id: str) -> str:
    return db.scalar(select(m.District.state_id).join(m.Facility, m.Facility.district_id == m.District.district_id).where(m.Facility.facility_id == facility_id))


def state_of_lab(db: Session, lab_id: str) -> str:
    return db.scalar(select(m.District.state_id).join(m.Lab, m.Lab.district_id == m.District.district_id).where(m.Lab.lab_id == lab_id))
