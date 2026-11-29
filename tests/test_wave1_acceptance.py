"""Wave 1 definitions and DST pins; no host/API calls or live execution."""
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from candybar.dispatcher.schedule import fire_times
from candybar.migration.ledger import load_ledger
from candybar.registry import load_manifest

ROOT = Path(__file__).resolve().parents[1]
NY = "America/New_York"
WAVE = {
    "cache-prune-codex-tmp": ("systemd:cache-prune-codex-tmp.timer", "17 * * * *", NY, "cache-prune-codex-tmp.service"),
    "cache-prune-daily": ("systemd:cache-prune-daily.timer", "23 5 * * *", NY, "cache-prune-daily.service"),
    "cache-prune": ("systemd:cache-prune.timer", "7 5 * * 0", NY, "cache-prune.service"),
    "docker-prune": ("systemd:docker-prune.timer", "41 5 * * *", NY, "docker-prune.service"),
    "state-maintain": ("systemd:state-maintain", "40 5 * * *", NY, "state-maintain.service"),
    "user-logrotate": ("systemd:user-logrotate", "17 5 * * *", NY, "user-logrotate.service"),
    "zellij-ark": ("systemd:zellij-ark", "*/2 * * * *", "UTC", "zellij-ark-adopt.service"),
    "gnome-shell-restart": ("systemd:gnome-shell-restart.timer", "0 * * * *", NY, "gnome-shell-restart.service"),
    "srvls-metrics": ("systemd:srvls-metrics", "*/5 * * * *", "UTC", "srvls-metrics.service"),
    "srvls-snapshot": ("systemd:srvls-snapshot", "10 4 * * *", NY, "srvls-snapshot.service"),
}


def test_exact_wave_membership():
    ledger = load_ledger(ROOT / "deploy/migration/ledger.yaml")
    assert {e.id for e in ledger.jobs if e.wave == "7.7"} == {v[0] for v in WAVE.values()}


@pytest.mark.parametrize("name,contract", WAVE.items())
def test_wave1_manifest_ledger_contract(name, contract):
    inventory_id, schedule, timezone, unit = contract
    ledger = load_ledger(ROOT / "deploy/migration/ledger.yaml")
    entry = ledger.entry(inventory_id)
    manifest = load_manifest(ROOT / f"deploy/migration/manifests/{name}/candybar.toml")
    for definition in (entry.manifest, manifest):
        assert definition.name == name
        assert definition.schedule == schedule
        assert definition.timezone == timezone
        assert definition.runner == {"kind": "systemd", "unit": unit}
    assert entry.disable == [f"systemctl --user disable --now {entry.native.unit}"]
    assert entry.rollback == [f"systemctl --user enable --now {entry.native.unit_file}"]
    assert entry.source_of_truth.commit == "cc7383805549e7ec4af3c428150109cef85ff1fc"
    assert any(event.action == "cutover" and event.outcome == "ok" for event in entry.history)


@pytest.mark.parametrize("day,offset", [(datetime(2026, 11, 1, tzinfo=UTC), 5), (datetime(2027, 3, 14, tzinfo=UTC), 4)])
@pytest.mark.parametrize("name", ["cache-prune-daily", "cache-prune", "docker-prune", "state-maintain", "user-logrotate", "srvls-snapshot"])
def test_wave1_fixed_wall_times_across_new_york_dst(name, day, offset):
    _, schedule, timezone, _ = WAVE[name]
    minute, hour = map(int, schedule.split()[:2])
    end = day.replace(hour=23, minute=59)
    assert list(fire_times(schedule, ZoneInfo(timezone), day, end)) == [day.replace(hour=hour + offset, minute=minute)]


@pytest.mark.parametrize("name,minute", [("cache-prune-codex-tmp", 17), ("gnome-shell-restart", 0)])
def test_wave1_hourly_keeps_both_fall_back_hours(name, minute):
    _, schedule, timezone, _ = WAVE[name]
    day = datetime(2026, 11, 1, tzinfo=UTC)
    assert list(fire_times(schedule, ZoneInfo(timezone), day.replace(hour=5), day.replace(hour=7))) == [
        day.replace(hour=5, minute=minute), day.replace(hour=6, minute=minute)
    ]
