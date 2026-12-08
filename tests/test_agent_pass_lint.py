"""Advisory lint for LLM candybars: ungated passes and memory-receipt prompts. Never gates the doctor exit code."""
import json
from pathlib import Path

from typer.testing import CliRunner

from candybar import agent_pass_lint as lint
from candybar.cli.main import app

OLD_WATCH_STEP = "9. Record a short pass receipt in agent-penny memory: window, counts, notified ids. Never record email content."
OLD_PLAYBOOK = "- Record a short pass receipt in `agent-penny` memory: mode, window, counts and changes. Don't record email content."
GOOD = [
    "Pass receipts go in the pass's own log. Never call `memory` or `hindsight_retain` for a routine receipt.",
    "A routine pass receipt is not a memory.",
    "(otherwise append one line to pass-log.md and stop; never write a routine pass receipt to memory or hindsight)",
    "A genuinely durable fact (an interview booked) may still be retained as a fact.",
]


def test_memory_receipt_rule_flags_the_old_prompts_only():
    assert lint.memory_receipt_lines(OLD_WATCH_STEP)
    assert lint.memory_receipt_lines(OLD_PLAYBOOK)
    for text in GOOD:
        assert lint.memory_receipt_lines(text) == [], text


def test_agent_invocation_detection():
    assert lint.agent_invocation(["/home/x/.local/bin/flume", "launch", "penny", "--", "chat", "-Q"])
    assert lint.agent_invocation(["hermes", "-p", "x", "chat", "-q", "hi"])
    assert lint.agent_invocation(["claude", "-p", "hi"])
    assert not lint.agent_invocation(["/home/x/campaign/bin/penny-watch", "run"])  # the gate is the exec row
    assert not lint.agent_invocation(["/usr/bin/true"])


def test_lint_flags_ungated_exec_and_hermes_and_query_file(tmp_path):
    query = tmp_path / "q.md"
    query.write_text(OLD_WATCH_STEP)
    jobs = tmp_path / "profiles" / "p" / "cron"
    jobs.mkdir(parents=True)
    (jobs / "jobs.json").write_text(json.dumps({"jobs": [
        {"id": "aaaa", "no_agent": False, "prompt": "Record the empty pass in hindsight."},
        {"id": "bbbb", "no_agent": False, "monitor_script": "mon.sh", "prompt": "go"}]}))
    rows = [
        {"name": "exec-ungated", "enabled": True, "schedule": "*/8 8-16 * * 1-5", "timezone": "America/New_York",
         "runner": {"kind": "exec", "argv": ["flume", "launch", "p", "--", "chat", "--query-file", str(query)]}},
        {"name": "hermes-ungated", "enabled": True, "schedule": "0 9 * * *",
         "runner": {"kind": "hermes", "profile": "p", "job_id": "aaaa"}},
        {"name": "hermes-gated", "enabled": True, "schedule": "0 9 * * *",
         "runner": {"kind": "hermes", "profile": "p", "job_id": "bbbb"}},
        {"name": "paused", "enabled": False, "schedule": "* * * * *", "runner": {"kind": "exec", "argv": ["hermes", "chat"]}},
    ]
    report = lint.lint(rows, tmp_path)
    by = {(f["rule"], f["candybar"]): f for f in report["findings"]}
    assert by[("ungated-llm-pass", "exec-ungated")]["severity"] == "warn"  # 270 fires/week
    assert by[("ungated-llm-pass", "hermes-ungated")]["severity"] == "info"  # daily digest
    assert ("ungated-llm-pass", "hermes-gated") not in by
    assert ("memory-receipt", "exec-ungated") in by and ("memory-receipt", "hermes-ungated") in by
    assert not any(f["candybar"] == "paused" for f in report["findings"])
    assert report["status"] == "advisory"


def test_doctor_passes_is_advisory_only(monkeypatch):
    monkeypatch.setattr(lint, "collect_rows", lambda base: [
        {"name": "x", "enabled": True, "schedule": "*/5 * * * *", "runner": {"kind": "exec", "argv": ["hermes", "chat"]}}])
    monkeypatch.setattr(lint, "workforce_query_files", lambda root: [])
    result = CliRunner().invoke(app, ["doctor", "--passes"])
    assert result.exit_code == 0, result.output
    assert "ungated-llm-pass: x" in result.output
    as_json = CliRunner().invoke(app, ["doctor", "--passes", "--json"])
    assert json.loads(as_json.output)["passes"]["summary"]["ungated-llm-pass"] == 1


def test_fat_toolset_and_unmetered_rules(tmp_path):
    jobs = tmp_path / "profiles" / "p" / "cron"
    jobs.mkdir(parents=True)
    (jobs / "jobs.json").write_text(json.dumps({"jobs": [
        {"id": "fat", "monitor_script": "m.sh", "prompt": "go"},
        {"id": "web", "monitor_script": "m.sh", "enabled_toolsets": ["terminal", "web"], "prompt": "go"},
        {"id": "lean", "monitor_script": "m.sh", "enabled_toolsets": ["terminal", "no_mcp"], "prompt": "go"},
        {"id": "script", "no_agent": True, "prompt": ""}]}))
    rows = [{"name": n, "enabled": True, "schedule": "0 9 * * *", "runner": {"kind": "hermes", "profile": "p", "job_id": j}}
            for n, j in (("fat", "fat"), ("web", "web"), ("lean", "lean"), ("script", "script"))]
    rows.append({"name": "blind", "enabled": True, "schedule": "0 9 * * *", "runner": {"kind": "exec", "argv": ["flume", "launch", "p", "--", "chat"]}})
    rows.append({"name": "metered", "enabled": True, "schedule": "0 9 * * *", "runner": {"kind": "exec", "argv": ["flume", "launch", "p", "--", "chat"]}})
    usage = {"blind": {"runs": 5, "token_runs": 0, "max_runtime_s": 240}, "metered": {"runs": 5, "token_runs": 5, "max_runtime_s": 240}}
    report = lint.lint(rows, tmp_path, usage=usage)
    flagged = {(f["rule"], f["candybar"]) for f in report["findings"]}
    assert ("fat-toolset", "fat") in flagged and ("fat-toolset", "web") in flagged
    assert ("fat-toolset", "lean") not in flagged and ("fat-toolset", "script") not in flagged
    assert ("unmetered-llm-pass", "blind") in flagged and ("unmetered-llm-pass", "metered") not in flagged
    assert lint.lint(rows, tmp_path)["summary"]["unmetered-llm-pass"] == 0  # no history, no verdict
