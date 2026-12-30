"""Recover an observed terminal result after a registry write failure."""
from __future__ import annotations

import asyncio

import pytest

from candybar.executor.worker import Executor
from test_executor import FakeBus, FakeMsg, make_command, make_outcome
from test_origin_replay import Store


@pytest.mark.parametrize("commit_then_raise", [False, True])
@pytest.mark.parametrize("project", [None, "genesis"])
def test_terminal_write_recovery(monkeypatch, tmp_path, commit_then_raise, project):
    monkeypatch.setenv("CANDYBAR_ADMISSION_ROOT", str(tmp_path))

    async def scenario():
        store, bus = Store(), FakeBus()
        cmd = make_command()
        runs = []
        calls = 0

        async def origin(_):
            return project

        async def execute(**_kwargs):
            runs.append(1)
            return make_outcome()

        async def record(rec):
            nonlocal calls
            calls += 1
            if calls == 1:
                if commit_then_raise:
                    await store.record(rec)
                raise OSError("lost DB response")
            return await store.record(rec)

        worker = Executor(by_key=store.by_key, entrypoint=store.get_entrypoint,
                          record=record, publish=bus.publish, run=execute, claim=store.claim,
                          fence_spawn=store.fence, origin=origin)
        first = FakeMsg(cmd.model_dump_json().encode())
        await worker.handle_message(first)
        assert first.naks and not first.acked
        store.entrypoint = None
        second = FakeMsg(cmd.model_dump_json().encode())
        await worker.handle_message(second)
        assert second.acked == 1 and runs == [1]
        assert store.rows[cmd.idempotency_key].result == "success"
        assert bus.events[-1].data.project == project

    asyncio.run(scenario())
