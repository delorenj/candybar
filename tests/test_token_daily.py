"""Daily token-cost report: window, attribution, partition, analysis, watch list and delivery guards."""
from __future__ import annotations

import base64
import functools
import sqlite3
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from candybar import token_collect as tc
from candybar import token_daily as td
from candybar import token_delivery as tdl
from candybar import token_render as tr

HAS_WINDOW = tc.WINDOW_MODULE_DEFAULT.is_file()
needs_window = pytest.mark.skipif(not HAS_WINDOW, reason="delonet-daily-report skill not installed")


def utc(*a) -> float:
    return datetime(*a, tzinfo=timezone.utc).timestamp()


# --- the shared report day -------------------------------------------------------------------------


@needs_window
def test_report_day_is_0600_to_0559_new_york_including_dst():
    s, e = tc.report_window(date(2026, 12, 8))
    assert (s.timestamp(), e.timestamp()) == (utc(2026, 12, 8, 11), utc(2026, 12, 9, 11))
    # clocks change at 02:00, so the report day that STARTS the evening before carries the odd hour
    s, e = tc.report_window(date(2026, 3, 7))          # spring forward: a 23-hour day
    assert (e - s).total_seconds() == 23 * 3600
    s, e = tc.report_window(date(2026, 10, 31))        # fall back: a 25-hour day
    assert (e - s).total_seconds() == 25 * 3600


@needs_window
def test_latest_closed_day_turns_over_at_0600():
    assert tc.latest_closed_day(datetime(2026, 12, 9, 10, 59, tzinfo=timezone.utc)) == date(2026, 12, 7)
    assert tc.latest_closed_day(datetime(2026, 12, 9, 11, 0, tzinfo=timezone.utc)) == date(2026, 12, 8)


def test_window_helper_fails_closed(monkeypatch, tmp_path):
    monkeypatch.setenv("DDR_WINDOW_MODULE", str(tmp_path / "missing.py"))
    with pytest.raises(RuntimeError):
        tc.window_module()
    bad = tmp_path / "w.py"
    bad.write_text("WINDOW_CONTRACT_VERSION = 99\n")
    monkeypatch.setenv("DDR_WINDOW_MODULE", str(bad))
    with pytest.raises(RuntimeError, match="contract"):
        tc.window_module()


# --- classification -----------------------------------------------------------------------------


def test_ticket_and_workflow_extraction():
    tri = "Triage the ticket that just entered Triage on the TOLT board: TOLT-341 (Fix the thing)"
    assert tc.ticket_ref(tri) == "TOLT-341"
    assert tc.workflow("bloodbank", tri) == "triage"
    assert tc.ticket_ref("NAVI-63 — implement the parser") == "NAVI-63"
    assert tc.ticket_ref("please look at NAVI-63 later") is None        # anchored only
    assert tc.workflow("bloodbank", "Krebs has just dispatched it to you") == "dispatch"
    assert tc.workflow("bloodbank", "a fresh thread on purpose") == "dispatch"
    assert tc.workflow("bloodbank", "something else") == "bloodbank-other"
    # the pre-2026-11-14 name of the triage intake pass, Krebs review turns, voice memos
    groom = 'Groom the ticket that was just created on the transcription-queue board: HEYMA-18 — "t".'
    assert tc.workflow("bloodbank", groom) == "triage" and tc.ticket_ref(groom) == "HEYMA-18"
    assert tc.workflow("bloodbank", 'Review turn from krebs tick. PJAN-9 — "t" on the pjangler board') == "review"
    assert tc.workflow("bloodbank", "[Voice memo transcript - speech-to-text] hi") == "voice-memo"
    assert set(tc.WORKFLOW_LABEL) == set(tc.WORKFLOWS)
    # a long title pushes the dispatch phrase past 200 characters (HEYMA-18, 2026-12-08)
    long = 'HEYMA-18 — "' + "x" * 260 + '" is on the heyma board and Krebs has just dispatched it to you: go'
    assert tc.workflow("bloodbank", long) == "dispatch" and tc.ticket_ref(long) == "HEYMA-18"
    assert tc.workflow("bloodbank", "no ticket " + "x" * 260 + " has just dispatched it to you") == "bloodbank-other"
    # a digit-led Plane identifier is still a ticket
    assert tc.ticket_ref("Triage the ticket that just entered Todo on the 33god board: 33GOD-95 — x") == "33GOD-95"
    assert tc.ticket_ref('33GOD-167 — "lean triage" is on the 33god board') == "33GOD-167"
    assert tc.ticket_ref("2026-12 — not a ticket") is None
    assert tc.workflow("oneshot", "You are the crank attention officer") == "crank"
    assert tc.workflow("oneshot", "weekly pass") == "oneshot-pass"
    assert tc.workflow("cron", "") == "scheduled"
    assert tc.workflow("telegram", "") == "interactive"


def test_roots_follow_parents_and_survive_cycles():
    sessions = {"r": (None,), "c": ("r",), "g": ("c",), "x": ("y",), "y": ("x",), "o": ("gone",)}
    root = tc._roots(sessions)
    assert root["g"] == "r" and root["c"] == "r" and root["r"] == "r"
    assert root["x"] in {"x", "y"} and root["y"] in {"x", "y"}
    assert root["o"] == "o"


# --- request-time attribution over a real state.db shape ---------------------------------------------


def make_db(path: Path, sessions: list[tuple], messages: list[tuple], aux: list[tuple] = ()) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.executescript("""
        create table sessions (id text primary key, parent_session_id text, source text, started_at real,
            last_activity_at real, ended_at real, input_tokens int, cache_read_tokens int, cache_write_tokens int,
            output_tokens int, api_call_count int, title text);
        create table messages (id integer primary key, session_id text, role text, content text, timestamp real);
        create table session_model_usage (session_id text, task text, input_tokens int, cache_read_tokens int,
            cache_write_tokens int, output_tokens int, api_call_count int, first_seen real, last_seen real);
    """)
    con.executemany("insert into sessions values (?,?,?,?,?,?,?,?,?,?,?,?)", sessions)
    con.executemany("insert into messages (session_id, role, content, timestamp) values (?,?,?,?)", messages)
    con.executemany("insert into session_model_usage values (?,?,?,?,?,?,?,?,?)", aux)
    con.commit()
    con.close()


def test_tokens_split_across_days_and_partition_sums(tmp_path):
    d1 = tc.Window("2026-12-07", utc(2026, 12, 7, 11), utc(2026, 12, 8, 11))
    d2 = tc.Window("2026-12-08", utc(2026, 12, 8, 11), utc(2026, 12, 9, 11))
    t = utc(2026, 12, 8, 10)            # one hour before the boundary
    tri = "Triage the ticket that just entered Triage on the TOLT board: TOLT-1 (x)"
    make_db(tmp_path / "profiles/tolt-pm/state.db", [
        # root triage session: 4 calls, 3 on day 1 and 1 on day 2
        ("r", None, "bloodbank", t, t + 7200, None, 400, 0, 0, 40, 4, "triage"),
        # a subagent of it, entirely on day 2
        ("c", "r", "subagent", t + 7200, t + 7300, None, 100, 50, 50, 10, 2, "sub"),
        # an interactive chat on day 2
        ("i", None, "telegram", t + 9000, t + 9100, None, 70, 0, 0, 7, 1, "chat"),
    ], [
        ("r", "user", tri, t),
        ("r", "assistant", "", t + 10), ("r", "assistant", "", t + 20), ("r", "assistant", "", t + 30),
        ("r", "assistant", "", t + 7200),
        ("c", "user", "go", t + 7200), ("c", "assistant", "", t + 7210), ("c", "assistant", "", t + 7290),
        ("i", "assistant", "", t + 9050),
    ], [("r", "compression", 5, 0, 0, 1, 1, t, t + 7100)])
    days = tc.hermes_days(tmp_path, [d1, d2])
    one, two = days["2026-12-07"].rows(), days["2026-12-08"].rows()
    assert sum(r["input"] for r in one) == 300                 # 3 of 4 calls
    assert sum(r["input"] for r in two) == 100 + 200 + 70      # the last call, the child, the chat
    assert sum(r["input"] for r in one + two) == 400 + 200 + 70  # nothing lost or doubled
    child = [r for r in two if r["child"]]
    assert child and child[0]["workflow"] == "triage" and child[0]["ticket"] == "TOLT-1"
    assert {r["workflow"] for r in two} == {"triage", "interactive"}
    assert days["2026-12-08"].spanning[0] == 1
    assert days["2026-12-08"].aux[("tolt-pm", "compression")][0] == 5


# --- analysis ---------------------------------------------------------------------------------------


def test_robust_z_flat_history_is_none_and_spikes_score_high():
    assert td.robust_z(100, [5.0] * 14) is None
    hist = [10e6, 11e6, 9e6, 10.5e6, 9.5e6, 10e6, 12e6, 8e6, 10e6, 11e6]
    assert td.robust_z(80e6, hist) > td.Z_FLAG
    assert abs(td.robust_z(10e6, hist)) < 1


def test_watch_list_opens_resolves_and_reopens():
    a = [{"rule": "spike", "subject": "desk:heyma", "detail": "x"}]
    w = td.update_watch([], a, "2026-12-01", True)
    assert w[0]["status"] == "open"
    for d in ("2026-12-02", "2026-12-03"):
        w = td.update_watch(w, [], d, True)
    assert w[0]["status"] == "open" and w[0]["clean_days"] == 2
    w = td.update_watch(w, [], "2026-12-04", True)
    assert w[0]["status"] == "resolved"
    w = td.update_watch(w, a, "2026-12-05", True)
    assert w[0]["status"] == "reopened" and w[0]["occurrences"] == 2
    w = td.update_watch(w, [], "2026-12-06", False)          # an incomplete day never counts as clean
    assert w[0]["clean_days"] == 0


def test_triage_outliers_fold_into_one_watch_item():
    a = [{"rule": "triage-outlier", "subject": f"T-{i}", "detail": f"T-{i}", "of": 3} for i in range(3)]
    w = td.update_watch([], a, "2026-12-01", True)
    assert len(w) == 1 and w[0]["subject"] == "wf:triage-per-ticket"


def test_size_of_prefers_labels_then_points():
    assert td.size_of({"label_names": ["bug", "size:m"]}) == "M"
    assert td.size_of({"point": "L"}) == "L"
    assert td.size_of({"point": 3}) == "pt 3"
    assert td.size_of({"estimate_point": "uuid"}) == "sized (unmapped)"
    # px show --json once px estimate has set a size (pilot 6f0ec3f)
    assert td.size_of({"estimate_point": "uuid", "size": "M",
                       "estimate": {"point": "uuid", "value": "M", "status": "set"}}) == "M"
    assert td.size_of({"estimate_point": "uuid", "size": None,
                       "estimate": {"point": "uuid", "value": "xl", "status": "set"}}) == "XL"
    assert td.size_of({"size": None, "estimate": {"point": None, "value": None, "status": "unset"}}) == "unsized"
    assert td.size_of({}) == "unsized"


# --- delivery ---------------------------------------------------------------------------------------


def test_gateway_days_slices_hourly_buckets():
    data = {"covered_from": "2026-12-07T00:00:00Z", "since": "2026-12-07T00:00:00Z", "until": "2026-12-09T12:00:00Z",
            "as_of": "2026-12-09T12:00:00Z", "bucket_s": 3600,
            "series": [{"key": "aai:hermes-penny:1", "requests": [1] * 60, "output_tokens": [10] * 60},
                       {"key": "(other)", "requests": [0] * 35 + [2] + [0] * 24, "output_tokens": [0] * 60}]}
    w = tc.Window("2026-12-08", utc(2026, 12, 8, 11), utc(2026, 12, 9, 11))
    old = tc.Window("2026-11-01", utc(2026, 11, 1, 10), utc(2026, 11, 2, 11))
    out = tc.gateway_days([w, old], data)
    day = out["2026-12-08"]
    assert day["available"] and day["requests"] == 24 + 2 and day["output_tokens"] == 240
    assert {c["name"] for c in day["consumers"]} == {"hermes-penny", "(other consumers)"}
    assert out["2026-11-01"]["available"] is False


def _bundle(tmp_path: Path) -> tr.Bundle:
    p = tmp_path / "a.png"
    p.write_bytes(b"\x89PNG fake")
    return tr.Bundle(charts=[], pngs={"workflows": p}, cids={"workflows": "workflows-2026-12-08"}, site=tmp_path)


def test_inline_attachments_carry_content_ids(tmp_path):
    att = tr.inline_attachments(_bundle(tmp_path))
    assert att == [{"filename": "workflows.png", "content": base64.b64encode(b"\x89PNG fake").decode(),
                    "content_id": "workflows-2026-12-08", "content_type": "image/png"}]
    assert len(att[0]["content_id"]) < 128


def test_send_is_idempotent_per_day_and_recipient(monkeypatch, tmp_path):
    monkeypatch.setattr(td, "Journal", functools.partial(td.Journal, tmp_path / "state"))
    calls = []

    class Resp:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return b'{"id": "abc"}'

    def fake_urlopen(req, timeout=0):
        calls.append(req)
        return Resp()

    monkeypatch.setattr(tdl.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(tdl, "resend_key", lambda: "k")
    monkeypatch.setattr(tr, "email_html", lambda *a: "<p>x</p>")
    monkeypatch.setattr(tr, "text_summary", lambda s: "x")
    monkeypatch.setattr(tr, "report_links", lambda s: {})
    snap = {"date": "2026-12-08", "generation": "g1", "totals": {"hermes_input": 1}, "analysis": {"anomalies": []}}
    first = tdl.send(snap, _bundle(tmp_path))
    again = tdl.send(snap, _bundle(tmp_path))
    assert first["state"] == "sent" and again["repeat"].startswith("already sent")
    assert len(calls) == 1
    assert calls[0].get_header("Idempotency-key") == "token-cost-2026-12-08-jaradd@gmail.com"
    assert (tmp_path / "state/deliveries.json").stat().st_mode & 0o777 == 0o600
