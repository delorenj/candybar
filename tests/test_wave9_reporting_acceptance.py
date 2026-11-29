"""CAND-47 / Wave 9 (7.15) live acceptance: Dev Journal chain + jev-rollup.

Read-only contract checks against the running Candybar API. These tests never
invoke, pause, resume or edit any job; they assert the registered definitions
still match the migration contract and that scheduled (not manual) invocations
exist. Skipped when the API is unreachable so CI without a live registry stays
green.
"""

from __future__ import annotations

import json
import os
import urllib.request

import pytest

API = os.environ.get("CANDYBAR_API_URL", "http://127.0.0.1:8700")

EXPECTED = {
    "dev-journal-nightly": {
        "schedule": "0 6 * * *",
        "runner_kind": "exec",
        "argv": ["/home/delorenj/code/infra/scripts/dev-journal-hermes-nightly.sh"],
    },
    "dev-journal-ensure-nightly": {
        "schedule": "15 6 * * *",
        "runner_kind": "systemd",
        "unit": "dev-journal-ensure-nightly.service",
    },
    "dev-journal-reconcile": {
        "schedule": "0 * * * *",
        "runner_kind": "systemd",
        "unit": "dev-journal-reconcile.service",
    },
    "sync-daily-reports-to-s3": {
        "schedule": "30 6 * * *",
        "runner_kind": "systemd",
        "unit": "sync-daily-reports-to-s3.service",
    },
    "jev-rollup-cadence": {
        "schedule": "*/10 * * * *",
        "runner_kind": "exec",
        "argv": ["/home/delorenj/.agents/tools/jev-clairic/hermes/jev-rollup-cadence.sh"],
    },
}


def _get(path: str):
    with urllib.request.urlopen(f"{API}{path}", timeout=5) as resp:
        return json.loads(resp.read().decode())


def _candybars() -> dict[str, dict]:
    try:
        data = _get("/candybars")
    except OSError:
        pytest.skip(f"candybar API unreachable at {API}")
    items = data if isinstance(data, list) else data.get("candybars", data.get("items", []))
    return {c["name"]: c for c in items}


def _runner(candybar_id: str) -> dict:
    payload = _get(f"/candybars/{candybar_id}/runner")
    return payload.get("runner", payload)


@pytest.fixture(scope="module")
def registry() -> dict[str, dict]:
    return _candybars()


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_wave9_definition_matches_contract(registry, name):
    spec = EXPECTED[name]
    assert name in registry, f"{name} not registered"
    c = registry[name]
    assert c["schedule"] == spec["schedule"]
    assert c["timezone"] == "America/New_York"
    assert c["enabled"] is True
    runner = _runner(c["id"])
    assert runner["kind"] == spec["runner_kind"]
    if spec["runner_kind"] == "exec":
        assert runner["argv"] == spec["argv"]
    else:
        assert runner["unit"] == spec["unit"]


def test_jev_rollup_tz_and_failure_route(registry):
    runner = _runner(registry["jev-rollup-cadence"]["id"])
    assert runner["env"].get("TZ") == "America/New_York"
    on_failure = " ".join(str(a) for a in runner.get("on_failure", []))
    assert "telegram:7564050286" in on_failure
    assert "CANDYBAR_FAILURE_MESSAGE" in on_failure


def test_nightly_chain_next_fire_order(registry):
    """06:00 nightly, 06:15 ensure, 06:30 sync — the local sequence is by schedule."""
    order = ["dev-journal-nightly", "dev-journal-ensure-nightly", "sync-daily-reports-to-s3"]
    minutes = []
    for name in order:
        minute, hour = registry[name]["schedule"].split()[:2]
        minutes.append(int(hour) * 60 + int(minute))
    assert minutes == sorted(minutes), f"chain out of order: {minutes}"


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_wave9_has_scheduled_invocations(registry, name):
    cid = registry[name]["id"]
    inv = _get(f"/candybars/{cid}/invocations?limit=10")
    items = inv if isinstance(inv, list) else inv.get("invocations", inv.get("items", []))
    scheduled = [i for i in items if i.get("trigger") == "scheduled"]
    assert scheduled, f"{name}: no scheduled invocations in last 10"
    # Terminal results only: every recorded scheduled invocation reached a result.
    assert all(i.get("result") in ("success", "fail") for i in scheduled)
