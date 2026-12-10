"""One-time numbers of signed phone requests are kept in the database, so a request cannot be replayed after a restart

Revision ID: d5e8a1f37b24
Revises: c2a7d9e15f40
"""
from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = 'd5e8a1f37b24'
down_revision: Union[str, None] = 'c2a7d9e15f40'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table("device_nonce",
                    sa.Column("device_id", sa.String(36), nullable=False), sa.Column("nonce", sa.String(64), nullable=False),
                    sa.Column("seen_at", sa.DateTime(), nullable=False), sa.PrimaryKeyConstraint("device_id", "nonce"),
                    sa.ForeignKeyConstraint(["device_id"], ["device.device_id"], ondelete="CASCADE"), mysql_engine="InnoDB")
    op.create_index("ix_device_nonce_seen_at", "device_nonce", ["seen_at"])


def downgrade() -> None:
    op.drop_index("ix_device_nonce_seen_at", table_name="device_nonce")
    op.drop_table("device_nonce")
