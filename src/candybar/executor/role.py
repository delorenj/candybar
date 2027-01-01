"""Single durable workqueue consumer of invoke commands for the executor role (AD-5, AD-7).

Each consumed command runs as its own asyncio task — a slow job must not
head-of-line block others. On stop, in-flight children are SIGTERMed (the
worker records them `failed`), then the role waits for the tasks to record
and ack before draining.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from typing import Any

from nats.errors import (
    BadSubscriptionError,
    ConnectionClosedError,
    ConnectionDrainingError,
)
from nats.errors import TimeoutError as NatsTimeoutError
from nats.js.api import AckPolicy, ConsumerConfig, DeliverPolicy
from nats.js.errors import NotFoundError

from ..attribution import resolve_origin
from ..bus import NatsEventSink, connect_nats, nats_url
from ..dispatcher.schedule import SkipSet, group_skips, widen_skip_window
from ..registry.finite import (
    known_deleted,
    lock_definition,
    pending_context,
    pending_is_finite,
    release_invoke,
    settle_occurrence,
)
from ..registry.models import Invocation
from ..registry.schema_guard import SchemaGate, guard_enabled, own_head
from ..registry.store import (
    DuplicateInvocationError,
    InvocationClaim,
    TerminalInvocation,
    candybar_enabled,
    candybar_tags,
    claim_invocation,
    create_registry_engine,
    fence_invocation_spawn,
    get_fire_context,
    get_run_target,
    invocation_by_key,
    list_skips,
    record_terminal_invocation,
    refresh_costs,
    session_scope,
)
from .gpu import GPU_SAMPLER
from .metrics_server import start_metrics_server
from .runner import ProcessRegistry
from .schema_guard import sleep_or_stop
from .systemd_runner import SystemdHost
from .systemd_runner import unit_busy as systemd_unit_busy
from .worker import RETRY_ON_ABANDON_TAG, Executor

log = logging.getLogger(__name__)


async def record_and_refresh_cost(engine: Any, rec: TerminalInvocation) -> bool:
    """Write the terminal row, then refresh that candybar's cost totals.

    False when the key already holds a terminal result (a same-key race). The
    cost aggregate is event-driven: this candybar's totals are recomputed when
    one of its invocations reaches a terminal state (no poll, no timer). It is
    best-effort and in its own transaction, so a failure there never un-records
    the run; `candybar cost --refresh` repairs it.
    """
    try:
        async with session_scope(engine) as session:
            await record_terminal_invocation(session, rec)
    except DuplicateInvocationError:
        return False
    try:
        async with session_scope(engine) as session:
            await refresh_costs(session, rec.candybar_id)
    except Exception:
        log.warning("cost refresh failed for candybar %s", rec.candybar_id, exc_info=True)
    return True
COMMAND_STREAM = "BLOODBANK_COMMANDS"
INVOKE_FILTER = "bloodbank.cmd.cron.candybar.invoke"
DURABLE = "candybar-executor-invoke"
# Executions may run long; the worker sends in_progress heartbeats every
# WAIT_SLICE_SECONDS while a child runs, so this ceiling is a crash horizon.
ACK_WAIT_SECONDS = 3600


async def run_executor(stop: asyncio.Event) -> None:
    """Connect, attach the workqueue durable, and execute commands until stop."""
    # The scrape endpoint comes up first and stays up through a bus outage or a
    # closed schema guard: those are exactly the moments worth observing.
    metrics_server = await start_metrics_server()
    try:
        await _run_executor(stop)
    finally:
        if metrics_server is not None:
            await metrics_server.close()


async def _run_executor(stop: asyncio.Event) -> None:
    # Fail closed on an unknowable own-head before touching the bus (AD-17).
    expected_head = own_head() if guard_enabled() else None
    # Claims older than this belong to a previous executor (one runs at a time).
    executor_started_at = datetime.now(UTC)
    nc = await connect_nats(nats_url(), name="candybar-executor", stop=stop, log=log)
    if nc is None:
        return
    engine = create_registry_engine()
    gate = SchemaGate(engine, expected_head) if expected_head is not None else None
    tasks: set[asyncio.Task[None]] = set()
    registry = ProcessRegistry()
    sub = None
    try:
        js = nc.jetstream()
        config = ConsumerConfig(
            durable_name=DURABLE,
            filter_subject=INVOKE_FILTER,
            # WorkQueue retention streams reject DeliverPolicy.NEW; ALL is safe
            # here because acked commands leave the stream — a rejoining
            # durable only ever sees unacked work.
            deliver_policy=DeliverPolicy.ALL,
            ack_policy=AckPolicy.EXPLICIT,
            ack_wait=ACK_WAIT_SECONDS,
        )
        sub = await js.pull_subscribe(
            INVOKE_FILTER, durable=DURABLE, stream=COMMAND_STREAM, config=config
        )
        sink = NatsEventSink(nc)

        async def by_key(key: str) -> Invocation | None:
            async with session_scope(engine) as session:
                return await invocation_by_key(session, key)

        async def entrypoint(candybar_id) -> str | dict | None:
            async with session_scope(engine) as session:
                return await get_run_target(session, candybar_id)

        async def record(rec: TerminalInvocation) -> bool:
            return await record_and_refresh_cost(engine, rec)

        async def claim(row: InvocationClaim) -> bool:
            try:
                async with session_scope(engine) as session:
                    await claim_invocation(session, row, blocking_since=executor_started_at)
                return True
            except DuplicateInvocationError:
                return False

        async def fence_spawn(key: str) -> bool | str:
            async with session_scope(engine) as session:
                return await fence_invocation_spawn(session, key)

        async def origin(candybar_id) -> str | None:
            async with session_scope(engine) as session:
                tags = await candybar_tags(session, candybar_id)
            return await resolve_origin(tags or [])

        async def enabled(candybar_id) -> bool | None:
            async with session_scope(engine) as session:
                return await candybar_enabled(session, candybar_id)

        async def retry_abandoned(candybar_id) -> bool:
            async with session_scope(engine) as session:
                tags = await candybar_tags(session, candybar_id)
            return tags is not None and RETRY_ON_ABANDON_TAG in tags

        async def fire_context(candybar_id) -> tuple[str, str] | None:
            """AD-20 backlog check: the candybar's (schedule, timezone)."""
            async with session_scope(engine) as session:
                return await get_fire_context(session, candybar_id)

        async def reserved_context(key):
            async with session_scope(engine) as session:
                return await pending_context(session, key)

        async def skip_set(candybar_id, tz, start, end) -> SkipSet:
            """AD-20 backlog check: the candybar's operator skips over a window.

            The read is widened a day each way (a rest-of-day row's date is
            candybar-local, AD-16); the SkipSet decides precisely.
            """
            async with session_scope(engine) as session:
                rows = await list_skips(session, *widen_skip_window(start, end))
            mine = [row for row in rows if row.candybar_id == candybar_id]
            return group_skips(mine, zones={candybar_id: tz}).get(candybar_id, SkipSet(tz=tz))

        async def unit_busy(unit: str) -> bool | None:
            """AD-20 overlap probe for systemd runners (None: cannot tell)."""
            return await systemd_unit_busy(SystemdHost.from_env(), unit)

        async def deleted(candybar_id):
            async with session_scope(engine) as session:
                return await known_deleted(session, candybar_id)

        async def settle_skip(candybar_id, fire, reason, key):
            async with session_scope(engine) as session:
                row = await lock_definition(session, candybar_id)
                finite = await pending_is_finite(session, key)
                if row is not None and row.enabled and fire is not None and reason != "disabled" and (
                    finite is True or (finite is None and row.dates is not None)
                ):
                    await settle_occurrence(session, candybar_id, fire, reason)
                await release_invoke(session, candybar_id, key, locked=True)

        executor = Executor(
            deleted=deleted, settle_skip=settle_skip,
            by_key=by_key,
            entrypoint=entrypoint,
            record=record,
            publish=sink.publish,
            registry=registry,
            claim=claim,
            fence_spawn=fence_spawn,
            origin=origin,
            retry_abandoned=retry_abandoned,
            enabled=enabled,
            unit_busy=unit_busy,
            fire_context=fire_context,
            reserved_context=reserved_context,
            skip_set=skip_set,
        )
        while not stop.is_set():
            if gate is not None and not await gate.open():
                # Registry and checkout disagree on the schema (AD-17): consume
                # nothing, leave the commands on the stream, look again soon.
                await sleep_or_stop(stop, 1)
                continue
            try:
                messages = await sub.fetch(1, timeout=1)
            except (NatsTimeoutError, TimeoutError):
                continue
            for message in messages:
                task = asyncio.create_task(executor.handle_message(message))
                tasks.add(task)
                task.add_done_callback(tasks.discard)
    except NotFoundError:
        log.exception("command stream %s not found", COMMAND_STREAM)
        raise
    finally:
        if tasks:
            log.info("stopping: terminating %d in-flight invocation(s)", len(tasks))
            await registry.terminate_all()
            # Children exit on SIGTERM; tasks then record failed + ack/term.
            await asyncio.gather(*tasks, return_exceptions=True)
        # Reap the shared pmon sampler (normally already stopped with the last
        # invocation) so no reader task outlives the loop.
        await GPU_SAMPLER.aclose()
        await engine.dispose()
        # Detach the durable pull consumer BEFORE draining: nats-py otherwise
        # waits the full drain timeout (~30s) for the pull subscription, and
        # `docker stop`'s 10s default grace would SIGKILL us mid-drain.
        # Best-effort: on a dead or draining connection unsubscribe raises
        # (ConnectionClosedError et al.) and must not mask the drain.
        if sub is not None:
            try:
                await sub.unsubscribe()
            except (ConnectionClosedError, ConnectionDrainingError, BadSubscriptionError) as exc:
                log.warning("unsubscribe during stop failed (%s); draining anyway", exc)
        await nc.drain()
        log.info("executor role drained")
