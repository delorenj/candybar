"""Regression: an admission DB backend is not the lifetime of a running target."""

import asyncio
import os

import pytest
from sqlalchemy import text

from candybar.events import build_candybar_invoke
from candybar.executor.worker import Executor
from candybar.registry.store import (
    create_registry_engine,
    fence_invocation_spawn,
    invocation_admission,
    session_scope,
)
from test_executor_claim_integration import Harness, Msg, _register
from test_executor_integration import _ensure_schema


@pytest.mark.skipif(os.environ.get("CANDYBAR_TEST_PG") != "1", reason="requires disposable PostgreSQL")
@pytest.mark.parametrize("retry", [False, True])
def test_backend_loss_does_not_admit_redelivery_while_runner_is_live(retry):
    _ensure_schema()

    async def scenario():
        engine = create_registry_engine()
        harness = Harness(engine)
        cid = await _register(engine, "/bin/true", ["project:genesis"])
        cmd = build_candybar_invoke(candybar_id=cid, name="backend-loss", trigger="manual")
        running, release = asyncio.Event(), asyncio.Event()
        calls = []

        async def run(**kwargs):
            calls.append(1)
            running.set()
            await release.wait()
            return await harness.counting_run(**kwargs)

        async def fence(key):
            async with session_scope(engine) as session:
                return await fence_invocation_spawn(session, key)

        async def retry_allowed(_):
            return retry

        def worker():
            return Executor(by_key=harness.by_key, entrypoint=harness.entrypoint,
                            record=harness.record, claim=harness.claim, publish=harness.publish,
                            run=run, fence_spawn=fence, retry_abandoned=retry_allowed,
                            admission=lambda key: invocation_admission(engine, key))

        first, second = worker(), worker()
        payload = cmd.model_dump_json().encode()
        task = asyncio.create_task(first.handle_message(Msg(payload)))
        second_task = None
        try:
            await asyncio.wait_for(running.wait(), 5)
            async with engine.connect() as conn:
                pids = (await conn.execute(text(
                    "SELECT pid FROM pg_locks WHERE locktype='advisory' AND granted"
                ))).scalars().all()
                assert len(pids) == 1
                assert (await conn.execute(text("SELECT pg_terminate_backend(:pid)"),
                                           {"pid": pids[0]})).scalar_one()
            redelivery = Msg(payload, 2)
            second_task = asyncio.create_task(second.handle_message(redelivery))
            await asyncio.sleep(0.2)
            row = await harness.by_key(cmd.idempotency_key)
            assert row.result is None, "live invocation was prematurely finalized"
            assert calls == [1], "redelivery started a concurrent target"
            assert second_task.done() and redelivery.naks and not redelivery.acked
        finally:
            release.set()
            await asyncio.gather(task, *( [second_task] if second_task else []), return_exceptions=True)
            await engine.dispose()

    asyncio.run(asyncio.wait_for(scenario(), 30))
