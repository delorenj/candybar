"""CAND-65 admission checks against a private, disposable PostgreSQL 17.

Run with the main checkout's src on PYTHONPATH. This suite never reads the
operator's DATABASE_URL: its migration environment is replaced with the URL
of the container it created, and its registry engine receives that URL directly.
"""
from __future__ import annotations

import asyncio
import os
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from candybar.registry import CandybarManifest, insert_candybar, store
from candybar.registry.models import Candybar, Invocation
from candybar.registry.store import (
    DuplicateInvocationError,
    InvocationClaim,
    TerminalInvocation,
    claim_invocation,
    create_registry_engine,
    record_terminal_invocation,
    session_scope,
)

MAIN = Path(__file__).resolve().parents[1]

pytestmark = pytest.mark.skipif(
    os.environ.get('CANDYBAR_TEST_DISPOSABLE_PG') != '1',
    reason='requires explicit opt-in to a private disposable Docker PostgreSQL',
)


@pytest.fixture(scope='module')
def disposable_pg():
    """Create and destroy only our uniquely named container, never a user DB."""
    assert Path(store.__file__).resolve() == MAIN / 'src/candybar/registry/store.py'
    name = f'cand65-test-{uuid4().hex}'
    container = None
    try:
        container = subprocess.check_output(
            ['docker', 'run', '-d', '--rm', '--name', name,
             '-e', 'POSTGRES_HOST_AUTH_METHOD=trust', '-e', 'POSTGRES_DB=cand65_test',
             '-p', '127.0.0.1::5432', 'postgres:17'], text=True,
        ).strip()
        assert len(container) == 64
        for _ in range(100):
            ready = subprocess.run(
                ['docker', 'exec', container, 'pg_isready', '-h', '127.0.0.1', '-U', 'postgres', '-d', 'cand65_test'],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
            )
            if ready.returncode == 0:
                break
            time.sleep(0.1)
        else:
            pytest.fail('disposable PostgreSQL did not start')
        binding = subprocess.check_output(
            ['docker', 'port', container, '5432/tcp'], text=True,
        ).strip()
        host, port = binding.rsplit(':', 1)
        assert host == '127.0.0.1' and port.isdecimal()
        url = f'postgresql://postgres@127.0.0.1:{port}/cand65_test'
        # Both explicit markers are created here, not inherited from the environment.
        yield {'disposable': True, 'url': url, 'container': container}
    finally:
        if container:
            subprocess.run(['docker', 'rm', '-f', '-v', container], check=True, capture_output=True)


@pytest.fixture(scope='module')
def pg_url(disposable_pg):
    import os

    assert disposable_pg['disposable'] is True
    url = disposable_pg['url']
    assert url.startswith('postgresql://postgres@127.0.0.1:')
    assert url.endswith('/cand65_test') and '@127.0.0.1:' in url
    # Alembic env.py reads DATABASE_URL instead of its configured URL.
    old = os.environ.get('DATABASE_URL')
    os.environ['DATABASE_URL'] = url
    try:
        cfg = Config(str(MAIN / 'deploy/alembic.ini'))
        cfg.set_main_option('script_location', str(MAIN / 'deploy/alembic'))
        command.upgrade(cfg, 'head')
    finally:
        if old is None:
            os.environ.pop('DATABASE_URL', None)
        else:
            os.environ['DATABASE_URL'] = old
    return url


def make_claim(job, key=None, *, captured=None):
    return InvocationClaim(
        invocation_id=uuid4(), candybar_id=job, trigger='manual', tick_id=None,
        idempotency_key=key or uuid4().hex, started_at=datetime.now(UTC),
        project_captured=captured,
    )


async def register(engine):
    job = uuid4()
    manifest = CandybarManifest.model_validate({
        'name': f'cand65-{job.hex}', 'schedule': '* * * * *', 'entrypoint': '/bin/true',
    })
    async with session_scope(engine) as session:
        await insert_candybar(session, manifest, candybar_id=job)
    return job


async def claim(engine, item):
    async with session_scope(engine) as session:
        await claim_invocation(session, item)


async def snapshot(engine, job):
    async with session_scope(engine) as session:
        counters = (await session.execute(select(
            Candybar.total_invoked, Candybar.total_successful,
        ).where(Candybar.id == job))).one()
        rows = (await session.scalars(select(Invocation).where(Invocation.candybar_id == job))).all()
        return tuple(counters), [(r.idempotency_key, r.result, r.launch_state) for r in rows]


def test_distinct_concurrent_claims_serialize_and_rollback_counter(pg_url):
    async def scenario():
        engine = create_registry_engine(pg_url)
        try:
            job, other = await register(engine), await register(engine)
            first, second, independent = make_claim(job), make_claim(job), make_claim(other)
            locked, release, contender_ready = asyncio.Event(), asyncio.Event(), asyncio.Event()
            pids = {}

            async def winner():
                async with session_scope(engine) as session:
                    pids['winner'] = await session.scalar(text('select pg_backend_pid()'))
                    await claim_invocation(session, first)
                    locked.set()
                    await asyncio.wait_for(release.wait(), 5)

            async def contender():
                await locked.wait()
                with pytest.raises(DuplicateInvocationError):
                    async with session_scope(engine) as session:
                        pids['contender'] = await session.scalar(text('select pg_backend_pid()'))
                        contender_ready.set()
                        await claim_invocation(session, second)

            winning_task = asyncio.create_task(winner())
            losing_task = None
            try:
                await asyncio.wait_for(locked.wait(), 5)
                losing_task = asyncio.create_task(contender())
                # Another registration remains writable while the first row is locked.
                await asyncio.wait_for(claim(engine, independent), 5)
                await asyncio.wait_for(contender_ready.wait(), 5)
                async with engine.connect() as observer:
                    for _ in range(100):
                        blockers = await observer.scalar(
                            text('select pg_blocking_pids(:pid)'), {'pid': pids['contender']},
                        )
                        if pids['winner'] in blockers:
                            break
                        await asyncio.sleep(0.02)
                    else:
                        pytest.fail('contender did not block on the winning transaction')
                assert not losing_task.done()
            finally:
                release.set()
                await asyncio.wait_for(winning_task, 5)
            await asyncio.wait_for(losing_task, 5)
            assert await snapshot(engine, job) == ((1, 0), [(first.idempotency_key, None, None)])
            assert await snapshot(engine, other) == ((1, 0), [(independent.idempotency_key, None, None)])
        finally:
            await engine.dispose()
    asyncio.run(scenario())


@pytest.mark.parametrize('state', [None, 'pending', 'started'], ids=['legacy', 'pending', 'started'])
def test_unresolved_states_block_and_terminal_permits_next(pg_url, state):
    async def scenario():
        engine = create_registry_engine(pg_url)
        try:
            job = await register(engine)
            first = make_claim(job, captured=state is not None or None)
            await claim(engine, first)
            if state == 'started':
                async with session_scope(engine) as session:
                    await session.execute(update(Invocation).where(Invocation.id == first.invocation_id)
                                          .values(launch_state='started'))
            with pytest.raises(DuplicateInvocationError):
                await claim(engine, make_claim(job))
            assert await snapshot(engine, job) == ((1, 0), [(first.idempotency_key, None, state)])
            now = datetime.now(UTC)
            async with session_scope(engine) as session:
                await record_terminal_invocation(session, TerminalInvocation(
                    invocation_id=first.invocation_id, candybar_id=job, trigger=first.trigger,
                    tick_id=None, idempotency_key=first.idempotency_key, result='success',
                    exit_code=0, runtime_ms=1, error_message=None, stderr_tail=None,
                    token_spend=0, cost_usd=None, started_at=first.started_at, finished_at=now,
                ))
            second = make_claim(job)
            await claim(engine, second)
            counters, rows = await snapshot(engine, job)
            assert counters == (2, 1)
            assert set(rows) == {(first.idempotency_key, 'success', state),
                                 (second.idempotency_key, None, None)}
        finally:
            await engine.dispose()
    asyncio.run(scenario())


@pytest.mark.parametrize('state', [None, 'started'], ids=['legacy', 'started'])
def test_previous_executor_claim_stays_unknown_without_blocking_the_job(pg_url, state):
    async def scenario():
        engine = create_registry_engine(pg_url)
        try:
            job = await register(engine)
            orphan = make_claim(job, captured=state is not None or None)
            await claim(engine, orphan)
            if state == 'started':
                async with session_scope(engine) as session:
                    await session.execute(update(Invocation).where(Invocation.id == orphan.invocation_id)
                                          .values(launch_state='started'))
            boot = datetime.now(UTC)
            fresh = make_claim(job)
            async with session_scope(engine) as session:
                await claim_invocation(session, fresh, blocking_since=boot)
            # The running executor's own unresolved claim still blocks.
            with pytest.raises(DuplicateInvocationError):
                async with session_scope(engine) as session:
                    await claim_invocation(session, make_claim(job), blocking_since=boot)
            counters, rows = await snapshot(engine, job)
            assert counters == (2, 0)
            assert set(rows) == {(orphan.idempotency_key, None, state),
                                 (fresh.idempotency_key, None, None)}
        finally:
            await engine.dispose()
    asyncio.run(scenario())


def test_connection_loss_after_commit_keeps_claim_blocking(pg_url):
    async def scenario():
        engine = create_registry_engine(pg_url)
        try:
            job = await register(engine)
            first = make_claim(job)
            async with (
                engine.connect() as connection,
                AsyncSession(bind=connection, expire_on_commit=False) as session,
            ):
                pid = await session.scalar(text('select pg_backend_pid()'))
                await claim_invocation(session, first)
                await session.commit()
                async with engine.begin() as killer:
                    assert await killer.scalar(text('select pg_terminate_backend(:pid)'), {'pid': pid})
                with pytest.raises(DBAPIError):
                    await connection.execute(text('select 1'))
            with pytest.raises(DuplicateInvocationError):
                await claim(engine, make_claim(job))
            assert await snapshot(engine, job) == ((1, 0), [(first.idempotency_key, None, None)])
        finally:
            await engine.dispose()
    asyncio.run(scenario())
