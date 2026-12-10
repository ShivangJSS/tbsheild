"""Which of our buttons a person tapped is kept with the saved reply, so the WhatsApp Logs can show it

Revision ID: e7b3c9d24a61
Revises: d5e8a1f37b24
"""
from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = 'e7b3c9d24a61'
down_revision: Union[str, None] = 'd5e8a1f37b24'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("whatsapp_incoming", sa.Column("action", sa.String(20), nullable=True))


def downgrade() -> None:
    op.drop_column("whatsapp_incoming", "action")
