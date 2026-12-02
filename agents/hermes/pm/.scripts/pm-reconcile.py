#!/usr/bin/env python3
"""Bounded, read-only owning-PM discovery. No automatic state/label/comment writer."""
from __future__ import annotations
import argparse
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import time

HERE = Path(__file__).resolve().parent
RUNTIME = HERE.parent / "runtime"
DEADLINE = 25
START = time.monotonic()


def run(argv, repo, data=None):
    remaining = DEADLINE - (time.monotonic() - START)
    if remaining <= 0:
        raise ValueError("discovery deadline")
    result = subprocess.run(argv, cwd=repo, input=json.dumps(data) if data is not None else None,
                            capture_output=True, text=True, timeout=remaining,
                            env={**os.environ, "PILOT_READ_ONLY": "1"})
    if result.returncode or len(result.stdout) > 2_000_000:
        raise ValueError("source unavailable or output bound")
    value = json.loads(result.stdout)
    if not isinstance(value, dict):
        raise ValueError("source is not an object")
    return value


def configuration(args):
    if args.repo:
        cfg = {"version": 1, "repo": args.repo, "employee": args.employee, "enabled": True}
    else:
        cfg = json.loads((RUNTIME / "pm-reconcile.json").read_text())
    if not isinstance(cfg, dict) or set(cfg) != {"version", "repo", "employee", "enabled"} or cfg["version"] != 1 or cfg["enabled"] is not True:
        raise ValueError("observation disabled or policy unavailable")
    if not isinstance(cfg["repo"], str) or not Path(cfg["repo"]).is_absolute() or not Path(cfg["repo"]).is_dir():
        raise ValueError("repo unavailable")
    if not isinstance(cfg["employee"], str) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", cfg["employee"]):
        raise ValueError("employee unavailable")
    return cfg


def discover(args):
    cfg = configuration(args)
    auth = run(["flume", "reconcile", "authority", cfg["repo"], "--json"], cfg["repo"])
    if auth.get("ok") is not True or auth.get("enabled") is not True or auth.get("employee") != cfg["employee"]:
        raise ValueError("owner disabled, changed or unknown")
    if not isinstance(auth.get("board"), str) or not re.fullmatch(r"[A-Z0-9]+", auth["board"]):
        raise ValueError("board unknown")
    scopes = auth.get("scopes")
    if not isinstance(scopes, list) or not scopes or len(scopes) != len(set(scopes)) or not all(isinstance(s, str) and (s == "(unlabeled)" or re.fullmatch(r"repo:[a-z0-9_-]+", s)) for s in scopes):
        raise ValueError("scope unknown")
    source = HERE / "launch-pass.py"
    spec = importlib.util.spec_from_file_location("pm_declaration", source)
    if spec is None or spec.loader is None:
        raise ValueError("declaration reader unavailable")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    mode = module.load_declaration(Path(cfg["repo"]))
    if mode.get("error") or mode.get("mode") not in ("develop", "launch", "polish", "live") or ((Path(cfg["repo"]) / ".launch.yaml").exists() and not mode.get("raw")):
        raise ValueError("project declaration unknown")
    payload = {"repo": cfg["repo"], "board": auth["board"], "board_id": auth["board_id"], "claimants": auth["claimants"], "employee": cfg["employee"], "scopes": scopes, "offset": args.offset}
    adapter = ["node", str(HERE / "pm-reconcile-pilot.mjs")]
    if args.protected:
        if args.protected != "capabilities":
            path = Path(args.protected)
            if not path.is_absolute() or not path.is_file() or path.stat().st_size > 64000:
                raise ValueError("proposal unavailable")
            payload["request"] = json.loads(path.read_text())
        return run([*adapter, "--protected"], cfg["repo"], payload)
    result = run(adapter, cfg["repo"], payload)
    result["mode"] = {k: mode.get(k) for k in ("mode", "launch_critical", "after_launch", "scopes", "sha")}
    # The same authority must still hold. This detects drift, not commit-time CAS.
    after = run(["flume", "reconcile", "authority", cfg["repo"], "--json"], cfg["repo"])
    if after != auth:
        raise ValueError("owner changed during discovery")
    return result


def main():
    # Keep the old unsafe entry point inert BEFORE reading config or plans.
    if "--apply" in __import__("sys").argv:
        print("REFUSED: protected automatic writes disabled; PX-34 is refusal-only; no writes")
        return 2
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--observe", action="store_true")
    mode.add_argument("--monitor", action="store_true")
    mode.add_argument("--brief", action="store_true")
    mode.add_argument("--protected", metavar="capabilities|ABSOLUTE_PROPOSAL_JSON")
    parser.add_argument("--repo")
    parser.add_argument("--employee")
    parser.add_argument("--offset", type=int, default=0)
    args = parser.parse_args()
    try:
        if args.offset < 0:
            raise ValueError("offset invalid")
        result = discover(args)
        if args.monitor:
            print("pm-reconcile: observation_only")
            print("mode:" + json.dumps(result["mode"], sort_keys=True))
            for row in result["records"]:
                print("|".join([row["ref"], row["scope"], row["lane"], row["reason"], row["fingerprint"]]))
            print("page:" + json.dumps(result["page"], sort_keys=True))
        elif args.brief:
            print((HERE / "pm-reconcile.prompt.md").read_text())
            print(json.dumps(result, sort_keys=True))
        else:
            print(json.dumps(result, sort_keys=True))
        return 0
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError, ImportError):
        print("pm-reconcile: UNAVAILABLE" if args.monitor else json.dumps({"status": "unavailable", "automatic_writes": "disabled", "reason": "owner, mode or Pilot source unavailable; no eligibility inferred"}))
        return 0 if args.monitor else 2


if __name__ == "__main__":
    raise SystemExit(main())
