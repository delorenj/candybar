"""Opt-in read-only srvls seam checks: CAND39_SRVLS_SOURCE=/path/to/srvls.

Private HTTP fixtures never reach the live API/manager. Set the source to the
reviewed srvls candidate; missing output contracts fail normally (no xfails).
"""
from __future__ import annotations

import io
import json
import os
import runpy
import socket
import subprocess
import threading
import time
import urllib.request
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from socketserver import BaseRequestHandler, ThreadingTCPServer
from urllib.parse import urlsplit

import pytest

SOURCE = os.environ.get("CAND39_SRVLS_SOURCE")
NATIVE = {"type": "usr-svc", "name": "private-native.service", "state": "active/running", "schedule": "", "source": "fixture", "detail": "private"}
BARS = [
    {"id": "fixture-enabled", "name": "cache-prune-daily", "schedule": "23 5 * * *", "timezone": "America/New_York", "enabled": True},
    {"id": "fixture-paused", "name": "paused-job", "schedule": "*/5 * * * *", "timezone": "UTC", "enabled": False},
]
pytestmark = pytest.mark.skipif(not SOURCE, reason="set CAND39_SRVLS_SOURCE for the owning srvls source seam")


class Escape(BaseException):
    """Escape attempts must bypass the collector's broad Exception fallback."""


@pytest.fixture
def private_io(monkeypatch):
    allowed = set()
    connect = socket.socket.connect
    connect_ex = socket.socket.connect_ex
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def deny(*_args, **_kwargs):
        raise Escape("subprocess prohibited in srvls seam tests")

    def guard_connect(sock, address):
        if address not in allowed:
            raise Escape(f"socket outside private allowlist: {address!r}")
        return connect(sock, address)

    def guard_connect_ex(sock, address):
        if address not in allowed:
            raise Escape(f"socket outside private allowlist: {address!r}")
        return connect_ex(sock, address)

    def guard_http(url, *args, **kwargs):
        parsed = urlsplit(url.full_url if isinstance(url, urllib.request.Request) else url)
        if parsed.scheme != "http" or (parsed.hostname, parsed.port) not in allowed or parsed.path != "/candybars":
            raise Escape("HTTP outside private registry allowlist")
        return opener.open(url, *args, **kwargs)

    for name in ("run", "check_output", "Popen"):
        monkeypatch.setattr(subprocess, name, deny)
    monkeypatch.setattr(socket.socket, "connect", guard_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", guard_connect_ex)
    monkeypatch.setattr(urllib.request, "urlopen", guard_http)
    return allowed


@pytest.fixture
def srvls(monkeypatch, private_io):
    assert SOURCE and Path(SOURCE).is_file()
    module = runpy.run_path(SOURCE, run_name="cand39_srvls")
    state = module["collect_all"].__globals__
    monkeypatch.setitem(state, "collect_cron", list)
    monkeypatch.setitem(state, "_systemd", lambda scope: [NATIVE] if scope == "user" else [])
    monkeypatch.setitem(state, "collect_docker", list)
    monkeypatch.setitem(state, "collect_pm2", list)
    return state


@pytest.fixture
def known_api(srvls, private_io):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            assert self.path == "/candybars"
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps(BARS).encode())

        def log_message(self, format, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    private_io.add(server.server_address)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    srvls["CANDYBAR_API"] = f"http://127.0.0.1:{server.server_port}"
    try:
        yield
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
        private_io.remove(server.server_address)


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


def test_table_preserves_schedule_timezone(srvls, known_api):
    assert "23 5 * * * (America/New_York)" in render(srvls, "table")


def test_prometheus_preserves_registration_identity_and_schedule(srvls, known_api):
    output = render(srvls, "prom")
    assert "cache-prune-daily" in output
    assert "23 5 * * *" in output
    assert "America/New_York" in output


def test_unavailable_api_real_five_second_timeout_preserves_native(srvls, private_io):
    release = threading.Event()
    accepted = threading.Event()

    class NoResponse(BaseRequestHandler):
        def handle(self):
            accepted.set()
            release.wait(8)

    class Server(ThreadingTCPServer):
        daemon_threads = True

    with Server(("127.0.0.1", 0), NoResponse) as server:
        private_io.add(server.server_address)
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
            private_io.remove(server.server_address)


def test_private_boundary_rejects_escape_but_allows_fixture(srvls, known_api):
    for name in ("run", "check_output", "Popen"):
        with pytest.raises(Escape):
            getattr(subprocess, name)(["systemctl", "--user", "restart", "private"])
    with pytest.raises(Escape):
        urllib.request.urlopen("http://127.0.0.1:8700/candybars")
    with pytest.raises(Escape):
        urllib.request.urlopen("https://example.org/candybars")
    with socket.socket() as sock, pytest.raises(Escape):
        sock.connect(("127.0.0.1", 8700))
    assert len(srvls["collect_candybar"]()) == len(BARS)
