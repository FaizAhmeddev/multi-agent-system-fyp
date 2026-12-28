"""Self sign-up: users.signup_status (pending, approved, rejected) and users.signup_note

Revision ID: 0006_user_signup
Revises: 0005_doc_finance_ops
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006_user_signup"
down_revision: str | None = "0005_doc_finance_ops"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.add_column(sa.Column("signup_status", sa.String(length=20), server_default="", nullable=False))
        batch_op.add_column(sa.Column("signup_note", sa.String(length=500), server_default="", nullable=False))


def downgrade() -> None:
    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.drop_column("signup_note")
        batch_op.drop_column("signup_status")
