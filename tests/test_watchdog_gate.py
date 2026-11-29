"""AD-22 gate checks real loader-effective names, including hidden projects."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from candybar.project import Project, load_file

ROOT = Path(__file__).resolve().parents[1]
GATE = ROOT / "scripts/check-watchdog-not-a-candybar.sh"
FIXTURES = ROOT / "tests/fixtures/watchdog-gate"


@pytest.mark.parametrize(("fixture", "destination"), [
    ("forbidden-explicit.toml.fixture", "candybar.toml"),
    ("forbidden-literal.toml.fixture", "legacy/candybar.toml"),
    ("forbidden-explicit.toml.fixture", ".candybars/other.candybar.toml"),
    ("forbidden-implicit.toml.fixture", ".candybars/candybar-watchdog.candybar.toml"),
    ("forbidden-implicit.toml.fixture", "candybar-watchdog.candybar.toml"),
    ("forbidden-aggregate.toml.fixture", ".candybar.toml"),
    ("forbidden-aggregate.toml.fixture", ".candybars/collection.candybar.toml"),
    ("forbidden-registration.json.fixture", ".registrations/register.json"),
])
def test_forbidden_effective_name_rejected(tmp_path: Path, fixture: str, destination: str) -> None:
    path = tmp_path / destination
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((FIXTURES / fixture).read_bytes())
    if path.suffix == ".toml":
        project = Project(tmp_path) if destination.startswith(".") else None
        loaded = load_file(path, project=project)
        assert not loaded.errors
        assert "candybar-watchdog" in [d.name for d in loaded.defs]
    cp = subprocess.run(["bash", str(GATE)], cwd=tmp_path, capture_output=True,
                        text=True, timeout=10, check=False)
    assert cp.returncode == 1, cp.stdout + cp.stderr
    assert "effective name 'candybar-watchdog'" in cp.stderr


def test_canary_unrelated_names_and_document_mentions_allowed(tmp_path: Path) -> None:
    (tmp_path / ".candybar.toml").write_bytes((FIXTURES / "allowed-aggregate.toml.fixture").read_bytes())
    named = tmp_path / ".candybars/candybar-watchdog.candybar.toml"
    named.parent.mkdir()
    named.write_text((FIXTURES / "forbidden-explicit.toml.fixture").read_text().replace(
        'name = "candybar-watchdog"', 'name = "watchdog-canary"',
    ))  # Explicit allowed name overrides a forbidden-looking filename.
    (tmp_path / "README.md").write_text('name = "candybar-watchdog"\n')
    (tmp_path / "registration.json").write_text('{"name":"watchdog-canary","description":"candybar-watchdog"}')
    cp = subprocess.run(["bash", str(GATE)], cwd=tmp_path, capture_output=True,
                        text=True, timeout=10, check=False)
    assert cp.returncode == 0, cp.stdout + cp.stderr


@pytest.mark.parametrize(("path", "content"), [
    ("candybar.toml", "BROKEN"),
    ("register.json", '{"name":"watchdog-canary"} BROKEN'),
])
def test_parse_failure_is_not_green(tmp_path: Path, path: str, content: str) -> None:
    (tmp_path / path).write_text(content)
    cp = subprocess.run(["bash", str(GATE)], cwd=tmp_path, capture_output=True,
                        text=True, timeout=10, check=False)
    assert cp.returncode == 2, cp.stdout + cp.stderr
    assert "ERROR" in cp.stderr


def test_missing_scanner_is_not_green(tmp_path: Path) -> None:
    cp = subprocess.run([sys.executable, str(GATE.with_suffix(".py"))], cwd=tmp_path,
                        env=dict(os.environ, PATH=str(tmp_path)), capture_output=True,
                        text=True, timeout=10, check=False)
    assert cp.returncode == 2
    assert "cannot scan" in cp.stderr


def test_ci_uses_synced_loader_before_gate_and_runs_fixtures() -> None:
    workflow = (ROOT / ".github/workflows/ci.yml").read_text()
    assert workflow.index("uv sync --frozen") < workflow.index("bash scripts/check-watchdog-not-a-candybar.sh")
    assert "uv run pytest -q tests/test_watchdog_gate.py" in workflow
