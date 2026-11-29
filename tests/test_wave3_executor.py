"""Isolated replay: redelivered command hits the durable terminal row."""

from __future__ import annotations

import asyncio
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from candybar.dispatcher.worker import command_for
from candybar.events import build_tick_fired
from candybar.events.envelope import CandybarCompletedEvent
from candybar.executor import worker
from candybar.executor.gpu import GpuSampler
from candybar.executor.systemd_runner import unit_busy
from candybar.executor.targets import run_target
from candybar.executor.worker import Executor
from candybar.registry.models import Invocation
from candybar.registry.store import ScheduleEntry
from test_executor import ClaimingStore, FakeBus, FakeMsg
from test_systemd_runner import LOADED, RAN_OK, Stub


class Store(ClaimingStore):
    async def record(self, rec):
        row = self.rows.get(rec.idempotency_key)
        if row is not None and row.result is not None:
            return False
        fields = asdict(rec)
        fields["id"] = fields.pop("invocation_id")
        self.rows[rec.idempotency_key] = Invocation(**fields, created_at=rec.finished_at)
        self.records.append(rec)
        return True


def command(name, schedule, tick):
    # Production identity path: the same builder the dispatcher uses per tick.
    entry = ScheduleEntry(uuid4(), name, schedule, timezone="America/New_York")
    return entry, command_for(entry, build_tick_fired(tick))


@pytest.mark.parametrize(
    ("name", "schedule", "tick"),
    [
        ("ifvault-nightly", "40 1 * * *", datetime(2026, 11, 1, 5, 40, tzinfo=UTC)),
        ("milkshake-ledger-backup", "30 2 * * *", datetime(2027, 3, 14, 7, 0, tzinfo=UTC)),
    ],
)
def test_transition_dispatch_reaches_one_terminal_systemd_execution(
    tmp_path, monkeypatch, name, schedule, tick,
):
    # The real runner only sees this executable shim and private runtime paths.
    stub = Stub(tmp_path, monkeypatch)
    stub.set(show=[LOADED, LOADED, RAN_OK])  # busy probe, runner probe, accounting
    entry, invoke = command(name, schedule, tick)
    store, bus = Store(), FakeBus()
    clock = tick - timedelta(minutes=2)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock if tz is None else clock.astimezone(tz)

    monkeypatch.setattr(worker, "datetime", Clock)

    async def target(candybar_id):
        assert candybar_id == entry.id
        return {"kind": "systemd", "unit": f"{name}.service"}

    async def enabled(candybar_id):
        assert candybar_id == entry.id
        return True

    async def context(candybar_id):
        assert candybar_id == entry.id
        return schedule, "America/New_York"

    async def busy(unit):
        return await unit_busy(stub.host, unit)

    async def run_private(**kwargs):
        assert len(store.claims) == 1  # durable claim precedes the start
        return await run_target(host=stub.host, gpu=GpuSampler(binary=None), **kwargs)

    executor = Executor(
        by_key=store.by_key, entrypoint=target, record=store.record,
        publish=bus.publish, claim=store.claim, enabled=enabled,
        unit_busy=busy, fire_context=context, run=run_private,
    )

    async def deliver(command):
        assert command.id == invoke.id and command.idempotency_key == invoke.idempotency_key
        msg = FakeMsg(command.model_dump_json().encode())
        await executor.handle_message(msg)
        assert msg.acked == 1 and not msg.naks and not msg.termed

    async def scenario():
        nonlocal clock
        await deliver(invoke)
        # A duplicate tick republishes the same command, never a second start.
        clock = tick
        await deliver(invoke)

    asyncio.run(scenario())
    assert len(store.claims) == len(store.records) == 1
    assert stub.calls("start") == [["--user", "start", "--wait", f"{name}.service"]]
    record = store.records[0]
    assert record.invocation_id == invoke.data.invocation_id
    assert record.candybar_id == entry.id and record.tick_id == invoke.data.tick_id
    assert record.trigger == "scheduled" and record.result == "success" and record.exit_code == 0
    assert record.memory_peak_bytes == 52428800 and record.cpu_seconds == 1.0
    terminals = [e for e in bus.events if isinstance(e, CandybarCompletedEvent)]
    assert len(terminals) == 2
    assert terminals[0].data == terminals[1].data
    assert terminals[0].data.invocation_id == record.invocation_id
    assert f'CANDYBAR_TICK_ID="{invoke.data.tick_id}"' in stub.state["env_at_start"]
    assert f'CANDYBAR_ID="{entry.id}"' in stub.state["env_at_start"]
    assert 'CANDYBAR_TRIGGER="scheduled"' in stub.state["env_at_start"]

