"""Suite-wide test defaults.

GPU metering (Story 3.2) samples the host's real `nvidia-smi pmon` by default.
The unit suite must be deterministic on GPU and GPU-less hosts alike, so the
process-default sampler is off unless the environment says otherwise.
tests/test_gpu.py drives its own samplers, using a fake pmon or the real one
behind CANDYBAR_TEST_GPU=1.
"""

from __future__ import annotations

import os

os.environ.setdefault("CANDYBAR_NVIDIA_SMI", "")
# Story 7.2 (AD-17): the host executor serves /metrics on a real port and
# refuses to consume on an alembic-head mismatch. Neither belongs in the unit
# suite by default: no port contention, no database to compare against.
# tests/test_executor_host.py drives both explicitly.
os.environ.setdefault("CANDYBAR_EXECUTOR_METRICS_PORT", "")
os.environ.setdefault("CANDYBAR_SCHEMA_GUARD", "off")
# The steward's checkout lookup scans the real ~/docker, ~/.agents, ... by
# default; the unit suite looks only where a test points it (empty: none).
os.environ.setdefault("CANDYBAR_CHECKOUT_ROOTS", "")


# The API's cost reads (`list_costs`, `get_cost`, `refresh_costs`) and the skip
# read behind `nextFire` (`list_skips`) are SQL, and most API unit tests drive
# the routes over an in-memory registry whose "session" is a stand-in object.
# Against a stand-in there is no table: every candybar is simply not aggregated
# yet and has no skips. Live-Postgres tests hand the routes a real AsyncSession
# and get the real functions; a test about skips patches its own.
import pytest


@pytest.fixture(autouse=True)
def _stores_without_a_database(monkeypatch: pytest.MonkeyPatch) -> None:
    from sqlalchemy.ext.asyncio import AsyncSession

    import candybar.api.app as app_module

    names = ("list_costs", "get_cost", "refresh_costs", "list_skips")
    real = {name: getattr(app_module, name) for name in names}

    async def list_costs(session):
        return await real["list_costs"](session) if isinstance(session, AsyncSession) else {}

    async def get_cost(session, candybar_id):
        if isinstance(session, AsyncSession):
            return await real["get_cost"](session, candybar_id)
        return None

    async def refresh_costs(session, candybar_id=None, **kwargs):
        if isinstance(session, AsyncSession):
            return await real["refresh_costs"](session, candybar_id, **kwargs)
        return 0

    async def list_skips(session, *window):
        return await real["list_skips"](session, *window) if isinstance(session, AsyncSession) else []

    monkeypatch.setattr(app_module, "list_skips", list_skips)
    monkeypatch.setattr(app_module, "list_costs", list_costs)
    monkeypatch.setattr(app_module, "get_cost", get_cost)
    monkeypatch.setattr(app_module, "refresh_costs", refresh_costs)


@pytest.fixture(autouse=True)
def _cwd_outside_the_checkout(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> None:
    # The checkout carries its own .candybars/ desk, so `candybar ls` run from the repo root is
    # project-scoped and hides the fake registry rows the CLI tests list. Run every test from an
    # empty directory; tests that need the repo pass absolute paths.
    monkeypatch.chdir(tmp_path_factory.mktemp("cwd"))


@pytest.fixture(autouse=True)
def _finite_lifecycle_test_doubles(monkeypatch):
    """Memory API rigs have no SQL; lifecycle integration uses real AsyncSessions."""
    from sqlalchemy.ext.asyncio import AsyncSession

    import candybar.api.app as api
    from candybar.api import stream
    from candybar.steward import worker as steward

    real_publish = api.publish_invoke
    real_deleted = stream.known_deleted

    async def publish(factory, sink, command):
        async with factory() as session:
            is_sql = isinstance(session, AsyncSession)
        if is_sql:
            return await real_publish(factory, sink, command)
        await sink(command)
        return True

    async def deleted(session, identity):
        return await real_deleted(session, identity) if isinstance(session, AsyncSession) else False

    monkeypatch.setattr(api, "publish_invoke", publish)
    monkeypatch.setattr(stream, "known_deleted", deleted)
    monkeypatch.setattr(api, "known_deleted", deleted)
    monkeypatch.setattr(steward, "known_deleted", deleted)
