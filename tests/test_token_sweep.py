"""The weekly token sweep: classification, idle and repeat detection, report files. No network, no LLM."""
import json
import sqlite3
import time
from pathlib import Path

from candybar import token_sweep as sweep

NOW = 1_800_000_000.0


def make_profile(home: Path, name: str, sessions: list[dict]) -> None:
    path = home / "profiles" / name
    path.mkdir(parents=True)
    con = sqlite3.connect(path / "state.db")
    con.executescript("""
        create table sessions (id text primary key, source text, input_tokens int, output_tokens int,
            cache_read_tokens int, cache_write_tokens int, api_call_count int, tool_call_count int,
            started_at real, title text);
        create table messages (id integer primary key autoincrement, session_id text, role text, content text);
    """)
    for i, s in enumerate(sessions):
        sid = f"{name}-{i}"
        con.execute("insert into sessions values (?,?,?,0,0,0,?,?,?,?)",
                    (sid, s["source"], s["tokens"], s.get("calls", 5), s.get("tools", 3), s["at"], s.get("title")))
        con.execute("insert into messages (session_id, role, content) values (?,?,?)", (sid, "user", s.get("user", "go")))
        con.execute("insert into messages (session_id, role, content) values (?,?,?)", (sid, "assistant", s.get("out", "did a thing")))
    con.commit()
    con.close()


def test_bloodbank_sessions_are_classified_by_their_first_message():
    assert sweep.bloodbank_kind('Triage the ticket that just entered Todo on the x board: X-1') == "triage"
    assert sweep.bloodbank_kind("X-2 is on the board and Krebs has just dispatched it to you") == "dispatch"
    assert sweep.bloodbank_kind("[coordinator, Claude Code session x] Intake request") == "coordinator-intake"
    assert sweep.bloodbank_kind("The nightly suite failed") == "other"


def test_cron_trigger_key_drops_the_run_stamp():
    assert sweep.trigger_key("p", "cron", "Quarter-day report · Dec 08 06:26", "") == "cron:p:Quarter-day report"


def test_idle_sessions_and_repeated_outputs_are_waste(tmp_path):
    day = 86400
    sessions = []
    for i in range(10):  # a cron pass that answers the same thing every time
        sessions.append({"source": "cron", "title": f"Report · Dec {i + 1:02d} 06:00", "tokens": 400_000, "at": NOW - (i + 1) * day / 2,
                         "out": f"Blocker unchanged for {300 + i} hours; no measured savings; owner must repair ({i})"})
    for i in range(20):  # an oneshot pass that wakes, looks and does nothing
        sessions.append({"source": "oneshot", "tokens": 100_000, "at": NOW - (i + 1) * 3600, "calls": 1, "tools": 0, "out": "[SILENT]"})
    for i in range(4):  # a tool-less one-call answer is not idle for a oneshot: the answer is the work
        sessions.append({"source": "oneshot", "tokens": 100_000, "at": NOW - (i + 1) * 5000, "calls": 1, "tools": 0, "out": f"continue {i}"})
    for i in range(3):  # real work
        sessions.append({"source": "oneshot", "tokens": 100_000, "at": NOW - (i + 1) * 7200, "calls": 9, "tools": 6, "out": f"fixed {i}"})
    make_profile(tmp_path, "peter", sessions)
    report = sweep.sweep(base="unused", home=tmp_path, days=7, now=NOW, rows=[], gateway={})
    by = {t["trigger"]: t for t in report["triggers"]}
    assert by["cron:peter:Report"]["class"] == "ungated-wasteful"
    assert "near-identical" in by["cron:peter:Report"]["why"]
    assert by["oneshot:peter"]["idle_sessions"] == 20  # the 4 "continue" answers are not idle
    assert by["oneshot:peter"]["class"] == "ungated-wasteful"
    rules = {(f["rule"], f["subject"]) for f in report["findings"]}
    assert ("repeated-output", "cron:peter:Report") in rules
    assert ("idle-passes", "oneshot:peter") in rules


def test_heavy_but_real_work_is_useful_not_wasteful(tmp_path):
    sessions = [{"source": "subagent", "tokens": 20_000_000, "at": NOW - i * 3600, "calls": 80, "tools": 60} for i in range(4)]
    make_profile(tmp_path, "pm", sessions)
    report = sweep.sweep(base="unused", home=tmp_path, days=7, now=NOW, rows=[], gateway={})
    (trigger,) = report["triggers"]
    assert trigger["class"] == "useful-but-heavy"
    assert trigger["tokens_per_active_session"] == 20_000_000


def test_heavy_triage_and_surge_are_flagged(tmp_path):
    triage = [{"source": "bloodbank", "tokens": 3_000_000, "at": NOW - i * 3600,
               "user": "Triage the ticket that just entered Todo on the x board: X-1"} for i in range(4)]
    prior = [{"source": "oneshot", "tokens": 10_000_000, "at": NOW - 10 * 86400}]
    now_work = [{"source": "oneshot", "tokens": 80_000_000, "at": NOW - 3600}]
    make_profile(tmp_path, "pm", triage + prior + now_work)
    report = sweep.sweep(base="unused", home=tmp_path, days=7, now=NOW, rows=[], gateway={})
    rules = {(f["rule"], f["subject"]) for f in report["findings"]}
    assert ("heavy-triage", "bloodbank:pm:triage") in rules
    assert ("weekly-surge", "pm") in rules


def test_candybar_rows_are_classified(monkeypatch, tmp_path):
    usage = {
        "gated": {"runs": 100, "token_runs": 10, "tokens": 1_000_000, "max_run_tokens": 100_000, "max_runtime_s": 80},
        "hot": {"runs": 100, "token_runs": 90, "tokens": 5_000_000, "max_run_tokens": 100_000, "max_runtime_s": 80},
        "ungated": {"runs": 400, "token_runs": 400, "tokens": 8_000_000, "max_run_tokens": 100_000, "max_runtime_s": 80},
    }
    jobs = tmp_path / "profiles" / "p" / "cron"
    jobs.mkdir(parents=True)
    (jobs / "jobs.json").write_text(json.dumps({"jobs": [
        {"id": "g", "monitor_script": "m.sh", "enabled_toolsets": ["terminal", "no_mcp"]},
        {"id": "h", "monitor_script": "m.sh", "enabled_toolsets": ["terminal", "no_mcp"]}]}))
    rows = [
        {"id": "1", "name": "gated", "enabled": True, "schedule": "0 * * * *", "runner": {"kind": "hermes", "profile": "p", "job_id": "g"}},
        {"id": "2", "name": "hot", "enabled": True, "schedule": "0 * * * *", "runner": {"kind": "hermes", "profile": "p", "job_id": "h"}},
        {"id": "3", "name": "ungated", "enabled": True, "schedule": "*/8 8-16 * * 1-5",
         "runner": {"kind": "exec", "argv": ["flume", "launch", "p", "--", "chat", "-Q"]}},
    ]
    monkeypatch.setattr(sweep, "row_usage", lambda base, row, since: usage[row["name"]])
    monkeypatch.setattr(sweep.lint, "workforce_query_files", lambda root: [])
    table, findings, _ = sweep.candybar_rows("unused", tmp_path, 7, rows)
    by = {r["name"]: r for r in table}
    assert by["gated"]["class"] == "gated-OK"
    assert by["hot"]["class"] == "ungated-wasteful" and "woke the agent" in by["hot"]["why"]
    assert by["ungated"]["class"] == "ungated-wasteful"
    found = findings_for(table, findings)
    assert ("hot-gate", "hot") in found and ("hot-gate", "ungated") not in found
    assert ("ungated-llm-pass", "ungated") in found


def findings_for(table, lint_findings):
    out = sweep.findings_for([], table, lint_findings, [])
    return {(f["rule"], f["subject"]) for f in out}


def test_report_is_written_and_diffed_against_the_previous_one(tmp_path):
    home = tmp_path / "home"
    make_profile(home, "pm", [{"source": "subagent", "tokens": 90_000_000, "at": NOW - 3600}])
    report = sweep.sweep(base="unused", home=home, days=7, now=NOW, rows=[], gateway={})
    out = tmp_path / "out"
    latest = sweep.write_report(report, out)
    assert latest == out / "latest.md" and (out / "latest.json").exists()
    assert (out / f"{report['generated'][:10]}.md").exists()
    assert "Fleet token-waste sweep" in latest.read_text()
    again = sweep.write_report(report, out)
    assert "0 new finding(s), 0 resolved" in again.read_text()


def test_unreadable_state_db_is_skipped(tmp_path):
    (tmp_path / "profiles" / "broken").mkdir(parents=True)
    (tmp_path / "profiles" / "broken" / "state.db").write_text("not a database")
    assert sweep.read_sessions(tmp_path / "profiles" / "broken" / "state.db", 0, time.time()) == []


def test_a_shared_gateway_key_is_flagged_and_a_dead_gateway_degrades(tmp_path):
    make_profile(tmp_path, "pm", [{"source": "oneshot", "tokens": 1000, "at": NOW - 3600}])
    gateway = {"range": "7d", "accounts": [], "consumers": [
        {"name": "aai:hermes:1791829149839882962", "requests": 900, "output_tokens": 5, "errors": 0, "share": 0.45, "cost_usd": 0},
        {"name": "aai:hermes-penny", "requests": 100, "output_tokens": 5, "errors": 0, "share": 0.05, "cost_usd": 0}]}
    report = sweep.sweep(base="unused", home=tmp_path, days=7, now=NOW, rows=[], gateway=gateway)
    assert ("shared-gateway-key", "aai:hermes:1791829149839882962") in {(f["rule"], f["subject"]) for f in report["findings"]}
    assert "aai:hermes-penny" not in str([f for f in report["findings"] if f["rule"] == "shared-gateway-key"])
    down = sweep.sweep(base="unused", home=tmp_path, days=7, now=NOW, rows=[], gateway={"error": "OSError: no tokies"})
    assert "Unavailable: OSError: no tokies" in sweep.render(down, None)


def test_sized_triage_is_a_triage_trigger_and_gets_its_own_row(tmp_path, monkeypatch):
    sized = "Triage the ticket TOLT-45 at size XL (policy triage-policy.v1 f2357830948c, run 7065f7e05eec)."
    assert sweep.trigger_key("tolt-pm", "oneshot", None, sized) == "oneshot:tolt-pm:triage"
    assert sweep.trigger_key("tolt-pm", "tool", None, sized) == "tool:tolt-pm:triage"
    assert sweep.trigger_key("tolt-pm", "oneshot", None, "weekly pass") == "oneshot:tolt-pm"
    state = tmp_path / "triage"
    state.mkdir()
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(NOW - 3600))
    rec = lambda size, total, over=False: json.dumps({
        "ts": stamp, "key": f"T-{total}", "size": size, "outcome": "triaged", "tokens_total": total,
        "runs": [{"size": size, "token_budget": 100_000, "over_budget": over, "session_id": "s",
                  "tokens": {"input_side": total, "output": 0, "total": total, "calls": 1}}]})
    (state / "receipts.jsonl").write_text("\n".join([rec("XS", 3000), rec("XS", 5000), rec("XL", 120_000, True)]) + "\n")
    monkeypatch.setenv("TRIAGE_STATE_DIR", str(state))
    make_profile(tmp_path, "tolt-pm", [{"source": "oneshot", "tokens": 9000, "at": NOW - 3600, "user": sized}])
    report = sweep.sweep(base="unused", home=tmp_path, days=7, now=NOW, rows=[], gateway={})
    assert "oneshot:tolt-pm:triage" in {t["trigger"] for t in report["triggers"]}
    st = report["sized_triage"]
    assert st["runs"] == 3 and list(st["by_size"]) == ["XS", "XL"]
    assert st["by_size"]["XS"]["mean"] == 4000 and st["by_size"]["XL"]["over_budget"] == 1
    assert ("triage-over-budget", "sized-triage:XL") in {(f["rule"], f["subject"]) for f in report["findings"]}
    assert "## Sized triage runs" in sweep.render(report, None)
