"""Disposable Postgres and JetStream origin snapshot proof."""

from __future__ import annotations

import asyncio
import json
import os
from uuid import uuid4

import nats
import pytest
from nats.js.api import StreamConfig

from candybar.attribution import exact_project
from candybar.events import build_candybar_invoke
from candybar.executor.worker import Executor
from candybar.registry.models import Candybar
from candybar.registry.store import (
    candybar_tags,
    create_registry_engine,
    fence_invocation_spawn,
    invocation_admission,
    session_scope,
)
from test_executor_claim_integration import Harness, Msg, _register
from test_executor_integration import _ensure_schema

pytestmark = pytest.mark.skipif(
    os.environ.get("CANDYBAR_TEST_PG") != "1" or os.environ.get("CANDYBAR_TEST_NATS") != "1",
    reason="requires disposable PG and NATS",
)


@pytest.mark.parametrize("retry", [False, True])
def test_live_owner_blocks_redelivery_across_executors(retry):
    _ensure_schema()

    async def scenario():
        engine = create_registry_engine()
        harness = Harness(engine)
        cid = await _register(engine, "/bin/true", ["project:genesis"])
        cmd = build_candybar_invoke(candybar_id=cid, name="ownership-race", trigger="manual")
        entered, release_publish = asyncio.Event(), asyncio.Event()
        running, release_run = asyncio.Event(), asyncio.Event()
        runs, events = [], []

        async def publish(event):
            if event.type.endswith(".invoked") and not entered.is_set():
                entered.set()
                await release_publish.wait()
            events.append(event)

        async def run(**kwargs):
            runs.append(1)
            running.set()
            await release_run.wait()
            return await harness.counting_run(**kwargs)

        async def fence(key):
            async with session_scope(engine) as session:
                return await fence_invocation_spawn(session, key)

        async def retry_allowed(cid):
            return retry

        def worker():
            return Executor(by_key=harness.by_key, entrypoint=harness.entrypoint,
                            record=harness.record, claim=harness.claim, publish=publish,
                            run=run, fence_spawn=fence, retry_abandoned=retry_allowed,
                            admission=lambda key: invocation_admission(engine, key))

        a, b = worker(), worker()
        payload = cmd.model_dump_json().encode()
        first = Msg(payload)
        task = asyncio.create_task(a.handle_message(first))
        try:
            await asyncio.wait_for(entered.wait(), 3)
            second = Msg(payload, 2)
            await b.handle_message(second)
            assert second.naks and not second.acked
            release_publish.set()
            await asyncio.wait_for(running.wait(), 3)
            third = Msg(payload, 3)
            await b.handle_message(third)
            row = await harness.by_key(cmd.idempotency_key)
            assert third.naks and not third.acked and row.result is None and runs == [1]
            release_run.set()
            await asyncio.wait_for(task, 3)
            assert first.acked == 1
            row = await harness.by_key(cmd.idempotency_key)
            assert row.result == "success" and runs == [1]
        finally:
            release_publish.set()
            release_run.set()
            await asyncio.gather(task, return_exceptions=True)
            await engine.dispose()

    asyncio.run(asyncio.wait_for(scenario(), timeout=40))


def test_admission_released_when_owner_task_dies():
    async def scenario():
        engine = create_registry_engine()
        held = asyncio.Event()

        async def owner():
            async with invocation_admission(engine, "crash-key") as acquired:
                assert acquired
                held.set()
                await asyncio.Event().wait()

        task = asyncio.create_task(owner())
        try:
            await asyncio.wait_for(held.wait(), 3)
            async with invocation_admission(engine, "crash-key") as acquired:
                assert not acquired
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            async with invocation_admission(engine, "crash-key") as acquired:
                assert acquired
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            await engine.dispose()

    asyncio.run(asyncio.wait_for(scenario(), timeout=40))


def test_postgres_spawn_fence_has_exactly_one_winner():
    _ensure_schema()

    async def scenario():
        from datetime import UTC, datetime

        from candybar.registry.store import InvocationClaim

        engine = create_registry_engine()
        harness = Harness(engine)
        cid = await _register(engine, "/bin/true", ["project:genesis"])
        cmd = build_candybar_invoke(candybar_id=cid, name="fence-race", trigger="manual")
        assert await harness.claim(InvocationClaim(
            invocation_id=cmd.data.invocation_id, candybar_id=cid, trigger="manual",
            tick_id=None, idempotency_key=cmd.idempotency_key, started_at=datetime.now(UTC),
            project_captured=True, origin_project="genesis",
        ))

        async def fence():
            async with session_scope(engine) as session:
                return await fence_invocation_spawn(session, cmd.idempotency_key)

        try:
            results = await asyncio.gather(fence(), fence())
            assert sorted(results) == [False, True]
            row = await harness.by_key(cmd.idempotency_key)
            assert row.launch_state == "started" and row.origin_project == "genesis"
        finally:
            await engine.dispose()

    asyncio.run(asyncio.wait_for(scenario(), timeout=40))


@pytest.mark.parametrize("project", [None, "genesis"])
@pytest.mark.parametrize("fail_phase", ["invoked", "terminal"])
def test_durable_snapshot_and_wire_replay(project, fail_phase):
    _ensure_schema()

    async def scenario():
        engine = create_registry_engine()
        nc = await nats.connect(os.environ["NATS_URL"])
        js = nc.jetstream()
        stream = f"CAND64_{uuid4().hex.upper()}"
        subject = f"cand64.{uuid4().hex}"
        await js.add_stream(StreamConfig(name=stream, subjects=[subject]))
        harness = Harness(engine)
        cid = await _register(engine, "/bin/true", ["project:genesis"])
        observed = []
        failed = False
        current = [project]

        async def origin(candybar_id):
            async with session_scope(engine) as session:
                tags = await candybar_tags(session, candybar_id)
            observed.append(current[0])
            projects = {} if current[0] is None else {
                current[0]: {"project_id": current[0], "slug": current[0], "repo_path": "/fixture"}
            }
            return exact_project(tags or [], {"schema_version": 1, "projects": projects})

        async def fence(key):
            async with session_scope(engine) as session:
                return await fence_invocation_spawn(session, key)

        async def publish(event):
            nonlocal failed
            matching = event.type.endswith(".invoked") == (fail_phase == "invoked")
            if matching and not failed:
                failed = True
                raise OSError("disposable simulated outage")
            await js.publish(subject, event.model_dump_json().encode(),
                             headers={"Nats-Msg-Id": str(event.id)})

        worker = Executor(by_key=harness.by_key, entrypoint=harness.entrypoint,
                          record=harness.record, claim=harness.claim, publish=publish,
                          run=harness.counting_run, origin=origin, fence_spawn=fence)
        cmd = build_candybar_invoke(candybar_id=cid, name="itest-origin", trigger="manual")
        try:
            first = Msg(cmd.model_dump_json().encode())
            await worker.handle_message(first)
            assert first.naks
            async with session_scope(engine) as session:
                row = await session.get(Candybar, cid)
                row.tags = ["project:changed"]
                if fail_phase == "terminal":
                    await session.delete(row)
            current[0] = "changed"
            second = Msg(cmd.model_dump_json().encode(), 2)
            await worker.handle_message(second)
            assert second.acked == 1
            row = await harness.by_key(cmd.idempotency_key)
            assert row.project_captured is True and row.origin_project == project
            assert row.result == "success"
            assert harness.spawns == 1
            assert observed == [project]
            info = await js.stream_info(stream)
            assert info.state.messages == 2
            facts = [json.loads((await js.get_msg(stream, seq=i)).data) for i in (1, 2)]
            assert [fact["data"].get("project") for fact in facts] == [project, project]
            third = Msg(cmd.model_dump_json().encode(), 3)
            await worker.handle_message(third)
            assert third.acked == 1 and (await js.stream_info(stream)).state.messages == 2
        finally:
            await js.delete_stream(stream)
            await nc.drain()
            await engine.dispose()

    asyncio.run(asyncio.wait_for(scenario(), timeout=40))
