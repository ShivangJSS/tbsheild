"""Sign-in with username and password. Web MIS gets HttpOnly cookies + a CSRF value; the lab app gets tokens in the reply."""
import re
import secrets
import uuid
from datetime import timedelta

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from .. import models as m
from ..config import settings
from ..db import get_db
from ..deps import ACCESS_COOKIE, CSRF_COOKIE, LAB, REFRESH_COOKIE, Caller, _caller, any_caller, client_ip
from ..errors import Problem
from ..security import (ACCESS_MINUTES, LOCK_MINUTES, MAX_FAILED, REFRESH_DAYS_LAB, REFRESH_DAYS_WEB, hash_password, local_today, make_access_token, new_refresh_token,
                        password_problem, token_hash, utcnow, verify_password)
from ..services.common import audit

router = APIRouter(prefix="/auth", tags=["Sign-in"])
BAD_LOGIN = "The username or password is not correct."
REFRESH_GRACE_SECONDS = 60      # a reply lost on a bad connection is usually followed by some seconds without signal


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=40)
    password: str = Field(min_length=1, max_length=200)
    app: str = Field("Web MIS", pattern="^(Web MIS|Lab app)$")


class RefreshIn(BaseModel):
    refresh_token: str | None = None   # lab app sends it here; the web MIS sends it as a cookie


class PasswordIn(BaseModel):
    current_password: str = Field(max_length=200)
    new_password: str = Field(max_length=200)


def user_out(db: Session, u: m.AppUser, role: str) -> dict:
    state = db.get(m.State, u.scope_state_id) if u.scope_state_id else None
    district = db.get(m.District, u.scope_district_id) if u.scope_district_id else None
    lab = db.get(m.Lab, u.lab_id) if u.lab_id else None
    return {"user_id": u.user_id, "username": u.username, "name": u.name, "role": role, "organisation": u.organisation,
            "scope_state": {"state_id": state.state_id, "name": state.name} if state else None,
            "scope_district": {"district_id": district.district_id, "name": district.name} if district else None,
            "facility_id": u.facility_id,
            "lab": {"lab_id": lab.lab_id, "name": lab.name} if lab else None, "must_change_password": u.must_change_password}


def _issue(db: Session, response: Response, user: m.AppUser, role: str, app: str, session: m.AuthSession) -> dict:
    """New access token + rotated refresh token for this session."""
    refresh, refresh_hash = new_refresh_token()
    session.previous_token_hash, session.refresh_token_hash = session.refresh_token_hash, refresh_hash
    days = REFRESH_DAYS_WEB if app == "Web MIS" else REFRESH_DAYS_LAB
    session.expires_at = utcnow() + timedelta(days=days)
    csrf = secrets.token_urlsafe(24)
    access = make_access_token(user_id=user.user_id, role=role, app=app, session_id=session.session_id, csrf=csrf, must_change=user.must_change_password)
    out = {"user": user_out(db, user, role), "expires_in": ACCESS_MINUTES * 60}
    if app == "Web MIS":
        secure = settings.environment != "local"
        # Paths are limited to this application, so on a shared host the cookies are never sent to other sites' pages.
        base = settings.public_prefix
        # Browser-session cookies (25 Nov 2026 testing feedback): closing the browser signs the user out. The server still ends
        # the access token after 15 minutes and the session after the refresh period.
        response.set_cookie(ACCESS_COOKIE, access, httponly=True, secure=secure, samesite="strict", path=base + "/")
        response.set_cookie(REFRESH_COOKIE, refresh, httponly=True, secure=secure, samesite="strict", path=base + "/api/v1/auth")
        response.set_cookie(CSRF_COOKIE, csrf, httponly=False, secure=secure, samesite="strict", path=base + "/")
        out["csrf_token"] = csrf
    else:
        out |= {"access_token": access, "refresh_token": refresh, "token_type": "bearer"}
    return out


@router.post("/login", summary="Sign in with username and password")
def login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    ip, now = client_ip(request), utcnow()
    if body.app == "Lab app":
        from ..device_auth import current_app
        current_app(request)                 # an app that is too old is told to update before anything else
    name = body.username.strip().lower()
    user = db.scalar(select(m.AppUser).where(m.AppUser.username == name))
    role = db.get(m.Role, user.role_id).name if user else ""

    def failed(reason: str, status: int = 401, detail: str = BAD_LOGIN, code: str = "bad_login"):
        # Anyone can type anything in the username box without signing in, so only a well-formed username is written to the log.
        shown = name if re.fullmatch(r"[a-z0-9._-]{1,40}", name) else "(not a valid username)"
        audit(db, None, "Login failed", f"{reason} (username {shown})", user_name=user.name if user else shown, app=body.app, ip=ip)
        db.commit()
        raise Problem(status, detail, code)

    if user and user.locked_until and user.locked_until > now:
        failed("Account locked", 423, f"Too many wrong attempts. Try again after {LOCK_MINUTES} minutes or ask an administrator.", "locked")
    if not verify_password(body.password, user.password_hash if user else None):
        if user:
            user.failed_attempts += 1
            if user.failed_attempts >= MAX_FAILED:
                user.locked_until, user.failed_attempts = now + timedelta(minutes=LOCK_MINUTES), 0
        failed("Wrong password" if user else "Unknown username")
    if user.status == "Inactive":
        failed("Inactive account")
    # only Lab Users may sign into the mobile Lab app; Lab Users may also sign into the Web MIS Lab Portal
    if body.app == "Lab app" and role != LAB:
        failed("Wrong application for this role", 403, "This account cannot sign in here." , "wrong_app")

    user.failed_attempts, user.locked_until, user.last_login_at = 0, None, now
    if user.status == "Invited":
        user.status = "Active"
    session = m.AuthSession(session_id=str(uuid.uuid4()), user_id=user.user_id, app=body.app, refresh_token_hash=token_hash(secrets.token_urlsafe(16)), ip_address=ip,   # replaced by _issue() just below
                            user_agent=(request.headers.get("user-agent") or "")[:200], expires_at=now)
    out = _issue(db, response, user, role, body.app, session)
    db.add(session)
    db.add(m.ActivityLog(user_id=user.user_id, user_name=user.name, role_name=role, app=body.app, ip_address=ip, action="Login", detail="Signed in"))
    db.commit()
    return out


@router.post("/refresh", summary="Get a new access token")
def refresh(request: Request, response: Response, body: RefreshIn | None = None, db: Session = Depends(get_db)):
    token = (body.refresh_token if body else None) or request.cookies.get(REFRESH_COOKIE)
    if not token:
        raise Problem(401, "Please sign in.", "not_signed_in")
    h, now = token_hash(token), utcnow()
    session = db.scalar(select(m.AuthSession).where(m.AuthSession.refresh_token_hash == h))
    if not session:
        stolen = db.scalar(select(m.AuthSession).where(m.AuthSession.previous_token_hash == h))
        # The token replaced a moment ago is accepted once more: the reply carrying the new one may never have arrived
        # (weak signal), or two requests refreshed at the same instant. After the grace period, an old token means it was copied.
        if stolen and not stolen.revoked_at:
            days = REFRESH_DAYS_WEB if stolen.app == "Web MIS" else REFRESH_DAYS_LAB
            rotated_at = stolen.expires_at - timedelta(days=days)
            if REFRESH_GRACE_SECONDS > 0 and now - rotated_at <= timedelta(seconds=REFRESH_GRACE_SECONDS):
                user = db.get(m.AppUser, stolen.user_id)
                if user.status != "Inactive":
                    keep = stolen.previous_token_hash
                    out = _issue(db, response, user, db.get(m.Role, user.role_id).name, stolen.app, stolen)
                    stolen.previous_token_hash = keep       # the grace covers the same old token, not a chain of them
                    db.commit()
                    return out
        if stolen and not stolen.revoked_at:
            stolen.revoked_at = now
            db.add(m.ActivityLog(user_id=stolen.user_id, app=stolen.app, ip_address=client_ip(request), action="Login failed", detail="Old refresh token reused; session ended"))
            db.commit()
        raise Problem(401, "Your session has ended. Please sign in again.", "session_ended")
    user = db.get(m.AppUser, session.user_id)
    if session.revoked_at or session.expires_at < now or user.status == "Inactive":
        raise Problem(401, "Your session has ended. Please sign in again.", "session_ended")
    out = _issue(db, response, user, db.get(m.Role, user.role_id).name, session.app, session)
    db.commit()
    return out


@router.post("/logout", status_code=204, summary="Sign out of this session")
def logout(request: Request, response: Response, db: Session = Depends(get_db)):
    """Ends the session even when the 15-minute access token has already run out: the browser still holds the refresh cookie
    (25 Nov 2026: leaving the dashboard by Back and coming forward again must not reopen it)."""
    try:
        caller = _caller(request, db)
        session_id, who = caller.session_id, caller
    except Problem:
        token = request.cookies.get(REFRESH_COOKIE) or ""
        session = db.scalar(select(m.AuthSession).where(m.AuthSession.refresh_token_hash == token_hash(token))) if token else None
        session_id, who = (session.session_id if session else None), session
    if session_id:
        db.execute(update(m.AuthSession).where(m.AuthSession.session_id == session_id, m.AuthSession.revoked_at.is_(None)).values(revoked_at=utcnow()))
        if isinstance(who, Caller):
            audit(db, who, "Logout", "Signed out")
        else:
            user = db.get(m.AppUser, who.user_id)
            audit(db, None, "Logout", "Signed out", user_name=user.name if user else None, app=who.app, ip=client_ip(request))
        db.commit()
    base = settings.public_prefix
    for name, path in ((ACCESS_COOKIE, base + "/"), (REFRESH_COOKIE, base + "/api/v1/auth"), (CSRF_COOKIE, base + "/")):
        response.delete_cookie(name, path=path)


class ForgotIn(BaseModel):
    username: str = Field(min_length=1, max_length=40)
    mobile: str = Field(min_length=1, max_length=15)


FORGOT_REPLY = ("If the username and mobile number match an account, a Super Admin has been asked to reset the password. "
                "They will give you a temporary password; you choose your own password when you next sign in.")


@router.post("/forgot-password", status_code=202, summary="Ask a Super Admin to reset a forgotten password")
def forgot_password(body: ForgotIn, request: Request, db: Session = Depends(get_db)):
    """No e-mail or SMS service is connected, so the request becomes a task for every Super Admin, who resets the password
    from Users & Roles and passes on the temporary password. The reply is the same whether or not the details match,
    so the form cannot be used to find out which usernames exist."""
    ip, name = client_ip(request), body.username.strip().lower()
    mobile = "".join(ch for ch in body.mobile if ch.isdigit())[-10:]
    user = db.scalar(select(m.AppUser).where(m.AppUser.username == name))
    shown = name if re.fullmatch(r"[a-z0-9._-]{1,40}", name) else "(not a valid username)"
    if not user or user.status == "Inactive" or not user.mobile or user.mobile != mobile:
        audit(db, None, "Password reset", f"Request did not match an account (username {shown})", user_name=shown, app="Web MIS", ip=ip)
        db.commit()
        return {"detail": FORGOT_REPLY}
    # one task is enough: every Super Admin sees every task in My Tasks
    admin_role = db.scalar(select(m.Role.role_id).where(m.Role.name == "Super Admin"))
    admin = db.scalar(select(m.AppUser.user_id).where(m.AppUser.role_id == admin_role, m.AppUser.status != "Inactive", m.AppUser.user_id != user.user_id).order_by(m.AppUser.user_id).limit(1))
    already = db.scalar(select(m.Task.task_id).where(m.Task.kind == "Password reset", m.Task.ref_type == "user", m.Task.ref_id == str(user.user_id), m.Task.status == "Open"))
    if admin and not already:
        db.add(m.Task(assigned_to=admin, kind="Password reset", title=f"Reset the password of {user.name} ({user.username}) and give them the temporary password",
                      due_on=local_today(), ref_type="user", ref_id=str(user.user_id)))
    audit(db, None, "Password reset", f"Asked for a password reset (username {user.username})", "user", str(user.user_id), user_name=user.name, app="Web MIS", ip=ip)
    db.commit()
    return {"detail": FORGOT_REPLY}


@router.get("/me", summary="Who is signed in")
def me(caller: Caller = Depends(any_caller), db: Session = Depends(get_db)):
    return user_out(db, caller.user, caller.role)


@router.post("/change-password", summary="Change your own password")
def change_password(body: PasswordIn, response: Response, caller: Caller = Depends(any_caller), db: Session = Depends(get_db)):
    user = caller.user
    if not verify_password(body.current_password, user.password_hash):
        raise Problem(400, "The current password is not correct.", "bad_password")
    if body.new_password == body.current_password:
        raise Problem(400, "The new password must be different from the current one.", "same_password")
    if why := password_problem(body.new_password, user.username):
        raise Problem(400, why, "weak_password")
    user.password_hash, user.must_change_password = hash_password(body.new_password), False
    # every other session of this user ends; this one continues with fresh tokens
    db.execute(update(m.AuthSession).where(m.AuthSession.user_id == user.user_id, m.AuthSession.session_id != caller.session_id, m.AuthSession.revoked_at.is_(None)).values(revoked_at=utcnow()))
    audit(db, caller, "User management", "Changed own password")
    out = _issue(db, response, user, caller.role, caller.app, db.get(m.AuthSession, caller.session_id))
    db.commit()
    return out
