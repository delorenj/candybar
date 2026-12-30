"""Real exec boundary: a cancelled handler must not cause a second spawn."""

from __future__ import annotations

import asyncio
import os
import signal

import pytest
from sqlalchemy import text

from candybar.events import build_candybar_invoke
from candybar.executor.targets import run_target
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
@pytest.mark.parametrize("interruption", ["cancel", "database"])
def test_interrupted_handler_does_not_rerun_live_exec(tmp_path, monkeypatch, retry, interruption):
    _ensure_schema()
    monkeypatch.setenv("CANDYBAR_ADMISSION_ROOT", str(tmp_path / "locks"))
    monkeypatch.setenv("CANDYBAR_WORK_ROOT", str(tmp_path / "work"))
    monkeypatch.setenv("CANDYBAR_CGROUP_ROOT", "")
    marker = tmp_path / "started"
    script = tmp_path / "child.py"
    script.write_text("#!/usr/bin/env python3\nimport os, signal\nfrom pathlib import Path\n"
                      f"Path({str(marker)!r}).write_text(str(os.getpid()))\n"
                      "signal.pause()\n")
    script.chmod(0o700)

    async def scenario():
        engine = create_registry_engine()
        harness = Harness(engine)
        cid = await _register(engine, str(script))
        cmd = build_candybar_invoke(candybar_id=cid, name="cancel-live-exec", trigger="manual")

        async def fence(key):
            async with session_scope(engine) as session:
                return await fence_invocation_spawn(session, key)

        async def allow(_):
            return retry

        def worker():
            return Executor(by_key=harness.by_key, entrypoint=harness.entrypoint,
                            record=harness.record, claim=harness.claim, publish=harness.publish,
                            fence_spawn=fence, retry_abandoned=allow,
                            admission=lambda key: invocation_admission(engine, key))

        task = asyncio.create_task(worker().handle_message(Msg(cmd.model_dump_json().encode())))
        pid = None
        try:
            for _ in range(200):
                if marker.exists() and marker.read_text():
                    break
                await asyncio.sleep(0.01)
            assert marker.exists() and marker.read_text()
            pid = int(marker.read_text())
            os.kill(pid, 0)
            if interruption == "cancel":
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            else:
                async with engine.connect() as conn:
                    pids = (await conn.execute(text(
                        "SELECT pid FROM pg_locks WHERE locktype='advisory' AND granted"
                    ))).scalars().all()
                    assert len(pids) == 1
                    assert (await conn.execute(text("SELECT pg_terminate_backend(:pid)"),
                                               {"pid": pids[0]})).scalar_one()
            # Only a private execution fixture supplies a durable admission
            # root. Concurrent backend-loss cases must retain their live child.
            if interruption == "cancel":
                with pytest.raises(ProcessLookupError):
                    os.kill(pid, 0)
            else:
                os.kill(pid, 0)
            msg = Msg(cmd.model_dump_json().encode(), 2)
            await asyncio.wait_for(worker().handle_message(msg), 3)
            row = await harness.by_key(cmd.idempotency_key)
            assert row.result is None and msg.naks and not msg.acked
            assert int(marker.read_text()) == pid
            if interruption == "database":
                os.kill(pid, 0)
        finally:
            if pid is not None:
                try:
                    os.killpg(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            await engine.dispose()

    asyncio.run(asyncio.wait_for(scenario(), 20))


def test_cancelled_local_child_that_exits_during_cancellation_is_not_retried(tmp_path, monkeypatch):
    """A known cessation is not persisted yet; this exposes the missing safe-retry path."""
    _ensure_schema()
    monkeypatch.setenv("CANDYBAR_ADMISSION_ROOT", str(tmp_path / "locks"))
    monkeypatch.setenv("CANDYBAR_WORK_ROOT", str(tmp_path / "work"))
    marker = tmp_path / "started"
    script = tmp_path / "child.py"
    script.write_text("#!/usr/bin/env python3\nimport os, signal\nfrom pathlib import Path\n"
                      f"Path({str(marker)!r}).write_text(str(os.getpid()))\n"
                      "signal.pause()\n")
    script.chmod(0o700)

    async def scenario():
        engine = create_registry_engine()
        harness = Harness(engine)
        cid = await _register(engine, str(script))
        cmd = build_candybar_invoke(candybar_id=cid, name="safe-retry", trigger="manual")
        entered, release = asyncio.Event(), asyncio.Event()

        async def held_target(**kwargs):
            outcome = await run_target(**kwargs, root="")
            entered.set()
            await release.wait()
            return outcome

        async def fence(key):
            async with session_scope(engine) as session:
                return await fence_invocation_spawn(session, key)

        async def allow(_):
            return True

        worker = Executor(by_key=harness.by_key, entrypoint=harness.entrypoint, record=harness.record,
                          claim=harness.claim, publish=harness.publish, run=held_target,
                          fence_spawn=fence, retry_abandoned=allow,
                          admission=lambda key: invocation_admission(engine, key))
        task = asyncio.create_task(worker.handle_message(Msg(cmd.model_dump_json().encode())))
        try:
            for _ in range(200):
                if marker.exists() and marker.read_text():
                    break
                await asyncio.sleep(0.01)
            assert marker.exists()
            pid = int(marker.read_text())
            os.killpg(pid, signal.SIGKILL)
            await asyncio.wait_for(entered.wait(), 4)
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            msg = Msg(cmd.model_dump_json().encode(), 2)
            await asyncio.wait_for(worker.handle_message(msg), 3)
            assert msg.naks and not msg.acked
            assert (await harness.by_key(cmd.idempotency_key)).result is None
        finally:
            release.set()
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            await engine.dispose()

    asyncio.run(asyncio.wait_for(scenario(), 20))
