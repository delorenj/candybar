"""CAND-51 pure schedule, representation, and canonical semantic regressions."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from typer.testing import CliRunner

from candybar.api.app import RegisterRequest, UpdateRequest
from candybar.api.schedule import WindowCandybar, next_row, window_rows
from candybar.cli.main import app
from candybar.dispatcher.schedule import (
    SkipSet,
    fires_between,
    matches_tick,
    next_fire,
    previous_fire,
)
from candybar.events.builders import build_candybar_created, build_candybar_deleted
from candybar.events.parse import parse_envelope
from candybar.project import drift
from candybar.registry.manifest import CandybarManifest
from candybar.schedules import ScheduleStrategy, require_future, resolve_dates


def at(day=1, hour=12, minute=0):
    return datetime(2099, 1, day, hour, minute, tzinfo=UTC)


@pytest.mark.parametrize("dates,zone", [
    ([], "UTC"),
    (["2099-01-01"], "UTC"),
    (["2099-01-01T12:00Z"], "UTC"),
    (["2099-01-01T12:00+00:00"], "UTC"),
    (["2099-01-01T12:00:01"], "UTC"),
    (["2099-01-01T12:00:00.0"], "UTC"),
    (["2099-02-30T12:00"], "UTC"),
    (["2099-01-01T12:00", "2099-01-01T12:00:00"], "UTC"),
    (["2027-03-14T02:30"], "America/New_York"),  # spring gap
    (["2027-11-07T01:30"], "America/New_York"),  # autumn fold
    (["2099-01-01T12:00"], "not/a-zone"),
    (["2099-01-01T12:00"], "posixrules"),
])
def test_exact_dates_reject_invalid_or_ambiguous(dates, zone):
    with pytest.raises(ValueError):
        resolve_dates(dates, zone)


def test_dates_resolve_sorted_without_inventing_cron():
    strategy = ScheduleStrategy(dates=("2099-01-02T07:00:00", "2099-01-01T07:00"),
                                timezone="America/New_York")
    assert strategy.instants == (at(), at(2))
    assert strategy.wire() == {
        "dates": ["2099-01-02T07:00:00", "2099-01-01T07:00"],
        "timezone": "America/New_York",
    }
    assert strategy.display().startswith("2099-")
    require_future(strategy.instants, at() - timedelta(minutes=1))
    with pytest.raises(ValueError):
        require_future(strategy.instants, at() + timedelta(minutes=1))


@pytest.mark.parametrize("variant", [
    {}, {"schedule": None}, {"dates": None},
    {"schedule": "* * * * *", "dates": ["2099-01-01T12:00"]},
])
def test_manifest_and_api_union_refuse_invalid(variant):
    raw = {"name": "finite", "entrypoint": "/bin/true", **variant}
    with pytest.raises(ValueError):
        CandybarManifest.model_validate(raw)
    with pytest.raises(ValueError):
        RegisterRequest.model_validate(raw).to_manifest()


def test_manifest_roundtrip_api_requests_and_variant_drift():
    manifest = CandybarManifest(name="finite", dates=["2099-01-01T12:00"], entrypoint="/bin/true")
    assert "schedule" not in manifest.model_dump()
    assert CandybarManifest.model_validate(manifest.model_dump()) == manifest
    assert RegisterRequest.model_validate(manifest.model_dump()).to_manifest() == manifest
    assert drift(manifest, {"schedule": "* * * * *"}) == {"dates": ["2099-01-01T12:00"]}
    cron = CandybarManifest(name="finite", schedule="0 * * * *", entrypoint="/bin/true")
    assert drift(cron, {"dates": ["2099-01-01T12:00"]}) == {"schedule": "0 * * * *"}
    for field in ("schedule", "dates"):
        with pytest.raises(ValueError):
            UpdateRequest.model_validate({field: None})


def test_one_strategy_for_matching_skip_previous_window_next():
    strategy = ScheduleStrategy(dates=("2099-01-01T12:00", "2099-01-02T12:00"))
    skips = SkipSet(occurrences=frozenset({at()}))
    assert matches_tick(strategy, at())
    assert list(fires_between(strategy, at(), at(3), skips=skips)) == [at(2)]
    assert next_fire(strategy, at(), skips=skips) == at(2)
    assert previous_fire(strategy, at(3), skips=skips) == at(2)
    assert strategy.next(at(3)) is None
    row = WindowCandybar.of(SimpleNamespace(
        id=uuid4(), name="finite", schedule=None, dates=list(strategy.dates),
        timezone="UTC", noise=False, enabled=True, created_at=at() - timedelta(days=1),
    ))
    now = at() - timedelta(minutes=1)
    window = window_rows([row], at(), at(3), now=now, skips={})
    assert [r.fire_time for r in window] == list(strategy.instants)
    body = next_row([row], now=now, skips={}).to_json()
    assert body == window[0].to_json()
    assert "schedule" not in body and body["dates"] == list(strategy.dates)
    assert body["timezone"] == "UTC"


def test_registration_revisions_and_deleted_semantics_are_closed():
    identity = uuid4()
    cron = build_candybar_created(candybar_id=identity, name="finite", description="",
                                  tags=[], schedule="* * * * *").model_dump(mode="json")
    assert cron["data"]["schema_version"] == 1 and "dates" not in cron["data"]
    finite = build_candybar_created(candybar_id=identity, name="finite", description="", tags=[],
                                    dates=["2099-01-01T12:00"]).model_dump(mode="json")
    assert finite["data"]["schema_version"] == 2 and "schedule" not in finite["data"]
    assert parse_envelope(finite).model_dump(mode="json") == finite
    deleted = build_candybar_deleted(candybar_id=identity, name="finite", deleted_at=at(),
                                     reason="manual", last_invocation_id=None).model_dump(mode="json")
    assert deleted["data"]["last_invocation_id"] is None
    assert parse_envelope(deleted).model_dump(mode="json") == deleted
    for original in (cron, finite, deleted):
        raw = {**original, "ordering_key": "candybar:wrong"}
        with pytest.raises(ValueError):
            parse_envelope(raw)
        raw = {**original, "data": {**original["data"], "surprise": True}}
        with pytest.raises(ValueError):
            parse_envelope(raw)
    for patch in (
        {"dates": ["2099-02-30T12:00"]},
        {"dates": ["2099-01-01T12:00", "2099-01-01T12:00:00"]},
        {"timezone": "not/a-zone"},
        {"schema_version": True},
    ):
        with pytest.raises(ValueError):
            parse_envelope({**finite, "data": {**finite["data"], **patch}})
    with pytest.raises(ValueError):
        parse_envelope({**finite, "dataschema": cron["dataschema"]})


def test_cli_create_dates_prints_union_without_writing(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(app, [
        "create", "--no-tui", "--name", "finite", "--date", "2099-01-01T12:00",
        "--date", "2099-01-02T12:00", "--timezone", "UTC", "--exec", "/bin/true", "--print",
    ])
    assert result.exit_code == 0, result.output
    assert 'dates = ["2099-01-01T12:00", "2099-01-02T12:00"]' in result.output
    assert "schedule =" not in result.output
    assert not list(tmp_path.iterdir())


def test_sse_deletion_fences_delayed_creation_without_resurrection(monkeypatch):
    import asyncio
    from contextlib import asynccontextmanager

    import candybar.api.stream as module

    @asynccontextmanager
    async def session():
        yield object()

    async def absent(*args):
        return None

    async def empty(*args):
        return []

    monkeypatch.setattr(module, "get_candybar", absent)
    monkeypatch.setattr(module, "list_candybars", empty)
    monkeypatch.setattr(module, "list_skips", empty)

    async def scenario():
        identity = uuid4()
        hub = module.ScheduleStream(session_factory=session, now=lambda: at() - timedelta(minutes=1))
        created = build_candybar_created(
            candybar_id=identity, name="finite", description="", tags=[],
            dates=["2099-01-01T12:00"],
        )
        await hub.handle(created)
        assert any(e.type == "definition.changed" for e in hub._buffer)
        await hub.handle(build_candybar_deleted(
            candybar_id=identity, name="finite", deleted_at=at(), reason="manual",
            last_invocation_id=None,
        ))
        before = len(hub._buffer)
        await hub.handle(created.model_copy(update={"id": uuid4()}))
        assert len(hub._buffer) == before and hub._current_json is None
        deleted = next(e for e in hub._buffer if e.type == "definition.deleted")
        assert deleted.body["rows"] == [] and deleted.body["definition"] is None

    asyncio.run(scenario())
