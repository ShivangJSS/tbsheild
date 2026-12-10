"""A lab user's remark on a test that is still waiting (the person did not come), kept without changing the voucher's status

Revision ID: f8a4d1c36b72
Revises: e7b3c9d24a61
"""
from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = 'f8a4d1c36b72'
down_revision: Union[str, None] = 'e7b3c9d24a61'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "lab_remark",
        sa.Column("remark_id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("client_uuid", sa.String(36), nullable=True),
        sa.Column("voucher_id", sa.String(12), nullable=False),
        sa.Column("lab_id", sa.String(8), nullable=False),
        sa.Column("reason", sa.String(60), nullable=False),
        sa.Column("note", sa.String(300), nullable=True),
        sa.Column("remarked_by", sa.Integer(), nullable=True),
        sa.Column("remarked_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("CHAR_LENGTH(TRIM(reason)) > 0", name=op.f("ck_lab_remark_remark_reason_given")),
        sa.ForeignKeyConstraint(["voucher_id"], ["voucher.voucher_id"], name=op.f("fk_lab_remark_voucher_id"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["lab_id"], ["lab.lab_id"], name=op.f("fk_lab_remark_lab_id"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["remarked_by"], ["app_user.user_id"], name=op.f("fk_lab_remark_remarked_by"), ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("remark_id", name=op.f("pk_lab_remark")),
        sa.UniqueConstraint("client_uuid", name=op.f("uq_lab_remark_client_uuid")),
        mysql_engine="InnoDB", mysql_charset="utf8mb4",
    )
    op.create_index(op.f("ix_lab_remark_voucher_id"), "lab_remark", ["voucher_id"])
    op.create_index(op.f("ix_lab_remark_lab_id"), "lab_remark", ["lab_id"])


def downgrade() -> None:
    op.drop_table("lab_remark")
