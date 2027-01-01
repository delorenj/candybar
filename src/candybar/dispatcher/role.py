"""Single durable JetStream tick consumer for the dispatcher role (AD-5)."""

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

from ..bus import NatsEventSink, connect_nats, nats_url
from ..events.vocabulary import TYPE_CANDYBAR_INVOKE, TYPE_CANDYBAR_SKIPPED
from ..registry.finite import (
    publish_deletions,
    publish_invoke,
    publish_pending_invokes,
    recover_finite,
    settle_occurrence,
)
from ..registry.store import (
    advance_dispatch_cursor,
    create_registry_engine,
    get_dispatch_cursor,
    list_schedules,
    list_skips,
    session_scope,
)
from .worker import Dispatcher

log = logging.getLogger(__name__)
EVENT_STREAM = "BLOODBANK_EVENTS"
TICK_FILTER = "bloodbank.evt.cron.tick.>"
DURABLE = "candybar-dispatcher-ticks"
# Crash horizon for an unacked tick: a dispatcher that dies mid-tick has its
# tick redelivered (to the same durable) after this many seconds.
ACK_WAIT_SECONDS = 120


class RegistryTickCursor:
    """The dispatcher's last-seen tick, durable in the registry (Story 2.2).

    Keyed by the durable consumer name: the cursor belongs to the one tick
    consumer that evaluates schedules (AD-5). Each call is its own short
    transaction; nothing is cached in dispatcher memory.
    """

    def __init__(self, engine: Any, name: str = DURABLE) -> None:
        self._engine = engine
        self.name = name

    async def load(self) -> datetime | None:
        async with session_scope(self._engine) as session:
            return await get_dispatch_cursor(session, self.name)

    async def advance(self, minute: datetime) -> None:
        async with session_scope(self._engine) as session:
            await advance_dispatch_cursor(session, self.name, minute)


async def run_dispatcher(stop: asyncio.Event) -> None:
    """Connect, attach one durable pull consumer, and process ticks until stop."""
    nc = await connect_nats(nats_url(), name="candybar-dispatcher", stop=stop, log=log)
    if nc is None:
        return
    engine = create_registry_engine()
    sub = None
    try:
        js = nc.jetstream()
        config = ConsumerConfig(
            durable_name=DURABLE,
            filter_subject=TICK_FILTER,
            deliver_policy=DeliverPolicy.NEW,
            ack_policy=AckPolicy.EXPLICIT,
            ack_wait=ACK_WAIT_SECONDS,
        )
        # Bind to a named stream: no ambiguity if another stream also covers ticks.
        sub = await js.pull_subscribe(TICK_FILTER, durable=DURABLE, stream=EVENT_STREAM, config=config)
        sink = NatsEventSink(nc)

        async def schedules():
            await publish_pending_invokes(lambda: session_scope(engine), sink.publish)
            async with session_scope(engine) as session:
                await recover_finite(session, datetime.now(UTC))
            await publish_deletions(engine, sink.publish)
            async with session_scope(engine) as session:
                return await list_schedules(session)

        async def publish_command(event, entry):
            await publish_invoke(
                lambda: session_scope(engine), sink.publish, event,
                finite=entry.dates is not None, schedule=entry.schedule, timezone=entry.timezone,
            )

        async def publish(event):
            if event.type == TYPE_CANDYBAR_INVOKE:
                await publish_invoke(lambda: session_scope(engine), sink.publish, event)
                return
            if event.type == TYPE_CANDYBAR_SKIPPED and event.data.tick_id:
                fire = datetime.fromtimestamp(int(event.data.tick_id.removeprefix("tick:")) * 60, UTC)
                async with session_scope(engine) as session:
                    await settle_occurrence(session, event.data.candybar_id, fire, event.data.reason)
            await sink.publish(event)

        async def skips(start: datetime, end: datetime):
            # Operator overrides (Story 2.3): read from the registry per tick,
            # never cached in dispatcher memory.
            async with session_scope(engine) as session:
                return await list_skips(session, start, end)

        publish.publish_invoke = publish_command
        dispatcher = Dispatcher(
            schedules,
            publish,
            cursor=RegistryTickCursor(engine, DURABLE),
            skips=skips,
        )
        while not stop.is_set():
            try:
                messages = await sub.fetch(1, timeout=1)
            except (NatsTimeoutError, TimeoutError):
                continue
            for message in messages:
                await dispatcher.handle_message(message)
    except NotFoundError:
        log.exception("tick event stream %s not found", EVENT_STREAM)
        raise
    finally:
        await engine.dispose()
        # Unsubscribe the pull consumer before draining, same fast-stop
        # contract as the executor role (docker stop grace is 10s).
        # Best-effort: unsubscribe raises on a dead/draining connection and
        # must not mask the drain.
        if sub is not None:
            try:
                await sub.unsubscribe()
            except (ConnectionClosedError, ConnectionDrainingError, BadSubscriptionError) as exc:
                log.warning("unsubscribe during stop failed (%s); draining anyway", exc)
        await nc.drain()
        log.info("dispatcher role drained")
