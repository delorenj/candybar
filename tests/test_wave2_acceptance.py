"""Wave 2 reconciliation regressions; no live manager, jobs or alerts.

Pinned owner installers are executed only in a private HOME with recording
systemctl/journalctl/node commands. This proves their Linux command paths, not
systemd installation or notification delivery. Runner tests use production
Executor -> run_target -> run_systemd with a private manager response fixture.
"""
from __future__ import annotations

import asyncio
import hashlib
import itertools
import json
import subprocess
import tomllib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest

from candybar.dispatcher.firetimes import fire_times
from candybar.dispatcher.schedule import next_fire
from candybar.executor import systemd_runner
from candybar.executor.gpu import GpuSampler
from candybar.executor.worker import Executor
from candybar.migration.ledger import load_ledger
from candybar.registry.manifest import load_manifest
from candybar.timezones import resolve_timezone
from test_executor import ClaimingStore, FakeBus, FakeMsg, make_command
from test_systemd_runner import LOADED, RAN_OK, Stub

ROOT = Path(__file__).resolve().parents[1]
MIGRATION = ROOT / "deploy/migration"
SNAPSHOT = json.loads((MIGRATION / "wave-2-reconciliation-20261129.json").read_text())
GUARDS = json.loads((MIGRATION / "wave-2-source-guards.json").read_text())
WAVE = {
    "bloodbank-agent-hooks-health": ("*/5 * * * *", "UTC"),
    "candystore-project-sync": ("5 * * * *", "UTC"),
    "holocene-pad-roster": ("*/2 * * * *", "UTC"),
    "hermes-single-install-guard": ("*/15 * * * *", "UTC"),
    "skillex-hermes-resync": ("7,22,37,52 * * * *", "America/New_York"),
    "naipkins-registry-snapshot": ("*/5 * * * *", "America/New_York"),
    "delonet-n8n-workflows-sync": ("*/15 * * * *", "UTC"),
}


def entries():
    return {e.name: e for e in load_ledger(MIGRATION / "ledger.yaml").jobs if e.wave == "7.8"}


def test_wave2_manifests_history_and_readonly_snapshot_agree():
    ledger = entries()
    assert set(ledger) == set(WAVE) == {j["name"] for j in SNAPSHOT["jobs"]}
    for job in SNAPSHOT["jobs"]:
        name = job["name"]
        entry = ledger[name]
        path = MIGRATION / "manifests" / name / "candybar.toml"
        raw = tomllib.loads(path.read_text())["candybar"]
        manifest = load_manifest(path)
        assert raw == entry.candybar
        assert (manifest.schedule, manifest.timezone) == WAVE[name]
        assert manifest.runner == {"kind": "systemd", "unit": name + ".service"}
        assert job["runner"] == {"runner": manifest.runner, "entrypoint": None}
        definition = job["definition"]
        assert definition["id"] == entry.candybar_id
        assert (definition["schedule"], definition["timezone"]) == WAVE[name]
        assert definition["enabled"] and not definition["archived"]
        assert entry.status == "verified" and not entry.disable_pending
        assert [h.action for h in entry.history[:3]] == ["plan", "cutover", "verify"]
        assert entry.disable == [f"systemctl --user disable --now {name}.timer"]
        old = job["historicalReceipt"]
        assert old["id"] == entry.verification.invocation_id
        assert old["result"] == entry.verification.result
        for receipt in (old, job["currentReceipt"]):
            assert receipt["trigger"] == "scheduled"
            assert receipt["candybarId"] == entry.candybar_id
            tick = datetime.fromtimestamp(int(receipt["tickId"].split(":")[1]) * 60, UTC)
            assert list(fire_times(manifest.schedule, resolve_timezone(manifest.timezone),
                                   tick, tick + timedelta(minutes=1))) == [tick]
            assert receipt["result"] == ("fail" if entry.native_failing else "success")
            assert receipt["exitCode"] == (1 if entry.native_failing else 0)
            assert receipt["memoryPeakBytes"] > 0 and receipt["runtimeMs"] > 0
        assert job["currentReceipt"]["cpuSeconds"] > 0
        future = [r for r in job["nextRows"] if r["state"] != "past"]
        first = datetime.fromisoformat(future[0]["fireTime"])
        # The retained API rows are checked against the production schedule helper.
        assert next_fire(manifest.schedule, first, tz=resolve_timezone(manifest.timezone)) == first
        assert job["timerShow"]["exit"] == 0
        assert "ActiveState=inactive" in job["timerShow"]["stdout"]
        assert job["isEnabled"]["stdout"].strip() in {"disabled", "not-found"}
        assert not job["enablingLink"]


def test_wave2_deviations_and_later_skillex_recovery():
    ledger = entries()
    for entry in ledger.values():
        deviations = "\n".join(entry.deviations)
        if "OnUnitActiveSec" in entry.native.schedule:
            assert "phase not preserved" in deviations
        if "Persistent=true" in entry.native.schedule:
            assert "misfire coalesce-to-latest" in deviations
        if entry.native.jitter_s:
            assert "RandomizedDelaySec=30" in deviations
    guard = ledger["hermes-single-install-guard"]
    assert "boot re-arm dropped" in "\n".join(guard.deviations)
    skillex = ledger["skillex-hermes-resync"]
    assert skillex.native_failing
    assert skillex.history[-1].action == "source-of-truth"
    assert "deleted" in skillex.history[-1].detail
    assert "b3bd947f692a4e20cf0623d68f35abcfd5f1646a" in skillex.rollback[1]
    assert "rollback-units/skillex-hermes-resync.timer" in skillex.rollback[1]
    assert "skillex-hermes-resync.path" in "\n".join(skillex.deviations)
    assert "ActiveState=active" in SNAPSHOT["skillexPath"]["stdout"]
    assert "UnitFileState=enabled" in SNAPSHOT["skillexPath"]["stdout"]


@pytest.mark.parametrize("name", ["skillex-hermes-resync", "naipkins-registry-snapshot"])
@pytest.mark.parametrize("start,end", [
    ("2026-11-01T04:00:00+00:00", "2026-11-01T08:00:00+00:00"),
    ("2027-03-14T06:00:00+00:00", "2027-03-14T08:00:00+00:00"),
])
def test_wave2_wildcard_hour_cadence_survives_both_dst_boundaries(name, start, end):
    manifest = load_manifest(MIGRATION / "manifests" / name)
    begin, finish = datetime.fromisoformat(start), datetime.fromisoformat(end)
    minutes = {7, 22, 37, 52} if name.startswith("skillex") else set(range(0, 60, 5))
    expected = [begin + timedelta(minutes=i) for i in range(int((finish-begin).total_seconds()/60))
                if (begin + timedelta(minutes=i)).minute in minutes]
    actual = list(fire_times(manifest.schedule, resolve_timezone(manifest.timezone), begin, finish))
    assert actual == expected
    cadence = timedelta(minutes=15 if name.startswith("skillex") else 5)
    assert all(b - a == cadence for a, b in itertools.pairwise(actual))
    local = [d.astimezone(resolve_timezone(manifest.timezone)) for d in actual]
    if begin.month == 11:
        ones = [d for d in local if d.hour == 1]
        assert {d.utcoffset() for d in ones} == {timedelta(hours=-4), timedelta(hours=-5)}
    else:
        assert {d.hour for d in local} == {1, 3}


def _executable(path, text):
    path.write_text(text)
    path.chmod(0o755)


def _installer_commands(root, name, source):
    """Execute exact pinned Linux installer/block, with inert process boundaries."""
    home = root / "home"
    repo = home / "code" / name
    scripts = repo / "scripts"
    units = repo / "systemd"
    bin_dir = root / "bin"
    dest = home / ".config/systemd/user"
    for directory in (scripts, units, bin_dir, dest):
        directory.mkdir(parents=True, exist_ok=True)
    calls = root / "calls.jsonl"
    # Even an installer regression can only call this private recorder.
    _executable(bin_dir / "systemctl", "#!/usr/bin/python3\n"
                "import json,os,sys\n"
                "with open(os.environ['RECORD_CALLS'],'a') as f: f.write(json.dumps(sys.argv[1:])+'\\n')\n"
                "sys.exit(1 if 'is-enabled' in sys.argv else 0)\n")
    for command in ("journalctl", "node"):
        _executable(bin_dir / command, "#!/bin/sh\nexit 0\n")
    for unit in ("bloodbank-agent-hooks-health.service", "bloodbank-agent-hooks-health.timer"):
        (scripts / unit).write_text("[Unit]\n")
    for unit in ("holocene-pad-roster.service", "holocene-pad-roster.timer"):
        (scripts / unit).write_text("[Unit]\n")
    if name == "skillex":
        (scripts / "hermes-skillex-resync.py").write_text("raise SystemExit('must never execute')\n")
        for unit in ("skillex-hermes-resync.service", "skillex-hermes-resync.path"):
            (units / unit).write_text("[Unit]\n")
        subprocess.run(["git", "init", "-q", str(repo / "all-skills")], check=True,
                       capture_output=True, timeout=5)
        # Deleted timer link from an older install must be removed, not recreated.
        (dest / "skillex-hermes-resync.timer").symlink_to(units / "skillex-hermes-resync.timer")
    script = scripts / "install.sh"
    script.write_text(source.replace("{{config_root}}", str(repo)))
    env = {"HOME": str(home), "XDG_CONFIG_HOME": str(home / ".config"),
           "XDG_STATE_HOME": str(home / ".local/state"), "PATH": f"{bin_dir}:/usr/bin:/bin",
           "SYSTEMCTL": str(bin_dir / "systemctl"), "SKILLEX_RESYNC_OS": "Linux",
           "RECORD_CALLS": str(calls)}
    for _ in range(2):
        completed = subprocess.run(["bash", str(script), "install"], check=False, cwd=repo, env=env,
                                   text=True, capture_output=True, timeout=10)
        assert completed.returncode == 0, completed.stderr
    assert not (dest / "skillex-hermes-resync.timer").exists()
    assert not (dest / "skillex-hermes-resync.timer").is_symlink()
    return [json.loads(line) for line in calls.read_text().splitlines()]


def _assert_no_timer_activation(commands, name):
    for command in commands:
        if "enable" in command or "reenable" in command:
            assert name == "skillex" and command == [
                "--user", "enable", "--now", "skillex-hermes-resync.path"
            ], f"timer resurrection: {command}"
        assert not ("start" in command and any(arg.endswith(".timer") for arg in command)), command
    if name == "skillex":
        assert commands.count(["--user", "enable", "--now", "skillex-hermes-resync.path"]) == 2
        assert ["--user", "disable", "--now", "skillex-hermes-resync.timer"] in commands


INSTALLERS = ["bloodbank", "candystore", "holocene", "skillex", "naipkins", "delonet-n8n-workflows"]


@pytest.mark.parametrize("name", INSTALLERS)
def test_wave2_pinned_installer_does_not_resurrect_timer(tmp_path, name):
    guard = GUARDS[name]
    assert hashlib.sha256(guard["content"].encode()).hexdigest() == guard["sha256"]
    _assert_no_timer_activation(_installer_commands(tmp_path, name, guard["content"]), name)


@pytest.mark.parametrize("name", INSTALLERS)
def test_wave2_installer_probe_rejects_injected_resurrection(tmp_path, name):
    source = GUARDS[name]["content"] + "\nsystemctl --user enable --now forbidden.timer\n"
    commands = _installer_commands(tmp_path, name, source)
    with pytest.raises(AssertionError, match="timer resurrection"):
        _assert_no_timer_activation(commands, name)


def test_wave2_template_and_flume_follow_later_timer_deletion():
    paragraph = GUARDS["hermes-agent-template"]
    assert hashlib.sha256(paragraph["content"].encode()).hexdigest() == paragraph["sha256"]
    assert "deleted 2026-11-03" in paragraph["content"]
    provenance = SNAPSHOT["sourceProvenance"]
    assert all(s["guardAncestorOfRemoteExit"] == 0 for s in provenance["sources"])
    assert provenance["mirror"]["retirementAncestorExit"] == 0
    assert provenance["mirror"]["timerAtSubmodule"] == 128
    assert "deleted 2026-11-03" in provenance["mirror"]["docsAtSubmodule"]
    rollback = GUARDS["skillex-rollback"]
    assert hashlib.sha256(rollback["content"].encode()).hexdigest() == rollback["sha256"]
    assert "OnCalendar=*-*-* *:07,22,37,52:00" in rollback["content"]


@pytest.mark.parametrize("name", WAVE)
@pytest.mark.parametrize("failed", [False, True])
def test_wave2_executor_records_real_systemd_runner_outcomes(tmp_path, monkeypatch, name, failed):
    """Production consumer path, modeled systemd; never executes an owner job."""
    stub = Stub(tmp_path, monkeypatch)
    for key, value in {
        "CANDYBAR_SYSTEMCTL": stub.host.systemctl,
        "CANDYBAR_JOURNALCTL": stub.host.journalctl,
        "CANDYBAR_SYSTEMD_USER_DIR": str(stub.host.unit_dir),
        "XDG_RUNTIME_DIR": str(stub.host.runtime_dir),
        "CANDYBAR_NVIDIA_SMI": "",
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(systemd_runner, "GPU_SAMPLER", GpuSampler(binary=None))
    props = dict(RAN_OK)
    if failed:
        props.update(Result="exit-code", ExecMainStatus="1", ActiveState="failed")
    # Admission and post-run shows only; ensure_installed makes no show call.
    stub.set(show=[LOADED, props], start_rc=int(failed), journal="desk refused\n")
    manifest = load_manifest(MIGRATION / "manifests" / name)
    start = datetime(2026, 11, 29, 8, 0, tzinfo=UTC)
    fire = next_fire(manifest.schedule, start, tz=resolve_timezone(manifest.timezone))
    assert fire is not None
    command = make_command(name=name, tick_id=f"tick:{int(fire.timestamp())//60}")
    message = FakeMsg(command.model_dump_json().encode())
    store, bus = ClaimingStore(), FakeBus()

    async def entrypoint(_: UUID):
        return manifest.runner

    async def scenario():
        worker = Executor(by_key=store.by_key, entrypoint=entrypoint, record=store.record,
                          claim=store.claim, publish=bus.publish)
        await asyncio.wait_for(worker.handle_message(message), timeout=5)

    asyncio.run(scenario())
    assert len(store.claims) == len(store.records) == 1
    assert store.events == ["claim", "record"]
    record = store.records[0]
    assert record.result == ("fail" if failed else "success")
    assert record.exit_code == int(failed)
    assert record.memory_peak_bytes == 52428800 and record.cpu_seconds == 1.0
    assert stub.calls("start") == [["--user", "start", "--wait", name + ".service"]]
    assert message.acked == 1 and not message.naks
    assert 'CANDYBAR_TRIGGER="scheduled"' in stub.state["env_at_start"]
    assert f'CANDYBAR_TICK_ID="{command.data.tick_id}"' in stub.state["env_at_start"]
    if failed:
        assert "desk refused" in record.stderr_tail
        assert len(stub.calls("-o")) == 1
    else:
        assert stub.calls("-o") == []
