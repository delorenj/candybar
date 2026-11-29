"""Opt-in checks against owning sources; all transports and state are isolated.

Set HINDSIGHT_SOURCE_CHECKS=1 to inspect this host's canonical sources. These
checks execute selected AST functions or a sandbox copy, never a live unit.
"""

import ast
import json
import os
import subprocess
import sys
import types
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import Mock

import pytest

pytestmark = pytest.mark.skipif(
    os.environ.get("HINDSIGHT_SOURCE_CHECKS") != "1", reason="owning-source checks require opt-in"
)
HOME = Path.home()
PROBE = HOME / ".agents/hooks/hindsight/hindsight-write-probe.sh"
ANALYZER = HOME / "docker/stacks/ai/hindsight/scripts/memory_performance_analyzer.py"
DOCTOR = HOME / ".local/bin/infra-doctor"


def selected_function(path: Path, name: str, namespace: dict):
    node = next(n for n in ast.parse(path.read_text()).body if isinstance(n, ast.FunctionDef) and n.name == name)
    # Compile only a function body so module-level auth and main never execute.
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(path), "exec"), namespace)  # noqa: S102
    return namespace[name]


def test_analyzer_alert_uses_existing_route_without_transport() -> None:
    transport = Mock()
    request = Mock(return_value="isolated-request")
    namespace = {
        "urllib": types.SimpleNamespace(request=types.SimpleNamespace(Request=request, urlopen=transport)),
        "sys": sys,
    }
    selected_function(ANALYZER, "send_ntfy_alert", namespace)("isolated", "fixture", "high")
    assert request.call_args.args == ("https://ntfy.delo.sh/infra",)
    assert request.call_args.kwargs["method"] == "POST"
    assert request.call_args.kwargs["headers"]["Priority"] == "high"
    transport.assert_called_once_with("isolated-request", timeout=5)


@pytest.mark.parametrize("source", [ANALYZER, ANALYZER.with_name("template_sweeper.py")])
def test_analysis_psql_keeps_op_run_and_password_variable(source: Path) -> None:
    runner = Mock(return_value=types.SimpleNamespace(returncode=0, stdout=b"row\n", stderr=b""))
    command_output = Mock(return_value=b"row\n")
    namespace = {
        "subprocess": types.SimpleNamespace(run=runner, check_output=command_output), "sys": sys,
        "ENV_OP_FILE": HOME / "docker/stacks/ai/hindsight/.env.op",
    }
    function = selected_function(source, "psql_query", namespace)
    assert function("SELECT isolated_fixture") == ["row"]
    called = runner if source == ANALYZER else command_output
    argv = called.call_args.args[0]
    assert argv[:3] == ["op", "run", "--env-file"]
    assert argv[3].endswith("/hindsight/.env.op")
    assert argv[4:7] == ["--", "sh", "-c"]
    assert 'PGPASSWORD="$HINDSIGHT_DB_PASSWORD" psql' in argv[7]


def executable(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(0o700)


@pytest.mark.parametrize("scenario", ["ok", "retain-fail", "no-facts", "consolidation-fail", "trace-fail"])
def test_probe_readback_and_transition_alerts_in_sandbox(tmp_path: Path, scenario: str) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    alert_log = tmp_path / "alerts.jsonl"
    state = tmp_path / "state"
    state.mkdir()
    # OK is a recovery transition; each failure is an initial outage transition.
    (state / "state").write_text("FAIL" if scenario == "ok" else "OK")
    executable(tmp_path / ".local/bin/ntfy-alert", f"#!{sys.executable}\nimport json,sys\nwith open({str(alert_log)!r}, 'a') as f: f.write(json.dumps(sys.argv[1:])+'\\n')\n")
    executable(bin_dir / "logger", "#!/bin/sh\nexit 0\n")
    executable(bin_dir / "hindsight-auth", "#!/bin/sh\nexit 0\n")
    executable(bin_dir / "hindsight", f"#!{sys.executable}\n" + """
import datetime,json,os,sys
scenario=os.environ['SCENARIO']
if sys.argv[1:3] == ['memory','retain']:
    if scenario=='retain-fail':
        print('isolated retain failure'); sys.exit(1)
    print('{}')
else:
    fact={'document_id':'infra-doctor-write-probe','fact_type':'world','mentioned_at':datetime.datetime.now(datetime.UTC).isoformat(),'id':'fixture-fact','consolidated_at':'fixture-time'}
    if scenario=='consolidation-fail': fact['consolidation_failed_at']='fixture-time'
    print(json.dumps({'items':[] if scenario=='no-facts' else [fact]}))
""")
    executable(bin_dir / "curl", f"#!{sys.executable}\n" + """
import json,os,sys
if 'llm-requests' in sys.argv[-1]:
    status='fail' if os.environ['SCENARIO']=='trace-fail' else 'success'
    print(json.dumps({'items':[{'operation':leg,'status':status,'error':'isolated'} for leg in ('retain','consolidation')]}))
else: print('{"operations":[]}')
""")
    sandbox = tmp_path / "probe.sh"
    sandbox.write_bytes(PROBE.read_bytes())
    env = {
        "HOME": str(tmp_path), "PATH": f"{bin_dir}:/usr/bin:/bin",
        "HINDSIGHT_BIN": str(bin_dir / "hindsight"), "PROBE_STATE_DIR": str(state),
        "SCENARIO": scenario, "CONSOLIDATION_WAIT": "0",
    }
    result = subprocess.run(["/bin/bash", str(sandbox)], check=False, env=env, capture_output=True, text=True, timeout=15)
    assert result.returncode == (0 if scenario == "ok" else 1), result.stderr
    alerts = [json.loads(line) for line in alert_log.read_text().splitlines()]
    assert len(alerts) == 1
    if scenario == "ok":
        assert "recovered" in " ".join(alerts[0])
        assert "extracted and consolidated" in (state / "last-success").read_text()
        assert (state / "state").read_text().strip() == "OK"
    else:
        assert "write path is DOWN" in " ".join(alerts[0])
        assert not (state / "last-success").exists()
        assert (state / "state").read_text().strip() == "FAIL"
        # A persistent failure does not send another notification.
        again = subprocess.run(["/bin/bash", str(sandbox)], check=False, env=env, capture_output=True, timeout=15)
        assert again.returncode == 1
        assert len(alert_log.read_text().splitlines()) == 1


def shell_function(text: str, name: str) -> str:
    start = text.index(f"{name}() {{")
    end = text.index("\n}", start) + 2
    return text[start:end]


@pytest.mark.parametrize("state", ["fresh", "stale", "missing"])
def test_deadman_two_hour_boundary_without_live_state(tmp_path: Path, state: str) -> None:
    text = DOCTOR.read_text()
    stamp = tmp_path / "last-success"
    if state != "missing":
        stamp.touch()
        age = 7190 if state == "fresh" else 7210
        now = datetime.now(UTC).timestamp()
        os.utime(stamp, (now - age, now - age))
    script = "record_result() { printf '%s|%s|%s\\n' \"$1\" \"$2\" \"$3\"; }\n"
    script += shell_function(text, "human_age") + "\n" + shell_function(text, "probe_file_age")
    script += '\nprobe_file_age hindsight-write-probe-deadman "$1" 7200\n'
    result = subprocess.run(["/bin/bash", "-c", script, "isolated", str(stamp)], check=False, capture_output=True, text=True, timeout=5)
    assert result.returncode == (0 if state == "fresh" else 1)
    assert ("|OK|" if state == "fresh" else "|FAIL|") in result.stdout
    assert ("last success" if state == "fresh" else "stale" if state == "stale" else "missing") in result.stdout
