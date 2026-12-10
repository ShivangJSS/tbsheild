"""WhatsApp: safe sending, exact reply matching, template matching and short-lived picture links.

Every message queued before this version is HELD and will never be sent: they come from sample and test data.
Nothing is deleted. Use the downgrade on a local database only.

Revision ID: c93e1d7f5a28
Revises: b7d2f4a91c60
Create Date: 2026-11-30
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = 'c93e1d7f5a28'
down_revision: Union[str, None] = 'b7d2f4a91c60'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

OLD = "'Queued', 'Sent', 'Delivered', 'Read', 'Failed'"
NEW = OLD + ", 'Held', 'Sending', 'Unknown', 'Expired'"


def _status_check(values: str) -> None:
    drop = "CONSTRAINT" if op.get_bind().dialect.is_mariadb else "CHECK"
    op.execute(f"ALTER TABLE message_log DROP {drop} ck_message_log_delivery_status")
    op.execute(f"ALTER TABLE message_log ADD CONSTRAINT ck_message_log_delivery_status CHECK (delivery_status IN ({values}))")


def upgrade() -> None:
    for name, col, kw in (
        ("recipient", sa.String(12), {"server_default": "beneficiary", "nullable": False}), ("params_json", sa.Text(), {}), ("dose_id", sa.BigInteger(), {}),
        ("auto_key", sa.String(80), {}), ("send_after", sa.DateTime(), {}), ("expires_at", sa.DateTime(), {}),
        ("attempts", sa.Integer(), {"server_default": sa.text("0"), "nullable": False}), ("claimed_at", sa.DateTime(), {}),
        ("sent_to_provider_at", sa.DateTime(), {}), ("error_code", sa.String(60), {}), ("buttons_json", sa.Text(), {})):
        op.add_column("message_log", sa.Column(name, col, **kw))
    _status_check(NEW)
    op.execute("UPDATE message_log SET delivery_status = 'Held', error_code = 'before_switch_on' WHERE delivery_status = 'Queued'")
    op.create_check_constraint("recipient", "message_log", "recipient IN ('beneficiary', 'doctor', 'coordinator')")
    op.create_unique_constraint("uq_message_log_auto_key", "message_log", ["auto_key"])
    op.create_index("ix_message_log_dose_id", "message_log", ["dose_id"])
    op.create_index("ix_message_log_to_send", "message_log", ["delivery_status", "send_after"])
    op.create_foreign_key("fk_message_log_dose_id", "message_log", "dose_log", ["dose_id"], ["dose_id"], ondelete="SET NULL")

    op.create_table(
        "sender_state",
        sa.Column("sender_state_id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("mode", sa.String(4), server_default="off", nullable=False),
        sa.Column("changed_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("mode IN ('off', 'test', 'live')", name=op.f("ck_sender_state_mode")),
        sa.PrimaryKeyConstraint("sender_state_id", name=op.f("pk_sender_state")))
    op.execute("INSERT INTO sender_state (sender_state_id, mode) VALUES (1, 'off')")
    op.create_table(
        "provider_template",
        sa.Column("template_id", sa.String(40), nullable=False),
        sa.Column("language", sa.String(20), nullable=False),
        sa.Column("provider_name", sa.String(60), nullable=False),
        sa.Column("provider_template_id", sa.String(40), nullable=False),
        sa.Column("approved_body", sa.Text(), nullable=False),
        sa.Column("value_names_json", sa.Text(), nullable=False),
        sa.Column("buttons_json", sa.Text(), nullable=True),
        sa.Column("header", sa.String(6), server_default="none", nullable=False),
        sa.Column("is_approved", sa.Boolean(), server_default=sa.text("0"), nullable=False),
        sa.Column("signed_off_by", sa.String(100), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("0"), nullable=False),
        sa.Column("updated_by", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP"), nullable=False),
        sa.CheckConstraint("header IN ('none', 'qr')", name=op.f("ck_provider_template_header")),
        sa.CheckConstraint("is_active = 0 OR (is_approved = 1 AND signed_off_by IS NOT NULL)", name=op.f("ck_provider_template_active_needs_sign_off")),
        sa.ForeignKeyConstraint(["template_id"], ["message_template.template_id"], name=op.f("fk_provider_template_template_id"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["updated_by"], ["app_user.user_id"], name=op.f("fk_provider_template_updated_by"), ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("template_id", "language", name=op.f("pk_provider_template")))
    op.create_index("ix_provider_template_updated_by", "provider_template", ["updated_by"])
    op.create_index("ix_provider_template_updated_at", "provider_template", ["updated_at"])
    op.create_table(
        "webhook_event",
        sa.Column("webhook_event_id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("event_key", sa.String(64), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("provider_message_id", sa.String(80), nullable=True),
        sa.Column("status", sa.String(10), nullable=True),
        sa.Column("error_code", sa.String(60), nullable=True),
        sa.Column("outcome", sa.String(10), nullable=False),
        sa.Column("received_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("outcome IN ('Applied', 'Waiting', 'No change', 'Task', 'Ignored')", name=op.f("ck_webhook_event_outcome")),
        sa.PrimaryKeyConstraint("webhook_event_id", name=op.f("pk_webhook_event")),
        sa.UniqueConstraint("event_key", name=op.f("uq_webhook_event_event_key")))
    op.create_index("ix_webhook_event_provider_message_id", "webhook_event", ["provider_message_id"])
    op.create_index("ix_webhook_event_outcome", "webhook_event", ["outcome"])
    op.create_table(
        "media_link",
        sa.Column("link_id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("voucher_id", sa.String(12), nullable=False),
        sa.Column("message_id", sa.BigInteger(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("withdrawn_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["voucher_id"], ["voucher.voucher_id"], name=op.f("fk_media_link_voucher_id"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["message_id"], ["message_log.message_id"], name=op.f("fk_media_link_message_id"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("link_id", name=op.f("pk_media_link")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_media_link_token_hash")))
    op.create_index("ix_media_link_voucher_id", "media_link", ["voucher_id"])
    op.create_index("ix_media_link_message_id", "media_link", ["message_id"])


def downgrade() -> None:
    for t in ("media_link", "webhook_event", "provider_template", "sender_state"):
        op.drop_table(t)
    # the older version would read "Queued" as still to be sent, so nothing goes back to it
    op.execute("UPDATE message_log SET delivery_status = 'Failed' WHERE delivery_status IN ('Held', 'Sending', 'Unknown', 'Expired')")
    _status_check(OLD)
    op.drop_constraint("fk_message_log_dose_id", "message_log", type_="foreignkey")
    op.drop_index("ix_message_log_to_send", table_name="message_log")
    op.drop_index("ix_message_log_dose_id", table_name="message_log")
    op.drop_constraint("uq_message_log_auto_key", "message_log", type_="unique")
    drop = "CONSTRAINT" if op.get_bind().dialect.is_mariadb else "CHECK"
    op.execute(f"ALTER TABLE message_log DROP {drop} ck_message_log_recipient")
    for c in ("buttons_json", "error_code", "sent_to_provider_at", "claimed_at", "attempts", "expires_at", "send_after", "auto_key", "dose_id", "params_json", "recipient"):
        op.drop_column("message_log", c)
