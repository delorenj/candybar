"""Registry store: the daemon's sole Postgres access layer (AD-10).

Every read/write of the `candybar` database goes through this module (or the
alembic migrations under deploy/). The sole-writer guard test pins it: no
other module under src/candybar/ may import sqlalchemy or psycopg.
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import AsyncIterator, Collection
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, tzinfo
from decimal import Decimal
from uuid import UUID, uuid5

from sqlalchemy import (
    ARRAY,
    Text,
    Uuid,
    and_,
    any_,
    bindparam,
    func,
    or_,
    select,
    text,
    update,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

from ..costs import window_days as cost_window_days
from ..runners import runner_label
from ..schedules import ScheduleStrategy
from ..text import scrub_optional
from ..timezones import DEFAULT_TIMEZONE, resolve_timezone
from .finite import (
    FiniteClaimRefused,
    claim_occurrence,
    lock_definition,
    release_invoke,
    replace_dates,
    settle_occurrence,
)
from .ids import uuid7
from .manifest import CandybarManifest
from .models import (
    SKIP_OCCURRENCE,
    SKIP_REST_OF_DAY,
    STEWARD_ACTIVE_STATUSES,
    Candybar,
    CandybarCost,
    CandybarProfile,
    CandybarRecord,
    DispatchCursor,
    Invocation,
    PendingInvocation,
    Skip,
    StewardTask,
)

DATABASE_URL_ENV = "DATABASE_URL"
DEFAULT_DATABASE_URL = "postgresql+psycopg://localhost:5432/candybar"
# Skip row ids are UUIDv5 of the override's identity, so storing the same
# skip twice is a primary-key no-op (Story 2.3) — no unique index migration.
SKIP_NAMESPACE = UUID("5b1c0f3e-8a52-4d0b-9a7e-2c6f1d4e8b90")


class DuplicateNameError(Exception):
    """A candybar with this name already exists (unique constraint hit).

    Registry-level error so callers never import sqlalchemy themselves — the
    sole-writer guard forbids DB imports outside this package.
    """


class UnknownCandybarError(KeyError):
    """No candybar with this id is registered (e.g. storing a skip for it)."""


class DuplicateInvocationError(Exception):
    """The idempotency_key is already recorded (unique constraint hit).

    Raised out of the terminal write so the caller's transaction rolls back;
    the redelivery path then reloads the recorded row and republishes.
    """


def normalize_dsn(url: str) -> str:
    """Force the psycopg (v3) driver: bare `postgresql://` would default to psycopg2."""
    for bare in ("postgresql://", "postgres://"):
        if url.startswith(bare):
            return "postgresql+psycopg://" + url[len(bare) :]
    return url


def database_url() -> str:
    """Registry DSN from the ecosystem-convention `DATABASE_URL` env var."""
    return normalize_dsn(os.environ.get(DATABASE_URL_ENV, DEFAULT_DATABASE_URL))


def create_registry_engine(url: str | None = None) -> AsyncEngine:
    return create_async_engine(normalize_dsn(url) if url else database_url(), pool_pre_ping=True)


@asynccontextmanager
async def session_scope(engine: AsyncEngine) -> AsyncIterator[AsyncSession]:
    session = AsyncSession(engine, expire_on_commit=False)
    try:
        yield session
        await session.commit()
    except BaseException:
        await session.rollback()
        raise
    finally:
        await session.close()


async def name_taken(session: AsyncSession, name: str) -> bool:
    result = await session.execute(select(Candybar.id).where(Candybar.name == name))
    return result.scalar_one_or_none() is not None


@dataclass(frozen=True)
class ScheduleEntry:
    id: UUID
    name: str
    schedule: str | None
    # Fires before registration are never "missed" (Story 2.2). None = unknown:
    # no floor beyond the dispatcher cursor.
    created_at: datetime | None = None
    # IANA zone the schedule is read in (AD-16). A stored name that no longer
    # resolves raises TimezoneError from `tz`: the dispatcher skips that one
    # candybar rather than fire it at the wrong hour.
    timezone: str = DEFAULT_TIMEZONE

    dates: tuple[str, ...] | None = None

    @property
    def strategy(self):
        return ScheduleStrategy.of(self)

    @property
    def tz(self) -> tzinfo:
        return resolve_timezone(self.timezone)


async def list_schedules(session: AsyncSession) -> list[ScheduleEntry]:
    """The dispatchable inventory, without exposing ORM to dispatchers.

    Enabled candybars only (Story 7.5, AD-21): a disabled candybar is never
    dispatched, on the tick path or as a misfire.
    """
    result = await session.execute(
        select(
            Candybar.id,
            Candybar.name,
            Candybar.schedule,
            Candybar.created_at,
            Candybar.timezone,
            Candybar.dates,
        ).where(Candybar.enabled.is_(True))
    )
    return [
        ScheduleEntry(
            id=id, name=name, schedule=schedule, created_at=created_at, timezone=timezone,
            dates=tuple(dates) if dates is not None else None
        )
        for id, name, schedule, created_at, timezone, dates in result
    ]


def _require_tick_minute(minute: datetime, what: str = "cursor minute") -> None:
    if minute.tzinfo is None or minute.utcoffset() is None or minute.utcoffset().total_seconds():
        raise ValueError(f"{what} must be timezone-aware UTC")
    if minute.second or minute.microsecond:
        raise ValueError(f"{what} must be on a minute boundary")


async def get_dispatch_cursor(session: AsyncSession, name: str) -> datetime | None:
    """The newest tick minute the named tick consumer fully dispatched, or None."""
    result = await session.execute(
        select(DispatchCursor.tick_minute).where(DispatchCursor.name == name)
    )
    minute = result.scalar_one_or_none()
    return minute.astimezone(UTC) if minute is not None else None


async def advance_dispatch_cursor(session: AsyncSession, name: str, minute: datetime) -> None:
    """Move the named cursor forward to `minute`; never backwards (Story 2.2).

    One atomic upsert with GREATEST: a redelivered or replayed older tick, or
    a second dispatcher racing on an older minute, can never rewind it.
    """
    _require_tick_minute(minute)
    now = datetime.now(UTC)
    stmt = pg_insert(DispatchCursor).values(name=name, tick_minute=minute, updated_at=now)
    stmt = stmt.on_conflict_do_update(
        index_elements=[DispatchCursor.name],
        set_={
            "tick_minute": func.greatest(DispatchCursor.tick_minute, stmt.excluded.tick_minute),
            "updated_at": now,
        },
    )
    await session.execute(stmt)


@dataclass(frozen=True)
class SkipEntry:
    """One schedule override row (`skips`), without exposing the ORM."""

    id: UUID
    candybar_id: UUID
    kind: str
    fire_time: datetime | None
    day: date | None
    reason: str | None  # free operator note; never the event reason
    created_at: datetime


def _skip_entry(row: Skip) -> SkipEntry:
    return SkipEntry(
        id=row.id,
        candybar_id=row.candybar_id,
        kind=row.kind,
        fire_time=row.fire_time.astimezone(UTC) if row.fire_time is not None else None,
        day=row.day,
        reason=row.reason,
        created_at=row.created_at,
    )


def occurrence_skip_id(candybar_id: UUID, fire_time: datetime) -> UUID:
    """The deterministic row id of the occurrence skip `{candybar_id, fire_time}`."""
    _require_tick_minute(fire_time, "fire_time")
    epoch_minute = int(fire_time.timestamp()) // 60
    return uuid5(SKIP_NAMESPACE, f"{SKIP_OCCURRENCE}:{candybar_id}:{epoch_minute}")


async def add_occurrence_skip(
    session: AsyncSession, candybar_id: UUID, fire_time: datetime, *, reason: str | None = None
) -> tuple[SkipEntry, bool]:
    """Store a skip of the single fire `fire_time` of a candybar (Story 2.3).

    Idempotent: returns `(entry, created)`, and `created` is False when the
    same skip was already stored (the first row, and its note, are kept).
    Whether `fire_time` is a fire the schedule actually produces is the
    caller's check (the API's 404, Story 5.6): a skip that matches no fire is
    inert. Raises UnknownCandybarError and ValueError (naive/off-minute time).
    """
    _require_tick_minute(fire_time, "fire_time")
    active = await lock_definition(session, candybar_id)
    if active is None:
        raise UnknownCandybarError(str(candybar_id))
    skip_id = occurrence_skip_id(candybar_id, fire_time)
    stmt = (
        pg_insert(Skip)
        .values(
            id=skip_id,
            candybar_id=candybar_id,
            kind=SKIP_OCCURRENCE,
            fire_time=fire_time,
            day=None,
            reason=reason,
            created_at=datetime.now(UTC),
        )
        .on_conflict_do_nothing(index_elements=[Skip.id])
        .returning(Skip.id)
    )
    try:
        created = (await session.execute(stmt)).scalar_one_or_none() is not None
    except IntegrityError as exc:  # the candybar was deleted under us
        if "skips_candybar_id_fkey" in str(exc):
            raise UnknownCandybarError(str(candybar_id)) from exc
        raise
    row = await session.get(Skip, skip_id, populate_existing=True)
    if active.dates is not None:
        await settle_occurrence(session, candybar_id, fire_time, SKIP_OCCURRENCE)
    return _skip_entry(row), created


def _require_date(day: date) -> None:
    # A datetime IS a date subclass; the override's identity is the UTC date,
    # so a datetime (or anything else) is a caller bug, refused not coerced.
    if isinstance(day, datetime) or not isinstance(day, date):
        # ValueError (not TypeError): invalid skip inputs are one error class
        # for callers, matching add_occurrence_skip's bad-time ValueError.
        raise ValueError(  # noqa: TRY004
            "day must be a datetime.date (a UTC calendar date)"
        )


def rest_of_day_skip_id(candybar_id: UUID, day: date) -> UUID:
    """The deterministic row id of the rest-of-day skip `{candybar_id, day}`."""
    _require_date(day)
    return uuid5(SKIP_NAMESPACE, f"{SKIP_REST_OF_DAY}:{candybar_id}:{day.isoformat()}")


async def skip_stored(session: AsyncSession, skip_id: UUID) -> bool:
    """Whether a skip row with this (deterministic) id already exists (Story 5.6).

    The API's repeat-POST check: a skip already stored publishes no second
    fact. Skip ids are derived from the skip itself, so the read is a plain
    primary-key lookup.
    """
    return await session.get(Skip, skip_id) is not None


async def add_rest_of_day_skip(
    session: AsyncSession, candybar_id: UUID, day: date, *, reason: str | None = None
) -> tuple[SkipEntry, bool]:
    """Store a skip of every remaining fire of a candybar on the UTC date `day`.

    The stored date covers that whole UTC day; already-dispatched fires are
    unaffected (their ticks are gone), and the following UTC day dispatches
    normally. Idempotent, same contract as `add_occurrence_skip`: `(entry,
    created)`, `created` False keeps the first row and its note. Whether the
    schedule fires at all on `day` is the caller's check (the API's 404,
    Story 5.6): a fireless or past date stores inertly. Raises
    UnknownCandybarError and ValueError (a non-`date` day, incl. `datetime`).
    """
    _require_date(day)
    active = await lock_definition(session, candybar_id)
    if active is None:
        raise UnknownCandybarError(str(candybar_id))
    skip_id = rest_of_day_skip_id(candybar_id, day)
    stmt = (
        pg_insert(Skip)
        .values(
            id=skip_id,
            candybar_id=candybar_id,
            kind=SKIP_REST_OF_DAY,
            fire_time=None,
            day=day,
            reason=reason,
            created_at=datetime.now(UTC),
        )
        .on_conflict_do_nothing(index_elements=[Skip.id])
        .returning(Skip.id)
    )
    try:
        created = (await session.execute(stmt)).scalar_one_or_none() is not None
    except IntegrityError as exc:  # the candybar was deleted under us
        if "skips_candybar_id_fkey" in str(exc):
            raise UnknownCandybarError(str(candybar_id)) from exc
        raise
    row = await session.get(Skip, skip_id, populate_existing=True)
    if active.dates is not None:
        for fire in ScheduleStrategy.of(active).instants:
            if fire.astimezone(resolve_timezone(active.timezone)).date() == day:
                await settle_occurrence(session, candybar_id, fire, SKIP_REST_OF_DAY)
    return _skip_entry(row), created


async def list_skips(
    session: AsyncSession, start: datetime, end: datetime | None = None
) -> list[SkipEntry]:
    """Operator skips relevant to the UTC window `start <= t < end`.

    Occurrence rows with `start <= fire_time < end` (Story 2.3) plus
    rest-of-day rows whose date intersects the window (Story 2.4): fires in
    the window have dates in `[start.date(), (end - 1m).date()]`, and a day
    row matters iff its `day` is in that range. `end=None` is open-ended
    (Story 5.3's next-fire read): every skip at or after `start`, so the read
    is bounded by the stored future skips, never by history. Ordered by
    fire_time, then day, then candybar id; day rows (NULL fire_time) sort
    last, oldest date first — every key can tie, so the triple keeps the
    order deterministic.
    """
    _require_tick_minute(start, "window start")
    occurrence = [Skip.kind == SKIP_OCCURRENCE, Skip.fire_time >= start]
    day = [Skip.kind == SKIP_REST_OF_DAY, Skip.day >= start.date()]
    if end is not None:
        _require_tick_minute(end, "window end")
        occurrence.append(Skip.fire_time < end)
        day.append(Skip.day <= (end - timedelta(minutes=1)).date())
    result = await session.scalars(
        select(Skip)
        .where(or_(and_(*occurrence), and_(*day)))
        .order_by(Skip.fire_time, Skip.day, Skip.candybar_id)
    )
    return [_skip_entry(row) for row in result]


async def insert_candybar(
    session: AsyncSession, manifest: CandybarManifest, *, candybar_id: UUID | None = None
) -> Candybar:
    """Insert the registry row for a validated manifest. Caller commits (session_scope).

    `candybar_id` is supplied by callers that already referenced the id (e.g. the
    API publishes `candybar.created` carrying it BEFORE the row commits).
    """
    now = datetime.now(UTC)
    manifest.require_future(now)
    identity = candybar_id or uuid7()
    session.add(CandybarRecord(id=identity, name=manifest.name, created_at=now))
    await session.flush()
    row = Candybar(
        id=identity,
        name=manifest.name,
        description=manifest.description,
        tags=list(manifest.tags),
        schedule=manifest.schedule,
        dates=manifest.dates,
        timezone=manifest.timezone,
        entrypoint=manifest.entrypoint_label,
        runner=dict(manifest.runner) if manifest.runner is not None else None,
        noise=manifest.noise,
        enabled=manifest.enabled,
        archived=False,
        total_invoked=0,
        total_successful=0,
        created_at=now,
        updated_at=now,
    )
    session.add(row)
    try:
        await session.flush()  # surface unique violations here, inside the transaction
    except IntegrityError as exc:
        if "candybars_name_key" in str(exc):
            raise DuplicateNameError(manifest.name) from exc
        raise  # a different constraint fired — never misreport it as a name clash
    if manifest.dates is not None:
        await replace_dates(session, row, ScheduleStrategy.of(manifest), now=now, newly_supplied=True)
        await session.flush()
    return row


async def get_candybar(session: AsyncSession, candybar_id: UUID) -> Candybar | None:
    """The registry row for a candybar id, or None when unknown."""
    return await session.get(Candybar, candybar_id)


async def list_candybars(session: AsyncSession) -> list[Candybar]:
    """Every registered candybar, oldest first (created_at, then id) — Story 5.1."""
    result = await session.scalars(select(Candybar).order_by(Candybar.created_at, Candybar.id))
    return list(result.all())


async def lock_candybar(session: AsyncSession, candybar_id: UUID) -> Candybar | None:
    """The candybar row locked FOR UPDATE until the caller's commit, or None.

    Serializes concurrent definition updates of one candybar (Story 5.1): each
    diffs against the row the previous one committed, so `updated.changes`
    never reports a stale before-image.
    """
    return await lock_definition(session, candybar_id)


async def lock_noise_batch(session: AsyncSession, ids: Collection[UUID]) -> list[Candybar]:
    """Lock every row a noise-collection replace can change, FOR UPDATE, ordered by id.

    Story 5.5's `PUT /noise/batch` sets `noise` to exactly `id in ids`, so
    the rows it can change are the given ids plus the rows that are noise
    now. One statement locks them in id order, so two batches never
    deadlock; a single-row locker (PATCH, the noise routes, the executor's
    counter bump) holds one row and cannot close a cycle. A row outside the
    set that turns noise meanwhile is a later call in a valid serial order.
    Given ids that are not registered are simply absent from the result:
    the caller's unknown-id check. The ids travel as ONE uuid[] parameter.
    """
    wanted = bindparam("noise_ids", list(ids), type_=ARRAY(Uuid()))
    result = await session.scalars(
        select(Candybar)
        .where(or_(Candybar.noise.is_(True), Candybar.id == any_(wanted)))
        .order_by(Candybar.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return list(result.all())


# Definition fields a caller may change (Story 5.1); ids, timestamps and
# counters are registry-owned.
UPDATABLE_FIELDS = (
    "name",
    "description",
    "tags",
    "schedule",
    "dates",
    "timezone",
    "entrypoint",
    "runner",
    "noise",
    "enabled",
    # Steward contract section 1: set only by POST /candybars/{id}/archived.
    "archived",
)


async def update_candybar(
    session: AsyncSession, row: Candybar, changes: dict[str, object]
) -> Candybar:
    """Apply `changes` to a (locked) candybar row and flush. Caller commits.

    Raises DuplicateNameError when a rename hits the unique name constraint.
    """
    unknown = set(changes) - set(UPDATABLE_FIELDS)
    if unknown:
        raise ValueError(f"not updatable: {sorted(unknown)}")
    if any(k in changes for k in ("schedule", "dates", "timezone")):
        wanted = ScheduleStrategy(
            schedule=changes.get("schedule", row.schedule) if "dates" not in changes else None,
            dates=tuple(changes.get("dates", row.dates) or ()) if (
                changes.get("dates", row.dates) is not None and "schedule" not in changes
            ) else None,
            timezone=changes.get("timezone", row.timezone),
        )
        retained = await replace_dates(session, row, wanted, now=datetime.now(UTC),
                                       newly_supplied=("dates" in changes or "timezone" in changes))
        changes = {**changes, "schedule": retained.schedule,
                   "dates": list(retained.dates) if retained.dates is not None else None}
    for field_name, value in changes.items():
        setattr(row, field_name, list(value) if field_name == "tags" else value)  # type: ignore[arg-type]
    if changes.get("runner") is not None:
        # A runner row keeps its short label in the NOT NULL entrypoint column.
        row.entrypoint = runner_label(changes["runner"])  # type: ignore[arg-type]
    elif "entrypoint" in changes and "runner" not in changes:
        row.runner = None  # an entrypoint replaces the runner (the exec default)
    row.updated_at = datetime.now(UTC)
    try:
        await session.flush()
    except IntegrityError as exc:
        if "candybars_name_key" in str(exc):
            # Never touch `row` here: the failed flush expired it, and any
            # attribute load raises PendingRollbackError instead of this.
            raise DuplicateNameError(str(changes.get("name", ""))) from exc
        raise
    return row


async def candybar_enabled(session: AsyncSession, candybar_id: UUID) -> bool | None:
    """Whether a candybar is enabled (Story 7.5), or None when it is not registered."""
    result = await session.execute(select(Candybar.enabled).where(Candybar.id == candybar_id))
    return result.scalar_one_or_none()


async def get_entrypoint(session: AsyncSession, candybar_id: UUID) -> str | None:
    """The registered entrypoint for a candybar id, or None when unknown."""
    result = await session.execute(select(Candybar.entrypoint).where(Candybar.id == candybar_id))
    return result.scalar_one_or_none()


async def get_run_target(session: AsyncSession, candybar_id: UUID) -> str | dict | None:
    """What to run for a candybar id: its runner dict, else the entrypoint path.

    None when the candybar is unknown. A `str` is the exec default of a row
    with no runner; a `dict` is the stored runner definition (Story 7.3).
    """
    result = await session.execute(
        select(Candybar.entrypoint, Candybar.runner).where(Candybar.id == candybar_id)
    )
    row = result.first()
    if row is None:
        return None
    entrypoint, runner = row
    return dict(runner) if runner is not None else entrypoint


async def get_fire_context(session: AsyncSession, candybar_id: UUID) -> tuple[str, str] | None:
    """The (schedule, timezone) of a candybar, for the executor's AD-20 backlog check.

    None when the candybar is unknown (deleted between dispatch and execution).
    """
    result = await session.execute(
        select(Candybar.schedule, Candybar.timezone, Candybar.dates).where(Candybar.id == candybar_id)
    )
    row = result.first()
    if row is None:
        return None
    return (ScheduleStrategy(schedule=row.schedule, dates=tuple(row.dates), timezone=row.timezone) if row.dates is not None else row.schedule, row.timezone)


async def invocation_by_key(session: AsyncSession, idempotency_key: str) -> Invocation | None:
    """The recorded invocation for an idempotency key (the executor's dedupe read)."""
    result = await session.execute(
        select(Invocation).where(Invocation.idempotency_key == idempotency_key)
    )
    return result.scalar_one_or_none()


async def fire_results(session: AsyncSession, keys: Collection[str]) -> dict[str, str]:
    """Terminal results (`success`|`fail`) by idempotency key, for the keys recorded.

    The schedule window's past-row read (Story 5.2): one lookup on the unique
    `idempotency_key` index. The keys travel as ONE text[] parameter
    (`= ANY(:keys)`), never an expanded IN list — a day of minutely fires
    for a dozen candybars would pass psycopg's 65,535-parameter ceiling.
    No keys, no query.
    """
    if not keys:
        return {}
    result = await session.execute(
        select(Invocation.idempotency_key, Invocation.result).where(
            Invocation.idempotency_key
            == any_(bindparam("fire_keys", list(keys), type_=ARRAY(Text)))
        )
    )
    return {key: outcome for key, outcome in result if outcome is not None}


# Upper bound for one page of invocation history (the API enforces it too).
INVOCATION_LIST_MAX = 500


async def get_invocation(session: AsyncSession, invocation_id: UUID) -> Invocation | None:
    """The recorded invocation row for an invocation id, or None (unknown).

    The executor claims the row (`result` NULL) just before it spawns the
    child, so an invocation still running reads with `result` None and no
    `finished_at`; the terminal write fills both.
    """
    return await session.get(Invocation, invocation_id)


async def list_invocations(
    session: AsyncSession, candybar_id: UUID, limit: int = 50
) -> list[Invocation]:
    """A candybar's recorded invocations, newest first (index invocations_candybar_started)."""
    if not 1 <= limit <= INVOCATION_LIST_MAX:
        raise ValueError(f"limit must be within 1..{INVOCATION_LIST_MAX}, got {limit}")
    result = await session.execute(
        select(Invocation)
        .where(Invocation.candybar_id == candybar_id)
        .order_by(Invocation.started_at.desc(), Invocation.id.desc())
        .limit(limit)
    )
    return list(result.scalars().all())


@dataclass(frozen=True)
class TerminalInvocation:
    """Everything the executor learned about a finished (or unstartable) run."""

    invocation_id: UUID
    candybar_id: UUID
    trigger: str
    tick_id: str | None
    idempotency_key: str
    result: str  # "success" | "fail"
    exit_code: int | None
    runtime_ms: int | None
    error_message: str | None
    stderr_tail: str | None
    token_spend: int
    cost_usd: Decimal | None
    started_at: datetime
    finished_at: datetime
    # Executor-measured (Stories 3.1, 3.2); 0 when unmeasured.
    memory_peak_bytes: int = 0
    cpu_load: float = 0.0
    gpu_load: float = 0.0
    # CPU core-seconds the runner measured; None = not measured (migration 0010).
    cpu_seconds: float | None = None
    origin_project: str | None = None


@dataclass(frozen=True)
class InvocationClaim:
    """The pre-spawn claim: an invocations row with `result` NULL (hard-kill safety)."""

    invocation_id: UUID
    candybar_id: UUID
    trigger: str
    tick_id: str | None
    idempotency_key: str
    started_at: datetime
    project_captured: bool | None = None
    origin_project: str | None = None


async def _bump_counters(
    session: AsyncSession, candybar_id: UUID, *, invoked: int, successful: int, now: datetime,
    missing_ok: bool = False,
) -> None:
    """Atomic in-database increment (never an ORM read-modify-write).

    Concurrent executions of one candybar run as parallel tasks, and `+= 1`
    on a loaded row loses updates under READ COMMITTED. The UPDATE also
    row-locks the candybar until commit; a rollback undoes it.
    """
    bumped = await session.execute(
        update(Candybar)
        .where(Candybar.id == candybar_id)
        .values(
            total_invoked=Candybar.total_invoked + invoked,
            total_successful=Candybar.total_successful + successful,
            updated_at=now,
        )
        .execution_options(synchronize_session=False)
    )
    if bumped.rowcount == 0 and not missing_ok:
        raise KeyError(f"unknown candybar: {candybar_id}")


async def claim_invocation(
    session: AsyncSession, claim: InvocationClaim, *, blocking_since: datetime | None = None
) -> None:
    """Insert the running row (`result` NULL) and count the invocation (Story 1.6).

    Committed BEFORE the child spawns. If the executor is then SIGKILLed or
    OOM-killed mid-run, the redelivered command finds this claim and does not
    run the job a second time (deferred-work: hard-kill safety).
    `total_invoked` counts here, once per idempotency key; `total_successful`
    counts at the terminal write.

    Another unresolved claim of the same candybar refuses this one. The live
    executor passes its own start time as `blocking_since`: a claim older than
    that belongs to an executor whose processes systemd already reaped, so it
    must not stop the job forever. The old row keeps its unknown outcome.

    Raises DuplicateInvocationError when the key is already claimed or
    recorded, or an unresolved claim blocks it, and KeyError for an unknown
    candybar.
    """
    now = datetime.now(UTC)
    row = await lock_definition(session, claim.candybar_id)
    if row is None:
        raise UnknownCandybarError(str(claim.candybar_id))
    pending = await session.get(PendingInvocation, claim.idempotency_key)
    if pending is not None and pending.resolved_at is not None:
        raise FiniteClaimRefused("invocation reservation was already resolved")
    finite = pending.finite if pending is not None else row.dates is not None
    if finite and claim.trigger != "manual":
        if claim.tick_id is None:
            raise ValueError("finite scheduled claim requires tick_id")
        fire = datetime.fromtimestamp(int(claim.tick_id.removeprefix("tick:")) * 60, UTC)
        await claim_occurrence(session, row, fire, claim.invocation_id, now)
    await release_invoke(session, claim.candybar_id, claim.idempotency_key, locked=True)
    await _bump_counters(session, claim.candybar_id, invoked=1, successful=0, now=now)
    # The counter update locks the registration row until commit. All fresh
    # claims serialize on that row, including after a connection is lost.
    blocking = select(Invocation.id).where(
        Invocation.candybar_id == claim.candybar_id, Invocation.result.is_(None)
    )
    if blocking_since is not None:
        blocking = blocking.where(Invocation.started_at >= blocking_since)
    unresolved = await session.scalar(blocking.limit(1))
    if unresolved is not None:
        raise DuplicateInvocationError("candybar has an unresolved invocation")
    session.add(
        Invocation(
            id=claim.invocation_id,
            candybar_id=claim.candybar_id,
            trigger=claim.trigger,
            tick_id=claim.tick_id,
            idempotency_key=claim.idempotency_key,
            project_captured=claim.project_captured,
            origin_project=claim.origin_project,
            launch_state="pending" if claim.project_captured else None,
            result=None,
            token_spend=0,
            memory_peak_bytes=0,
            cpu_load=0.0,
            cpu_seconds=None,
            gpu_load=0.0,
            started_at=claim.started_at,
            created_at=now,
        )
    )
    try:
        await session.flush()
    except IntegrityError as exc:
        if "invocations_idempotency_key_key" in str(exc):
            raise DuplicateInvocationError(claim.idempotency_key) from exc
        raise


@asynccontextmanager
async def invocation_admission(engine: AsyncEngine, key: str) -> AsyncIterator[bool]:
    """Hold a transaction-scoped PG lock on a dedicated backend until handling ends.

    WARNING: incomplete WIP, not a safe ownership fence. Losing the DB
    backend releases this lock while the runner can remain active; another
    executor may then enter. Do not deploy until ownership-loss is repaired.
    The lock transaction is distinct from registry writes. Hash collisions only
    defer an unrelated key, never admit duplicate work. The session must stay
    connected for the entire handling interval.
    """
    digest = hashlib.sha256(("candybar-invocation:" + key).encode()).digest()
    lock_id = int.from_bytes(digest[:8], "big", signed=True)
    async with engine.connect() as conn, conn.begin():
        result = await conn.execute(text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": lock_id})
        yield bool(result.scalar_one())


async def fence_invocation_spawn(session: AsyncSession, key: str) -> bool | str:
    """Fence a spawn or atomically settle a never-started expired finite claim.

    Identity locking serializes edits, deletion and occurrence settlement with
    this decision. Only the pending state proves no spawn fence was granted;
    a started or unknown row must never be reclassified as missed.
    """
    initial = await session.scalar(select(Invocation).where(Invocation.idempotency_key == key))
    if initial is None:
        return False
    await lock_definition(session, initial.candybar_id)
    row = await session.scalar(select(Invocation).where(
        Invocation.idempotency_key == key,
    ).with_for_update().execution_options(populate_existing=True))
    if row is None or row.result is not None or row.launch_state != "pending":
        return False
    pending = await session.get(PendingInvocation, key)
    from .models import CandybarOccurrence

    fire = datetime.fromtimestamp(int(row.tick_id.removeprefix("tick:")) * 60, UTC) if row.tick_id else None
    occurrence = await session.get(CandybarOccurrence, (row.candybar_id, fire)) if fire else None
    finite = pending.finite if pending is not None else (
        occurrence is not None and occurrence.invocation_id == row.id
    )
    now = datetime.now(UTC)
    if row.trigger != "manual" and finite and fire is not None and fire < now.replace(second=0, microsecond=0):
        if occurrence is None or occurrence.invocation_id != row.id or occurrence.settled_at is not None:
            raise FiniteClaimRefused("pending finite claim has no unsettled occurrence")
        await settle_occurrence(session, row.candybar_id, fire, "missed", invocation_id=row.id, now=now)
        row.launch_state = "missed"
        row.result = "fail"
        row.error_message = "finite occurrence missed before spawn"
        row.finished_at = now
        await session.flush()
        return "missed"
    row.launch_state = "started"
    row.started_at = now
    await session.flush()
    return True


async def candybar_tags(session: AsyncSession, candybar_id: UUID) -> list[str] | None:
    """A candybar's tags, or None when it is not registered."""
    result = await session.execute(select(Candybar.tags).where(Candybar.id == candybar_id))
    tags = result.scalar_one_or_none()
    return None if tags is None else [str(tag) for tag in tags]


async def record_terminal_invocation(session: AsyncSession, record: TerminalInvocation) -> None:
    """Write the terminal outcome AND bump counters in the caller's transaction (AD-10).

    The normal path finalizes the executor's pre-spawn claim: one UPDATE
    guarded by `result IS NULL`, so exactly one writer ever finalizes a key.
    It counts `total_successful` only, because the claim already counted
    `total_invoked`. With no claim row (a run that never claimed), it inserts
    the terminal row and counts both, as Story 1.6 originally did.

    Raises DuplicateInvocationError when the key already holds a terminal
    result: the caller's session_scope rolls back, and the redelivery path
    republishes from the recorded row instead of executing twice.
    Free text is scrubbed of NUL/lone surrogates here too, so no caller can
    make the write fail (scrub_text).
    """
    now = datetime.now(UTC)
    await lock_definition(session, record.candybar_id)
    if record.trigger != "manual" and record.tick_id is not None:
        fire = datetime.fromtimestamp(int(record.tick_id.removeprefix("tick:")) * 60, UTC)
        from .models import CandybarOccurrence

        occurrence = await session.get(CandybarOccurrence, (record.candybar_id, fire))
        if occurrence is not None and occurrence.invocation_id == record.invocation_id:
            await settle_occurrence(session, record.candybar_id, fire, record.result,
                                    invocation_id=record.invocation_id, now=now)
    error_message = scrub_optional(record.error_message)
    stderr_tail = scrub_optional(record.stderr_tail)
    successful = 1 if record.result == "success" else 0
    finalized = await session.execute(
        update(Invocation)
        .where(Invocation.idempotency_key == record.idempotency_key, Invocation.result.is_(None))
        .values(
            result=record.result,
            exit_code=record.exit_code,
            runtime_ms=record.runtime_ms,
            error_message=error_message,
            stderr_tail=stderr_tail,
            token_spend=record.token_spend,
            cost_usd=record.cost_usd,
            memory_peak_bytes=record.memory_peak_bytes,
            cpu_load=record.cpu_load,
            cpu_seconds=record.cpu_seconds,
            gpu_load=record.gpu_load,
            started_at=record.started_at,
            finished_at=record.finished_at,
        )
        .execution_options(synchronize_session=False)
    )
    if finalized.rowcount == 1:
        await _bump_counters(
            session, record.candybar_id, invoked=0, successful=successful, now=now, missing_ok=True
        )
        return
    if await invocation_by_key(session, record.idempotency_key) is not None:
        raise DuplicateInvocationError(record.idempotency_key)

    await _bump_counters(session, record.candybar_id, invoked=1, successful=successful, now=now)
    session.add(
        Invocation(
            id=record.invocation_id,
            candybar_id=record.candybar_id,
            trigger=record.trigger,
            tick_id=record.tick_id,
            idempotency_key=record.idempotency_key,
            result=record.result,
            exit_code=record.exit_code,
            runtime_ms=record.runtime_ms,
            error_message=error_message,
            stderr_tail=stderr_tail,
            token_spend=record.token_spend,
            cost_usd=record.cost_usd,
            memory_peak_bytes=record.memory_peak_bytes,
            cpu_load=record.cpu_load,
            cpu_seconds=record.cpu_seconds,
            gpu_load=record.gpu_load,
            started_at=record.started_at,
            finished_at=record.finished_at,
            created_at=now,
        )
    )
    try:
        await session.flush()
    except IntegrityError as exc:
        if "invocations_idempotency_key_key" in str(exc):
            raise DuplicateInvocationError(record.idempotency_key) from exc
        raise


# ---------------------------------------------------------------------------
# Cost aggregates (migration 0010; `candybar.costs` derives everything else).

# Sums and counts only. A run counts toward CPU/GPU/memory when the runner
# measured it (`cpu_seconds` set; memory above 0) and the candybar is not n8n
# (the workflow runs inside n8n, so the runner's own meters see only its
# webhook client). Tokens and USD count every run; `tokenRuns` / `usdRuns`
# say how many actually reported one.
_COST_SELECT = """
INSERT INTO candybar_costs (candybar_id, window_days, computed_at, totals)
SELECT m.candybar_id, CAST(:days AS integer), CAST(:now AS timestamptz), jsonb_build_object(
    'runs', count(m.id),
    'failedRuns', count(m.id) FILTER (WHERE m.result = 'fail'),
    'firstRunAt', min(m.started_at),
    'lastRunAt', max(m.started_at),
    'runtimeMs', coalesce(sum(m.runtime_ms), 0),
    'cpuRuns', count(*) FILTER (WHERE m.metered),
    'cpuSeconds', coalesce(sum(m.cpu_seconds) FILTER (WHERE m.metered), 0),
    'gpuSeconds',
        coalesce(sum(m.gpu_load * m.runtime_ms / 1000.0) FILTER (WHERE m.metered), 0),
    'memRuns', count(*) FILTER (WHERE m.metered AND m.memory_peak_bytes > 0),
    'memPeakBytesSum',
        coalesce(sum(m.memory_peak_bytes) FILTER (WHERE m.metered AND m.memory_peak_bytes > 0), 0),
    'memPeakBytesMax',
        coalesce(max(m.memory_peak_bytes) FILTER (WHERE m.metered AND m.memory_peak_bytes > 0), 0),
    'memGibSeconds',
        coalesce(sum(m.memory_peak_bytes / 1073741824.0 * m.runtime_ms / 1000.0)
                 FILTER (WHERE m.metered AND m.memory_peak_bytes > 0), 0),
    'tokenSum', coalesce(sum(m.token_spend), 0),
    'tokenRuns', count(*) FILTER (WHERE m.token_spend > 0),
    'usdSum', coalesce(sum(m.cost_usd), 0),
    'usdRuns', count(m.cost_usd)
)
FROM (
    SELECT c.id AS candybar_id, i.id, i.result, i.started_at, i.runtime_ms, i.cpu_seconds,
           i.gpu_load, i.memory_peak_bytes, i.token_spend, i.cost_usd,
           (i.cpu_seconds IS NOT NULL
            AND coalesce(c.runner ->> 'kind', 'exec') <> 'n8n') AS metered
    FROM candybars AS c
    LEFT JOIN invocations AS i
      ON i.candybar_id = c.id AND i.result IS NOT NULL AND i.started_at >= CAST(:since AS timestamptz)
    {where}
) AS m
GROUP BY m.candybar_id
ON CONFLICT (candybar_id) DO UPDATE
SET window_days = EXCLUDED.window_days,
    computed_at = EXCLUDED.computed_at,
    totals = EXCLUDED.totals
"""


async def refresh_costs(
    session: AsyncSession,
    candybar_id: UUID | None = None,
    *,
    window_days: int | None = None,
    now: datetime | None = None,
) -> int:
    """Recompute one candybar's cost totals (or every candybar's) over the rolling window.

    One INSERT ... SELECT ... ON CONFLICT statement: the executor calls it after
    each terminal write (event-driven, no poll), and `candybar cost --refresh`
    calls it for all rows (backfill, and a window change). Returns the rows
    written.
    """
    days = window_days if window_days is not None else cost_window_days()
    stamp = now or datetime.now(UTC)
    params: dict[str, object] = {"days": days, "now": stamp, "since": stamp - timedelta(days=days)}
    where = ""
    if candybar_id is not None:
        where = "WHERE c.id = CAST(:candybar_id AS uuid)"
        params["candybar_id"] = candybar_id
    result = await session.execute(text(_COST_SELECT.format(where=where)), params)
    return result.rowcount


async def list_costs(session: AsyncSession) -> dict[UUID, CandybarCost]:
    """Every aggregated candybar's cost row, keyed by candybar id."""
    result = await session.execute(select(CandybarCost))
    return {row.candybar_id: row for row in result.scalars().all()}


async def get_cost(session: AsyncSession, candybar_id: UUID) -> CandybarCost | None:
    return await session.get(CandybarCost, candybar_id)


# ---------------------------------------------------------------------------
# Steward contract: profiles (section 2) and steward tasks (section 3).


class DuplicateActiveTaskError(Exception):
    """The candybar already has a queued or running task of this action.

    Raised from the insert when the partial unique index
    `steward_tasks_active` fires (a race the API's pre-check lost).
    """

    def __init__(self, candybar_id: UUID, action: str) -> None:
        super().__init__(f"{action} already active for {candybar_id}")
        self.candybar_id = candybar_id
        self.action = action


# The profile columns a writer may set (PUT /candybars/{id}/profile merges per
# top-level key); `candybar_id` and `updated_at` are registry-owned.
PROFILE_FIELDS = (
    "overview",
    "template_version",
    "project",
    "enriched_at",
    "enrich_task_id",
    "evaluation",
)

# The task columns a writer may change after the insert (PATCH /steward/tasks/{id}).
STEWARD_TASK_FIELDS = (
    "status",
    "session_id",
    "outcome",
    "summary",
    "report_key",
    "invocation_id",
    "error",
    "started_at",
    "finished_at",
    "cost_usd",
    "tokens",
)

# Upper bound for one page of steward tasks (the API enforces it too).
STEWARD_TASK_LIST_MAX = 500


async def get_profile(session: AsyncSession, candybar_id: UUID) -> CandybarProfile | None:
    """A candybar's profile row, or None when it has none yet."""
    return await session.get(CandybarProfile, candybar_id, populate_existing=True)


async def list_profiles(session: AsyncSession) -> list[CandybarProfile]:
    """Every stored profile, ordered by candybar id."""
    result = await session.scalars(select(CandybarProfile).order_by(CandybarProfile.candybar_id))
    return list(result.all())


async def upsert_profile(
    session: AsyncSession, candybar_id: UUID, changes: dict[str, object]
) -> CandybarProfile:
    """Merge `changes` into the candybar's profile, creating it lazily. Caller commits.

    Per top-level key: a key not in `changes` keeps its stored value. One
    atomic `INSERT .. ON CONFLICT DO UPDATE`, so two writers never lose each
    other's keys. Raises ValueError for an unknown key and UnknownCandybarError
    when the candybar is not registered.
    """
    unknown = set(changes) - set(PROFILE_FIELDS)
    if unknown:
        raise ValueError(f"not a profile field: {sorted(unknown)}")
    now = datetime.now(UTC)
    stmt = pg_insert(CandybarProfile).values(candybar_id=candybar_id, updated_at=now, **changes)
    stmt = stmt.on_conflict_do_update(
        index_elements=[CandybarProfile.candybar_id],
        set_={**{key: stmt.excluded[key] for key in changes}, "updated_at": now},
    )
    try:
        await session.execute(stmt)
    except IntegrityError as exc:
        if "candybar_profiles_candybar_id_fkey" in str(exc):
            raise UnknownCandybarError(str(candybar_id)) from exc
        raise
    row = await session.get(CandybarProfile, candybar_id, populate_existing=True)
    assert row is not None
    return row


async def insert_steward_task(
    session: AsyncSession,
    *,
    task_id: UUID,
    candybar_id: UUID,
    action: str,
    model: str,
    parent_task_id: UUID | None = None,
    created_at: datetime | None = None,
) -> StewardTask:
    """Insert one `queued` task. Caller commits.

    Raises DuplicateActiveTaskError when the (candybar, action) already has a
    queued or running task, and UnknownCandybarError for an unknown candybar.
    """
    if await lock_definition(session, candybar_id) is None:
        raise UnknownCandybarError(str(candybar_id))
    row = StewardTask(
        id=task_id,
        candybar_id=candybar_id,
        action=action,
        status="queued",
        model=model,
        parent_task_id=parent_task_id,
        created_at=created_at or datetime.now(UTC),
    )
    session.add(row)
    try:
        await session.flush()
    except IntegrityError as exc:
        if "steward_tasks_active" in str(exc):
            raise DuplicateActiveTaskError(candybar_id, action) from exc
        if "steward_tasks_candybar_id_fkey" in str(exc):
            raise UnknownCandybarError(str(candybar_id)) from exc
        raise
    return row


async def get_steward_task(
    session: AsyncSession, task_id: UUID, *, lock: bool = False
) -> StewardTask | None:
    """One task row (locked FOR UPDATE until commit when `lock`), or None."""
    return await session.get(
        StewardTask, task_id, with_for_update=lock or None, populate_existing=True
    )


async def active_steward_task(
    session: AsyncSession, candybar_id: UUID, action: str
) -> StewardTask | None:
    """The candybar's queued-or-running task of `action`, or None (index steward_tasks_active)."""
    result = await session.scalars(
        select(StewardTask).where(
            StewardTask.candybar_id == candybar_id,
            StewardTask.action == action,
            StewardTask.status.in_(STEWARD_ACTIVE_STATUSES),
        )
    )
    return result.first()


async def list_steward_tasks(
    session: AsyncSession,
    *,
    candybar_id: UUID | None = None,
    active: bool = False,
    limit: int = 100,
) -> list[StewardTask]:
    """Tasks newest first: one candybar's or every candybar's, optionally only active ones."""
    if not 1 <= limit <= STEWARD_TASK_LIST_MAX:
        raise ValueError(f"limit must be within 1..{STEWARD_TASK_LIST_MAX}, got {limit}")
    query = select(StewardTask)
    if candybar_id is not None:
        query = query.where(StewardTask.candybar_id == candybar_id)
    if active:
        query = query.where(StewardTask.status.in_(STEWARD_ACTIVE_STATUSES))
    result = await session.scalars(
        query.order_by(StewardTask.created_at.desc(), StewardTask.id.desc()).limit(limit)
    )
    return list(result.all())


async def update_steward_task(
    session: AsyncSession, row: StewardTask, changes: dict[str, object]
) -> StewardTask:
    """Apply `changes` to a (locked) task row and flush. Caller commits.

    Free text is scrubbed of NUL/lone surrogates, so an agent's answer can
    never make the write fail.
    """
    unknown = set(changes) - set(STEWARD_TASK_FIELDS)
    if unknown:
        raise ValueError(f"not updatable: {sorted(unknown)}")
    for field_name, value in changes.items():
        if field_name in ("summary", "error", "outcome", "session_id", "report_key"):
            value = scrub_optional(value)  # type: ignore[arg-type]
        setattr(row, field_name, value)
    await session.flush()
    return row
