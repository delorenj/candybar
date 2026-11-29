"""CAND-43: Wave 5 contract and long-running systemd-runner regressions.

No live service, timer, device or network is touched. The busy-unit and
systemctl paths are controlled in memory or under pytest's temporary dir.
"""
from __future__ import annotations

import asyncio
import tomllib
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
import yaml

from candybar.events.envelope import CandybarSkippedEvent
from candybar.executor.systemd_runner import run_systemd
from candybar.executor.targets import run_on_failure
from candybar.executor.worker import SKIP_OVERLAP, Executor, resolve_outcome
from candybar.runners import SystemdRunner
from test_executor import FakeBus, FakeMsg, FakeStore, make_command, make_outcome
from test_systemd_runner import LOADED, RAN_OK, STUB, Stub, go

ROOT = Path(__file__).resolve().parents[1]
WAVE = {
    "telnyx-s3-intake": ("* * * * *", "telnyx-s3-intake.service"),
    "gruvato-acoustid-check": ("7 */3 * * *", "gruvato-acoustid-check.service"),
    "mobile-deploy-hub-catchup": ("*/2 * * * *", "mobile-deploy-hub-catchup.service"),
    "mobile-deploy-hub-macwatch": ("1-59/2 * * * *", "mobile-deploy-hub-macwatch.service"),
}


def wave_entries() -> dict[str, dict[str, Any]]:
    ledger = yaml.safe_load((ROOT / "deploy/migration/ledger.yaml").read_text())
    return {j["candybar"]["name"]: j for j in ledger["jobs"] if str(j.get("wave")) == "7.11"}


def test_wave5_manifests_and_verified_receipts_match_the_ledger() -> None:
    entries = wave_entries()
    assert set(entries) == set(WAVE)
    for name, (schedule, unit) in WAVE.items():
        entry = entries[name]
        manifest = tomllib.loads((ROOT / f"deploy/migration/manifests/{name}/candybar.toml").read_text())["candybar"]
        assert manifest == entry["candybar"]
        assert manifest["schedule"] == schedule
        assert manifest["timezone"] == "America/New_York"
        assert manifest["runner"] == {"kind": "systemd", "unit": unit}
        assert "on_failure" not in manifest["runner"]
        assert entry["status"] == "verified" and entry["disable_pending"] is False
        assert entry["verification"]["result"] == "success"
        assert entry["verification"]["invocation_id"]
        assert entry["history"][-1]["action"] == "retire-native"
        assert "rollback above no longer applies" in entry["history"][-1]["detail"]
    assert "OnBootSec=60s boot trigger dropped" in entries["telnyx-s3-intake"]["deviations"]
    for name in ("telnyx-s3-intake", "gruvato-acoustid-check", "mobile-deploy-hub-catchup"):
        assert any("Persistent=true" in d for d in entries[name]["deviations"])
    assert "RandomizedDelaySec=5s dropped" in entries["telnyx-s3-intake"]["deviations"]
    assert "RandomizedDelaySec=120s dropped" in entries["gruvato-acoustid-check"]["deviations"]
    assert "Persistent=false" in entries["mobile-deploy-hub-macwatch"]["native"]["schedule"]
    assert not any("Persistent=true" in d for d in entries["mobile-deploy-hub-macwatch"]["deviations"])
    for name in ("mobile-deploy-hub-catchup", "mobile-deploy-hub-macwatch"):
        assert any("AccuracySec=15s dropped" in d for d in entries[name]["deviations"])


@pytest.mark.parametrize("name", ["telnyx-s3-intake", "mobile-deploy-hub-catchup", "mobile-deploy-hub-macwatch"])
def test_forced_long_run_has_one_start_and_overlap_skip_not_invocation(name: str) -> None:
    """An executor-started service spans its next fire; the unit never starts twice."""
    store, bus = FakeStore(), FakeBus()
    unit = WAVE[name][1]
    store.entrypoint = {"kind": "systemd", "unit": unit}  # type: ignore[assignment]
    started, release = asyncio.Event(), asyncio.Event()
    starts: list[str] = []
    probes: list[str] = []
    minute = int(datetime.now(UTC).timestamp()) // 60

    async def probe(requested: str) -> bool:
        probes.append(requested)
        return bool(starts) and not release.is_set()

    async def start(**kwargs: Any):
        assert kwargs["runner"] == {"kind": "systemd", "unit": unit}
        starts.append(unit)
        started.set()
        await release.wait()
        return make_outcome()

    executor = Executor(by_key=store.by_key, entrypoint=store.get_entrypoint,
                        record=store.record, publish=bus.publish, run=start, unit_busy=probe)

    async def drive() -> tuple[FakeMsg, FakeMsg]:
        first = FakeMsg(make_command(tick_id=f"tick:{minute}").model_dump_json().encode())
        second = FakeMsg(make_command(tick_id=f"tick:{minute + 1}").model_dump_json().encode())
        task = asyncio.create_task(executor.handle_message(first))
        await asyncio.wait_for(started.wait(), 3)
        await executor.handle_message(second)
        release.set()
        await task
        return first, second

    first, second = asyncio.run(drive())
    assert starts == [unit] and probes == [unit]
    assert first.acked == second.acked == 1
    assert len(store.records) == 1 and store.records[0].result == "success"
    [skip] = [fact for fact in bus.events if isinstance(fact, CandybarSkippedEvent)]
    assert skip.data.reason == SKIP_OVERLAP and skip.data.tick_id == f"tick:{minute + 1}"
    assert [type(fact).__name__ for fact in bus.events] == ["CandybarInvokedEvent", "CandybarSkippedEvent", "CandybarCompletedEvent"]


def test_gruvato_exit2_is_failed_and_unit_owned_alert_is_not_duplicated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A stub manager models the unit OnFailure activation, never a real page."""
    # Mirror the checked-in owning unit's OnFailure directive in an isolated fixture;
    # owning-repo hash/readback is recorded in the acceptance evidence.
    source = "[Unit]\nOnFailure=gruvato-acoustid-alert.service\n[Service]\nType=oneshot\nExecStart=/bin/false\n"
    stub = Stub(tmp_path, monkeypatch)
    # The shim models systemd queuing the unit's OnFailure dependency after
    # an exit-code failure; it records an activation, never runs ntfy.
    stub.script.write_text(STUB.replace(
        'sys.exit(state.get("start_rc", 0))',
        '''if state.get("start_rc", 0):
        state["unit_alerts"] = state.get("unit_alerts", []) + ["gruvato-acoustid-alert.service"]
        save()
        sys.exit(state.get("start_rc", 0))''',
    ))
    runner = {"kind": "systemd", "unit": "gruvato-acoustid-check.service"}
    assert "on_failure" not in runner
    unit_runner = SystemdRunner(kind="systemd", unit="gruvato-acoustid-check.service")
    invocation_id, candybar_id = uuid4(), uuid4()
    failed = {**RAN_OK, "Result": "exit-code", "ExecMainStatus": "2", "ActiveState": "failed"}
    stub.set(show=[LOADED, failed], start_rc=1, journal="quota open\n")
    outcome = go(run_systemd(runner=unit_runner, host=stub.host,
                             invocation_id=invocation_id, candybar_id=candybar_id,
                             trigger="scheduled", tick_id="tick:7"))
    assert outcome.exit_code == 2 and not resolve_outcome(outcome).success
    assert stub.state["unit_alerts"] == ["gruvato-acoustid-alert.service"]
    assert stub.calls("start") == [["--user", "start", "--wait", runner["unit"]]]
    # The shim records systemd's OnFailure dependency; it never executes ntfy.
    unit_alerts = [line.partition("=")[2] for line in source.splitlines() if line.startswith("OnFailure=")]
    assert unit_alerts == stub.state["unit_alerts"]
    go(run_on_failure(runner, message="quota open", host=stub.host,
                      invocation_id=invocation_id, candybar_id=candybar_id,
                      trigger="scheduled", tick_id="tick:7"))
    assert len(stub.calls("start")) == 1 and stub.state["unit_alerts"] == unit_alerts
