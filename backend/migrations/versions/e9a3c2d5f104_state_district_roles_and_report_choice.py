"""Add State User and District User roles, district scope, and lab report final choice

Revision ID: e9a3c2d5f104
Revises: d8f2a1b4c903
"""
from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = 'e9a3c2d5f104'
down_revision: Union[str, None] = 'd8f2a1b4c903'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE role DROP CHECK ck_role_name")
    op.execute("ALTER TABLE role ADD CONSTRAINT ck_role_name CHECK (name IN ('Super Admin', 'State User', 'District User', 'Program User', 'Lab User'))")
    db = op.get_bind()
    for name in ("State User", "District User"):
        db.execute(sa.text("INSERT INTO role (name) SELECT :n FROM DUAL WHERE NOT EXISTS (SELECT 1 FROM role WHERE name = :n)"), {"n": name})
    op.add_column("app_user", sa.Column("scope_district_id", sa.String(20), nullable=True))
    op.create_index("ix_app_user_scope_district_id", "app_user", ["scope_district_id"])
    op.create_foreign_key("fk_app_user_scope_district_id_district", "app_user", "district", ["scope_district_id"], ["district_id"])
    op.add_column("result_correction", sa.Column("kept_previous", sa.Boolean(), server_default=sa.text("0"), nullable=False))


def downgrade() -> None:
    op.drop_column("result_correction", "kept_previous")
    op.drop_constraint("fk_app_user_scope_district_id_district", "app_user", type_="foreignkey")
    op.drop_index("ix_app_user_scope_district_id", table_name="app_user")
    op.drop_column("app_user", "scope_district_id")
    db = op.get_bind()
    for name in ("District User", "State User"):
        db.execute(sa.text("DELETE FROM role WHERE name = :n"), {"n": name})
    op.execute("ALTER TABLE role DROP CHECK ck_role_name")
    op.execute("ALTER TABLE role ADD CONSTRAINT ck_role_name CHECK (name IN ('Super Admin', 'Program User', 'Lab User'))")
