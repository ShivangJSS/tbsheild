"""Passwords (Argon2id), access tokens (JWT, 15 minutes) and refresh tokens (random, stored only as a hash)."""
import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import Argon2Error, InvalidHashError, VerifyMismatchError

from .config import settings

ACCESS_MINUTES = 15
REFRESH_DAYS_WEB = 1       # a web session ends after a day without use
REFRESH_DAYS_LAB = 30      # the lab app stays signed in (it must also work offline)
MAX_FAILED = 5
LOCK_MINUTES = 15
MIN_PASSWORD = 10
ISSUER = "tbshield"
AUDIENCE = {"Web MIS": "web", "Lab app": "lab"}
REQUIRED_CLAIMS = ["exp", "iat", "iss", "aud", "sub", "sid", "role"]      # a token without its expiry (or any of these) is refused, whoever signed it

# Fragments found in the most commonly used passwords; a password containing one is refused.
COMMON_PARTS = ("password", "passw0rd", "123456", "qwerty", "abcdef", "111111", "letmein", "welcome", "admin", "iloveyou", "tbshield", "reach")

_hasher = PasswordHasher()  # library defaults: Argon2id, 64 MiB, 3 passes
_DUMMY = _hasher.hash("not-a-real-password")


def utcnow() -> datetime:
    """Naive UTC, matching the DATETIME columns."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def to_utc(value: datetime) -> datetime:
    """A time as a person typed it (India time unless it says otherwise) -> naive UTC for storing."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=ZoneInfo(settings.timezone))
    try:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    except (OverflowError, ValueError):
        return datetime.max if value.year > 5000 else datetime.min       # absurd dates stay absurd, so the range checks refuse them


def to_local(value: datetime | None) -> datetime | None:
    """A stored UTC time -> the programme's local time (India), for showing to people."""
    return None if value is None else value.replace(tzinfo=timezone.utc).astimezone(ZoneInfo(settings.timezone)).replace(tzinfo=None)


def local_today():
    """The programme's calendar date (India time by default). A phone in India and the server must agree on what "today" is,
    otherwise a test done just after midnight would look like a future date to a server running on UTC."""
    return datetime.now(ZoneInfo(settings.timezone)).date()


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, stored_hash: str | None) -> bool:
    """Always does the hashing work, even for an unknown user, so timing does not reveal which usernames exist."""
    try:
        return _hasher.verify(stored_hash or _DUMMY, password) and stored_hash is not None
    except (VerifyMismatchError, InvalidHashError, Argon2Error):
        return False


def password_problem(password: str, username: str = "") -> str | None:
    if len(password) < MIN_PASSWORD:
        return f"Password must be at least {MIN_PASSWORD} characters."
    if not (any(c.isalpha() for c in password) and any(c.isdigit() for c in password)):
        return "Password must have at least one letter and one number."
    if username and username.lower() in password.lower():
        return "Password must not contain the username."
    low = password.lower()
    if any(w in low for w in COMMON_PARTS) or len(set(password)) < 5:
        return "This password is too easy to guess. Choose a different one."
    return None


def new_refresh_token() -> tuple[str, str]:
    token = secrets.token_urlsafe(48)
    return token, token_hash(token)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def make_access_token(*, user_id: int, role: str, app: str, session_id: str, csrf: str, must_change: bool) -> str:
    now = datetime.now(timezone.utc)
    claims = {"iss": ISSUER, "aud": AUDIENCE[app], "sub": str(user_id), "role": role, "sid": session_id, "csrf": csrf,
              "pwd": must_change, "iat": now, "exp": now + timedelta(minutes=ACCESS_MINUTES)}
    return jwt.encode(claims, settings.jwt_secret, algorithm="HS256")


def read_access_token(token: str) -> dict | None:
    for aud in AUDIENCE.values():
        try:
            return jwt.decode(token, settings.jwt_secret, algorithms=["HS256"], audience=aud, issuer=ISSUER, options={"require": REQUIRED_CLAIMS})
        except jwt.InvalidAudienceError:
            continue
        except jwt.PyJWTError:
            return None
    return None
