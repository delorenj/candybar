"""Durable identity, finite occurrences, and transactional deletion outbox.

Revision ID: 0012
Revises: 0011
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "candybar_records",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("name", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True)),
    )
    op.execute("""
        INSERT INTO candybar_records (id, name, created_at)
        SELECT id, name, created_at FROM candybars
    """)
    # 0011 deliberately permitted orphan invocation history. Do not lose it
    # or invent a name/deletion fact for an identity whose definition is gone.
    op.execute("""
        INSERT INTO candybar_records (id, created_at)
        SELECT candybar_id, min(created_at) FROM invocations
        GROUP BY candybar_id ON CONFLICT (id) DO NOTHING
    """)
    op.create_foreign_key(
        "candybars_record_id_fkey", "candybars", "candybar_records", ["id"], ["id"],
    )
    op.create_foreign_key(
        "invocations_candybar_id_fkey", "invocations", "candybar_records",
        ["candybar_id"], ["id"],
    )
    for table in ("skips", "steward_tasks"):
        op.drop_constraint(f"{table}_candybar_id_fkey", table, type_="foreignkey")
        op.create_foreign_key(
            f"{table}_candybar_id_fkey", table, "candybar_records", ["candybar_id"], ["id"],
        )
    op.add_column("candybars", sa.Column("dates", JSONB(none_as_null=True), nullable=True))
    op.add_column("candybars", sa.Column("finite_history", sa.Boolean(), server_default=sa.false(), nullable=False))
    op.alter_column("candybars", "schedule", nullable=True)
    op.create_check_constraint(
        "candybars_schedule_union", "candybars", "(schedule IS NULL) <> (dates IS NULL)"
    )
    op.create_table(
        "candybar_occurrences",
        sa.Column("candybar_id", sa.Uuid(), sa.ForeignKey("candybar_records.id"), primary_key=True),
        sa.Column("fire_time", sa.DateTime(timezone=True), primary_key=True),
        sa.Column("local_date", sa.Text(), nullable=False),
        sa.Column("claimed_at", sa.DateTime(timezone=True)),
        sa.Column("invocation_id", sa.Uuid()),
        sa.Column("settled_at", sa.DateTime(timezone=True)),
        sa.Column("disposition", sa.Text()),
        sa.Column("listed", sa.Boolean(), nullable=False),
        sa.CheckConstraint("(settled_at IS NULL) = (disposition IS NULL)", name="occurrence_terminal"),
    )
    op.create_table(
        "candybar_pending_invocations",
        sa.Column("idempotency_key", sa.Text(), primary_key=True),
        sa.Column("candybar_id", sa.Uuid(), sa.ForeignKey("candybar_records.id"), nullable=False),
        sa.Column("fire_time", sa.DateTime(timezone=True)),
        sa.Column("finite", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("schedule", sa.Text(), nullable=True),
        sa.Column("timezone", sa.Text(), nullable=True),
        sa.Column("envelope", JSONB, nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True)),
        sa.Column("resolved_at", sa.DateTime(timezone=True)),
    )
    op.create_table(
        "candybar_deletion_outbox",
        sa.Column("event_id", sa.Uuid(), primary_key=True),
        sa.Column("candybar_id", sa.Uuid(), sa.ForeignKey("candybar_records.id"), nullable=False, unique=True),
        sa.Column("envelope", JSONB, nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True)),
    )


def downgrade() -> None:
    # Restoring the old cascade model is unsafe once definitions have been
    # physically removed. Refuse before making any destructive change.
    op.execute("""
        DO $$ BEGIN
          IF EXISTS (SELECT 1 FROM candybar_records r
                     LEFT JOIN candybars c ON c.id = r.id WHERE c.id IS NULL)
             OR EXISTS (SELECT 1 FROM candybars WHERE dates IS NOT NULL)
             OR EXISTS (SELECT 1 FROM candybar_occurrences)
             OR EXISTS (SELECT 1 FROM candybar_pending_invocations) THEN
            RAISE EXCEPTION '0012 downgrade would lose retained or finite history';
          END IF;
        END $$
    """)
    op.drop_table("candybar_deletion_outbox")
    op.drop_table("candybar_pending_invocations")
    op.drop_table("candybar_occurrences")
    op.drop_constraint("candybars_schedule_union", "candybars", type_="check")
    op.alter_column("candybars", "schedule", nullable=False)
    op.drop_column("candybars", "dates")
    op.drop_column("candybars", "finite_history")
    for table in ("skips", "steward_tasks", "invocations"):
        op.drop_constraint(f"{table}_candybar_id_fkey", table, type_="foreignkey")
        if table != "invocations":
            op.create_foreign_key(
                f"{table}_candybar_id_fkey", table, "candybars",
                ["candybar_id"], ["id"], ondelete="CASCADE",
            )
    op.drop_constraint("candybars_record_id_fkey", "candybars", type_="foreignkey")
    op.drop_table("candybar_records")
