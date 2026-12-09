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


def test_sized_triage_runs_are_triage_whatever_source_launched_them():
    sized = "Triage the ticket TOLT-45 at size XL (policy triage-policy.v1 f2357830948c, run 7065f7e05eec).\n\nThis ..."
    for source in ("oneshot", "tool", "bloodbank", "subagent"):
        assert tc.workflow(source, sized) == "triage"
    assert tc.ticket_ref(sized) == "TOLT-45" and tc.triage_size(sized) == "XL"
    assert tc.triage_size("Triage the ticket 33GOD-9 at size S (policy x)") == "S"
    assert tc.triage_size("Triage the ticket that just entered Todo on the x board: X-1") is None
    assert tc.triage_size("Triage the ticket X-1 at size huge") is None
    assert tc.workflow("cron", sized) == "scheduled"            # a cron job's prompt is still its schedule
    assert tc.triage_path("bloodbank") == "bloodbank" and tc.triage_path("oneshot") == "sized"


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


# --- round 2: categories, PM + directors, corrections, delivery recovery -----------------------------------


def test_new_workflows_and_signatures():
    assert tc.workflow("bloodbank", "The nightly test suite failed on main at 03:00") == "ci-failure"
    assert tc.workflow("bloodbank", "Coordination request from holocene-pm, not an order") == "coordination"
    assert tc.workflow("bloodbank", "[coordinator] intake") == "coordination"
    assert tc.workflow("bloodbank", "TOLT-12 owner-boundary recovery coordination request (not a dispatch)") == "coordination"
    assert tc.workflow("bloodbank", "OWNER CORRECTION — Foundry must use the old path") == "owner-directive"
    assert tc.workflow("bloodbank", "Operator Jarad explicitly asked Peter to look") == "owner-directive"
    assert tc.workflow("tool", "# Gruvato PM — continuous loop") == "tool-pass"
    assert tc.workflow("local", "") == "interactive" and tc.workflow("desktop", "") == "interactive"
    assert set(tc.WORKFLOW_LABEL) == set(tc.WORKFLOWS) and set(tc.UNCLASSIFIED) <= set(tc.WORKFLOWS)
    sig = tc.signature("Own game-scope POOL-12 and POOL-13 in the\nnext 48 hours please")
    assert sig == "Own game-scope REF and REF in" and "POOL" not in sig
    assert tc.signature("") == "(no user message)"


def _day_facts(rows):
    f = tc.DayFacts()
    for (profile, wf, source, child, ticket, trigger), (i, calls) in rows.items():
        k = f.facts[(profile, wf, source, child, ticket, trigger)]
        k[0] += i; k[2] += calls; k[3].add(f"{profile}-{wf}-{child}")
    return f


def test_pm_total_counts_directors_and_heavy_pass_still_sees_them():
    desks = {"heyma-pm": {"class": "pm", "project": "heyma", "role": "pm"},
             "steve-jobs": {"class": "director", "project": "steve-jobs", "role": "director"},
             "penny": {"class": "specialist", "project": "penny", "role": ""}}
    f = _day_facts({("heyma-pm", "dispatch", "bloodbank", False, "HEYMA-1", None): (50e6, 10),
                    ("heyma-pm", "dispatch", "bloodbank", True, "HEYMA-1", None): (30e6, 10),
                    ("steve-jobs", "oneshot-pass", "oneshot", False, None, None): (25e6, 5),
                    ("penny", "oneshot-pass", "oneshot", False, None, None): (21e6, 5)})
    f.sigs[("bloodbank-other", "bloodbank", "Own game-scope REF")] = [30e6, {"a", "b"}]
    v = td.build_views("2026-12-08", f, desks, {}, {}, None, [], None)
    assert v["pm"]["total"] == 105_000_000 and v["pm"]["by_class"] == {"pm": 80_000_000, "director": 25_000_000}
    assert {p["profile"] for p in v["pm"]["projects"]} == {"heyma-pm", "steve-jobs"}
    assert [s["profile"] for s in v["specialists"]] == ["penny"]
    director = next(p for p in v["pm"]["projects"] if p["profile"] == "steve-jobs")
    assert director["label"] == "steve-jobs" and director["workflows"]["oneshot-pass"] == 25_000_000
    snap = {"date": "2026-12-08", "totals": v["totals"], "pm": v["pm"], "specialists": v["specialists"], "triage": v["triage"],
            "preamble": v["preamble"], "scheduled": v["scheduled"], "unclassified": v["unclassified"], "allowance": None}
    acts = td.actions_for(snap, {"anomalies": []})
    heavy = {a["owner"] for a in acts if a["rule"] == "heavy-pass"}
    assert heavy == {"steve-jobs", "penny"}
    un = [a for a in acts if a["rule"] == "unclassified"][0]
    assert "Own game-scope" not in un["action"] and "Own game-scope" in un["action_private"]


def test_trend_line_says_what_it_compares():
    t = {"value": 333.5e6, "rolling7": 293.3e6, "wow": -0.77, "same_day_last_week": 833e6, "dow": -0.6}
    line = tr.trend_line("Hermes total", t)
    assert "same day last week 833.0M (-60%)" in line and "last 7 days -77% vs the 7 days before" in line
    assert "week over week" not in line


def _snap(day, total, wf, delivery=None, rev=1, provisional=True):
    return {"schema": td.SCHEMA, "date": day, "totals": {"hermes_input": total}, "pm": {"total": 0},
            "workflows": [{"key": k, "input": v} for k, v in wf.items()],
            "basis": {"revision": rev, "provisional": provisional}, "delivery": delivery}


def test_correction_notes_only_material_moves_against_what_was_seen():
    seen = {"revision": 3, "hermes_input": 100, "workflows": {"dispatch": 69, "bloodbank-other": 24, "triage": 7}, "pm": 0}
    s = _snap("2026-12-08", 100, {"dispatch": 91, "bloodbank-other": 2, "triage": 7}, {"sent": True, "sent_view": seen}, rev=14)
    c = td.correction_of(s)
    assert c and c["from_revision"] == 3 and c["to_revision"] == 14
    assert any(x.startswith("Dispatch / implementation 69% → 91%") for x in c["changes"])
    s["delivery"]["seen_view"] = c["view"]                 # noted once; the same numbers are not noted again
    assert td.correction_of(s) is None
    assert td.correction_of(_snap("2026-12-08", 100, {"dispatch": 91}, None)) is None   # never emailed


def test_rebuild_span_covers_provisional_and_missing_days(tmp_path):
    def put(day, provisional):
        (tmp_path / f"{day}.json").write_text(__import__("json").dumps(_snap(day, 1, {}, provisional=provisional)))
    for d in range(1, 8):
        put(f"2026-12-0{d}", provisional=d >= 3)
    span = td.rebuild_span(date(2026, 12, 8), tmp_path)
    assert span[0] == date(2026, 12, 3) and span[-1] == date(2026, 12, 8) and len(span) == 6
    (tmp_path / "2026-12-02.json").unlink()                 # a missed day inside the window is filled in
    assert td.rebuild_span(date(2026, 12, 8), tmp_path)[0] == date(2026, 12, 2)


def test_save_bump_false_keeps_revision_and_mode(tmp_path):
    s = _snap("2026-12-08", 1, {})
    s.update({"scheduled": {"candybar_tokens": 0}, "coverage": {"hermes": {"complete": True}}})
    td.save(s, tmp_path)
    td.save(s, tmp_path)
    assert td.load("2026-12-08", tmp_path)["basis"]["revision"] == 2
    td.save(s, tmp_path, bump=False)
    assert td.load("2026-12-08", tmp_path)["basis"]["revision"] == 2
    assert (tmp_path / "2026-12-08.json").stat().st_mode & 0o777 == td.SNAPSHOT_MODE


class _Resp:
    def __init__(self, body=b'{"id": "abc"}'): self.body = body
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def read(self): return self.body


def _send_env(monkeypatch, tmp_path):
    monkeypatch.setattr(td, "Journal", functools.partial(td.Journal, tmp_path / "state"))
    monkeypatch.setattr(tdl, "resend_key", lambda: "k")
    monkeypatch.setattr(tr, "email_html", lambda *a: "<p>x</p>")
    monkeypatch.setattr(tr, "text_summary", lambda s: "x")
    monkeypatch.setattr(tr, "report_links", lambda s: {})
    return {"date": "2026-12-08", "generation": "g1", "totals": {"hermes_input": 1}, "analysis": {"anomalies": []}}


def test_uncertain_send_looks_in_gmail_before_sending_again(monkeypatch, tmp_path):
    snap = _send_env(monkeypatch, tmp_path)
    calls = []

    def boom(req, timeout=0):
        calls.append(req)
        raise OSError("timed out")

    monkeypatch.setattr(tdl.urllib.request, "urlopen", boom)
    assert tdl.send(snap, _bundle(tmp_path))["state"] == "uncertain"
    # Gmail cannot be asked: never re-sent blind
    monkeypatch.setattr(tdl, "gmail_has", lambda d, t: None)
    assert tdl.send(snap, _bundle(tmp_path))["sent"] is False and len(calls) == 1
    # Gmail has it: recorded as sent, nothing posted
    monkeypatch.setattr(tdl, "gmail_has", lambda d, t: True)
    rec = tdl.send(snap, _bundle(tmp_path))
    assert rec["state"] == "sent" and rec["recovered"] and len(calls) == 1


def test_uncertain_not_in_gmail_resends_with_same_key_failed_gets_new_attempt(monkeypatch, tmp_path):
    snap = _send_env(monkeypatch, tmp_path)
    keys = []

    def flaky(req, timeout=0):
        keys.append(req.get_header("Idempotency-key"))
        if len(keys) == 1:
            raise OSError("reset")
        if len(keys) == 2:
            raise tdl.urllib.error.HTTPError(req.full_url, 429, "slow down", {}, __import__("io").BytesIO(b"{}"))
        return _Resp()

    monkeypatch.setattr(tdl.urllib.request, "urlopen", flaky)
    monkeypatch.setattr(tdl, "gmail_has", lambda d, t: False)
    assert tdl.send(snap, _bundle(tmp_path))["state"] == "uncertain"
    assert tdl.send(snap, _bundle(tmp_path))["state"] == "failed"
    rec = tdl.send(snap, _bundle(tmp_path), view={"revision": 1})
    assert rec["state"] == "sent" and rec["sent_view"] == {"revision": 1}
    base = "token-cost-2026-12-08-jaradd@gmail.com"
    assert keys == [base, base, base + "-a2"]


def test_page_never_carries_signature_text(tmp_path):
    snap = {"unclassified": {"input": 30e6, "share": 0.2, "signatures": [
        {"workflow": "bloodbank-other", "source": "bloodbank", "signature": "Secret owner words here", "id": "abcd1234",
         "input": 30e6, "sessions": 2}]}}
    mail = [c for c in tr.charts_for(_full_snap(snap), []) if c.key == "unclassified"][0]
    assert "Secret owner words" in mail.svg
    assert "Secret owner words" not in mail.for_page().svg and "abcd1234" in mail.for_page().svg


def _full_snap(extra):
    s = {"date": "2026-12-08", "totals": {"hermes_input": 100e6}, "workflows": [],
         "scheduled": {"jobs": [], "candybar_tokens": 0, "unmetered": [], "hermes_cron": []},
         "pm": {"desks_active": 0, "total": 0, "share": 0, "by_source": {}, "top": [], "projects": [], "child_share": 0},
         "triage": {"n": 0, "mean": None, "median": None, "p90": None, "retried": 0, "tickets": []},
         "dispatch": {"n": 0, "mean": None, "median": None, "tickets": []}, "specialists": [],
         "crank": {"sessions": 0, "input": 0, "per_fire": None, "by_profile": []}, "interactive": [], "aux": [],
         "gateway": {}, "allowance": {}}
    s.update(extra)
    return s


def test_run_rebuilds_retries_failed_day_notes_corrections_and_logs(monkeypatch, tmp_path):
    import argparse
    import json as _json
    out = tmp_path / "out"
    out.mkdir()
    monkeypatch.setattr(td, "OUT_DIR", out)
    monkeypatch.setattr(td, "STATE_DIR", tmp_path / "state")
    seen = {"revision": 1, "hermes_input": 100, "workflows": {"dispatch": 30, "bloodbank-other": 70}, "pm": 0}

    def mk(day, wf, delivery=None):
        s = _snap(day, 100, wf, delivery)
        s.update({"scheduled": {"candybar_tokens": 0, "lint": []}, "coverage": {"hermes": {"complete": True}},
                  "analysis": {"anomalies": []}, "actions": [], "watch": []})
        return s
    td.save(mk("2026-12-07", {"dispatch": 30, "bloodbank-other": 70}, {"sent": True, "state": "sent", "sent_view": seen}), out)
    td.save(mk("2026-12-06", {"dispatch": 1}), out)
    monkeypatch.setattr(td, "rebuild_span", lambda day, out_dir=out: [date(2026, 12, 6), date(2026, 12, 7), date(2026, 12, 8)])
    monkeypatch.setattr(td, "build", lambda days, *a, **k: [mk("2026-12-06", {"dispatch": 1}),
                                                          mk("2026-12-07", {"dispatch": 90, "bloodbank-other": 10}),
                                                          mk("2026-12-08", {"dispatch": 100})])
    sent = []
    states = {"2026-12-06": {"state": "failed"}, "2026-12-07": {"state": "sent"}}

    class FakeTD:
        @staticmethod
        def preflight(): return {"ok": True, "detail": "op ok, resend delo.sh verified, gog ok"}
        @staticmethod
        def delivery_state(day, to): return states.get(day)
        @staticmethod
        def dev_journal_link(day, wait_s=0): return {"url": None}
        @staticmethod
        def publish(site, day): return {"ok": True, "entry_url": f"https://s3.delo.sh/x/{day}/index.html"}
        @staticmethod
        def send(snap, bundle, to, force=False, view=None):
            sent.append((snap["date"], [c["date"] for c in snap.get("corrections") or []]))
            return {"state": "sent", "sent": True, "id": f"id-{snap['date']}", "sent_view": view}
        @staticmethod
        def readback(snap, to): return {"ok": True}

    import candybar.token_delivery as real_td
    import candybar.token_render as real_tr
    monkeypatch.setattr(real_tr, "render_all", lambda s, h, w: tr.Bundle([], {}, {}, w))
    for name in ("preflight", "delivery_state", "dev_journal_link", "publish", "send", "readback"):
        monkeypatch.setattr(real_td, name, getattr(FakeTD, name))
    args = argparse.Namespace(date="2026-12-08", only_day=False, base="", hermes_home=tmp_path, no_sizes=True, send=True,
                              to="jaradd@gmail.com", no_publish=False, force_send=False, allow_no_artifact=False,
                              wait_journal=0)
    assert td.cmd_run(args) == 0
    # the failed earlier day is retried first, then today's email carries the correction for the emailed day
    assert sent == [("2026-12-06", []), ("2026-12-08", ["2026-12-07"])]
    assert td.load("2026-12-07", out)["delivery"]["seen_view"]["workflows"]["dispatch"] == 90
    log = [_json.loads(x) for x in (tmp_path / "state/runs.jsonl").read_text().splitlines()]
    assert log[-1]["ok"] and "send path ok" in log[-1]["line"] and "retry 2026-12-06" in log[-1]["line"]


def test_coordination_words_and_director_relays():
    assert tc.workflow("bloodbank", "Interface agreement request from candystore-pm for X") == "coordination"
    assert tc.workflow("bloodbank", "TOLT-4 source-only coordination update") == "coordination"
    assert tc.workflow("bloodbank", "Marge Simpson (Director of HR), supporting the desk") == "coordination"
    assert tc.workflow("bloodbank", "Own game-scope POOL-1 and POOL-2 in the build") == "bloodbank-other"
    # the looser rule never overrides a named workflow
    assert tc.workflow("bloodbank", "Triage the ticket that just entered Todo on the X board: X-1 — intake") == "triage"


def test_nice_max_keeps_the_longest_bar_long():
    assert tr.nice_max(20.3e6) == 24e6 and tr.nice_max(100) == 100 and tr.nice_max(7) == 8


# --- round 3: the sized triage runner (CAND-63), receipts, allowance pools ---------------------------------


def test_sized_triage_sessions_land_in_triage_with_ticket_and_size(tmp_path):
    d = tc.Window("2026-12-09", utc(2026, 12, 9, 11), utc(2026, 12, 10, 11))
    t = utc(2026, 12, 9, 16)
    sized = "Triage the ticket TOLT-45 at size XL (policy triage-policy.v1 f2357830948c, run 7065f7e05eec)."
    make_db(tmp_path / "profiles/tolt-pm/state.db", [
        ("s1", None, "oneshot", t, t + 50, None, 9000, 0, 0, 2000, 1, None),
        ("s2", None, "tool", t + 100, t + 150, None, 2400, 0, 0, 40, 1, "Triage TOLT-46 at size XS"),
        ("b", None, "bloodbank", t + 200, t + 900, None, 3_000_000, 0, 0, 9000, 20, "triage"),
    ], [
        ("s1", "user", sized, t), ("s1", "assistant", "{}", t + 40),
        ("s2", "user", "Triage the ticket TOLT-46 at size XS (policy triage-policy.v1 ff82595e79d6).", t + 100),
        ("s2", "assistant", "{}", t + 140),
        ("b", "user", "Triage the ticket that just entered Todo on the TOLT board: TOLT-9 (x)", t + 200),
        ("b", "assistant", "", t + 800),
    ])
    rows = tc.hermes_days(tmp_path, [d])["2026-12-09"].rows()
    tri = {r["ticket"]: r for r in rows if r["workflow"] == "triage"}
    assert set(tri) == {"TOLT-45", "TOLT-46", "TOLT-9"}
    assert tri["TOLT-45"]["size"] == "XL" and tri["TOLT-46"]["size"] == "XS" and tri["TOLT-9"]["size"] is None
    assert not [r for r in rows if r["workflow"] in {"oneshot-pass", "tool-pass"}]

    receipts = {"available": True, "receipts": [
        {"ticket": "TOLT-45", "profile": "tolt-pm", "size": "XL", "mode": "epic", "outcome": "triaged", "error_code": None,
         "runs": 1, "input": 9000, "output": 2000, "total": 11000, "calls": 1, "budget": 800000, "over_budget": False,
         "sessions": ["s1"]},
        {"ticket": "TOLT-46", "profile": "tolt-pm", "size": "XS", "mode": None, "outcome": "failed", "error_code": "token_budget",
         "runs": 1, "input": 2400, "output": 40, "total": 2440, "calls": 1, "budget": 2000, "over_budget": True,
         "sessions": ["s2"]}]}
    v = td.build_views("2026-12-09", tc.hermes_days(tmp_path, [d])["2026-12-09"], {}, {}, {}, None, [], {}, receipts)
    t3 = v["triage"]
    assert t3["n"] == 3 and set(t3["by_path"]) == {"bloodbank", "sized"}
    assert t3["by_path"]["sized"]["n"] == 2 and t3["by_path"]["bloodbank"]["n"] == 1
    sizes = {t["ticket"]: (t["size"], t["size_source"]) for t in t3["tickets"]}
    assert sizes == {"TOLT-45": ("XL", "run"), "TOLT-46": ("XS", "run"), "TOLT-9": ("unsized", "none")}
    assert list(t3["by_size"]) == ["XS", "XL", "unsized"]          # t-shirt order, then the rest
    assert t3["root"]["n"] == 3 and t3["with_output"]["total"] == t3["total"] + 2000 + 40 + 9000
    assert t3["receipts"]["over_budget"] == 1 and t3["receipts"]["by_size"]["XS"]["budget"] == 2000
    assert t3["receipts"]["state_db_sized_input"] == 11400
    assert "inclusive" in t3["definition"]
    snap = {"date": "2026-12-09", "totals": v["totals"], "pm": v["pm"], "specialists": v["specialists"], "triage": t3,
            "preamble": v["preamble"], "scheduled": v["scheduled"], "unclassified": v["unclassified"], "allowance": None}
    rules = {a["rule"] for a in td.actions_for(snap, {"anomalies": []})}
    assert {"legacy-triage", "triage-over-budget"} <= rules and "triage-cost" not in rules
    assert "sized runner" in tr.triage_stats(t3) and "Sized runner receipts" in tr.triage_note(t3)


def test_triage_receipts_reader_skips_dry_runs_and_torn_lines(tmp_path):
    import json as _json
    p = tmp_path / "receipts.jsonl"
    good = {"ts": "2026-12-09T16:21:41.497Z", "key": "TOLT-40", "profile": "tolt-pm", "dry_run": False, "size": "XL",
            "outcome": "triaged", "tokens_total": 12171, "calls_total": 1,
            "runs": [{"size": "XL", "token_budget": 800000, "session_id": "local-1", "over_budget": False,
                      "tokens": {"input_side": 9427, "output": 2744, "total": 12171, "calls": 1}}]}
    p.write_text("\n".join([_json.dumps(good), _json.dumps(dict(good, dry_run=True)), "{torn",
                            _json.dumps(dict(good, ts="2026-12-08T10:00:00Z")),
                            _json.dumps({"ts": "2026-12-09T17:00:00Z", "key": "X-1", "outcome": "failed",
                                         "error_code": "token_budget"})]) + "\n")
    d = tc.Window("2026-12-09", utc(2026, 12, 9, 11), utc(2026, 12, 10, 11))
    got = tc.triage_receipts([d], p)["2026-12-09"]["receipts"]
    assert [r["ticket"] for r in got] == ["TOLT-40", "X-1"]
    assert got[0]["input"] == 9427 and got[0]["total"] == 12171 and got[0]["sessions"] == ["local-1"]
    assert got[1]["over_budget"] is True and got[1]["runs"] == 0
    assert tc.triage_receipts([d], tmp_path / "none.jsonl")["2026-12-09"]["available"] is False


def test_allowance_walk_finds_quiet_pools_behind_a_busy_one(monkeypatch):
    """A busy pool fills whole pages; the quiet pools' last reports sit far behind it (the 12-08 report lost them)."""
    at = datetime(2026, 12, 9, 11, tzinfo=timezone.utc)
    events = []
    for i in range(2500):          # per-request headers from one Claude pool, newest first
        t = datetime.fromtimestamp(at.timestamp() - 30 * i - 1, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        events.append({"time": t, "data": {"account_id": "claude-intelliforia", "window": "weekly", "provider": "anthropic",
                                           "utilization_percent": 20, "observed_at": t, "source": "response_header"}})
    old = "2026-12-05T02:30:00Z"
    for acct, prov in (("kimi-personal", "moonshot"), ("openai-personal", "openai")):
        events.append({"time": old, "data": {"account_id": acct, "window": "weekly", "provider": prov,
                                             "utilization_percent": 5, "observed_at": old, "source": "response_body"}})
    events.sort(key=lambda e: e["time"], reverse=True)

    def fake_get(base, route, timeout=15):
        import urllib.parse as up
        q = dict(up.parse_qsl(route.split("?", 1)[1]))
        lo, hi = q["from"].replace(".000000", ""), q["to"].replace(".000000", "")
        page = [e for e in events if lo[:19] <= e["time"][:19] <= hi[:19]][: int(q["limit"])]
        return {"events": page}

    monkeypatch.setattr(tc, "_get", fake_get)
    got = tc.allowance_days({"d": at}, page=1000)["d"]
    fams = {p["family"]: p for p in got["pools"]}
    assert set(fams) == {"Claude", "Kimi", "Codex"} and got["missing"] == []
    assert fams["Kimi"]["stale"] and not fams["Claude"]["stale"] and got["pages"] >= 3
    assert fams["Codex"]["label"].startswith("Codex")


def test_share_shift_down_is_said_as_a_drop():
    hist = [{"date": f"2026-11-{d:02d}", "coverage": {"hermes": {"complete": True}}, "totals": {"hermes_input": 100e6},
             "pm": {"total": 0, "projects": []}, "specialists": [], "scheduled": {"candybar_tokens": 0, "lint": []},
             "triage": {"median": None, "tickets": []}, "preamble": {"median": None},
             "workflows": [{"key": "triage", "input": 50e6}, {"key": "dispatch", "input": 50e6}]} for d in range(1, 15)]
    snap = dict(hist[0], date="2026-12-09", workflows=[{"key": "triage", "input": 1e6, "label": "Triage"},
                                                       {"key": "dispatch", "input": 99e6, "label": "Dispatch"}])
    a = [x for x in td.analyse(snap, hist)["anomalies"] if x["rule"] == "share-shift"]
    down = next(x for x in a if x["subject"] == "wf:triage")
    assert down["direction"] == "down" and "fell to 1%" in down["detail"]
    act = [x for x in td.actions_for(dict(snap, pm={"projects": [], "total": 0}, specialists=[], preamble={"median": None},
                                          unclassified={}, triage={"n": 0, "mean": None, "total": 0}, allowance=None,
                                          scheduled={"candybar_tokens": 0, "lint": [], "unmetered": [], "jobs": []}),
                                     {"anomalies": [down]}) if x["rule"] == "share-shift"]
    assert "intended change" in act[0]["action"]


def test_journal_window_comes_from_the_shared_helper_and_live_config(tmp_path, monkeypatch):
    import json as _json
    from datetime import date as _date

    from candybar import token_delivery as tdl

    cfg = tmp_path / "report.json"
    cfg.write_text(_json.dumps({"timezone": "America/New_York", "day_start_hour": 6,
                                "day_start_from": "2026-12-09"}))
    assert "before SKRILL-70" in tdl.journal_window(_date(2026, 12, 8), cfg)
    bridge = tdl.journal_window(_date(2026, 12, 9), cfg)
    assert "cutover day" in bridge and "same day as this report" not in bridge
    assert "same day as this report" in tdl.journal_window(_date(2026, 12, 10), cfg)
    assert tdl.journal_window(_date(2026, 12, 10), tmp_path / "missing.json").startswith("unknown")
