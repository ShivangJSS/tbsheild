"""PMTPT missed-dose & ongoing-enrollment WhatsApp templates

No table changes: three rows in message_template for Utility templates:
- tpt_ongoing_enrolled: ongoing TPT enrolled with a past start date (enrolled_tpt)
- tpt_schedule_updated: schedule shifted or duration extended (tpt_schedule_updated)
- tpt_missed_review: >3 missed doses on 3HP or >2 weeks missed on 6H (tpt_missed_review)

Revision ID: d8f2a1b4c903
Revises: c5e7a9b13d42
"""
from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = 'd8f2a1b4c903'
down_revision: Union[str, None] = 'c5e7a9b13d42'
branch_labels = None
depends_on = None

NEW = (
    ("tpt_ongoing_enrolled", "TPT – ongoing treatment enrolled", "Utility",
     "Dear {{name}}, your ongoing TB preventive treatment {{regimen}} prescribed by {{doctor}} is now active on REACH Support. We will remind you at {{reminder_time}} on each dose day, starting with your next dose on {{next_date}}. Please reply after taking your medicine."),
    ("tpt_schedule_updated", "TPT – schedule updated after missed/late dose", "Utility",
     "Dear {{name}}, your TB preventive treatment {{regimen}} schedule has been updated. Your next dose is due on {{next_date}}. Please continue taking your medicine on time."),
    ("tpt_missed_review", "TPT – missed dose review alert", "Utility",
     "Dear {{name}}, you have missed {{missed_count}} doses of your TB preventive treatment {{regimen}}. Please speak with your coordinator {{coordinator}} or visit {{facility}} so your doctor can review your treatment plan."),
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
