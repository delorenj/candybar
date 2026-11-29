"""AD-22 source gate: check effective loader names and JSON registrations.

rg enumerates unignored files including hidden project manifests. Fixture inputs
use .fixture suffixes and are materialized in private dirs by the tests, so they
are not deployable definitions. Any scan/read/parse error exits 2, never green.
"""
from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

from candybar.project import FILE_SUFFIX, PROJECT_FILE, Project, load_file

FORBIDDEN = "candybar-watchdog"
LABEL = "check-watchdog-not-a-candybar"


def registration_names(value: object) -> Iterator[str]:
    if isinstance(value, dict):
        name = value.get("name")
        if isinstance(name, str):
            yield name
        for child in value.values():
            yield from registration_names(child)
    elif isinstance(value, list):
        for child in value:
            yield from registration_names(child)


def main() -> int:
    try:
        scan = subprocess.run(
            ["rg", "--files", "--hidden", "--null", "--glob", "!.git/**",
             "--glob", "candybar.toml", "--glob", f"*{FILE_SUFFIX}", "--glob", "*.json", "."],
            capture_output=True, check=False,
        )
    except OSError as exc:
        print(f"{LABEL}: ERROR: cannot scan: {exc}", file=sys.stderr)
        return 2
    if scan.returncode not in (0, 1):
        print(f"{LABEL}: ERROR: rg failed: {scan.stderr.decode(errors='replace')}", file=sys.stderr)
        return 2
    errors: list[str] = []
    violations: list[str] = []
    for raw_path in scan.stdout.split(b"\0"):
        if not raw_path:
            continue
        path = Path(raw_path.decode()).absolute()
        if path.suffix == ".json":
            try:
                names = list(registration_names(json.loads(path.read_text(encoding="utf-8"))))
            except (OSError, ValueError) as exc:
                errors.append(f"{path}: {exc}")
                continue
        else:
            # Same parse/validation/name inference as CLI sync/register, including
            # aggregate table keys, legal TOML quoting and implicit file stems.
            project = None
            if path.name == PROJECT_FILE:
                project = Project(path.parent)
            elif path.parent.name == ".candybars":
                project = Project(path.parent.parent)
            result = load_file(path, project=project)
            errors.extend(result.errors)
            names = [definition.name for definition in result.defs]
        if FORBIDDEN in names:
            violations.append(f"{path}: effective name {FORBIDDEN!r} (AD-22: never a candybar)")
    for message in violations:
        print(f"{LABEL}: FAIL: {message}", file=sys.stderr)
    for message in errors:
        print(f"{LABEL}: ERROR: {message}", file=sys.stderr)
    if violations:
        return 1
    if errors:
        return 2
    print(f"{LABEL}: OK (watchdog is not a candybar)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
