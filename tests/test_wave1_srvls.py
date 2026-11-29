"""Opt-in read-only srvls seam checks: CAND39_SRVLS_SOURCE=/path/to/srvls.

Private HTTP fixtures never reach the live API/manager. The two strict xfails
expose current AC5 gaps, not accepted deviations or successful acceptance.
"""
from __future__ import annotations

import io
import json
import os
import runpy
import threading
import time
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from socketserver import BaseRequestHandler, ThreadingTCPServer

import pytest

SOURCE = os.environ.get("CAND39_SRVLS_SOURCE")
NATIVE = {"type": "usr-svc", "name": "private-native.service", "state": "active/running", "schedule": "", "source": "fixture", "detail": "private"}
BARS = [
    {"id": "fixture-enabled", "name": "cache-prune-daily", "schedule": "23 5 * * *", "timezone": "America/New_York", "enabled": True},
    {"id": "fixture-paused", "name": "paused-job", "schedule": "*/5 * * * *", "timezone": "UTC", "enabled": False},
]
pytestmark = pytest.mark.skipif(not SOURCE, reason="set CAND39_SRVLS_SOURCE for the owning srvls source seam")


@pytest.fixture
def srvls(monkeypatch):
    assert SOURCE and Path(SOURCE).is_file()
    module = runpy.run_path(SOURCE, run_name="cand39_srvls")
    state = module["collect_all"].__globals__
    monkeypatch.setitem(state, "collect_cron", list)
    monkeypatch.setitem(state, "_systemd", lambda scope: [NATIVE] if scope == "user" else [])
    monkeypatch.setitem(state, "collect_docker", list)
    monkeypatch.setitem(state, "collect_pm2", list)
    return state


@pytest.fixture
def known_api(srvls):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            assert self.path == "/candybars"
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(BARS).encode())

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    srvls["CANDYBAR_API"] = f"http://127.0.0.1:{server.server_port}"
    yield
    server.shutdown()
    server.server_close()
    thread.join(timeout=2)


def render(srvls, mode):
    items = srvls["collect_all"]()
    assert NATIVE in items
    out = io.StringIO()
    with redirect_stdout(out):
        if mode == "json":
            print(json.dumps(items))
        else:
            srvls["out_" + mode](items)
    return out.getvalue()


@pytest.mark.parametrize("mode", ["table", "json", "prom", "md"])
def test_known_registry_in_all_outputs(srvls, known_api, mode):
    output = render(srvls, mode)
    if mode == "prom":
        assert 'srvls_items{type="candybar",state="enabled"} 1' in output
        assert 'srvls_items{type="candybar",state="disabled"} 1' in output
    else:
        assert all(bar["name"] in output for bar in BARS)
    if mode == "json":
        bars = [item for item in json.loads(output) if item["type"] == "candybar"]
        assert [item["state"] for item in bars] == ["enabled", "disabled"]
        assert bars[0]["schedule"] == "23 5 * * * (America/New_York)"


@pytest.mark.xfail(strict=True, reason="AC5 gap: table truncates timezone at 16 characters")
def test_table_preserves_schedule_timezone(srvls, known_api):
    assert "23 5 * * * (America/New_York)" in render(srvls, "table")


@pytest.mark.xfail(strict=True, reason="AC5 gap: Prometheus exposes aggregate counts, no per-registration schedule identity")
def test_prometheus_preserves_registration_identity_and_schedule(srvls, known_api):
    output = render(srvls, "prom")
    assert "cache-prune-daily" in output
    assert "23 5 * * *" in output
    assert "America/New_York" in output


def test_unavailable_api_real_five_second_timeout_preserves_native(srvls):
    release = threading.Event()
    accepted = threading.Event()

    class NoResponse(BaseRequestHandler):
        def handle(self):
            accepted.set()
            release.wait(8)

    class Server(ThreadingTCPServer):
        daemon_threads = True

    with Server(("127.0.0.1", 0), NoResponse) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        srvls["CANDYBAR_API"] = f"http://127.0.0.1:{server.server_address[1]}"
        started = time.monotonic()
        try:
            items = srvls["collect_all"]()
            elapsed = time.monotonic() - started
            assert accepted.is_set(), "test must exercise a connected, nonresponsive API"
            assert 4.5 <= elapsed < 6.5, f"documented timeout=5, elapsed={elapsed}"
            assert items == [NATIVE]
        finally:
            release.set()
            server.shutdown()
            thread.join(timeout=2)
