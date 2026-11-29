"""CAND-44 / Story 7.12 wave 6 reconciliation evidence.

Three layers, all isolated:

* Ledger contract pins read this repo's ``deploy/migration/ledger.yaml`` only
  (no host, no API): the four wave-7.12 entries keep the inventoried schedule,
  timezone, systemd runner, disable/rollback commands and recorded deviations.
* The systemd-runner verdict regressions drive the real runner against a stub
  ``systemctl``/``journalctl`` (reused from ``test_systemd_runner``) to prove
  pull-prod's ``SuccessExitStatus=75`` maps to a Candybar success and a
  non-listed exit maps to failure. Nothing live is started.
* Installer-guard and unit-chain pins execute the real IntelliForia install
  scripts with a stub ``systemctl`` on PATH, a private HOME and a private
  XDG_CONFIG_HOME; they skip when the IntelliForia checkout is absent. No live
  unit, timer, notification or reinstall is touched.
"""

from __future__ import annotations

import asyncio
import os
import stat
import subprocess
import textwrap
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest

from candybar.dispatcher.schedule import fire_times
from candybar.executor.systemd_runner import run_systemd
from candybar.executor.worker import resolve_outcome
from candybar.migration.ledger import load_ledger
from candybar.runners import SystemdRunner
from test_systemd_runner import LOADED, RAN_OK, Stub

ROOT = Path(__file__).resolve().parents[1]
NY = "America/New_York"
SOURCE_COMMIT = "9ff09c5d1237ebed21522078ec12368068aa2958"
INTELLIFORIA = Path("~/code/intelliforia").expanduser()

WAVE6 = {
    "intelliforia-pull-prod": (
        "systemd:intelliforia-pull-prod.timer",
        "15 4 * * *",
        "intelliforia-pull-prod.service",
    ),
    "intelliforia-client-health": (
        "systemd:intelliforia-client-health.timer",
        "30 5 * * *",
        "intelliforia-client-health.service",
    ),
    "intelliforia-client-health-monday": (
        "systemd:intelliforia-client-health-monday.timer",
        "30 8 * * 1",
        "intelliforia-client-health-monday.service",
    ),
    "intelliforia-staging-track-main": (
        "systemd:intelliforia-staging-track-main.timer",
        "5 7 * * 1-5",
        "intelliforia-staging-track-main.service",
    ),
}


def _ledger():
    return load_ledger(ROOT / "deploy/migration/ledger.yaml")


def test_exact_wave6_membership() -> None:
    ledger = _ledger()
    assert {e.id for e in ledger.jobs if e.wave == "7.12"} == {v[0] for v in WAVE6.values()}


@pytest.mark.parametrize("name,contract", sorted(WAVE6.items()))
def test_wave6_ledger_contract(name: str, contract: tuple[str, str, str]) -> None:
    inventory_id, schedule, unit = contract
    entry = _ledger().entry(inventory_id)
    definition = entry.manifest
    assert definition.name == name
    assert definition.schedule == schedule
    assert definition.timezone == NY
    assert definition.runner == {"kind": "systemd", "unit": unit}
    assert entry.disable == [f"systemctl --user disable --now {entry.native.unit}"]
    # AD-21: systemd rollback enables by resolved unit-file path, never by name.
    assert entry.rollback == [f"systemctl --user enable --now {entry.native.unit_file}"]
    assert entry.source_of_truth.repo == "IntelliForia/intelliforia"
    assert entry.source_of_truth.commit == SOURCE_COMMIT
    assert entry.disable_pending is False
    assert any(event.action == "cutover" and event.outcome == "ok" for event in entry.history)


def test_wave6_verified_receipts_and_monday_gap() -> None:
    """Three entries carry scheduled-success receipts; Monday's receipt is the
    reconciliation gap CAND-44 resolves from API history in the spec evidence
    (invocation a401a6d8-d4bd-5bde-8417-d542480fabef, scheduled 2026-11-02
    13:30Z success, plus 11-09/11-16/11-23). Until the ledger verify update is
    applied by the ledger owner, the entry must truthfully stay at ``cutover``
    with a null receipt — never a fabricated pass."""
    ledger = _ledger()
    for inventory_id, _, _ in (
        WAVE6["intelliforia-pull-prod"],
        WAVE6["intelliforia-client-health"],
        WAVE6["intelliforia-staging-track-main"],
    ):
        entry = ledger.entry(inventory_id)
        assert entry.status == "verified"
        assert entry.verification.result == "success"
        assert entry.verification.invocation_id is not None
        assert any(
            event.action == "verify" and event.outcome == "ok" and "scheduled" in event.detail
            for event in entry.history
        )
    monday = ledger.entry(WAVE6["intelliforia-client-health-monday"][0])
    if monday.status == "cutover":
        assert monday.verification.invocation_id is None
        assert monday.verification.result is None
    else:
        assert monday.status == "verified"
        assert monday.verification.result == "success"


def test_wave6_deviations_preserve_native_semantics() -> None:
    ledger = _ledger()
    pull = ledger.entry(WAVE6["intelliforia-pull-prod"][0])
    assert any("RandomizedDelaySec=15m dropped" in d for d in pull.deviations)
    assert any("Persistent=true" in d and "coalesce" in d for d in pull.deviations)
    health = ledger.entry(WAVE6["intelliforia-client-health"][0])
    assert any("RandomizedDelaySec=300 dropped" in d for d in health.deviations)
    assert any("Persistent=true" in d for d in health.deviations)
    staging = ledger.entry(WAVE6["intelliforia-staging-track-main"][0])
    assert any("Persistent=true" in d for d in staging.deviations)
    # Monday was non-persistent with no jitter: nothing to deviate.
    monday = ledger.entry(WAVE6["intelliforia-client-health-monday"][0])
    assert monday.deviations == []
    assert "Persistent=false" in monday.native.schedule


@pytest.mark.parametrize(
    "day,offset", [(datetime(2026, 11, 1, tzinfo=UTC), 5), (datetime(2027, 3, 14, tzinfo=UTC), 4)]
)
@pytest.mark.parametrize("name", ["intelliforia-pull-prod", "intelliforia-client-health"])
def test_wave6_fixed_wall_times_across_new_york_dst(name: str, day: datetime, offset: int) -> None:
    _, schedule, _ = WAVE6[name]
    minute, hour = map(int, schedule.split()[:2])
    end = day.replace(hour=23, minute=59)
    assert list(fire_times(schedule, ZoneInfo(NY), day, end)) == [
        day.replace(hour=hour + offset, minute=minute)
    ]


@pytest.mark.parametrize(
    "day,offset", [(datetime(2026, 11, 2, tzinfo=UTC), 5), (datetime(2027, 3, 15, tzinfo=UTC), 4)]
)
def test_staging_weekday_wall_time_across_new_york_dst(day: datetime, offset: int) -> None:
    """Both DST transitions fall on Sundays, so the weekday pin uses the
    Mondays next to them: 07:05 New York is 12:05Z in EST and 11:05Z in EDT."""
    _, schedule, _ = WAVE6["intelliforia-staging-track-main"]
    end = day.replace(hour=23, minute=59)
    assert list(fire_times(schedule, ZoneInfo(NY), day, end)) == [
        day.replace(hour=7 + offset, minute=5)
    ]


def test_wave6_monday_wall_time_matches_the_recorded_first_fire() -> None:
    """Monday 08:30 America/New_York after the 2026-11-01 DST end is 13:30Z —
    exactly the first fire recorded at cutover and by the scheduled receipts."""
    _, schedule, _ = WAVE6["intelliforia-client-health-monday"]
    monday = datetime(2026, 11, 2, tzinfo=UTC)
    fires = list(fire_times(schedule, ZoneInfo(NY), monday, monday.replace(hour=23, minute=59)))
    assert fires == [monday.replace(hour=13, minute=30)]
    tuesday = datetime(2026, 11, 3, tzinfo=UTC)
    assert list(fire_times(schedule, ZoneInfo(NY), tuesday, tuesday.replace(hour=23, minute=59))) == []


# ---------------------------------------------------------------------------
# AC6: the systemd-runner verdict for pull-prod's SuccessExitStatus=75.

PULL_IDS = {"invocation_id": uuid4(), "candybar_id": uuid4(), "trigger": "scheduled", "tick_id": "tick:7.12"}
PULL_RUNNER = SystemdRunner(kind="systemd", unit="intelliforia-pull-prod.service")


@pytest.fixture()
def stub(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Stub:
    return Stub(tmp_path, monkeypatch)


def _run_pull_fixture(stub: Stub, props: dict[str, str], **state: Any):
    stub.set(show=[LOADED, props], **state)
    return asyncio.run(run_systemd(runner=PULL_RUNNER, host=stub.host, **PULL_IDS))


def test_pull_prod_success_exit_status_75_is_a_candybar_success(stub: Stub) -> None:
    """The droplet-unreachable ExecStartPost exit is 75, listed in the unit's
    SuccessExitStatus, so systemd reports Result=success with
    ExecMainStatus=75. The runner must record success — never fail a job
    systemd itself calls successful."""
    ok75 = {**RAN_OK, "Result": "success", "ExecMainStatus": "75", "ActiveState": "inactive"}
    outcome = _run_pull_fixture(stub, ok75)
    assert outcome.exit_code == 0
    assert outcome.detail is None
    assert resolve_outcome(outcome).success is True
    assert stub.calls("-o") == []  # no journal fetch for a success


def test_pull_prod_a_non_listed_exit_is_a_failure(stub: Stub) -> None:
    """An exit not in SuccessExitStatus (e.g. 1) makes systemd report
    Result=exit-code; the runner must record a failure with the status and a
    journal tail."""
    failed = {**RAN_OK, "Result": "exit-code", "ExecMainStatus": "1", "ActiveState": "failed"}
    outcome = _run_pull_fixture(stub, failed, start_rc=1, journal="pull-prod boom\nlast line\n")
    assert outcome.exit_code == 1
    assert "Result=exit-code" in (outcome.detail or "")
    assert outcome.stderr_tail.startswith("pull-prod boom")
    assert resolve_outcome(outcome).success is False
    (journal,) = stub.calls("-o")
    assert f"_SYSTEMD_INVOCATION_ID={RAN_OK['InvocationID']}" in journal


# ---------------------------------------------------------------------------
# AC4/AC5: installer guards and unit-chain pins against the IntelliForia
# source checkout (read-only there; executed only in a private sandbox).

needs_intelliforia = pytest.mark.skipif(
    not (INTELLIFORIA / "infra" / "pull-prod" / "install.sh").exists(),
    reason="IntelliForia checkout not present on this host",
)

SYSTEMCTL_STUB = textwrap.dedent(
    """\
    #!/usr/bin/env bash
    echo "$*" >> "$STUB_CALLS"
    if [[ "$*" == *daemon-reload* ]]; then exit 0; fi
    if [[ "$*" == *is-enabled* ]]; then exit "${STUB_TIMER_ENABLED:-1}"; fi
    exit 0
    """
)


def _sandbox(tmp_path: Path, timer_enabled: str = "1") -> tuple[dict[str, str], Path]:
    """Private HOME/XDG_CONFIG_HOME and a stub systemctl that never enables.

    ``timer_enabled`` is the exit code for ``is-enabled``: "0" pretends the
    timer is enabled, "1" pretends it is disabled."""
    stub_dir = tmp_path / "bin"
    stub_dir.mkdir()
    stub = stub_dir / "systemctl"
    stub.write_text(SYSTEMCTL_STUB)
    stub.chmod(stub.stat().st_mode | stat.S_IXUSR)
    calls = tmp_path / "calls.log"
    env = dict(os.environ)
    env.update(
        {
            "PATH": f"{stub_dir}:{env['PATH']}",
            "HOME": str(tmp_path / "home"),
            "XDG_CONFIG_HOME": str(tmp_path / "config"),
            "STUB_CALLS": str(calls),
            "STUB_TIMER_ENABLED": timer_enabled,
        }
    )
    (tmp_path / "home").mkdir()
    # install.sh copies the repo-sync helper into ~/.local/bin without creating
    # it; on the real host that directory already exists.
    (tmp_path / "home" / ".local" / "bin").mkdir(parents=True)
    return env, calls


def _dest(env: dict[str, str]) -> Path:
    return Path(env["XDG_CONFIG_HOME"]) / "systemd" / "user"


def _no_enable_call(calls: Path) -> None:
    lines = calls.read_text().splitlines() if calls.exists() else []
    for line in lines:
        tokens = line.split()
        assert "enable" not in tokens, f"installer re-enabled a native clock: {line}"
        assert "is-enabled" in line or "daemon-reload" in line, f"unexpected systemctl use: {line}"


@needs_intelliforia
def test_pull_prod_installer_never_enables_the_timer(tmp_path: Path) -> None:
    env, calls = _sandbox(tmp_path)
    proc = subprocess.run(
        ["bash", str(INTELLIFORIA / "infra" / "pull-prod" / "install.sh")],
        check=False,
        env=env,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    assert "timer intentionally NOT enabled" in proc.stdout
    dest = _dest(env)
    assert (dest / "intelliforia-pull-prod.service").exists()
    assert (dest / "intelliforia-pull-prod.timer").exists()  # kept for rollback
    _no_enable_call(calls)


@needs_intelliforia
def test_pull_prod_installer_refuses_to_leave_an_enabled_timer(tmp_path: Path) -> None:
    env, calls = _sandbox(tmp_path, timer_enabled="0")  # pretend the timer is enabled
    proc = subprocess.run(
        ["bash", str(INTELLIFORIA / "infra" / "pull-prod" / "install.sh")],
        check=False,
        env=env,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 1
    assert "WARNING" in proc.stderr and "candybar owns this schedule" in proc.stderr
    _no_enable_call(calls)


@needs_intelliforia
def test_client_health_installer_never_enables_and_preserves_cait_choice(tmp_path: Path) -> None:
    env, calls = _sandbox(tmp_path)
    dest = _dest(env)
    dest.mkdir(parents=True)
    # The owner flipped Cait delivery on for the nightly job; a re-install must
    # keep that choice rather than resetting it to the repo default 0.
    (dest / "intelliforia-client-health.service").write_text(
        "[Service]\nEnvironment=CLIENT_HEALTH_NOTIFY_CAIT=1\n"
    )
    proc = subprocess.run(
        ["bash", str(INTELLIFORIA / "infra" / "client-health" / "install.sh")],
        check=False,
        env=env,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    assert "timers intentionally NOT enabled" in proc.stdout
    nightly = (dest / "intelliforia-client-health.service").read_text()
    assert "Environment=CLIENT_HEALTH_NOTIFY_CAIT=1" in nightly
    monday = (dest / "intelliforia-client-health-monday.service").read_text()
    assert "Environment=CLIENT_HEALTH_NOTIFY_CAIT=0" in monday
    assert (dest / "intelliforia-client-health.timer").exists()
    assert (dest / "intelliforia-client-health-monday.timer").exists()
    _no_enable_call(calls)


@needs_intelliforia
def test_client_health_installer_refuses_to_leave_an_enabled_timer(tmp_path: Path) -> None:
    env, calls = _sandbox(tmp_path, timer_enabled="0")
    proc = subprocess.run(
        ["bash", str(INTELLIFORIA / "infra" / "client-health" / "install.sh")],
        check=False,
        env=env,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 1
    assert "WARNING" in proc.stderr
    _no_enable_call(calls)


@needs_intelliforia
def test_staging_timer_and_docs_mark_the_timer_retired() -> None:
    timer = (INTELLIFORIA / "infra" / "staging" / "systemd" / "intelliforia-staging-track-main.timer").read_text()
    assert "RETIRED" in timer and "candybar migrate rollback" in timer
    assert "OnCalendar=Mon..Fri *-*-* 07:05:00" in timer  # schedule evidence kept for rollback
    readme = (INTELLIFORIA / "infra" / "staging" / "README.md").read_text()
    assert "Do NOT `systemctl --user enable --now intelliforia-staging-track-main.timer`" in readme


@needs_intelliforia
@pytest.mark.parametrize(
    "rel,required",
    [
        (
            "infra/pull-prod/systemd/intelliforia-pull-prod.service",
            [
                "SuccessExitStatus=75",
                "ExecStartPost=/home/delorenj/.local/state/intelliforia-pull-prod/repo/infra/staging/refresh-data.sh",
                "TimeoutStartSec=3600",
                "Nice=10",
                "IOSchedulingClass=idle",
            ],
        ),
        (
            "infra/client-health/systemd/intelliforia-client-health.service",
            [
                "ExecStartPre=/bin/sh -c 'while systemctl --user is-active --quiet intelliforia-pull-prod.service; do sleep 30; done'",
                "Environment=CLIENT_HEALTH_NOTIFY_CAIT=0",
                "TimeoutStartSec=3600",
                "Nice=10",
                "IOSchedulingClass=idle",
            ],
        ),
        (
            "infra/client-health/systemd/intelliforia-client-health-monday.service",
            [
                "--summary",
                "Environment=CLIENT_HEALTH_NOTIFY_CAIT=0",
                "TimeoutStartSec=300",
            ],
        ),
        (
            "infra/staging/systemd/intelliforia-staging-track-main.service",
            [
                "ExecStart=/home/delorenj/.local/state/intelliforia-pull-prod/repo/infra/staging/track-main.sh",
                "TimeoutStartSec=2700",
                "Nice=10",
                "IOSchedulingClass=idle",
            ],
        ),
    ],
)
def test_service_chain_directives_are_unchanged(rel: str, required: list[str]) -> None:
    text = (INTELLIFORIA / rel).read_text()
    for needle in required:
        assert needle in text, f"{rel} lost {needle!r}"


@needs_intelliforia
def test_notify_cait_and_op_token_flow_are_unchanged_in_source() -> None:
    """AC6: the ntfy destination and op:// token resolution stay in the
    unchanged script; Cait delivery stays gated on CLIENT_HEALTH_NOTIFY_CAIT."""
    script = (INTELLIFORIA / "scripts" / "client_health.py").read_text()
    assert 'NTFY_URL = "https://ntfy.delo.sh/Intelliforia"' in script
    assert 'NTFY_TOKEN_REF = "op://DeLoSecrets/' in script
    assert 'NOTIFY_CAIT_ENV = "CLIENT_HEALTH_NOTIFY_CAIT"' in script
    assert '"1"' in script  # Cait only when the env is exactly "1"


