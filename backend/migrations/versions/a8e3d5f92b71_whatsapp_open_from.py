"""A setting to send WhatsApp messages to everyone registered from a given moment

Revision ID: a8e3d5f92b71
Revises: f7d2c8b41a60
"""
from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = 'a8e3d5f92b71'
down_revision: Union[str, None] = 'f7d2c8b41a60'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.get_bind().execute(sa.text("INSERT INTO setting (setting_key, value) SELECT 'whatsappOpenFrom', '' FROM DUAL WHERE NOT EXISTS (SELECT 1 FROM setting WHERE setting_key = 'whatsappOpenFrom')"))


def downgrade() -> None:
    op.get_bind().execute(sa.text("DELETE FROM setting WHERE setting_key = 'whatsappOpenFrom'"))
