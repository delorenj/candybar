"""CAND-34 disposable acceptance probes for the installed host-executor contract.

The wrapper is copied into a temporary checkout with a fake candybar binary:
no operator job, registry, bus, or live unit is invoked by these tests.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
from pathlib import Path

import pytest

from candybar.executor import role
from candybar.registry import schema_guard
from candybar.registry.schema_guard import SchemaGate

ROOT = Path(__file__).resolve().parent.parent


def _wrapper_fixture(tmp_path: Path) -> Path:
    wrapper = tmp_path / "deploy" / "host" / "run-executor.sh"
    wrapper.parent.mkdir(parents=True)
    wrapper.write_bytes((ROOT / "deploy" / "host" / "run-executor.sh").read_bytes())
    wrapper.chmod(0o755)
    fake = tmp_path / ".venv" / "bin" / "candybar"
    fake.parent.mkdir(parents=True)
    fake.write_text(
        "#!/usr/bin/env python3\n"
        "import json, os, sys\n"
        "print(json.dumps({'argv': sys.argv[1:], "
        "'cgroup': os.environ.get('CANDYBAR_CGROUP_ROOT')}))\n"
    )
    fake.chmod(0o755)
    return wrapper


def _run_wrapper(wrapper: Path, override: str | None) -> dict[str, object]:
    env = os.environ.copy()
    env.pop("CANDYBAR_CGROUP_ROOT", None)
    if override is not None:
        env["CANDYBAR_CGROUP_ROOT"] = override
    result = subprocess.run(
        [str(wrapper)], env=env, cwd=wrapper.parent, capture_output=True,
        text=True, check=True, timeout=5,
    )
    assert "daemon" in result.stdout
    return json.loads(result.stdout)


@pytest.mark.parametrize("override", ["", "/disposable/cgroup/root"])
def test_wrapper_preserves_explicit_scope_override(tmp_path: Path, override: str) -> None:
    assert _run_wrapper(_wrapper_fixture(tmp_path), override) == {
        "argv": ["daemon", "--roles", "executor"], "cgroup": override,
    }


def test_wrapper_derives_delegated_scope_or_documents_unscoped_fallback(tmp_path: Path) -> None:
    wrapper = _wrapper_fixture(tmp_path)
    result = _run_wrapper(wrapper, None)
    assert result["argv"] == ["daemon", "--roles", "executor"]
    rel = next(
        (line.removeprefix("0::") for line in Path("/proc/self/cgroup").read_text().splitlines()
         if line.startswith("0::")), ""
    )
    parent = Path("/sys/fs/cgroup" + str(Path(rel).parent))
    expected = str(parent) if Path(rel).name == "main" and os.access(parent / "cgroup.procs", os.W_OK) else ""
    # A shell outside the delegated unit cannot simulate main. It must take
    # the documented no-delegation path, never fail or run an actual job.
    assert result["cgroup"] == expected


def test_guard_recloses_fetch_loop_after_cached_open(monkeypatch: pytest.MonkeyPatch) -> None:
    """A later head mismatch prevents a second invoke fetch, not only initial fetch."""
    seen: list[str] = []
    stop = asyncio.Event()

    class Engine:
        async def dispose(self) -> None:
            seen.append("dispose")

    class Sub:
        async def fetch(self, *_args: object, **_kwargs: object) -> list[object]:
            seen.append("fetch")
            return []

        async def unsubscribe(self) -> None:
            seen.append("unsubscribe")

    class NC:
        def jetstream(self) -> object:
            return self

        async def pull_subscribe(self, *_args: object, **_kwargs: object) -> Sub:
            seen.append("subscribe")
            return Sub()

        async def drain(self) -> None:
            seen.append("drain")

    heads = iter(["match", "mismatch", "match"])

    async def read_head(_engine: object) -> str:
        value = next(heads)
        seen.append(value)
        return value

    class Executor:
        def __init__(self, **_kwargs: object) -> None:
            pass

    async def sleep(_stop: asyncio.Event, _seconds: float) -> None:
        # The second closed check is still blocked; do not fetch again.
        seen.append("blocked")
        stop.set()

    async def connect(*_args: object, **_kwargs: object) -> NC:
        return NC()

    monkeypatch.setattr(role, "connect_nats", connect)
    monkeypatch.setattr(role, "create_registry_engine", Engine)
    monkeypatch.setattr(role, "guard_enabled", lambda: True)
    monkeypatch.setattr(role, "own_head", lambda: "match")
    monkeypatch.setattr(schema_guard, "database_head", read_head)
    monkeypatch.setattr(role, "SchemaGate", lambda engine, head: SchemaGate(engine, head, open_recheck=0))
    monkeypatch.setattr(role, "sleep_or_stop", sleep)
    monkeypatch.setattr(role, "Executor", Executor)
    monkeypatch.setattr(role, "NatsEventSink", lambda nc: type("Sink", (), {"publish": lambda self, event: None})())
    asyncio.run(asyncio.wait_for(role._run_executor(stop), 5))
    assert seen.count("fetch") == 1
    assert seen.index("mismatch") > seen.index("fetch")
    assert seen.index("blocked") > seen.index("mismatch")
    assert seen.count("drain") == 1
    assert seen.index("unsubscribe") < seen.index("drain")
