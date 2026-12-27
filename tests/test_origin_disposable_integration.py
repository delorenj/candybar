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
from candybar.registry.store import candybar_tags, create_registry_engine, session_scope
from test_executor_claim_integration import Harness, Msg, _register
from test_executor_integration import _ensure_schema

pytestmark = pytest.mark.skipif(
    os.environ.get("CANDYBAR_TEST_PG") != "1" or os.environ.get("CANDYBAR_TEST_NATS") != "1",
    reason="requires disposable PG and NATS",
)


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
                          run=harness.counting_run, origin=origin)
        cmd = build_candybar_invoke(candybar_id=cid, name="itest-origin", trigger="manual")
        try:
            first = Msg(cmd.model_dump_json().encode())
            await worker.handle_message(first)
            assert first.naks
            async with session_scope(engine) as session:
                row = await session.get(Candybar, cid)
                row.tags = ["project:changed"]
                await session.delete(row)
            current[0] = "changed"
            second = Msg(cmd.model_dump_json().encode(), 2)
            await worker.handle_message(second)
            assert second.acked == 1
            row = await harness.by_key(cmd.idempotency_key)
            assert row.project_captured is True and row.origin_project == project
            assert row.result == ("fail" if fail_phase == "invoked" else "success")
            assert harness.spawns == (0 if fail_phase == "invoked" else 1)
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
