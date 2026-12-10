"""The same name and mobile may be registered once per beneficiary type (household contact / high-risk individual).

Revision ID: a1c5e7d20b44
Revises: 3980e42022a9
Create Date: 2026-11-25
"""
from typing import Sequence, Union

from alembic import op

revision: str = 'a1c5e7d20b44'
down_revision: Union[str, None] = '3980e42022a9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_unique_constraint('uq_beneficiary_name_mobile_type', 'beneficiary', ['name', 'mobile', 'ben_type'])
    op.drop_constraint('uq_beneficiary_name_mobile', 'beneficiary', type_='unique')


def downgrade() -> None:
    op.create_unique_constraint('uq_beneficiary_name_mobile', 'beneficiary', ['name', 'mobile'])
    op.drop_constraint('uq_beneficiary_name_mobile_type', 'beneficiary', type_='unique')
