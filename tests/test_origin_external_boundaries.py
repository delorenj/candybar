"""Private subprocess/HTTP fixtures exercise external target uncertainty."""

from __future__ import annotations

import asyncio
import os
import signal
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from uuid import uuid4

import pytest

from candybar.executor.runner import ProcessRegistry
from candybar.executor.targets import run_target
from test_systemd_runner import LOADED, RAN_OK, Stub

IDS = {"invocation_id": uuid4(), "candybar_id": uuid4(), "trigger": "manual", "tick_id": None}


@pytest.mark.parametrize("status,uncertain", [("unknown", True), ("completed", False), ("failed", False)])
def test_real_hermes_client_protocol(tmp_path, monkeypatch, status, uncertain):
    client = tmp_path / "hermes"
    client.write_text(f"#!/bin/sh\nprintf '%s\\n' 'cron-run-result: {{\"status\":\"{status}\"}}'\n")
    client.chmod(0o700)
    monkeypatch.setenv("CANDYBAR_HERMES", str(client))
    monkeypatch.setenv("CANDYBAR_WORK_ROOT", str(tmp_path / "work"))
    out = asyncio.run(run_target(**IDS, root="", runner={"kind": "hermes", "profile": "test", "job_id": "x"}))
    assert out.target_uncertain is uncertain


@pytest.mark.parametrize("status,body,uncertain,verdict", [
    (200, b'{"message":"fixture"}', False, "success"),
    (200, b'{"candybar":{"status":"fail","message":"fixture"}}', False, "fail"),
    (500, b'{"message":"fixture"}', True, "fail"),
])
def test_real_n8n_http_client(tmp_path, monkeypatch, status, body, uncertain, verdict):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            requests.append(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(status)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("CANDYBAR_WORK_ROOT", str(tmp_path / "work"))
    try:
        out = asyncio.run(run_target(**IDS, root="", runner={
            "kind": "n8n", "url": f"http://127.0.0.1:{server.server_port}/fixture", "timeout_s": 3,
        }))
        assert len(requests) == 1
        assert out.target_uncertain is uncertain
        assert out.result is not None and out.result.status == verdict
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def test_n8n_client_disconnect_remains_uncertain(tmp_path, monkeypatch):
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            self.connection.shutdown(2)
            self.connection.close()

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("CANDYBAR_WORK_ROOT", str(tmp_path / "work"))
    try:
        out = asyncio.run(run_target(**IDS, root="", runner={
            "kind": "n8n", "url": f"http://127.0.0.1:{server.server_port}/fixture", "timeout_s": 3,
        }))
        assert out.result is not None and out.result.status == "fail"
        assert out.target_uncertain
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


@pytest.mark.parametrize("rc,active,old_id,result,uncertain", [
    (0, "inactive", "", "success", False),
    (1, "active", "", "exit-code", True),
    (1, "failed", "", "exit-code", False),
    (1, "failed", RAN_OK["InvocationID"], "exit-code", True),
    (1, "inactive", "", "success", True),
])
def test_systemd_private_client_boundary(tmp_path, monkeypatch, rc, active, old_id, result, uncertain):
    stub = Stub(tmp_path, monkeypatch)
    stub.set(show=[{**LOADED, "InvocationID": old_id}, {**RAN_OK, "ActiveState": active, "Result": result}], start_rc=rc)
    out = asyncio.run(run_target(**IDS, runner={"kind": "systemd", "unit": "cache-prune.service"}, host=stub.host))
    assert len(stub.calls("start")) == 1
    assert out.target_uncertain is uncertain


def test_systemd_client_killed_while_private_service_lives(tmp_path, monkeypatch):
    stub = Stub(tmp_path, monkeypatch)
    stub.set(show=[LOADED, {**RAN_OK, "ActiveState": "active"}], start_sleep=30)
    marker = tmp_path / "target.pid"
    code = (
        "import os,signal; from pathlib import Path; "
        f"Path({str(marker)!r}).write_text(str(os.getpid())); signal.pause()"
    )

    async def scenario():
        target = await asyncio.create_subprocess_exec("python3", "-c", code, start_new_session=True)
        registry = ProcessRegistry()
        task = asyncio.create_task(run_target(**IDS, runner={"kind": "systemd", "unit": "cache-prune.service"},
                                              host=stub.host, registry=registry))
        try:
            for _ in range(300):
                if marker.exists() and registry.procs:
                    break
                await asyncio.sleep(0.01)
            assert marker.exists() and registry.procs
            os.kill(target.pid, 0)
            await registry.terminate_all()
            outcome = await asyncio.wait_for(task, 5)
            os.kill(target.pid, 0)
            assert outcome.target_uncertain
        finally:
            if target.returncode is None:
                os.killpg(target.pid, signal.SIGKILL)
            await target.wait()
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    asyncio.run(asyncio.wait_for(scenario(), 12))
