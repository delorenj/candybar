"""Actual worker/report/notifier boundaries for evaluation publication."""
from __future__ import annotations

import json
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import test_steward as steward_fixtures
from candybar.registry.ids import uuid7
from candybar.steward import reports
from candybar.steward.notify import NotifyConfig, StewardNotifier
from test_steward import Reg, ScriptedOpenCode, _verdict, block, command_for, make, run
from test_steward_notify import Msg, Sender

reg = steward_fixtures.reg


@pytest.mark.parametrize("profile", [
    {},
    {"project": {"id": "beta", "name": "Beta", "method": "jev", "confidence": 0.8}},
    {"project": {"id": "beta", "name": "Beta", "method": "manual", "confidence": 1.0}},
])
def test_registered_owner_wins_over_missing_or_advisory_profile(reg: Reg, profile: dict[str, Any]) -> None:
    cb = reg.candybar(tags=["project:alpha"])
    task = reg.task(cb, "evaluate")
    steward = make(reg, ScriptedOpenCode(block(_verdict("Nominal"))), profile=profile)
    run(steward.handle_message(command_for(task)))
    assert task.status == "succeeded", task.error
    assert steward.report_calls[0]["project"] == "alpha"  # type: ignore[attr-defined]


@pytest.mark.parametrize("tags", [[], ["project:"], ["project:alpha", "project:beta"], ["project: alpha "]])
def test_unknown_or_ambiguous_owner_fails_before_agent(reg: Reg, tags: list[str]) -> None:
    cb = reg.candybar(tags=tags)
    task = reg.task(cb, "evaluate")
    op = ScriptedOpenCode(block(_verdict("Nominal")))
    steward = make(reg, op, profile={"project": {"id": "alpha", "method": "manual"}})
    run(steward.handle_message(command_for(task)))
    assert task.status == "failed" and "originating project" in task.error
    assert not op.started and not steward.report_calls  # type: ignore[attr-defined]
    assert cb.id not in reg.profiles


def fake_service(monkeypatch: pytest.MonkeyPatch, state: str = "published") -> list[list[str]]:
    calls: list[list[str]] = []
    content: dict[str, bytes] = {}

    def publish(args: list[str], **kwargs: Any) -> Any:
        calls.append(args)
        source = Path(args[2])
        url = f"https://example.org/{args[args.index('--name') + 1]}/{source.name}"
        content[url] = source.read_bytes()
        receipt = {"ok": True, "state": state, "entry_url": url}
        return SimpleNamespace(returncode=0, stderr="", stdout=json.dumps(receipt) + "\n" + url)

    @contextmanager
    def fetch(url: str, **kwargs: Any) -> Any:
        yield SimpleNamespace(read=lambda: content[url])

    monkeypatch.setattr(reports.subprocess, "run", publish)
    monkeypatch.setattr(reports.urllib.request, "urlopen", fetch)
    return calls


def test_two_uuid7_evaluations_keep_distinct_recoverable_verified_reports(
    reg: Reg, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = fake_service(monkeypatch)
    cb = reg.candybar(name="long" * 50, tags=["project:alpha"])
    first = reg.task(cb, "evaluate")
    second = reg.task(cb, "evaluate")
    del reg.tasks[first.id], reg.tasks[second.id]
    first.id = uuid7(ms=1760000000000, rand=1)
    second.id = uuid7(ms=1760000001000, rand=2)
    assert str(first.id)[:8] == str(second.id)[:8]
    reg.tasks[first.id], reg.tasks[second.id] = first, second
    op = ScriptedOpenCode(block(_verdict("Nominal")), block(_verdict("Nominal")),
                          block({"applied": False, "summary": "No change."}))
    steward = make(reg, op, reports=reports.write_and_upload_async, reports_dir=tmp_path)
    run(steward.handle_message(command_for(first)))
    first_eval = dict(reg.profiles[cb.id].evaluation)
    run(steward.handle_message(command_for(second)))
    assert first.status == second.status == "succeeded", (first.error, second.error)
    assert first.report_key != second.report_key
    names = [c[c.index("--name") + 1] for c in calls]
    assert names[0] != names[1] and all(len(name) <= 200 for name in names)
    assert all(c[c.index("--project") + 1] == "alpha" for c in calls)
    assert reports.report_json_path(first.report_key, tmp_path).exists()
    assert reports.report_json_path(second.report_key, tmp_path).exists()
    follow = reg.task(cb, "refactor", parent_task_id=first.id)
    run(steward.handle_message(command_for(follow)))
    assert follow.status == "succeeded", follow.error
    assert first_eval["reportUrl"] in op.prompts[-1]
    assert reg.profiles[cb.id].evaluation["reportUrl"] not in op.prompts[-1]


def test_pending_never_persists_url_or_queues_followup(reg: Reg, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_service(monkeypatch, "pending")
    cb = reg.candybar(tags=["project:alpha"])
    task = reg.task(cb, "evaluate")
    steward = make(reg, ScriptedOpenCode(block(_verdict("Suboptimal"))), profile={},
                   reports=reports.write_and_upload_async, reports_dir=tmp_path)
    run(steward.handle_message(command_for(task)))
    assert task.status == "failed" and cb.id not in reg.profiles
    assert not any(t.action == "refactor" for t in reg.tasks.values())
    [record] = list(tmp_path.rglob("*.json"))
    assert not json.loads(record.read_text())["evaluation"].get("reportUrl")


def test_notifier_actual_fact_keeps_verified_url_outside_clipped_summary(
    reg: Reg, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_service(monkeypatch)
    cb = reg.candybar(tags=["project:alpha"])
    task = reg.task(cb, "evaluate")
    verdict = _verdict("Nominal")
    verdict["evaluation"]["summary"] = "x" * 1600
    steward = make(reg, ScriptedOpenCode(block(verdict)), profile={},
                   reports=reports.write_and_upload_async, reports_dir=tmp_path)
    run(steward.handle_message(command_for(task)))
    assert task.status == "succeeded", task.error
    completed = reg.published[-1]
    sender = Sender()
    msg = Msg(completed.model_dump_json().encode())
    run(StewardNotifier(NotifyConfig("telegram:1", "p", "https://h.example", tmp_path), sender).handle_message(msg))
    assert msg.acks == ["ack"]
    assert f"Report: {reg.profiles[cb.id].evaluation['reportUrl']}" in sender.sent[0][2]


def test_legacy_key_remains_readable_by_followup(reg: Reg, tmp_path: Path) -> None:
    key = "2026-11-03/candybar-evaluate-vault-2130-01a1a47d.md"
    cb = reg.candybar()
    parent = reg.task(cb, "evaluate", status="succeeded", report_key=key)
    follow = reg.task(cb, "refactor", parent_task_id=parent.id)
    path = reports.report_json_path(key, tmp_path)
    path.parent.mkdir()
    old = _verdict("Nominal")["evaluation"]
    old.update({"taskId": str(parent.id), "reportKey": key, "recommendation": "Legacy recommendation."})
    path.write_text(json.dumps({"evaluation": old}))
    op = ScriptedOpenCode(block({"applied": False, "summary": "No change."}))
    steward = make(reg, op, profile={}, reports_dir=tmp_path)
    run(steward.handle_message(command_for(follow)))
    assert follow.status == "succeeded", follow.error
    assert "Legacy recommendation." in op.prompts[0]


def test_verified_record_write_failure_fails_evaluation(reg: Reg, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_service(monkeypatch)
    def fail_replace(*args: Any) -> None:
        raise OSError("disk error")
    monkeypatch.setattr(reports.os, "replace", fail_replace)
    cb = reg.candybar(tags=["project:alpha"])
    task = reg.task(cb, "evaluate")
    steward = make(reg, ScriptedOpenCode(block(_verdict("Suboptimal"))), profile={},
                   reports=reports.write_and_upload_async, reports_dir=tmp_path)
    run(steward.handle_message(command_for(task)))
    assert task.status == "failed" and "persist verified report" in task.error
    assert cb.id not in reg.profiles and not any(t.action == "refactor" for t in reg.tasks.values())
    [record] = list(tmp_path.rglob("*.json"))
    assert not json.loads(record.read_text())["evaluation"].get("reportUrl")
