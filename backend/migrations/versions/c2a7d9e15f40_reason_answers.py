"""Two answers to the reason for a dose not taken, as in the provider's approved templates "forgetreminder" and "informforfinisheddose"

Revision ID: c2a7d9e15f40
Revises: b9f4e6a03c82
"""
from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = 'c2a7d9e15f40'
down_revision: Union[str, None] = 'b9f4e6a03c82'
branch_labels = None
depends_on = None

NEW = (
    ("forgot_reply", "Answer to: Forgot (a second reminder is coming)", "We understand. We will send a second reminder at {{time}} today. ⏰"),
    ("refill_reply", "Answer to: Medicine finished", "Your coordinator {{coordinator}} has been informed and will arrange a refill today."),
)


def upgrade() -> None:
    db = op.get_bind()
    for i, name, body in NEW:
        db.execute(sa.text("INSERT INTO message_template (template_id, name, category, approval_status, languages, body) SELECT :i, :n, 'Session reply', 'Pending approval', 'English', :b FROM DUAL "
                           "WHERE NOT EXISTS (SELECT 1 FROM message_template WHERE template_id = :i)"), {"i": i, "n": name, "b": body})


def downgrade() -> None:
    db = op.get_bind()
    for i, *_ in NEW:
        db.execute(sa.text("DELETE FROM provider_template WHERE template_id = :i"), {"i": i})
        db.execute(sa.text("DELETE FROM message_template WHERE template_id = :i"), {"i": i})
