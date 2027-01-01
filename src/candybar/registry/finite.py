"""Serialized finite lifecycle and bounded deletion outbox (CAND-51).

Every operation locks retained identity first, then the active definition.
The identity lock survives physical deletion, so repeat DELETEs and late
claims serialize with the same key. No clock or background loop lives here.
Callers commit before calling ``publish_deletions``.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..events.builders import build_candybar_deleted
from ..events.parse import parse_envelope
from ..schedules import ScheduleStrategy, require_future
from .models import (
    Candybar,
    CandybarDeletionOutbox,
    CandybarOccurrence,
    CandybarRecord,
    Invocation,
    PendingInvocation,
    StewardTask,
)


class ActiveWorkError(ValueError):
    pass


class FiniteClaimRefused(ValueError):
    pass


async def lock_definition(session: AsyncSession, candybar_id: UUID) -> Candybar | None:
    await session.get(CandybarRecord, candybar_id, with_for_update=True, populate_existing=True)
    return await session.get(Candybar, candybar_id, with_for_update=True, populate_existing=True)


async def known_deleted(session: AsyncSession, candybar_id: UUID) -> bool:
    row = await session.get(CandybarRecord, candybar_id)
    return row is not None and row.deleted_at is not None


async def occurrences(session: AsyncSession, candybar_id: UUID) -> list[CandybarOccurrence]:
    return list(await session.scalars(
        select(CandybarOccurrence).where(CandybarOccurrence.candybar_id == candybar_id)
        .order_by(CandybarOccurrence.fire_time)
    ))


async def replace_dates(
    session: AsyncSession, row: Candybar, wanted: ScheduleStrategy, *,
    now: datetime, newly_supplied: bool, validate_only: bool = False,
) -> ScheduleStrategy:
    """Validate and replace only mutable dates. Caller already holds identity lock.

    Historical dates in the submitted set may be retained verbatim by UTC
    identity. They are not new past dates. Removing a claimed/settled member
    retains it in the finite definition; variant switching retains its ledger.
    """
    if getattr(row, "dates", None) is None and not wanted.finite and not getattr(row, "finite_history", False):
        return wanted
    previous = await occurrences(session, row.id)
    immutable = {o.fire_time: o for o in previous if o.claimed_at or o.settled_at}
    if wanted.timezone != row.timezone and any(o.claimed_at for o in previous):
        raise ValueError("timezone cannot change after an occurrence has been claimed")
    instants = wanted.instants
    if newly_supplied:
        require_future(tuple(f for f in instants if f not in immutable), now)
    current = {o.fire_time: o for o in previous}
    zone = ZoneInfo(wanted.timezone)
    retained = set(instants) | (set(immutable) if wanted.finite else set())
    # Validate everything before mutating any occurrence.
    if validate_only:
        if wanted.finite:
            return ScheduleStrategy(dates=tuple(
                fire.astimezone(zone).replace(tzinfo=None).isoformat(timespec="minutes")
                for fire in sorted(retained)
            ), timezone=wanted.timezone)
        return wanted
    if wanted.finite:
        row.finite_history = True
    for occurrence in previous:
        occurrence.listed = occurrence.fire_time in retained
    for fire in instants:
        if fire not in current:
            session.add(CandybarOccurrence(
                candybar_id=row.id, fire_time=fire,
                local_date=fire.astimezone(zone).replace(tzinfo=None).isoformat(timespec="minutes"),
                listed=True,
            ))
    if not wanted.finite:
        return wanted
    dates = tuple(
        fire.astimezone(zone).replace(tzinfo=None).isoformat(timespec="minutes")
        for fire in sorted(retained)
    )
    return ScheduleStrategy(dates=dates, timezone=wanted.timezone)


async def claim_occurrence(
    session: AsyncSession, row: Candybar, fire: datetime, invocation_id: UUID, now: datetime,
) -> None:
    occurrence = await session.get(CandybarOccurrence, (row.id, fire))
    if (
        occurrence is None or not occurrence.listed or occurrence.settled_at
        or occurrence.claimed_at or not row.enabled
        or fire < now.replace(second=0, microsecond=0)
    ):
        raise FiniteClaimRefused("finite occurrence is no longer claimable")
    occurrence.claimed_at = now
    occurrence.invocation_id = invocation_id


async def settle_occurrence(
    session: AsyncSession, candybar_id: UUID, fire: datetime, disposition: str, *,
    invocation_id: UUID | None = None, now: datetime | None = None,
) -> bool:
    await lock_definition(session, candybar_id)
    occurrence = await session.get(CandybarOccurrence, (candybar_id, fire))
    if occurrence is None or occurrence.settled_at is not None:
        return False
    if occurrence.claimed_at and occurrence.invocation_id != invocation_id:
        return False  # a skip can never consume another running invocation
    occurrence.disposition = disposition
    occurrence.settled_at = now or datetime.now(UTC)
    return True


async def active_work(session: AsyncSession, candybar_id: UUID) -> bool:
    invocation = await session.scalar(select(Invocation.id).where(
        Invocation.candybar_id == candybar_id, Invocation.result.is_(None),
    ).limit(1))
    task = await session.scalar(select(StewardTask.id).where(
        StewardTask.candybar_id == candybar_id, StewardTask.status.in_(("queued", "running")),
    ).limit(1))
    pending = await session.scalar(select(PendingInvocation.idempotency_key).where(
        PendingInvocation.candybar_id == candybar_id, PendingInvocation.resolved_at.is_(None),
    ).limit(1))
    return invocation is not None or task is not None or pending is not None


async def reserve_invoke(
    session: AsyncSession, command: Any, *, finite: bool | None = None,
    schedule: str | None = None, timezone: str | None = None,
) -> bool:
    """Persist the command and its schedule provenance under the identity lock.

    The caller commits before publication. An existing reservation keeps its
    original provenance and envelope on retry, even after a definition edit.
    """
    row = await lock_definition(session, command.data.candybar_id)
    if row is None:
        return False
    existing = await session.scalar(select(Invocation.id).where(
        Invocation.idempotency_key == command.idempotency_key,
    ))
    if existing is not None:
        return True
    tick = command.data.tick_id
    fire = datetime.fromtimestamp(int(tick.removeprefix("tick:")) * 60, UTC) if tick else None
    is_finite = fire is not None and (row.dates is not None if finite is None else finite)
    # Explicit dispatcher snapshots survive an edit between inventory and reserve.
    # Legacy/direct callers snapshot the locked current cron when available.
    cron = (schedule if timezone is not None else row.schedule) if fire is not None and not is_finite else None
    zone = (timezone if timezone is not None else row.timezone) if cron is not None else None
    await session.execute(pg_insert(PendingInvocation).values(
        idempotency_key=command.idempotency_key, candybar_id=command.data.candybar_id, fire_time=fire,
        finite=is_finite, schedule=cron, timezone=zone,
        envelope=command.model_dump(mode="json"),
    ).on_conflict_do_nothing())
    return True


async def pending_context(session: AsyncSession, key: str) -> tuple[bool, str | None, str | None] | None:
    pending = await session.get(PendingInvocation, key)
    if pending is None:
        return None
    return pending.finite, pending.schedule, pending.timezone


async def pending_is_finite(session: AsyncSession, key: str) -> bool | None:
    context = await pending_context(session, key)
    return context[0] if context is not None else None


async def release_invoke(session: AsyncSession, candybar_id: UUID, key: str, *, locked: bool = False) -> None:
    if not locked:
        await lock_definition(session, candybar_id)
    pending = await session.get(PendingInvocation, key)
    if pending is not None and pending.resolved_at is None:
        pending.resolved_at = datetime.now(UTC)


async def delete_definition(
    session: AsyncSession, candybar_id: UUID, *, reason: str = "manual",
    now: datetime | None = None,
) -> bool:
    """One atomic delete for manual and exhaustion paths. False = never known.

    A known already-deleted identity is successful, without another outbox row.
    No publish occurs until after this transaction commits.
    """
    row = await lock_definition(session, candybar_id)
    if row is None:
        return await known_deleted(session, candybar_id)
    if await active_work(session, candybar_id):
        raise ActiveWorkError("an invocation or steward task is queued/running")
    if reason == "schedule_exhausted":
        ledger = [o for o in await occurrences(session, candybar_id) if o.listed]
        if row.dates is None or not row.enabled or not ledger or any(
            o.settled_at is None for o in ledger
        ):
            return False
    record = await session.get(CandybarRecord, candybar_id)
    deleted_at = now or datetime.now(UTC)
    last = await session.scalar(select(Invocation.id).where(
        Invocation.candybar_id == candybar_id,
    ).order_by(Invocation.started_at.desc(), Invocation.id.desc()).limit(1))
    fact = build_candybar_deleted(
        candybar_id=row.id, name=row.name, deleted_at=deleted_at,
        reason=reason, last_invocation_id=last,
    )
    record.name = row.name
    record.deleted_at = deleted_at
    session.add(CandybarDeletionOutbox(
        event_id=fact.id, candybar_id=row.id, envelope=fact.model_dump(mode="json"),
    ))
    await session.delete(row)
    await session.flush()
    return True


async def recover_finite(session: AsyncSession, now: datetime) -> None:
    """Ordinary tick recovery: settle missed, unclaimed dates, then exhaustion.

    Disabled definitions are deliberately not touched. This preserves the
    pause hold across a restart; resume makes the next tick eligible.
    """
    ids = list(await session.scalars(select(Candybar.id).where(
        Candybar.dates.is_not(None), Candybar.enabled.is_(True),
    ).order_by(Candybar.id)))
    for candybar_id in ids:
        row = await lock_definition(session, candybar_id)
        if row is None or not row.enabled or row.dates is None:
            continue
        await settle_elapsed(session, row, now=now)
        await session.flush()
        try:
            await delete_definition(session, candybar_id, reason="schedule_exhausted", now=now)
        except ActiveWorkError:
            pass  # a final in-flight run/task keeps the definition alive


async def settle_elapsed(
    session: AsyncSession, row: Candybar, *, now: datetime, before: datetime | None = None,
) -> None:
    """Settle missed unclaimed dates under the caller's identity lock.

    Tick recovery leaves the current minute dispatchable. Resume passes the
    actual instant: a date whose tick elapsed while paused cannot run late.
    A paused definition is untouched, including by an expired queued command.
    """
    if not row.enabled or row.dates is None:
        return
    bound = before if before is not None else now.replace(second=0, microsecond=0)
    for occurrence in await occurrences(session, row.id):
        if (
            occurrence.listed and occurrence.fire_time < bound
            and not occurrence.claimed_at and not occurrence.settled_at
        ):
            occurrence.disposition = "missed"
            occurrence.settled_at = now


async def publish_deletions(engine: Any, publish: Any, *, limit: int = 100) -> int:
    """One bounded drain on an existing daemon/tick path; stable UUID on retry.

    A broker PubAck followed by DB failure may republish the same envelope.
    That is deliberately at least once, not a claim of exactly-once delivery.
    """
    from .store import session_scope

    count = 0
    async with (engine() if callable(engine) else session_scope(engine)) as session:
        pending = list(await session.scalars(select(CandybarDeletionOutbox).where(
            CandybarDeletionOutbox.published_at.is_(None),
        ).order_by(CandybarDeletionOutbox.event_id).limit(limit).with_for_update(skip_locked=True)))
        for entry in pending:
            await publish(parse_envelope(entry.envelope))
            entry.published_at = datetime.now(UTC)
            count += 1
    return count


async def _publish_reserved(factory, publish, key: str) -> None:
    # Keep the identity lock while publishing and marking. A lost PubAck or
    # commit leaves the durable envelope eligible for a stable-ID retry.
    async with factory() as session:
        initial = await session.get(PendingInvocation, key)
        if initial is None:
            return
        await lock_definition(session, initial.candybar_id)
        pending = await session.get(PendingInvocation, key, populate_existing=True)
        if pending is None or pending.resolved_at is not None or pending.published_at is not None or pending.envelope is None:
            return
        await publish(parse_envelope(pending.envelope))
        pending.published_at = datetime.now(UTC)


async def publish_invoke(
    factory, publish, command, *, finite: bool | None = None,
    schedule: str | None = None, timezone: str | None = None,
) -> bool:
    """Commit reservation before sending; ambiguous failures retain the guard."""
    async with factory() as session:
        if not await reserve_invoke(session, command, finite=finite, schedule=schedule, timezone=timezone):
            return False
    await _publish_reserved(factory, publish, command.idempotency_key)
    return True


async def publish_pending_invokes(factory, publish, *, limit: int = 100) -> int:
    """Retry uncertain publications on the existing dispatcher tick path."""
    async with factory() as session:
        keys = list(await session.scalars(select(PendingInvocation.idempotency_key).where(
            PendingInvocation.published_at.is_(None), PendingInvocation.resolved_at.is_(None),
            PendingInvocation.envelope.is_not(None),
        ).order_by(PendingInvocation.idempotency_key).limit(limit)))
    for key in keys:
        await _publish_reserved(factory, publish, key)
    return len(keys)
