"""Acceptance regressions added after independent review of c2444bb.

All tool and state paths are private. Real jq/date run; curl never opens a socket.
"""
from __future__ import annotations

import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from test_watchdog import CANARY, SCRIPT, Rig, fresh_inv

FAULTS = [
    "healthz-http", "healthz-timeout", "executor", "missing-canary", "missing-invocations",
    "stale", "wedged", "failed-result", "literal-none-result", "literal-null-result",
    "missing-time", "invalid-time", "future-time", "wrong-time-type", "missing-result",
    "wrong-result-type", "wrong-finished-type", "blank-time", "relative-now", "relative-ago",
    *[f"{endpoint}-{fault}" for endpoint in ("candybars", "invocations")
      for fault in ("http", "timeout", "malformed", "trailing-junk", "two-documents",
                    "empty", "wrong-type", "wrong-row", "nul-inside", "nul-trailing")],
]


def healthy(rig: Rig) -> None:
    for p in rig.knobs.glob("*_rc"):
        p.unlink()
    rig.set_healthz(200)
    rig.set_candybars([CANARY])
    rig.set_invocations([fresh_inv()])
    rig.set_unit(True)


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    r = Rig(tmp_path)
    healthy(r)
    return r


def inject(rig: Rig, case: str) -> None:
    if case == "healthz-http":
        rig.set_healthz(503)
    elif case == "healthz-timeout":
        # curl's timeout exit without a body: no network or real timeout wait.
        (rig.knobs / "healthz_rc").write_text("28")
    elif case == "executor":
        rig.set_unit(False)
    elif case == "missing-canary":
        rig.set_candybars([])
    elif case == "missing-invocations":
        rig.set_invocations([])
    elif case in ("stale", "wedged"):
        row = fresh_inv(age_s=600)
        if case == "wedged":
            row.update(result=None, finishedAt=None)
        rig.set_invocations([row])
    elif case in ("failed-result", "literal-none-result", "literal-null-result"):
        result = {"failed-result": "fail", "literal-none-result": "none", "literal-null-result": "null"}[case]
        rig.set_invocations([fresh_inv(result=result)])
    elif case in ("blank-time", "relative-now", "relative-ago"):
        row = fresh_inv()
        row["startedAt"] = {"blank-time": "   ", "relative-now": "now", "relative-ago": "0 seconds ago"}[case]
        rig.set_invocations([row])
    elif case in ("missing-time", "invalid-time", "future-time", "wrong-time-type",
                  "missing-result", "wrong-result-type", "wrong-finished-type"):
        row = fresh_inv()
        if case == "missing-time":
            del row["startedAt"]
        elif case == "missing-result":
            del row["result"]
        else:
            field, value = {
                "invalid-time": ("startedAt", "not-a-time"),
                "future-time": ("startedAt", (datetime.now(UTC) + timedelta(hours=1)).isoformat()),
                "wrong-time-type": ("startedAt", 123),
                "wrong-result-type": ("result", {}),
                "wrong-finished-type": ("finishedAt", []),
            }[case]
            row[field] = value
        rig.set_invocations([row])
    else:
        endpoint, fault = case.split("-", 1)
        p = rig.knobs / f"{endpoint}.json"
        if fault in ("http", "timeout"):
            # Valid partial body must not survive a nonzero curl exit.
            (rig.knobs / f"{endpoint}_rc").write_text("22" if fault == "http" else "28")
        elif fault in ("nul-inside", "nul-trailing"):
            data = p.read_bytes()
            if fault == "nul-trailing":
                data += b"\x00"
            elif endpoint == "candybars":
                data = data.replace(b"watchdog-canary", b"watchdog-\x00canary")
            else:
                data = data.replace(b"success", b"suc\x00cess")
            # Rejecting control: parse the exact original bytes, no shell capture.
            direct = subprocess.run(["jq", "-es", "."], input=data, capture_output=True, check=False)
            assert direct.returncode != 0
            p.write_bytes(data)
        elif fault == "malformed":
            p.write_text("BROKEN")
        elif fault == "trailing-junk":
            p.write_text(p.read_text() + "BROKEN")
        elif fault == "two-documents":
            p.write_text(p.read_text() + p.read_text())
        elif fault == "empty":
            p.write_text("")
        elif fault == "wrong-type":
            p.write_text('{}' if endpoint == "candybars" else '{"invocations":{}}')
        elif fault == "wrong-row":
            p.write_text('[42]' if endpoint == "candybars" else '{"invocations":[42]}')
        else:
            pytest.fail(f"unhandled fault {case}")


@pytest.mark.parametrize("case", FAULTS)
def test_failure_suppression_stamp_and_recovery(rig: Rig, case: str) -> None:
    assert rig.run().returncode == 0
    stamp = rig.state / "ok"
    os.utime(stamp, ns=(1_000_000_000, 1_000_000_000))
    before = stamp.stat().st_mtime_ns
    (rig.knobs / "requests").write_text("")
    inject(rig, case)
    for _ in range(3):
        cp = rig.run()
        assert cp.returncode == 0, cp.stderr
        assert stamp.stat().st_mtime_ns == before
        assert (rig.state / "state").read_text() == "fail\n"
    expected = "healthz" if case.startswith("healthz") else "executor" if case == "executor" else "canary"
    assert rig.page_log().count("candybar DOWN") == 1
    assert expected in rig.page_log()
    if case.startswith("invocations-"):
        assert (rig.knobs / "requests").read_text().count("/invocations?") == 3
    healthy(rig)
    for _ in range(2):
        assert rig.run().returncode == 0
    assert rig.page_log().count("candybar DOWN") == 1
    assert rig.page_log().count("candybar RECOVERED") == 1
    assert stamp.stat().st_mtime_ns > before
    assert (rig.state / "state").read_text() == "ok\n"
    assert not (rig.state / "failing").exists()


@pytest.mark.parametrize("fractional", [False, True])
@pytest.mark.parametrize("zone", ["Z", "+00:00", "-05:00", "+05:30"])
@pytest.mark.parametrize("pending", [False, True])
def test_absolute_api_timestamp_forms_stay_healthy(
    rig: Rig, fractional: bool, zone: str, pending: bool,
) -> None:
    instant = datetime.now(UTC) - timedelta(seconds=30)
    offset = {"Z": 0, "+00:00": 0, "-05:00": -300, "+05:30": 330}[zone]
    wall = instant + timedelta(minutes=offset)
    started = wall.strftime("%Y-%m-%dT%H:%M:%S")
    if fractional:
        started += wall.strftime(".%f")
    started += zone
    row = fresh_inv()
    row.update(startedAt=started, result=None if pending else "success",
               finishedAt=None if pending else started)
    rig.set_invocations([row])
    for _ in range(2):
        cp = rig.run()
        assert cp.returncode == 0, cp.stderr
        assert rig.stamped()
        assert rig.page_log() == ""


def test_sender_failure_logs_attempt_not_delivery(rig: Rig) -> None:
    (rig.knobs / "sender_fail").touch()
    rig.set_unit(False)
    first = rig.run()
    assert first.returncode == 0
    assert "page send failed (candybar DOWN)" in first.stderr
    assert (rig.state / "state").read_text() == "fail\n"
    assert rig.run().stderr == ""  # no retry until transition despite failed delivery
    assert rig.page_log().count("candybar DOWN") == 1  # attempts, not arrival receipts
    rig.set_unit(True)
    recovery = rig.run()
    assert recovery.returncode == 0
    assert "page send failed (candybar RECOVERED)" in recovery.stderr


def test_atomic_replace_preserves_complete_records(rig: Rig) -> None:
    """Hardlinks retain the old complete record only if writes replace the inode."""
    assert rig.run().returncode == 0
    old_state = rig.tmp / "old-state"
    old_state.hardlink_to(rig.state / "state")
    rig.set_unit(False)
    assert rig.run().returncode == 0
    assert old_state.read_text() == "ok\n"
    assert (rig.state / "state").read_text() == "fail\n"
    old_failing = rig.tmp / "old-failing"
    old_failing.hardlink_to(rig.state / "failing")
    previous = old_failing.read_text()
    rig.set_healthz(503)
    assert rig.run().returncode == 0
    assert old_failing.read_text() == previous
    assert "healthz" in (rig.state / "failing").read_text()
    assert not list(rig.state.glob(".*.tmp.*"))


@pytest.mark.parametrize("target", ["state", "failing"])
def test_atomic_regression_detects_private_direct_write(tmp_path: Path, target: str) -> None:
    original = SCRIPT.read_text()
    before, after = {
        "state": ('> "$STATE_TMP" && mv "$STATE_TMP" "$STATE"', '> "$STATE"'),
        "failing": ('> "$FAILS_TMP" && mv "$FAILS_TMP" "$FAILS"', '> "$FAILS"'),
    }[target]
    assert original.count(before) == 1
    mutant = tmp_path / "watchdog.sh"
    mutant.write_text(original.replace(before, after))
    # Invoke the unchanged positive assertion with only its script path redirected.
    code = (
        "import sys; from pathlib import Path; "
        f"sys.path.insert(0, {str(Path(__file__).parent)!r}); "
        "import test_watchdog as w; import test_watchdog_regressions as t; "
        f"w.SCRIPT = Path({str(mutant)!r}); r = w.Rig(Path({str(tmp_path)!r})); "
        "t.healthy(r); t.test_atomic_replace_preserves_complete_records(r)"
    )
    cp = subprocess.run([sys.executable, "-c", code], capture_output=True,
                        text=True, timeout=30, check=False)
    assert cp.returncode == 1, cp.stdout + cp.stderr
    assert "AssertionError" in cp.stderr
    assert "old_state.read_text()" in cp.stderr if target == "state" else "old_failing.read_text()" in cp.stderr
