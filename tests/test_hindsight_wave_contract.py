"""Keep migrated Hindsight definitions and wall-clock schedules aligned."""

from datetime import UTC, datetime, timedelta
from itertools import pairwise
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from candybar.dispatcher.firetimes import fire_times
from candybar.dispatcher.schedule import matches_tick, next_fire
from candybar.migration.ledger import load_ledger
from candybar.registry.manifest import load_manifest

ROOT = Path(__file__).resolve().parents[1]
CONTRACT = {
    "hindsight-capture-sweep": ("*/10 * * * *", "UTC"),
    "hindsight-write-probe": ("4 * * * *", "UTC"),
    "hindsight-memory-analysis": ("0 5 * * *", "America/New_York"),
    "hindsight-template-sweep": ("30 4 * * *", "America/New_York"),
}


@pytest.mark.parametrize("name", CONTRACT)
def test_committed_manifest_and_ledger_match_schedule_contract(name: str) -> None:
    entry = load_ledger(ROOT / "deploy/migration/ledger.yaml").entry(f"systemd:{name}.timer")
    manifest = load_manifest(ROOT / "deploy/migration/manifests" / name)
    schedule, timezone = CONTRACT[name]
    expected_runner = {"kind": "systemd", "unit": f"{name}.service"}

    assert entry.wave == "7.10"
    assert (manifest.schedule, manifest.timezone) == (schedule, timezone)
    assert (entry.manifest.schedule, entry.manifest.timezone) == (schedule, timezone)
    assert manifest.runner == expected_runner
    assert entry.manifest.runner == expected_runner
    assert manifest.model_dump() == entry.manifest.model_dump()
    assert entry.disable == [f"systemctl --user disable --now {name}.timer"]
    assert entry.rollback == [f"systemctl --user enable --now {entry.native.unit_file}"]
    assert entry.source_of_truth.commit
    assert entry.deviations


@pytest.mark.parametrize(
    ("name", "start", "expected"),
    [
        (
            "hindsight-template-sweep",
            datetime(2026, 10, 31, tzinfo=UTC),
            [(2026, 10, 31, 8, 30), (2026, 11, 1, 9, 30), (2026, 11, 2, 9, 30)],
        ),
        (
            "hindsight-memory-analysis",
            datetime(2026, 10, 31, tzinfo=UTC),
            [(2026, 10, 31, 9, 0), (2026, 11, 1, 10, 0), (2026, 11, 2, 10, 0)],
        ),
        (
            "hindsight-template-sweep",
            datetime(2027, 3, 13, tzinfo=UTC),
            [(2027, 3, 13, 9, 30), (2027, 3, 14, 8, 30), (2027, 3, 15, 8, 30)],
        ),
        (
            "hindsight-memory-analysis",
            datetime(2027, 3, 13, tzinfo=UTC),
            [(2027, 3, 13, 10, 0), (2027, 3, 14, 9, 0), (2027, 3, 15, 9, 0)],
        ),
    ],
)
def test_daily_jobs_keep_local_hour_across_dst(
    name: str, start: datetime, expected: list[tuple[int, ...]]
) -> None:
    schedule, timezone = CONTRACT[name]
    zone = ZoneInfo(timezone)
    end = start + timedelta(days=3)
    wanted = [datetime(*parts, tzinfo=UTC) for parts in expected]

    assert list(fire_times(schedule, zone, start, end)) == wanted
    tick = start
    actual = []
    while tick < end:
        if matches_tick(schedule, tick, zone):
            actual.append(tick)
        tick += timedelta(minutes=1)
    assert actual == wanted
    for fire in wanted:
        assert next_fire(schedule, fire, tz=zone) == fire


@pytest.mark.parametrize("name", ["hindsight-capture-sweep", "hindsight-write-probe"])
@pytest.mark.parametrize("day", [datetime(2026, 11, 1, tzinfo=UTC), datetime(2027, 3, 14, tzinfo=UTC)])
def test_utc_intervals_do_not_follow_host_dst(name: str, day: datetime) -> None:
    schedule, timezone = CONTRACT[name]
    fires = list(fire_times(schedule, ZoneInfo(timezone), day, day + timedelta(days=1)))
    period = timedelta(minutes=10 if name.endswith("capture-sweep") else 60)
    assert len(fires) == (144 if period == timedelta(minutes=10) else 24)
    assert all(b - a == period for a, b in pairwise(fires))
    assert all(f.minute % 10 == 0 if period == timedelta(minutes=10) else f.minute == 4 for f in fires)
