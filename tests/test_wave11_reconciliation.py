"""CAND-49: offline Wave 11 contract regressions (no live jobs or secrets)."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

import pytest

from candybar.executor.hermes_runner import hermes_argv, parse_result_line
from candybar.migration.ledger import load_ledger
from candybar.runners import HermesRunner

ROOT = Path(__file__).resolve().parents[1]
LEDGER = ROOT / "deploy/migration/ledger.yaml"
MANIFESTS = ROOT / "deploy/migration/manifests"
IDS = {
    "hermes:33god-pm:777c511a009c": "crank-beat",
    "hermes:33god-pm:f3db72089593": "aperture-lane-beat",
    "hermes:delodocs-pm:fc39bd8b33c8": "delodocs-triage-second-pass",
    "hermes:dumply:8aecd027dbd0": "dumply-daily-story",
    "hermes:peter-griffin:b240575fae0c": "token-usage-report",
    "hermes:peter-griffin:3684c5aa8eac": "token-optimization",
}


def _entries():
    entries = [e for e in load_ledger(LEDGER).jobs if e.wave == "7.17"]
    assert {e.id for e in entries} == set(IDS)
    return entries


def _manifest(name: str) -> dict:
    return tomllib.loads((MANIFESTS / name / "candybar.toml").read_text())["candybar"]


def _snapshot_errors(manifest: dict, api: dict, runner: dict, native: dict | None) -> list[str]:
    """Compare one read-only observation, not a re-registration instruction."""
    errors = []
    for key in ("name", "schedule", "timezone"):
        if manifest[key] != api.get(key):
            errors.append(key)
    if manifest["runner"] != runner:
        errors.append("runner")
    if not api.get("archived") and api.get("enabled"):
        if native is None or native.get("scheduler") != "external":
            errors.append("native pin")
        if native is None or not native.get("enabled") or native.get("state") == "paused":
            errors.append("inactive target")
    return errors


def test_six_original_mappings_have_committed_manifests_and_exact_rollback():
    for entry in _entries():
        m = _manifest(IDS[entry.id]) if entry.status != "decommissioned" else entry.candybar
        assert m == entry.candybar
        profile, job_id = entry.id.split(":")[1:]
        assert m["runner"]["kind"] == "hermes"
        assert m["runner"]["profile"] == profile
        assert m["runner"]["job_id"] == job_id
        assert m["timezone"] in {"America/New_York", "UTC"}
        assert entry.rollback == [
            f'"$HOME/.local/bin/hermes" -p {profile} cron edit {job_id} --scheduler internal'
        ]
        argv = hermes_argv(HermesRunner.model_validate(m["runner"]))
        assert argv[1:] == ["-p", profile, "cron", "run", job_id,
                            "--wait", "--timeout", str(m["runner"]["timeout_s"])]
        assert entry.source_of_truth.commit


def test_cutover_history_orders_all_pins_before_all_enables():
    events = {
        e.id: {outcome: [h.at for h in e.history if h.outcome == outcome]
               for outcome in ("registered-disabled", "pinned-external", "ok")}
        for e in _entries()
    }
    for by_outcome in events.values():
        assert len(by_outcome["registered-disabled"]) == 1
        assert len(by_outcome["pinned-external"]) == 1
        # Other later 'ok' events (verify/decommission) cannot be substituted.
        assert by_outcome["registered-disabled"][0] < by_outcome["pinned-external"][0]
    cutover = {e.id: e.cutover_at for e in _entries()}
    assert max(v["pinned-external"][0] for v in events.values()) < min(cutover.values())
    for entry in _entries():
        assert entry.verification is not None
        assert entry.cutover_at is not None
        assert entry.verification.at is not None
        assert entry.cutover_at < entry.verification.at
        assert any(h.action == "cutover" and h.outcome == "ok" and h.at == entry.cutover_at
                   for h in entry.history)


@pytest.mark.parametrize("mutation,expected", [
    ("schedule", ["schedule"]),
    ("runner", ["runner"]),
    ("pin", ["native pin"]),
    ("paused", ["inactive target"]),
    ("archived", ["schedule"]),
])
def test_snapshot_comparison_never_calls_an_enabled_but_unrunnable_job_healthy(mutation, expected):
    manifest = {"name": "fixture", "schedule": "0 9 * * *", "timezone": "UTC",
                "runner": {"kind": "hermes", "profile": "fixture", "job_id": "abc", "timeout_s": 60}}
    api = {"name": "fixture", "schedule": "0 9 * * *", "timezone": "UTC",
           "enabled": True, "archived": False}
    native = {"scheduler": "external", "enabled": True, "state": "scheduled"}
    assert _snapshot_errors(manifest, api, manifest["runner"], native) == []
    runner = dict(manifest["runner"])
    if mutation == "schedule":
        api["schedule"] = "0 10 * * *"
    elif mutation == "runner":
        runner["job_id"] = "other"
    elif mutation == "pin":
        native["scheduler"] = "internal"
    elif mutation == "paused":
        native.update(enabled=False, state="paused")
    else:
        # An archived job has no active native requirement, but its definition
        # still needs reconciling instead of being silently treated as current.
        api["archived"] = True
        api["schedule"] = "0 10 * * *"
    assert _snapshot_errors(manifest, api, runner, native) == expected


def test_metering_separates_genuine_usage_from_a_monitor_skip():
    model_result = parse_result_line("cron-run-result: " + json.dumps({
        "status": "completed", "execution_id": "fixture-attempt",
        "input_tokens": 1200, "output_tokens": 47, "total_tokens": 9000,
    }))
    assert model_result and model_result.metrics.token_spend == 1247
    skipped = parse_result_line('cron-run-result: {"status":"completed","input_tokens":0,"output_tokens":0}')
    assert skipped and skipped.metrics.token_spend == 0
    assert parse_result_line("no attempt result") is None
