"""Resolve a Candybar's explicit origin against PJangler's project registry.

This module consumes the registry service's indexed response; it does not infer
identity from names, paths, targets or manifests. An unavailable or malformed
registry is deliberately indistinguishable from an unknown origin to callers.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from collections.abc import Awaitable, Callable, Sequence
from urllib.parse import urlsplit
from urllib.request import urlopen

log = logging.getLogger(__name__)
DEFAULT_REGISTRY_URL = "http://localhost:8764"
MAX_RESPONSE_BYTES = 16 * 1024 * 1024


def exact_project(tags: Sequence[str], registry: object) -> str | None:
    """Return an exact registered project ID, never an alias or a domain ID."""
    if not isinstance(tags, (list, tuple)) or not all(isinstance(t, str) for t in tags):
        return None
    candidates = [tag[len("project:") :] for tag in tags if tag.startswith("project:")]
    if len(candidates) != 1 or not candidates[0]:
        return None
    if (
        not isinstance(registry, dict)
        or type(registry.get("schema_version")) is not int
        or registry["schema_version"] != 1
    ):
        return None
    projects = registry.get("projects")
    if not isinstance(projects, dict):
        return None
    # PJangler rejects a malformed index as a whole. Never turn an identity
    # embedded in a partially corrupt response into an authoritative answer.
    for project_id, project in projects.items():
        if (
            not isinstance(project_id, str)
            or len(project_id) > 128
            or re.fullmatch(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?", project_id) is None
            or not isinstance(project, dict)
            or project.get("project_id") != project_id
            or project.get("slug") != project_id
            or not isinstance(project.get("repo_path"), str)
        ):
            return None
    candidate = candidates[0]
    return candidate if candidate in projects else None


def _fetch_registry(location: str, timeout: float) -> object:
    parts = urlsplit(location)
    if (
        parts.scheme not in ("http", "https")
        or not parts.hostname
        or parts.username is not None
        or parts.password is not None
        or parts.query
        or parts.fragment
    ):
        raise ValueError("project registry must be an HTTP service URL")
    with urlopen(location.rstrip("/") + "/v1/registry", timeout=timeout) as response:
        payload = response.read(MAX_RESPONSE_BYTES + 1)
    if len(payload) > MAX_RESPONSE_BYTES:
        raise ValueError("project registry response too large")
    return json.loads(payload)


async def resolve_origin(
    tags: Sequence[str],
    *,
    location: str | None = None,
    timeout: float = 2.0,
    fetch: Callable[[str, float], Awaitable[object]] | None = None,
) -> str | None:
    """Read the PJangler service with a bounded, fail-open lookup.

    Environment precedence matches PJangler; file adapters are not identity
    authorities for this producer. No registry request is made for ambiguous or
    missing tags. `fetch` is injectable for isolated tests.
    """
    if not isinstance(tags, (list, tuple)) or not all(isinstance(t, str) for t in tags):
        return None
    candidates = [tag for tag in tags if tag.startswith("project:")]
    if len(candidates) != 1 or candidates[0] == "project:":
        return None
    endpoint = location or os.environ.get("PJ_PROJECT_REGISTRY") or os.environ.get(
        "PJ_REGISTRY_URL", DEFAULT_REGISTRY_URL
    )
    if fetch is None:
        async def fetch(endpoint: str, timeout: float) -> object:
            return await asyncio.to_thread(_fetch_registry, endpoint, timeout)

    try:
        registry = await asyncio.wait_for(fetch(endpoint, timeout), timeout=timeout)
        return exact_project(tags, registry)
    except Exception:
        log.warning("project registry lookup failed; invocation origin is unknown", exc_info=True)
        return None
