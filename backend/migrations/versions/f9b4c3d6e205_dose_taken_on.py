"""Add taken_on date to dose_log for actual dose-taken date tracking

Revision ID: f9b4c3d6e205
Revises: e9a3c2d5f104
"""
from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = "f9b4c3d6e205"
down_revision: Union[str, None] = "e9a3c2d5f104"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("dose_log", sa.Column("taken_on", sa.Date(), nullable=True))


def downgrade() -> None:
    op.drop_column("dose_log", "taken_on")
