"""SQLAlchemy models for the candybar registry (AD-10 ERD).

Attribute detail is code-owned (spine ERD fixes names + relationships only).
`invocations` carries the fields the executor (1.6) obviously needs;
`skips` carries what Epic 2's skip operations need. `total_invoked` /
`total_successful` on `candybars` are updated in the SAME transaction as the
terminal invocation row — that write path lands with Story 1.6.
All datetimes are timestamptz: UTC everywhere (AD-13).
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Double,
    ForeignKey,
    Index,
    Text,
    false,
    text,
    true,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

TRIGGERS = ("scheduled", "manual", "misfire")
RESULTS = ("success", "fail")

# Steward tasks (steward-contract.md section 3, migration 0008).
STEWARD_ACTIONS = ("enrich", "fix", "evaluate", "refactor")
STEWARD_STATUSES = ("queued", "running", "succeeded", "failed")
STEWARD_ACTIVE_STATUSES = ("queued", "running")
STEWARD_TERMINAL_STATUSES = ("succeeded", "failed")

# Skip kinds (Epic 2 owns the vocabulary). The kind is also the `skipped`
# event's `data.reason` for an operator skip.
SKIP_OCCURRENCE = "occurrence"  # one fire `{candybar_id, fire_time}` (Story 2.3)
SKIP_REST_OF_DAY = "rest_of_day"  # one candybar-local date `{candybar_id, day}` (Story 2.4, AD-16)
SKIP_KINDS = (SKIP_OCCURRENCE, SKIP_REST_OF_DAY)


class Base(DeclarativeBase):
    pass


class CandybarRecord(Base):
    """Retained UUID identity; never deleted with the active definition."""

    __tablename__ = "candybar_records"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    name: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CandybarOccurrence(Base):
    __tablename__ = "candybar_occurrences"

    candybar_id: Mapped[UUID] = mapped_column(ForeignKey("candybar_records.id"), primary_key=True)
    fire_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    local_date: Mapped[str] = mapped_column(Text, nullable=False)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    invocation_id: Mapped[UUID | None] = mapped_column()
    settled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    disposition: Mapped[str | None] = mapped_column(Text)
    # Replaced, unclaimed future dates remain historical evidence, but are
    # not members of the current finite definition's exhaustion set.
    listed: Mapped[bool] = mapped_column(default=True, nullable=False)

    __table_args__ = (CheckConstraint("(settled_at IS NULL) = (disposition IS NULL)", name="occurrence_terminal"),)


class CandybarDeletionOutbox(Base):
    __tablename__ = "candybar_deletion_outbox"

    event_id: Mapped[UUID] = mapped_column(primary_key=True)
    candybar_id: Mapped[UUID] = mapped_column(
        ForeignKey("candybar_records.id"), nullable=False, unique=True
    )
    envelope: Mapped[dict] = mapped_column(JSONB, nullable=False)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PendingInvocation(Base):
    """Durable command reservation, retained until claim or recorded skip."""

    __tablename__ = "candybar_pending_invocations"

    idempotency_key: Mapped[str] = mapped_column(Text, primary_key=True)
    candybar_id: Mapped[UUID] = mapped_column(ForeignKey("candybar_records.id"), nullable=False)
    fire_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finite: Mapped[bool] = mapped_column(nullable=False, default=False, server_default=false())
    schedule: Mapped[str | None] = mapped_column(Text, nullable=True)
    timezone: Mapped[str | None] = mapped_column(Text, nullable=True)
    envelope: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Candybar(Base):
    __tablename__ = "candybars"

    id: Mapped[UUID] = mapped_column(ForeignKey("candybar_records.id"), primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    tags: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    schedule: Mapped[str | None] = mapped_column(Text, nullable=True)
    dates: Mapped[list | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    finite_history: Mapped[bool] = mapped_column(default=False, server_default=false(), nullable=False)
    # IANA zone the cron is read in (Story 7.1, AD-16, migration 0005); every
    # stored and emitted timestamp stays UTC.
    timezone: Mapped[str] = mapped_column(Text, nullable=False, default="UTC", server_default="UTC")
    # The exec default for rows without a runner; for a runner row it holds the
    # runner's short label (`runners.runner_label`) so it stays NOT NULL.
    entrypoint: Mapped[str] = mapped_column(Text, nullable=False)
    # How the executor starts the job (Story 7.3, AD-18, migration 0006):
    # `{kind: exec|systemd, ...}`, or SQL NULL for the bare-entrypoint default.
    runner: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    noise: Mapped[bool] = mapped_column(nullable=False, default=False)
    # A disabled candybar is never dispatched and has no upcoming schedule rows
    # (Story 7.5, AD-21, migration 0007): a migration cutover registers it
    # disabled and enables it once the native scheduler is retired.
    enabled: Mapped[bool] = mapped_column(nullable=False, default=True, server_default=true())
    # Archived (steward contract section 1, migration 0008): hidden from lists
    # and never scheduled. Archiving also disables; unarchiving leaves it
    # disabled until an explicit enable, and enabling an archived row is a 409.
    archived: Mapped[bool] = mapped_column(nullable=False, default=False, server_default=false())
    total_invoked: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    total_successful: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (CheckConstraint("(schedule IS NULL) <> (dates IS NULL)", name="candybars_schedule_union"),)

class Invocation(Base):
    __tablename__ = "invocations"

    # id IS the invocation_id carried by the invoke command / lifecycle events.
    id: Mapped[UUID] = mapped_column(primary_key=True)
    candybar_id: Mapped[UUID] = mapped_column(ForeignKey("candybar_records.id"), nullable=False)
    trigger: Mapped[str] = mapped_column(Text, nullable=False)
    tick_id: Mapped[str | None] = mapped_column(Text)
    idempotency_key: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    # NULL captured marker denotes a pre-migration row; true with NULL project
    # records a deliberately unknown origin.
    project_captured: Mapped[bool | None] = mapped_column(nullable=True)
    origin_project: Mapped[str | None] = mapped_column(Text, nullable=True)
    launch_state: Mapped[str | None] = mapped_column(Text, nullable=True)
    result: Mapped[str | None] = mapped_column(Text)  # null until terminal
    exit_code: Mapped[int | None] = mapped_column()
    runtime_ms: Mapped[int | None] = mapped_column()
    error_message: Mapped[str | None] = mapped_column(Text)
    stderr_tail: Mapped[str | None] = mapped_column(Text)
    token_spend: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    cost_usd: Mapped[Decimal | None] = mapped_column()
    # Executor-measured from the cgroup scope (Story 3.1, migration 0002).
    memory_peak_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    cpu_load: Mapped[float] = mapped_column(Double, nullable=False, default=0.0)
    # CPU time in core-seconds as the runner measured it; NULL = not measured
    # (cpu_load cannot say that: it reads 0 when unmeasured; migration 0010).
    cpu_seconds: Mapped[float | None] = mapped_column(Double, nullable=True)
    # Executor-measured via nvidia-smi pmon (Story 3.2, migration 0004).
    gpu_load: Mapped[float] = mapped_column(Double, nullable=False, default=0.0)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (Index("invocations_candybar_started", "candybar_id", "started_at"),)


class Skip(Base):
    __tablename__ = "skips"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    candybar_id: Mapped[UUID] = mapped_column(
        ForeignKey("candybar_records.id"), nullable=False
    )
    kind: Mapped[str] = mapped_column(Text, nullable=False)  # one of SKIP_KINDS
    # `occurrence`: the suppressed UTC fire minute.
    fire_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    day: Mapped[date | None] = mapped_column()
    reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (Index("skips_candybar", "candybar_id"),)


class DispatchCursor(Base):
    """The dispatcher's durable last-seen tick (Story 2.2, AD-6).

    One row per tick consumer, keyed by its durable name. `tick_minute` is the
    newest UTC tick minute fully dispatched; it only ever moves forward. A
    consumed tick more than one minute past it marks the gap whose missed
    fires are coalesced. Dispatcher state, not schedule-override state: the
    `skips` table stays operator overrides (2.3/2.4).
    """

    __tablename__ = "dispatch_cursor"

    name: Mapped[str] = mapped_column(Text, primary_key=True)
    tick_minute: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class CandybarProfile(Base):
    """One candybar's steward profile: overview, project, evaluation (steward contract section 2).

    Created lazily on the first write; the JSON columns hold the contract's
    camelCase shapes exactly as validated (`candybar.steward.model`).
    """

    __tablename__ = "candybar_profiles"

    candybar_id: Mapped[UUID] = mapped_column(
        ForeignKey("candybars.id", ondelete="CASCADE"), primary_key=True
    )
    overview: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    template_version: Mapped[int | None] = mapped_column(nullable=True)
    project: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    enriched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    enrich_task_id: Mapped[UUID | None] = mapped_column(nullable=True)
    evaluation: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class StewardTask(Base):
    """One steward task: enrich, fix, evaluate or refactor (steward contract section 3)."""

    __tablename__ = "steward_tasks"

    id: Mapped[UUID] = mapped_column(primary_key=True)
    candybar_id: Mapped[UUID] = mapped_column(
        ForeignKey("candybar_records.id"), nullable=False
    )
    action: Mapped[str] = mapped_column(Text, nullable=False)  # one of STEWARD_ACTIONS
    status: Mapped[str] = mapped_column(Text, nullable=False)  # one of STEWARD_STATUSES
    model: Mapped[str] = mapped_column(Text, nullable=False)
    # A follow-up points at the evaluate that queued it.
    parent_task_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("steward_tasks.id", ondelete="SET NULL"), nullable=True
    )
    session_id: Mapped[str | None] = mapped_column(Text)
    outcome: Mapped[str | None] = mapped_column(Text)
    summary: Mapped[str | None] = mapped_column(Text)
    report_key: Mapped[str | None] = mapped_column(Text)
    invocation_id: Mapped[UUID | None] = mapped_column(nullable=True)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The OpenCode session's spend and token usage (migration 0009).
    cost_usd: Mapped[float | None] = mapped_column(Double, nullable=True)
    tokens: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True), nullable=True)

    __table_args__ = (
        Index("steward_tasks_candybar_created", "candybar_id", "created_at"),
        # At most one queued-or-running task per (candybar, action): the API's
        # 409 rule, enforced by the database too.
        Index(
            "steward_tasks_active",
            "candybar_id",
            "action",
            unique=True,
            postgresql_where=text("status IN ('queued', 'running')"),
        ),
    )


class CandybarCost(Base):
    """One candybar's rolling-window cost totals (migration 0010).

    `totals` holds sums and counts only (`registry.store.COST_TOTALS_SQL`);
    averages, projections and tiers are derived at read time (`candybar.costs`),
    so a changed schedule or threshold needs no recompute.
    """

    __tablename__ = "candybar_costs"

    candybar_id: Mapped[UUID] = mapped_column(
        ForeignKey("candybars.id", ondelete="CASCADE"), primary_key=True
    )
    window_days: Mapped[int] = mapped_column(nullable=False)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    totals: Mapped[dict] = mapped_column(JSONB, nullable=False)


# Names the sole-writer guard and migration agree on.
TABLES = (
    "candybar_records",
    "candybar_occurrences",
    "candybar_deletion_outbox",
    "candybar_pending_invocations",
    "candybars",
    "invocations",
    "skips",
    "dispatch_cursor",
    "candybar_profiles",
    "steward_tasks",
    "candybar_costs",
)
