"""CAND-44 / Story 7.12 wave 6 reconciliation evidence.

Three layers, all isolated:

* Ledger contract pins read this repo's ``deploy/migration/ledger.yaml`` only
  (no host, no API): the four wave-7.12 entries keep the inventoried schedule,
  timezone, systemd runner, disable/rollback commands and recorded deviations.
* The systemd-runner verdict regressions drive the real runner against a stub
  ``systemctl``/``journalctl`` (reused from ``test_systemd_runner``) to prove
  pull-prod's ``SuccessExitStatus=75`` maps to a Candybar success and a
  non-listed exit maps to failure. Nothing live is started.
    The private source checks are optional in public CI, but **required** for
    host acceptance: CAND44_REQUIRE_PRIVATE=1 CAND44_SOURCE=/path/to/intelliforia
    uv run pytest -q tests/test_cand44_wave6_reconciliation.py. Missing source,
    missing provenance objects, changed consumed files or unpushed revision fail.
    No private source is committed; copies execute only with denied boundaries.
"""

from __future__ import annotations

import asyncio
import json
import os
import runpy
import shlex
import socket
import stat
import subprocess
import textwrap
import urllib.request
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
INTELLIFORIA = Path(os.environ.get("CAND44_SOURCE", "~/code/intelliforia")).expanduser()
# Last locally available pushed owner revision; all consumed files are also
# byte-checked against the deployed checkout during the dated live evidence audit.
PRIVATE_REV = "abbf0eaa88f3bf5842a5567ed11c8212079ad169"
REQUIRE_PRIVATE = os.environ.get("CAND44_REQUIRE_PRIVATE") == "1"
PRIVATE_FILES = (
    "infra/pull-prod/install.sh", "infra/pull-prod/intelliforia-repo-sync",
    "infra/pull-prod/systemd/intelliforia-pull-prod.service",
    "infra/pull-prod/systemd/intelliforia-pull-prod.timer",
    "infra/client-health/install.sh",
    "infra/client-health/systemd/intelliforia-client-health.service",
    "infra/client-health/systemd/intelliforia-client-health.timer",
    "infra/client-health/systemd/intelliforia-client-health-monday.service",
    "infra/client-health/systemd/intelliforia-client-health-monday.timer",
    "infra/staging/systemd/intelliforia-staging-track-main.service",
    "infra/staging/systemd/intelliforia-staging-track-main.timer",
    "infra/staging/track-main.sh", "infra/staging/lib.sh", "infra/staging/README.md",
    "scripts/client_health.py", "mise.toml",
)


@pytest.fixture()
def private_provenance():
    """Optional public CI; required host mode fails absent or untrusted input.

    Every consumed byte must match a named pushed git revision. Private code
    stays private; installers and behavioral consumers execute copies only.
    """
    if not INTELLIFORIA.is_dir():
        if REQUIRE_PRIVATE:
            pytest.fail("required CAND44_SOURCE missing")
        pytest.skip("optional private-source acceptance; enable CAND44_REQUIRE_PRIVATE=1 on host")
    for rel in PRIVATE_FILES:
        obj = subprocess.run(
            ["git", "-C", str(INTELLIFORIA), "show", f"{PRIVATE_REV}:{rel}"],
            capture_output=True, check=False, timeout=10,
        )
        assert obj.returncode == 0, f"required provenance object missing: {rel}"
        assert (INTELLIFORIA / rel).read_bytes() == obj.stdout, f"uncommitted/wrong source: {rel}"
    pushed = subprocess.run(
        ["git", "-C", str(INTELLIFORIA), "merge-base", "--is-ancestor", PRIVATE_REV, "origin/main"],
        capture_output=True, check=False, timeout=10,
    )
    assert pushed.returncode == 0, "private source revision not in origin/main"


@pytest.fixture()
def private_source(tmp_path, private_provenance):
    root = tmp_path / "source"
    for rel in PRIVATE_FILES:
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes((INTELLIFORIA / rel).read_bytes())
    return root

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


def test_wave6_verified_receipts() -> None:
    """Ledger verification proves terminal execution, not notification delivery."""
    ledger = _ledger()
    for inventory_id, _, _ in WAVE6.values():
        entry = ledger.entry(inventory_id)
        assert entry.status == "verified"
        assert entry.verification.result == "success"
        assert entry.verification.invocation_id is not None
        assert any(
            event.action == "verify" and event.outcome == "ok" and "scheduled" in event.detail
            for event in entry.history
        )
    monday = ledger.entry(WAVE6["intelliforia-client-health-monday"][0])
    assert str(monday.verification.invocation_id) == "a401a6d8-d4bd-5bde-8417-d542480fabef"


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

needs_intelliforia = pytest.mark.usefixtures("private_provenance")

SYSTEMCTL_STUB = textwrap.dedent(
    """\
    #!/usr/bin/env bash
    echo "$*" >> "$STUB_CALLS"
    if [[ "$*" == *daemon-reload* ]]; then exit 0; fi
    if [[ "$*" == *is-enabled* ]]; then exit "${STUB_TIMER_ENABLED:-1}"; fi
    exit 97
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
def test_pull_prod_installer_never_enables_the_timer(tmp_path: Path, private_source: Path) -> None:
    env, calls = _sandbox(tmp_path)
    proc = subprocess.run(
        ["bash", str(private_source / "infra" / "pull-prod" / "install.sh")],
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
def test_pull_prod_installer_refuses_to_leave_an_enabled_timer(tmp_path: Path, private_source: Path) -> None:
    env, calls = _sandbox(tmp_path, timer_enabled="0")  # pretend the timer is enabled
    proc = subprocess.run(
        ["bash", str(private_source / "infra" / "pull-prod" / "install.sh")],
        check=False,
        env=env,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 1
    assert "WARNING" in proc.stderr and "candybar owns this schedule" in proc.stderr
    _no_enable_call(calls)


@needs_intelliforia
def test_client_health_installer_never_enables_and_preserves_cait_choice(tmp_path: Path, private_source: Path) -> None:
    env, calls = _sandbox(tmp_path)
    dest = _dest(env)
    dest.mkdir(parents=True)
    # The owner flipped Cait delivery on for the nightly job; a re-install must
    # keep that choice rather than resetting it to the repo default 0.
    (dest / "intelliforia-client-health.service").write_text(
        "[Service]\nEnvironment=CLIENT_HEALTH_NOTIFY_CAIT=1\n"
    )
    proc = subprocess.run(
        ["bash", str(private_source / "infra" / "client-health" / "install.sh")],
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
def test_client_health_installer_refuses_to_leave_an_enabled_timer(tmp_path: Path, private_source: Path) -> None:
    env, calls = _sandbox(tmp_path, timer_enabled="0")
    proc = subprocess.run(
        ["bash", str(private_source / "infra" / "client-health" / "install.sh")],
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
    text = _active_directives((INTELLIFORIA / rel).read_text())
    for needle in required:
        assert needle in text, f"{rel} lost active {needle!r}"


@needs_intelliforia
def test_notify_cait_and_op_token_flow_are_unchanged_in_source() -> None:
    """AC6: the ntfy destination and op:// token resolution stay in the
    unchanged script; Cait delivery stays gated on CLIENT_HEALTH_NOTIFY_CAIT."""
    script = (INTELLIFORIA / "scripts" / "client_health.py").read_text()
    # Static endpoints are supporting evidence, never proof of delivery.
    assert 'NTFY_URL = "https://ntfy.delo.sh/Intelliforia"' in script
    assert 'NTFY_TOKEN_REF = "op://DeLoSecrets/' in script


def _active_directives(text: str) -> str:
    return "\n".join(line.strip() for line in text.splitlines()
                     if line.strip() and not line.lstrip().startswith(("#", ";")))


def _deny(*args, **kwargs):
    raise AssertionError("forbidden live transport/process boundary")


@needs_intelliforia
def test_cait_guard_executes_source_with_inversion_control(private_source, monkeypatch):
    monkeypatch.setenv("CLIENT_HEALTH_NOTIFY_CAIT", "0")
    monkeypatch.setattr(socket, "socket", _deny)
    monkeypatch.setattr(urllib.request, "urlopen", _deny)
    monkeypatch.setattr(subprocess, "run", _deny)
    path = private_source / "scripts/client_health.py"

    def assert_no_cait(module):
        calls = []
        assert module["deliver"]("fixture", "synthetic", priority=2, tags="test", to_cait=True,
                                 dry_run=False, ntfy=lambda *a: True,
                                 cait=lambda *a: calls.append("cait")) is True
        assert calls == [], "Cait was sent at env=0"

    assert_no_cait(runpy.run_path(str(path)))
    original = path.read_text()
    assert '.strip() == "1"' in original
    path.write_text(original.replace('.strip() == "1"', '.strip() != "1"'))
    with pytest.raises(AssertionError, match="Cait was sent"):
        assert_no_cait(runpy.run_path(str(path)))


@needs_intelliforia
@pytest.mark.parametrize("status,accepted", [(201, True), (503, False)])
def test_actual_ntfy_consumer_resolves_reference_and_checks_acceptance(
    private_source, monkeypatch, status, accepted
):
    """Exercise source request construction without reading a token or sending."""
    monkeypatch.setattr(socket, "socket", _deny)
    monkeypatch.setattr(urllib.request, "urlopen", _deny)
    monkeypatch.setattr(subprocess, "run", _deny)
    module = runpy.run_path(str(private_source / "scripts/client_health.py"))
    consumer = module["send_ntfy"]
    refs = []

    def resolve(ref):
        refs.append(ref)
        return "synthetic-not-a-credential"

    monkeypatch.setitem(consumer.__globals__, "_op_read", resolve)
    requests = []

    class Response:
        def __enter__(self):
            self.status = status
            return self

        def __exit__(self, *args):
            return False

    def opener(request, timeout):
        requests.append(request)
        assert timeout == 20
        return Response()

    assert consumer("fixture", "synthetic", 2, "test", opener=opener) is accepted
    assert refs == [module["NTFY_TOKEN_REF"]]
    assert refs[0].startswith("op://DeLoSecrets/")
    (request,) = requests
    assert request.full_url == "https://ntfy.delo.sh/Intelliforia"
    assert request.method == "POST"
    assert request.data == b"synthetic"
    assert request.get_header("Authorization") == "Bearer synthetic-not-a-credential"


@needs_intelliforia
def test_monday_exit_zero_is_not_delivery_proof(private_source, monkeypatch, tmp_path):
    monkeypatch.setenv("CLIENT_HEALTH_NOTIFY_CAIT", "0")
    monkeypatch.setattr(socket, "socket", _deny)
    monkeypatch.setattr(urllib.request, "urlopen", _deny)
    monkeypatch.setattr(subprocess, "run", _deny)
    module = runpy.run_path(str(private_source / "scripts/client_health.py"))
    # Synthetic, empty-client snapshot; no private/client data is read.
    (tmp_path / "2026-11-23.json").write_text(json.dumps({
        "generated_at": "2026-11-23T13:00:00Z", "organizations": [],
    }))
    calls = []
    def refused(*args):
        calls.append("ntfy-refused")
        return False
    assert module["run_summary"](tmp_path, datetime(2026, 11, 23, 13, 30), False,
                                 refused, _deny) == 0
    assert calls == ["ntfy-refused"]  # exit 0 even when nothing was delivered


def _behavior_shell(tmp_path, states):
    root = tmp_path / "behavior"
    root.mkdir()
    bin_dir = root / "bin"
    bin_dir.mkdir()
    for tool in ("readlink", "dirname", "mkdir", "flock"):
        (bin_dir / tool).symlink_to(f"/usr/bin/{tool}")
    def executable(name, body):
        path = bin_dir / name
        path.write_text("#!/bin/bash\n" + body)
        path.chmod(0o700)
    executable("systemctl", '''
[[ "$*" == "--user is-active"*"intelliforia-pull-prod.service" ]] || exit 96
n=0; [[ ! -f "$STATE_COUNT" ]] || read -r n < "$STATE_COUNT"
IFS=, read -ra states <<< "$FAKE_STATES"
state="${states[$n]:-inactive}"
printf '%s' "$((n+1))" > "$STATE_COUNT"
printf '%s\\n' "$state"
[[ "$state" == active ]]
''')
    executable("sleep", 'printf "wait\\n" >> "$SLEEPS"\n')
    for tool in ("ssh", "git", "docker", "curl", "wget", "op", "mise", "repo-sync"):
        executable(tool, 'printf "DENIED:%s\\n" "${0##*/}" >> "$DENIED"; exit 97\n')
    env = {"PATH": str(bin_dir), "HOME": str(root), "XDG_STATE_HOME": str(root / "state"),
           "FAKE_STATES": states, "STATE_COUNT": str(root / "count"),
           "SLEEPS": str(root / "sleeps"), "DENIED": str(root / "denied"),
           "STAGING_TRACK_REPO_SYNC": str(bin_dir / "repo-sync"),
           "STAGING_TRACK_CLONE": str(root / "no-clone")}
    return root, env


def _assert_wait(unit_text, tmp_path, states, waits):
    active = _active_directives(unit_text)
    commands = [line.split("=", 1)[1] for line in active.splitlines()
                if line.startswith("ExecStartPre=")]
    assert len(commands) == 1, "missing active ExecStartPre wait"
    root, env = _behavior_shell(tmp_path, states)
    args = shlex.split(commands[0])
    assert args[:2] == ["/bin/sh", "-c"] and len(args) == 3
    proc = subprocess.run(args, env=env, capture_output=True, text=True, check=False, timeout=5)
    assert proc.returncode == 0
    actual = (root / "sleeps").read_text().splitlines() if (root / "sleeps").exists() else []
    assert len(actual) == waits
    assert not (root / "denied").exists()


@needs_intelliforia
@pytest.mark.parametrize("states,waits", [("active,active,inactive", 2), ("inactive", 0)])
def test_health_wait_consumes_active_directive(private_source, tmp_path, states, waits):
    unit = (private_source / "infra/client-health/systemd/intelliforia-client-health.service").read_text()
    normal = tmp_path / "normal"
    normal.mkdir()
    _assert_wait(unit, normal, states, waits)
    negative = tmp_path / "negative"
    negative.mkdir()
    with pytest.raises(AssertionError, match="missing active ExecStartPre"):
        _assert_wait(unit.replace("ExecStartPre=", "#ExecStartPre="), negative, states, waits)


@needs_intelliforia
@pytest.mark.parametrize("state", ["active", "activating", "inactive"])
def test_staging_actual_script_stands_down_before_sync(private_source, tmp_path, state):
    root, env = _behavior_shell(tmp_path, state)
    script = private_source / "infra/staging/track-main.sh"
    proc = subprocess.run(["/bin/bash", str(script)], env=env, capture_output=True,
                          text=True, check=False, timeout=5)
    if state != "inactive":
        assert proc.returncode == 0
        assert "not touching staging mid-refresh" in proc.stdout
        assert not (root / "denied").exists()
        # Negative control: remove the guard call only, execute the entire
        # private copy again; it must reach the denied sync instead.
        script.write_text(script.read_text().replace("if nightly_refresh_running; then", "if false; then"))
        proc = subprocess.run(["/bin/bash", str(script)], env=env, capture_output=True,
                              text=True, check=False, timeout=5)
    assert proc.returncode != 0
    assert (root / "denied").read_text().splitlines() == ["DENIED:repo-sync"]


@needs_intelliforia
def test_required_rollback_paths_exist_in_independent_sources():
    for name in WAVE6:
        expected = f"/home/delorenj/.config/systemd/user/{name}.timer"
        entry = _ledger().entry(WAVE6[name][0])
        assert entry.native.unit_file == expected
        assert entry.rollback == [f"systemctl --user enable --now {expected}"]
        assert Path(expected).is_file(), f"rollback source missing: {name}"
        if name == "intelliforia-pull-prod":
            owner = "pull-prod"
        elif name == "intelliforia-staging-track-main":
            owner = "staging"
        else:
            owner = "client-health"
        source = INTELLIFORIA / f"infra/{owner}/systemd/{name}.timer"
        # Compare active timer directives, not old explanatory comments.
        assert _active_directives(Path(expected).read_text()) == _active_directives(source.read_text())
