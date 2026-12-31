#!/usr/bin/env python3
"""Single-use candybar: check on a schedule, alert once, then retire itself.

    single_use.py arm NAME --say "Words to speak" [--schedule "*/5 * * * *"] [--days 14]
                      [--wake SESSION_ID --wake-say "What to do next"] -- CHECK [ARG...]
    single_use.py run NAME        what Candybar fires; not for people
    single_use.py cancel NAME     stop waiting and retire it

CHECK exits 0 when the awaited thing happened, 75 when it has not, anything else on error. On 0 the words are
spoken through Earshot at the active seat, or on the phone's alarm channel when that seat is muted or fails.
Only then is the candybar archived (Candybar has no hard delete: archived means paused and hidden from `ls`)
and its local files removed. A failed alert is retried on the next fire. After --days it retires with an ntfy note.

--wake also types --wake-say, tagged [crank], into the pane where that agent session is live, so it carries on with
the work. The pane is looked up at that moment. A closed session or an unsent draft in its box means it tries again
on the next fire; the words are still spoken only once.

The check command stays in a private file under ~/.local/state/candybar/single-use/, so names and addresses
never reach the registry or a repo. Do not put private text in --say: the Earshot bucket is public.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

NOT_YET = 75
FAILURES_BEFORE_NOTICE = 3
HOME = Path.home()
STATE = Path(os.environ.get("CANDYBAR_SINGLE_USE_DIR") or HOME / ".local/state/candybar/single-use")
CANDYBAR = os.environ.get("CANDYBAR_BIN") or str(Path(__file__).resolve().parents[1] / ".venv/bin/candybar")
EARSHOT = os.environ.get("EARSHOT_BIN") or str(HOME / ".local/bin/earshot")
PJ = os.environ.get("PJ_BIN") or str(HOME / ".local/bin/pj")
SEND = os.environ.get("ZCRANK_SEND_BIN") or str(HOME / ".local/bin/zcrank-send")
NTFY = os.environ.get("NTFY_ALERT_BIN") or str(HOME / ".local/bin/ntfy-alert")


def sh(argv: list[str], timeout: int = 90) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return subprocess.CompletedProcess(argv, 1, "", f"{type(exc).__name__}: {argv[0]}")


def spec_path(name: str) -> Path:
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,60}", name):
        sys.exit("NAME must be lowercase letters, digits and dashes")
    return STATE / f"{name}.json"


def save(path: Path, spec: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(spec, indent=2))
    tmp.chmod(0o600)
    tmp.replace(path)


def notice(text: str) -> None:
    sh([NTFY, "--title", "[candybar] single-use", "--", text])


def speak(text: str) -> str | None:
    """Where the words went, or None when nothing could play them."""
    seat = sh([EARSHOT, "say", "--seat", "auto", "--slug", "single-use", "--", text])
    if seat.returncode == 0 and "muted:" not in seat.stdout:
        return "active seat"
    alarm = sh([EARSHOT, "alarm", "--slug", "single-use", "--", text])
    if alarm.returncode == 0 and re.search(r"^alarm/\S+$", alarm.stdout, re.MULTILINE):
        return "phone alarm"
    print(f"alert failed: seat={seat.stdout.strip()!r} alarm={alarm.stderr.strip()[-200:]!r}", file=sys.stderr)
    return None


def pane_of(session: str) -> dict | None:
    """The live pane showing this agent session, if any."""
    found = sh([PJ, "crank", "panes", "--json"])
    try:
        rows = json.loads(found.stdout)
    except ValueError:
        return None
    rows = rows if isinstance(rows, list) else rows.get("panes", [])
    return next((row for row in rows if row.get("sessionId") == session), None)


def wake(session: str, text: str) -> bool:
    pane = pane_of(session)
    if pane is None:
        print(f"wake failed: session {session} is not live in any pane", file=sys.stderr)
        return False
    sent = sh([SEND, "-p", f"terminal_{pane['paneId']}", "--tab", pane.get("tabName") or "",
               "--session", pane["session"], "--", text])
    if sent.returncode in (0, 4):  # 4: sent, only its log row failed
        return True
    print(f"wake failed: {sent.stderr.strip()[-300:]}", file=sys.stderr)
    return False


def finish(path: Path, spec: dict, target: str) -> int:
    """After the alert: wake the session if one was asked for, then retire."""
    if spec.get("wake") and not spec.get("woken"):
        if not wake(spec["wake"], spec["wake_say"]):
            if time.time() > spec["expires"]:
                notice(f"{path.stem} hit, but its session could not be woken. It was retired.")
                return retire(path, target)
            spec["wake_failures"] = spec.get("wake_failures", 0) + 1
            save(path, spec)
            if spec["wake_failures"] == FAILURES_BEFORE_NOTICE:
                notice(f"{path.stem} hit, but its session is closed or has an unsent draft. It is still trying.")
            return 1
        print("woken")
        spec["woken"] = True
        save(path, spec)
    return retire(path, target)


def retire(path: Path, target: str) -> int:
    done = sh([CANDYBAR, "archive", target])
    if done.returncode != 0:
        print(f"archive failed: {done.stderr.strip()[-300:]}", file=sys.stderr)
        return 1
    path.unlink(missing_ok=True)
    print("retired")
    return 0


def run(name: str) -> int:
    path = spec_path(name)
    target = os.environ.get("CANDYBAR_ID") or name
    if not path.exists():
        return retire(path, target)
    spec = json.loads(path.read_text())
    if spec.get("alerted"):  # alerted before, but the wake or the archive did not go through
        return finish(path, spec, target)
    check = sh(spec["check"])
    if check.returncode == 0:
        where = speak(spec["say"])
        if where is None:
            return 1
        print(f"alerted: {where}")
        spec["alerted"] = where
        save(path, spec)
        return finish(path, spec, target)
    if time.time() > spec["expires"]:
        notice(f"{name} expired without a hit and was retired.")
        return retire(path, target)
    failures = 0 if check.returncode == NOT_YET else spec.get("failures", 0) + 1
    if failures != spec.get("failures", 0):
        spec["failures"] = failures
        save(path, spec)
    if failures == FAILURES_BEFORE_NOTICE:
        notice(f"{name}: the check has failed {failures} times in a row. It is still trying.")
    print("not yet" if not failures else f"check failed (exit {check.returncode}): {check.stderr.strip()[-200:]}")
    return 0 if not failures else 1


def arm(args: argparse.Namespace) -> int:
    path = spec_path(args.name)
    if path.exists():
        sys.exit(f"{args.name} is already armed")
    if bool(args.wake) != bool(args.wake_say):
        sys.exit("--wake and --wake-say go together")
    if args.wake and pane_of(args.wake) is None:
        sys.exit(f"session {args.wake} is not live in any pane")
    first = sh(args.check)
    if first.returncode not in (0, NOT_YET):
        sys.exit(f"the check does not work (exit {first.returncode}): {first.stderr.strip()[-300:]}")
    spec = {"check": args.check, "say": args.say, "expires": time.time() + args.days * 86400}
    save(path, spec | ({"wake": args.wake, "wake_say": args.wake_say} if args.wake else {}))
    manifest = f"""name = {json.dumps(args.name)}
description = "Single-use: checks until it hits, alerts once, then archives itself"
tags = ["single-use"]
schedule = {json.dumps(args.schedule)}
timezone = {json.dumps(args.timezone)}
enabled = false
[runner]
kind = "exec"
argv = ["/usr/bin/python3", "-I", {json.dumps(str(Path(__file__).resolve()))}, "run", {json.dumps(args.name)}]
workdir = {json.dumps(str(HOME))}
timeout_s = 280
"""
    manifest = "[candybar]\n" + manifest.replace("[runner]", "[candybar.runner]")
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "candybar.toml").write_text(manifest)
        for argv in ([CANDYBAR, "register", tmp], [CANDYBAR, "resume", args.name]):
            step = sh(argv)
            if step.returncode != 0:
                path.unlink(missing_ok=True)
                sys.exit(f"{argv[1]} failed: {(step.stderr or step.stdout).strip()[-400:]}")
    print(f"armed {args.name}: {args.schedule} {args.timezone}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("arm")
    p.add_argument("name")
    p.add_argument("--say", required=True)
    p.add_argument("--schedule", default="*/5 * * * *")
    p.add_argument("--timezone", default="America/New_York")
    p.add_argument("--days", type=float, default=14)
    p.add_argument("--wake", metavar="SESSION_ID", help="agent session to wake on a hit")
    p.add_argument("--wake-say", help="what to type into it")
    p.add_argument("check", nargs="+")
    for verb in ("run", "cancel"):
        sub.add_parser(verb).add_argument("name")
    args = parser.parse_args()
    if args.command == "arm":
        return arm(args)
    if args.command == "cancel":
        return retire(spec_path(args.name), args.name)
    return run(args.name)


if __name__ == "__main__":
    sys.exit(main())
