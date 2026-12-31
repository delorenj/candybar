"""Evaluate reports (steward-contract.md section 4, evaluate).

`reportKey` identifies the local Markdown and JSON siblings. Markdown is published
through the installed artifact client; the JSON remains local for follow-ups.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

REPORTS_DIR_ENV = "CANDYBAR_REPORTS_DIR"
DEFAULT_REPORTS_DIR = Path.home() / "code" / "DeLoDocs" / "Reports"
PUBLISHER = Path.home() / ".agents" / "skills" / "artifacts" / "scripts" / "publish.py"
REPORT_ZONE = ZoneInfo("America/New_York")


class ReportError(RuntimeError):
    """The report could not be written or uploaded."""


@dataclass(frozen=True)
class Report:
    date: str
    key: str
    markdown: Path
    json: Path
    url: str


def report_date(moment: datetime) -> str:
    return moment.astimezone(REPORT_ZONE).date().isoformat()


def report_stem(name: str, moment: datetime, task_id: UUID | str) -> str:
    local = moment.astimezone(REPORT_ZONE)
    # Put the full identity before the job name: publish.py caps artifact names
    # at 200 characters, so a long candybar name must not truncate the UUID.
    return f"candybar-evaluate-{UUID(str(task_id)).hex}-{name[:140]}-{local:%H%M}"


def report_key(name: str, moment: datetime, task_id: UUID | str) -> str:
    return f"{report_date(moment)}/{report_stem(name, moment, task_id)}.md"


def report_json_path(key: str, reports_dir: Path | None = None) -> Path:
    """The local `.json` sibling of a stored `reportKey` (it holds the evaluation)."""
    root = (reports_dir or Path(os.environ.get(REPORTS_DIR_ENV) or DEFAULT_REPORTS_DIR)).expanduser()
    return root / (key.removesuffix(".md") + ".json")


def _axes_table(axes: dict[str, Any]) -> list[str]:
    lines = ["| Axis | Rating | Finding |", "|---|---|---|"]
    for axis in ("efficacy", "cost", "value", "usage", "alternatives"):
        entry = axes.get(axis) or {}
        finding = str(entry.get("finding", "")).replace("|", "\\|").replace("\n", " ")
        lines.append(f"| {axis} | {entry.get('rating', '-')} | {finding} |")
    return lines


def render_markdown(
    *,
    name: str,
    evaluation: dict[str, Any],
    definition: dict[str, Any],
    runner: dict[str, Any] | None,
    task: dict[str, Any],
    runs: list[dict[str, Any]],
    follow_up_note: str,
) -> str:
    date = evaluation["reportKey"].split("/", 1)[0]
    ok = sum(1 for r in runs if r.get("result") == "success")
    failed = sum(1 for r in runs if r.get("result") == "fail")
    front = [
        "---",
        f"date: {date}",
        "type: candybar-evaluation",
        f"candybar: {name}",
        f"outcome: {evaluation['outcome']}",
        "generated_by: candybar-steward",
        "tags:",
        "  - candybar",
        "  - steward",
        "  - generated",
        "---",
        "",
    ]
    body = [
        f"# Candybar evaluation: {name}",
        "",
        f"**Outcome: {evaluation['outcome']}.** {evaluation['summary']}",
        "",
        "## Axes",
        "",
        *_axes_table(evaluation.get("axes") or {}),
        "",
        "## Recommendation",
        "",
        evaluation["recommendation"],
        "",
        "## Follow-up",
        "",
        f"`{evaluation['followUp']}`: {follow_up_note}",
        "",
        "## The candybar",
        "",
        f"- id: `{definition.get('id')}`",
        f"- schedule: `{definition.get('schedule')}` ({definition.get('timezone', 'UTC')})",
        f"- state: {'archived' if definition.get('archived') else 'enabled' if definition.get('enabled', True) else 'paused'}",
        f"- runner: `{json.dumps(runner)}`" if runner else "- runner: bare entrypoint",
        f"- last {len(runs)} runs: {ok} succeeded, {failed} failed",
        f"- totals: {definition.get('totalInvoked', 0)} invoked, {definition.get('totalSuccessful', 0)} succeeded",
        "",
        "## Provenance",
        "",
        f"- steward task: `{task.get('id')}` (model `{task.get('model')}`)",
        f"- OpenCode session: `{task.get('sessionId')}`",
        f"- evaluated at: {evaluation['evaluatedAt']}",
        "",
    ]
    return "\n".join(front + body)


def write_and_upload(
    *,
    name: str,
    evaluation: dict[str, Any],
    markdown: str,
    payload: dict[str, Any],
    project: str,
    reports_dir: Path | None = None,
) -> Report:
    """Write local siblings and publish only Markdown; fail unless current bytes match."""
    if not isinstance(project, str) or not project.strip():
        raise ReportError("evaluation has no originating project; enrich or set the project first")
    date, _, file_name = evaluation["reportKey"].partition("/")
    stem = file_name.removesuffix(".md") or f"candybar-evaluate-{name}"
    root = (reports_dir or Path(os.environ.get(REPORTS_DIR_ENV) or DEFAULT_REPORTS_DIR)).expanduser()
    folder = root / date
    md_path = folder / f"{stem}.md"
    json_path = folder / f"{stem}.json"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        md_path.write_text(markdown, encoding="utf-8")
        json_path.write_text(json.dumps(payload, indent=2, default=str) + "\n", encoding="utf-8")
    except OSError as exc:
        raise ReportError(f"could not write the report under {folder}: {exc}") from exc
    try:
        done = subprocess.run(
            [sys.executable, str(PUBLISHER), str(md_path), "--name", stem,
             "--project", project, "--date", date],
            capture_output=True, text=True, timeout=60, check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise ReportError(f"artifact publisher failed: {exc}") from exc
    if done.returncode != 0:
        raise ReportError(f"artifact publisher failed: {(done.stderr or done.stdout).strip()[:300]}")
    lines = done.stdout.strip().splitlines()
    try:
        receipt = json.loads("\n".join(lines[:-1]))
        url = receipt["entry_url"]
        if (receipt.get("ok") is not True or receipt.get("state") not in
                {"published", "duplicate", "superseded"} or not isinstance(url, str)
                or not url.startswith("https://") or lines[-1] != url):
            raise ValueError("publication not terminal or receipt URL invalid")
        with urllib.request.urlopen(url, timeout=20) as response:
            served = response.read()
        if served != md_path.read_bytes():
            raise ValueError("served report differs from local report")
    except (ValueError, KeyError, IndexError, TypeError, OSError, urllib.error.URLError) as exc:
        raise ReportError(f"artifact publication not verified: {exc}") from exc
    # Only a verified URL may enter the parent-specific follow-up record. Replace
    # atomically so a failed write cannot leave a truncated recovery document.
    verified_payload = {**payload, "evaluation": {**evaluation, "reportUrl": url}}
    temporary: str | None = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=folder, delete=False) as output:
            temporary = output.name
            json.dump(verified_payload, output, indent=2, default=str)
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, json_path)
        temporary = None
    except OSError as exc:
        raise ReportError(f"could not persist verified report under {folder}: {exc}") from exc
    finally:
        if temporary is not None:
            try:
                os.unlink(temporary)
            except OSError:
                pass
    return Report(date=date, key=evaluation["reportKey"], markdown=md_path, json=json_path, url=url)


async def write_and_upload_async(**kwargs: Any) -> Report:
    return await asyncio.to_thread(write_and_upload, **kwargs)
