"""Wave 10 canonical-record safety checks; no live clocks or API writes.

These are source-contract regressions, not proof that a live scheduler or workload
is healthy. The dated CAND-48 evidence carries the live readbacks separately.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from candybar.migration.ledger import load_ledger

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


def check_live_readback(entry, row: dict, timer: dict) -> None:
    """Fail closed on a dual clock, a missing timer probe or registration drift."""
    assert row["id"] == entry.candybar_id
    assert row["name"] == entry.candybar["name"]
    assert row["schedule"] == entry.candybar["schedule"]
    assert row["timezone"] == entry.candybar["timezone"]
    assert row["runner"] == entry.candybar["runner"]
    assert timer["unit"] == entry.native.unit
    assert timer["active"] is False
    if entry.status == "decommissioned":
        assert row["archived"] is True and row["enabled"] is False
    else:
        # A paused post-cutover row is not a completed verification even when
        # the historical ledger has status=verified or cutover.
        assert row["archived"] is False and row["enabled"] is True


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
    assert jobs["systemd:honda-hunt-daily-check.timer"].status == "decommissioned"
    assert jobs["systemd:delodocs-wiki-self-tuning-weekly.timer"].status == "cutover"
    assert jobs["systemd:delodocs-wiki-self-tuning-weekly.timer"].verification.invocation_id is None


def test_readback_rejects_paused_cutover_and_duplicate_native() -> None:
    entry = wave10()["systemd:delodocs-wiki-self-tuning-weekly.timer"]
    row = {
        "id": entry.candybar_id,
        "name": entry.candybar["name"],
        "schedule": entry.candybar["schedule"],
        "timezone": entry.candybar["timezone"],
        "runner": entry.candybar["runner"],
        "enabled": True,
        "archived": False,
    }
    timer = {"unit": entry.native.unit, "active": False}
    check_live_readback(entry, row, timer)
    with pytest.raises(AssertionError):
        check_live_readback(entry, {**row, "enabled": False, "archived": True}, timer)
    with pytest.raises(AssertionError):
        check_live_readback(entry, row, {**timer, "active": True})
    with pytest.raises(KeyError):
        check_live_readback(entry, row, {"unit": entry.native.unit})
    with pytest.raises(AssertionError):
        check_live_readback(entry, {**row, "runner": {"kind": "exec"}}, timer)


def failure_parity(scheduled: dict, native_baseline: dict | None) -> bool:
    """A failure flag alone never supplies a native error-signature join."""
    if native_baseline is None or scheduled.get("trigger") != "scheduled":
        return False
    return (
        scheduled.get("result") == native_baseline.get("result") == "fail"
        and bool(native_baseline.get("error_signature"))
        and native_baseline["error_signature"] in (scheduled.get("stderrTail") or "")
    )


def test_historical_native_failing_does_not_prove_failure_parity() -> None:
    for entry in wave10().values():
        assert entry.native_failing is True
        if entry.status == "verified":
            assert entry.verification.invocation_id is not None
            assert entry.verification.result == "fail"
            assert any(event.action == "verify" for event in entry.history)
    scheduled = {"trigger": "scheduled", "result": "fail", "stderrTail": "missing wiki_curator.py"}
    assert not failure_parity(scheduled, None)
    assert not failure_parity(scheduled, {"result": "fail", "error_signature": "Hermes timeout"})
    assert failure_parity(scheduled, {"result": "fail", "error_signature": "missing wiki_curator.py"})
    assert not failure_parity({**scheduled, "trigger": "manual"},
                              {"result": "fail", "error_signature": "missing wiki_curator.py"})
