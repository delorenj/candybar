"""CAND-37 acceptance gaps through production migration seams; no native clocks."""

from __future__ import annotations

import multiprocessing
import os
from datetime import timedelta

import pytest

from candybar.migration import ledger as ledger_module
from candybar.migration import ops
from candybar.migration.client import ApiError
from candybar.migration.ledger import load_ledger, locked, save_ledger
from candybar.migration.native import NativeState
from test_migrate_ops import (
    DISABLE,
    ENABLE,
    JOB,
    T0,
    cut,
    entry_of,
    run_row,
)
from test_migrate_ops import (
    ledger_path as migration_ledger,
)
from test_migrate_ops import (
    world as migration_world,
)

# Alias imported fixtures without shadowing their definitions in test arguments.
ledger_path = migration_ledger
world = migration_world


def _append_history(path, ready, release, detail):
    with locked(path, wait=5):
        ledger = load_ledger(path)
        ready.set()
        if release is not None:
            assert release.wait(5)
        ledger.jobs[0].record(T0, "acceptance", "ok", detail)
        save_ledger(path, ledger)


def _interrupt_before_replace(path):
    ledger = load_ledger(path)
    ledger.jobs[0].record(T0, "acceptance", "ok", "never committed")
    ledger_module.os.replace = lambda *_: os._exit(73)
    with locked(path):
        save_ledger(path, ledger)


def test_interrupted_writer_leaves_complete_original_and_releases_lock(ledger_path):
    before = ledger_path.read_bytes()
    ctx = multiprocessing.get_context("fork")
    child = ctx.Process(target=_interrupt_before_replace, args=(ledger_path,))
    child.start()
    child.join(10)
    assert child.exitcode == 73
    assert ledger_path.read_bytes() == before
    with locked(ledger_path):
        assert load_ledger(ledger_path).jobs[0].history == []
    # A hard exit may leave the unrenamed temp; it is not the canonical ledger.
    assert len(list(ledger_path.parent.glob(".ledger.yaml.*.tmp"))) == 1


def test_contending_read_modify_writers_preserve_both_histories(ledger_path):
    ctx = multiprocessing.get_context("fork")
    first_ready, second_ready, release = (ctx.Event() for _ in range(3))
    first = ctx.Process(
        target=_append_history, args=(ledger_path, first_ready, release, "wave A")
    )
    second = ctx.Process(
        target=_append_history, args=(ledger_path, second_ready, None, "wave B")
    )
    first.start()
    try:
        assert first_ready.wait(5)
        second.start()
        assert not second_ready.wait(0.1), (
            "second writer entered the locked transaction"
        )
        release.set()
        first.join(10)
        second.join(10)
        assert first.exitcode == second.exitcode == 0
        assert [h.detail for h in entry_of(ledger_path).history] == ["wave A", "wave B"]
    finally:
        release.set()
        for child in (first, second):
            if child.pid and child.is_alive():
                child.terminate()
                child.join(5)


def test_atomic_publish_fsyncs_file_then_directory(ledger_path, monkeypatch):
    order = []
    real_sync, real_replace = os.fsync, os.replace

    def sync(fd):
        import stat

        order.append("directory" if stat.S_ISDIR(os.fstat(fd).st_mode) else "file")
        real_sync(fd)

    def replace(*args):
        order.append("replace")
        real_replace(*args)

    monkeypatch.setattr(ledger_module.os, "fsync", sync)
    monkeypatch.setattr(ledger_module.os, "replace", replace)
    save_ledger(ledger_path, load_ledger(ledger_path))
    assert order == ["file", "replace", "directory"]


@pytest.mark.parametrize(
    ("schedule", "guard"), [("* * * * *", 15), ("*/2 * * * *", 30)]
)
def test_frequent_jobs_have_a_real_safe_window_and_bounded_wait(
    world, ledger_path, schedule, guard
):
    ledger = load_ledger(ledger_path)
    entry = ledger.jobs[0]
    entry.candybar["schedule"] = schedule
    entry.native.jitter_s = 0
    save_ledger(ledger_path, ledger)
    world.now = T0 + timedelta(seconds=1)
    host = world.host()
    # Both schedules fire at T0. The actual guard rejects settling, opens at 15s,
    # and rejects again inside the period/4 next-fire guard.
    state = host.probe(entry)
    assert "settle" in ops.refusal(entry, state, world.now)
    assert ops.refusal(entry, state, T0 + timedelta(seconds=15)) is None
    period = 60 if guard == 15 else 120
    assert "candybar fire" in ops.refusal(
        entry, state, T0 + timedelta(seconds=period - guard + 1)
    )
    assert ops.cutover(host, ledger_path, JOB, wait_s=10) == ops.EXIT_FAILED
    assert world.now == T0 + timedelta(seconds=11)
    assert world.log == []
    assert ops.cutover(host, ledger_path, JOB, wait_s=10) == ops.EXIT_OK
    assert world.now <= T0 + timedelta(seconds=21)


def test_enable_response_lost_after_commit_converges_disabled_after_restore(
    world, ledger_path
):
    real = world.set_enabled

    def uncertain(cid, enabled):
        value = real(cid, enabled)
        if enabled:
            raise ApiError("response lost after the API committed enabled=true")
        return value

    world.set_enabled = uncertain
    assert ops.cutover(world.host(), ledger_path, JOB) == ops.EXIT_FAILED
    assert world.log == [
        "POST /candybars enabled=False",
        f"$ {DISABLE}",
        "enabled=True",
        f"$ {ENABLE}",
        "enabled=False",
    ]
    assert world.active
    assert all(not row["enabled"] for row in world.candybars.values())
    assert entry_of(ledger_path).status == "planned"


def test_uncertain_enable_with_api_outage_records_recoverable_pending(
    world, ledger_path
):
    real = world.set_enabled

    def uncertain(cid, enabled):
        value = real(cid, enabled)
        if enabled:
            world.api_down = True
            raise ApiError("lost response and API now offline")
        return value

    world.set_enabled = uncertain
    assert ops.cutover(world.host(), ledger_path, JOB) == ops.EXIT_FAILED
    entry = entry_of(ledger_path)
    assert entry.status == "rolled-back" and entry.disable_pending
    assert world.active and world.candybars[entry.candybar_id]["enabled"]
    world.api_down = False
    world.log.clear()
    assert ops.rollback(world.host(), ledger_path, JOB) == ops.EXIT_OK
    assert world.log == ["enabled=False"]
    assert not entry_of(ledger_path).disable_pending


def test_unexpected_restore_exception_is_recorded_without_disabling_remaining_clock(
    world, ledger_path
):
    cid = cut(world, ledger_path)
    real = world.shell

    def broken(command):
        if command == ENABLE:
            raise OSError("restore transport failed")
        return real(command)

    world.shell = broken
    assert ops.rollback(world.host(), ledger_path, JOB) == ops.EXIT_FAILED
    assert world.candybars[cid]["enabled"] is True
    assert entry_of(ledger_path).status == "cutover"
    assert "restore transport failed" in entry_of(ledger_path).history[-1].detail


@pytest.mark.parametrize("result", [None, "success", "fail", "queued"])
def test_verify_requires_a_terminal_receipt_not_a_dispatch_or_running_row(
    world, ledger_path, result
):
    cid = cut(world, ledger_path)
    world.invocations[cid] = [
        run_row("scheduled", result, T0 + timedelta(hours=1), finishedAt=None)
    ]
    assert ops.verify(world.host(), ledger_path, JOB) == ops.EXIT_PENDING
    assert entry_of(ledger_path).verification.invocation_id is None


def test_verify_rejects_unknown_native_state(world, ledger_path, monkeypatch):
    cid = cut(world, ledger_path)
    world.invocations[cid] = [run_row("scheduled", "success", T0 + timedelta(hours=1))]
    monkeypatch.setattr(
        ops.Host,
        "probe",
        lambda *_: NativeState(active=False, retired=False, detail="probe unavailable"),
    )
    assert ops.verify(world.host(), ledger_path, JOB) == ops.EXIT_FAILED
    assert entry_of(ledger_path).status == "cutover"


def test_verify_rechecks_native_even_after_prior_verification(world, ledger_path):
    cid = cut(world, ledger_path)
    world.invocations[cid] = [run_row("scheduled", "success", T0 + timedelta(hours=1))]
    assert ops.verify(world.host(), ledger_path, JOB) == ops.EXIT_OK
    world.active = world.enabled = True
    assert ops.verify(world.host(), ledger_path, JOB) == ops.EXIT_FAILED


def test_result_parity_never_accepts_unknown_result(world, ledger_path):
    ledger = load_ledger(ledger_path)
    ledger.jobs[0].native_failing = True
    ledger.jobs[0].deviations.append(
        "Baseline: native exit 3, already failed before migration"
    )
    save_ledger(ledger_path, ledger)
    cid = cut(world, ledger_path)
    world.invocations[cid] = [run_row("misfire", "queued", T0 + timedelta(hours=1))]
    assert ops.verify(world.host(), ledger_path, JOB) == ops.EXIT_PENDING


def test_failed_restore_probe_preserves_candybar(world, ledger_path, monkeypatch):
    cid = cut(world, ledger_path)
    monkeypatch.setattr(
        ops.Host,
        "probe",
        lambda *_: NativeState(
            active=False, retired=False, detail="restore unconfirmed"
        ),
    )
    assert ops.rollback(world.host(), ledger_path, JOB) == ops.EXIT_FAILED
    assert world.log == [f"$ {ENABLE}"]
    assert world.candybars[cid]["enabled"] and entry_of(ledger_path).status == "cutover"
