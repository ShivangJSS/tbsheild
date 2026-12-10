"""The answer to a different button tapped after the first answer: "you have already answered"

No table changes: one more row in the list of messages. It goes out only when REACH has signed off an approved template for it
(none exists at the provider on 10 Dec 2026), or as an ordinary message if those are switched on.

Revision ID: a3c5e7f91b20
Revises: f8a4d1c36b72
"""
from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = 'a3c5e7f91b20'
down_revision: Union[str, None] = 'f8a4d1c36b72'
branch_labels = None
depends_on = None

NEW = (
    ("already_answered", "Answer to: a different button tapped after the first answer",
     'Dear {{name}}, you have already answered this message: "{{answer}}". This answer cannot be changed on WhatsApp. If it was a mistake, please call your care coordinator {{coordinator}}.'),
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
