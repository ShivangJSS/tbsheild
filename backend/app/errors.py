"""Errors are returned as RFC 9457 problem details: {type, title, status, detail, errors?}."""
import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DataError, IntegrityError, OperationalError
from starlette.exceptions import HTTPException as StarletteHTTPException

log = logging.getLogger("tbshield")

TITLES = {400: "Bad request", 401: "Not signed in", 403: "Not allowed", 404: "Not found", 405: "Not allowed here", 409: "Conflict", 411: "Length required", 413: "Too large", 422: "Invalid input",
          423: "Account locked", 429: "Too many requests", 500: "Server error", 503: "Busy, try again"}


class Problem(Exception):
    def __init__(self, status: int, detail: str, code: str = "", errors: list | None = None):
        self.status, self.detail, self.code, self.errors = status, detail, code, errors


def problem(status: int, detail: str, code: str = "", errors: list | None = None, headers: dict | None = None) -> JSONResponse:
    body = {"type": f"https://tbshield/errors/{code or status}", "title": TITLES.get(status, "Error"), "status": status, "detail": detail}
    if code: body["code"] = code
    if errors: body["errors"] = errors
    return JSONResponse(body, status_code=status, media_type="application/problem+json", headers=headers)


# Plain wording for the validation messages people actually meet.
_FIELD_RULES = {"mobile": "enter a 10-digit mobile number starting with 6, 7, 8 or 9", "whatsapp_no": "enter a 10-digit WhatsApp number starting with 6, 7, 8 or 9", "phone": "enter a 10-digit phone number",
                "name": "use letters only (spaces, dots and hyphens are allowed)", "nikshay_id": "the Ni-kshay ID is 6 to 12 digits", "own_nikshay_id": "the Ni-kshay ID is 6 to 12 digits",
                "username": "use small letters, numbers, dot, dash or underscore (3 to 40 characters)", "gender": "choose M, F or T", "ben_type": "choose HHC or HR"}


def mobile_problem(value, what: str = "Mobile number") -> str | None:
    """Says exactly what is wrong with an Indian mobile number (25 Nov 2026: one message for every mistake was not helpful)."""
    v = "" if value is None else str(value).strip()
    if not v: return f"{what} is missing"
    if "e+" in v.lower(): return f"{what} {v} was changed by Excel into a short form. Format the column as Text and type the 10 digits again"
    if not v.isascii() or not v.isdigit(): return f"{what} {v} has characters other than digits. Type only the 10 digits, without +91, spaces or dashes"
    if len(v) != 10: return f"{what} {v} has {len(v)} digit{'s' if len(v) != 1 else ''}. It must have exactly 10"
    if v[0] not in "6789": return f"{what} {v} starts with {v[0]}. Indian mobile numbers start with 6, 7, 8 or 9"
    return None


def friendly(field: str, message: str, value=None) -> str:
    last = field.split(".")[-1]
    if "should match pattern" in message and last in ("mobile", "whatsapp_no") and (why := mobile_problem(value, "The number")): return why
    if "should match pattern" in message: return _FIELD_RULES.get(last, "this value is not in the expected form")
    if message.startswith("List should have at most"): return "too many items in one request (" + message.split("at most ")[1].split(" ")[0] + " at most)"
    if message.startswith("List should have at least"): return "at least one item is needed"
    if message.startswith("Decimal input should have no more than"): return "use at most one digit after the decimal point"
    if message.startswith("String should have at least"): return "this is too short"
    if message.startswith("String should have at most"): return "this is too long"
    if message.startswith("Input should be less than or equal to") or message.startswith("Input should be greater than or equal to"): return "this number is out of range"
    if message.startswith("Input should be a valid"): return "this is not a valid " + message.removeprefix("Input should be a valid ").split(",")[0]
    if message == "Field required": return "this is required"
    return message.removeprefix("Value error, ")


def install(app: FastAPI) -> None:
    @app.exception_handler(Problem)
    async def _problem(_: Request, e: Problem):
        return problem(e.status, e.detail, e.code, e.errors, {"WWW-Authenticate": "Bearer"} if e.status == 401 else None)

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, e: StarletteHTTPException):
        return problem(e.status_code, str(e.detail))

    @app.exception_handler(IntegrityError)
    async def _integrity(_: Request, e: IntegrityError):
        """The database refused the change (a missing reference, a duplicate, an empty required value). No internals are shown."""
        log.warning("database refused a change: %s", str(e.orig)[:300])
        return problem(409, "This change conflicts with existing records or leaves out a required value.", "data_conflict")

    @app.exception_handler(OperationalError)
    async def _busy(_: Request, e: OperationalError):
        """Two requests collided in the database (lock wait or deadlock), or the database is briefly unavailable. Nothing was saved; the caller may repeat it."""
        log.warning("database busy: %s", str(e.orig)[:300])
        return problem(503, "The server is busy. Please try again in a moment.", "busy", headers={"Retry-After": "2"})

    @app.exception_handler(DataError)
    async def _data(_: Request, e: DataError):
        log.warning("database refused a value: %s", str(e.orig)[:300])
        return problem(422, "One of the values is too long or out of range.", "invalid_input")

    @app.exception_handler(Exception)
    async def _unexpected(_: Request, e: Exception):
        log.exception("unexpected error")
        return problem(500, "Something went wrong on the server. Please try again.", "server_error")

    @app.exception_handler(RequestValidationError)
    async def _invalid(_: Request, e: RequestValidationError):
        errors = []
        for x in e.errors():
            field = ".".join(str(p) for p in x["loc"] if p not in ("body", "query", "path"))
            errors.append({"field": field, "message": friendly(field, x["msg"], x.get("input"))})
        return problem(422, "Some fields are missing or not valid.", "invalid_input", errors)
