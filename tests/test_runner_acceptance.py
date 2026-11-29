"""CAND-35 runner acceptance gaps; all subprocess effects stay in local markers."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from uuid import uuid4

import pytest

from candybar.executor import systemd_runner as sr
from candybar.executor import targets
from candybar.executor.runner import ProcessRegistry, run_invocation
from test_executor import make_outcome
from test_executor_runner_dispatch import EXEC_RUNNER, Rig
from test_systemd_runner import IDS, LOADED, RAN_OK, UNIT, Stub, run_unit


def test_exec_preserves_literal_argv_boundaries_without_interpolation(tmp_path: Path) -> None:
    marker = tmp_path / "must-not-exist"
    seen = tmp_path / "argv.json"
    args = ["two words", "", "$HOME", "*.txt", f"; touch {marker}", "$(whoami)"]
    code = f"import json,sys;json.dump(sys.argv[1:],open({str(seen)!r},'w'))"
    outcome = asyncio.run(run_invocation(argv=[sys.executable, "-c", code, *args], root="", **IDS))
    assert outcome.exit_code == 0
    assert json.loads(seen.read_text()) == args
    assert not marker.exists()


def test_unchanged_systemd_start_refreshes_only_protocol_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stub = Stub(tmp_path, monkeypatch)
    run_unit(stub)
    before = {p: p.stat().st_mtime_ns for p in [stub.host.dropin(UNIT), stub.host.holder_dropin]}
    old_env = stub.state["env_at_start"]
    stub.set(show=[LOADED, RAN_OK])
    fresh = uuid4()
    run_unit(stub, invocation_id=fresh, trigger="manual", tick_id=None)
    env = stub.state["env_at_start"]
    assert env != old_env
    assert f'CANDYBAR_INVOCATION_ID="{fresh}"' in env
    assert 'CANDYBAR_TRIGGER="manual"' in env and 'CANDYBAR_TICK_ID=""' in env
    assert len(stub.calls("daemon-reload")) == 1
    assert all(p.stat().st_mtime_ns == stamp for p, stamp in before.items())


def test_holder_header_drift_is_repaired_even_when_reference_survives(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stub = Stub(tmp_path, monkeypatch)
    asyncio.run(sr.ensure_installed(stub.host, UNIT))
    # systemd ignores an After= outside [Unit]; a regex-only membership check misses this.
    stub.host.holder_dropin.write_text(f"After={UNIT}\n")
    assert asyncio.run(sr.ensure_installed(stub.host, UNIT)) is True
    assert stub.host.holder_dropin.read_text() == sr.held_units_text({UNIT})
    assert len(stub.calls("daemon-reload")) == 2
    assert asyncio.run(sr.ensure_installed(stub.host, UNIT)) is False


def test_hook_observes_terminal_record_before_running() -> None:
    rig = Rig(EXEC_RUNNER, make_outcome(exit_code=4))

    async def verify_record(runner: dict, **kwargs: object) -> None:
        assert len(rig.store.records) == 1
        assert rig.store.records[0].result == "fail"
        rig.hooks.append((runner, kwargs))

    rig.executor._on_failure = verify_record
    assert rig.deliver().acked == 1
    assert len(rig.hooks) == 1


def test_shutdown_during_run_records_failure_without_hook() -> None:
    registry = ProcessRegistry()
    rig = Rig(EXEC_RUNNER, registry=registry)

    async def stop_during_run(**kwargs: object):
        registry.stopping = True
        return make_outcome(exit_code=-15)

    rig.executor._run = stop_during_run
    assert rig.deliver().acked == 1
    assert rig.store.records[0].result == "fail"
    assert rig.store.records[0].error_message == "executor stopped (SIGTERM)"
    assert rig.hooks == []


def test_real_hook_timeout_cannot_change_terminal_failure_or_strand_worker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert targets.HOOK_TIMEOUT_SECONDS == 60.0
    monkeypatch.setattr(targets, "HOOK_TIMEOUT_SECONDS", 0.1)
    runner = {"kind": "exec", "argv": ["false"], "on_failure": ["sleep", "30"]}
    rig = Rig(runner, make_outcome(exit_code=4))
    rig.executor._on_failure = targets.run_on_failure

    async def drive() -> None:
        from test_executor import FakeMsg, make_command

        msg = FakeMsg(make_command().model_dump_json().encode())
        await asyncio.wait_for(rig.executor.handle_message(msg), 8)
        assert msg.acked == 1 and not msg.naks

    asyncio.run(drive())
    assert len(rig.store.records) == 1
    assert rig.store.records[0].result == "fail"
    assert rig.store.records[0].error_message == "exit code 4"
