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


def _wrapper_fixture(
    tmp_path: Path, *, rel: str = "/user.slice/fixture.service/main", writable: bool = True,
) -> Path:
    wrapper = tmp_path / "deploy" / "host" / "run-executor.sh"
    wrapper.parent.mkdir(parents=True)
    source = (ROOT / "deploy" / "host" / "run-executor.sh").read_bytes()
    # Redirect only filesystem inputs in the private copy, not its condition
    # or branch bodies. The shell's real -w check uses disposable files.
    wrapper.write_bytes(source.replace(b"/sys/fs/cgroup", b"${CAND34_CGROUP_FS}"))
    wrapper.chmod(0o755)
    proc = tmp_path / "proc-cgroup"
    proc.write_text(f"0::{rel}\n")
    cgroup_fs = tmp_path / "cgroupfs"
    parent = cgroup_fs / str(Path(rel).parent).lstrip("/")
    parent.mkdir(parents=True)
    if writable:
        (parent / "cgroup.procs").write_text("")
    commands = tmp_path / "fixture-bin"
    commands.mkdir()
    sed = commands / "sed"
    sed.write_text(
        "#!/bin/sh\n"
        "[ \"$#\" -eq 3 ] && [ \"$1\" = -n ] && "
        "[ \"$2\" = 's/^0:://p' ] && [ \"$3\" = /proc/self/cgroup ] || exit 64\n"
        "printf 'read\\n' >> \"$CAND34_PROC_READ\"\n"
        "exec /usr/bin/sed \"$1\" \"$2\" \"$CAND34_PROC_CGROUP\"\n"
    )
    sed.chmod(0o755)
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


def _run_wrapper(wrapper: Path, override: str | None) -> subprocess.CompletedProcess[str]:
    root = wrapper.parents[2]
    env = os.environ.copy()
    env.pop("CANDYBAR_CGROUP_ROOT", None)
    env.update({
        "PATH": str(root / "fixture-bin") + os.pathsep + env.get("PATH", os.defpath),
        "CAND34_CGROUP_FS": str(root / "cgroupfs"),
        "CAND34_PROC_CGROUP": str(root / "proc-cgroup"),
        "CAND34_PROC_READ": str(root / "proc-read"),
    })
    if override is not None:
        env["CANDYBAR_CGROUP_ROOT"] = override
    return subprocess.run(
        [str(wrapper)], env=env, cwd=wrapper.parent, capture_output=True,
        text=True, check=True, timeout=5,
    )


@pytest.mark.parametrize("override", ["", "/disposable/cgroup/root"])
def test_wrapper_preserves_explicit_scope_override(tmp_path: Path, override: str) -> None:
    result = _run_wrapper(_wrapper_fixture(tmp_path), override)
    assert json.loads(result.stdout) == {
        "argv": ["daemon", "--roles", "executor"], "cgroup": override,
    }
    assert not (tmp_path / "proc-read").exists()
    assert result.stderr == ""


def test_wrapper_selects_writable_delegated_parent(tmp_path: Path) -> None:
    wrapper = _wrapper_fixture(tmp_path)
    result = _run_wrapper(wrapper, None)
    assert json.loads(result.stdout) == {
        "argv": ["daemon", "--roles", "executor"],
        "cgroup": str(tmp_path / "cgroupfs" / "user.slice" / "fixture.service"),
    }
    assert (tmp_path / "proc-read").read_text() == "read\n"
    assert result.stderr == ""


@pytest.mark.parametrize(
    "rel,writable", [("/user.slice/fixture.service/other", True),
                     ("/user.slice/fixture.service/main", False)],
)
def test_wrapper_falls_back_without_delegation(tmp_path: Path, rel: str, writable: bool) -> None:
    wrapper = _wrapper_fixture(tmp_path, rel=rel, writable=writable)
    result = _run_wrapper(wrapper, None)
    assert json.loads(result.stdout) == {
        "argv": ["daemon", "--roles", "executor"], "cgroup": "",
    }
    assert (tmp_path / "proc-read").read_text() == "read\n"
    assert f"no delegated cgroup at {rel}; invocations run unscoped" in result.stderr


def test_guard_recloses_fetch_loop_after_cached_open(monkeypatch: pytest.MonkeyPatch) -> None:
    """A later head mismatch prevents a second invoke fetch, not only initial fetch."""
    seen: list[str] = []
    stop = asyncio.Event()

    class Engine:
        async def dispose(self) -> None:
            seen.append("dispose")

    class Sub:
        async def fetch(self, *_args: object, **_kwargs: object) -> list[object]:
            # A broken guard must fail, not starve wait_for with synchronous
            # empty fetches. Bound the regression even if the gate is bypassed.
            await asyncio.sleep(0)
            seen.append("fetch")
            assert seen.count("fetch") <= 1, "invoke fetched again before schema reclosure stopped it"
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
