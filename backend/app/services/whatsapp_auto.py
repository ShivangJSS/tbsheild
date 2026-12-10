"""Automatic replies to messages people type. Fixed rules and fixed texts, no AI.

A reply never changes a dose and has nothing personal in it: family members share phones, so a number alone does not show who wrote.
Nothing is sent from here. The reply is saved like any message, and the sender checks it again."""
import re
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import models as m
from ..config import settings
from ..security import utcnow
from .common import make_message
from .sender import window_open

PER_DAY = 10           # for each number, so two automatic systems can never answer each other without end
# The first match counts, so feeling unwell always comes first. Better one answer too many about health than one too few.
TOPICS = (
    ("unwell", r"unwell|not (feeling )?(well|good|ok|okay)|sick|ill|fever|vomit\w*|nausea|rash\w*|itch\w*|jaundice|yellow|dizz\w*|pain\w*|side[ -]?effects?|emergency|bleed\w*|blood|breath\w*|faint\w*|swell\w*|swollen|allerg\w*"),
    ("call", r"call|phone|talk|speak|help|coordinator|doctor"),
    ("voucher", r"e?-?vouchers?|qr|labs?"),
    ("report", r"reports?|results?"),
    ("dose", r"doses?|medicines?|tablets?|tpt|taken|took|missed|pills?"),
    ("visit", r"visits?|appointments?|dates?|time|when"),
    ("thanks", r"thanks|thank you|thank u|ok|okay|thx"),
)
STOP = re.compile(r"\W*(please )?(stop|unsubscribe)( messages| sending( me)? messages)?\W*", re.I)
NO_ANSWER = ("reaction", "sticker", "unsupported", "other")


def topic(words: str | None) -> str | None:
    """What a typed message is about, or None if there are no words."""
    if not words: return None
    if STOP.fullmatch(words): return "stop"
    return next((name for name, pattern in TOPICS if re.search(rf"\b({pattern})\b", words, re.I)), "menu")


def answer(db: Session, e, row: m.WebhookEvent, outcome: str, ours: m.MessageLog | None) -> None:
    """One reply to one new message. Button taps that mean something have their own answers (see whatsapp_replies.py)."""
    if settings.whatsapp_mode == "off" or not settings.whatsapp_session_messages or not e.mobile or e.message_kind in NO_ANSWER: return
    if e.kind == "button":
        if ours or outcome != "Task": return
        about = "call"
    else:
        about = topic(e.words) if e.message_kind in (None, "text") else "media"
    if about in (None, "stop") or not window_open(db, e.mobile): return
    if about == "call" and outcome != "Task": about = "call_unknown"          # nobody has been asked to call, so we do not say so
    L = m.MessageLog
    made = db.scalar(select(func.count()).select_from(L).where(L.recipient_mobile == e.mobile, L.recipient == "writer", L.sent_at > utcnow() - timedelta(hours=24)))
    if made >= PER_DAY: return
    make_message(db, f"reply_{about}", None, e.mobile, {}, "incoming", str(row.webhook_event_id), recipient="writer", auto_key=f"reply:{row.webhook_event_id}", expires_at=utcnow() + timedelta(hours=1))
