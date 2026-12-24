"""Requests from the TB Shield lab app are signed by the phone.

At first sign-in the app makes an Ed25519 key pair; the private key stays in the phone's secure storage and the
public key is registered here. Every /lab request then carries:

    X-Device-Id   the registered device id
    X-Timestamp   seconds since 1970 (UTC), within 5 minutes of the server
    X-Nonce       a fresh random value for every request (16+ characters); each is accepted once
    X-Signature   base64 Ed25519 signature of:  METHOD \n PATH?QUERY \n TIMESTAMP \n NONCE \n SHA-256(body) in hex

A token copied off the phone is therefore not enough to call the API: the caller also needs the phone's private key.
"""
import base64
import hashlib
import re
import time
from datetime import timedelta

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import load_der_public_key
from fastapi import Depends, Request
from sqlalchemy import delete
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import models as m
from .config import settings
from .db import get_db
from .deps import LAB, Caller, lab_user, signed_in
from .errors import Problem
from .security import utcnow

MAX_SKEW_SECONDS = 300
_swept = 0.0                      # when old one-time numbers were last removed


def parse_public_key(b64: str) -> Ed25519PublicKey | ec.EllipticCurvePublicKey:
    """Two kinds are accepted: ECDSA P-256 as X.509 SubjectPublicKeyInfo (app 1.3.0 on: made and kept in the phone's key store),
    and a raw 32-byte Ed25519 key (earlier app versions)."""
    try:
        raw = base64.b64decode(b64, validate=True)
        if len(raw) == 32: return Ed25519PublicKey.from_public_bytes(raw)
        key = load_der_public_key(raw) if len(raw) <= 200 else None
        if not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(key.curve, ec.SECP256R1): raise ValueError
        return key
    except Exception:
        raise Problem(422, "The device key is not a valid public key.", "bad_device_key")


def verify(key, signature: bytes, text: bytes) -> None:
    """Raises InvalidSignature if the phone did not sign exactly this text."""
    if isinstance(key, Ed25519PublicKey): key.verify(signature, text)
    else: key.verify(signature, text, ec.ECDSA(hashes.SHA256()))


def signing_text(method: str, path_and_query: str, timestamp: str, nonce: str, body: bytes) -> bytes:
    return f"{method.upper()}\n{path_and_query}\n{timestamp}\n{nonce}\n{hashlib.sha256(body).hexdigest()}".encode()


def version_ok(said: str) -> bool:
    """True if no minimum is set, or the app says it is at least that version (numbers compared part by part)."""
    need = settings.lab_min_app_version
    if not need: return True
    if not re.fullmatch(r"\d{1,4}(\.\d{1,4}){1,2}", said or ""): return False
    part = lambda v: [int(x) for x in v.split(".")] + [0] * (3 - len(v.split(".")))  # noqa: E731
    return part(said) >= part(need)


def current_app(request: Request) -> None:
    """An app older than the minimum is told to update. It is asked on sign-in too, so an old app cannot even start a session."""
    if not version_ok(request.headers.get("x-app-version", "")):
        raise Problem(426, "This version of the TB Shield app is too old. Please install the new version.", "app_update_required")


async def lab_device(request: Request, caller: Caller = Depends(lab_user), db: Session = Depends(get_db)) -> Caller:
    """A signed-in Lab User calling from their registered phone."""
    current_app(request)
    device_id, ts, sig, nonce = (request.headers.get(h, "") for h in ("x-device-id", "x-timestamp", "x-signature", "x-nonce"))
    refuse = Problem(401, "This phone is not registered for your account. Sign in again.", "device_not_verified")
    if not (device_id and ts and sig) or not (16 <= len(nonce) <= 64) or not ts.isdigit() or len(ts) > 12 or abs(time.time() - int(ts)) > MAX_SKEW_SECONDS:
        raise refuse
    device = db.get(m.Device, device_id)
    session = db.get(m.AuthSession, caller.session_id)
    if not device or device.revoked_at or device.user_id != caller.user.user_id or session.device_id != device_id:
        raise refuse
    # exactly as the phone sent it (not decoded), so an encoded character or a trailing "?" does not break a valid signature
    raw = request.scope.get("raw_path") or request.url.path.encode()
    query = request.scope.get("query_string", b"")
    path = settings.public_prefix + raw.decode("latin-1") + ("?" + query.decode("latin-1") if query or str(request.url).endswith("?") else "")
    try:
        verify(parse_public_key(device.public_key), base64.b64decode(sig), signing_text(request.method, path, ts, nonce, await request.body()))
    except (InvalidSignature, ValueError, Problem):
        raise refuse
    # Each nonce is accepted once: a captured request sent again inside the time window is refused. They are kept in the database,
    # so this also holds after a restart and with more than one process.
    global _swept
    now = utcnow()
    if time.time() - _swept > 60:
        _swept = time.time()
        db.execute(delete(m.DeviceNonce).where(m.DeviceNonce.seen_at < now - timedelta(seconds=2 * MAX_SKEW_SECONDS)))
    try:
        with db.begin_nested():
            db.add(m.DeviceNonce(device_id=device_id, nonce=nonce, seen_at=now))
    except IntegrityError:
        raise Problem(401, "This request was already received.", "replayed")
    device.last_seen_at = utcnow()
    db.commit()            # saved now, so it also counts for a request that only reads (those never save anything themselves)
    return caller


async def lab_actor(request: Request, caller: Caller = Depends(signed_in), db: Session = Depends(get_db)) -> Caller:
    """Lab User via Web MIS Lab Portal (cookie + CSRF) or registered mobile Lab app (device-signed)."""
    if caller.role != LAB or not caller.user.lab_id:
        raise Problem(403, "This is available only to Lab Users.", "wrong_app")
    if caller.audience == "web":
        return caller
    return await lab_device(request, caller=caller, db=db)
