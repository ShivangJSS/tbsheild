"""Two short answers for the next-day missed-dose question, as in the provider's approved templates "thanks" and "report"

Revision ID: b9f4e6a03c82
Revises: a8e3d5f92b71
"""
from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = 'b9f4e6a03c82'
down_revision: Union[str, None] = 'a8e3d5f92b71'
branch_labels = None
depends_on = None

NEW = (
    ("followup_taken_reply", "Answer to: Taken, the day after", "Thanks for confirming! Recorded. 👍"),
    ("followup_not_taken_reply", "Answer to: Not taken, the day after (weekly treatment)", "Please take it today. We have informed your coordinator so they can help."),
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
