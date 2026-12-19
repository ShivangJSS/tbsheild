"""Sends saved WhatsApp messages. It runs in the background, so no page or phone ever waits for WhatsApp.

A message goes out only if every check passes: the mode, the test numbers, consent, the person's present number, whether it is
still true and on time, and an approved and signed-off template. A message that fails a check is HELD or EXPIRED for good; it is
not kept back and sent later. A message that the provider may already have is never sent again by itself."""
import hashlib
import json
import logging
import re
import secrets
from datetime import datetime, timedelta

from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import models as m
from ..config import settings
from ..security import local_today, utcnow
from . import whatsapp as wa
from .common import has_real_link

log = logging.getLogger("tbshield.whatsapp")
L = m.MessageLog
WAIT_MINUTES = (1, 5, 15)                     # after "try later"; the fourth failure is final
WINDOW = timedelta(hours=24) - timedelta(minutes=5)      # ordinary messages are allowed this long after the number wrote to us
DOSE, ASK = (("tbs_taken", "Taken", "taken"), ("tbs_not_taken", "Not taken", "not_taken"), ("tbs_unwell", "I feel unwell", "side_effect")), "dose_reminder missed_dose dose_repeat".split()
BUTTONS = {t: DOSE for t in ASK} | {"health_checkin": (("tbs_well", "I am well", "well"), ("tbs_unwell", "I am not well", "side_effect"), ("tbs_call", "Call me", "call_me"))}
WITH_QR = ("voucher_issued", "voucher_issued_home", "voucher_lab_changed", "voucher_lab_changed_home", "voucher_visit_changed")
REPORTS = ("result_shared", "result_corrected")
# Words that an approved template leaves open as a value. They are the wording of the agreed prototype; nobody types them in.
# "coordinator " ends with a space because the provider's template "report" has none after that value.
FIXED = {"tpt_start": {"word_tb": "TB"}, "dose_taken_reply": {"word_completed": "completed"},
         "dose_not_taken_reply": {"word_today": "today", "word_coordinator": "coordinator", "word_double": "double"},
         "followup_taken_reply": {"word_confirming": "confirming"}, "followup_not_taken_reply": {"word_today": "today", "word_coordinator_space": "coordinator "}}
# Values saved with a message only for a template to use: they are not in our own text
EXTRA = {"tpt_start": ("every_dose_weekly",), "consult_choose_time": ("test",), "dose_taken_reply": ("next_date",), "consult_link_patient": ("date_time",), "consult_link_doctor": ("end_time",)} | {t: ("voucher_details",) for t in WITH_QR}
# Our own texts that are complete without a template. The others need something that is not built (a choice of times, a video link, a prescription file).
ORDINARY = {*BUTTONS, *WITH_QR, *REPORTS, "welcome", "test_done", "voucher_reminder", "voucher_reminder_home", "appointment_booked", "appointment_changed", "appointment_cancelled",
            "appointment_reminder", "visit_confirmed", "tpt_start", "tpt_ongoing_enrolled", "tpt_schedule_updated", "tpt_missed_review", "tpt_complete", "dose_side_effect", "dose_taken_reply", "dose_not_taken_reply", "followup_taken_reply", "followup_not_taken_reply", "forgot_reply", "refill_reply",
            "checkin_well_reply", "call_me_reply", "already_answered"}
# Ordinary messages that go out even with ordinary messages switched off: each is the direct answer to the person's own tap,
# so the 24-hour window is open. The list of a doctor's times has no template: WhatsApp templates cannot carry a list.
ANSWER_TO_TAP = ("consult_slot_list",)
STUCK_MINUTES = 5                             # a message being sent for longer than this: we do not know what happened to it
LINK_MINUTES = 60
BLOCKED_VALUES = {"result": "contains_result"}          # a test result is never sent on WhatsApp (shared phones)
RANK = {"Queued": 0, "Sending": 1, "Unknown": 1, "Failed": 1, "Sent": 2, "Delivered": 3, "Read": 4}

# What staff see in the message list
REASONS = {
    "before_switch_on": "Saved before WhatsApp was switched on", "sms_not_available": "No WhatsApp. SMS is not available: please call", "not_a_test_number": "This number does not get messages yet: registered before sending was opened, or not on the test list",
    "no_consent": "No consent recorded", "number_changed": "The number has changed since", "not_needed": "No longer needed", "too_late": "Too late to send",
    "template_off": "This message has no signed-off WhatsApp template", "language_not_ready": "No signed-off template in this person's language", "contains_result": "It contains a test result",
    "meet_not_connected": "Google Meet is not connected, so the link is not real", "values_missing": "A value is missing", "no_public_address": "The address for QR pictures is not set",
    "window_closed": "No signed-off WhatsApp template, and the person has not written to us in the last 24 hours", "reports_off": "Sending lab reports is off",
    "answer_unclear": "WhatsApp may have received it. Please check with the person before sending again", "id_repeated": "WhatsApp may have received it. Please check with the person before sending again",
}


def change_mode(db: Session) -> str:
    """When the mode changes (off, test, live), everything still waiting is held. So switching on never releases old messages."""
    state = db.scalar(select(m.SenderState).where(m.SenderState.sender_state_id == 1).with_for_update())
    if state is None:
        state = m.SenderState(sender_state_id=1, mode="off")
        db.add(state); db.flush()
    if state.mode != settings.whatsapp_mode:
        db.execute(update(L).where(L.delivery_status == "Queued").values(delivery_status="Held", error_code="before_switch_on"))
        db.add(m.ActivityLog(user_name="System", app="System", action="Settings", detail=f"WhatsApp sending changed from {state.mode} to {settings.whatsapp_mode}"))
        state.mode, state.changed_at = settings.whatsapp_mode, utcnow()
    return state.mode


def still_needed(db: Session, msg: m.MessageLog, ben: m.Beneficiary, values: dict) -> bool:
    """Is what the message says still true at this moment?"""
    t = msg.template_id or ""
    if t in ("dose_reminder", "missed_dose", "dose_repeat"):
        dose = db.get(m.DoseLog, msg.dose_id) if msg.dose_id else None
        course = db.get(m.TptCourse, dose.course_id) if dose else None
        if not course or course.status != "On treatment" or course.beneficiary_id != ben.beneficiary_id: return False
        if t == "dose_repeat": return dose.due_date == local_today() and (dose.status == "Pending" or said_not_taken(dose))
        return dose.status == "Pending" if t == "dose_reminder" else (dose.status == "Missed" and dose.reason_not_taken == "No reply")
    if t in ("dose_taken_reply", "dose_not_taken_reply", "followup_taken_reply", "followup_not_taken_reply"):
        dose = db.get(m.DoseLog, msg.dose_id) if msg.dose_id else None
        return bool(dose and dose.status == ("Missed" if "not_taken" in t else "Taken"))
    if t == "test_done":
        v = db.get(m.Voucher, msg.ref_id)
        return bool(v and v.status == "Report pending")
    if t in REPORTS:                # only the latest report, never one that has been corrected since
        done = db.scalar(select(m.LabResult.status).where(m.LabResult.voucher_id == msg.ref_id))
        newer = db.scalar(select(L.message_id).where(L.ref_type == "voucher", L.ref_id == msg.ref_id, L.template_id.in_(REPORTS), L.message_id > msg.message_id).limit(1))
        return done in ("Complete", "Edited") and not newer
    if t.startswith("appointment_") or t == "visit_confirmed":
        x = db.get(m.Appointment, int(msg.ref_id)) if (msg.ref_id or "").isdigit() else None
        wanted = {"appointment_cancelled": "Cancelled", "visit_confirmed": "Done"}.get(t, "Scheduled")
        return bool(x and x.status == wanted and x.starts_at.isoformat() == values.get("_at"))
    if t == "forgot_reply":             # it promises a second reminder today
        dose = db.get(m.DoseLog, msg.dose_id) if msg.dose_id else None
        return bool(dose and dose.due_date == local_today() and said_not_taken(dose))
    if t in ("tpt_start", "tpt_ongoing_enrolled", "tpt_schedule_updated", "tpt_missed_review", "health_checkin"):
        course = db.get(m.TptCourse, int(msg.ref_id)) if (msg.ref_id or "").isdigit() else None
        return bool(course and course.status == "On treatment")
    if t.startswith("voucher_"):
        v = db.get(m.Voucher, msg.ref_id)
        newer = db.scalar(select(L.message_id).where(L.ref_type == "voucher", L.ref_id == msg.ref_id, L.template_id.in_(WITH_QR), L.message_id > msg.message_id).limit(1))
        if t == "voucher_reminder_home" and not (v and v.visit_mode == "Home" and v.visit_on and v.visit_on.isoformat() == values.get("_on")): return False
        return bool(v and v.status == "Issued" and not newer)               # a newer message may name another lab
    if t.startswith("consult_"):
        c = db.get(m.Teleconsult, msg.ref_id)
        if not c: return False
        if t in ("consult_doctor_times", "consult_choose_time"):
            return c.status == ("Awaiting doctor" if t == "consult_doctor_times" else "Awaiting patient")
        if t == "consult_outcome_ask":       # nobody has recorded the outcome yet, and the call was at this time
            return c.status == "Scheduled" and bool(c.scheduled_at) and c.scheduled_at.isoformat() == values.get("_at")
        if t == "consult_thanks": return c.status == "Completed"
        if t == "consult_slot_list": return c.status == "Awaiting patient"       # the times may have changed since: each pick is checked again
        if t.endswith("_reply"): return True          # our answer to the doctor's tap
        if has_real_link(c) and values.get("meet_link") and values["meet_link"] != c.meet_link: return False      # the coordinator has changed the link since
        return c.status == "Scheduled" and bool(c.scheduled_at) and c.scheduled_at.isoformat() == values.get("_at")
    return True


def real_meet_link(db: Session, msg: m.MessageLog, values: dict) -> bool:
    """Does this message carry the consultation's real link (pasted by the coordinator or made by Google Meet), not the made-up room code?"""
    c = db.get(m.Teleconsult, msg.ref_id) if msg.ref_type == "consult" and msg.ref_id else None
    return bool(c and has_real_link(c) and values.get("meet_link") == c.meet_link)


def said_not_taken(dose: m.DoseLog) -> bool:
    return dose.status == "Missed" and dose.reported_via == "WhatsApp" and dose.reason_not_taken == "Not taken"


def test_numbers(db: Session) -> set[str]:
    """Who may get messages in test mode: the numbers set on the server, and those a Super Admin has added in Settings. Their owners have agreed."""
    extra = db.scalar(select(m.Setting.value).where(m.Setting.setting_key == "whatsappTestNumbers")) or ""
    return set(settings.test_number_list) | {n for n in re.split(r"[\s,;]+", extra.strip('"')) if re.fullmatch(r"[6-9][0-9]{9}", n)}


CHECK_ACCOUNTS = ("qa.coord",)       # deploy/e2e_staging.py registers people with made-up numbers through this account


def open_from(db: Session) -> datetime | None:
    """Set in Settings: from this moment (UTC), everyone newly registered gets messages, not only the listed numbers."""
    value = (db.scalar(select(m.Setting.value).where(m.Setting.setting_key == "whatsappOpenFrom")) or "").strip('"')
    try:
        return datetime.fromisoformat(value) if value else None
    except ValueError:
        return None


def may_get(db: Session, msg: m.MessageLog, ben: m.Beneficiary | None) -> bool:
    """A listed number always. Otherwise only the person themself, if registered after sending was opened to everyone.
    People registered before that are sample records, and those registered by the account our own release checks use have made-up numbers."""
    if msg.recipient_mobile in test_numbers(db): return True
    since = open_from(db)
    if not since or not ben or msg.recipient != "beneficiary" or ben.created_at < since: return False
    by = db.get(m.AppUser, ben.registered_by) if ben.registered_by else None
    return not (by and by.username in CHECK_ACCOUNTS)


def window_open(db: Session, mobile: str) -> bool:
    """Did this number write to us in the last 24 hours?"""
    I = m.WhatsappIncoming  # noqa: E741
    at = db.scalar(select(func.max(func.coalesce(I.written_at, I.received_at))).where(I.mobile == mobile))
    return bool(at and at > utcnow() - WINDOW)


def _ordinary(db: Session, msg: m.MessageLog, values: dict, why: str) -> tuple[str, str] | tuple[None, None]:
    """No signed-off template. Can it go as an ordinary message instead? `why` is the reason to show if ordinary messages are not used for it."""
    if msg.template_id not in ANSWER_TO_TAP and (not settings.whatsapp_session_messages or msg.template_id not in ORDINARY): return "Held", why
    if (msg.language or "English") != "English" and not settings.whatsapp_english_for_all: return "Held", "language_not_ready"
    if not window_open(db, msg.recipient_mobile): return "Held", "window_closed"
    if values.get("result") and str(values["result"]) in (msg.body or ""): return "Held", "contains_result"
    if not (msg.body or "").strip() or re.search(r"\{\{\w+\}\}", msg.body): return "Held", "values_missing"
    if msg.template_id in REPORTS and not settings.whatsapp_send_reports: return "Held", "reports_off"
    if msg.template_id in (*WITH_QR, *REPORTS) and not _public_address(): return "Held", "no_public_address"
    return None, None


def _public_address() -> bool:
    return bool(settings.public_base_url) and (settings.public_base_url.startswith("https://") or settings.environment == "local")


def _present_number(db: Session, msg: m.MessageLog, ben: m.Beneficiary) -> bool:
    if msg.recipient == "beneficiary":
        return msg.recipient_mobile == ben.whatsapp_no
    if msg.recipient == "coordinator":
        fac = db.get(m.Facility, ben.facility_id)
        user = db.get(m.AppUser, fac.coordinator_user_id) if fac.coordinator_user_id else None
        return bool(user and user.status == "Active" and user.mobile == msg.recipient_mobile)
    c = db.get(m.Teleconsult, msg.ref_id) if msg.ref_type == "consult" else None
    doctor = db.get(m.Doctor, c.doctor_id) if c else None
    return bool(doctor and doctor.is_active and doctor.mobile == msg.recipient_mobile)


def check_message(db: Session, msg: m.MessageLog) -> tuple[str, str] | tuple[None, m.ProviderTemplate | None]:
    """(new status, reason) if the message must not be sent; otherwise (None, the template to use, or None for an ordinary message)."""
    now, values = utcnow(), json.loads(msg.params_json or "{}") | FIXED.get(msg.template_id or "", {})
    ben = db.get(m.Beneficiary, msg.beneficiary_id) if msg.beneficiary_id else None
    if msg.expires_at is None or msg.expires_at < now: return "Expired", "too_late"
    if settings.whatsapp_mode == "test" and not may_get(db, msg, ben): return "Held", "not_a_test_number"
    if msg.recipient == "writer":           # an automatic reply to whoever wrote to us: a fixed text with nothing personal in it
        if not settings.whatsapp_session_messages or not (msg.template_id or "").startswith("reply_") or values or "{{" in (msg.body or "{{"): return "Held", "template_off"
        return (None, None) if window_open(db, msg.recipient_mobile) else ("Held", "window_closed")
    if not ben or ben.is_deleted or not db.scalar(select(m.Consent.consent_id).where(m.Consent.beneficiary_id == ben.beneficiary_id).limit(1)): return "Held", "no_consent"
    if not _present_number(db, msg, ben): return "Held", "number_changed"
    if not still_needed(db, msg, ben, values): return "Held", "not_needed"
    tpl = _signed_off(db, msg.template_id, msg.language or "English")
    if not (tpl and tpl.is_active):
        english = _signed_off(db, msg.template_id, "English")
        if not (english and english.is_active): return _ordinary(db, msg, values, "template_off")
        if not settings.whatsapp_english_for_all: return "Held", "language_not_ready"
        tpl = english
    names = json.loads(tpl.value_names_json)
    if blocked := next((BLOCKED_VALUES[n] for n in names if n in BLOCKED_VALUES), None): return "Held", blocked
    if ("meet_link" in names or "meet_link" in values) and not real_meet_link(db, msg, values): return "Held", "meet_not_connected"   # a placeholder code is never sent
    if any(not clean_value(values.get(n)) for n in names): return "Held", "values_missing"
    if tpl.header == "qr":
        if not _public_address(): return "Held", "no_public_address"
        if msg.ref_type != "voucher" or msg.template_id in REPORTS: return "Held", "values_missing"
    if tpl.header == "pdf":
        if not settings.whatsapp_send_reports: return "Held", "reports_off"
        if not _public_address(): return "Held", "no_public_address"
        if msg.template_id not in REPORTS: return "Held", "values_missing"
    return None, tpl


def _signed_off(db: Session, template_id: str | None, language: str) -> m.ProviderTemplate | None:
    """The signed-off template for this message and language. A voucher message for a home visit has the same values as the one for a lab visit
    (the line with the test and the lab says "at your home by ..."), so without one of its own it uses the lab-visit message's template."""
    if not template_id: return None
    tpl = db.get(m.ProviderTemplate, (template_id, language))
    if not (tpl and tpl.is_active) and template_id in WITH_QR and template_id.endswith("_home"):
        base = db.get(m.ProviderTemplate, (template_id.removesuffix("_home"), language))
        if base and base.is_active: return base
    return tpl


def clean_value(value) -> str:
    """WhatsApp does not accept line breaks, tabs or long runs of spaces in a value."""
    return " ".join(str(value if value is not None else "").split())


def spaced(body: str, values: list[str]) -> list[str]:
    """Some approved templates have no space between a word and a value ("as advised by{{2}}"). The space then goes into the value."""
    out = []
    for i, v in enumerate(values, 1):
        mark = re.escape("{{%d}}" % i)
        if re.search(r"\w" + mark, body) and not v.startswith(" "): v = " " + v
        if re.search(mark + r"\w", body) and not v.endswith(" "): v += " "
        out.append(v)
    return out


def fill(body: str, values: list[str]) -> str:
    """Puts the values in all at once, so a value that happens to contain {{2}} is left as it is."""
    return re.sub(r"\{\{(\d+)\}\}", lambda x: values[int(x.group(1)) - 1], body)


def new_link(db: Session, voucher_id: str, message_id: int) -> str:
    """A new random link to one QR picture or report. Earlier links for the same message stop working."""
    db.execute(update(m.MediaLink).where(m.MediaLink.message_id == message_id, m.MediaLink.withdrawn_at.is_(None)).values(withdrawn_at=utcnow()))
    token = secrets.token_urlsafe(32)
    db.add(m.MediaLink(token_hash=hashlib.sha256(token.encode()).hexdigest(), voucher_id=voucher_id, message_id=message_id, expires_at=utcnow() + timedelta(minutes=LINK_MINUTES)))
    return f"{settings.public_base_url.rstrip('/')}/media/{token}"


def _claim(make_session) -> tuple[int, wa.Outgoing] | bool:
    """Takes the next message and marks it Sending before anything leaves. A second sender cannot take the same one.
    Returns False when there is nothing left, True when a message was looked at but may not be sent."""
    with make_session() as db:
        now = utcnow()
        if change_mode(db) == "off":
            db.commit()
            return False
        msg = db.scalar(select(L).where(L.delivery_status == "Queued", L.channel == "WhatsApp", or_(L.send_after.is_(None), L.send_after <= now))
                        .order_by(L.message_id).limit(1).with_for_update(skip_locked=True))
        if msg is None:
            db.commit()
            return False
        status, why = check_message(db, msg)
        if status:
            msg.delivery_status, msg.error_code = status, why
            db.commit()
            return True
        tpl, data = why, json.loads(msg.params_json or "{}")
        link = lambda: new_link(db, msg.ref_id, msg.message_id)  # noqa: E731
        if tpl is None:
            buttons, rows = BUTTONS.get(msg.template_id, ()), tuple(tuple(r[:3]) for r in data.get("_rows", ()))         # rows: (ID, title, description, meaning)
            out = wa.Outgoing(to=msg.recipient_mobile, template_name="", provider_template_id="", language="en", values=[], text=msg.body, buttons=tuple((i, words) for i, words, _ in buttons),
                              image_url=link() + ".png" if msg.template_id in WITH_QR else None, document_url=link() + ".pdf" if msg.template_id in REPORTS else None,
                              rows=rows, list_button=data.get("_list_button", "") if rows else "")
            meanings = {i: meaning for i, _, meaning in buttons} | {r[0]: r[3] for r in data.get("_rows", ())}
            msg.buttons_json = json.dumps(meanings) if meanings else None
            msg.delivery_status, msg.claimed_at, msg.error_code, msg.attempts = "Sending", now, None, msg.attempts + 1
            db.commit()
            return msg.message_id, out
        fixed = FIXED.get(msg.template_id, {})
        values = spaced(tpl.approved_body, [fixed[n] if n in fixed else clean_value(data[n]) for n in json.loads(tpl.value_names_json)])
        out = wa.Outgoing(to=msg.recipient_mobile, template_name=tpl.provider_name, provider_template_id=tpl.provider_template_id, values=values,
                          language=wa.catalogue().get(tpl.provider_name, {}).get("language", "en"), image_url=link() + ".png" if tpl.header == "qr" else None,
                          document_url=link() + ".pdf" if tpl.header == "pdf" else None)
        msg.body, msg.buttons_json = fill(tpl.approved_body, values), tpl.buttons_json       # the log shows what was really sent
        msg.delivery_status, msg.claimed_at, msg.error_code, msg.attempts = "Sending", now, None, msg.attempts + 1
        db.commit()
        return msg.message_id, out


def _finish(make_session, message_id: int, status: str, code: str | None = None, provider_id: str | None = None) -> None:
    with make_session() as db:
        msg = db.scalar(select(L).where(L.message_id == message_id).with_for_update())
        if msg.delivery_status not in ("Sending", "Unknown"): return
        now = utcnow()
        if status == "Queued":
            if msg.delivery_status == "Unknown": return          # already given up on: never goes back to waiting
            if msg.attempts > len(WAIT_MINUTES): status = "Failed"
            else: msg.send_after = now + timedelta(minutes=WAIT_MINUTES[msg.attempts - 1])
        msg.delivery_status, msg.error_code, msg.claimed_at = status, code, None
        if status == "Sent": msg.sent_to_provider_at, msg.provider_message_id = now, provider_id
        db.commit()


def apply_status(msg: m.MessageLog, status: str, code: str | None) -> bool:
    """Delivery news can come late or in the wrong order, so a status only moves forward. News that it arrived beats "Failed"."""
    if status == "Failed":
        if msg.delivery_status not in ("Sending", "Unknown", "Sent"): return False
        msg.delivery_status, msg.error_code = "Failed", f"provider:{code}"[:60] if code else "provider"
        return True
    if msg.delivery_status not in RANK or RANK[status] <= RANK[msg.delivery_status] or (msg.delivery_status == "Failed" and status == "Sent"): return False
    msg.delivery_status, msg.error_code = status, None
    return True


def catch_up(make_session) -> None:
    """Messages stuck while being sent, and delivery news that came before we had saved the message's ID."""
    with make_session() as db:
        db.execute(update(L).where(L.delivery_status == "Sending", L.claimed_at < utcnow() - timedelta(minutes=STUCK_MINUTES)).values(delivery_status="Unknown", error_code="answer_unclear", claimed_at=None))
        E = m.WebhookEvent
        for e, msg in db.execute(select(E, L).join(L, L.provider_message_id == E.provider_message_id).where(E.outcome == "Waiting", E.kind == "status").order_by(E.webhook_event_id).limit(200)).all():
            e.outcome = "Applied" if apply_status(msg, e.status, e.error_code) else "No change"
        db.commit()


def tick(make_session, provider=None, limit: int = 50) -> int:
    """One round. Returns how many messages were handed to the provider."""
    provider, sent = provider or wa.get_provider(), 0
    with make_session() as db:
        mode = change_mode(db)
        db.commit()
    catch_up(make_session)
    if mode == "off" or provider is None:
        return 0
    for _ in range(limit):
        job = _claim(make_session)
        if job is False: break
        if job is True: continue
        message_id, out = job
        try:
            provider_id = str(provider.send(out) or "")
            if not provider_id or len(provider_id) > 80: raise ValueError("no usable message ID")
        except wa.TryLater as e:
            _finish(make_session, message_id, "Queued", e.code)
        except wa.Refused as e:
            _finish(make_session, message_id, "Failed", f"provider:{e.code}"[:60])
        except Exception as e:                           # we cannot tell whether it was taken, so it is not sent again
            log.warning("message %s: unclear answer from the provider (%s)", message_id, type(e).__name__)
            _finish(make_session, message_id, "Unknown", "answer_unclear")
        else:
            try:
                _finish(make_session, message_id, "Sent", provider_id=provider_id)
            except IntegrityError:                       # the provider gave an ID that another message already has
                log.error("message %s: the provider repeated a message ID", message_id)
                _finish(make_session, message_id, "Unknown", "id_repeated")
            sent += 1
    return sent


def label(x: m.MessageLog) -> str:
    """'Sent' only if the provider accepted it. A failed message may have been accepted first, but it did not arrive."""
    if x.delivery_status in ("Sent", "Delivered", "Read"): return "Sent"
    return {"Queued": "Waiting", "Sending": "Waiting", "Unknown": "Not certain"}.get(x.delivery_status, "Not sent")


def counts(db: Session) -> dict:
    return dict(db.execute(select(L.delivery_status, func.count()).group_by(L.delivery_status)).all())


