"""Private systemd-runner -> unit cgroup -> real GpuSampler bridge proof.

Only the manager replies, proc/sysfs tree and pmon producer are fixtures. The
runner, cgroup path helper, pmon reader and PID attribution are production code;
no user manager, physical GPU or production configuration is touched.
"""

from __future__ import annotations

import asyncio
import json
import sys
import textwrap
from functools import partial
from pathlib import Path
from uuid import uuid4

import pytest

from candybar.executor import systemd_runner as sr
from candybar.executor.gpu import PMON_ARGS, GpuSampler
from candybar.executor.runner import ProcessRegistry
from candybar.runners import SystemdRunner
from test_systemd_runner import LOADED, RAN_OK, UNIT


@pytest.mark.parametrize("member_present", [True, False], ids=["unit-pid", "foreign-pids-only"])
def test_systemd_gpu_samples_follow_unit_cgroup_not_systemctl_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, member_present: bool
) -> None:
    manager = "/user.slice/user-1000.slice/user@1000.service"
    slice_name = "app-fixture.slice"
    cgroups = tmp_path / "cgroups"
    unit_scope = cgroups / manager.lstrip("/") / "app.slice" / slice_name / UNIT
    unit_scope.mkdir(parents=True)
    # Deliberately outside Linux's PID range: attribution must use our private
    # proc/cgroup files, never collide with an actual systemctl client PID.
    unit_pid, foreign_pid = 1_000_000_001, 1_000_000_002
    (unit_scope / "cgroup.procs").write_text(f"{unit_pid}\n" if member_present else "")
    proc_root = tmp_path / "proc"
    for pid in (unit_pid, foreign_pid):
        path = proc_root / str(pid)
        path.mkdir(parents=True)
        # Neither sampled PID belongs to the positive systemctl client session.
        (path / "stat").write_text(f"{pid} (fixture) S 1 {pid} 0 0 -1 0\n")
    monkeypatch.setattr(sr, "manager_cgroup", lambda: manager)
    # Preserve the real path helper, redirecting only its filesystem root. An
    # outer mutation replacing this helper with None still disconnects the test.
    monkeypatch.setattr(sr, "unit_cgroup_dir", partial(sr.unit_cgroup_dir, fs_root=str(cgroups)))
    monkeypatch.setattr(sr, "WAIT_SLICE_SECONDS", 0.01)
    release = tmp_path / "release-start"
    client_pid = tmp_path / "systemctl-pid"
    props = {**LOADED, **RAN_OK, "Slice": slice_name}
    systemctl = tmp_path / "systemctl"
    systemctl.write_text(textwrap.dedent(f"""\
        #!{sys.executable}
        import os, pathlib, sys, time
        args = sys.argv[1:]
        if "show" in args:
            props = {props!r}
            for index, arg in enumerate(args):
                if arg == "-p" and args[index + 1] in props:
                    key = args[index + 1]
                    print(key + "=" + props[key])
        elif "start" in args:
            pathlib.Path({str(client_pid)!r}).write_text(str(os.getpid()))
            deadline = time.monotonic() + 5
            while not pathlib.Path({str(release)!r}).exists():
                if time.monotonic() >= deadline:
                    sys.exit(124)
                time.sleep(0.01)
        elif "daemon-reload" not in args:
            sys.exit(2)
        """))
    systemctl.chmod(0o755)
    pmon_argv = tmp_path / "pmon-argv.json"
    pmon = tmp_path / "nvidia-smi"
    pmon.write_text(textwrap.dedent(f"""\
        #!{sys.executable}
        import json, pathlib, signal, sys
        pathlib.Path({str(pmon_argv)!r}).write_text(json.dumps(sys.argv[1:]))
        print("#Time gpu pid sm", flush=True)
        print("t1 0 {unit_pid} 60", flush=True)
        print("t1 0 {foreign_pid} 90", flush=True)
        print("t2 0 {unit_pid} 40", flush=True)
        print("t2 0 {foreign_pid} 90", flush=True)
        signal.pause()
        """))
    pmon.chmod(0o755)
    sampler = GpuSampler(str(pmon), proc_root=proc_root)
    registry = ProcessRegistry()
    host = sr.SystemdHost(
        systemctl=str(systemctl), journalctl=str(systemctl),
        unit_dir=tmp_path / "units", runtime_dir=tmp_path / "runtime",
    )

    async def sampled() -> None:
        # Release the modeled start only after the real pmon reader consumed
        # both sample blocks, rather than depending on a lucky process sleep.
        if sampler._run is not None and sampler._run.data_lines == 4:
            release.touch()

    async def drive():
        try:
            return await asyncio.wait_for(sr.run_systemd(
                runner=SystemdRunner(kind="systemd", unit=UNIT), host=host,
                invocation_id=uuid4(), candybar_id=uuid4(), trigger="manual", tick_id=None,
                gpu=sampler, registry=registry, on_wait=sampled,
            ), 10)
        finally:
            for proc in list(registry.procs):
                ProcessRegistry.terminate(proc)
                await proc.wait()
            await sampler.aclose()

    outcome = asyncio.run(drive())
    assert release.exists(), "the actual GpuSampler reader must consume both pmon blocks"
    assert outcome.exit_code == 0 and outcome.spawn_error is None
    assert int(client_pid.read_text()) not in (unit_pid, foreign_pid)
    assert outcome.gpu_load == (0.5 if member_present else 0.0)
    assert json.loads(pmon_argv.read_text()) == list(PMON_ARGS)
    assert sampler.pmon_starts == 1 and not sampler.disabled
    assert not sampler._sessions and sampler._run is None
    assert not host.env_file(UNIT).exists()
