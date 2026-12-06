"""Command staleness (bloodbank AD-9, DW-57): the executor never runs an invoke older than its bound.

BLOODBANK_COMMANDS keeps commands for a week so a long outage loses nothing, so the
stream no longer decides how old a command the executor may act on: COMMAND_MAX_AGE
does. An expired invoke, of any trigger, is recorded `skipped(reason=expired)` and
acked (never dropped silently); a lost run of one is recorded abandoned, never re-run.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid5

from candybar.events.envelope import CandybarFailedEvent, CandybarSkippedEvent
from candybar.executor.worker import (
    COMMAND_MAX_AGE,
    EXEC_NAMESPACE,
    SKIP_EXPIRED,
    Executor,
)
from test_executor import (
    INVOCATION_ID,
    ClaimingStore,
    DeliveredMsg,
    FakeBus,
    FakeMsg,
    FakeStore,
    make_claiming_executor,
    make_command,
    make_executor,
    run,
)

DAY = timedelta(hours=24)


def aged(age: timedelta, **overrides):
    return make_command(issued_at=datetime.now(UTC) - age, **overrides)


def test_the_bound_is_the_streams_old_window():
    assert COMMAND_MAX_AGE == DAY


def test_an_expired_manual_invoke_is_recorded_skipped_not_run():
    store, bus = FakeStore(), FakeBus()
    executor, runs = make_executor(store, bus)
    cmd = aged(DAY + timedelta(minutes=1), trigger="manual", tick_id=None)
    msg = FakeMsg(cmd.model_dump_json().encode())
    run(executor.handle_message(msg))

    assert runs == [] and store.records == []
    (skipped,) = bus.events
    assert isinstance(skipped, CandybarSkippedEvent)
    assert skipped.data.reason == SKIP_EXPIRED == "expired"
    assert skipped.causationid == cmd.command_id
    assert skipped.id == uuid5(EXEC_NAMESPACE, f"skipped:expired:{cmd.idempotency_key}")
    assert msg.acked == 1 and not msg.naks and msg.termed == 0


def test_an_expired_scheduled_invoke_is_skipped_before_backlog_or_overlap():
    store, bus = FakeStore(), FakeBus()
    executor, runs = make_executor(store, bus)
    cmd = aged(3 * DAY)
    msg = FakeMsg(cmd.model_dump_json().encode())
    run(executor.handle_message(msg))
    assert runs == []
    (skipped,) = bus.events
    assert skipped.data.reason == SKIP_EXPIRED
    assert msg.acked == 1


def test_an_invoke_inside_the_bound_runs():
    store, bus = FakeStore(), FakeBus()
    executor, runs = make_executor(store, bus)
    cmd = aged(DAY - timedelta(minutes=1), trigger="manual", tick_id=None)
    msg = FakeMsg(cmd.model_dump_json().encode())
    run(executor.handle_message(msg))
    assert len(runs) == 1
    assert store.records[0].result == "success"
    assert msg.acked == 1


def test_the_bound_and_clock_are_injectable():
    store, bus = FakeStore(), FakeBus()
    later = datetime.now(UTC) + timedelta(hours=2)

    async def fake_run(**kwargs):
        raise AssertionError("an expired command ran")

    executor = Executor(
        by_key=store.by_key,
        entrypoint=store.get_entrypoint,
        record=store.record,
        publish=bus.publish,
        run=fake_run,
        command_max_age=timedelta(hours=1),
        now=lambda: later,
    )
    cmd = make_command(trigger="manual", tick_id=None)  # issued now, judged 2 h later
    msg = FakeMsg(cmd.model_dump_json().encode())
    run(executor.handle_message(msg))
    assert bus.events[0].data.reason == SKIP_EXPIRED and msg.acked == 1


def test_a_recorded_command_is_still_answered_from_its_row_after_the_bound():
    """Dedupe wins: a redelivery of a finished command republishes its fact."""
    store, bus = ClaimingStore(), FakeBus()
    executor, runs = make_claiming_executor(store, bus)
    cmd = make_command()
    run(executor.handle_message(FakeMsg(cmd.model_dump_json().encode())))
    assert len(runs) == 1
    late = Executor(
        by_key=store.by_key,
        entrypoint=store.get_entrypoint,
        record=store.record,
        publish=bus.publish,
        now=lambda: datetime.now(UTC) + 2 * DAY,
    )
    again = FakeMsg(cmd.model_dump_json().encode())
    run(late.handle_message(again))
    assert again.acked == 1
    assert all(not isinstance(e, CandybarSkippedEvent) for e in bus.events)


def test_a_lost_run_of_an_expired_command_is_abandoned_even_when_opted_in():
    store, bus = ClaimingStore(retry=True), FakeBus()
    cmd = aged(DAY + timedelta(hours=1))
    run(store.claim(type("C", (), {
        "idempotency_key": cmd.idempotency_key, "invocation_id": INVOCATION_ID,
        "started_at": datetime.now(UTC) - DAY,
    })()))
    store.events.clear()
    executor, runs = make_claiming_executor(store, bus)
    msg = DeliveredMsg(cmd.model_dump_json().encode(), num_delivered=2)
    run(executor.handle_message(msg))
    assert runs == []
    assert store.records[0].result == "fail"
    assert store.records[0].error_message.startswith("abandoned")
    (failed,) = bus.events
    assert isinstance(failed, CandybarFailedEvent)
    assert msg.acked == 1
