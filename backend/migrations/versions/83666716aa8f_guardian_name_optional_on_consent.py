"""guardian name optional on consent

Revision ID: 83666716aa8f
Revises: 6ffbae0f0df0
Create Date: 2026-11-24 21:55:06.147594

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

# revision identifiers, used by Alembic.
revision: str = '83666716aa8f'
down_revision: Union[str, None] = '6ffbae0f0df0'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Alembic does not compare CHECK constraints, so this one is written by hand.
    # MySQL says DROP CHECK; MariaDB (used on the staging server) says DROP CONSTRAINT.
    mariadb = op.get_bind().dialect.is_mariadb
    op.execute(f"ALTER TABLE consent DROP {'CONSTRAINT' if mariadb else 'CHECK'} ck_consent_guardian_named")


def downgrade() -> None:
    op.execute("ALTER TABLE consent ADD CONSTRAINT ck_consent_guardian_named CHECK (given_by = 'Self' OR guardian_name IS NOT NULL)")
