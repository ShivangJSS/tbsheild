"""A setting for extra WhatsApp test numbers, so a Super Admin can add them without a change on the server

Revision ID: f7d2c8b41a60
Revises: e6c1b7a93d52
"""
from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = 'f7d2c8b41a60'
down_revision: Union[str, None] = 'e6c1b7a93d52'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.get_bind().execute(sa.text("INSERT INTO setting (setting_key, value) SELECT 'whatsappTestNumbers', '' FROM DUAL WHERE NOT EXISTS (SELECT 1 FROM setting WHERE setting_key = 'whatsappTestNumbers')"))


def downgrade() -> None:
    op.get_bind().execute(sa.text("DELETE FROM setting WHERE setting_key = 'whatsappTestNumbers'"))
