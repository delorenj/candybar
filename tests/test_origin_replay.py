"""Replay-safe origin tests: capture before publication and never infer on replay."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from candybar.events import build_tick_fired
from candybar.executor.worker import Executor, lifecycle_event_id
from test_executor import (
    CANDYBAR_ID,
    ClaimingStore,
    FakeBus,
    FakeMsg,
    make_command,
    make_outcome,
    make_row,
)


class Store(ClaimingStore):
    async def claim(self, claim):
        won = await super().claim(claim)
        if won:
            row = self.rows[claim.idempotency_key]
            row.project_captured = claim.project_captured
            row.origin_project = claim.origin_project
            row.trigger = claim.trigger
            row.tick_id = claim.tick_id
            row.launch_state = "pending"
        return won

    async def fence(self, key):
        row = self.rows[key]
        if row.launch_state != "pending" or row.result is not None:
            return False
        row.launch_state = "started"
        row.started_at = datetime.now(UTC)
        return True

    async def record(self, rec):
        row = self.rows[rec.idempotency_key]
        row.result = rec.result
        row.exit_code = rec.exit_code
        row.runtime_ms = rec.runtime_ms
        row.error_message = rec.error_message
        row.finished_at = rec.finished_at
        self.records.append(rec)
        return True


def test_worker_matrix() -> None:
    async def scenario(trigger: str, project: str | None, exit_code: int) -> None:
        store, bus = Store(), FakeBus()
        calls = []

        async def origin(cid):
            assert cid == CANDYBAR_ID
            return project

        async def run(**kwargs):
            calls.append(kwargs)
            return make_outcome(exit_code=exit_code)

        executor = Executor(by_key=store.by_key, entrypoint=store.get_entrypoint,
                            record=store.record, publish=bus.publish, run=run,
                            claim=store.claim, fence_spawn=store.fence, origin=origin)
        cmd = make_command(trigger=trigger, tick_id=None if trigger == "manual" else "tick:29883000")
        msg = FakeMsg(cmd.model_dump_json().encode())
        await executor.handle_message(msg)
        assert msg.acked == 1 and len(calls) == 1
        row = store.rows[cmd.idempotency_key]
        assert row.project_captured is True and row.origin_project == project
        assert [e.data.project for e in bus.events] == [project, project]
        assert bus.events[0].id == lifecycle_event_id("invoked", cmd.data.invocation_id)
        assert ("project" in json.loads(bus.events[0].model_dump_json())["data"]) == (project is not None)
        store.entrypoint = None
        await executor.handle_message(FakeMsg(cmd.model_dump_json().encode()))
        assert len(calls) == 1 and bus.events[-1].data.project == project
        assert bus.events[-1].id == bus.events[-2].id

    for trigger in ("manual", "scheduled", "misfire"):
        for project in (None, "genesis"):
            for exit_code in (0, 1):
                asyncio.run(scenario(trigger, project, exit_code))


@pytest.mark.parametrize("project", [None, "genesis"])
@pytest.mark.parametrize("phase", ["invoked", "terminal"])
def test_publish_failure_replay_keeps_snapshot(project, phase) -> None:
    async def scenario() -> None:
        store = Store()
        events = []
        calls = []
        current = [project]
        fail = [True]

        async def origin(cid):
            calls.append("lookup")
            return current[0]

        async def publish(event):
            if fail[0] and (phase == "invoked") == event.type.endswith(".invoked"):
                fail[0] = False
                raise OSError("simulated publication failure")
            events.append(event)

        async def execute(**kwargs):
            calls.append("spawn")
            return make_outcome()

        worker = Executor(by_key=store.by_key, entrypoint=store.get_entrypoint,
                          record=store.record, publish=publish, run=execute,
                          claim=store.claim, fence_spawn=store.fence, origin=origin)
        cmd = make_command()
        first = FakeMsg(cmd.model_dump_json().encode())
        await worker.handle_message(first)
        assert first.naks and not first.acked
        current[0] = "other"
        if phase == "terminal":
            store.entrypoint = None
        second = FakeMsg(cmd.model_dump_json().encode())
        await worker.handle_message(second)
        assert second.acked == 1
        assert calls.count("lookup") == 1
        assert calls.count("spawn") == 1
        assert all(e.data.project == project for e in events)
        assert events[-1].id == lifecycle_event_id("success", cmd.data.invocation_id)
    asyncio.run(scenario())


@pytest.mark.parametrize("project", [None, "genesis"])
def test_unknown_opt_in_retry_never_uses_new_snapshot(project) -> None:
    async def scenario() -> None:
        store, bus = Store(), FakeBus()
        cmd = make_command()
        row = make_row(cmd.idempotency_key, result=None)
        row.project_captured = True
        row.origin_project = project
        row.trigger = cmd.data.trigger
        row.tick_id = cmd.data.tick_id
        store.rows[cmd.idempotency_key] = row
        calls = []

        async def origin(cid):
            raise AssertionError("must use captured identity")

        async def retry(cid):
            return True

        async def run(**kwargs):
            calls.append(kwargs)
            return make_outcome()

        worker = Executor(by_key=store.by_key, entrypoint=store.get_entrypoint,
                          record=store.record, publish=bus.publish, claim=store.claim,
                          origin=origin, retry_abandoned=retry, run=run)
        msg = FakeMsg(cmd.model_dump_json().encode())
        await worker.handle_message(msg)
        assert msg.naks and not msg.acked and not calls and not bus.events
        assert row.result is None
    asyncio.run(scenario())


def test_identity_failure_does_not_block_execution() -> None:
    async def scenario() -> None:
        store, bus = Store(), FakeBus()
        calls = []

        async def origin(cid):
            raise OSError("registry unavailable")

        async def run(**kwargs):
            calls.append(kwargs)
            return make_outcome()

        worker = Executor(by_key=store.by_key, entrypoint=store.get_entrypoint,
                          record=store.record, publish=bus.publish, claim=store.claim,
                          origin=origin, run=run)
        cmd = make_command()
        msg = FakeMsg(cmd.model_dump_json().encode())
        await worker.handle_message(msg)
        assert msg.acked == 1 and len(calls) == 1
        assert store.rows[cmd.idempotency_key].project_captured is True
        assert all(event.data.project is None for event in bus.events)
    asyncio.run(scenario())


@pytest.mark.parametrize("project", [None, "genesis"])
def test_crash_after_spawn_fence_never_executes_again(project) -> None:
    async def scenario() -> None:
        store, bus = Store(), FakeBus()
        cmd = make_command()
        row = make_row(cmd.idempotency_key, result=None)
        row.project_captured = True
        row.origin_project = project
        row.launch_state = "started"
        store.rows[cmd.idempotency_key] = row
        runs = []

        async def run(**kwargs):
            runs.append(1)
            return make_outcome()

        worker = Executor(by_key=store.by_key, entrypoint=store.get_entrypoint,
                          record=store.record, publish=bus.publish, claim=store.claim,
                          fence_spawn=store.fence, run=run)
        msg = FakeMsg(cmd.model_dump_json().encode())
        await worker.handle_message(msg)
        assert msg.naks and not msg.acked and not runs and row.result is None
        assert not bus.events
    asyncio.run(scenario())


@pytest.mark.parametrize("project", [None, "genesis"])
def test_started_claim_never_retries_or_finalizes_on_deletion(project) -> None:
    async def scenario() -> None:
        store, bus = Store(), FakeBus()
        cmd = make_command()
        row = make_row(cmd.idempotency_key, result=None)
        row.project_captured = True
        row.origin_project = project
        row.launch_state = "started"
        store.rows[cmd.idempotency_key] = row

        async def retry(cid):
            store.entrypoint = None
            return True

        worker = Executor(by_key=store.by_key, entrypoint=store.get_entrypoint,
                          record=store.record, publish=bus.publish, claim=store.claim,
                          fence_spawn=store.fence, retry_abandoned=retry)
        msg = FakeMsg(cmd.model_dump_json().encode())
        await worker.handle_message(msg)
        assert msg.naks and not msg.acked and not msg.termed
        assert row.result is None and not bus.events
        assert store.entrypoint is not None
    asyncio.run(scenario())


def test_stalled_identity_lookup_is_bounded() -> None:
    async def scenario() -> None:
        store, bus = Store(), FakeBus()
        runs = []

        async def origin(cid):
            await asyncio.Event().wait()

        async def run(**kwargs):
            runs.append(1)
            return make_outcome()

        worker = Executor(by_key=store.by_key, entrypoint=store.get_entrypoint,
                          record=store.record, publish=bus.publish, claim=store.claim,
                          fence_spawn=store.fence, origin=origin, origin_timeout=0.01, run=run)
        cmd = make_command()
        msg = FakeMsg(cmd.model_dump_json().encode())
        await asyncio.wait_for(worker.handle_message(msg), timeout=1)
        assert msg.acked == 1 and runs == [1]
        assert store.rows[cmd.idempotency_key].project_captured is True
        assert all(event.data.project is None for event in bus.events)
    asyncio.run(scenario())


def test_legacy_row_never_captures_current_binding() -> None:
    async def scenario() -> None:
        store, bus = Store(), FakeBus()
        cmd = make_command()
        store.rows[cmd.idempotency_key] = make_row(cmd.idempotency_key, result=None)
        async def forbidden(cid):
            raise AssertionError("legacy origin must not be looked up")
        worker = Executor(by_key=store.by_key, entrypoint=store.get_entrypoint,
                          record=store.record, publish=bus.publish, claim=store.claim, origin=forbidden)
        msg = FakeMsg(cmd.model_dump_json().encode())
        await worker.handle_message(msg)
        assert msg.naks and not msg.acked and not bus.events
        assert store.rows[cmd.idempotency_key].result is None
    asyncio.run(scenario())


def test_local_schemas_and_tick_remain_projectless() -> None:
    for phase in ("invoked", "completed", "failed"):
        schema = json.loads((Path(__file__).parents[1] / "schemas" / "cron" / f"candybar.{phase}.json").read_text())
        data = schema["properties"]["data"]
        assert data["properties"]["project"]["type"] == "string"
        assert "project" not in data["required"]
    tick = build_tick_fired(datetime.now(UTC).replace(second=0, microsecond=0))
    assert "project" not in json.loads(tick.model_dump_json())["data"]
