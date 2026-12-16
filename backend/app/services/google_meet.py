"""Google Meet REST API v2: makes a meeting room for a teleconsultation.

Needs a paid Google Workspace account (free Gmail accounts are refused), the Meet REST API switched on in its
Google Cloud project, and a refresh token that a Workspace admin gave once with the scope
https://www.googleapis.com/auth/meetings.space.created. The keys stay in the server's .env, never in Git.

The room is OPEN: the doctor and the person join with the link, without being let in by a host.
So the link is shared only with the two of them (WhatsApp to the person's own number, and the doctor).
"""
import logging
import threading
import time

import httpx

from ..config import settings

log = logging.getLogger("tbshield.google_meet")
TOKEN_URL = "https://oauth2.googleapis.com/token"
SPACES_URL = "https://meet.googleapis.com/v2/spaces"
_lock = threading.Lock()
_token: dict = {"value": None, "until": 0.0}


class MeetError(Exception):
    """Google did not give a room. The message is for the server log, not for the screen."""


def is_google_meet_configured() -> bool:
    return bool(settings.meet_connected and settings.google_client_id.strip()
                and settings.google_client_secret.get_secret_value().strip() and settings.google_refresh_token.get_secret_value().strip())


def _reply(resp: httpx.Response) -> dict:
    try:
        data = resp.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _access_token() -> str:
    with _lock:
        if _token["value"] and time.time() < _token["until"]:
            return _token["value"]
        try:
            resp = httpx.post(TOKEN_URL, timeout=15.0, data={
                "client_id": settings.google_client_id.strip(),
                "client_secret": settings.google_client_secret.get_secret_value().strip(),
                "refresh_token": settings.google_refresh_token.get_secret_value().strip(),
                "grant_type": "refresh_token"})
        except httpx.HTTPError as exc:
            raise MeetError(f"Google sign-in could not be reached ({type(exc).__name__})") from None
        data = _reply(resp)
        if resp.status_code != 200 or not data.get("access_token"):
            # Only Google's error code: the reply is not logged whole.
            raise MeetError(f"Google sign-in refused: HTTP {resp.status_code} {data.get('error', '')}".strip())
        _token["value"] = data["access_token"]
        _token["until"] = time.time() + int(data.get("expires_in", 3600)) - 60
        return _token["value"]


def create_open_meet_space() -> str:
    """A new OPEN Google Meet room -> its https://meet.google.com/... link. Raises MeetError."""
    token = _access_token()
    try:
        resp = httpx.post(SPACES_URL, timeout=15.0, headers={"Authorization": f"Bearer {token}"},
                          json={"config": {"accessType": "OPEN", "entryPointAccess": "ALL"}})
    except httpx.HTTPError as exc:
        raise MeetError(f"Google Meet could not be reached ({type(exc).__name__})") from None
    data = _reply(resp)
    if resp.status_code == 401:
        with _lock: _token["value"] = None          # sign in again next time
    link = data.get("meetingUri") or ""
    if resp.status_code >= 400 or not link.startswith("https://meet.google.com/"):
        status = (data.get("error") or {}).get("status", "") if isinstance(data.get("error"), dict) else ""
        raise MeetError(f"Google Meet refused: HTTP {resp.status_code} {status}".strip())
    return link
