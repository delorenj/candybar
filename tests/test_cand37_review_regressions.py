"""CAND-37 independent-review regressions using private bash/HTTP seams only."""

from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import pytest

from candybar.migration import ops
from candybar.migration.client import ApiError, CandybarApi
from candybar.migration.ledger import NativeScheduler, load_ledger, save_ledger
from candybar.migration.native import ShellResult, probe, run_shell
from test_migrate_ledger_native import entry_data
from test_migrate_ops import DISABLE, ENABLE, JOB, T0, cut, entry_of, run_row
from test_migrate_ops import ledger_path as migration_ledger
from test_migrate_ops import world as migration_world

ledger_path = migration_ledger
world = migration_world


@pytest.mark.parametrize("kind", ["systemd-timer", "crontab"])
def test_real_failed_manager_read_stays_unknown_and_blocks_verify(
    world, ledger_path, tmp_path, monkeypatch, kind
):
    cid = cut(world, ledger_path)
    ledger = load_ledger(ledger_path)
    if kind == "crontab":
        ledger.jobs[0].native = NativeScheduler(
            kind=kind,
            schedule="0 * * * *",
            line="0 * * * * /private/job",
            timezone="UTC",
        )
        save_ledger(ledger_path, ledger)
    binpath = tmp_path / "bin"
    binpath.mkdir()
    for name in ("systemctl", "crontab"):
        binary = binpath / name
        binary.write_text(
            "#!/bin/sh\nprintf 'private manager unavailable\\n' >&2\nexit 1\n"
        )
        binary.chmod(0o755)
    import os

    monkeypatch.setenv("PATH", f"{binpath}:{os.environ['PATH']}")
    world.shell = run_shell
    state = world.host().probe(ledger.jobs[0])
    assert not state.active and not state.retired
    assert "read failed" in state.detail
    world.invocations[cid] = [run_row("scheduled", "success", T0 + timedelta(hours=1))]
    assert ops.verify(world.host(), ledger_path, JOB) == ops.EXIT_FAILED
    assert entry_of(ledger_path).status == "cutover"


@pytest.mark.parametrize(
    ("enabled", "active", "listing", "service", "retired"),
    [
        (
            ShellResult(1, "disabled"),
            ShellResult(3, "inactive"),
            ShellResult(0, "[]"),
            None,
            True,
        ),
        (
            ShellResult(4, "not-found"),
            ShellResult(4, "unknown"),
            ShellResult(0, "[]"),
            None,
            True,
        ),
        (
            ShellResult(4, "not-found"),
            ShellResult(4, "inactive"),
            ShellResult(0, "[]"),
            None,
            True,
        ),
        (
            ShellResult(1, ""),
            ShellResult(3, "inactive"),
            ShellResult(0, "[]"),
            None,
            False,
        ),
        (
            ShellResult(1, "disabled"),
            ShellResult(1, "inactive"),
            ShellResult(0, "[]"),
            None,
            False,
        ),
        (
            ShellResult(1, "disabled"),
            ShellResult(3, "inactive"),
            ShellResult(1, ""),
            None,
            False,
        ),
        (
            ShellResult(1, "disabled"),
            ShellResult(3, "inactive"),
            ShellResult(0, "{"),
            None,
            False,
        ),
        (
            ShellResult(1, "disabled"),
            ShellResult(3, "inactive"),
            ShellResult(0, "{}"),
            None,
            False,
        ),
        (
            ShellResult(1, "disabled"),
            ShellResult(3, "inactive"),
            ShellResult(
                0, '[{"unit":"cache-prune-daily.timer","activates":"job.service"}]'
            ),
            ShellResult(1, ""),
            False,
        ),
    ],
)
def test_systemd_positive_negative_states_vs_failed_or_malformed_reads(
    enabled, active, listing, service, retired
):
    def shell(command):
        if "is-enabled" in command:
            return enabled
        if "list-timers" in command:
            return listing
        return service if "job.service" in command else active

    state = probe(
        NativeScheduler.model_validate(entry_data()["native"]), shell=shell, now=T0
    )
    assert state.retired is retired


@pytest.mark.parametrize("restore_fails", [False, True])
def test_pending_rollback_reestablishes_native_before_disabling_last_clock(
    world, ledger_path, restore_fails
):
    cid = cut(world, ledger_path)
    world.api_down = True
    assert ops.rollback(world.host(), ledger_path, JOB) == ops.EXIT_PENDING
    world.active = world.enabled = False
    world.api_down = False
    if restore_fails:
        world.fail.add(ENABLE)
    world.log.clear()
    rc = ops.rollback(world.host(), ledger_path, JOB)
    entry = entry_of(ledger_path)
    assert world.log == (
        [f"$ {ENABLE}"] if restore_fails else [f"$ {ENABLE}", "enabled=False"]
    )
    assert rc == (ops.EXIT_FAILED if restore_fails else ops.EXIT_OK)
    assert entry.disable_pending is restore_fails
    assert world.candybars[cid]["enabled"] is restore_fails
    assert world.active is not restore_fails
    assert entry.status == "rolled-back"


@pytest.mark.parametrize(
    "baseline", ["missing", "unrelated", "empty", "late", "documented", "deviation"]
)
def test_failure_parity_requires_documented_pre_cutover_baseline(
    world, ledger_path, baseline
):
    ledger = load_ledger(ledger_path)
    entry = ledger.jobs[0]
    entry.native_failing = True
    entry.deviations = []
    if baseline == "deviation":
        entry.deviations = [
            "Baseline: native journal /private/native.log documents an existing failed result"
        ]
    elif baseline != "missing":
        entry.record(
            T0 + (timedelta(hours=2) if baseline == "late" else -timedelta(hours=1)),
            "note" if baseline == "unrelated" else "baseline",
            "fail",
            ""
            if baseline == "empty"
            else "Native journal receipt /private/native.log: failed before cutover, exit 1",
        )
    save_ledger(ledger_path, ledger)
    cid = cut(world, ledger_path)
    world.invocations[cid] = [run_row("misfire", "fail", T0 + timedelta(hours=1))]
    assert ops.verify(world.host(), ledger_path, JOB) == (
        ops.EXIT_OK if baseline in ("documented", "deviation") else ops.EXIT_FAILED
    )
    assert entry_of(ledger_path).status == (
        "verified" if baseline in ("documented", "deviation") else "cutover"
    )


@contextmanager
def private_http(respond):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def handle_request(self):
            body = json.loads(
                self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"null"
            )
            status, payload, truncated = respond(self.command, self.path, body)
            self.send_response(status)
            self.send_header(
                "Content-Length", str(len(payload) + (100 if truncated else 0))
            )
            self.end_headers()
            self.wfile.write(payload)
            self.close_connection = True

        do_POST = handle_request
        do_PATCH = handle_request
        do_GET = handle_request

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield CandybarApi(f"http://127.0.0.1:{server.server_port}", timeout=2)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(3)
        assert not thread.is_alive()


@pytest.mark.parametrize("method", ["register", "update", "set_enabled"])
@pytest.mark.parametrize(
    "fault", ["truncated", "json", "unicode", "error-truncated", "null", "array"]
)
def test_real_http_response_failures_become_apierror(method, fault):
    def respond(*_):
        return (
            503 if fault == "error-truncated" else 200,
            {"unicode": b"\xff", "null": b"null", "array": b"[]"}.get(fault, b"{"),
            fault in ("truncated", "error-truncated"),
        )

    with private_http(respond) as api, pytest.raises(ApiError) as error:
        if method == "register":
            api.register({"name": "private-job"})
        elif method == "update":
            api.update("private-id", {"description": "private"})
        else:
            api.set_enabled("private-id", False)
    assert error.value.status == (503 if fault == "error-truncated" else None)


@pytest.mark.parametrize("fault", ["truncated", "json", "unicode"])
def test_real_http_cutover_cleanup_and_offline_rollback_are_bounded(
    world, ledger_path, fault
):
    trace = []

    def respond(method, path, body):
        trace.append((method, path, body))
        if path == "/candybars":
            return 201, json.dumps(world.register(body)).encode(), False
        cid = path.split("/")[2]
        world.set_enabled(cid, body["enabled"])
        if body["enabled"]:
            return 503, b'{"detail":"lost enable response"}', False
        return 200, b"\xff" if fault == "unicode" else b"{", fault == "truncated"

    with private_http(respond) as api:
        host = world.host()
        host.api = api
        assert ops.cutover(host, ledger_path, JOB) == ops.EXIT_FAILED
        entry = entry_of(ledger_path)
        assert entry.status == "rolled-back" and entry.disable_pending
        assert world.active and not world.candybars[entry.candybar_id]["enabled"]
        assert world.log == [
            "POST /candybars enabled=False",
            f"$ {DISABLE}",
            "enabled=True",
            f"$ {ENABLE}",
            "enabled=False",
        ]
        # An unreadable disable response stays pending even if it committed.
        assert ops.rollback(host, ledger_path, JOB) == ops.EXIT_PENDING
    assert [row[2].get("enabled") for row in trace] == [False, True, False, False]
    assert ops.rollback(world.host(), ledger_path, JOB) == ops.EXIT_OK
    assert not entry_of(ledger_path).disable_pending


@pytest.mark.parametrize("stage", ["register", "update"])
@pytest.mark.parametrize("fault", ["truncated", "json", "unicode", "null"])
def test_real_http_pre_retirement_write_failure_leaves_native_untouched(
    world, ledger_path, stage, fault
):
    cid = "unused-private-id"
    if stage == "update":
        cid = cut(world, ledger_path)
        assert ops.rollback(world.host(), ledger_path, JOB) == ops.EXIT_OK
        world.log.clear()

    def respond(method, path, body):
        if method == "GET":
            return 200, json.dumps(world.get_candybar(cid)).encode(), False
        if path == "/candybars" and method == "POST":
            world.register(body)
        elif method == "PATCH":
            world.update(cid, body)
        else:
            pytest.fail(f"unexpected request before refusal: {method} {path}")
        return (
            200,
            {"unicode": b"\xff", "null": b"null"}.get(fault, b"{"),
            fault == "truncated",
        )

    with private_http(respond) as api:
        host = world.host()
        host.api = api
        assert ops.cutover(host, ledger_path, JOB) == ops.EXIT_FAILED
    assert world.active
    assert not any(
        item.startswith("$ ") or item == "enabled=True" for item in world.log
    )
    assert entry_of(ledger_path).status == (
        "planned" if stage == "register" else "rolled-back"
    )


def test_real_http_registration_requires_identity():
    with (
        private_http(lambda *_: (201, b"{}", False)) as api,
        pytest.raises(ApiError, match="identity"),
    ):
        api.register({"name": "private-job"})
