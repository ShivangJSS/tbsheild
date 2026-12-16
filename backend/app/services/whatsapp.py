"""The line between TB Shield and a WhatsApp provider.

Everything else uses only this file's neutral shapes: Outgoing, Event and the three errors. There is a fake provider for tests, and
the sending half of the real one (DirectApiProvider), made from its 14 template samples and one real reply. Its error replies are
not known, so it can be used only for the test numbers, not live (config.py refuses). The webhook reads our own format and Meta's published one. The
provider has not yet confirmed that it passes Meta's calls on unchanged."""
import hashlib
import hmac
import json
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

import httpx

from ..config import settings
from ..security import utcnow

log = logging.getLogger("tbshield.provider")         # never a phone number, a message ID or the words of a message

ACTIONS = ("taken", "not_taken", "side_effect", "call_me", "well", "ok", "forgot", "medicine_finished",      # what a button can mean
           "reschedule", "prescription", "share_times", "doctor_unavailable", "consult_done", "consult_no_show",      # teleconsultation (15 Dec 2026)
           "view_slots", "pick_slot", "no_slot")
# Which message each teleconsultation meaning belongs to. A tap with it under any other message changes nothing.
CONSULT_ACTIONS = {"reschedule": "consult_link_patient", "prescription": "eprescription", "share_times": "consult_doctor_times",
                   "doctor_unavailable": "consult_doctor_times", "consult_done": "consult_outcome_ask", "consult_no_show": "consult_outcome_ask",
                   "view_slots": "consult_choose_time", "pick_slot": "consult_slot_list", "no_slot": "consult_slot_list"}
STATUSES = ("Sent", "Delivered", "Read", "Failed")
REPORT_FILE = "Lab-report.pdf"          # no name or test in the file name: phones are shared


@dataclass(frozen=True)
class Outgoing:
    to: str                    # 10 digits; the adapter adds the country code if the provider wants it
    template_name: str
    provider_template_id: str
    language: str              # the provider's code, such as "en"
    values: list[str]
    image_url: str | None = None
    document_url: str | None = None
    text: str | None = None                        # set: an ordinary message, allowed for 24 hours after the number wrote to us. No template is used
    buttons: tuple[tuple[str, str], ...] = ()      # ordinary messages only, up to 3: (ID, words on the button)
    rows: tuple[tuple[str, str, str], ...] = ()    # ordinary list message only, up to 10: (ID, title up to 24 letters, description up to 72)
    list_button: str = ""                          # with rows: the words on the button that opens the list


class SendError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code[:60]


class TryLater(SendError):
    """The provider clearly did NOT take the message (for example "too many requests"). It is safe to try again."""


class Refused(SendError):
    """The provider clearly refused the message. Trying again would not help."""


# Any other error, such as a lost connection, means we cannot tell whether the message was taken. It is never sent again by itself.


class FakeProvider:
    """Keeps messages in memory and contacts nobody. Tests set `answer` to act out problems."""

    def __init__(self):
        self.sent: list[Outgoing] = []
        self.answer = None                     # a function (Outgoing) -> message ID, or one that raises an error

    def send(self, out: Outgoing) -> str:
        self.sent.append(out)
        return self.answer(out) if self.answer else f"fake-{hashlib.sha256(f'{id(self)}-{len(self.sent)}'.encode()).hexdigest()[:24]}"


# The only fields of an unclear reply whose values are logged: status and error words. Not "to", "id", "wa_id", "input" or any other.
SAFE_REPLY_FIELDS = {"status", "statuscode", "status_code", "errorcode", "error_code", "message_status", "code", "error", "message", "msg", "title", "type", "details", "error_subcode", "error_user_title", "error_user_msg", "reason", "description", "success"}


class DirectApiProvider:
    """The provider's "directApi". Templates are built like its samples for the 14 templates (30 Nov 2026). Ordinary messages (text, reply
    buttons, picture, document) and a document in a template are built like its Postman file; no real one has been sent yet."""

    def __init__(self, client: httpx.Client | None = None):
        # No redirects and no proxy from the environment: the key goes to the confirmed address only.
        self.client = client or httpx.Client(timeout=httpx.Timeout(20, connect=5), follow_redirects=False, trust_env=False)

    @staticmethod
    def body(out: Outgoing) -> dict:
        if out.text is not None: return DirectApiProvider.ordinary(out)
        parts = []
        if (known := catalogue().get(out.template_name)) and (known["header"] == "image") != bool(out.image_url):
            raise Refused("picture_missing" if not out.image_url else "picture_not_allowed")         # nothing has been sent
        if known and (known["header"] == "document") != bool(out.document_url): raise Refused("document_missing" if not out.document_url else "document_not_allowed")
        if known and len(out.values) != known["values"]: raise Refused("wrong_number_of_values")
        if out.image_url: parts.append({"type": "HEADER", "parameters": [{"type": "image", "image": {"link": out.image_url}}]})
        if out.document_url: parts.append({"type": "HEADER", "parameters": [{"type": "document", "document": {"link": out.document_url, "filename": REPORT_FILE}}]})
        if out.values: parts.append({"type": "BODY", "parameters": [{"type": "text", "text": v} for v in out.values]})
        template = {"language": {"policy": "deterministic", "code": out.language}, "name": out.template_name}
        if parts: template["components"] = parts
        return {"messaging_product": "whatsapp", "to": "91" + out.to, "type": "template", "template": template}

    @staticmethod
    def ordinary(out: Outgoing) -> dict:
        media = bool(out.image_url or out.document_url)
        if len(out.text) > (1024 if media or out.buttons else 4096): raise Refused("text_too_long")
        if len(out.buttons) > 3 or any(not 0 < len(words) <= 20 for _, words in out.buttons) or (media and out.buttons): raise Refused("buttons_not_allowed")
        base = {"messaging_product": "whatsapp", "recipient_type": "individual", "to": "91" + out.to}
        if out.image_url: return base | {"type": "image", "image": {"caption": out.text, "link": out.image_url}}
        if out.document_url: return base | {"type": "document", "document": {"caption": out.text, "link": out.document_url, "filename": REPORT_FILE}}
        if out.rows:
            if media or out.buttons or not 0 < len(out.rows) <= 10 or not 0 < len(out.list_button) <= 20 or len({i for i, _, _ in out.rows}) != len(out.rows) \
                    or any(not 0 < len(i) <= 200 or not 0 < len(title) <= 24 or len(about) > 72 for i, title, about in out.rows): raise Refused("list_not_allowed")
            return base | {"type": "interactive", "interactive": {"type": "list", "body": {"text": out.text}, "action": {"button": out.list_button, "sections": [
                {"title": "Times", "rows": [{"id": i, "title": title} | ({"description": about} if about else {}) for i, title, about in out.rows]}]}}}
        if out.buttons:
            return base | {"type": "interactive", "interactive": {"type": "button", "body": {"text": out.text},
                           "action": {"buttons": [{"type": "reply", "reply": {"id": i, "title": words}} for i, words in out.buttons]}}}
        return base | {"type": "text", "text": {"body": out.text}}

    @staticmethod
    def message_id(answer: httpx.Response) -> str:
        """Only the replies seen in real sends count as taken: HTTP 200 and one message with its ID, either "accepted" (30 Nov 2026) or with no status word (4 Dec 2026). "Accepted" is not
        "delivered". Error replies are not known, so anything else is unclear: the sender marks it Unknown and never sends it again by itself."""
        if answer.status_code == 200:
            try:
                (msg,) = answer.json()["messages"]
                # 4 Dec 2026: for a template in the Marketing category the reply has the ID but no "message_status" at all, and the message arrives.
                # Any other status word (for example one that says it is held back) is still unclear.
                if msg.get("message_status", "accepted") == "accepted" and isinstance(msg["id"], str) and msg["id"].strip(): return msg["id"]
            except (ValueError, KeyError, TypeError, AttributeError):
                pass
        log.warning("unclear reply from the provider: %s", DirectApiProvider.shape(answer))
        raise ValueError("unclear reply")          # no details: they could contain a phone number

    @staticmethod
    def shape(answer: httpx.Response) -> str:
        """What an unclear reply looks like, so the cause can be found, without anything private: the HTTP status, the names of its fields, and its
        short words of status or error with every long number and message ID taken out. Never the whole reply."""
        def clean(v) -> str:
            v = re.sub(r"wamid\.\S+", "<id>", str(v))
            return re.sub(r"\d{5,}", "<number>", re.sub(r"[^\x20-\x7e]", " ", v))[:160]

        def names(x, depth=0) -> str:
            if isinstance(x, dict) and depth < 3:
                return "{" + ", ".join(f"{clean(k)[:30]}{names(v, depth + 1)}" for k, v in list(x.items())[:12]) + "}"
            if isinstance(x, list): return f"[{len(x)}]" + (names(x[0], depth + 1) if x and depth < 3 else "")
            return ""

        def words(x, found, depth=0):
            if isinstance(x, dict) and depth < 4:
                for k, v in list(x.items())[:20]:
                    if isinstance(v, (str, int, float, bool)) and str(k).lower() in SAFE_REPLY_FIELDS: found.append(f"{clean(k)[:30]}={clean(v)}")
                    else: words(v, found, depth + 1)
            elif isinstance(x, list) and depth < 4:
                for v in x[:3]: words(v, found, depth + 1)
            return found
        kind = clean(answer.headers.get("content-type", "none"))[:40]
        try:
            data = answer.json()
        except ValueError:
            return f"HTTP {answer.status_code}, {kind}, not JSON, {len(answer.content)} bytes"
        return f"HTTP {answer.status_code}, {kind}, fields {names(data) or type(data).__name__}; {'; '.join(words(data, [])[:12]) or 'no status or error words'}"

    def post(self, out: Outgoing) -> httpx.Response:
        try:
            return self.client.post(settings.whatsapp_api_url, json=self.body(out),
                                      headers={"wabaNumber": settings.whatsapp_waba_number, "Key": settings.whatsapp_api_key.get_secret_value()})
        except (httpx.ConnectError, httpx.ConnectTimeout) as e:      # never connected, so the message cannot have been taken
            raise TryLater("no_connection") from e

    def send(self, out: Outgoing) -> str:
        return self.message_id(self.post(out))


@lru_cache(maxsize=1)
def get_provider():
    if settings.whatsapp_provider == "directapi": return DirectApiProvider()
    return FakeProvider() if settings.whatsapp_provider == "fake" and settings.environment == "local" else None


@lru_cache(maxsize=1)
def catalogue() -> dict[str, dict]:
    """The provider's templates that we know, by name, with the wording, buttons and status from its own template list (14 read on 1 Dec 2026, 22 more on 4 Dec, the report template with a PDF on 7 Dec).
    What each value means is NOT known from that list: someone at REACH decides it on the Templates screen.
    scripts/whatsapp_templates_check.py compares this file with the provider's list."""
    return {t["name"]: t for t in json.loads((Path(__file__).resolve().parents[1] / "data" / "whatsapp_templates.json").read_text())}


# ---------------------------------------------------------------- calls from the provider
@dataclass(frozen=True)
class Event:
    kind: str                              # status | button | text
    key: str                               # fingerprint: the same event again has the same one
    provider_message_id: str | None        # status: the message it is about. Reply: the message it answers
    status: str | None = None
    error_code: str | None = None
    mobile: str | None = None
    button: str | None = None              # the provider's button ID
    # Replies only: what kind of message it is, its own ID, and its words. Not printed, so the words cannot end up in a log
    message_kind: str | None = field(default=None, compare=False)
    own_id: str | None = field(default=None, compare=False, repr=False)
    words: str | None = field(default=None, compare=False, repr=False)
    written_at: datetime | None = field(default=None, compare=False)       # the time WhatsApp gives


def plain_mobile(value) -> str | None:
    """+91 98400 12345, 919840012345 or 9840012345 -> 9840012345. Anything else is not used."""
    digits = "".join(c for c in str(value or "") if c.isascii() and c.isdigit())
    if len(digits) == 12 and digits.startswith("91"): digits = digits[2:]
    return digits if len(digits) == 10 and digits[0] in "6789" else None


class NotSetUp(Exception):
    """A setting is missing, so the call cannot be handled safely. The provider can send it again later."""


def genuine(raw: bytes, headers) -> bool:
    """Exactly one way is accepted, the one in the settings. Signature: HMAC-SHA256 over the exact body, as Meta does. Token: the secret in X-Webhook-Token or in Authorization: Bearer,
    for providers that cannot sign (it does not protect the contents, so a signature is better)."""
    if settings.whatsapp_webhook_auth == "token":
        secret, bearer = settings.whatsapp_webhook_secret.encode(), headers.get("authorization", "")
        given = [headers.get("x-webhook-token", ""), bearer[7:].strip() if bearer[:7].lower() == "bearer " else ""]   # some gateways can only send a Bearer token
        return bool(secret) and any([hmac.compare_digest(secret, g.encode("utf-8", "replace")) for g in given])
    signature = headers.get("x-hub-signature-256") or headers.get("x-signature-256", "")
    expected = "sha256=" + hmac.new(settings.whatsapp_webhook_secret.encode(), raw, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected.encode(), signature.encode("utf-8", "replace"))


# Where a gateway might put a secret by mistake. Only these fixed names are ever logged, never a value or an unknown name (which could itself be the secret).
OTHER_PLACES = ("authorization", "x-api-key", "api-key", "apikey", "key", "token", "x-token", "x-auth-token", "webhook-token", "x-webhook-secret", "x-webhook-key",
                "x-verify-token", "verify-token", "x-webhook-signature", "x-signature")


def clues(raw: bytes, headers) -> str:
    """For a refused call: what could help the gateway team find the mistake. It changes nothing: the call is still refused."""
    here, secret = [n for n in OTHER_PLACES if n in headers], settings.whatsapp_webhook_secret.encode()
    same = [n for n in here if hmac.compare_digest(headers[n].removeprefix("Bearer ").strip().encode("utf-8", "replace"), secret)]
    return (f"Other known headers: {', '.join(here) or 'none'}. Our token is in: {', '.join(same) or 'none of them'}. "
            f"Looks like a WhatsApp call: {'yes' if b'whatsapp_business_account' in raw else 'no'}. {unproved(raw)}")


def unproved(raw: bytes) -> str:
    """What a refused call claims, in fixed words and numbers only (no IDs, phone numbers or text). It is not proved genuine, so nothing is done with it."""
    try:
        values = [_dict(c.get("value")) for e in _items(json.loads(raw).get("entry")) for c in _items(e.get("changes"))] if len(raw) <= 200_000 else []
    except (ValueError, TypeError, AttributeError, RecursionError):
        values = []
    said, codes = [], set()
    for st in [s for v in values for s in _items(v.get("statuses"))][:50]:
        said.append(st.get("status") if st.get("status") in META_STATUS else "other")
        codes |= {e["code"] for e in _items(st.get("errors")) if type(e.get("code")) is int and 0 <= e["code"] < 10_000_000}
    incoming = sum(len(_items(v.get("messages"))) for v in values)
    counted = ", ".join(f"{k} x{said.count(k)}" for k in dict.fromkeys(said)) or "none"
    return f"It claims (not proved, nothing done): statuses {counted}; error codes {', '.join(map(str, sorted(codes))) or 'none'}; incoming messages {incoming}"


META_STATUS = {"sent": "Sent", "delivered": "Delivered", "read": "Read", "failed": "Failed"}


def _dict(x) -> dict:
    return x if isinstance(x, dict) else {}


def _items(x) -> list[dict]:
    return [i for i in x if isinstance(i, dict)] if isinstance(x, list) else []


def _id(x) -> str | None:
    """A message ID is used whole or not at all: a shortened one could match the wrong message."""
    return x if isinstance(x, str) and re.fullmatch(r"[!-~]{1,80}", x) else None


def _key(*parts) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()


def _words(x) -> str | None:
    """The text as it can be stored: no control or broken characters, and no longer than WhatsApp allows (4,096)."""
    if not isinstance(x, str): return None
    clean = "".join(c for c in x if c in "\n\t" or (ord(c) >= 32 and not 0xD800 <= ord(c) <= 0xDFFF and ord(c) != 127))
    return clean.strip()[:4096] or None


def _time(x) -> datetime | None:
    """WhatsApp's time (seconds since 1970) as UTC. A time in the future or before 2020 is not used."""
    if not isinstance(x, (str, int)) or isinstance(x, bool) or not re.fullmatch(r"[0-9]{9,11}", str(x)): return None
    at = datetime.fromtimestamp(int(x), timezone.utc).replace(tzinfo=None)
    return at if datetime(2020, 1, 1) < at < utcnow() + timedelta(minutes=5) else None


KINDS = ("text", "button", "interactive", "image", "video", "audio", "document", "sticker", "location", "contacts", "reaction", "order", "unsupported")          # WhatsApp's message kinds; any other is saved as "other"


def meta_events(body: dict) -> list[Event]:
    """Meta's format (developers.facebook.com, WhatsApp webhooks reference, read 30 Nov 2026). Only calls about our own business number are used,
    because the provider may serve others. One odd item is skipped, so it does not block the rest of the call. Whether the words are saved is decided in whatsapp_replies.py."""
    ours = settings.whatsapp_waba_number
    if not ours: raise NotSetUp("WHATSAPP_WABA_NUMBER")
    if not isinstance(body.get("entry"), list): raise ValueError("unreadable")
    out = []
    for change in (c for e in _items(body["entry"]) for c in _items(e.get("changes"))):
        value = _dict(change.get("value"))
        if change.get("field") != "messages" or re.sub(r"[^0-9]", "", str(_dict(value.get("metadata")).get("display_phone_number"))) != ours: continue
        for s in _items(value.get("statuses")):
            about, status = _id(s.get("id")), META_STATUS.get(s["status"]) if isinstance(s.get("status"), str) else None
            if about and status:
                code = next((e["code"] for e in _items(s.get("errors")) if type(e.get("code")) is int), None)
                out.append(Event("status", _key("meta-status", about, status), about, status=status, error_code=str(code)[:60] if code is not None else None))
        for x in _items(value.get("messages")):
            kind, button, answers = x.get("type"), None, _id(_dict(x.get("context")).get("id"))
            part = _dict(x.get(kind)) if isinstance(kind, str) else {}
            words = part.get("body") if kind == "text" else part.get("text") if kind == "button" else part.get("emoji") if kind == "reaction" else part.get("caption") if kind in ("image", "video", "document") else None
            if not isinstance(kind, str) or kind == "system": continue            # system: for example, a changed number
            if kind == "reaction":
                if not _dict(x.get("reaction")).get("emoji"): continue            # a reaction was taken away
                answers = _id(_dict(x["reaction"]).get("message_id"))
            elif kind == "button":
                button = _dict(x.get("button")).get("payload") or _dict(x.get("button")).get("text")
            elif kind == "interactive":
                tap = _dict(x.get("interactive"))
                chosen = _dict(tap.get("button_reply")) or _dict(tap.get("list_reply"))
                button, words = chosen.get("id"), chosen.get("title")
            tapped = isinstance(button, str) and 0 < len(button) <= 120
            # Everything else (text, voice, picture, reaction, unsupported ...) has to be looked at by a person, like a typed reply.
            out.append(Event("button" if tapped else "text", _key("meta-message", _id(x.get("id")) or x), answers, mobile=plain_mobile(x.get("from")), button=button if tapped else None,
                             message_kind=kind if kind in KINDS else "other", own_id=_id(x.get("id")), words=_words(words), written_at=_time(x.get("timestamp"))))
    if len(out) > 1000: raise ValueError("unreadable")
    return out


def read_events(raw: bytes) -> list[Event]:
    """Meta's format, or our neutral one: one event, or {"events": [...]}. Raises ValueError if it is not readable. Kinds we do not know are skipped."""
    body = json.loads(raw)
    if isinstance(body, dict) and body.get("object") == "whatsapp_business_account": return meta_events(body)
    items = body.get("events") if isinstance(body, dict) and "events" in body else [body]
    if not isinstance(items, list) or len(items) > 100 or not all(isinstance(x, dict) for x in items):
        raise ValueError("unreadable")
    out = []
    for x in items:
        text = lambda name, size=80: (str(x[name])[:size] if isinstance(x.get(name), (str, int)) and not isinstance(x.get(name), bool) and str(x[name]) else None)  # noqa: E731,B023
        same = f"id:{text('event_id', 200)}" if text("event_id", 200) else "body:" + json.dumps(x, sort_keys=True, ensure_ascii=False)
        key = hashlib.sha256(f"{x.get('type')}|{same}".encode()).hexdigest()
        if x.get("type") == "status" and x.get("status") in STATUSES and text("provider_message_id"):
            out.append(Event("status", key, text("provider_message_id"), status=x["status"], error_code=text("error_code", 60)))
        elif x.get("type") in ("button", "text"):
            out.append(Event(x["type"], key, text("answers"), mobile=plain_mobile(x.get("from")), button=text("button", 120)))
    return out
