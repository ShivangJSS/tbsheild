"""Google Meet REST API v2 client for creating OPEN (hostless) consultation spaces."""
import logging
import time
import httpx
from ..config import settings

log = logging.getLogger("tbshield.google_meet")

_token_cache: dict[str, object] = {"access_token": None, "expires_at": 0.0}


def is_google_meet_configured() -> bool:
    return bool(
        settings.meet_connected
        and settings.google_client_id.strip()
        and settings.google_client_secret.get_secret_value().strip()
        and settings.google_refresh_token.get_secret_value().strip()
    )


def _get_access_token() -> str:
    now = time.time()
    cached = _token_cache.get("access_token")
    if isinstance(cached, str) and now < float(_token_cache.get("expires_at") or 0.0):
        return cached

    resp = httpx.post(
        "https://oauth2.googleapis.com/token",
        data={
            "client_id": settings.google_client_id.strip(),
            "client_secret": settings.google_client_secret.get_secret_value().strip(),
            "refresh_token": settings.google_refresh_token.get_secret_value().strip(),
            "grant_type": "refresh_token",
        },
        timeout=15.0,
    )
    data = resp.json()
    if resp.status_code != 200 or "access_token" not in data:
        raise RuntimeError(f"Google OAuth token refresh failed: {data}")

    _token_cache["access_token"] = data["access_token"]
    _token_cache["expires_at"] = now + int(data.get("expires_in", 3600)) - 60
    return data["access_token"]


def create_open_meet_space() -> str:
    """Create an OPEN Google Meet space so Doctor and Beneficiary can join without host admission."""
    access_token = _get_access_token()
    resp = httpx.post(
        "https://meet.googleapis.com/v2/spaces",
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json",
        },
        json={
            "config": {
                "accessType": "OPEN",
                "entryPointAccess": "ALL",
            }
        },
        timeout=15.0,
    )
    data = resp.json()
    if resp.status_code >= 400 or "meetingUri" not in data:
        raise RuntimeError(f"Google Meet REST API error: {data}")
    log.info("Created OPEN Google Meet space: %s", data["meetingUri"])
    return data["meetingUri"]
