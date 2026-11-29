"""Wave 10 canonical-record and native-probe regressions; no live writes.

These tests exercise ledger loading and the production systemd native probe with
injected shell replies. They do not certify live API state, workload effects,
rollback executability, or historical failure parity; see dated evidence.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from candybar.migration.ledger import load_ledger
from candybar.migration.native import ShellResult, probe

LEDGER = Path(__file__).resolve().parents[1] / "deploy/migration/ledger.yaml"
IDS = {
    "systemd:tolt-forge-daily": ("0 */2 * * *", "tolt-forge-daily.service"),
    "systemd:tolt-items-daily": ("0 3 * * *", "tolt-items-daily.service"),
    "systemd:pr-crusher": ("0 3 * * *", "pr-crusher.service"),
    "systemd:honda-hunt-daily-check.timer": ("0 9 * * *", "honda-hunt-daily-check.service"),
    "systemd:delodocs-wiki-self-tuning-weekly.timer": (
        "45 8 * * 1", "delodocs-wiki-self-tuning-weekly.service"
    ),
}


def wave10():
    return {job.id: job for job in load_ledger(LEDGER).jobs if job.id in IDS}


def test_all_five_keep_exact_identity_provenance_and_rollback() -> None:
    jobs = wave10()
    assert set(jobs) == set(IDS)
    for key, (schedule, unit) in IDS.items():
        entry = jobs[key]
        assert entry.wave == "7.16"
        assert entry.candybar["schedule"] == schedule
        assert entry.candybar["timezone"] == "America/New_York"
        assert entry.candybar["runner"] == {"kind": "systemd", "unit": unit}
        assert entry.native.kind == "systemd-timer"
        assert entry.native.unit is not None and entry.native.unit.endswith(".timer")
        assert entry.source_of_truth.commit
        assert entry.disable and entry.rollback and entry.candybar_id
        actions = [event.action for event in entry.history]
        assert actions.index("plan") < actions.index("cutover")
    assert jobs["systemd:tolt-forge-daily"].native.jitter_s == 60
    assert jobs["systemd:tolt-items-daily"].native.jitter_s == 120
    assert jobs["systemd:pr-crusher"].native.jitter_s == 900
    for key in ("systemd:tolt-forge-daily", "systemd:tolt-items-daily"):
        commands = "\n".join(jobs[key].rollback)
        assert "git -C /home/delorenj/code/tolt/lost-things-forge show 0753cc4c" in commands
        assert "rollback-units" in commands
        assert "enable --now" in commands
    honda = jobs["systemd:honda-hunt-daily-check.timer"]
    assert honda.status == "decommissioned"
    assert any(event.action == "decommission" and event.outcome == "ok" for event in honda.history)

    # Wiki is observed cutover without verification on 2026-11-29 (dated
    # evidence), but an owner-authorized permanent retirement must remain legal.
    wiki = jobs["systemd:delodocs-wiki-self-tuning-weekly.timer"]
    assert wiki.status in {"cutover", "decommissioned", "verified"}
    if wiki.status == "decommissioned":
        assert any(event.action == "decommission" and event.outcome == "ok" and event.detail.strip()
                   for event in wiki.history)
    if wiki.status == "verified":
        assert wiki.verification.invocation_id
        # A future success may verify. A failure must carry a pre-cutover
        # baseline record; a generic native_failing flag is insufficient.
        assert wiki.verification.result == "success" or any(
            event.action == "baseline" and event.outcome == "fail"
            and event.detail.strip() and wiki.cutover_at is not None
            and event.at <= wiki.cutover_at for event in wiki.history
        ) or any(note.casefold().startswith("baseline:") and note.partition(":")[2].strip()
                 for note in wiki.deviations)


@pytest.mark.parametrize(
    ("enabled", "active", "enabled_rc", "active_rc", "expected"),
    [
        ("disabled", "inactive", 1, 3, "retired"),
        ("not-found", "unknown", 4, 4, "retired"),
        ("enabled", "inactive", 0, 3, "unknown"),
        ("disabled", "active", 1, 0, "active"),
        ("", "", 1, 1, "unknown"),
    ],
)
def test_production_native_probe_never_calls_enabled_inactive_timer_retired(
    enabled: str, active: str, enabled_rc: int, active_rc: int, expected: str
) -> None:
    native = wave10()["systemd:delodocs-wiki-self-tuning-weekly.timer"].native

    def shell(command: str) -> ShellResult:
        if command.startswith("systemctl --user is-enabled"):
            return ShellResult(enabled_rc, enabled)
        if command.startswith("systemctl --user is-active"):
            return ShellResult(active_rc, active)
        if command.startswith("systemctl --user list-timers"):
            return ShellResult(0, "[]")
        raise AssertionError(f"unexpected native probe command: {command}")

    state = probe(native, shell=shell)
    actual = "active" if state.active else "retired" if state.retired else "unknown"
    assert actual == expected


def test_native_failing_flag_is_not_same_cause_evidence() -> None:
    for entry in wave10().values():
        assert entry.native_failing is True
        if entry.status == "verified":
            assert entry.verification.invocation_id is not None
            assert any(event.action == "verify" for event in entry.history)
    # The historical verify result of the first three is fail; do not
    # relabel those failures as same-cause parity without native baseline joins.
    for key in ("systemd:tolt-forge-daily", "systemd:tolt-items-daily", "systemd:pr-crusher"):
        assert wave10()[key].verification.result == "fail"
