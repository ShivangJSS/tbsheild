"""Teleconsultation on WhatsApp: the doctor's outcome after the call, the thank-you to the person, and the answers to the doctor's taps

No table changes: five more rows in the list of messages, worded like the provider's approved templates (sheet of 15 Dec 2026).
Each goes out only when REACH has signed off a template for it on the Templates screen.

Revision ID: b4d6f8a02c31
Revises: a3c5e7f91b20
"""
import json
from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = 'b4d6f8a02c31'
down_revision: Union[str, None] = 'a3c5e7f91b20'
branch_labels = None
depends_on = None

NEW = (
    ("consult_outcome_ask", "Teleconsult – ask the doctor how it went", "Utility",
     "How did the consultation with {{name}} go?", ["Completed", "No-show"]),
    ("consult_thanks", "Teleconsult – thank-you to the beneficiary", "Utility",
     "Thank you for speaking with Dr. {{doctor_plain}} today. The doctor's notes are saved in your record. Your coordinator {{coordinator}} will contact you about the next steps.", None),
    ("consult_unavailable_reply", "Answer to the doctor: not available", "Session reply",
     "Noted. Coordinator {{coordinator}} has been informed and will arrange another doctor or time.", None),
    ("consult_completed_reply", "Answer to the doctor: consultation completed", "Session reply",
     "Thank you, Doctor. Saved in the MIS - please add your notes there when convenient. 👍", None),
    ("consult_no_show_reply", "Answer to the doctor: no-show", "Session reply",
     "Noted. Coordinator {{coordinator}} will call {{name}} and reschedule.", None),
)


def upgrade() -> None:
    db = op.get_bind()
    for i, name, category, body, buttons in NEW:
        db.execute(sa.text("INSERT INTO message_template (template_id, name, category, approval_status, languages, body, buttons) SELECT :i, :n, :c, 'Pending approval', 'English', :b, :k FROM DUAL "
                           "WHERE NOT EXISTS (SELECT 1 FROM message_template WHERE template_id = :i)"),
                   {"i": i, "n": name, "c": category, "b": body, "k": json.dumps(buttons, ensure_ascii=False) if buttons else None})


def downgrade() -> None:
    db = op.get_bind()
    for i, *_ in NEW:
        db.execute(sa.text("DELETE FROM provider_template WHERE template_id = :i"), {"i": i})
        db.execute(sa.text("DELETE FROM message_template WHERE template_id = :i"), {"i": i})
