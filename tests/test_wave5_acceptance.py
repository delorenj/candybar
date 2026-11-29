"""Wave 5 Story 7.11 evidence: migrate state plus executor regressions.

Every proof below is a private fixture: no live systemd manager, no live
registry and no outbound ntfy is touched. The real `Executor` and
`run_on_failure` consume only private paths.
"""

from __future__ import annotations

import asyncio
import fcntl
import hashlib
import json
import re
import stat
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
import yaml

from candybar.dispatcher.schedule import ceil_minute, next_fire
from candybar.events.envelope import (
    CandybarCompletedEvent,
    CandybarInvokedEvent,
    CandybarSkippedEvent,
)
from candybar.executor import systemd_runner
from candybar.executor.gpu import GpuSampler
from candybar.executor.systemd_runner import SystemdHost, unit_busy
from candybar.executor.targets import run_on_failure, run_target
from candybar.executor.worker import SKIP_OVERLAP, Executor, resolve_outcome
from candybar.timezones import resolve_timezone
from test_executor import ClaimingStore, FakeBus, FakeMsg, make_command

ROOT = Path(__file__).resolve().parents[1]
TZ = "America/New_York"
MANIFESTS = ROOT / "deploy/migration/manifests"
# Source: delorenj/gruvato@3f2cf8930343cd6a7ef252a744c582effc0a1d7f
# Path: deploy/gruvato-acoustid-check.service (read-only git-show hash verified).
PINNED_GRUVATO_UNIT_SHA256 = "e52ea9fbf7d296c14420fd22be2ff372c0a42ee4d17c8ad3ae03b146ce1699d0"
PINNED_GRUVATO_UNIT = """# GRUV-89 review: tells the owner when the AcoustID quota alert (80% or 100%) is open, instead of leaving it in the journal.
# `acoustid-cli.mjs status --check` exits 2 while this month's alert is unacknowledged; that fails this unit, and OnFailure
# sends a push through ~/.local/bin/ntfy-alert (the infra channel every other unit on this host uses). It repeats every
# three hours until `node server/acoustid-cli.mjs ack`. It reads counts only and sends nothing to AcoustID.
# Install:  ln -sf ~/code/gruvato/deploy/gruvato-acoustid-check.service ~/.config/systemd/user/ &&
#           ln -sf ~/code/gruvato/deploy/gruvato-acoustid-alert.service ~/.config/systemd/user/ &&
#           systemctl --user daemon-reload
# Candybar owns the cadence: job gruvato-acoustid-check (7 */3 * * * America/New_York, systemd runner) fires this
# unit (story 7.11, cut over 2026-10-26). The old .timer was deleted on 2026-11-11; never add a timer or cron line.
[Unit]
Description=Gruvato AcoustID quota alert check (fails while an alert is open)
OnFailure=gruvato-acoustid-alert.service

[Service]
Type=oneshot
WorkingDirectory=%h/code/gruvato
ExecStart=%h/.local/share/mise/installs/node/24.15.0/bin/node server/acoustid-cli.mjs status --check
UMask=0077
Nice=10
"""

WAVE = {
    "telnyx-s3-intake": {
        "schedule": "* * * * *",
        "unit": "telnyx-s3-intake.service",
        "ledger": "systemd:telnyx-s3-intake",
        "repo": "delorenj/HeyMa",
        "source": "components/telnyx-s3-intake/README.md",
    },
    "gruvato-acoustid-check": {
        "schedule": "7 */3 * * *",
        "unit": "gruvato-acoustid-check.service",
        "ledger": "systemd:gruvato-acoustid-check.timer",
        "repo": "delorenj/gruvato",
        "source": "deploy/gruvato-acoustid-check.service",
    },
    "mobile-deploy-hub-catchup": {
        "schedule": "*/2 * * * *",
        "unit": "mobile-deploy-hub-catchup.service",
        "ledger": "systemd:mobile-deploy-hub-catchup.timer",
        "repo": "delorenj/mobile-deploy-hub",
        "source": "tools/catchup/units/install.sh",
    },
    "mobile-deploy-hub-macwatch": {
        "schedule": "1-59/2 * * * *",
        "unit": "mobile-deploy-hub-macwatch.service",
        "ledger": "systemd:mobile-deploy-hub-macwatch.timer",
        "repo": "delorenj/mobile-deploy-hub",
        "source": "tools/catchup/units/install.sh",
    },
}


@dataclass(frozen=True)
class PrivateSystemd:
    """Private manager/runtime paths used by the real systemd runner."""

    host: SystemdHost
    events: Path
    release: Path
    alert_ran: Path
    hook_ran: Path


def _write_executable(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


def _read_events(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as handle:
        fcntl.flock(handle, fcntl.LOCK_SH)
        return [json.loads(line) for line in handle if line.strip()]


def _active_on_failure(text: str) -> list[str]:
    """Only an active unit directive counts; comments and examples cannot alert."""
    alerts: list[str] = []
    for line in text.splitlines():
        match = re.match(r"^OnFailure=(.*)$", line.strip())
        if match:
            alerts.extend(value for value in match.group(1).split() if value)
    return alerts


def _private_systemd_fixture(
    root: Path,
    *,
    unit_name: str,
    unit_text: str,
    mode: str,
    hold: bool,
) -> PrivateSystemd:
    """Install a private unit plus a bounded, file-gated systemctl shim.

    This is a modeled user manager, labeled as such: the production runner
    code is real, while the shim consumes the private unit file and records
    manager actions. It never talks to the live manager and never runs ntfy.
    """
    unit_dir = root / "units"
    runtime_dir = root / "runtime"
    events = root / "events.jsonl"
    state = root / "state.json"
    release = root / "release"
    alert_ran = root / "alert-ran"
    hook_ran = root / "hook-ran"
    systemctl = root / "systemctl"
    journalctl = root / "journalctl"
    alert_script = root / "private-alert"
    unit_dir.mkdir(parents=True)
    runtime_dir.mkdir()
    (unit_dir / unit_name).write_text(unit_text, encoding="utf-8")
    _write_executable(alert_script, f"#!/bin/sh\nprintf 'alert\\n' >> {str(alert_ran)!r}\n")
    for alert in _active_on_failure(unit_text):
        assert alert.startswith("cand-43-") and Path(alert).name == alert
        (unit_dir / alert).write_text(
            f"[Service]\nType=oneshot\nExecStart={alert_script}\n", encoding="utf-8"
        )
    systemctl_text = f'''#!/usr/bin/env python3
import fcntl
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path({str(root)!r})
UNIT_NAME = {unit_name!r}
MODE = {mode!r}
HOLD = {hold!r}
EVENTS = Path({str(events)!r})
STATE = Path({str(state)!r})
RELEASE = Path({str(release)!r})
ALERT_SCRIPT = Path({str(alert_script)!r})
UNIT_FILE = Path({str(unit_dir / unit_name)!r})


def event(name, unit):
    with EVENTS.open("a+", encoding="utf-8") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        handle.write(json.dumps({{"event": name, "unit": unit}}) + "\\n")
        handle.flush()
        fcntl.flock(handle, fcntl.LOCK_UN)


def on_failure_alerts():
    alerts = []
    for line in UNIT_FILE.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped.startswith("OnFailure="):
            alerts.extend(value for value in stripped[10:].split() if value)
    return alerts


def show(props):
    done = STATE.exists()
    running = not done and any(
        json.loads(line)["event"] == "start"
        for line in (EVENTS.read_text(encoding="utf-8").splitlines() if EVENTS.exists() else [])
    )
    failed = done and MODE == "fail"
    values = {{
        "LoadState": "loaded",
        "ActiveState": "activating" if running else ("failed" if failed else "inactive"),
        "SubState": "start" if running else ("failed" if failed else "dead"),
        "Slice": "",
        "Result": "exit-code" if failed else ("success" if done else ""),
        "ExecMainCode": "1" if done else "0",
        "ExecMainStatus": "2" if failed else "0",
        "ExecMainStartTimestampMonotonic": "1" if done else "0",
        "ExecMainExitTimestampMonotonic": "2" if done else "0",
        "CPUUsageNSec": "1000000" if done else "[not set]",
        "MemoryPeak": "1048576" if done else "[not set]",
        "InvocationID": "01234567-89ab-cdef-0123-456789abcdef" if done else "",
        "OnFailure": " ".join(on_failure_alerts()),
    }}
    print("\\n".join(f"{{prop}}={{values.get(prop, '')}}" for prop in props))


args = sys.argv[1:]
if args[:1] == ["--user"]:
    args = args[1:]
verb = args[0] if args else ""
if verb == "daemon-reload":
    sys.exit(0)
if verb == "show":
    props = [args[index + 1] for index, value in enumerate(args) if value == "-p"]
    show(props)
    sys.exit(0)
if verb != "start":
    print(f"unsupported private systemctl verb: {{args}}", file=sys.stderr)
    sys.exit(2)

unit = args[-1]
event("start", unit)
if HOLD:
    deadline = time.monotonic() + 15.0
    while not RELEASE.exists():
        if time.monotonic() >= deadline:
            event("hold-timeout", unit)
            sys.exit(124)
        time.sleep(0.01)
if MODE == "fail" and unit == UNIT_NAME:
    for alert in on_failure_alerts():
        if not alert.startswith("cand-43-") or Path(alert).name != alert:
            sys.exit("refusing non-private modeled alert")
        alert_unit = UNIT_FILE.parent / alert
        commands = [
            line.removeprefix("ExecStart=")
            for line in alert_unit.read_text(encoding="utf-8").splitlines()
            if line.startswith("ExecStart=")
        ]
        if commands != [str(ALERT_SCRIPT)]:
            sys.exit("refusing unexpected private alert command")
        event("manager-alert", alert)
        rc = subprocess.run(commands, check=False, timeout=2).returncode
        if rc:
            sys.exit(rc)
STATE.write_text(json.dumps({{"done": True, "mode": MODE}}), encoding="utf-8")
event("finish", unit)
sys.exit(2 if MODE == "fail" else 0)
'''
    _write_executable(systemctl, systemctl_text)
    _write_executable(journalctl, "#!/bin/sh\nprintf 'private-journal-tail\\n'\n")
    host = SystemdHost(
        systemctl=str(systemctl),
        journalctl=str(journalctl),
        unit_dir=unit_dir,
        runtime_dir=runtime_dir,
    )
    return PrivateSystemd(host, events, release, alert_ran, hook_ran)


def _manifest(name: str) -> dict[str, Any]:
    return tomllib.loads((MANIFESTS / name / "candybar.toml").read_text(encoding="utf-8"))[
        "candybar"
    ]


def _tick_id(fire: datetime) -> str:
    return f"tick:{int(fire.timestamp()) // 60}"


def _successive_fires(name: str) -> tuple[datetime, datetime]:
    manifest = _manifest(name)
    tz = resolve_timezone(manifest["timezone"])
    start = ceil_minute(datetime.now(UTC))
    first = next_fire(manifest["schedule"], start, tz=tz)
    assert first is not None
    second = next_fire(manifest["schedule"], first + timedelta(minutes=1), tz=tz)
    assert second is not None
    return first, second


async def _wait_for(predicate: Callable[[], bool], *, timeout: float = 5.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while not predicate():
        if asyncio.get_running_loop().time() >= deadline:
            raise TimeoutError("timed out waiting for private fixture state")
        await asyncio.sleep(0.01)


def _executor_msg(name: str, candybar_id: UUID, fire: datetime) -> tuple[Any, FakeMsg]:
    command = make_command(
        candybar_id=candybar_id,
        name=name,
        tick_id=_tick_id(fire),
        invocation_id=uuid4(),
        command_id=uuid4(),
    )
    return command, FakeMsg(command.model_dump_json().encode())


@pytest.mark.parametrize(
    "name",
    ["telnyx-s3-intake", "mobile-deploy-hub-catchup", "mobile-deploy-hub-macwatch"],
)
def test_executor_overlap_uses_real_runner_and_claims_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    """A valid successive fire overlaps a held run: one claim, start and row.

    The path is `handle_message -> run_target -> run_systemd`; only systemd is
    modeled by the private bounded shim. Cadence comes from each manifest, so
    both hub proofs use the next valid two-minute fire, not an adjacent minute.
    """
    manifest = _manifest(name)
    unit = manifest["runner"]["unit"]
    fixture = _private_systemd_fixture(
        tmp_path,
        unit_name=unit,
        unit_text=f"[Unit]\nDescription=private {unit}\n\n[Service]\nType=oneshot\n",
        mode="success",
        hold=True,
    )
    monkeypatch.setenv("CANDYBAR_SYSTEMCTL", fixture.host.systemctl)
    monkeypatch.setenv("CANDYBAR_JOURNALCTL", fixture.host.journalctl)
    monkeypatch.setenv("CANDYBAR_SYSTEMD_USER_DIR", str(fixture.host.unit_dir))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(fixture.host.runtime_dir))
    monkeypatch.setenv("CANDYBAR_NVIDIA_SMI", "")
    assert SystemdHost.from_env() == fixture.host
    monkeypatch.setattr(systemd_runner, "GPU_SAMPLER", GpuSampler(binary=None))

    async def scenario() -> None:
        store = ClaimingStore()
        bus = FakeBus()
        candybar_id = uuid4()
        runner = dict(manifest["runner"])

        async def entrypoint(_: UUID) -> dict[str, Any]:
            return runner

        async def probe(requested_unit: str) -> bool | None:
            return await unit_busy(fixture.host, requested_unit)

        async def unexpected_failure(**_: Any) -> None:
            pytest.fail("a successful run must not fire on_failure")

        executor = Executor(
            by_key=store.by_key,
            entrypoint=entrypoint,
            record=store.record,
            publish=bus.publish,
            claim=store.claim,
            unit_busy=probe,
            on_failure=unexpected_failure,
        )
        first_fire, second_fire = _successive_fires(name)
        assert second_fire - first_fire == timedelta(
            minutes=1 if name == "telnyx-s3-intake" else 2
        )
        first_command, first_msg = _executor_msg(name, candybar_id, first_fire)
        second_command, second_msg = _executor_msg(name, candybar_id, second_fire)
        first_task = asyncio.create_task(executor.handle_message(first_msg))
        try:
            await _wait_for(
                lambda: _read_events(fixture.events)
                == [{"event": "start", "unit": unit}],
                timeout=5,
            )
            await asyncio.wait_for(executor.handle_message(second_msg), timeout=5)

            assert len(store.claims) == 1
            assert store.events == ["claim"]
            assert set(store.rows) == {first_command.idempotency_key}
            assert store.records == []
            assert _read_events(fixture.events) == [{"event": "start", "unit": unit}]
            assert len(bus.events) == 2
            assert isinstance(bus.events[0], CandybarInvokedEvent)
            assert isinstance(bus.events[1], CandybarSkippedEvent)
            assert bus.events[1].data.reason == SKIP_OVERLAP
            assert bus.events[1].data.tick_id == second_command.data.tick_id
            assert second_msg.acked == 1 and not second_msg.naks and not second_msg.termed
        finally:
            fixture.release.touch()
            await asyncio.wait_for(first_task, timeout=5)

        assert _read_events(fixture.events) == [
            {"event": "start", "unit": unit},
            {"event": "finish", "unit": unit},
        ]
        assert len(store.claims) == 1
        assert store.claims[0].idempotency_key == first_command.idempotency_key
        assert len(store.records) == 1
        assert store.records[0].idempotency_key == first_command.idempotency_key
        assert store.records[0].result == "success"
        assert store.events == ["claim", "record"]
        assert set(store.rows) == {first_command.idempotency_key}
        assert len(bus.events) == 3
        assert isinstance(bus.events[2], CandybarCompletedEvent)
        assert bus.events[2].data.invocation_id == first_command.data.invocation_id
        assert first_msg.acked == 1 and not first_msg.naks and not first_msg.termed

    asyncio.run(scenario())


def test_gruvato_on_failure_is_pinned_unit_owned_without_duplicate_hook(tmp_path: Path) -> None:
    """Pinned Gruvato unit, real runner, modeled manager and no duplicate hook.

    The fixture first verifies the exact reviewed unit blob by SHA256, then
    writes it privately with only the alert unit renamed to a `cand-43-*`
    marker. A failed real `run_target` activates the marker only because the
    private manager parsed the actual `OnFailure=` directive. The real
    `run_on_failure` sees that same directive through `show` and does not run
    its hook. Controls remove the directive and use a successful run.
    """
    assert hashlib.sha256(PINNED_GRUVATO_UNIT.encode()).hexdigest() == (
        PINNED_GRUVATO_UNIT_SHA256
    )
    marker = f"cand-43-{uuid4().hex[:8]}-alert.service"
    assert marker.startswith("cand-43-") and "ntfy" not in marker
    unit_text = PINNED_GRUVATO_UNIT.replace("gruvato-acoustid-alert.service", marker)
    assert unit_text != PINNED_GRUVATO_UNIT
    assert _active_on_failure(unit_text) == [marker]

    async def failed_scenario(root: Path, text: str) -> tuple[Any, PrivateSystemd]:
        fixture = _private_systemd_fixture(
            root,
            unit_name="gruvato-acoustid-check.service",
            unit_text=text,
            mode="fail",
            hold=False,
        )
        hook = root / "private-hook"
        _write_executable(hook, f"#!/bin/sh\nprintf 'hook\\n' >> {str(fixture.hook_ran)!r}\n")
        # An injected duplicate hook exercises AD-18 suppression; the actual
        # committed Gruvato manifest is separately required to have no hook.
        runner: dict[str, Any] = {
            "kind": "systemd", "unit": "gruvato-acoustid-check.service", "on_failure": [str(hook)]
        }
        invocation_id, candybar_id = uuid4(), uuid4()
        outcome = await run_target(
            runner=runner,
            invocation_id=invocation_id,
            candybar_id=candybar_id,
            trigger="scheduled",
            tick_id="tick:29959991",
            host=fixture.host,
            gpu=GpuSampler(binary=None),
        )
        await run_on_failure(
            runner,
            invocation_id=invocation_id,
            candybar_id=candybar_id,
            trigger="scheduled",
            tick_id="tick:29959991",
            message=outcome.detail,
            host=fixture.host,
        )
        return outcome, fixture

    outcome, failed_fixture = asyncio.run(
        asyncio.wait_for(failed_scenario(tmp_path / "failed", unit_text), timeout=5)
    )
    assert outcome.exit_code == 2
    assert not resolve_outcome(outcome).success
    assert _read_events(failed_fixture.events) == [
        {"event": "start", "unit": "gruvato-acoustid-check.service"},
        {"event": "manager-alert", "unit": marker},
        {"event": "finish", "unit": "gruvato-acoustid-check.service"},
    ]
    assert failed_fixture.alert_ran.read_text().splitlines() == ["alert"]
    assert not failed_fixture.hook_ran.exists()
    assert all(
        "gruvato-acoustid-alert.service" != event["unit"]
        for event in _read_events(failed_fixture.events)
    )

    no_on_failure = unit_text.replace(f"OnFailure={marker}\n", "")
    assert _active_on_failure(no_on_failure) == []
    no_alert_outcome, no_alert_fixture = asyncio.run(
        asyncio.wait_for(failed_scenario(tmp_path / "no-on-failure", no_on_failure), timeout=5)
    )
    assert no_alert_outcome.exit_code == 2
    assert not resolve_outcome(no_alert_outcome).success
    assert _read_events(no_alert_fixture.events) == [
        {"event": "start", "unit": "gruvato-acoustid-check.service"},
        {"event": "finish", "unit": "gruvato-acoustid-check.service"},
    ]
    assert not no_alert_fixture.alert_ran.exists()
    # Positive hook control: without a unit-owned alert, the same injected
    # hook really runs. A no-op run_on_failure would fail this assertion.
    assert no_alert_fixture.hook_ran.read_text().splitlines() == ["hook"]

    success_fixture = _private_systemd_fixture(
        tmp_path / "success",
        unit_name="gruvato-acoustid-check.service",
        unit_text=unit_text,
        mode="success",
        hold=False,
    )
    success_outcome = asyncio.run(
        asyncio.wait_for(
            run_target(
                runner={"kind": "systemd", "unit": "gruvato-acoustid-check.service"},
                invocation_id=uuid4(),
                candybar_id=uuid4(),
                trigger="scheduled",
                tick_id="tick:29959991",
                host=success_fixture.host,
                gpu=GpuSampler(binary=None),
            ),
            timeout=5,
        )
    )
    assert success_outcome.exit_code == 0
    assert resolve_outcome(success_outcome).success
    assert _read_events(success_fixture.events) == [
        {"event": "start", "unit": "gruvato-acoustid-check.service"},
        {"event": "finish", "unit": "gruvato-acoustid-check.service"},
    ]
    assert not success_fixture.alert_ran.exists()
    assert not success_fixture.hook_ran.exists()


def _wave_entries() -> dict[str, dict[str, Any]]:
    jobs = yaml.safe_load((ROOT / "deploy/migration/ledger.yaml").read_text(encoding="utf-8"))[
        "jobs"
    ]
    return {entry["candybar"]["name"]: entry for entry in jobs if str(entry.get("wave")) == "7.11"}


def test_wave5_manifests_match_ledger_and_runner_contract() -> None:
    entries = _wave_entries()
    assert set(entries) == set(WAVE)
    for name, expected in WAVE.items():
        manifest = _manifest(name)
        entry = entries[name]
        assert manifest == entry["candybar"]
        assert manifest["schedule"] == expected["schedule"]
        assert manifest["timezone"] == TZ
        assert manifest["runner"] == {"kind": "systemd", "unit": expected["unit"]}
        assert "on_failure" not in manifest["runner"]
        assert entry["id"] == expected["ledger"]
        assert entry["source_of_truth"]["repo"] == expected["repo"]
        assert entry["source_of_truth"]["path"] == expected["source"]


def test_wave5_verified_receipts_and_retired_native_contract() -> None:
    for entry in _wave_entries().values():
        assert entry["status"] == "verified" and entry["disable_pending"] is False
        assert entry["verification"]["result"] == "success"
        assert entry["verification"]["invocation_id"]
        assert entry["history"][-1]["action"] == "retire-native"
        assert entry["history"][-1]["outcome"] == "ok"
        assert "rollback above no longer applies" in entry["history"][-1]["detail"]


def test_wave5_deviations_preserve_native_semantics() -> None:
    entries = _wave_entries()
    deviations = {name: entry["deviations"] for name, entry in entries.items()}
    for name in ("telnyx-s3-intake", "gruvato-acoustid-check", "mobile-deploy-hub-catchup"):
        assert "Persistent=true catch-up replaced by candybar misfire policy" in deviations[name]
    assert "RandomizedDelaySec=5s dropped" in deviations["telnyx-s3-intake"]
    assert "OnBootSec=60s boot trigger dropped" in deviations["telnyx-s3-intake"]
    assert "RandomizedDelaySec=120s dropped" in deviations["gruvato-acoustid-check"]
    for name in ("mobile-deploy-hub-catchup", "mobile-deploy-hub-macwatch"):
        assert "AccuracySec=15s dropped; candybar fires on the minute" in deviations[name]
    assert "Persistent=false" in entries["mobile-deploy-hub-macwatch"]["native"]["schedule"]
    assert not any("Persistent=true" in item for item in deviations["mobile-deploy-hub-macwatch"])
