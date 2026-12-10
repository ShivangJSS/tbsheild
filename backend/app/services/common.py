"""Small helpers shared by the routers: audit log, paging, CSV, running numbers, messages."""
import csv
import io
import json
import re
from datetime import date, datetime, time, timedelta

from fastapi.responses import Response
from sqlalchemy import Integer, func, select
from sqlalchemy.orm import Session

from .. import models as m
from ..security import to_local, to_utc, utcnow


def audit(db: Session, caller, action: str, detail: str, ref_type: str = "", ref_id: str = "", *, user_name: str | None = None, app: str | None = None, ip: str | None = None) -> None:
    db.add(m.ActivityLog(user_id=caller.user.user_id if caller else None, user_name=user_name or (caller.user.name if caller else None), role_name=caller.role if caller else None,
                         app=app or (caller.app if caller else "System"), ip_address=ip if ip is not None else (caller.ip if caller else None),
                         action=action, detail=detail[:300], ref_type=ref_type or None, ref_id=ref_id or None))


def paged(db: Session, query, page: int, size: int, row=lambda r: r) -> dict:
    total = db.scalar(select(func.count()).select_from(query.order_by(None).subquery()))
    rows = db.execute(query.limit(size).offset((page - 1) * size)).all()
    return {"items": [row(r) for r in rows], "total": total, "page": page, "size": size}


def csv_response(filename: str, header: list[str], rows: list[list]) -> Response:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(header)
    for r in rows:
        # a cell starting with = + - @ would run as a formula in Excel; a leading apostrophe makes it plain text
        w.writerow(["'" + c if isinstance(c, str) and c[:1] in "=+-@" else ("" if c is None else c) for c in r])
    return Response("﻿" + buf.getvalue(), media_type="text/csv; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="{filename}"'})


def next_id(db: Session, column, prefix: str, width: int = 4) -> str:
    """Next running number such as BEN-0031 or VCH-26-0161. The primary key stops two requests taking the same one."""
    # compared as numbers, so F100 comes after F99 and BEN-10000 after BEN-9999
    last = db.scalar(select(func.max(func.cast(func.substr(column, len(prefix) + 1), Integer))).where(column.like(prefix + "%")))
    return f"{prefix}{(last or 0) + 1:0{width}d}"


def get_setting(db: Session, key: str, default: str = "") -> str:
    return db.scalar(select(m.Setting.value).where(m.Setting.setting_key == key)) or default


def number_setting(db: Session, key: str, default: int) -> int:
    value = get_setting(db, key, str(default)).strip('"')
    return int(value) if value.isascii() and value.isdigit() and len(value) <= 3 else default


def appointment_values(db: Session, b: m.Beneficiary, a: m.Appointment) -> dict:
    facility, at = db.get(m.Facility, b.facility_id).name, to_local(a.starts_at)
    return {"name": b.name, "what": f"visit to {facility}" if a.kind == "Clinic visit" else "follow-up call from the care team", "date": f"{at:%d %b %Y}", "time": f"{at:%H:%M}",
            "facility": facility, "_at": a.starts_at.isoformat()}


def end_of_day(day: date) -> datetime:
    """The last moment of a local day, as UTC."""
    return to_utc(datetime.combine(day, time(23, 59, 59)))


def make_message(db: Session, template_id: str, ben: m.Beneficiary | None, mobile: str, values: dict, ref_type: str, ref_id: str, *, channel: str = "WhatsApp", recipient: str = "beneficiary",
                 dose_id: int | None = None, auto_key: str | None = None, send_after: datetime | None = None, expires_at: datetime | None = None) -> m.MessageLog:
    """The only place that makes a message. It only saves it; the sender (services/sender.py) decides later whether it may go out.
    The separate values are kept too, because WhatsApp needs them one by one."""
    tpl = db.get(m.MessageTemplate, template_id)
    if recipient == "writer": ben = None           # we do not know who wrote: no person, and no values
    body = tpl.body if tpl else template_id
    for k, v in values.items():
        body = body.replace("{{" + k + "}}", str(v))
    msg = m.MessageLog(template_id=tpl.template_id if tpl else None, beneficiary_id=ben.beneficiary_id if ben else None, recipient_mobile=mobile, channel=channel, body=body, ref_type=ref_type, ref_id=ref_id,
                       language=ben.language if recipient == "beneficiary" else "English", recipient=recipient, params_json=json.dumps(values, ensure_ascii=False, default=str),
                       dose_id=dose_id, auto_key=auto_key, send_after=send_after, expires_at=expires_at or utcnow() + timedelta(hours=48))
    if channel == "SMS":            # SMS is not part of this version: nothing would ever send it
        msg.delivery_status, msg.error_code = "Held", "sms_not_available"
    db.add(msg)
    return msg


def queue_message(db: Session, template_id: str, ben: m.Beneficiary, values: dict, ref_type: str, ref_id: str, channel: str = "WhatsApp", **more) -> m.MessageLog:
    """A message to the beneficiary. Without WhatsApp it is kept as an SMS that cannot be sent, so staff can see that a call is needed."""
    return make_message(db, template_id, ben, ben.whatsapp_no or ben.mobile, values, ref_type, ref_id, channel=channel if ben.whatsapp_no else "SMS", **more)


def iso(d: date | None) -> str | None:
    return d.isoformat() if d else None


# ---------- video call link ----------
# Google Meet is not connected, so a consultation starts with a made-up room code (stored bare, e.g. "abc-defg-hij").
# A coordinator can paste the link of a meeting they created in Google Meet; that one is stored whole, starting with https://.
_MEET = re.compile(r"^(?:https?://)?meet\.google\.com/([a-z]{3}-[a-z]{4}-[a-z]{3})(?:[?#/]\S*)?$")


def pasted_meet_link(text: str | None) -> str | None:
    """A Google Meet link as pasted -> its plain form, or None if it is not one."""
    found = _MEET.match((text or "").strip().lower())
    return f"https://meet.google.com/{found.group(1)}" if found else None


def has_real_link(c: m.Teleconsult) -> bool:
    return (c.meet_link or "").startswith("https://")


def meet_url(c: m.Teleconsult) -> str:
    return c.meet_link if has_real_link(c) else "https://meet.google.com/" + (c.meet_link or "")
