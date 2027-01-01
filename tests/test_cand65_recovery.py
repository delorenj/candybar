"""CAND-65: recover only what the durable launch fence proves safe."""

import asyncio
from uuid import uuid4

import pytest

from candybar.executor.worker import Executor
from test_executor import FakeBus, FakeMsg, make_command, make_outcome, make_row
from test_origin_replay import Store


def message(cmd):
    return FakeMsg(cmd.model_dump_json().encode())


def test_invoked_publish_failure_resumes_pending_with_one_cas_and_spawn():
    async def scenario():
        store, bus = Store(), FakeBus()
        fences, spawns, attempts = [], [], []

        async def publish(event):
            attempts.append(event)
            if len(attempts) == 1:
                raise OSError("invoked publish failed")
            await bus.publish(event)

        async def fence(key):
            fences.append(key)
            return await store.fence(key)

        async def run(**kwargs):
            spawns.append(kwargs)
            return make_outcome()

        worker = Executor(by_key=store.by_key, entrypoint=store.get_entrypoint,
                          record=store.record, publish=publish, claim=store.claim,
                          fence_spawn=fence, run=run)
        cmd = make_command()
        first = message(cmd)
        await worker.handle_message(first)
        assert first.naks and not first.acked
        assert store.rows[cmd.idempotency_key].launch_state == "pending"
        assert not fences and not spawns
        second = message(cmd)
        await worker.handle_message(second)
        assert second.acked == 1 and not second.naks
        assert fences == [cmd.idempotency_key] and len(spawns) == 1
        assert store.rows[cmd.idempotency_key].result == "success"
        assert attempts[0].id == attempts[1].id
        third = message(cmd)
        await worker.handle_message(third)
        assert third.acked == 1 and len(spawns) == 1 and len(fences) == 1
    asyncio.run(scenario())


@pytest.mark.parametrize("state", ["started", None])
def test_unknown_claim_naks_without_record_publish_retry_or_spawn(state):
    async def scenario():
        store, bus = Store(retry=True), FakeBus()
        cmd = make_command()
        row = make_row(cmd.idempotency_key, result=None)
        row.launch_state = state
        store.rows[cmd.idempotency_key] = row

        async def forbidden(*args, **kwargs):
            raise AssertionError("unknown claim must not be retried or spawned")

        worker = Executor(by_key=store.by_key, entrypoint=store.get_entrypoint,
                          record=store.record, publish=bus.publish, claim=store.claim,
                          fence_spawn=store.fence, retry_abandoned=forbidden, run=forbidden)
        for _ in range(2):
            msg = message(cmd)
            await worker.handle_message(msg)
            assert msg.naks and not msg.acked and not msg.termed
        assert row.result is None and not store.records and not bus.events
    asyncio.run(scenario())


def test_failed_cas_never_spawns_pending_claim():
    async def scenario():
        store, bus = Store(), FakeBus()
        cmd = make_command()
        row = make_row(cmd.idempotency_key, result=None)
        row.launch_state = "pending"
        store.rows[cmd.idempotency_key] = row
        fences = []

        async def denied(key):
            fences.append(key)
            return False

        async def forbidden(**kwargs):
            raise AssertionError("lost CAS cannot spawn")

        worker = Executor(by_key=store.by_key, entrypoint=store.get_entrypoint,
                          record=store.record, publish=bus.publish, claim=store.claim,
                          fence_spawn=denied, run=forbidden)
        msg = message(cmd)
        await worker.handle_message(msg)
        assert msg.naks and not msg.acked and fences == [cmd.idempotency_key]
        assert row.result is None and not store.records
    asyncio.run(scenario())


def test_transient_terminal_write_retries_original_failure_and_hook_once():
    async def scenario():
        store, bus = Store(), FakeBus()
        store.entrypoint = {"kind": "exec", "argv": ["/bin/false"], "on_failure": ["alert"]}
        spawns, hooks, writes = [], [], []

        async def run(**kwargs):
            spawns.append(kwargs)
            return make_outcome(exit_code=7, stderr_tail="original failure")

        async def record(rec):
            writes.append(rec)
            if len(writes) == 1:
                raise OSError("temporary write failure")
            return await store.record(rec)

        async def hook(target, **kwargs):
            hooks.append((target, kwargs))

        worker = Executor(by_key=store.by_key, entrypoint=store.get_entrypoint,
                          record=record, publish=bus.publish, claim=store.claim,
                          fence_spawn=store.fence, run=run, on_failure=hook)
        cmd = make_command()
        first = message(cmd)
        await worker.handle_message(first)
        assert first.naks and not first.acked and len(spawns) == 1 and not hooks
        assert store.rows[cmd.idempotency_key].result is None
        second = message(cmd)
        await worker.handle_message(second)
        assert second.acked == 1 and len(spawns) == 1 and len(hooks) == 1
        assert len(writes) == 2 and writes[0] == writes[1]
        assert len(store.records) == 1 and store.records[0].exit_code == 7
        assert store.records[0].stderr_tail == "original failure"
        third = message(cmd)
        await worker.handle_message(third)
        assert third.acked == 1 and len(spawns) == 1 and len(hooks) == 1
        assert len(store.records) == 1
        later = make_command(trigger="manual", tick_id=None, command_id=uuid4(), invocation_id=uuid4())
        later_msg = message(later)
        await worker.handle_message(later_msg)
        assert later_msg.acked == 1 and len(spawns) == 2 and len(hooks) == 2
    asyncio.run(scenario())


def test_ambiguous_commit_uses_committed_terminal_on_redelivery():
    async def scenario():
        store, bus = Store(), FakeBus()
        spawns, writes = [], []

        async def run(**kwargs):
            spawns.append(kwargs)
            return make_outcome(exit_code=3)

        async def record(rec):
            writes.append(rec)
            await store.record(rec)
            raise OSError("commit succeeded but response lost")

        worker = Executor(by_key=store.by_key, entrypoint=store.get_entrypoint,
                          record=record, publish=bus.publish, claim=store.claim,
                          fence_spawn=store.fence, run=run)
        cmd = make_command()
        first = message(cmd)
        await worker.handle_message(first)
        assert first.naks and not first.acked and len(store.records) == 1
        second = message(cmd)
        await worker.handle_message(second)
        assert second.acked == 1 and len(spawns) == 1 and len(writes) == 1
        assert store.rows[cmd.idempotency_key].result == "fail"
        assert bus.events[-1].data.exit_code == 3
    asyncio.run(scenario())


@pytest.mark.parametrize("unresolved", [True, False])
def test_registry_claim_locks_registration_before_checking_unresolved(unresolved):
    from datetime import UTC, datetime
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from candybar.registry.store import (
        DuplicateInvocationError,
        InvocationClaim,
        claim_invocation,
    )

    class Session:
        def __init__(self):
            self.calls = []
            self.flush = AsyncMock()

        async def get(self, model, identity, **kwargs):
            if model.__name__ == "PendingInvocation":
                self.calls.append(("pending", model.__name__))
                return None
            assert kwargs.get("with_for_update") is True
            self.calls.append(("identity_lock" if model.__name__ == "CandybarRecord" else "definition_lock", model.__name__))
            return SimpleNamespace(dates=None)

        async def execute(self, statement):
            self.calls.append(("release" if str(statement).startswith("DELETE") else "lock", str(statement)))
            return SimpleNamespace(rowcount=1)

        async def scalar(self, statement):
            self.calls.append(("check", str(statement)))
            return uuid4() if unresolved else None

        def add(self, row):
            self.calls.append(("add", row))

    async def scenario():
        session = Session()
        claim = InvocationClaim(invocation_id=uuid4(), candybar_id=uuid4(),
                                trigger="manual", tick_id=None, idempotency_key="new-key",
                                started_at=datetime.now(UTC), project_captured=True)
        if unresolved:
            with pytest.raises(DuplicateInvocationError):
                await claim_invocation(session, claim)
            assert [call[0] for call in session.calls] == ["identity_lock", "definition_lock", "pending", "pending", "lock", "check"]
            session.flush.assert_not_awaited()
        else:
            await claim_invocation(session, claim)
            assert [call[0] for call in session.calls] == ["identity_lock", "definition_lock", "pending", "pending", "lock", "check", "add"]
            assert session.calls[-1][1].launch_state == "pending"
            session.flush.assert_awaited_once()
        assert "UPDATE candybars" in session.calls[4][1]
        assert "invocations.result IS NULL" in session.calls[5][1]
    asyncio.run(scenario())
