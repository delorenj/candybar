"""Wave 9 read-only registry contract; live probes require CANDYBAR_WAVE9_LIVE=1.

Deterministic checks run in CI without reaching the host. Optional live checks
compare registry definitions and terminal scheduled receipts, not report effects.
"""

from __future__ import annotations

import io
import json
import os
import urllib.error
import urllib.request
from contextlib import contextmanager
from email.message import Message

import pytest

API = os.environ.get("CANDYBAR_API_URL", "http://127.0.0.1:8700")
EXPECTED = {
    "dev-journal-nightly": ("0 6 * * *", "exec", "/home/delorenj/code/infra/scripts/dev-journal-hermes-nightly.sh"),
    "dev-journal-ensure-nightly": ("15 6 * * *", "systemd", "dev-journal-ensure-nightly.service"),
    "dev-journal-reconcile": ("0 * * * *", "systemd", "dev-journal-reconcile.service"),
    "sync-daily-reports-to-s3": ("30 6 * * *", "systemd", "sync-daily-reports-to-s3.service"),
    "jev-rollup-cadence": ("*/10 * * * *", "exec", "/home/delorenj/.agents/tools/jev-clairic/hermes/jev-rollup-cadence.sh"),
}


def _get(path: str):
    with urllib.request.urlopen(f"{API}{path}", timeout=5) as resp:
        return json.loads(resp.read().decode())


def _registry():
    payload = _get("/candybars")
    if not isinstance(payload, list):
        raise TypeError("/candybars must return a list")
    if any(not isinstance(item, dict) or not isinstance(item.get("name"), str) for item in payload):
        raise ValueError("/candybars has invalid entries")
    return {c["name"]: c for c in payload}


def _runner(candybar_id: str):
    payload = _get(f"/candybars/{candybar_id}/runner")
    if not isinstance(payload, dict) or not isinstance(payload.get("runner"), dict):
        raise TypeError("runner response missing runner object")
    return payload["runner"]


def _terminal_scheduled(payload):
    """Return finished scheduled receipts; an in-progress row is not a failure."""
    if not isinstance(payload, dict) or not isinstance(payload.get("invocations"), list):
        raise TypeError("invocations response missing list")
    return [
        row for row in payload["invocations"]
        if isinstance(row, dict) and row.get("trigger") == "scheduled"
        and row.get("result") in ("success", "fail") and row.get("finishedAt")
    ]


def _live_registry():
    if os.environ.get("CANDYBAR_WAVE9_LIVE") != "1":
        pytest.skip("set CANDYBAR_WAVE9_LIVE=1 for read-only live registry probes")
    try:
        return _registry()
    except urllib.error.URLError as exc:
        # HTTPError subclasses URLError; a responding API with 403/500 is not unavailable.
        if isinstance(exc, urllib.error.HTTPError):
            raise
        pytest.skip(f"registry connection unavailable at {API}: {exc}")


@pytest.fixture(scope="module")
def live_registry():
    return _live_registry()


def test_registry_fixture_reads_success(monkeypatch):
    @contextmanager
    def response(*_args, **_kwargs):
        yield io.BytesIO(b'[{"name":"dev-journal-nightly","id":"one"}]')

    monkeypatch.setattr(urllib.request, "urlopen", response)
    assert _registry()["dev-journal-nightly"]["id"] == "one"


@pytest.mark.parametrize("status", [403, 500])
def test_registry_http_errors_are_not_skipped(monkeypatch, status):
    def error(*_args, **_kwargs):
        raise urllib.error.HTTPError(f"{API}/candybars", status, "bad response", Message(), None)

    monkeypatch.setattr(urllib.request, "urlopen", error)
    monkeypatch.setenv("CANDYBAR_WAVE9_LIVE", "1")
    with pytest.raises(urllib.error.HTTPError) as exc:
        _live_registry()
    assert exc.value.code == status


@pytest.mark.parametrize("body", [b'{bad', b'{}', b'[{"id":"missing-name"}]'])
def test_registry_malformed_response_fails(monkeypatch, body):
    @contextmanager
    def response(*_args, **_kwargs):
        yield io.BytesIO(body)

    monkeypatch.setattr(urllib.request, "urlopen", response)
    monkeypatch.setenv("CANDYBAR_WAVE9_LIVE", "1")
    with pytest.raises((TypeError, ValueError, json.JSONDecodeError)):
        _live_registry()


def test_connection_refusal_skips_only_when_live_opted_in(monkeypatch):
    def refused(*_args, **_kwargs):
        raise urllib.error.URLError(ConnectionRefusedError("not listening"))

    monkeypatch.setattr(urllib.request, "urlopen", refused)
    monkeypatch.setenv("CANDYBAR_WAVE9_LIVE", "1")
    with pytest.raises(pytest.skip.Exception):
        _live_registry()


def test_not_opted_in_never_calls_network(monkeypatch):
    def forbidden(*_args, **_kwargs):
        raise AssertionError("unexpected network access")

    monkeypatch.setattr(urllib.request, "urlopen", forbidden)
    monkeypatch.delenv("CANDYBAR_WAVE9_LIVE", raising=False)
    with pytest.raises(pytest.skip.Exception):
        _live_registry()


def test_terminal_scheduled_ignores_active_and_manual():
    rows = _terminal_scheduled({"invocations": [
        {"id": "active", "trigger": "scheduled", "result": None},
        {"id": "manual", "trigger": "manual", "result": "success", "finishedAt": "now"},
        {"id": "done", "trigger": "scheduled", "result": "fail", "finishedAt": "now"},
    ]})
    assert [row["id"] for row in rows] == ["done"]
    assert _terminal_scheduled({"invocations": [{"trigger": "scheduled", "result": None}]}) == []


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_live_definition(live_registry, name):
    schedule, kind, target = EXPECTED[name]
    assert name in live_registry
    row = live_registry[name]
    assert (row["schedule"], row["timezone"], row["enabled"]) == (
        schedule, "America/New_York", True,
    )
    runner = _runner(row["id"])
    assert runner["kind"] == kind
    assert (runner["argv"] == [target] if kind == "exec" else runner["unit"] == target)


def test_live_jev_rollup_route(live_registry):
    runner = _runner(live_registry["jev-rollup-cadence"]["id"])
    assert runner["env"]["TZ"] == "America/New_York"
    on_failure = " ".join(runner["on_failure"])
    assert "telegram:7564050286" in on_failure
    assert "CANDYBAR_FAILURE_MESSAGE" in on_failure


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_live_has_terminal_scheduled_receipt(live_registry, name):
    cid = live_registry[name]["id"]
    assert _terminal_scheduled(_get(f"/candybars/{cid}/invocations?limit=10")), (
        f"{name}: no terminal scheduled receipt in latest ten; existence alone does not prove effects"
    )
