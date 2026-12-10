"""Test at the lab or by home visit, reports the person already has, and the client's clinic code.

Only adds columns, one table and three message templates: the code before this version keeps working on the new database.
The downgrade is for local use only. It deletes the home-visit choices and the document records.

Revision ID: b7d2f4a91c60
Revises: a1c5e7d20b44
Create Date: 2026-11-30
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = 'b7d2f4a91c60'
down_revision: Union[str, None] = 'a1c5e7d20b44'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# The home address is never written in a message.
TEMPLATES = [
    ("voucher_issued_home", "E-voucher issued for a home visit",
     "Dear {{name}}, your doctor at {{facility}} has advised a *{{test}}*. *{{lab}}* (phone {{lab_phone}}) will do this test at your home{{visit_date}}. "
     "The lab will call you before coming. Please show this QR code to the lab staff. There is nothing to pay. Voucher: {{voucher_id}} · Valid till {{expiry}}."),
    ("voucher_lab_changed_home", "Home visit moved to another lab",
     "Dear {{name}}, the lab for your *{{test}}* has changed. *{{lab}}* (phone {{lab_phone}}) will now do this test at your home{{visit_date}}. "
     "Please show this QR code to the lab staff. Voucher: {{voucher_id}} · Valid till {{expiry}}."),
    ("voucher_visit_changed", "E-voucher changed between lab and home visit",
     "Dear {{name}}, there is a change to your *{{test}}*. {{visit_text}} Please show this QR code to the lab staff. Voucher: {{voucher_id}} · Valid till {{expiry}}."),
]


def upgrade() -> None:
    op.add_column("beneficiary", sa.Column("test_location", sa.String(4), nullable=True))
    op.create_check_constraint("test_location", "beneficiary", "test_location IN ('Lab', 'Home')")
    op.add_column("facility", sa.Column("client_code", sa.String(30), nullable=True))
    op.create_unique_constraint("uq_facility_client_code", "facility", ["client_code"])
    op.add_column("lab_test", sa.Column("home_visit", sa.Boolean(), server_default=sa.text("0"), nullable=False))
    op.add_column("voucher", sa.Column("visit_mode", sa.String(4), server_default="Lab", nullable=False))
    op.add_column("voucher", sa.Column("visit_address", sa.String(200), nullable=True))
    op.add_column("voucher", sa.Column("visit_on", sa.Date(), nullable=True))
    op.create_check_constraint("visit_mode", "voucher", "visit_mode IN ('Lab', 'Home')")
    op.create_check_constraint("home_visit_details", "voucher",
                               "(visit_mode = 'Lab' AND visit_address IS NULL AND visit_on IS NULL) OR "
                               "(visit_mode = 'Home' AND visit_address IS NOT NULL AND CHAR_LENGTH(TRIM(visit_address)) > 0)")
    op.create_table(
        "beneficiary_document",
        sa.Column("document_id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("client_uuid", sa.String(36), nullable=False),
        sa.Column("beneficiary_id", sa.String(10), nullable=False),
        sa.Column("title", sa.String(80), nullable=False),
        sa.Column("file_path", sa.String(300), nullable=False),
        sa.Column("mime_type", sa.String(40), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("uploaded_by", sa.Integer(), nullable=True),
        sa.Column("uploaded_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("is_deleted", sa.Boolean(), server_default=sa.text("0"), nullable=False),
        sa.Column("deleted_by", sa.Integer(), nullable=True),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
        sa.CheckConstraint("CHAR_LENGTH(TRIM(title)) > 0", name=op.f("ck_beneficiary_document_title_given")),
        sa.ForeignKeyConstraint(["beneficiary_id"], ["beneficiary.beneficiary_id"], name=op.f("fk_beneficiary_document_beneficiary_id"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["uploaded_by"], ["app_user.user_id"], name=op.f("fk_beneficiary_document_uploaded_by"), ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["deleted_by"], ["app_user.user_id"], name=op.f("fk_beneficiary_document_deleted_by"), ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("document_id", name=op.f("pk_beneficiary_document")),
        sa.UniqueConstraint("client_uuid", name=op.f("uq_beneficiary_document_client_uuid")),
    )
    for col in ("beneficiary_id", "uploaded_by", "deleted_by"):
        op.create_index(op.f(f"ix_beneficiary_document_{col}"), "beneficiary_document", [col])
    t = sa.table("message_template", *(sa.column(c) for c in ("template_id", "name", "category", "approval_status", "languages", "body")))
    op.bulk_insert(t, [{"template_id": i, "name": n, "category": "Utility", "approval_status": "Pending approval", "languages": "English, Tamil, Hindi", "body": b} for i, n, b in TEMPLATES])


def downgrade() -> None:
    op.execute("DELETE FROM message_template WHERE template_id IN ('voucher_issued_home', 'voucher_lab_changed_home', 'voucher_visit_changed')")
    op.drop_table("beneficiary_document")
    drop = "CONSTRAINT" if op.get_bind().dialect.is_mariadb else "CHECK"
    op.execute(f"ALTER TABLE voucher DROP {drop} ck_voucher_home_visit_details")
    op.execute(f"ALTER TABLE voucher DROP {drop} ck_voucher_visit_mode")
    for col in ("visit_on", "visit_address", "visit_mode"):
        op.drop_column("voucher", col)
    op.drop_column("lab_test", "home_visit")
    op.drop_constraint("uq_facility_client_code", "facility", type_="unique")
    op.drop_column("facility", "client_code")
    op.execute(f"ALTER TABLE beneficiary DROP {drop} ck_beneficiary_test_location")
    op.drop_column("beneficiary", "test_location")
