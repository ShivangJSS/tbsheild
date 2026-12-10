"""WhatsApp: one new table for the messages people send us. No existing table or record is changed.

Use the downgrade on a local database only: it deletes the incoming messages.

Revision ID: d4a8f1c26e93
Revises: c93e1d7f5a28
Create Date: 2026-12-01
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = 'd4a8f1c26e93'
down_revision: Union[str, None] = 'c93e1d7f5a28'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "whatsapp_incoming",
        sa.Column("incoming_id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("webhook_event_id", sa.BigInteger(), nullable=False),
        sa.Column("provider_message_id", sa.String(80), nullable=True),
        sa.Column("message_id", sa.BigInteger(), nullable=True),
        sa.Column("beneficiary_id", sa.String(10), nullable=True),
        sa.Column("mobile", sa.String(10), nullable=True),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("body", sa.Text(), nullable=True),
        sa.Column("received_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["webhook_event_id"], ["webhook_event.webhook_event_id"], name=op.f("fk_whatsapp_incoming_webhook_event_id"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["message_id"], ["message_log.message_id"], name=op.f("fk_whatsapp_incoming_message_id"), ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["beneficiary_id"], ["beneficiary.beneficiary_id"], name=op.f("fk_whatsapp_incoming_beneficiary_id"), ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("incoming_id", name=op.f("pk_whatsapp_incoming")),
        sa.UniqueConstraint("webhook_event_id", name=op.f("uq_whatsapp_incoming_webhook_event_id")))
    for c in ("message_id", "beneficiary_id", "mobile", "received_at"):
        op.create_index(f"ix_whatsapp_incoming_{c}", "whatsapp_incoming", [c])


def downgrade() -> None:
    op.drop_table("whatsapp_incoming")
