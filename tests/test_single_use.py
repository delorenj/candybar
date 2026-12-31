"""scripts/single_use.py: one hit, one alert, then the candybar is archived and its private file is gone."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/single_use.py"


@pytest.fixture
def box(tmp_path):
    for name in ("candybar", "earshot", "ntfy", "pj", "send"):
        tool = tmp_path / name
        tool.write_text(
            f'#!/bin/sh\necho "$*" >> {tmp_path}/{name}.log\n'
            f'if [ -f {tmp_path}/{name}.sh ]; then . {tmp_path}/{name}.sh; fi\n'
        )
        tool.chmod(0o755)
    (tmp_path / "state").mkdir()

    def run(check="exit 0", **spec):
        path = tmp_path / "state/demo.json"
        body = {"check": ["/bin/sh", "-c", check], "say": "It happened.", "expires": time.time() + 60}
        path.write_text(json.dumps(body | spec))
        return again()

    def again():
        env = os.environ | {
            "CANDYBAR_SINGLE_USE_DIR": str(tmp_path / "state"), "CANDYBAR_BIN": str(tmp_path / "candybar"),
            "EARSHOT_BIN": str(tmp_path / "earshot"), "NTFY_ALERT_BIN": str(tmp_path / "ntfy"), "CANDYBAR_ID": "row-1",
            "PJ_BIN": str(tmp_path / "pj"), "ZCRANK_SEND_BIN": str(tmp_path / "send"),
        }
        return subprocess.run([sys.executable, str(SCRIPT), "run", "demo"], env=env, capture_output=True, text=True, check=False)

    def log(name):
        path = tmp_path / f"{name}.log"
        return path.read_text().splitlines() if path.exists() else []

    run.again, run.log, run.dir = again, log, tmp_path
    run.armed = lambda: (tmp_path / "state/demo.json").exists()
    return run


def test_not_yet_keeps_waiting(box):
    assert box("exit 75").returncode == 0
    assert box.armed() and not box.log("earshot") and not box.log("candybar")


def test_hit_speaks_at_the_seat_then_retires(box):
    assert box().returncode == 0
    assert box.log("earshot") == ["say --seat auto --slug single-use -- It happened."]
    assert box.log("candybar") == ["archive row-1"] and not box.armed()


def test_muted_seat_falls_back_to_the_phone_alarm(box):
    (box.dir / "earshot.sh").write_text('[ "$1" = say ] && echo muted:home/office || echo alarm/x.mp3\n')
    assert box().returncode == 0
    assert box.log("earshot")[1] == "alarm --slug single-use -- It happened." and not box.armed()


def test_failed_alert_is_retried_not_retired(box):
    (box.dir / "earshot.sh").write_text("exit 1\n")
    assert box().returncode == 1
    assert box.armed() and not box.log("candybar")


def test_failed_archive_does_not_alert_twice(box):
    (box.dir / "candybar.sh").write_text("exit 1\n")
    assert box().returncode == 1
    (box.dir / "candybar.sh").unlink()
    assert box.again().returncode == 0
    assert len(box.log("earshot")) == 1 and not box.armed()


def test_broken_check_gives_one_notice(box):
    box("exit 1")
    for _ in range(4):
        assert box.again().returncode == 1
    assert len(box.log("ntfy")) == 1 and box.armed()


def test_expiry_retires_without_an_alert(box):
    assert box("exit 75", expires=0).returncode == 0
    assert not box.log("earshot") and len(box.log("ntfy")) == 1 and not box.armed()


PANES = json.dumps([{"sessionId": "s-1", "paneId": 17, "tabName": "Demo", "session": "Workspace"}])
WAKE = {"wake": "s-1", "wake_say": "Carry on."}


def test_hit_wakes_the_session_then_retires(box):
    (box.dir / "pj.sh").write_text(f"echo '{PANES}'\n")
    assert box(**WAKE).returncode == 0
    assert box.log("send") == ["-p terminal_17 --tab Demo --session Workspace -- Carry on."]
    assert box.log("candybar") == ["archive row-1"] and not box.armed()


def test_refused_wake_is_retried_without_a_second_alert(box):
    (box.dir / "pj.sh").write_text(f"echo '{PANES}'\n")
    (box.dir / "send.sh").write_text("exit 2\n")
    assert box(**WAKE).returncode == 1
    assert box.armed() and not box.log("candybar")
    (box.dir / "send.sh").unlink()
    assert box.again().returncode == 0
    assert len(box.log("earshot")) == 1 and len(box.log("send")) == 2 and not box.armed()


def test_closed_session_keeps_trying_and_gives_one_notice(box):
    (box.dir / "pj.sh").write_text("echo '[]'\n")
    box(**WAKE)
    for _ in range(4):
        assert box.again().returncode == 1
    assert box.armed() and not box.log("send") and len(box.log("ntfy")) == 1 and len(box.log("earshot")) == 1


def test_failed_archive_does_not_wake_twice(box):
    (box.dir / "pj.sh").write_text(f"echo '{PANES}'\n")
    (box.dir / "candybar.sh").write_text("exit 1\n")
    assert box(**WAKE).returncode == 1
    (box.dir / "candybar.sh").unlink()
    assert box.again().returncode == 0
    assert len(box.log("send")) == 1 and not box.armed()
