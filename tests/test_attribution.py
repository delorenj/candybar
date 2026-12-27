"""The registered origin resolver consumes only exact PJangler index identities."""

from __future__ import annotations

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from candybar.attribution import exact_project, resolve_origin


def registry(*ids: str) -> dict:
    return {
        "schema_version": 1,
        "projects": {
            name: {"project_id": name, "slug": name, "repo_path": "/example/path"}
            for name in ids
        },
        "domains": {"domain-only": {"project_id": "domain-only"}},
    }


@pytest.mark.parametrize(
    ("tags", "expected"),
    [
        (["ops", "project:genesis"], "genesis"),
        ([], None),
        (["genesis"], None),
        (["project:Genesis"], None),
        (["project:genesis "] , None),
        (["project:genesis", "project:genesis"], None),
        (["project:genesis", "project:other"], None),
        (["project:domain-only"], None),
        (["project:deleted"], None),
        (["project:"], None),
    ],
)
def test_exact_tags_only(tags: list[str], expected: str | None) -> None:
    assert exact_project(tags, registry("genesis", "other")) == expected


@pytest.mark.parametrize(
    "payload",
    [
        None,
        {},
        {"schema_version": True, "projects": {}},
        {"schema_version": 1, "projects": []},
        {"schema_version": 1, "projects": {"genesis": None}},
        {"schema_version": 1, "projects": {"genesis": {"project_id": "else"}}},
        {"schema_version": 1, "projects": {"genesis": {"project_id": "genesis", "slug": "genesis"}}},
    ],
)
def test_malformed_registry_is_unknown(payload: object) -> None:
    assert exact_project(["project:genesis"], payload) is None


def test_invalid_index_identity_does_not_make_an_alias() -> None:
    assert exact_project(["project:Genesis"], registry("Genesis")) is None
    assert exact_project(["project:bad-"], registry("bad-")) is None
    assert exact_project(["project:genesis"], registry("genesis", "Bad")) is None


def test_ambiguous_tags_do_not_call_service() -> None:
    async def must_not_run(location: str, timeout: float) -> object:
        raise AssertionError("unexpected registry lookup")

    assert asyncio.run(resolve_origin(["project:a", "project:b"], fetch=must_not_run)) is None
    assert asyncio.run(resolve_origin([], fetch=must_not_run)) is None


def test_lookup_failure_and_timeout_are_unknown() -> None:
    async def fail(location: str, timeout: float) -> object:
        raise OSError("offline")

    async def stall(location: str, timeout: float) -> object:
        await asyncio.sleep(1)
        return registry("genesis")

    assert asyncio.run(resolve_origin(["project:genesis"], fetch=fail)) is None
    assert asyncio.run(resolve_origin(["project:genesis"], timeout=0.01, fetch=stall)) is None


def test_supported_service_response_over_private_http() -> None:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            assert self.path == "/v1/registry"
            body = json.dumps(registry("genesis")).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_port}"
        assert asyncio.run(resolve_origin(["project:genesis"], location=url)) == "genesis"
        assert asyncio.run(resolve_origin(["project:deleted"], location=url)) is None
    finally:
        server.shutdown()
        thread.join()
        server.server_close()
