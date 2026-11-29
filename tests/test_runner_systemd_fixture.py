"""Opt-in real user-manager proof using ONLY unique disposable runtime units.

No production holder or service is edited/started. A separate holder is started
for this fixture, then stopped and removed with all fixture units in finally.
The existing historical live suite shares the production holder; do not opt it
in for this check. CANDYBAR_TEST_RUNNER_FIXTURE=1 opts into this isolated fixture.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
from pathlib import Path
from uuid import uuid4

import pytest

from candybar.executor import systemd_runner as sr
from candybar.executor.runner import ProcessRegistry
from candybar.executor.worker import Executor, resolve_outcome
from candybar.runners import SystemdRunner
from test_executor import FakeBus, FakeMsg, FakeStore, make_command

pytestmark = pytest.mark.skipif(
    os.environ.get("CANDYBAR_TEST_RUNNER_FIXTURE") != "1",
    reason="set CANDYBAR_TEST_RUNNER_FIXTURE=1 for disposable real user-manager units",
)


def test_disposable_units_retain_accounting_env_result_and_terminal_outcomes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def ctl(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["systemctl", "--user", *args], capture_output=True, text=True, timeout=15, check=False
        )

    prefix = f"cand35-fixture-{uuid4().hex}"
    runtime = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"))
    units = runtime / "systemd" / "user"
    units.mkdir(parents=True, exist_ok=True)
    holder = f"{prefix}-holder.service"
    monkeypatch.setattr(sr, "HOLDER_UNIT", holder)
    host = sr.SystemdHost(unit_dir=units, runtime_dir=runtime)
    names = {k: f"{prefix}-{k}.service" for k in ("ok", "fail", "missing", "alert")}
    names["holder"] = holder
    seen = tmp_path / "seen.txt"
    alert = tmp_path / "alert.txt"
    hook = tmp_path / "executor-hook"
    literal = tmp_path / "literal.env"
    literal.write_text("FIXTURE_LITERAL=kept\n")
    script = tmp_path / "job.py"
    script.write_text(
        "import json,os,time\n"
        f"with open({str(seen)!r},'a') as f: f.write(os.environ['CANDYBAR_INVOCATION_ID']+' '+os.environ['FIXTURE_LITERAL']+'\\n')\n"
        "x=bytearray(8_000_000)\n"
        "start=time.monotonic()\n"
        "while time.monotonic()-start < 0.12: sum(range(10000))\n"
        "with open(os.environ['CANDYBAR_RESULT_FILE'],'w') as f: json.dump({'status':'success','metrics':{'token_spend':41}},f)\n"
    )
    python = shutil.which("python3")
    assert python is not None
    blobs = {
        "holder": "[Service]\nExecStart=/usr/bin/sleep infinity\n",
        "ok": (
            "[Service]\nType=oneshot\nMemoryAccounting=yes\nCPUAccounting=yes\n"
            f"EnvironmentFile={literal}\nNoNewPrivileges=yes\nTimeoutStartSec=5\n"
            f"ExecStart={python} {script}\n"
        ),
        "fail": (
            f"[Unit]\nOnFailure={names['alert']}\n[Service]\nType=oneshot\n"
            "ExecStart=/bin/sh -c 'echo fixture-out; echo fixture-err >&2; exit 3'\n"
        ),
        "missing": "[Service]\nType=oneshot\nExecStart=/nonexistent/cand35-fixture\n",
        "alert": f"[Service]\nType=oneshot\nExecStart=/usr/bin/touch {alert}\n",
    }
    for name in names.values():
        assert ctl("show", name, "-p", "LoadState", "--value").stdout.strip() == "not-found"
    async def invoke(kind: str):
        return await asyncio.wait_for(
            sr.run_systemd(
                runner=SystemdRunner(kind="systemd", unit=names[kind]), host=host,
                invocation_id=uuid4(), candybar_id=uuid4(), trigger="manual", tick_id=None,
            ), 20,
        )

    try:
        for kind, body in blobs.items():
            (units / names[kind]).write_text(body)
        assert ctl("daemon-reload").returncode == 0
        assert ctl("start", holder).returncode == 0
        # Negative control: without the holder reference, successful oneshot accounting is GC'd.
        assert ctl("start", "--wait", names["alert"]).returncode == 0
        unheld = ctl("show", names["alert"], "-p", "MemoryPeak", "-p", "InvocationID").stdout
        assert "MemoryPeak=[not set]" in unheld and "InvocationID=\n" in unheld
        alert.unlink()
        first = asyncio.run(invoke("ok"))
        assert resolve_outcome(first).success and first.memory_peak_bytes > 0
        assert first.cpu_seconds is not None and first.cpu_seconds > 0
        assert first.cpu_load > 0
        assert first.result is not None and first.result.metrics.token_spend == 41
        assert ctl("show", names["ok"], "-p", "RemainAfterExit", "--value").stdout.strip() == "no"
        assert ctl("show", names["ok"], "-p", "Restart", "--value").stdout.strip() == "no"
        assert ctl("show", names["ok"], "-p", "NoNewPrivileges", "--value").stdout.strip() == "yes"
        assert ctl("show", names["ok"], "-p", "TimeoutStartUSec", "--value").stdout.strip() == "5s"
        stamp = host.holder_dropin.stat().st_mtime_ns
        second = asyncio.run(invoke("ok"))
        assert resolve_outcome(second).success and second.memory_peak_bytes > 0
        lines = seen.read_text().splitlines()
        assert len(lines) == 2 and lines[0] != lines[1] and all(s.endswith(" kept") for s in lines)
        assert host.holder_dropin.stat().st_mtime_ns == stamp
        # Drive real services through the worker terminal record path, including native OnFailure.
        async def terminal(kind: str):
            from candybar.executor.targets import run_on_failure, run_target

            target = {"kind": "systemd", "unit": names[kind], "on_failure": ["touch", str(hook)]}
            store, bus = FakeStore(entrypoint=target), FakeBus()
            async def run(**kw):
                return await run_target(host=host, **kw)
            async def on_failure(runner, **kw):
                return await run_on_failure(runner, host=host, **kw)
            executor = Executor(
                by_key=store.by_key, entrypoint=store.get_entrypoint, record=store.record,
                publish=bus.publish, run=run, on_failure=on_failure, registry=ProcessRegistry(),
            )
            msg = FakeMsg(make_command().model_dump_json().encode())
            await asyncio.wait_for(executor.handle_message(msg), 20)
            assert msg.acked == 1 and not msg.naks
            assert len(store.records) == 1
            return store.records[0]
        ok = asyncio.run(terminal("ok"))
        assert ok.result == "success" and not hook.exists()
        failed = asyncio.run(terminal("fail"))
        assert failed.result == "fail" and failed.exit_code == 3
        assert "exit status 3" in failed.error_message
        assert "fixture-out" in failed.stderr_tail and "fixture-err" in failed.stderr_tail
        assert not hook.exists()
        # Native OnFailure is a local touch only; wait boundedly for systemd's job queue.
        async def await_native_alert():
            for _ in range(100):
                if alert.exists():
                    return
                await asyncio.sleep(0.02)
            pytest.fail("native OnFailure did not create its local marker")
        asyncio.run(asyncio.wait_for(await_native_alert(), 3))
        missing = asyncio.run(terminal("missing"))
        assert missing.result == "fail" and missing.error_message
        assert hook.exists()  # same executor hook is active when native OnFailure is absent
        print(f"real fixture success: memory={first.memory_peak_bytes}, cpu_s={first.cpu_seconds}; "
              f"terminal success/fail/unstartable={ok.result}/{failed.result}/{missing.result}")
    finally:
        for name in names.values():
            ctl("stop", name)
            ctl("reset-failed", name)
            (units / name).unlink(missing_ok=True)
            shutil.rmtree(units / f"{name}.d", ignore_errors=True)
            host.env_file(name).unlink(missing_ok=True)
        ctl("daemon-reload")
        assert all(not (units / name).exists() for name in names.values())
