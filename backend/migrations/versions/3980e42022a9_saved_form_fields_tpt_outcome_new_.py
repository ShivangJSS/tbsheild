"""saved form fields, tpt outcome, new beneficiary statuses

Revision ID: 3980e42022a9
Revises: 3d19c6159750
Create Date: 2026-11-24 23:33:23.059380

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '3980e42022a9'
down_revision: Union[str, None] = '3d19c6159750'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


STATUSES_NEW = "'Enrolled', 'Testing', 'Report pending', 'TBI positive', 'On TPT', 'Completed', 'Not eligible', 'Referred for NAAT', 'TPT stopped', 'Lost to follow-up'"
STATUSES_OLD = "'Enrolled', 'Testing', 'Report pending', 'TBI positive', 'On TPT', 'Completed', 'Not eligible', 'Referred for NAAT'"


def _swap_status_check(values: str) -> None:
    # MySQL says DROP CHECK; MariaDB (staging) says DROP CONSTRAINT.
    drop = "CONSTRAINT" if op.get_bind().dialect.is_mariadb else "CHECK"
    op.execute(f"ALTER TABLE beneficiary DROP {drop} ck_beneficiary_status")
    op.execute(f"ALTER TABLE beneficiary ADD CONSTRAINT ck_beneficiary_status CHECK (status IN ({values}))")


def upgrade() -> None:
    op.add_column("beneficiary", sa.Column("address", sa.String(200), nullable=True))
    op.add_column("voucher", sa.Column("advised_by", sa.String(100), nullable=True))
    op.add_column("voucher", sa.Column("repeat_reason", sa.String(160), nullable=True))
    op.add_column("voucher", sa.Column("issuing_facility_id", sa.String(8), nullable=True))
    op.create_foreign_key("fk_voucher_issuing_facility_id", "voucher", "facility", ["issuing_facility_id"], ["facility_id"], ondelete="RESTRICT")
    for name, col in (("outcome", sa.String(80)), ("outcome_remarks", sa.String(300)), ("reminder_time", sa.String(5)), ("decision_basis", sa.String(200)), ("assessment_json", sa.Text())):
        op.add_column("tpt_course", sa.Column(name, col, nullable=True))
    _swap_status_check(STATUSES_NEW)


def downgrade() -> None:
    op.execute("UPDATE beneficiary SET status = 'On TPT' WHERE status IN ('TPT stopped', 'Lost to follow-up')")
    _swap_status_check(STATUSES_OLD)
    for name in ("assessment_json", "decision_basis", "reminder_time", "outcome_remarks", "outcome"):
        op.drop_column("tpt_course", name)
    op.drop_constraint("fk_voucher_issuing_facility_id", "voucher", type_="foreignkey")
    for name in ("issuing_facility_id", "repeat_reason", "advised_by"):
        op.drop_column("voucher", name)
    op.drop_column("beneficiary", "address")
