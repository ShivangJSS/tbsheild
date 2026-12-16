"""Teleconsultation: the person picks the time on WhatsApp

No table changes: two more rows in the list of messages.
- consult_slot_list: the doctor's times as an ordinary WhatsApp list, sent only as the answer to the person's "View Slots" tap.
- consult_noslot_reply: the answer to "None of these suit me", worded like the provider's approved template consult_ben_noslot_u.

Revision ID: c5e7a9b13d42
Revises: b4d6f8a02c31
"""
from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = 'c5e7a9b13d42'
down_revision: Union[str, None] = 'b4d6f8a02c31'
branch_labels = None
depends_on = None

NEW = (
    ("consult_slot_list", "Teleconsult – list of the doctor's times", "Session reply",
     "These are the times when {{doctor}} is free for your video call. Tap \"Choose a time\" and pick one."),
    ("consult_noslot_reply", "Answer to: none of the times suit me", "Utility",
     "No problem. Your coordinator {{coordinator}} will call you to find a time that suits you."),
)


def upgrade() -> None:
    db = op.get_bind()
    for i, name, category, body in NEW:
        db.execute(sa.text("INSERT INTO message_template (template_id, name, category, approval_status, languages, body) SELECT :i, :n, :c, 'Pending approval', 'English', :b FROM DUAL "
                           "WHERE NOT EXISTS (SELECT 1 FROM message_template WHERE template_id = :i)"), {"i": i, "n": name, "c": category, "b": body})


def downgrade() -> None:
    db = op.get_bind()
    for i, *_ in NEW:
        db.execute(sa.text("DELETE FROM provider_template WHERE template_id = :i"), {"i": i})
        db.execute(sa.text("DELETE FROM message_template WHERE template_id = :i"), {"i": i})
