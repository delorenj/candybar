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
from copy import deepcopy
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
        _assert_effect_evidence(job)
        future = [r for r in job["nextRows"] if r["state"] != "past"]
        first = datetime.fromisoformat(future[0]["fireTime"])
        # The retained API rows are checked against the production schedule helper.
        assert next_fire(manifest.schedule, first, tz=resolve_timezone(manifest.timezone)) == first
        assert job["timerShow"]["exit"] == 0
        assert "ActiveState=inactive" in job["timerShow"]["stdout"]
        assert job["isEnabled"]["stdout"].strip() in {"disabled", "not-found"}
        assert not job["enablingLink"]


EFFECT_MARKERS = {
    "bloodbank-agent-hooks-health": (
        "hook-health: wrote holocene:tooling:stat:agent-hook-tests (status=critical)",
        "hook-health: wrote artifact /home/delorenj/code/33GOD/bloodbank/",
        "hook-telemetry: critical",
    ),
    "candystore-project-sync": ("project:sync {'directories': 1997", "1997 directories: 1685 resolved"),
    "holocene-pad-roster": ('"event":"roster_written"', '"agents":61'),
    "hermes-single-install-guard": ("hermes-single-install: OK",),
    "skillex-hermes-resync": (
        "61 strict desks (3 refused, 58 current)",
        "refused - Skillex-only profile contains unowned entry .archive.",
    ),
    "naipkins-registry-snapshot": ("registry snapshot ok: 57 project(s)",),
    "delonet-n8n-workflows-sync": ("export: 92 workflows (59 active, 21 archived), 96 files, 0 removed",),
}


def _assert_effect_evidence(job):
    """Guard retained effect/cause evidence, not live delivery or upstream truth."""
    name = job["name"]
    receipt = job["currentReceipt"]
    window = job.get("journalWindow")
    assert window, f"missing effect journal: {name}"
    start = datetime.fromisoformat(receipt["startedAt"])
    end = datetime.fromisoformat(receipt["finishedAt"])
    assert datetime.fromisoformat(window["since"]) == start, "receipt window start"
    assert datetime.fromisoformat(window["until"]) == end + timedelta(seconds=1), "receipt window end"
    lines = window["selectedLines"]
    assert 0 < len(lines) <= window["lineCount"], "missing effect lines"
    for line in lines:
        instant = datetime.fromisoformat(line.split()[0])
        assert start <= instant <= end + timedelta(seconds=1), "effect outside receipt window"
    text = "\n".join(lines)
    for marker in EFFECT_MARKERS[name]:
        assert marker in text, f"missing effect marker: {name}: {marker}"
    if name == "skillex-hermes-resync":
        expected = "unit skillex-hermes-resync.service failed: Result=exit-code, exit status 1"
        for key in ("historicalReceipt", "currentReceipt"):
            fact = job[key]
            assert fact["errorMessage"] == expected, "unrelated Skillex failure"
            assert "refused - Skillex-only profile contains unowned entry" in fact["stderrTail"], (
                "missing desk-refusal cause"
            )
        assert "61 strict desks (3 refused, 58 current)" in receipt["stderrTail"], "no-change outcome"
    if name == "delonet-n8n-workflows-sync":
        context = job["effectContext"]
        source = context["source"]
        assert hashlib.sha256(source.encode()).hexdigest() == context["sourceSha256"]
        assert "if git diff --cached --quiet; then\n  exit 0\nfi" in source
        assert "git commit -q" in source and "git push -q origin main" in source
        assert context["stagedDiff"]["exit"] == 0 and context["stagedDiff"]["stdout"] == ""
        assert datetime.fromisoformat(context["lastCommitAt"]) < start
        assert context["verdict"] == "bounded-no-change-inference-not-upstream-proof"


@pytest.mark.parametrize("name", WAVE)
def test_wave2_retained_effect_and_cause_are_receipt_joined(name):
    _assert_effect_evidence(next(j for j in SNAPSHOT["jobs"] if j["name"] == name))


@pytest.mark.parametrize("name", WAVE)
@pytest.mark.parametrize("mutation", ["missing-window", "missing-effect", "wrong-time"])
def test_wave2_effect_evidence_rejects_missing_or_unjoined_effects(name, mutation):
    job = deepcopy(next(j for j in SNAPSHOT["jobs"] if j["name"] == name))
    if mutation == "missing-window":
        job.pop("journalWindow")
    elif mutation == "missing-effect":
        job["journalWindow"]["selectedLines"] = [
            line for line in job["journalWindow"]["selectedLines"] if " systemd[" in line
        ]
    else:
        job["journalWindow"]["since"] = "2000-01-01T00:00:00+00:00"
    with pytest.raises(AssertionError, match="missing effect|receipt window"):
        _assert_effect_evidence(job)


@pytest.mark.parametrize("key", ["historicalReceipt", "currentReceipt"])
@pytest.mark.parametrize("mutation", ["unrelated-error", "unrelated-stderr"])
def test_wave2_skillex_cause_cannot_be_replaced_by_another_exit1(key, mutation):
    job = deepcopy(next(j for j in SNAPSHOT["jobs"] if j["name"] == "skillex-hermes-resync"))
    field = "errorMessage" if mutation == "unrelated-error" else "stderrTail"
    job[key][field] = "unrelated missing executable"
    with pytest.raises(AssertionError, match="unrelated Skillex|missing desk-refusal"):
        _assert_effect_evidence(job)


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


TIMER_ACTIVATION_VERBS = {
    "start", "restart", "try-restart", "reload-or-restart", "reload-or-try-restart",
    "force-reload", "condrestart", "isolate", "try-reload-or-restart",
    "enable", "reenable", "preset", "preset-all", "link", "revert", "add-wants", "add-requires",
}


def _assert_no_timer_activation(commands, name):
    for command in commands:
        if "enable" in command or "reenable" in command:
            assert name == "skillex" and command == [
                "--user", "enable", "--now", "skillex-hermes-resync.path"
            ], f"timer resurrection: {command}"
        if any(arg.endswith(".timer") for arg in command):
            assert not TIMER_ACTIVATION_VERBS.intersection(command), f"timer resurrection: {command}"
        assert "preset-all" not in command, f"timer resurrection: {command}"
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


@pytest.mark.parametrize("name", ["bloodbank", "skillex"])
@pytest.mark.parametrize("verb", sorted(TIMER_ACTIVATION_VERBS))
def test_wave2_installer_probe_rejects_restart_family_and_reenable_verbs(tmp_path, name, verb):
    source = GUARDS[name]["content"]
    unit = "bloodbank-agent-hooks-health.timer" if name == "bloodbank" else "skillex-hermes-resync.timer"
    if name == "skillex":
        anchor = 'ctl enable --now "${ENABLED[@]}"'
        assert source.count(anchor) == 1
        source = source.replace(anchor, anchor + f"\n  ctl {verb} {unit}")
    else:
        source += f"\nsystemctl --user {verb} {unit}\n"
    commands = _installer_commands(tmp_path, name, source)
    assert ["--user", verb, unit] in commands, "mutation never reached recorder"
    with pytest.raises(AssertionError, match="timer resurrection"):
        _assert_no_timer_activation(commands, name)


def test_wave2_deleted_hermes_timer_is_an_unresolved_recovery_gap():
    entry = entries()["hermes-single-install-guard"]
    job = next(j for j in SNAPSHOT["jobs"] if j["name"] == entry.name)
    assert job["recoverySourceExists"] is False
    assert entry.rollback == [
        "systemctl --user enable --now /home/delorenj/.config/systemd/user/hermes-single-install-guard.timer"
    ]
    pinned = GUARDS["hermes-rollback-proposal"]
    assert pinned["commit"] == "fb2d8fd78e6b3e958254cd4bf3e1a574436bf022"
    assert hashlib.sha256(pinned["content"].encode()).hexdigest() == pinned["sha256"]
    assert "OnUnitActiveSec=15min" in pinned["content"]
    assert "never enable this timer" in pinned["content"]
    # A valid historical blob is a proposal, not a repaired ledger or live fallback.
    assert SNAPSHOT["acceptanceBlockers"]["AC3"] == "unresolved-stale-hermes-recovery-command"
    assert SNAPSHOT["acceptanceBlockers"]["AC7"] == "unmet-owner-contract-decision-required"


def test_wave2_digest_normalization_is_explicit():
    provenance = SNAPSHOT["sourceProvenance"]
    assert provenance["currentGuardSha256Encoding"] == "sha256(git-show-text.strip().encode('utf-8'))"
    blob = GUARDS["bloodbank"]["content"]
    bloodbank = next(s for s in provenance["sources"] if s["repo"] == "delorenj/bloodbank")
    assert hashlib.sha256(blob.strip().encode()).hexdigest() == bloodbank["currentGuardSha256"]
    assert hashlib.sha256(blob.encode()).hexdigest() == GUARDS["bloodbank"]["sha256"]
    assert bloodbank["currentGuardSha256"] != GUARDS["bloodbank"]["sha256"]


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
