"""Consume invoke commands: dedupe, claim, spawn, record, emit, ack (AD-5, AD-7, AD-10).

Effectively-once execution rests on the registry, not the bus. Just before
the child spawns, the executor commits a claim: the `invocations` row for the
command's unique `idempotency_key`, with `result` NULL. When the child exits,
the terminal outcome finalizes that row, then the terminal event publishes,
then the command is acked. A redelivered command whose key is recorded never
re-executes: it republishes the deterministic terminal event rebuilt from the
row and acks.

A redelivered command whose key is claimed but unfinished means the executor
lost the run. A claim that never reached its process (`launch_state` pending)
is resumed once, and its `started_at` becomes the resume time. Any other
claim's outcome is unknown: the row stays unresolved, the command is asked
for again later, and the job is never run a second time.

A scheduled or misfire command for a candybar that has since been DISABLED
(Story 7.5, AD-21: a migration rollback, perhaps while this executor was
down and the commands queued) is not run: it is recorded as a
`bloodbank.cron.candybar.skipped` fact with `reason=disabled` and acked, so
a rolled-back job cannot fire on both schedulers. Manual runs still run.

Overlap and executor backlog (Story 7.11, AD-20): an invoke for a candybar
with a LIVE invocation (in-process for any runner, plus a unit-state probe
for `systemd` runners, so a hand-started or pre-restart run counts) is
recorded `skipped` with `reason=overlap` and acked — never joined, never a
second instance. A `scheduled` command from an earlier minute runs only
when it is the latest non-skipped fire at `now`; an older one is recorded
`skipped(reason=executor_backlog_coalesced)` and acked. A survivor whose
fire is more than BACKLOG_MAX_AGE old runs with `trigger=misfire` instead
of `scheduled`. Thus a burst of commands queued while the executor was
down runs exactly once, and a just-delayed previous-minute command cannot
steal the overlap slot from the current minute's fire.

Command staleness (AD-9 in bloodbank, DW-57): an invoke command whose
envelope `time` is older than COMMAND_MAX_AGE (24 h, the window the
BLOODBANK_COMMANDS stream used to enforce by itself) is never run, whatever
its trigger: it is recorded `skipped(reason=expired)` and acked, so a stream
that keeps commands for a week can never start a week-old job. The check is
for commands nobody has claimed yet.

Terminal/invoked event ids are UUIDv5 of `<phase>:<invocation_id>`, so
JetStream `Nats-Msg-Id` dedupe makes every republication safe. Every
child-supplied string is scrubbed of NUL and lone surrogates before it is
stored or published (`candybar.text.scrub_text`).
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from dataclasses import replace as dataclass_replace
from datetime import UTC, datetime, timedelta, tzinfo
from uuid import UUID, uuid5

from pydantic import ValidationError

from ..dispatcher.schedule import SkipSet, previous_fire
from ..events import (
    STDERR_TAIL_MAX,
    build_candybar_completed,
    build_candybar_failed,
    build_candybar_invoked,
    build_candybar_skipped,
    parse_envelope,
)
from ..events.envelope import (
    CandybarFailedEvent,
    CandybarInvokeCommand,
    Envelope,
    InvocationMetrics,
    SelfReportedMetrics,
)
from ..registry.finite import FiniteClaimRefused
from ..registry.models import Invocation
from ..registry.store import InvocationClaim, TerminalInvocation
from ..schedules import ScheduleStrategy
from ..text import scrub_optional, scrub_text
from ..timezones import TimezoneError, resolve_timezone
from .metrics import EXECUTOR_METRICS, ExecutorMetrics
from .runner import ProcessRegistry, RunOutcome
from .targets import run_on_failure, run_target

log = logging.getLogger(__name__)

# Stable lifecycle-event ids survive redelivery and executor restarts.
EXEC_NAMESPACE = UUID("f0a3b7e1-2c4d-4e5f-8a9b-0c1d2e3f4a5b")


# Opt-in for re-running a run the executor lost (hard kill / OOM): a candybar tag.
RETRY_ON_ABANDON_TAG = "retry-on-abandon"
# Bounds that re-run, so a job that OOM-kills the executor cannot loop forever.
ABANDON_RETRY_MAX_DELIVERIES = 3
# The `skipped` reason for a queued scheduled/misfire command whose candybar
# was disabled before it ran (Story 7.5).
SKIP_DISABLED = "disabled"
# The `skipped` reasons of Story 7.11 (AD-20): an invoke for a candybar with
# a live invocation, and a stale scheduled command a newer fire supersedes.
SKIP_OVERLAP = "overlap"
SKIP_BACKLOG = "executor_backlog_coalesced"
# A scheduled command this much older than now is backlog (AD-20: "more than
# 2 minutes"): it runs only as the latest non-skipped fire, else it is skipped.
BACKLOG_MAX_AGE = timedelta(minutes=2)
# The executor's command staleness bound (AD-9, DW-57): an invoke whose envelope
# time is older than this is recorded `skipped(reason=expired)`, never run.
SKIP_EXPIRED = "expired"
COMMAND_MAX_AGE = timedelta(hours=24)
ABANDONED_MESSAGE = (
    "abandoned: the executor lost this run before recording its result "
    "(killed, OOM, or a failed terminal write); not re-executed"
)


def lifecycle_event_id(phase: str, invocation_id: UUID) -> UUID:
    return uuid5(EXEC_NAMESPACE, f"{phase}:{invocation_id}")


def _tick_fire(tick_id: str | None) -> datetime | None:
    """The UTC fire minute a `tick:<epoch_minute>` id names (None when unparseable)."""
    if tick_id is None or not tick_id.startswith("tick:"):
        return None
    try:
        return datetime.fromtimestamp(int(tick_id[5:]) * 60, UTC)
    except (ValueError, OverflowError, OSError):
        return None


@dataclass(frozen=True)
class Resolved:
    """The terminal verdict for one run, mapped from the AD-8 protocol."""

    success: bool
    message: str | None
    metrics: SelfReportedMetrics  # what the child reported; measures live on RunOutcome


def _cap(message: str | None) -> str | None:
    """FailureDetail.message is max_length=500 — never exceed it. Child-supplied
    text may carry NUL or lone surrogates, which Postgres and UTF-8 reject."""
    if message is None:
        return None
    return scrub_text(message[:STDERR_TAIL_MAX])


def resolve_outcome(outcome: RunOutcome, *, stopped: bool = False) -> Resolved:
    """Exit code is primary; a valid result file refines; absence is the bare
    executable fallback (AD-8). See the spec's Design Notes for the precedence."""
    if stopped and outcome.exit_code not in (0, None):
        return Resolved(False, "executor stopped (SIGTERM)", InvocationMetrics())
    if outcome.spawn_error is not None:
        return Resolved(False, _cap(f"spawn failed: {outcome.spawn_error}"), InvocationMetrics())
    if outcome.exit_code is None:  # unreachable without spawn_error; stay safe
        return Resolved(False, "child never started", InvocationMetrics())
    if outcome.exit_code != 0:
        # The runner's own diagnosis (a timeout, a systemd Result) beats a
        # bare exit code; a message the job wrote itself beats both.
        message = outcome.detail
        if outcome.result is not None and outcome.result.message:
            message = outcome.result.message
        return Resolved(False, _cap(message or f"exit code {outcome.exit_code}"), _metrics(outcome))
    if outcome.result_error is not None:
        return Resolved(False, _cap(outcome.result_error), InvocationMetrics())
    if outcome.result is None:
        return Resolved(True, None, InvocationMetrics())  # bare executable: metrics zero
    if outcome.result.status == "success":
        return Resolved(True, None, outcome.result.metrics)
    return Resolved(
        False, _cap(outcome.result.message or "result file reports fail"), outcome.result.metrics
    )


def _metrics(outcome: RunOutcome) -> SelfReportedMetrics:
    return outcome.result.metrics if outcome.result is not None else SelfReportedMetrics()


def terminal_event_for(cmd: CandybarInvokeCommand, rec: TerminalInvocation) -> Envelope:
    """The completed/failed fact with its deterministic, republication-safe id."""
    event_id = lifecycle_event_id(rec.result, rec.invocation_id)
    # The full per-invocation record rides on BOTH terminal facts (AD-9).
    metrics = InvocationMetrics(
        token_spend=rec.token_spend,
        cost_usd=float(rec.cost_usd) if rec.cost_usd is not None else None,
        memory_peak_bytes=rec.memory_peak_bytes,
        cpu_load=rec.cpu_load,
        gpu_load=rec.gpu_load,
    )
    common = {
        "candybar_id": rec.candybar_id,
        "name": cmd.data.name,
        "invocation_id": rec.invocation_id,
        "trigger": rec.trigger,
        "tick_id": rec.tick_id,
        "project": rec.origin_project,
        "correlationid": cmd.correlationid,
        "causationid": cmd.command_id,
        "event_id": event_id,
    }
    if rec.result == "success":
        return build_candybar_completed(
            **common,  # type: ignore[arg-type]
            exit_code=rec.exit_code if rec.exit_code is not None else 0,
            runtime_ms=rec.runtime_ms if rec.runtime_ms is not None else 0,
            metrics=metrics,
        )
    return build_candybar_failed(
        **common,  # type: ignore[arg-type]
        exit_code=rec.exit_code,
        runtime_ms=rec.runtime_ms,
        message=rec.error_message,
        stderr=rec.stderr_tail or "",
        metrics=metrics,
    )


def record_from_row(row: Invocation) -> TerminalInvocation:
    """Rebuild the terminal record from the stored row (redelivery path)."""
    return TerminalInvocation(
        invocation_id=row.id,
        candybar_id=row.candybar_id,
        trigger=row.trigger,
        tick_id=row.tick_id,
        idempotency_key=row.idempotency_key,
        result=row.result or "fail",
        exit_code=row.exit_code,
        runtime_ms=row.runtime_ms,
        error_message=row.error_message,
        stderr_tail=row.stderr_tail,
        token_spend=row.token_spend,
        cost_usd=row.cost_usd,
        started_at=row.started_at,
        finished_at=row.finished_at or row.created_at,
        memory_peak_bytes=row.memory_peak_bytes or 0,
        cpu_load=row.cpu_load or 0.0,
        cpu_seconds=row.cpu_seconds,
        gpu_load=row.gpu_load or 0.0,
        origin_project=row.origin_project if row.project_captured else None,
    )


class Executor:
    """One invoke command in, one execution, one terminal record + fact out."""

    def __init__(
        self,
        *,
        by_key: Callable[[str], Awaitable[Invocation | None]],
        entrypoint: Callable[[UUID], Awaitable[str | dict | None]],
        record: Callable[[TerminalInvocation], Awaitable[bool]],
        publish: Callable[[Envelope], Awaitable[None]],
        run: Callable[..., Awaitable[RunOutcome]] = run_target,
        registry: ProcessRegistry | None = None,
        metrics: ExecutorMetrics | None = None,
        claim: Callable[[InvocationClaim], Awaitable[bool]] | None = None,
        retry_abandoned: Callable[[UUID], Awaitable[bool]] | None = None,
        on_failure: Callable[..., Awaitable[None]] = run_on_failure,
        enabled: Callable[[UUID], Awaitable[bool | None]] | None = None,
        unit_busy: Callable[[str], Awaitable[bool | None]] | None = None,
        fire_context: Callable[[UUID], Awaitable[tuple[str | ScheduleStrategy, str] | None]] | None = None,
        reserved_context: Callable[[str], Awaitable[tuple[bool, str | None, str | None] | None]] | None = None,
        skip_set: Callable[[UUID, tzinfo, datetime, datetime], Awaitable[SkipSet]] | None = None,
        command_max_age: timedelta = COMMAND_MAX_AGE,
        now: Callable[[], datetime] | None = None,
        origin: Callable[[UUID], Awaitable[str | None]] | None = None,
        fence_spawn: Callable[[str], Awaitable[bool | str]] | None = None,
        origin_timeout: float = 2.5,
        deleted: Callable[[UUID], Awaitable[bool]] | None = None,
        settle_skip: Callable[[UUID, datetime | None, str, str], Awaitable[None]] | None = None,
        admission: Callable[[str], AbstractAsyncContextManager[bool]] | None = None,
    ) -> None:
        """`entrypoint` resolves what to run: the bare entrypoint path (a `str`,
        the exec default) or the stored runner dict (Story 7.3), None when the
        candybar is unknown. `claim` commits the pre-spawn running row (True) or
        reports the key already taken (False); without it no claim is written.
        `retry_abandoned` says whether a candybar opted into re-running a lost
        run. `on_failure` fires a runner's hook after a recorded failure.
        `enabled` reads a candybar's flag (Story 7.5); without it nothing is
        skipped as disabled. `unit_busy` is the AD-20 systemd overlap probe
        (True while the unit runs, None when unknownable — the command naks).
        `fire_context` and `skip_set` feed the AD-20 backlog check (schedule +
        timezone, and the candybar's SkipSet over a window); without them a
        stale scheduled command runs as-is (pre-7.11 behaviour).
        `command_max_age` is the staleness bound (AD-9); `now` the clock it
        and the backlog check are judged against."""
        self._deleted = deleted
        self._settle_skip = settle_skip
        self._admission = admission
        self._origin = origin
        self._origin_timeout = origin_timeout
        self._fence_spawn = fence_spawn
        self._command_max_age = command_max_age
        self._now = now or (lambda: datetime.now(UTC))
        self._on_failure = on_failure
        self._enabled = enabled
        self._unit_busy = unit_busy
        self._fire_context = fire_context
        self._reserved_context = reserved_context
        self._skip_set = skip_set
        self._claim = claim
        self._retry_abandoned = retry_abandoned
        self._by_key = by_key
        self._entrypoint = entrypoint
        self._record = record
        self._publish = publish
        self._run = run
        self.registry = registry or ProcessRegistry()
        self.metrics = metrics if metrics is not None else EXECUTOR_METRICS
        self._inflight: set[str] = set()
        # Candybar ids with a live run in THIS process (AD-20 overlap): the
        # check-then-add in `_execute` is await-free, so one event-loop pass
        # can never admit two runs of one candybar.
        self._live: set[UUID] = set()
        # An observed outcome survives transient persistence errors in this process.
        # A replacement executor must retain uncertainty rather than invent an outcome.
        self._observed: dict[str, tuple[TerminalInvocation, dict | None]] = {}

    def _observe(self, rec: TerminalInvocation) -> None:
        """Metrics never fail an invocation: log and carry on."""
        try:
            self.metrics.observe(
                candybar_id=rec.candybar_id,
                result=rec.result,
                invocation_id=rec.invocation_id,
                runtime_ms=rec.runtime_ms or 0,
                memory_peak_bytes=rec.memory_peak_bytes,
                cpu_load=rec.cpu_load,
                gpu_load=rec.gpu_load,
                token_spend=rec.token_spend,
            )
        except Exception:
            log.exception("metric recording failed for invocation %s", rec.invocation_id)

    async def handle_message(self, msg: object) -> None:
        """Terminate poison payloads; nak operational failures; ack terminal states."""
        try:
            envelope = parse_envelope(json.loads(msg.data))  # type: ignore[attr-defined]
            if not isinstance(envelope, CandybarInvokeCommand):
                raise TypeError("not an invoke command")
        except (ValueError, TypeError, AttributeError, ValidationError) as exc:
            log.warning("discarding invalid invoke command: %s", exc)
            await msg.term()  # type: ignore[attr-defined]
            return

        key = envelope.idempotency_key
        if key in self._inflight:
            # Same key already claimed in this process: retry after it records.
            await msg.nak(delay=5)  # type: ignore[attr-defined]
            return
        # Claim synchronously — before the first await. Claiming later (it
        # used to happen just before spawn) let two concurrent deliveries of
        # one key both pass the dedupe read and both execute (Story 2.1).
        self._inflight.add(key)
        try:
            if self._admission is None:
                await self._handle_claimed(envelope, key, msg)
            else:
                try:
                    async with self._admission(key) as owned:
                        if not owned:
                            await msg.nak(delay=5)  # type: ignore[attr-defined]
                            return
                        await self._handle_claimed(envelope, key, msg)
                except Exception:
                    log.exception("invocation admission failed for %s", key)
                    await msg.nak(delay=1)  # type: ignore[attr-defined]
        finally:
            self._inflight.discard(key)

    async def _handle_claimed(self, envelope: CandybarInvokeCommand, key: str, msg: object) -> None:
        """Dedupe, then execute — with `key` claimed in-process."""
        try:
            existing = await self._by_key(key)
        except Exception:
            # Uncaught, a crashed task leaves the command stalled until ack_wait.
            log.exception("dedupe read failed for %s; requesting redelivery", key)
            await msg.nak(delay=1)  # type: ignore[attr-defined]
            return
        if existing is not None and existing.result is not None:
            self._observed.pop(key, None)
            await self._republish_terminal(existing, envelope, msg)
            return
        if self._deleted is not None:
            try:
                if await self._deleted(envelope.data.candybar_id):
                    await msg.ack()  # type: ignore[attr-defined]
                    return
            except Exception:
                log.exception("tombstone read failed for %s; requesting redelivery", key)
                await msg.nak(delay=1)  # type: ignore[attr-defined]
                return
        if key in self._observed:
            rec, hook = self._observed[key]
            await self._finalize(rec, envelope, key, msg, hook=hook)
            return
        if existing is None:
            if self._expired(envelope):
                await self._skip(envelope, key, msg, SKIP_EXPIRED)
                return
            await self._execute(envelope, key, msg, invocation_id=envelope.data.invocation_id)
        elif existing.result is None:
            await self._handle_lost_run(existing, envelope, key, msg)
        else:
            await self._republish_terminal(existing, envelope, msg)

    async def _handle_lost_run(
        self, row: Invocation, envelope: CandybarInvokeCommand, key: str, msg: object
    ) -> None:
        """Resume only a durable pre-spawn claim; started/legacy outcomes stay unknown."""
        if row.launch_state == "pending" and self._fence_spawn is not None:
            # The durable CAS below, not lock/connection liveness, grants the
            # sole right to spawn. A lost CAS response leaves started unknown.
            if not await self._publish_invoked(
                envelope, row.id, row.trigger, row.tick_id, row.origin_project, msg
            ):
                return
            await self._execute(
                envelope, key, msg, invocation_id=row.id, claimed=True,
                captured_project=row.origin_project, claimed_trigger=row.trigger,
                claimed_row=row, pending_published=True,
            )
            return
        log.warning("invocation %s remains unresolved; requesting redelivery", row.id)
        await msg.nak(delay=60)  # type: ignore[attr-defined]

    async def _retry_allowed(self, candybar_id: UUID, msg: object) -> bool:
        if self._retry_abandoned is None:
            return False
        metadata = getattr(msg, "metadata", None)
        deliveries = getattr(metadata, "num_delivered", 1) or 1
        if deliveries > ABANDON_RETRY_MAX_DELIVERIES:
            return False
        return await self._retry_abandoned(candybar_id)

    async def _execute(
        self,
        envelope: CandybarInvokeCommand,
        key: str,
        msg: object,
        *,
        invocation_id: UUID,
        claimed: bool = False,
        captured_project: str | None = None,
        invoked_published: bool = False,
        claimed_trigger: str | None = None,
        claimed_row: Invocation | None = None,
        pending_published: bool = False,
    ) -> None:
        """Look up, claim, spawn, then finalize. `claimed`: the row already exists."""
        try:
            entrypoint = await self._entrypoint(envelope.data.candybar_id)
        except Exception:
            log.exception("entrypoint lookup failed for %s; requesting redelivery", key)
            await msg.nak(delay=1)  # type: ignore[attr-defined]
            return
        if entrypoint is None:
            if self._deleted is not None and await self._deleted(envelope.data.candybar_id):
                await msg.ack()
                return
            if claimed_row is not None:
                if claimed_row.launch_state == "pending" and self._fence_spawn is not None:
                    try:
                        fenced = await self._fence_spawn(key)
                    except Exception:
                        log.exception("deletion fence failed for %s", key)
                        await msg.nak(delay=1)  # type: ignore[attr-defined]
                        return
                    if fenced == "missed":
                        await self._lost_claim_race(envelope, key, msg)
                        return
                    if not fenced:
                        await msg.nak(delay=5)  # type: ignore[attr-defined]
                        return
                rec = record_from_row(claimed_row)
                rec = dataclass_replace(rec, result="fail", exit_code=None, runtime_ms=None,
                                        error_message=f"unknown candybar: {claimed_row.candybar_id}",
                                        finished_at=datetime.now(UTC))
                await self._finalize(rec, envelope, key, msg)
            else:
                await self._fail_unknown_candybar(envelope, msg)
            return
        if not claimed and envelope.data.trigger != "manual" and self._enabled is not None:
            try:
                enabled = await self._enabled(envelope.data.candybar_id)
            except Exception:
                log.exception("enabled read failed for %s; requesting redelivery", key)
                await msg.nak(delay=1)  # type: ignore[attr-defined]
                return
            if enabled is False:
                await self._skip(envelope, key, msg, SKIP_DISABLED)
                return

        # Judge backlog BEFORE occupying the overlap slot. An older command
        # that will be coalesced must not briefly block the current fire while
        # it waits on the schedule/skip reads.
        trigger = claimed_trigger if claimed_trigger is not None else envelope.data.trigger
        if trigger != "manual" and not claimed:
            try:
                decision = await self._backlog_decision(envelope)
            except Exception:
                log.exception("backlog check failed for %s; requesting redelivery", key)
                await msg.nak(delay=1)  # type: ignore[attr-defined]
                return
            if decision == "misfire":
                log.info("%s survived backlog coalescing; running %s as misfire", envelope.data.name, key)
                trigger = "misfire"
            elif decision is not None:
                await self._skip(envelope, key, msg, decision)
                return

        # AD-20 overlap: at most one live run per candybar. The check-then-add
        # is await-free, so two concurrent deliveries of one candybar cannot
        # both pass. The slot covers everything below and is always released.
        candybar_id = envelope.data.candybar_id
        if candybar_id in self._live:
            if claimed:
                await msg.nak(delay=5)  # type: ignore[attr-defined]
            else:
                await self._skip(envelope, key, msg, SKIP_OVERLAP)
            return
        self._live.add(candybar_id)
        try:
            await self._execute_live(
                envelope, key, msg, entrypoint=entrypoint, invocation_id=invocation_id,
                claimed=claimed, trigger=trigger, captured_project=captured_project,
                invoked_published=invoked_published, pending_published=pending_published,
            )
        finally:
            self._live.discard(candybar_id)

    async def _execute_live(
        self,
        envelope: CandybarInvokeCommand,
        key: str,
        msg: object,
        *,
        entrypoint: str | dict,
        invocation_id: UUID,
        claimed: bool,
        trigger: str,
        captured_project: str | None,
        invoked_published: bool,
        pending_published: bool,
    ) -> None:
        """The rest of `_execute`, holding the candybar's AD-20 overlap slot."""
        # A systemd unit may be busy with a run this process did not start (a
        # hand `systemctl start`, or a run still going from before an executor
        # restart — the in-process slot forgets those). Probe before anything
        # is published or claimed; an unanswerable probe naks, never guesses.
        if (
            isinstance(entrypoint, dict)
            and entrypoint.get("kind") == "systemd"
            and self._unit_busy is not None
        ):
            try:
                busy = await self._unit_busy(str(entrypoint.get("unit")))
            except Exception:
                log.exception("overlap probe crashed for %s; requesting redelivery", key)
                await msg.nak(delay=1)  # type: ignore[attr-defined]
                return
            if busy is None:
                log.warning("overlap probe of %s could not reach systemd; requesting redelivery", key)
                await msg.nak(delay=1)  # type: ignore[attr-defined]
                return
            if busy:
                if claimed:
                    await msg.nak(delay=5)  # type: ignore[attr-defined]
                else:
                    await self._skip(envelope, key, msg, SKIP_OVERLAP)
                return

        if self.registry.stopping:
            # Shutdown began before this command started (fetched in the
            # role's last poll, or still in its dedupe read): nothing has run,
            # so leave it on the stream for the next executor instead of
            # spawning a child into a stopping process.
            log.info("executor stopping; returning %s to the stream unexecuted", key)
            await msg.nak()  # type: ignore[attr-defined]
            return

        if not claimed and self._claim is not None:
            # Snapshot identity in the same committed row as the execution claim.
            # Failure to resolve identity does not block the job.
            if self._origin is not None:
                try:
                    captured_project = await asyncio.wait_for(
                        self._origin(envelope.data.candybar_id), timeout=self._origin_timeout
                    )
                except Exception:
                    log.warning("origin lookup failed for %s", key, exc_info=True)
                    captured_project = None
            try:
                won = await self._claim(
                    InvocationClaim(
                        invocation_id=invocation_id,
                        candybar_id=envelope.data.candybar_id,
                        trigger=trigger,
                        tick_id=envelope.data.tick_id,
                        idempotency_key=key,
                        started_at=datetime.now(UTC),
                        project_captured=True,
                        origin_project=captured_project,
                    )
                )
            except FiniteClaimRefused:
                await self._skip(envelope, key, msg, "finite_unavailable")
                return
            except Exception:
                log.exception("claim failed for %s; requesting redelivery", key)
                await msg.nak(delay=1)  # type: ignore[attr-defined]
                return
            if not won:
                await self._lost_claim_race(envelope, key, msg)
                return
        # No durable claim means no durable attribution: compatibility callers
        # without a claim may execute, but must never emit a guessed origin.
        if self._claim is None and not claimed:
            captured_project = None
        if not invoked_published and not pending_published and not await self._publish_invoked(
            envelope, invocation_id, trigger, envelope.data.tick_id, captured_project, msg
        ):
            return

        if self._fence_spawn is not None and not invoked_published:
            try:
                fenced = await self._fence_spawn(key)
            except Exception:
                log.exception("spawn fence failed for %s", key)
                await msg.nak(delay=1)  # type: ignore[attr-defined]
                return
            if fenced == "missed":
                await self._lost_claim_race(envelope, key, msg)
                return
            if not fenced:
                await self._lost_claim_race(envelope, key, msg)
                return

        # A str is the bare-entrypoint exec default; a dict is a runner (7.3).
        target = {"entrypoint": entrypoint} if isinstance(entrypoint, str) else {"runner": entrypoint}
        try:
            outcome = await self._run(
                **target,
                invocation_id=invocation_id,
                candybar_id=envelope.data.candybar_id,
                trigger=trigger,
                tick_id=envelope.data.tick_id,
                registry=self.registry,
                on_wait=msg.in_progress,  # type: ignore[attr-defined]
            )
        except Exception:
            # The durable claim remains uncertain on redelivery. Never infer
            # that an exception proves the target stopped or may run again.
            log.exception("execution crashed for %s; requesting redelivery", key)
            await msg.nak(delay=1)  # type: ignore[attr-defined]
            return

        resolved = resolve_outcome(outcome, stopped=self.registry.stopping)
        rec = TerminalInvocation(
            invocation_id=invocation_id,
            candybar_id=envelope.data.candybar_id,
            trigger=trigger,
            tick_id=envelope.data.tick_id,
            idempotency_key=key,
            result="success" if resolved.success else "fail",
            exit_code=outcome.exit_code,
            runtime_ms=outcome.runtime_ms,
            error_message=resolved.message,
            # A NUL in stderr would fail the terminal write and, before the
            # claim row, re-execute the job on every redelivery.
            stderr_tail=scrub_optional(outcome.stderr_tail or None),
            token_spend=resolved.metrics.token_spend,
            cost_usd=resolved.metrics.cost_usd,
            started_at=outcome.started_at,
            finished_at=outcome.finished_at,
            memory_peak_bytes=outcome.memory_peak_bytes,
            cpu_load=outcome.cpu_load,
            cpu_seconds=outcome.cpu_seconds,
            gpu_load=outcome.gpu_load,
            origin_project=captured_project,
        )
        await self._finalize(
            rec,
            envelope,
            key,
            msg,
            hook=entrypoint if isinstance(entrypoint, dict) else None,
        )

    async def _publish_invoked(
        self, cmd: CandybarInvokeCommand, invocation_id: UUID, trigger: str,
        tick_id: str | None, project: str | None, msg: object,
    ) -> bool:
        try:
            await self._publish(build_candybar_invoked(
                candybar_id=cmd.data.candybar_id, name=cmd.data.name,
                invocation_id=invocation_id, trigger=trigger, tick_id=tick_id,
                project=project, correlationid=cmd.correlationid,
                causationid=cmd.command_id,
                event_id=lifecycle_event_id("invoked", invocation_id),
            ))
            return True
        except Exception:
            log.exception("invoked publish failed for %s; requesting redelivery", cmd.idempotency_key)
            await msg.nak(delay=1)  # type: ignore[attr-defined]
            return False

    async def _lost_claim_race(self, envelope: CandybarInvokeCommand, key: str, msg: object) -> None:
        """Another delivery claimed this key between our dedupe read and claim."""
        try:
            winner = await self._by_key(key)
        except Exception:
            log.exception("claim winner read failed for %s; requesting redelivery", key)
            await msg.nak(delay=1)  # type: ignore[attr-defined]
            return
        if winner is not None and winner.result is not None:
            await self._republish_terminal(winner, envelope, msg)
            return
        # A concurrent or unresolved claim does not prove completion.
        log.info("%s blocked by an unresolved claim; requesting redelivery", key)
        await msg.nak(delay=5)  # type: ignore[attr-defined]

    async def _finalize(
        self,
        rec: TerminalInvocation,
        envelope: CandybarInvokeCommand,
        key: str,
        msg: object,
        *,
        hook: dict | None = None,
    ) -> None:
        """Record the terminal row, observe, publish the terminal fact, ack.

        `hook` is the runner dict whose `on_failure` fires once, right after a
        FRESH failure is recorded (never on a redelivery's republish path, so
        it cannot run twice) and not for a failure the executor's own shutdown
        caused.
        """
        # Cache before the first write. Retry the observed result and original
        # failure-hook context, never the runner, if persistence is unavailable.
        self._observed[key] = (rec, hook)
        try:
            inserted = await self._record(rec)
        except Exception:
            # e.g. the candybar was deleted between lookup and record (KeyError).
            log.exception("terminal record failed for %s; requesting redelivery", key)
            await msg.nak(delay=1)  # type: ignore[attr-defined]
            return
        if not inserted:
            # Lost a same-key race: the winner's row is the truth; republish it.
            try:
                winner = await self._by_key(key)
            except Exception:
                # Uncaught, the task dies with the command unacked until the
                # 1h ack_wait; the redelivery dedupes on the winner's row.
                log.exception("winner read failed for %s; requesting redelivery", key)
                await msg.nak(delay=1)  # type: ignore[attr-defined]
                return
            if winner is not None and winner.result is not None:
                self._observed.pop(key, None)
                await self._republish_terminal(winner, envelope, msg)
            else:  # an unresolved row is not a committed terminal outcome
                await msg.nak(delay=1)  # type: ignore[attr-defined]
            return

        self._observed.pop(key, None)
        # The committed row is the once-per-execution anchor: metrics are
        # observed here and never on the redelivery/republish path (AD-9).
        self._observe(rec)
        if hook is not None and rec.result == "fail" and not self.registry.stopping:
            try:
                await self._on_failure(
                    hook,
                    invocation_id=rec.invocation_id,
                    candybar_id=rec.candybar_id,
                    trigger=rec.trigger,
                    tick_id=rec.tick_id,
                    message=rec.error_message,
                )
            except Exception:
                # Best-effort by definition: the failure is already recorded, and
                # an uncaught error here would strand the command until ack_wait.
                log.exception("on_failure hook crashed for invocation %s", rec.invocation_id)

        try:
            await self._publish(terminal_event_for(envelope, rec))
        except Exception:
            # Row committed: redelivery republishes from it. Never re-execute.
            log.exception("terminal event publish failed for %s; requesting redelivery", key)
            await msg.nak(delay=1)  # type: ignore[attr-defined]
            return
        await msg.ack()  # type: ignore[attr-defined]
        log.info(
            "invocation %s (%s) %s in %dms",
            rec.invocation_id,
            envelope.data.name,
            rec.result,
            rec.runtime_ms or 0,
        )

    async def _republish_terminal(
        self, row: Invocation, cmd: CandybarInvokeCommand, msg: object
    ) -> None:
        """Redelivery with a recorded key: republish the terminal fact, ack."""
        if row.result is None:
            await msg.nak(delay=60)  # type: ignore[attr-defined]
            return
        try:
            await self._publish(terminal_event_for(cmd, record_from_row(row)))
        except Exception:
            log.exception(
                "terminal republish failed for %s; requesting redelivery", row.idempotency_key
            )
            await msg.nak(delay=1)  # type: ignore[attr-defined]
            return
        await msg.ack()  # type: ignore[attr-defined]
        log.info("redelivered %s already recorded as %s; no second execution", row.idempotency_key, row.result)

    def _expired(self, envelope: CandybarInvokeCommand) -> bool:
        """True when the command's envelope time is past the staleness bound (AD-9)."""
        age = self._now() - envelope.time
        if age <= self._command_max_age:
            return False
        log.warning(
            "invoke %s for %s is %ds old, past the %ds staleness bound; recording it expired",
            envelope.idempotency_key,
            envelope.data.name,
            int(age.total_seconds()),
            int(self._command_max_age.total_seconds()),
        )
        return True

    async def _backlog_decision(self, envelope: CandybarInvokeCommand) -> str | None:
        """AD-20 backlog ruling for a `scheduled` command.

        None: run as-is (current-minute fire, or the check is
        unwired/unparseable); an earlier-minute survivor ≤2m old also keeps
        its scheduled trigger. "misfire": an earlier-minute survivor >2m
        old — run it with `trigger=misfire`. Any other string: a `skipped` reason —
        SKIP_BACKLOG when a later non-skipped fire exists at `now`, or the
        operator-skip kind when the command's own fire was skipped after
        dispatch. Read failures raise; the caller naks (a wrong skip loses a
        fire, a wrong run double-fires — retry beats both).

        `previous_fire` walks straight back from `now`, so this is O(stored
        skips), not O(minutes of backlog): no burst of stale commands makes
        the check itself expensive.
        """
        if self._fire_context is None or self._skip_set is None:
            return None
        fire = _tick_fire(envelope.data.tick_id)
        if fire is None:
            return None
        now = self._now()
        # A delayed command must not steal the overlap slot from the current
        # minute's fire. The live drill found this exact case: the 17:40
        # command was fetched at 17:41:00 (only 60s old, below the 2m stale
        # threshold), ran first, and overlap-skipped the 17:41 fire. Check
        # every command from an earlier minute for a later non-skipped fire;
        # keep the 2m threshold only for relabeling a survivor `misfire`.
        if fire >= now.replace(second=0, microsecond=0):
            return None
        reserved = await self._reserved_context(envelope.idempotency_key) if self._reserved_context else None
        if reserved is not None and reserved[0]:
            return "missed"
        if reserved is not None and not reserved[0] and reserved[1] is not None:
            schedule, tz_name = reserved[1], reserved[2] or "UTC"
        else:
            context = await self._fire_context(envelope.data.candybar_id)
            if context is None:
                return None
            schedule, tz_name = context
            if isinstance(schedule, ScheduleStrategy) and schedule.finite:
                if reserved is not None:
                    # Legacy reservation with unknown cron must not be silently
                    # skipped or run under a different variant. Retry for repair.
                    raise ValueError("original cron schedule unavailable for reservation")
                return "missed"
        if isinstance(schedule, ScheduleStrategy):
            if schedule.schedule is None:
                raise ValueError("cron schedule unavailable for backlog check")
            schedule = schedule.schedule
        if envelope.data.trigger == "misfire":
            return None
        try:
            tz = resolve_timezone(tz_name)
        except TimezoneError:
            # A stored zone that stops resolving reads as UTC everywhere else
            # (Story 7.1); the backlog check follows suit rather than wedging.
            log.warning(
                "candybar %s timezone %r unresolvable; backlog check reads it as UTC",
                envelope.data.candybar_id,
                tz_name,
            )
            tz = UTC
        # At the exact minute boundary, include the current minute in the
        # backward search. `previous_fire` is strictly before its bound.
        bound = now.replace(second=0, microsecond=0) + timedelta(minutes=1)
        skips = await self._skip_set(envelope.data.candybar_id, tz, fire, bound)
        latest = previous_fire(schedule, bound, tz=tz, skips=skips)
        if latest == fire:
            return "misfire" if now - fire > BACKLOG_MAX_AGE else None
        if latest is not None and latest > fire:
            return SKIP_BACKLOG
        return skips.reason_for(fire) or SKIP_BACKLOG

    async def _skip(self, cmd: CandybarInvokeCommand, key: str, msg: object, reason: str) -> None:
        """Record a fire the executor suppressed as a `skipped` fact, and ack.

        Fact only, like the dispatcher's skips: nothing ran, so no invocation
        row. The id is deterministic per (reason, key), so a redelivery
        republishes the same broker-dedupable fact.
        """
        event = build_candybar_skipped(
            candybar_id=cmd.data.candybar_id,
            name=cmd.data.name,
            tick_id=cmd.data.tick_id,
            reason=reason,
            correlationid=cmd.correlationid,
            causationid=cmd.command_id,
            event_id=uuid5(EXEC_NAMESPACE, f"skipped:{reason}:{key}"),
        )
        try:
            fire = _tick_fire(cmd.data.tick_id)
            if self._settle_skip is not None:
                await self._settle_skip(cmd.data.candybar_id, fire if cmd.data.trigger != "manual" else None, reason, key)
            await self._publish(event)
        except Exception:
            log.exception("failed to publish skipped (%s) for %s; requesting redelivery", reason, key)
            await msg.nak(delay=1)  # type: ignore[attr-defined]
            return
        await msg.ack()  # type: ignore[attr-defined]
        log.info("%s skipped (%s), not run: %s", cmd.data.name, reason, key)

    async def _fail_unknown_candybar(self, cmd: CandybarInvokeCommand, msg: object) -> None:
        """No registry row: record impossible (FK), emit the failure fact, term."""
        event: CandybarFailedEvent = build_candybar_failed(
            candybar_id=cmd.data.candybar_id,
            name=cmd.data.name,
            invocation_id=cmd.data.invocation_id,
            trigger=cmd.data.trigger,
            tick_id=cmd.data.tick_id,
            exit_code=None,
            runtime_ms=None,
            message=f"unknown candybar: {cmd.data.candybar_id} is not registered",
            correlationid=cmd.correlationid,
            causationid=cmd.command_id,
            event_id=lifecycle_event_id("fail", cmd.data.invocation_id),
        )
        try:
            await self._publish(event)
        except Exception:
            log.exception("failed to publish unknown-candybar failure; requesting redelivery")
            await msg.nak(delay=1)  # type: ignore[attr-defined]
            return
        await msg.term()  # type: ignore[attr-defined]


__all__ = [
    "ABANDONED_MESSAGE",
    "ABANDON_RETRY_MAX_DELIVERIES",
    "EXEC_NAMESPACE",
    "RETRY_ON_ABANDON_TAG",
    "SKIP_DISABLED",
    "Executor",
    "Resolved",
    "lifecycle_event_id",
    "record_from_row",
    "resolve_outcome",
    "terminal_event_for",
]
