"""Approvals routed to an administrator: approvals.approver_role ("" = the requester decides, "admin")

Revision ID: 0007_approval_approver
Revises: 0006_user_signup
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007_approval_approver"
down_revision: str | None = "0006_user_signup"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("approvals", schema=None) as batch_op:
        batch_op.add_column(sa.Column("approver_role", sa.String(length=16), server_default="", nullable=False))


def downgrade() -> None:
    with op.batch_alter_table("approvals", schema=None) as batch_op:
        batch_op.drop_column("approver_role")
