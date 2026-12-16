"""WhatsApp: calls from the provider, pictures it may fetch, and the Super Admin's settings."""
import hashlib
import hmac
import json
import logging
import re
from datetime import date, datetime, time

import segno
import struct
import zlib
from fastapi import APIRouter, Depends, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import PlainTextResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import false, func, literal, or_, select, union_all
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import models as m
from ..config import settings
from ..db import get_db
from ..deps import Caller, facility_ids_in_scope, mis_user, super_admin
from ..errors import Problem
from ..security import to_local, to_utc, utcnow
from ..services import sender
from ..services import whatsapp as wa
from ..services.common import audit, end_of_day
from ..services.lab import report_pdf
from ..services.whatsapp_replies import handle
from .beneficiaries import get_ben

router = APIRouter(tags=["WhatsApp"])
log = logging.getLogger("tbshield.webhook")          # never put numbers, message IDs, words or secrets in this log
RECEIVED = {"success": True, "message": "Webhook received successfully"}
LANGUAGES = ("English", "Tamil", "Hindi")
# Without these, a dose could not be answered. The second reminder may have none: the buttons of the first one still work.
BUTTONS_FOR = {"dose_reminder": {"taken", "not_taken"}, "missed_dose": {"taken", "not_taken"},
               "consult_doctor_times": {"doctor_unavailable"}, "consult_choose_time": {"view_slots"}, "consult_outcome_ask": {"consult_done", "consult_no_show"}}
DOSE_ASKS = ("dose_reminder", "missed_dose", "dose_repeat")


@router.get("/webhooks/whatsapp", summary="The provider's check of the webhook address", response_class=PlainTextResponse)
def check_address(mode: str = Query("", alias="hub.mode"), token: str = Query("", alias="hub.verify_token"), challenge: str = Query("", alias="hub.challenge", max_length=200)):
    """Meta's way: if the verify token is right, send the challenge back."""
    if not settings.whatsapp_verify_token or not settings.whatsapp_webhook_secret: raise Problem(503, "The WhatsApp connection is not set up.", "not_configured")
    if not (mode or token or challenge):
        log.info("address check: 403, no hub values (for example, opened in a browser)")
        raise Problem(403, "Verify token not valid.", "bad_token")
    if mode != "subscribe" or not challenge or not hmac.compare_digest(token.encode("utf-8", "replace"), settings.whatsapp_verify_token.encode()):
        log.warning("address check: 403, the hub values are wrong or incomplete")
        raise Problem(403, "Verify token not valid.", "bad_token")
    log.info("address check: 200")
    return PlainTextResponse(challenge)


@router.post("/webhooks/whatsapp", summary="Delivery news and replies from the WhatsApp provider")
async def webhook(request: Request, db: Session = Depends(get_db)):
    """Not a signed-in call: it must prove it is genuine, by the one way chosen in the settings (see genuine()).
    It reads Meta's published format and our neutral one. The provider must still confirm its own format with real samples."""
    if not settings.whatsapp_webhook_secret: raise Problem(503, "The WhatsApp connection is not set up.", "not_configured")
    raw = await request.body()
    if not wa.genuine(raw, request.headers):
        has = lambda *names: "yes" if any(n in request.headers for n in names) else "no"  # noqa: E731
        log.warning("call: 401 (we expect: %s). Header sent: X-Webhook-Token %s, signature %s. %s", settings.whatsapp_webhook_auth, has("x-webhook-token"), has("x-hub-signature-256", "x-signature-256"),
                    wa.clues(raw, request.headers))
        raise Problem(401, "Signature not valid." if settings.whatsapp_webhook_auth == "signature" else "Webhook token not valid.", "bad_signature")
    return await take(raw, db)


def key_ok(key: str) -> bool:
    """The address with a key exists only if a key is set. A wrong key gets the same answer as an address that does not exist."""
    ours = settings.whatsapp_webhook_path_key
    return bool(ours and settings.whatsapp_webhook_secret) and hmac.compare_digest(ours.encode(), key.encode("utf-8", "replace"))


@router.get("/webhooks/whatsapp/{key}", summary="The same address check, for a gateway that cannot send a header", response_class=PlainTextResponse)
def check_keyed_address(key: str, mode: str = Query("", alias="hub.mode"), token: str = Query("", alias="hub.verify_token"), challenge: str = Query("", alias="hub.challenge", max_length=200)):
    if not key_ok(key): raise Problem(404, "Not found.", "not_found")
    return check_address(mode, token, challenge)


@router.post("/webhooks/whatsapp/{key}", summary="The same calls, proved by a secret last part of the address (for a gateway that cannot send a header)")
async def keyed_webhook(key: str, request: Request, db: Session = Depends(get_db)):
    """Not a signed-in call. The key in the address is the proof, so the key is never written in a log. The address without a key keeps its own check."""
    if not key_ok(key):
        log.warning("call to an address with a key: 404 (%s)", "wrong key" if settings.whatsapp_webhook_path_key else "no key is set, so this address does not exist")
        raise Problem(404, "Not found.", "not_found")
    return await take(await request.body(), db)


async def take(raw: bytes, db: Session):
    """A call that has been proved genuine."""
    try:
        events = wa.read_events(raw)
    except (ValueError, TypeError, RecursionError):
        log.warning("call: 422, not in a format we can read (%d bytes)", len(raw))
        raise Problem(422, "The message could not be read.", "invalid_input")
    except wa.NotSetUp:
        raise Problem(503, "The WhatsApp connection is not set up.", "not_configured")

    def save():
        out = handle(db, events)
        db.commit()
        return out
    out = await run_in_threadpool(save)           # up to 1000 events in one call must not hold up everyone else
    kinds = {k: sum(e.kind == k for e in events) for k in ("status", "button", "text")}
    log.info("call: 200, %d status, %d button, %d other replies; %d new, %d repeated%s", kinds["status"], kinds["button"], kinds["text"],
             out["handled"], out["duplicates"], "" if events else " (nothing for our number, or a kind we do not use)")
    return RECEIVED


@router.get("/media/{token}", summary="One QR picture or lab report, for WhatsApp to fetch through a short-lived link", response_class=Response)
def media(token: str, db: Session = Depends(get_db)):
    """Not a signed-in call. The link is random, works for one file and one hour. A picture's link stops when the voucher is used
    or cancelled. A report's link stops when reports are switched off or the report has been corrected."""
    token = token.removesuffix(".png").removesuffix(".pdf")       # the ending only tells WhatsApp what kind of file to expect
    link = db.scalar(select(m.MediaLink).where(m.MediaLink.token_hash == hashlib.sha256(token.encode()).hexdigest())) if len(token) <= 80 else None
    v = db.get(m.Voucher, link.voucher_id) if link and not link.withdrawn_at and link.expires_at > utcnow() else None
    msg = db.get(m.MessageLog, link.message_id) if v else None
    if msg and msg.template_id in sender.REPORTS:
        r = db.scalar(select(m.LabResult).where(m.LabResult.voucher_id == v.voucher_id))
        ben = db.get(m.Beneficiary, v.beneficiary_id)
        if not settings.whatsapp_send_reports or not r or ben.is_deleted or not sender.still_needed(db, msg, ben, {}): raise Problem(404, "Not found.", "not_found")
        return Response(report_pdf(db, r), media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="{wa.REPORT_FILE}"', "Cache-Control": "private, no-store", "X-Robots-Tag": "noindex"})
    if not v or v.status != "Issued": raise Problem(404, "Not found.", "not_found")
    return Response(qr_png("TBS:" + v.qr_token), media_type="image/png", headers={"Cache-Control": "private, no-store", "X-Robots-Tag": "noindex"})


def qr_png(text: str, scale: int = 12, border: int = 4) -> bytes:
    """An 8-bit RGB picture. WhatsApp refused the usual 1-bit black-and-white kind (error 131053, 2 Dec 2026)."""
    code = segno.make(text, error="m").matrix
    blank = bytes(len(code[0]) + 2 * border)
    rows = [blank] * border + [bytes(border) + bytes(row) + bytes(border) for row in code] + [blank] * border
    wide = len(rows[0]) * scale
    lines = b"".join((b"\x00" + b"".join((b"\x00\x00\x00" if dark else b"\xff\xff\xff") * scale for dark in row)) * scale for row in rows)
    part = lambda kind, data: struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))  # noqa: E731
    return b"\x89PNG\r\n\x1a\n" + part(b"IHDR", struct.pack(">IIBBBBB", wide, wide, 8, 2, 0, 0, 0)) + part(b"IDAT", zlib.compress(lines, 9)) + part(b"IEND", b"")


# ---------------------------------------------------------------- Super Admin
@router.get("/whatsapp/status", summary="Is sending on, and how many messages are in each state (never shows keys or numbers)")
def status(_: Caller = Depends(super_admin), db: Session = Depends(get_db)):
    return {"mode": settings.whatsapp_mode, "provider": settings.whatsapp_provider, "webhook_ready": bool(settings.whatsapp_webhook_secret), "webhook_url": settings.whatsapp_webhook_url, "webhook_auth": settings.whatsapp_webhook_auth, "test_numbers": len(sender.test_numbers(db)),
            "meet_connected": settings.meet_connected, "english_for_all": settings.whatsapp_english_for_all, "session_messages": settings.whatsapp_session_messages, "send_reports": settings.whatsapp_send_reports,
            "templates_on": len(db.scalars(select(m.ProviderTemplate.template_id).where(m.ProviderTemplate.is_active)).all()), "messages": sender.counts(db)}


def names_in(body: str) -> list[str]:
    return list(dict.fromkeys(re.findall(r"\{\{(\w+)\}\}", body)))


def values_of(t: m.MessageTemplate) -> list[str]:
    """The values a template can be given for this message: those in our own text, those saved only for templates, and the fixed words."""
    return names_in(t.body) + [*sender.EXTRA.get(t.template_id, ()), *sender.FIXED.get(t.template_id, {})]


class MatchIn(BaseModel):
    provider_name: str = Field(max_length=60, description="A template from the provider's list")
    approved_body: str = Field(min_length=3, max_length=2000, description="The approved wording, with {{1}}, {{2}} ... for the values")
    value_names: list[str] = Field(max_length=20, description="Our value for {{1}}, then {{2}} ...")
    buttons: dict[str, str] = Field(default={}, max_length=10, description="The provider's button ID -> taken, not_taken, side_effect or call_me")
    is_approved: bool = False
    signed_off_by: str | None = Field(None, max_length=100, description="Who at REACH checked the wording and the values")
    is_active: bool = False


def match_out(x: m.ProviderTemplate) -> dict:
    return {"template_id": x.template_id, "language": x.language, "provider_name": x.provider_name, "provider_template_id": x.provider_template_id, "approved_body": x.approved_body,
            "value_names": json.loads(x.value_names_json), "buttons": json.loads(x.buttons_json or "{}"), "header": x.header, "is_approved": x.is_approved,
            "signed_off_by": x.signed_off_by, "is_active": x.is_active, "updated_at": x.updated_at}


@router.get("/provider-templates", summary="Our messages, the provider's templates, and how they are matched")
def provider_templates(_: Caller = Depends(super_admin), db: Session = Depends(get_db)):
    return {"languages": LANGUAGES, "actions": wa.ACTIONS, "provider": list(wa.catalogue().values()),
            "messages": [{"template_id": t.template_id, "name": t.name, "body": t.body, "values": values_of(t), "fixed": sender.FIXED.get(t.template_id, {}), "buttons_needed": sorted(BUTTONS_FOR.get(t.template_id, ()))}
                         for t in db.scalars(select(m.MessageTemplate).where(m.MessageTemplate.category != "SMS (DLT)").order_by(m.MessageTemplate.template_id))],
            "matches": [match_out(x) for x in db.scalars(select(m.ProviderTemplate).order_by(m.ProviderTemplate.template_id, m.ProviderTemplate.language))]}


@router.put("/provider-templates/{template_id}/{language}", summary="Match one of our messages to an approved WhatsApp template")
def save_match(template_id: str, language: str, body: MatchIn, caller: Caller = Depends(super_admin), db: Session = Depends(get_db)):
    """Nothing is matched by name. It can be switched on only when everything fits and someone at REACH has signed it off."""
    t = db.get(m.MessageTemplate, template_id)
    if not t or language not in LANGUAGES: raise Problem(404, "Message not found.", "not_found")
    p = wa.catalogue().get(body.provider_name)
    if not p: raise Problem(422, "Choose a template from the provider's list.", "unknown_template")
    text, signed = body.approved_body.strip(), (body.signed_off_by or "").strip() or None
    wrong = []
    marks = re.findall(r"\{\{(.*?)\}\}", text)
    if sorted(set(marks), key=str) != sorted((str(i) for i in range(1, p["values"] + 1)), key=str): wrong.append(f"The wording must use {p['values']} values, numbered from {{{{1}}}}." if p["values"] else "The wording must have no {{values}}.")
    if len(body.value_names) != p["values"]: wrong.append(f"This template takes {p['values']} values, but {len(body.value_names)} are chosen.")
    if unknown := [v for v in body.value_names if v not in values_of(t)]: wrong.append(f"This message has no value called {', '.join(unknown)}.")
    if any(a not in wa.ACTIONS for a in body.buttons.values()) or any(not k.strip() or len(k) > 120 for k in body.buttons): wrong.append("A button's ID or meaning is not valid.")
    if len(body.buttons) > len(p["buttons"]): wrong.append(f"This template has {len(p['buttons']) or 'no'} button{'' if len(p['buttons']) == 1 else 's'}.")
    if body.is_active:
        if text.split() != p["body"].split(): wrong.append("The wording is not the same as the provider's approved wording.")
        if p["status"] != "APPROVED" or not body.is_approved: wrong.append("WhatsApp has not approved this template.")
        if not signed: wrong.append("Enter who at REACH signed it off.")
        if missing := BUTTONS_FOR.get(template_id, set()) - set(body.buttons.values()): wrong.append(f"Set the buttons for: {', '.join(x.replace('_', ' ') for x in sorted(missing))}.")
        if template_id not in DOSE_ASKS and {"taken", "not_taken"} & set(body.buttons.values()): wrong.append("Only dose messages can have Taken and Not taken buttons.")
        if template_id != "dose_not_taken_reply" and {"forgot", "medicine_finished"} & set(body.buttons.values()): wrong.append("Only the answer to Not taken can have buttons for the reason.")
        if template_id != "health_checkin" and "well" in body.buttons.values(): wrong.append("Only the health check-in can have a button for feeling well.")
        if elsewhere := sorted({a for a in body.buttons.values() if wa.CONSULT_ACTIONS.get(a, template_id) != template_id}):
            wrong.append(f"These button meanings belong to another teleconsultation message: {', '.join(x.replace('_', ' ') for x in elsewhere)}.")
        if "result" in names_in(t.body): wrong.append("This message contains a test result. Change its text first: results are not sent on WhatsApp.")
        if p["header"] == "document" and template_id not in sender.REPORTS: wrong.append("A template with a document can be used only for lab reports.")
        if p["header"] == "image" and template_id not in sender.WITH_QR: wrong.append("The picture template can be used only for voucher messages.")
        if p["language"] != {"English": "en", "Tamil": "ta", "Hindi": "hi"}[language]: wrong.append(f"This provider template is not in {language}.")
    if wrong: raise Problem(422, " ".join(wrong), "does_not_fit")
    x = db.get(m.ProviderTemplate, (template_id, language))
    if not x:
        x = m.ProviderTemplate(template_id=template_id, language=language); db.add(x)
    x.provider_name, x.provider_template_id, x.approved_body = p["name"], p["id"], text
    x.value_names_json, x.buttons_json = json.dumps(body.value_names), json.dumps(body.buttons) if body.buttons else None
    x.header, x.is_approved, x.signed_off_by, x.is_active, x.updated_by = {"image": "qr", "document": "pdf"}.get(p["header"], "none"), body.is_approved, signed, body.is_active, caller.user.user_id
    audit(db, caller, "Settings", f"WhatsApp template for {template_id} ({language}): {p['name']}, {'on' if body.is_active else 'off'}"); db.commit()
    return match_out(x)


# ---------------------------------------------------------------- staff
NOT_ACCEPTED = {("taken", "Task"), ("not_taken", "Task"), ("forgot", "No change"), ("medicine_finished", "No change"), ("well", "No change")}


@router.get("/whatsapp/logs", summary="WhatsApp messages sent and received, newest first, with their status")
def logs(beneficiary: str | None = Query(None, max_length=10, description="Only messages exchanged with this person (not those to the doctor or coordinator)"), direction: str | None = Query(None, pattern="^(in|out)$"), status: str | None = None, q: str | None = Query(None, max_length=60),
         date_from: date | None = Query(None, alias="from"), date_to: date | None = Query(None, alias="to"),
         page: int = Query(1, ge=1, le=100000), size: int = Query(25, ge=1, le=100), caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    """Staff limited to a state see only messages linked to people there. Messages not linked to anyone are for staff without that limit.
    Numbers are shown by their last four digits. Times are in India time."""
    if status and status not in m.DELIVERY_STATUS: raise Problem(422, "Unknown status.", "invalid_input")
    L, I, B = m.MessageLog, m.WhatsappIncoming, m.Beneficiary
    sent = select(literal("out").label("way"), L.message_id.label("id"), L.sent_at.label("at")).outerjoin(B, B.beneficiary_id == L.beneficiary_id).where(or_(B.beneficiary_id.is_(None), ~B.is_deleted))
    got = select(literal("in").label("way"), I.incoming_id.label("id"), I.received_at.label("at")).outerjoin(B, B.beneficiary_id == I.beneficiary_id).where(or_(B.beneficiary_id.is_(None), ~B.is_deleted))
    if beneficiary:        # also the "no WhatsApp, please call" ones, and our automatic replies to messages linked to this person
        get_ben(db, caller, beneficiary)
        replies = select(func.concat("reply:", I.webhook_event_id)).where(I.beneficiary_id == beneficiary)
        sent = sent.where(or_((L.beneficiary_id == beneficiary) & (L.recipient == "beneficiary"), (L.recipient == "writer") & L.auto_key.in_(replies)))
        got = got.where(I.beneficiary_id == beneficiary)
    else: sent = sent.where(L.channel == "WhatsApp", or_(L.beneficiary_id.is_not(None), L.recipient == "writer"))
    scope = facility_ids_in_scope(db, caller)
    if scope is not None and not beneficiary: sent, got = sent.where(B.facility_id.in_(scope)), got.where(B.facility_id.in_(scope))
    if status: sent, got = sent.where(L.delivery_status == status), got.where(false())          # only messages we send have a status
    if direction: sent, got = (sent, got.where(false())) if direction == "out" else (sent.where(false()), got)
    if date_from: sent, got = (x.where(c >= to_utc(datetime.combine(date_from, time.min))) for x, c in ((sent, L.sent_at), (got, I.received_at)))
    if date_to: sent, got = (x.where(c <= end_of_day(date_to)) for x, c in ((sent, L.sent_at), (got, I.received_at)))
    if word := (q or "").strip():
        def found(number):
            hits = [B.name.contains(word, autoescape=True), B.beneficiary_id == word]
            if word.isascii() and word.isdigit() and len(word) in (4, 10): hits.append(number.endswith(word))
            return or_(*hits)
        sent, got = sent.where(found(L.recipient_mobile)), got.where(found(I.mobile))
    both = union_all(sent, got).subquery()
    total = db.scalar(select(func.count()).select_from(both))
    rows = db.execute(select(both).order_by(both.c.at.desc(), both.c.way, both.c.id.desc()).limit(size).offset((page - 1) * size)).all()
    outs = {x.message_id: x for x in db.scalars(select(L).where(L.message_id.in_([r.id for r in rows if r.way == "out"])))}
    ins = {x.incoming_id: x for x in db.scalars(select(I).where(I.incoming_id.in_([r.id for r in rows if r.way == "in"])))}
    people = dict(db.execute(select(B.beneficiary_id, B.name).where(B.beneficiary_id.in_({x.beneficiary_id for x in (*outs.values(), *ins.values()) if x.beneficiary_id}))).all())
    outcome = dict(db.execute(select(m.WebhookEvent.webhook_event_id, m.WebhookEvent.outcome).where(m.WebhookEvent.webhook_event_id.in_([x.webhook_event_id for x in ins.values()]))).all())
    news: dict[str, list] = {}
    ids = [x.provider_message_id for x in outs.values() if x.provider_message_id]
    for e in db.scalars(select(m.WebhookEvent).where(m.WebhookEvent.kind == "status", m.WebhookEvent.provider_message_id.in_(ids)).order_by(m.WebhookEvent.webhook_event_id)):
        news.setdefault(e.provider_message_id, []).append({"status": e.status, "at": to_local(e.received_at)})

    def show(r):
        x = outs[r.id] if r.way == "out" else ins[r.id]
        number = x.recipient_mobile if r.way == "out" else x.mobile
        item = {"direction": r.way, "id": r.id, "at": to_local(r.at), "beneficiary_id": x.beneficiary_id, "name": people.get(x.beneficiary_id), "mobile": "•••••• " + number[-4:] if number else None, "body": x.body}
        if r.way == "in": return {**item, "label": "Received", "kind": x.kind, "action": x.action, "result": outcome.get(x.webhook_event_id), "answers_message_id": x.message_id,
                                  # a different button tapped after the first answer: nothing was changed (see whatsapp_replies.py)
                                  "not_accepted": (x.action, outcome.get(x.webhook_event_id)) in NOT_ACCEPTED}
        code = x.error_code or ""
        return {**item, "label": sender.label(x), "channel": x.channel, "can_retry": x.delivery_status == "Failed" and x.channel == "WhatsApp" and bool(x.beneficiary_id) and settings.whatsapp_mode != "off", "recipient": x.recipient, "template_id": x.template_id, "status": x.delivery_status, "reason": sender.REASONS.get(code, "WhatsApp could not deliver it" if x.delivery_status == "Failed" else None),
                "error_code": code.removeprefix("provider:") if code.startswith("provider:") else None, "sent_to_provider_at": to_local(x.sent_to_provider_at), "history": news.get(x.provider_message_id or "", [])}
    return {"items": [show(r) for r in rows], "total": total, "page": page, "size": size, "save_text": settings.whatsapp_save_text}


@router.post("/messages/{message_id}/retry", summary="Send a failed message again (never one that was held, or that may have arrived)")
def retry(message_id: int, caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    msg = db.scalar(select(m.MessageLog).where(m.MessageLog.message_id == message_id).with_for_update())
    if not msg or not msg.beneficiary_id: raise Problem(404, "Message not found.", "not_found")
    ben = get_ben(db, caller, msg.beneficiary_id)
    if msg.delivery_status != "Failed" or msg.channel != "WhatsApp": raise Problem(409, "Only a failed WhatsApp message can be sent again.", "not_failed")
    if settings.whatsapp_mode == "off": raise Problem(409, "WhatsApp sending is off.", "sending_off")
    why, reason = sender.check_message(db, msg)
    if why: raise Problem(409, sender.REASONS.get(reason, "This message can no longer be sent.") + ".", reason)
    # A new message, so late news or a reply about the first one still finds it. The key allows only one for each failed message.
    again = m.MessageLog(**{c: getattr(msg, c) for c in ("template_id", "beneficiary_id", "recipient", "recipient_mobile", "channel", "language", "body", "params_json", "ref_type", "ref_id", "dose_id", "expires_at")},
                         delivery_status="Queued", auto_key=f"retry:{message_id}")
    try:
        with db.begin_nested():
            db.add(again)
    except IntegrityError:
        raise Problem(409, "This message has already been sent again.", "already_retried")
    audit(db, caller, "Alert sent", f"Sent a failed WhatsApp message to {ben.name} again", "beneficiary", ben.beneficiary_id); db.commit()
    return {"message_id": again.message_id, "delivery_status": "Queued"}
