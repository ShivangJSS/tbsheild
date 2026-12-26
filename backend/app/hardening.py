"""Protection in front of every request: request rate limits, request size limits, response security headers.

The rate limiter keeps its counters in this process. With more than one API process (or server), move the counters
to a shared store (Redis or Valkey, both open source) so the limits hold across processes.
"""
import json
import time
from collections import defaultdict, deque

from .config import settings

# (limit, window in seconds) per client address. First matching prefix wins.
RULES = [
    ("/api/v1/auth/login", 10, 60),          # on top of the per-account lock after 5 wrong passwords
    ("/api/v1/auth/change-password", 10, 60),
    ("/api/v1/auth/forgot-password", 5, 600),
    ("/api/v1/auth/refresh", 30, 60),
    ("/api/v1/webhooks/", 1200, 60),         # up to 200 messages a minute go out, each with 3 updates, plus replies
    ("/api/v1/media/", 60, 60),
    ("/api/v1/imports", 20, 60),
    ("/api/", 600, 60),
]
# Largest request body by path; anything else is JSON and small.
SIZE_RULES = [("/api/v1/webhooks/", 3 * 1024 * 1024), ("/attachments", 11 * 1024 * 1024), ("/documents", 11 * 1024 * 1024), ("/api/v1/imports", 6 * 1024 * 1024), ("/api/v1/lab/sync", 2 * 1024 * 1024)]
DEFAULT_MAX_BODY = 256 * 1024

HEADERS = {
    b"x-content-type-options": b"nosniff",
    b"x-frame-options": b"DENY",
    b"referrer-policy": b"no-referrer",
    b"cache-control": b"no-store",
    b"permissions-policy": b"camera=(self), microphone=(), geolocation=()",
    b"cross-origin-resource-policy": b"same-site",
    # The API returns data, never pages: nothing may be loaded or framed from its responses.
    b"content-security-policy": b"default-src 'none'; frame-ancestors 'none'",
}


# Policy for the web pages themselves: everything from our own address only. Inline script is still allowed because the pages
# use inline event handlers; removing those is listed as follow-up work in docs/security.md.
PAGE_CSP = b"default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"


class RateLimiter:
    def __init__(self):
        self.enabled = settings.rate_limit != "off"
        self.hits: dict[tuple, deque] = defaultdict(deque)
        self._swept = time.monotonic()

    def check(self, ip: str, path: str) -> int | None:
        """Returns seconds to wait if this client is over the limit for this path, else None."""
        if not self.enabled:
            return None
        prefix, limit, window = next(((p, n, w) for p, n, w in RULES if path.startswith(p)), (None, 0, 0))
        if prefix is None:
            return None
        now = time.monotonic()
        q = self.hits[(ip, prefix)]
        while q and q[0] <= now - window:
            q.popleft()
        if len(q) >= limit:
            return max(1, int(q[0] + window - now) + 1)
        q.append(now)
        if now - self._swept > 300:                      # drop idle clients so memory does not grow
            self._swept = now
            for k in [k for k, v in self.hits.items() if not v or v[-1] < now - 3600]:
                del self.hits[k]
        return None


limiter = RateLimiter()


def client_ip(scope_client, headers: dict) -> str:
    """The caller's address. X-Forwarded-For is believed only when the direct peer is one of our own proxies."""
    peer = scope_client[0] if scope_client else ""
    if peer in settings.trusted_proxy_list and (fwd := headers.get("x-forwarded-for")):
        for hop in reversed([h.strip() for h in fwd.split(",")]):
            if hop not in settings.trusted_proxy_list:
                return hop[:45]
    return peer


def _problem(status: int, title: str, detail: str, code: str, extra: list | None = None):
    body = json.dumps({"type": f"https://tbshield/errors/{code}", "title": title, "status": status, "detail": detail, "code": code}).encode()
    head = [(b"content-type", b"application/problem+json"), (b"content-length", str(len(body)).encode())] + list(HEADERS.items()) + (extra or [])
    return {"type": "http.response.start", "status": status, "headers": head}, {"type": "http.response.body", "body": body}


class Guard:
    """ASGI middleware (outermost): limits first, then the application, then headers on the way out."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        path, method = scope["path"], scope["method"]

        async def reply(parts):
            for part in parts:
                await send(part)

        wait = limiter.check(client_ip(scope.get("client"), headers), path)
        if wait:
            return await reply(_problem(429, "Too many requests", f"Too many requests. Try again in {wait} seconds.", "rate_limited", [(b"retry-after", str(wait).encode())]))
        if method in ("POST", "PUT", "PATCH"):
            limit = next((n for p, n in SIZE_RULES if p in path), DEFAULT_MAX_BODY)
            length = headers.get("content-length")
            if length is None or not length.isdigit():
                return await reply(_problem(411, "Length required", "Send the request with a Content-Length.", "length_required"))
            if int(length) > limit:
                # Take in what was sent (up to a cap) before answering; otherwise the web server in front sees a broken
                # connection and shows its own error page instead of this answer.
                taken = 0
                while taken < 32 * 1024 * 1024:
                    message = await receive()
                    if message["type"] != "http.request":
                        break
                    taken += len(message.get("body", b""))
                    if not message.get("more_body"):
                        break
                return await reply(_problem(413, "Too large", f"The request is larger than {limit // 1024} KB.", "too_large"))

        # Pages and their assets (served by this process only in local) are not API replies: the API-only policy would block them.
        docs = not path.startswith("/api/") or path.startswith("/api/docs") or path.startswith("/api/openapi")

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                have = {k.lower() for k, _ in message["headers"]}
                extra = [(k, v) for k, v in HEADERS.items() if k not in have and not (docs and k in (b"content-security-policy", b"cache-control"))]
                if not path.startswith("/api/"):
                    extra.append((b"content-security-policy", PAGE_CSP))
                if settings.environment != "local":
                    extra.append((b"strict-transport-security", b"max-age=31536000; includeSubDomains"))
                message = {**message, "headers": [(k, v) for k, v in message["headers"] if k.lower() != b"server"] + extra}
            await send(message)

        await self.app(scope, receive, send_with_headers)
