"""sync receipt keeps the refusal code

Revision ID: 3d19c6159750
Revises: 83666716aa8f
Create Date: 2026-11-24 23:22:29.413793

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

# revision identifiers, used by Alembic.
revision: str = '3d19c6159750'
down_revision: Union[str, None] = '83666716aa8f'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('sync_receipt', sa.Column('code', sa.String(length=30), nullable=True))


def downgrade() -> None:
    op.drop_column('sync_receipt', 'code')
