"""Snapshot the registered origin when an invocation is claimed.

Revision ID: 0011
Revises: 0010
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0011"
down_revision: str | Sequence[str] | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint("invocations_candybar_id_fkey", "invocations", type_="foreignkey")
    op.add_column("invocations", sa.Column("project_captured", sa.Boolean(), nullable=True))
    op.add_column("invocations", sa.Column("origin_project", sa.Text(), nullable=True))
    op.add_column("invocations", sa.Column("launch_state", sa.Text(), nullable=True))


def downgrade() -> None:
    # Refuse downgrade when retained invocations outlive deleted definitions.
    op.create_foreign_key(
        "invocations_candybar_id_fkey", "invocations", "candybars",
        ["candybar_id"], ["id"], ondelete="CASCADE",
    )
    op.drop_column("invocations", "launch_state")
    op.drop_column("invocations", "origin_project")
    op.drop_column("invocations", "project_captured")
