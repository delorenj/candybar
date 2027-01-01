"""CAND-51 integration: only an explicitly selected disposable Postgres.

Each test creates and drops its own database. Never point this suite at the
registry: both the opt-in and a loopback candybar_test DSN are required.
"""

import asyncio
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url

from candybar.registry.finite import (
    ActiveWorkError,
    FiniteClaimRefused,
    delete_definition,
    known_deleted,
    lock_definition,
    occurrences,
    publish_deletions,
    recover_finite,
    release_invoke,
    reserve_invoke,
    settle_occurrence,
)
from candybar.registry.manifest import CandybarManifest
from candybar.registry.models import Candybar, CandybarDeletionOutbox, CandybarRecord
from candybar.registry.store import (
    InvocationClaim,
    TerminalInvocation,
    claim_invocation,
    create_registry_engine,
    insert_candybar,
    insert_steward_task,
    list_invocations,
    normalize_dsn,
    record_terminal_invocation,
    session_scope,
    update_candybar,
)

pytestmark = pytest.mark.skipif(
    os.environ.get("CAND51_DISPOSABLE_PG") != "1",
    reason="CAND51_DISPOSABLE_PG=1 and disposable loopback candybar_test DATABASE_URL required",
)


@pytest.fixture
def finite_db(monkeypatch):
    base = make_url(normalize_dsn(os.environ["DATABASE_URL"]))
    assert base.host == "127.0.0.1" and base.database == "candybar_test"
    database = "cand51_" + uuid4().hex
    admin = create_engine(base, isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{database}"'))
    url = base.set(database=database).render_as_string(hide_password=False)
    monkeypatch.setenv("DATABASE_URL", url)
    cfg = Config(str(Path(__file__).resolve().parents[1] / "deploy/alembic.ini"))
    cfg.set_main_option("script_location", str(Path(__file__).resolve().parents[1] / "deploy/alembic"))
    try:
        command.upgrade(cfg, "head")
        yield url
    finally:
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE "{database}" WITH (FORCE)'))
        admin.dispose()


def future_minute():
    return datetime.now(UTC).replace(second=0, microsecond=0) + timedelta(days=1)


async def register(session, fires, *, enabled=True, name="finite"):
    return await insert_candybar(session, CandybarManifest(
        name=name, dates=[f.replace(tzinfo=None).isoformat(timespec="minutes") for f in fires],
        entrypoint="/bin/true", enabled=enabled,
    ))


def claim(row, fire):
    return InvocationClaim(
        invocation_id=uuid4(), candybar_id=row.id, trigger="scheduled",
        tick_id=f"tick:{int(fire.timestamp()) // 60}",
        idempotency_key=f"candybar:{row.id}:tick:tick:{int(fire.timestamp()) // 60}",
        started_at=fire,
    )


def test_physical_delete_tombstone_outbox_rollback_recovery_and_name_reuse(finite_db):
    async def scenario():
        engine = create_registry_engine(finite_db)
        try:
            async with session_scope(engine) as session:
                row = await register(session, [future_minute()])
            with pytest.raises(RuntimeError):
                async with session_scope(engine) as session:
                    assert await delete_definition(session, row.id)
                    raise RuntimeError("crash before commit")
            async with session_scope(engine) as session:
                assert await session.get(Candybar, row.id) is not None
                assert not await known_deleted(session, row.id)
                assert await session.scalar(select(CandybarDeletionOutbox)) is None
                assert await delete_definition(session, row.id)
            async with session_scope(engine) as session:
                assert await session.get(Candybar, row.id) is None
                assert await known_deleted(session, row.id)
                assert await delete_definition(session, row.id)
                assert not await delete_definition(session, uuid4())
                replacement = await register(session, [future_minute()])
                assert replacement.id != row.id
            published = []

            async def accepted_then_crashed(event):
                published.append(event.model_dump(mode="json"))
                raise RuntimeError("PubAck observed, publisher crashed before local mark")

            with pytest.raises(RuntimeError):
                await publish_deletions(engine, accepted_then_crashed)

            async def accepted(event):
                published.append(event.model_dump(mode="json"))

            assert await publish_deletions(engine, accepted) == 1
            assert len(published) == 2 and published[0] == published[1]
            assert await publish_deletions(engine, accepted) == 0
        finally:
            await engine.dispose()

    asyncio.run(scenario())


def test_pause_missed_restart_and_every_settlement_required(finite_db):
    async def scenario():
        engine = create_registry_engine(finite_db)
        fires = [future_minute() + timedelta(minutes=n) for n in range(3)]
        try:
            async with session_scope(engine) as session:
                row = await register(session, fires, enabled=False)
            async with session_scope(engine) as session:
                await recover_finite(session, fires[-1] + timedelta(minutes=2))
                assert all(o.settled_at is None for o in await occurrences(session, row.id))
                assert await session.get(Candybar, row.id) is not None
                active = await lock_definition(session, row.id)
                await update_candybar(session, active, {"enabled": True})
            # A replacement process can recover without any completion callback.
            async with session_scope(engine) as session:
                await recover_finite(session, fires[-1] + timedelta(minutes=2))
            async with session_scope(engine) as session:
                assert await session.get(Candybar, row.id) is None
                assert [o.disposition for o in await occurrences(session, row.id)] == ["missed"] * 3
                assert await known_deleted(session, row.id)
        finally:
            await engine.dispose()

    asyncio.run(scenario())


def test_claim_edit_terminal_manual_and_retained_history(finite_db):
    async def scenario():
        engine = create_registry_engine(finite_db)
        first = future_minute()
        second = first + timedelta(minutes=1)
        try:
            async with session_scope(engine) as session:
                row = await register(session, [first, second])
                run = claim(row, first)
                await claim_invocation(session, run)
            with pytest.raises(ActiveWorkError):
                async with session_scope(engine) as session:
                    await delete_definition(session, row.id)
            with pytest.raises(FiniteClaimRefused):
                async with session_scope(engine) as session:
                    await claim_invocation(session, claim(row, first))
            with pytest.raises(ValueError, match="timezone"):
                async with session_scope(engine) as session:
                    active = await lock_definition(session, row.id)
                    await update_candybar(session, active, {"timezone": "America/New_York"})
            # A skip cannot steal the running occurrence.
            async with session_scope(engine) as session:
                assert not await settle_occurrence(session, row.id, first, "overlap")
                assert await settle_occurrence(session, row.id, second, "overlap")
                await recover_finite(session, second + timedelta(minutes=1))
                assert await session.get(Candybar, row.id) is not None
            terminal = TerminalInvocation(
                **{k: getattr(run, k) for k in (
                    "invocation_id", "candybar_id", "trigger", "tick_id", "idempotency_key", "started_at",
                )},
                result="fail", exit_code=1, runtime_ms=1, error_message="test failure",
                stderr_tail=None, token_spend=0, cost_usd=None, finished_at=first + timedelta(seconds=1),
            )
            async with session_scope(engine) as session:
                await record_terminal_invocation(session, terminal)
            async with session_scope(engine) as session:
                ledger = await occurrences(session, row.id)
                assert [o.disposition for o in ledger] == ["fail", "overlap"]
                await recover_finite(session, second + timedelta(minutes=1))
            async with session_scope(engine) as session:
                assert await session.get(Candybar, row.id) is None
                history = await list_invocations(session, row.id, 20)
                assert len(history) == 1 and history[0].id == run.invocation_id
                assert (await session.get(CandybarRecord, row.id)).deleted_at is not None
                assert not await settle_occurrence(session, row.id, first, "success",
                                                   invocation_id=run.invocation_id)
        finally:
            await engine.dispose()

    asyncio.run(scenario())


def test_concurrent_delete_and_steward_active_guard(finite_db):
    async def scenario():
        engine = create_registry_engine(finite_db)
        try:
            async with session_scope(engine) as session:
                row = await register(session, [future_minute()])
                task = await insert_steward_task(
                    session, task_id=uuid4(), candybar_id=row.id, action="enrich", model="test",
                )
            with pytest.raises(ActiveWorkError):
                async with session_scope(engine) as session:
                    await delete_definition(session, row.id)
            async with session_scope(engine) as session:
                from candybar.registry.models import StewardTask

                stored = await session.get(StewardTask, task.id)
                stored.status = "succeeded"

            async def delete():
                async with session_scope(engine) as session:
                    return await delete_definition(session, row.id)

            assert await asyncio.gather(delete(), delete()) == [True, True]
            async with session_scope(engine) as session:
                from candybar.registry.models import StewardTask

                assert (await session.get(StewardTask, task.id)).status == "succeeded"
                assert len(list(await session.scalars(select(CandybarDeletionOutbox)))) == 1
        finally:
            await engine.dispose()

    asyncio.run(scenario())


def test_queued_manual_is_active_and_never_consumes_finite_date(finite_db):
    from candybar.events.builders import build_candybar_invoke

    async def scenario():
        engine = create_registry_engine(finite_db)
        try:
            async with session_scope(engine) as session:
                row = await register(session, [future_minute()])
                command = build_candybar_invoke(
                    candybar_id=row.id, name=row.name, trigger="manual",
                )
                assert await reserve_invoke(session, command)
            with pytest.raises(ActiveWorkError):
                async with session_scope(engine) as session:
                    await delete_definition(session, row.id)
            async with session_scope(engine) as session:
                await release_invoke(session, row.id, command.idempotency_key)
                assert all(o.claimed_at is None and o.settled_at is None
                           for o in await occurrences(session, row.id))
                assert await delete_definition(session, row.id)
            async with session_scope(engine) as session:
                assert not await reserve_invoke(session, command)
        finally:
            await engine.dispose()

    asyncio.run(scenario())


def test_api_union_edits_delete_repeat_unknown_and_uuid_history(finite_db):
    from fastapi.testclient import TestClient

    from candybar.api.app import create_app

    class Sink:
        def __init__(self):
            self.events = []

        async def publish(self, event):
            self.events.append(event)

    engine = create_registry_engine(finite_db)
    sink = Sink()
    app = create_app(session_factory=lambda: session_scope(engine), sink=sink)
    try:
        with TestClient(app) as client:
            created = client.post("/candybars", json={
                "name": "api-finite", "dates": ["2099-01-01T12:00"], "entrypoint": "/bin/true",
            })
            assert created.status_code == 201, created.text
            identity = created.json()["id"]
            assert "schedule" not in created.json()
            assert client.get("/schedule/next").json()["dates"] == ["2099-01-01T12:00"]
            bad = client.patch(f"/candybars/{identity}", json={"dates": ["2000-01-01T12:00"]})
            assert bad.status_code == 422
            assert client.get(f"/candybars/{identity}").json()["dates"] == ["2099-01-01T12:00"]
            for patch, wanted, absent in (
                ({"schedule": "0 * * * *"}, "schedule", "dates"),
                ({"dates": ["2099-01-02T12:00"]}, "dates", "schedule"),
            ):
                result = client.patch(f"/candybars/{identity}", json=patch)
                assert result.status_code == 200, result.text
                assert wanted in result.json() and absent not in result.json()
            assert client.delete(f"/candybars/{identity}").status_code == 204
            assert client.delete(f"/candybars/{identity}").status_code == 204
            assert client.get(f"/candybars/{identity}/invocations").json()["invocations"] == []
            assert client.get(f"/candybars/{identity}/steward/tasks").json()["tasks"] == []
            assert client.get(f"/candybars/{identity}").status_code == 404
            assert client.delete(f"/candybars/{uuid4()}").status_code == 404
        assert [e.type for e in sink.events].count("bloodbank.cron.candybar.deleted") == 1
    finally:
        asyncio.run(engine.dispose())


@pytest.mark.skipif(os.environ.get("CANDYBAR_TEST_NATS") != "1", reason="disposable NATS required")
def test_lost_puback_persists_guard_and_recovers_real_command(finite_db, monkeypatch):
    import nats

    from candybar.api.app import create_app
    from candybar.bus import NatsEventSink
    from candybar.registry.finite import publish_pending_invokes
    from candybar.registry.models import PendingInvocation

    engine = create_registry_engine(finite_db)
    monkeypatch.setenv("CANDYBAR_CGROUP_ROOT", "")

    async def scenario():
        from unittest.mock import AsyncMock

        from candybar.executor.worker import Executor
        from candybar.registry.store import get_run_target, invocation_by_key

        nc = await nats.connect(os.environ["NATS_URL"])
        js = nc.jetstream()
        await js.add_stream(name="CAND51_COMMANDS", subjects=["bloodbank.cmd.cron.candybar.invoke"])
        sink = NatsEventSink(nc)
        accepted = []

        async def lost_ack(event):
            await sink.publish(event)
            accepted.append(event)
            raise TimeoutError("broker accepted but response lost")

        try:
            async with session_scope(engine) as session:
                row = await insert_candybar(session, CandybarManifest(
                    name="lost-ack-real", schedule="* * * * *", entrypoint="/bin/true",
                ))
            app = create_app(session_factory=lambda: session_scope(engine),
                             sink=type("Sink", (), {"publish": staticmethod(lost_ack)})())
            invoke = next(route.endpoint for route in app.routes if route.path == "/candybars/{candybar_id}/invoke")
            delete = next(route.endpoint for route in app.routes if route.path == "/candybars/{candybar_id}"
                          and "DELETE" in route.methods)
            response = await invoke(row.id)
            assert response.status_code == 503
            body = __import__("json").loads(response.body)
            assert body["commandId"] == str(accepted[0].command_id)
            assert body["idempotencyKey"] == accepted[0].idempotency_key
            assert (await delete(row.id)).status_code == 409
            stored = await js.get_last_msg("CAND51_COMMANDS", "bloodbank.cmd.cron.candybar.invoke")
            assert stored.headers["Nats-Msg-Id"] == str(accepted[0].id)
            async with session_scope(engine) as session:
                pending = await session.get(PendingInvocation, accepted[0].idempotency_key)
                assert pending is not None and pending.published_at is None
            assert await publish_pending_invokes(lambda: session_scope(engine), sink.publish) == 1
            assert (await js.stream_info("CAND51_COMMANDS")).state.messages == 1
            assert await publish_pending_invokes(lambda: session_scope(engine), sink.publish) == 0

            async def by_key(key):
                async with session_scope(engine) as session:
                    return await invocation_by_key(session, key)

            async def entrypoint(identity):
                async with session_scope(engine) as session:
                    return await get_run_target(session, identity)

            async def claim_run(run):
                async with session_scope(engine) as session:
                    await claim_invocation(session, run)
                return True

            async def record(run):
                async with session_scope(engine) as session:
                    await record_terminal_invocation(session, run)
                return True

            executor = Executor(by_key=by_key, entrypoint=entrypoint, claim=claim_run,
                                record=record, publish=AsyncMock())
            message = AsyncMock(data=stored.data)
            await executor.handle_message(message)
            message.ack.assert_awaited_once()
            async with session_scope(engine) as session:
                assert (await session.get(PendingInvocation, accepted[0].idempotency_key)).resolved_at is not None
                history = await list_invocations(session, row.id, 20)
                assert len(history) == 1 and history[0].result == "success"
                assert await delete_definition(session, row.id)
        finally:
            await js.delete_stream("CAND51_COMMANDS")
            await nc.close()
            await engine.dispose()

    asyncio.run(scenario())


@pytest.mark.skipif(os.environ.get("CANDYBAR_TEST_NATS") != "1", reason="disposable NATS required")
def test_committed_outbox_publishes_to_real_jetstream(finite_db):
    import nats
    from nats.js.errors import NotFoundError

    from candybar.bus import NatsEventSink
    from candybar.events.parse import parse_envelope

    async def scenario():
        engine = create_registry_engine(finite_db)
        nc = await nats.connect(os.environ["NATS_URL"])
        js = nc.jetstream()
        subject = "bloodbank.evt.cron.candybar.deleted"
        stream = "BLOODBANK_EVENTS"
        created_stream = False
        try:
            try:
                await js.stream_info(stream)
            except NotFoundError:
                await js.add_stream(name=stream, subjects=["bloodbank.evt.>"])
                created_stream = True
            async with session_scope(engine) as session:
                row = await register(session, [future_minute()])
                assert await delete_definition(session, row.id)
            assert await publish_deletions(engine, NatsEventSink(nc).publish) == 1
            stored = await js.get_last_msg(stream, subject)
            event = parse_envelope(__import__("json").loads(stored.data))
            assert event.data.candybar_id == row.id
            assert stored.headers["Nats-Msg-Id"] == str(event.id)
            assert await publish_deletions(engine, NatsEventSink(nc).publish) == 0
        finally:
            if created_stream:
                await js.delete_stream(stream)
            await nc.close()
            await engine.dispose()

    asyncio.run(scenario())


@pytest.mark.parametrize("count", [1, 3])
def test_simulated_finite_ticks_execute_real_effect_once_then_delete(
    finite_db, tmp_path, monkeypatch, count,
):
    import shlex
    from unittest.mock import AsyncMock

    from candybar.dispatcher.worker import Dispatcher
    from candybar.events.builders import build_tick_fired
    from candybar.executor.targets import run_target
    from candybar.executor.worker import Executor
    from candybar.registry.store import (
        get_run_target,
        invocation_by_key,
        list_schedules,
    )

    effect = tmp_path / "effect.txt"
    script = tmp_path / "effect.sh"
    script.write_text(f'#!/bin/sh\nprintf "%s\\n" "$CANDYBAR_TICK_ID" >> {shlex.quote(str(effect))}\n')
    script.chmod(0o700)
    monkeypatch.setenv("CANDYBAR_WORK_ROOT", str(tmp_path / "work"))
    monkeypatch.setenv("CANDYBAR_CGROUP_ROOT", "")

    async def scenario():
        engine = create_registry_engine(finite_db)
        commands = []
        facts = []
        fires = [future_minute() + timedelta(minutes=n) for n in range(count)]
        try:
            async with session_scope(engine) as session:
                row = await insert_candybar(session, CandybarManifest(
                    name="effect", dates=[f.replace(tzinfo=None).isoformat(timespec="minutes") for f in fires],
                    entrypoint=str(script),
                ))

            async def schedules():
                async with session_scope(engine) as session:
                    return await list_schedules(session)

            async def publish_command(command):
                commands.append(command)

            async def by_key(key):
                async with session_scope(engine) as session:
                    return await invocation_by_key(session, key)

            async def entrypoint(identity):
                async with session_scope(engine) as session:
                    return await get_run_target(session, identity)

            async def claim_run(run):
                async with session_scope(engine) as session:
                    await claim_invocation(session, run)
                return True

            async def record(run):
                async with session_scope(engine) as session:
                    await record_terminal_invocation(session, run)
                return True

            async def publish_fact(fact):
                facts.append(fact)

            async def run(**kwargs):
                # This assertion executes immediately before the actual child.
                async with session_scope(engine) as session:
                    from candybar.registry.models import Invocation

                    claimed = await session.get(Invocation, kwargs["invocation_id"])
                    assert claimed is not None and claimed.result is None
                return await run_target(**kwargs)

            dispatcher = Dispatcher(schedules, publish_command)
            executor = Executor(by_key=by_key, entrypoint=entrypoint, claim=claim_run,
                                record=record, publish=publish_fact, run=run)
            for fire in fires:
                assert await dispatcher.dispatch(build_tick_fired(fire)) == 1
                command = commands[-1]
                for _ in range(2):  # broker redelivery must not repeat the effect
                    message = AsyncMock(data=command.model_dump_json().encode())
                    await executor.handle_message(message)
                    message.ack.assert_awaited_once()
            assert effect.read_text().splitlines() == [
                f"tick:{int(fire.timestamp()) // 60}" for fire in fires
            ]
            async with session_scope(engine) as session:
                history = await list_invocations(session, row.id, 20)
                assert len(history) == count and all(run.result == "success" for run in history)
                assert all(o.settled_at is not None for o in await occurrences(session, row.id))
                await recover_finite(session, fires[-1] + timedelta(minutes=1))
            async with session_scope(engine) as session:
                assert await session.get(Candybar, row.id) is None
                assert len(await list_invocations(session, row.id, 20)) == count
        finally:
            await engine.dispose()

    asyncio.run(scenario())


def test_edit_retains_claimed_dates_and_variant_switch_retains_evidence(finite_db):
    async def scenario():
        engine = create_registry_engine(finite_db)
        first = future_minute()
        second, third = first + timedelta(minutes=1), first + timedelta(minutes=2)
        try:
            async with session_scope(engine) as session:
                row = await register(session, [first, second])
                await claim_invocation(session, claim(row, first))
            async with session_scope(engine) as session:
                active = await lock_definition(session, row.id)
                await update_candybar(session, active, {
                    "dates": [third.replace(tzinfo=None).isoformat(timespec="minutes")],
                })
                assert active.dates == [
                    f.replace(tzinfo=None).isoformat(timespec="minutes") for f in (first, third)
                ]
            async with session_scope(engine) as session:
                active = await lock_definition(session, row.id)
                await update_candybar(session, active, {"schedule": "0 * * * *"})
            async with session_scope(engine) as session:
                active = await lock_definition(session, row.id)
                assert active.dates is None and active.schedule == "0 * * * *"
                ledger = await occurrences(session, row.id)
                assert len(ledger) == 3
                assert ledger[0].claimed_at is not None and ledger[0].invocation_id is not None
                assert not any(o.listed for o in ledger)
            with pytest.raises(ValueError, match="timezone"):
                async with session_scope(engine) as session:
                    active = await lock_definition(session, row.id)
                    await update_candybar(session, active, {"timezone": "America/New_York"})
        finally:
            await engine.dispose()

    asyncio.run(scenario())


def test_deleted_command_is_suppressed_without_unknown_failure_or_spawn(finite_db):
    from unittest.mock import AsyncMock

    from candybar.events.builders import build_candybar_invoke
    from candybar.executor.worker import Executor
    from candybar.registry.store import get_run_target, invocation_by_key

    async def scenario():
        engine = create_registry_engine(finite_db)
        try:
            async with session_scope(engine) as session:
                row = await register(session, [future_minute()])
            commands = [
                build_candybar_invoke(candybar_id=row.id, name=row.name, trigger="manual"),
                build_candybar_invoke(candybar_id=row.id, name=row.name, trigger="manual",
                                      issued_at=datetime.now(UTC) - timedelta(days=2)),
            ]
            async with session_scope(engine) as session:
                assert await delete_definition(session, row.id)

            async def by_key(key):
                async with session_scope(engine) as session:
                    return await invocation_by_key(session, key)

            async def entrypoint(identity):
                async with session_scope(engine) as session:
                    return await get_run_target(session, identity)

            async def deleted(identity):
                async with session_scope(engine) as session:
                    return await known_deleted(session, identity)

            publish, run = AsyncMock(), AsyncMock()
            executor = Executor(by_key=by_key, entrypoint=entrypoint, deleted=deleted,
                                record=AsyncMock(), publish=publish, run=run)
            for command in commands:
                message = AsyncMock(data=command.model_dump_json().encode())
                await executor.handle_message(message)
                message.ack.assert_awaited_once()
            publish.assert_not_awaited()
            run.assert_not_awaited()
        finally:
            await engine.dispose()

    asyncio.run(scenario())


@pytest.mark.parametrize("mode", ["exhaustion", "manual"])
def test_terminal_fact_redelivery_survives_delete_and_publication_failure(finite_db, monkeypatch, mode):
    from unittest.mock import AsyncMock

    from candybar.events.builders import build_candybar_invoke
    from candybar.executor.worker import Executor
    from candybar.registry.store import get_run_target, invocation_by_key

    monkeypatch.setenv("CANDYBAR_CGROUP_ROOT", "")

    async def scenario():
        engine = create_registry_engine(finite_db)
        fire = future_minute()
        published = []
        try:
            async with session_scope(engine) as session:
                row = await register(session, [fire])
            command = build_candybar_invoke(
                candybar_id=row.id, name=row.name, trigger="scheduled",
                tick_id=f"tick:{int(fire.timestamp()) // 60}",
            )

            async def by_key(key):
                async with session_scope(engine) as session:
                    return await invocation_by_key(session, key)

            async def target(identity):
                async with session_scope(engine) as session:
                    return await get_run_target(session, identity)

            async def deleted(identity):
                async with session_scope(engine) as session:
                    return await known_deleted(session, identity)

            async def claim_run(run):
                async with session_scope(engine) as session:
                    await claim_invocation(session, run)
                return True

            async def record(run):
                async with session_scope(engine) as session:
                    await record_terminal_invocation(session, run)
                if mode == "manual":
                    with pytest.raises(RuntimeError):
                        async with session_scope(engine) as session:
                            assert await delete_definition(session, row.id)
                            raise RuntimeError("rollback deletion")
                    async with session_scope(engine) as session:
                        assert not await known_deleted(session, row.id)
                        assert await delete_definition(session, row.id)
                else:
                    async with session_scope(engine) as session:
                        await recover_finite(session, fire + timedelta(minutes=1))
                async with session_scope(engine) as session:
                    assert await known_deleted(session, row.id)
                return True

            failures = 2

            async def publish(event):
                nonlocal failures
                if event.type.endswith(".completed"):
                    published.append(event)
                    if failures:
                        failures -= 1
                        raise OSError("terminal publication failed")

            executor = Executor(by_key=by_key, entrypoint=target, deleted=deleted,
                                claim=claim_run, record=record, publish=publish)
            for expected in ("nak", "nak", "ack", "ack"):
                msg = AsyncMock(data=command.model_dump_json().encode())
                await executor.handle_message(msg)
                getattr(msg, expected).assert_awaited_once()
            assert len(published) == 4
            assert len({event.id for event in published}) == 1
            async with session_scope(engine) as session:
                assert len(await list_invocations(session, row.id, 20)) == 1
            stale = build_candybar_invoke(candybar_id=row.id, name=row.name, trigger="manual")
            msg = AsyncMock(data=stale.model_dump_json().encode())
            await executor.handle_message(msg)
            msg.ack.assert_awaited_once()
            assert len(published) == 4
        finally:
            await engine.dispose()

    asyncio.run(scenario())


def test_cron_snapshot_backlog_survives_variant_edit(finite_db, monkeypatch):
    from unittest.mock import AsyncMock

    from candybar.dispatcher.schedule import SkipSet
    from candybar.dispatcher.worker import Dispatcher
    from candybar.events.builders import build_tick_fired
    from candybar.executor.worker import Executor
    from candybar.registry.finite import pending_context, publish_invoke
    from candybar.registry.store import (
        get_fire_context,
        get_run_target,
        invocation_by_key,
        list_schedules,
    )

    monkeypatch.setenv("CANDYBAR_CGROUP_ROOT", "")

    async def scenario():
        engine = create_registry_engine(finite_db)
        old = datetime.now(UTC).replace(second=0, microsecond=0)
        commands = []
        events = []
        try:
            async with session_scope(engine) as session:
                cron = await insert_candybar(session, CandybarManifest(
                    name="cron-switch", schedule=f"{old.minute} {old.hour} * * *", entrypoint="/bin/true",
                ))
                later = await insert_candybar(session, CandybarManifest(
                    name="cron-coalesce", schedule="* * * * *", entrypoint="/bin/true",
                ))

            async def schedules():
                async with session_scope(engine) as session:
                    return await list_schedules(session)

            async def publish_snapshot(command, entry):
                commands.append(command)
                await publish_invoke(lambda: session_scope(engine), AsyncMock(), command,
                                     finite=entry.dates is not None, schedule=entry.schedule,
                                     timezone=entry.timezone)

            dispatcher = Dispatcher(schedules, AsyncMock(), publish_invoke=publish_snapshot)
            assert await dispatcher.dispatch(build_tick_fired(old)) == 2
            async with session_scope(engine) as session:
                for row in (cron, later):
                    active = await lock_definition(session, row.id)
                    assert active is not None
                    await update_candybar(session, active, {
                        "dates": [future_minute().replace(tzinfo=None).isoformat(timespec="minutes")],
                    })

            async def by_key(key):
                async with session_scope(engine) as session:
                    return await invocation_by_key(session, key)

            async def target(identity):
                async with session_scope(engine) as session:
                    return await get_run_target(session, identity)

            async def context(identity):
                async with session_scope(engine) as session:
                    return await get_fire_context(session, identity)

            async def reserved(key):
                async with session_scope(engine) as session:
                    return await pending_context(session, key)

            async def claim_run(run):
                async with session_scope(engine) as session:
                    await claim_invocation(session, run)
                return True

            async def record(run):
                async with session_scope(engine) as session:
                    await record_terminal_invocation(session, run)
                return True

            async def publish(event):
                events.append(event)

            async def settle(identity, fire, reason, key):
                async with session_scope(engine) as session:
                    await release_invoke(session, identity, key)

            executor = Executor(by_key=by_key, entrypoint=target, claim=claim_run, record=record,
                                publish=publish, fire_context=context, reserved_context=reserved,
                                skip_set=AsyncMock(return_value=SkipSet()), settle_skip=settle,
                                now=lambda: old + timedelta(minutes=1))
            for command in commands:
                message = AsyncMock(data=command.model_dump_json().encode())
                await executor.handle_message(message)
                message.ack.assert_awaited_once()
            async with session_scope(engine) as session:
                assert len(await list_invocations(session, cron.id, 20)) == 1
                assert not await list_invocations(session, later.id, 20)
            assert any(event.type.endswith(".completed") and event.data.candybar_id == cron.id for event in events)
            assert any(event.type.endswith(".skipped") and event.data.candybar_id == later.id for event in events)
        finally:
            await engine.dispose()

    asyncio.run(scenario())


@pytest.mark.parametrize("variant,scenario", [
    ("finite", "retry"), ("finite", "cross"), ("finite", "on_time"), ("finite", "race"),
    ("finite-switch", "retry"), ("cron", "retry"), ("manual", "retry"),
])
def test_pending_spawn_deadline_and_recovery(finite_db, tmp_path, monkeypatch, variant, scenario):
    from unittest.mock import AsyncMock

    from candybar.dispatcher.schedule import SkipSet
    from candybar.events.builders import build_candybar_invoke
    from candybar.executor.worker import Executor
    from candybar.registry import store
    from candybar.registry.finite import pending_context
    from candybar.registry.store import (
        fence_invocation_spawn,
        get_run_target,
        invocation_by_key,
    )

    monkeypatch.setenv("CANDYBAR_CGROUP_ROOT", "")
    monkeypatch.setenv("CANDYBAR_WORK_ROOT", str(tmp_path / "work"))

    async def run():
        engine = create_registry_engine(finite_db)
        fire = future_minute()
        clock = [fire - timedelta(minutes=1)]
        effect = tmp_path / "effect"
        script = tmp_path / "run.sh"
        script.write_text(f"#!/bin/sh\nprintf ran >> '{effect}'\n")
        script.chmod(0o700)

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return clock[0].astimezone(tz) if tz else clock[0].replace(tzinfo=None)

        monkeypatch.setattr(store, "datetime", Clock)
        try:
            async with session_scope(engine) as session:
                if variant in ("finite", "finite-switch"):
                    row = await register(session, [fire])
                else:
                    row = await insert_candybar(session, CandybarManifest(
                        name=variant, schedule="* * * * *", entrypoint=str(script),
                    ))
                row.entrypoint = str(script)
                cmd = build_candybar_invoke(
                    candybar_id=row.id, name=row.name,
                    trigger="manual" if variant == "manual" else "scheduled",
                    tick_id=None if variant == "manual" else f"tick:{int(fire.timestamp()) // 60}",
                )
                await reserve_invoke(session, cmd, finite=variant.startswith("finite"))
            clock[0] = fire

            async def by_key(key):
                async with session_scope(engine) as session:
                    return await invocation_by_key(session, key)

            async def target(identity):
                async with session_scope(engine) as session:
                    return await get_run_target(session, identity)

            async def claim_run(claim):
                async with session_scope(engine) as session:
                    await claim_invocation(session, claim)
                return True

            async def fence(key):
                async with session_scope(engine) as session:
                    return await fence_invocation_spawn(session, key)

            async def record(rec):
                async with session_scope(engine) as session:
                    await record_terminal_invocation(session, rec)
                return True

            async def reserved(key):
                async with session_scope(engine) as session:
                    return await pending_context(session, key)

            events = []
            fail_first = scenario == "retry"

            async def publish(event):
                nonlocal fail_first
                events.append(event)
                if event.type.endswith(".invoked"):
                    if scenario == "race":
                        clock[0] = fire + timedelta(minutes=2)
                        results = await asyncio.gather(fence(cmd.idempotency_key), fence(cmd.idempotency_key))
                        assert sorted(results, key=str) == [False, "missed"]
                    if fail_first:
                        fail_first = False
                        raise OSError("invoked publication interrupted")
                    if scenario == "cross":
                        clock[0] = fire + timedelta(minutes=2)

            executor = Executor(
                by_key=by_key, entrypoint=target, claim=claim_run, fence_spawn=fence,
                record=record, publish=publish, now=lambda: clock[0],
                fire_context=AsyncMock(return_value=None), skip_set=AsyncMock(return_value=SkipSet()),
                reserved_context=reserved,
            )
            first = AsyncMock(data=cmd.model_dump_json().encode())
            await executor.handle_message(first)
            if scenario == "retry":
                first.nak.assert_awaited_once()
                pending = await by_key(cmd.idempotency_key)
                assert pending.launch_state == "pending" and pending.result is None
                assert not effect.exists()
                if variant == "finite-switch":
                    async with session_scope(engine) as session:
                        active = await lock_definition(session, row.id)
                        assert active is not None
                        await update_candybar(session, active, {"schedule": "* * * * *"})
                clock[0] = fire + timedelta(minutes=2)
                # An aborted fence must leave the pending claim and occurrence intact.
                if variant.startswith("finite"):
                    with pytest.raises(RuntimeError):
                        async with session_scope(engine) as session:
                            assert await fence_invocation_spawn(session, cmd.idempotency_key) == "missed"
                            raise RuntimeError("rollback")
                    assert (await by_key(cmd.idempotency_key)).result is None
                retry = AsyncMock(data=cmd.model_dump_json().encode())
                await executor.handle_message(retry)
                retry.ack.assert_awaited_once()
            else:
                first.ack.assert_awaited_once()

            result = await by_key(cmd.idempotency_key)
            late_finite = variant.startswith("finite") and scenario != "on_time"
            if late_finite:
                assert not effect.exists()
                assert result.launch_state == "missed" and result.result == "fail"
                async with session_scope(engine) as session:
                    ledger = await occurrences(session, row.id)
                    assert len(ledger) == 1 and ledger[0].disposition == "missed"
                    assert ledger[0].invocation_id == result.id and ledger[0].settled_at is not None
                    if variant == "finite":
                        await recover_finite(session, clock[0])
                if variant == "finite":
                    async with session_scope(engine) as session:
                        assert await known_deleted(session, row.id)
            else:
                assert effect.read_text() == "ran"
                assert result.launch_state == "started" and result.result == "success"
            duplicate = AsyncMock(data=cmd.model_dump_json().encode())
            await executor.handle_message(duplicate)
            duplicate.ack.assert_awaited_once()
            assert not effect.exists() if late_finite else effect.read_text() == "ran"
            terminal = [e for e in events if e.type.endswith((".completed", ".failed"))]
            assert len(terminal) == 2 and terminal[0].id == terminal[1].id
        finally:
            await engine.dispose()

    asyncio.run(run())


def test_resume_and_operator_skips_settle_durably_before_next_tick(finite_db):
    from fastapi.testclient import TestClient

    from candybar.api.app import create_app

    async def ignore(_event):
        pass

    class Sink:
        publish = staticmethod(ignore)

    engine = create_registry_engine(finite_db)
    first = future_minute()

    async def setup():
        async with session_scope(engine) as session:
            paused = await register(session, [first], enabled=False, name="paused")
            skipped = await register(session, [first, first + timedelta(minutes=1)], name="skipped")
        return paused.id, skipped.id

    paused, skipped = asyncio.run(setup())
    app = create_app(session_factory=lambda: session_scope(engine), sink=Sink(),
                     now=lambda: first + timedelta(minutes=3))
    try:
        with TestClient(app) as client:
            assert client.post(f"/candybars/{paused}/enabled", json={"enabled": True}).status_code == 200
            assert client.post(f"/candybars/{skipped}/skip", json={"fireTime": first.isoformat()}).status_code == 200
            assert client.post(f"/candybars/{skipped}/skip-rest-of-day",
                               json={"date": first.date().isoformat()}).status_code == 200

        async def check():
            async with session_scope(engine) as session:
                assert [o.disposition for o in await occurrences(session, paused)] == ["missed"]
                assert [o.disposition for o in await occurrences(session, skipped)] == ["occurrence", "rest_of_day"]
                assert await session.get(Candybar, paused) is not None
                assert await session.get(Candybar, skipped) is not None
                await recover_finite(session, first + timedelta(minutes=4))
            async with session_scope(engine) as session:
                assert await known_deleted(session, paused)
                assert await known_deleted(session, skipped)

        asyncio.run(check())
    finally:
        asyncio.run(engine.dispose())


@pytest.mark.skipif(os.environ.get("CANDYBAR_TEST_NATS") != "1", reason="disposable NATS required")
def test_lost_puback_retry_after_receipt(finite_db, monkeypatch):
    import nats

    from candybar.api.app import create_app
    from candybar.bus import NatsEventSink
    from candybar.registry.finite import publish_pending_invokes
    from candybar.registry.models import PendingInvocation

    engine = create_registry_engine(finite_db)
    monkeypatch.setenv("CANDYBAR_CGROUP_ROOT", "")

    async def scenario():
        from unittest.mock import AsyncMock

        from candybar.executor.worker import Executor
        from candybar.registry.store import get_run_target, invocation_by_key

        nc = await nats.connect(os.environ["NATS_URL"])
        js = nc.jetstream()
        await js.add_stream(name="CAND51_COMMANDS", subjects=["bloodbank.cmd.cron.candybar.invoke"])
        sink = NatsEventSink(nc)
        accepted = []

        async def lost_ack(event):
            await sink.publish(event)
            accepted.append(event)
            raise TimeoutError("broker accepted but response lost")

        try:
            async with session_scope(engine) as session:
                row = await insert_candybar(session, CandybarManifest(
                    name="lost-ack-real", schedule="* * * * *", entrypoint="/bin/true",
                ))
            app = create_app(session_factory=lambda: session_scope(engine),
                             sink=type("Sink", (), {"publish": staticmethod(lost_ack)})())
            invoke = next(route.endpoint for route in app.routes if route.path == "/candybars/{candybar_id}/invoke")
            delete = next(route.endpoint for route in app.routes if route.path == "/candybars/{candybar_id}"
                          and "DELETE" in route.methods)
            response = await invoke(row.id)
            assert response.status_code == 503
            body = __import__("json").loads(response.body)
            assert body["commandId"] == str(accepted[0].command_id)
            assert body["idempotencyKey"] == accepted[0].idempotency_key
            assert (await delete(row.id)).status_code == 409
            stored = await js.get_last_msg("CAND51_COMMANDS", "bloodbank.cmd.cron.candybar.invoke")
            assert stored.headers["Nats-Msg-Id"] == str(accepted[0].id)
            async with session_scope(engine) as session:
                pending = await session.get(PendingInvocation, accepted[0].idempotency_key)
                assert pending is not None and pending.published_at is None
            assert await publish_pending_invokes(lambda: session_scope(engine), sink.publish) == 1
            assert (await js.stream_info("CAND51_COMMANDS")).state.messages == 1
            assert await publish_pending_invokes(lambda: session_scope(engine), sink.publish) == 0

            async def by_key(key):
                async with session_scope(engine) as session:
                    return await invocation_by_key(session, key)

            async def entrypoint(identity):
                async with session_scope(engine) as session:
                    return await get_run_target(session, identity)

            async def claim_run(run):
                async with session_scope(engine) as session:
                    await claim_invocation(session, run)
                return True

            async def record(run):
                async with session_scope(engine) as session:
                    await record_terminal_invocation(session, run)
                return True

            executor = Executor(by_key=by_key, entrypoint=entrypoint, claim=claim_run,
                                record=record, publish=AsyncMock())
            message = AsyncMock(data=stored.data)
            await executor.handle_message(message)
            message.ack.assert_awaited_once()
            async with session_scope(engine) as session:
                assert (await session.get(PendingInvocation, accepted[0].idempotency_key)).resolved_at is not None
                history = await list_invocations(session, row.id, 20)
                assert len(history) == 1 and history[0].result == "success"
                assert await delete_definition(session, row.id)
        finally:
            await js.delete_stream("CAND51_COMMANDS")
            await nc.close()
            await engine.dispose()

    asyncio.run(scenario())


@pytest.mark.skipif(os.environ.get("CANDYBAR_TEST_NATS") != "1", reason="disposable NATS required")
def test_finite_variant_provenance_and_cron_manual_controls(finite_db, monkeypatch):
    import nats
    from sqlalchemy import update

    from candybar.bus import NatsEventSink
    from candybar.events.builders import build_candybar_invoke
    from candybar.executor.worker import Executor
    from candybar.registry.finite import pending_is_finite, publish_invoke
    from candybar.registry.models import CandybarOccurrence, PendingInvocation
    from candybar.registry.store import get_run_target, invocation_by_key

    monkeypatch.setenv("CANDYBAR_CGROUP_ROOT", "")

    async def scenario():
        from unittest.mock import AsyncMock

        engine = create_registry_engine(finite_db)
        nc = await nats.connect(os.environ["NATS_URL"])
        js = nc.jetstream()
        await js.add_stream(name="CAND51_VARIANTS", subjects=["bloodbank.cmd.cron.candybar.invoke"])
        sink = NatsEventSink(nc)
        factory = lambda: session_scope(engine)
        now = datetime.now(UTC).replace(second=0, microsecond=0)
        old = now - timedelta(minutes=1)
        try:
            async with session_scope(engine) as session:
                late = await register(session, [future_minute()], name="late-finite")
                current = await register(session, [future_minute()], name="current-finite")
                cron = await insert_candybar(session, CandybarManifest(
                    name="cron-control", schedule="* * * * *", entrypoint="/bin/true",
                ))
                for row, fire in ((late, old), (current, now)):
                    await session.execute(update(CandybarOccurrence).where(
                        CandybarOccurrence.candybar_id == row.id,
                    ).values(fire_time=fire))
                    row.dates = [fire.replace(tzinfo=None).isoformat(timespec="minutes")]
            commands = [
                build_candybar_invoke(candybar_id=row.id, name=row.name, trigger="scheduled",
                                      tick_id=f"tick:{int(fire.timestamp()) // 60}")
                for row, fire in ((late, old), (current, now), (cron, old))
            ]
            commands.append(build_candybar_invoke(candybar_id=cron.id, name=cron.name, trigger="manual"))
            for command in commands:
                assert await publish_invoke(factory, sink.publish, command)
            async with session_scope(engine) as session:
                active = await lock_definition(session, late.id)
                await update_candybar(session, active, {"schedule": "* * * * *"})
                assert await pending_is_finite(session, commands[0].idempotency_key) is True
                assert await pending_is_finite(session, commands[2].idempotency_key) is False

            async def by_key(key):
                async with session_scope(engine) as session:
                    return await invocation_by_key(session, key)

            async def entrypoint(identity):
                async with session_scope(engine) as session:
                    return await get_run_target(session, identity)

            async def claim_run(run):
                async with session_scope(engine) as session:
                    await claim_invocation(session, run)
                return True

            async def record(run):
                async with session_scope(engine) as session:
                    await record_terminal_invocation(session, run)
                return True

            async def settle_skip(identity, fire, reason, key):
                async with session_scope(engine) as session:
                    row = await lock_definition(session, identity)
                    finite = await pending_is_finite(session, key)
                    if row and row.enabled and fire and finite:
                        await settle_occurrence(session, identity, fire, reason)
                    await release_invoke(session, identity, key, locked=True)

            facts = AsyncMock()
            executor = Executor(by_key=by_key, entrypoint=entrypoint, claim=claim_run,
                                record=record, publish=facts, settle_skip=settle_skip)
            subscription = await js.pull_subscribe("bloodbank.cmd.cron.candybar.invoke", stream="CAND51_VARIANTS")
            messages = await subscription.fetch(4, timeout=5)
            for message in messages:
                await executor.handle_message(message)
            replay = AsyncMock(data=commands[0].model_dump_json().encode())
            await executor.handle_message(replay)
            replay.ack.assert_awaited_once()
            async with session_scope(engine) as session:
                assert not await list_invocations(session, late.id, 20)
                assert (await occurrences(session, late.id))[0].disposition == "finite_unavailable"
                assert len(await list_invocations(session, current.id, 20)) == 1
                assert len(await list_invocations(session, cron.id, 20)) == 2
                assert (await occurrences(session, current.id))[0].disposition == "success"
                assert not list(await session.scalars(select(PendingInvocation).where(
                    PendingInvocation.resolved_at.is_(None),
                )))
        finally:
            await js.delete_stream("CAND51_VARIANTS")
            await nc.close()
            await engine.dispose()

    asyncio.run(scenario())
