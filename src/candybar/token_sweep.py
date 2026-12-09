"""Weekly deterministic token-waste sweep: where did the fleet's tokens go, and which trigger wasted them?

No LLM runs here. It reads two ledgers, both read-only:

  * the Candybar registry and each row's run history (`tokenSpend` per run, plus the pass lint in
    `agent_pass_lint`: ungated passes, fat toolsets, unmetered agent rows, memory receipts);
  * every Hermes profile's `state.db` (sessions by source: cron, oneshot, bloodbank, subagent ...).

Candybar sees only the passes it fires (about 1% of the fleet's tokens on 2026-12-08). The rest is
event-driven work that no clock owns: bloodbank-triggered PM sessions and the `delegate_task`
subagents they spawn. So the sweep ranks BOTH, per trigger, and classifies each:

  gated-OK            an agent pass behind a gate that rarely wakes it, or a cheap one
  ungated-wasteful    starts an agent on every fire, a gate that wakes more than half its fires,
                      a pass that repeats its own output, or mostly idle sessions
  useful-but-heavy    real work that is simply large (ticket workers, triage, launch passes)

"Tokens per outcome" is a proxy: tokens divided by the sessions that did something (made at least
one tool call). A session that only said "[SILENT]" or "nothing changed" is idle, and its tokens are
waste by definition.

Writes `latest.md`, `latest.json` and a dated copy under `--out-dir`
(default ~/code/DeLoDocs/Reports/token-sweep), then reports to Candybar through
CANDYBAR_RESULT_FILE (token_spend 0: the sweep itself is free).

    python -m candybar.token_sweep [--days 7] [--out-dir DIR] [--no-write] [--json]
"""
from __future__ import annotations

import argparse
import difflib
import itertools
import json
import os
import re
import sqlite3
import sys
import tempfile
import time
from collections import defaultdict
from datetime import UTC, datetime, timedelta, timezone  # noqa: F401 (compatibility re-export)
from pathlib import Path

from candybar import agent_pass_lint as lint

# One collector library: the weekly sweep and the daily token-cost report share these helpers.
from candybar.token_collect import (
    FIRST_USER_CHARS,
    SIZED_TRIAGE_HEAD,
    SIZES,
    TITLE_STAMP,
    Window,
    bloodbank_kind,
    gateway_ledger,
    profile_dbs,
    tokens_expr,
    triage_receipts,
)
from candybar.triage_weekly import weekly_triage

DEFAULT_OUT = Path.home() / "code/DeLoDocs/Reports/token-sweep"
DEFAULT_BASE = "http://127.0.0.1:8700"
DEFAULT_HOME = Path.home() / ".hermes"

HEAVY_ROW_PER_DAY = 300_000       # a candybar row at or above this is "heavy"
HEAVY_TRIGGER_PER_WEEK = 50_000_000
HOT_GATE_SHARE = 0.5              # a gate that wakes the agent on more than half its fires is not a gate
MIN_GATE_PER_DAY = 100_000        # ... but only matters at this spend
IDLE_SHARE = 0.25                 # a trigger whose tokens are this idle is wasteful
IDLE_MIN_WEEK = 1_000_000
REPEAT_RATIO = 0.7                # consecutive outputs this alike (digits ignored) are "no output change"
REPEAT_SHARE = 0.5
REPEAT_MIN_WEEK = 700_000
TRIAGE_AVG = 1_000_000
SURGE_FACTOR = 2.0
SURGE_MIN = 50_000_000
IDLE_PHRASES = re.compile(r"^\W*(\[silent\]|silent|nothing (new|to do|changed)|no (change|changes|new)|quiet|ok\W*$)", re.IGNORECASE)
DIGITS = re.compile(r"\d+")


# --- state.db -----------------------------------------------------------------------------------


def trigger_key(profile: str, source: str, title: str | None, first_user: str) -> str:
    if source == "cron":
        return f"cron:{profile}:{TITLE_STAMP.sub('', title or '') or '?'}"
    # the sized triage runner (krebs, since 2026-12-09): a oneshot/tool session that is triage (CAND-63)
    if SIZED_TRIAGE_HEAD.match((first_user or "")[:120]):
        return f"{source}:{profile}:triage"
    if source == "bloodbank":
        return f"bloodbank:{profile}:{bloodbank_kind(first_user)}"
    return f"{source}:{profile}"


def read_sessions(db: Path, since: float, until: float) -> list[dict]:
    """Sessions that spent tokens in [since, until). Read-only; an unreadable db yields nothing."""
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)
    except sqlite3.Error:
        return []
    try:
        rows = con.execute(
            f"""select s.id, s.source, {tokens_expr()}, coalesce(s.api_call_count,0), coalesce(s.tool_call_count,0),
                       s.started_at, s.title,
                       (select substr(content,1,{FIRST_USER_CHARS}) from messages m where m.session_id=s.id and m.role='user'
                          order by m.id limit 1),
                       (select substr(content,1,400) from messages m where m.session_id=s.id and m.role='assistant'
                          and content is not null and content != '' order by m.id desc limit 1)
                from sessions s where s.started_at >= ? and s.started_at < ? and {tokens_expr()} > 0""",
            (since, until)).fetchall()
    except sqlite3.Error:
        return []
    finally:
        con.close()
    keys = ("id", "source", "tokens", "calls", "tools", "started", "title", "first_user", "last_assistant")
    return [dict(zip(keys, r)) for r in rows]


def is_idle(session: dict) -> bool:
    if session["source"] not in {"cron", "oneshot", "bloodbank"}:
        return False
    last = session.get("last_assistant") or ""
    if IDLE_PHRASES.match(last):
        return True
    # A one-call, tool-less answer is idle only for a clocked pass (cron). For a oneshot or bloodbank
    # session the answer itself is the work (a crank officer's "continue" is typed by the driver).
    return session["source"] == "cron" and session["tools"] == 0 and session["calls"] <= 1


def repeated_share(sessions: list[dict]) -> tuple[int, int]:
    """(consecutive pairs whose final output barely changed, pairs). Digits are ignored."""
    ordered = sorted((s for s in sessions if s.get("last_assistant")), key=lambda s: s["started"])
    norm = [DIGITS.sub("#", s["last_assistant"].lower())[:400] for s in ordered]
    same = sum(difflib.SequenceMatcher(None, a, b).ratio() >= REPEAT_RATIO for a, b in itertools.pairwise(norm))
    return same, max(len(norm) - 1, 0)


def summarize_triggers(by_profile: dict[str, list[dict]], days: int) -> list[dict]:
    groups: dict[str, list[dict]] = defaultdict(list)
    for profile, sessions in by_profile.items():
        for s in sessions:
            groups[trigger_key(profile, s["source"], s["title"], s["first_user"])].append(s)
    out = []
    for key, sessions in groups.items():
        tokens = sum(s["tokens"] for s in sessions)
        active = [s for s in sessions if s["tools"] > 0]
        idle = [s for s in sessions if is_idle(s)]
        same, pairs = repeated_share(sessions) if key.startswith(("cron:", "oneshot:")) else (0, 0)
        row = {"trigger": key, "source": key.split(":", 1)[0], "profile": key.split(":")[1],
               "sessions": len(sessions), "active_sessions": len(active), "calls": sum(s["calls"] for s in sessions),
               "tokens": tokens, "tokens_per_day": tokens // days,
               "tokens_per_active_session": tokens // len(active) if active else None,
               "idle_sessions": len(idle), "idle_tokens": sum(s["tokens"] for s in idle),
               "repeat_pairs": same, "pairs": pairs}
        out.append(row)
    return sorted(out, key=lambda r: -r["tokens"])


def waste_reasons(row: dict) -> dict[str, str]:
    """{rule: why} for the waste classes a trigger falls into."""
    week, reasons = row["tokens"], {}
    if row["idle_tokens"] >= IDLE_MIN_WEEK and row["idle_tokens"] / week >= IDLE_SHARE:
        reasons["idle-passes"] = f"{row['idle_tokens'] // 1_000_000}M of its tokens ({row['idle_sessions']} sessions) were idle passes"
    if row["pairs"] >= 3 and week >= REPEAT_MIN_WEEK and row["repeat_pairs"] / row["pairs"] >= REPEAT_SHARE:
        reasons["repeated-output"] = f"{row['repeat_pairs']} of {row['pairs']} consecutive outputs were near-identical"
    return reasons


def classify_trigger(row: dict) -> tuple[str, str]:
    reasons = waste_reasons(row)
    if reasons:
        return "ungated-wasteful", "; ".join(reasons.values())
    if row["tokens"] >= HEAVY_TRIGGER_PER_WEEK:
        return "useful-but-heavy", f"{row['source']} work, {row['tokens'] // 1_000_000}M tokens/week"
    return "gated-OK", ""


# --- candybar -----------------------------------------------------------------------------------


def row_usage(base: str, row: dict, since: datetime, until: datetime | None = None) -> dict | None:
    from candybar import scheduling_policy as policy
    try:
        runs = policy.request(base, f"/candybars/{row['id']}/invocations?limit=500").get("invocations", [])
    except OSError:
        return None
    runs = [r for r in runs if datetime.fromisoformat(r["startedAt"]) >= since
            and (until is None or datetime.fromisoformat(r["startedAt"]) < until)]
    tokens = [r.get("tokenSpend") or 0 for r in runs]
    return {"runs": len(runs), "token_runs": sum(t > 0 for t in tokens), "tokens": sum(tokens),
            "max_run_tokens": max(tokens, default=0),
            "max_runtime_s": max((r.get("runtimeMs") or 0 for r in runs), default=0) / 1000}


def candybar_rows(base: str, home: Path, days: int, rows: list[dict] | None = None,
                  until: datetime | None = None) -> tuple[list[dict], list[dict], dict]:
    rows = lint.collect_rows(base) if rows is None else rows
    since = (until or datetime.now(UTC)) - timedelta(days=days)
    usage, table = {}, []
    report_lint = None
    for row in rows:
        runner = row.get("runner") or {}
        use = (row_usage(base, row, since, until) if until is not None else row_usage(base, row, since)) if row.get("id") else None
        if use is None:
            continue
        agentic = (runner.get("kind") == "hermes" and not _hermes_no_agent(home, runner)) \
            or (runner.get("kind") == "exec" and lint.agent_invocation(runner.get("argv") or []))
        if use["tokens"] == 0 and not agentic:
            continue
        usage[row["name"]] = use
        per_day = use["tokens"] / days
        wake = use["token_runs"] / use["runs"] if use["runs"] else 0.0
        table.append({"name": row["name"], "enabled": bool(row.get("enabled")), "kind": runner.get("kind"),
                      "schedule": row.get("schedule"), "runs": use["runs"], "token_runs": use["token_runs"],
                      "wake_share": round(wake, 2), "tokens": use["tokens"], "tokens_per_day": int(per_day),
                      "tokens_per_wake": use["tokens"] // use["token_runs"] if use["token_runs"] else None,
                      "agentic": agentic, "max_runtime_s": use["max_runtime_s"]})
    report_lint = lint.lint(rows, home, lint.workforce_query_files(Path.home() / ".agents/workforce"), usage)
    ungated = {f["candybar"]: f for f in report_lint["findings"] if f["rule"] == "ungated-llm-pass"}
    for r in table:
        r["ungated"] = r["name"] in ungated
        r["class"], r["why"] = classify_row(r, ungated.get(r["name"]))
        if r["enabled"] and r["agentic"] and r["kind"] == "exec" and not r["token_runs"] and r["max_runtime_s"] >= lint.UNMETERED_MIN_RUNTIME_S:
            r["why"] = ("unmetered: its spend shows only in the profile's own sessions. " + r["why"]).strip()
    return sorted(table, key=lambda r: -r["tokens"]), report_lint["findings"], usage


def _hermes_no_agent(home: Path, runner: dict) -> bool:
    job = lint.hermes_job(home, runner.get("profile", ""), runner.get("job_id", ""))
    return bool(job and job.get("no_agent"))


def classify_row(row: dict, ungated: dict | None) -> tuple[str, str]:
    per_day = row["tokens_per_day"]
    if not row["enabled"]:
        return "gated-OK", "paused"
    if ungated:
        if ungated["severity"] == "warn" or per_day >= HEAVY_ROW_PER_DAY:
            return "ungated-wasteful", f"starts an agent on every fire ({ungated.get('fires_per_week')} fires/week)"
        return "useful-but-heavy" if per_day >= HEAVY_ROW_PER_DAY else "gated-OK", \
            f"ungated but only {ungated.get('fires_per_week')} fires/week"
    if row["agentic"] and row["wake_share"] > HOT_GATE_SHARE and per_day >= MIN_GATE_PER_DAY:
        return "ungated-wasteful", f"its gate woke the agent on {int(row['wake_share'] * 100)}% of fires"
    if per_day >= HEAVY_ROW_PER_DAY:
        return "useful-but-heavy", f"gated, {per_day // 1000}k tokens/day"
    return "gated-OK", ""


# --- findings -----------------------------------------------------------------------------------


def findings_for(triggers: list[dict], rows: list[dict], lint_findings: list[dict], surges: list[dict]) -> list[dict]:
    out = []
    for f in lint_findings:
        out.append({"rule": f["rule"], "subject": f["candybar"], "severity": f["severity"], "detail": f["detail"]})
    for r in rows:
        if r["class"] == "ungated-wasteful" and not r.get("ungated"):
            out.append({"rule": "hot-gate", "subject": r["name"], "severity": "warn",
                        "detail": f"{r['why']}; {r['tokens_per_day'] // 1000}k tokens/day"})
    for t in triggers:
        for rule, why in waste_reasons(t).items():
            out.append({"rule": rule, "subject": t["trigger"], "severity": "warn",
                        "detail": f"{why}; {t['tokens'] // 1_000_000}M tokens/week"})
        if t["trigger"].endswith(":triage") and t["sessions"] >= 3 and t["tokens"] / t["sessions"] >= TRIAGE_AVG:
            out.append({"rule": "heavy-triage", "subject": t["trigger"], "severity": "info",
                        "detail": f"{t['sessions']} triage sessions averaged {t['tokens'] // t['sessions'] // 1000}k tokens "
                                  f"({t['calls'] // t['sessions']} calls each)"})
    for s in surges:
        out.append({"rule": "weekly-surge", "subject": s["profile"], "severity": "warn",
                    "detail": f"{s['tokens'] // 1_000_000}M tokens vs {s['prior'] // 1_000_000}M the week before ({s['factor']}x)"})
    return out


def profile_totals(dbs: dict[str, Path], since: float, until: float) -> dict[str, int]:
    totals = {}
    for profile, db in dbs.items():
        try:
            con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)
            (n,) = con.execute(f"select coalesce(sum({tokens_expr()}),0) from sessions s "
                               "where s.started_at >= ? and s.started_at < ?", (since, until)).fetchone()
            con.close()
        except sqlite3.Error:
            continue
        totals[profile] = n
    return totals


# --- gateway ledger -----------------------------------------------------------------------------


SHARED_KEY = re.compile(r"^aai:hermes:\d+$")
SHARED_KEY_SHARE = 0.05


# --- the sweep ----------------------------------------------------------------------------------


def sweep(base: str = DEFAULT_BASE, home: Path = DEFAULT_HOME, days: int = 7, now: float | None = None,
          rows: list[dict] | None = None, gateway: dict | None = None) -> dict:
    if days <= 0:
        raise ValueError("--days must be positive")
    now = time.time() if now is None else now
    since, prior = now - days * 86400, now - 2 * days * 86400
    dbs = profile_dbs(home)
    by_profile = {p: read_sessions(db, since, now) for p, db in dbs.items()}
    triggers = summarize_triggers(by_profile, days)
    for t in triggers:
        t["class"], t["why"] = classify_trigger(t)
    now_tot, prior_tot = profile_totals(dbs, since, now), profile_totals(dbs, prior, since)
    surges = [{"profile": p, "tokens": n, "prior": prior_tot.get(p, 0), "factor": round(n / max(prior_tot.get(p, 0), 1), 1)}
              for p, n in now_tot.items()
              if n >= SURGE_MIN and n >= SURGE_FACTOR * max(prior_tot.get(p, 0), 1)]
    cb_rows, lint_findings, _ = candybar_rows(base, home, days, rows, datetime.fromtimestamp(now, UTC))
    short = sorted(x["tokens"] // x["calls"] for sessions in by_profile.values() for x in sessions if 1 <= x["calls"] <= 2)
    by_source: dict[str, int] = defaultdict(int)
    for t in triggers:
        by_source[t["source"]] += t["tokens"]
    total = sum(by_source.values())
    candybar_tokens = sum(r["tokens"] for r in cb_rows)
    findings = findings_for(triggers, cb_rows, lint_findings, surges)
    # Gateway trends are a separate rolling snapshot, not a pinned-window ledger.
    gateway = gateway if gateway is not None else gateway_ledger(days)
    for c in gateway.get("consumers", []):
        if SHARED_KEY.match(c["name"]) and c["share"] >= SHARED_KEY_SHARE:
            findings.append({"rule": "shared-gateway-key", "subject": c["name"], "severity": "info",
                             "detail": f"one key carries {int(c['share'] * 100)}% of gateway requests ({c['requests']}): "
                                       "profiles sharing it cannot be told apart (FLUME-133)"})
    triage = weekly_triage(home, since, now)
    try:
        receipt_quality = triage['coverage']['receipts']
        if not receipt_quality.get('available'):
            raise ValueError('receipt source unavailable')
        if receipt_quality.get('invalid_shape_records') or receipt_quality.get('invalid_lines'):
            raise ValueError('malformed receipt data')
        sized = sized_triage(since, now)
    except (ValueError, TypeError, OverflowError, AttributeError, KeyError, IndexError, UnicodeError, RecursionError) as exc:
        sized = {"available": False, "reason": f"invalid receipt data: {type(exc).__name__}",
                 "runs": None, "tokens": None, "by_size": {}}
    for size, v in (sized.get("by_size") or {}).items():
        if v["over_budget"]:
            findings.append({"rule": "triage-over-budget", "subject": f"sized-triage:{size}", "severity": "warn",
                             "detail": f"{v['over_budget']} of {v['runs']} {size} triage run(s) hit the {m(v['budget'])} budget"})
    return {"generated": datetime.fromtimestamp(now, UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), "window_days": days,
            "window": {"start": datetime.fromtimestamp(since, UTC).isoformat(),
                       "end": datetime.fromtimestamp(now, UTC).isoformat(), "timezone": "UTC", "bounds": "[start,end)"},
            "triage_weekly": triage,
            "sized_triage": sized,
            "totals": {"hermes_tokens": total, "by_source": dict(sorted(by_source.items(), key=lambda kv: -kv[1])),
                       "candybar_reported_tokens": candybar_tokens,
                       "candybar_share": round(candybar_tokens / total, 3) if total else 0,
                       "profiles": len(dbs), "prior_week_tokens": sum(prior_tot.values()),
                       "fixed_preamble_median": short[len(short) // 2] if short else None},
            "gateway": gateway, "triggers": triggers[:60], "candybars": cb_rows, "findings": findings, "surges": surges,
            "class_counts": {c: sum(t["class"] == c for t in triggers) + sum(r["class"] == c for r in cb_rows)
                             for c in ("gated-OK", "ungated-wasteful", "useful-but-heavy")}}


def sized_triage(since: float, until: float, path: Path | None = None) -> dict:
    """The sized triage runner's receipts over the window, per t-shirt size (CAND-63): the row 33GOD-167's
    acceptance (triage under 1M per session) is judged from. Tokens = input + cache + output, aux calls included."""
    got = triage_receipts([Window("window", since, until)], path)["window"]
    recs = got.get("receipts") or []
    by: dict[str, list[dict]] = defaultdict(list)
    for r in recs:
        by[r.get("size") or "unsized"].append(r)
    order = {s: i for i, s in enumerate(SIZES)}
    out = {}
    for size, rs in sorted(by.items(), key=lambda kv: (order.get(kv[0], 99), kv[0])):
        vals = sorted(r["total"] for r in rs)
        out[size] = {"runs": len(rs), "tickets": len({r["ticket"] for r in rs}), "tokens": sum(vals),
                     "mean": sum(vals) // len(vals), "p90": vals[max(0, -(-9 * len(vals) // 10) - 1)] if len(vals) >= 10 else None,
                     "max": vals[-1], "over_budget": sum(bool(r["over_budget"]) for r in rs),
                     "over_1m": sum(v >= 1_000_000 for v in vals),
                     "budget": max((r["budget"] or 0 for r in rs), default=0) or None,
                     "failed": sum(r["outcome"] == "failed" for r in rs)}
    return {"available": bool(got.get("available")), "reason": got.get("reason"), "runs": len(recs),
            "tokens": sum(r["total"] for r in recs), "by_size": out}


# --- report -------------------------------------------------------------------------------------


def m(n: int | None) -> str:
    if n is None:
        return "-"
    return f"{n / 1_000_000:.1f}M" if n >= 1_000_000 else f"{n / 1000:.0f}k" if n >= 1000 else str(n)


def render(report: dict, previous: dict | None) -> str:
    t = report["totals"]
    lines = [f"# Fleet token-waste sweep, {report['generated'][:10]}", "",
             (f"Window {report['window_days']} days, {t['profiles']} profiles. Hermes sessions spent **{m(t['hermes_tokens'])}** "
             f"tokens (prior week {m(t['prior_week_tokens'])}). Candybar-reported tokens are {m(t['candybar_reported_tokens'])} "
             f"({t['candybar_share'] * 100:.1f}%): the rest is work no clock owns."), "",
             "By source: " + ", ".join(f"{k} {m(v)}" for k, v in t["by_source"].items()) + ". "
             f"Median tokens per call of 1-2 call sessions (the fixed prompt + tool-schema preamble): {m(t.get('fixed_preamble_median'))}.", ""]
    if previous:
        old = {(f["rule"], f["subject"]) for f in previous.get("findings", [])}
        new = {(f["rule"], f["subject"]) for f in report["findings"]}
        lines += [(f"Since the last sweep ({previous.get('generated', '?')[:10]}): {len(new - old)} new finding(s), "
                  f"{len(old - new)} resolved."), ""]
    lines += ["## Findings", ""]
    order = {"warn": 0, "info": 1}
    if report["findings"]:
        lines += ["| severity | rule | subject | detail |", "|---|---|---|---|"]
        for f in sorted(report["findings"], key=lambda f: (order.get(f["severity"], 2), f["rule"], f["subject"])):
            lines.append(f"| {f['severity']} | {f['rule']} | {f['subject']} | {f['detail']} |")
    else:
        lines.append("None.")
    lines += ["", "## Hermes triggers by tokens (state.db sessions)", "",
              "| trigger | class | tokens | per day | sessions | active | tokens per active session | idle tokens | note |",
              "|---|---|---|---|---|---|---|---|---|"]
    for r in report["triggers"][:25]:
        lines.append(f"| {r['trigger']} | {r['class']} | {m(r['tokens'])} | {m(r['tokens_per_day'])} | {r['sessions']} | "
                     f"{r['active_sessions']} | {m(r['tokens_per_active_session'])} | {m(r['idle_tokens'])} | {r['why']} |")
    lines += ["", "## Candybar rows that spend or can spend tokens", "",
              "| candybar | class | kind | schedule | runs | woke | tokens | per day | per wake | note |",
              "|---|---|---|---|---|---|---|---|---|---|"]
    for r in report["candybars"]:
        lines.append(f"| {r['name']}{'' if r['enabled'] else ' (paused)'} | {r['class']} | {r['kind']} | `{r['schedule']}` | "
                     f"{r['runs']} | {r['token_runs']} | {m(r['tokens'])} | {m(r['tokens_per_day'])} | "
                     f"{m(r['tokens_per_wake'])} | {r['why']} |")
    tw = report.get("triage_weekly") or {}
    win = report.get("window") or {}
    lines += ["", "## Weekly triage (deduplicated input-side tokens)", "",
              (f"UTC window [{win.get('start')}, {win.get('end')}); {tw.get('runs', 0)} observed runs, "
              f"{tw.get('measured_runs', 0)} with input usage, {tw.get('unknown_runs', 0)} unknown. "
              f"Measured input tokens {m(tw.get('input_tokens'))}; mean per measured run {m(tw.get('mean_input_tokens'))}."),
              "", "| contribution | runs | measured | unknown | input tokens | mean per measured run |",
              "|---|---|---|---|---|---|"]
    for name, v in [("sized (subset)", tw.get("sized") or {})] + list((tw.get("by_source") or {}).items()):
        lines.append(f"| {name} | {v.get('runs', 0)} | {v.get('measured_runs', 0)} | {v.get('unknown_runs', 0)} | "
                     f"{m(v.get('input_tokens'))} | {m(v.get('mean_input_tokens'))} |")
    cov = tw.get('coverage') or {}
    rc = cov.get('receipts') or {}
    lines += ["", (f"Source coverage: receipts {'available' if rc.get('available') else 'unavailable: ' + str(rc.get('reason') or 'unknown')}; "
              f"invalid lines {rc.get('invalid_lines', 0)}, invalid receipt shapes {rc.get('invalid_shape_records', 0)}, "
              f"invalid usage records {rc.get('invalid_usage_records', 0)}, "
              f"preflight-only records {rc.get('preflight_records', 0)}. "
              f"Conflicting usage groups {cov.get('conflicting_usage_versions', 0)}, timestamp groups {cov.get('conflicting_timestamps', 0)}, "
              f"ambiguous nonces {cov.get('ambiguous_nonces', 0)}, unresolved identity groups "
              f"{cov.get('unresolved_identity_groups', 0)} (excluded from runs).")]
    if cov.get('session_errors'):
        lines.append('Session databases unavailable: ' + '; '.join(cov['session_errors']))
    lines += ["", "Sized and source rows overlap. Missing usage is excluded, not zero; runtime retry coverage is unknown."]
    st = report.get("sized_triage") or {}
    lines += ["", "## Sized triage runs (legacy receipt episodes; input + cache + output; not additive)", ""]
    if st.get("by_size"):
        lines += ["| size | runs | tickets | tokens | mean | p90 | max | over budget | over 1M | failed |",
                  "|---|---|---|---|---|---|---|---|---|---|"]
        for size, v in st["by_size"].items():
            lines.append(f"| {size} | {v['runs']} | {v['tickets']} | {m(v['tokens'])} | {m(v['mean'])} | "
                         f"{m(v['p90']) if v['p90'] is not None else 'n<10'} | {m(v['max'])} | {v['over_budget']} | "
                         f"{v['over_1m']} | {v['failed']} |")
    else:
        lines.append("No sized triage run in the window." if st.get("available") else
                     f"Unavailable: {st.get('reason') or 'no receipts'}.")
    gw = report.get("gateway") or {}
    lines += ["", f"## Gateway ledger by consumer ({gw.get('range', '?')}; requests and output tokens only)", ""]
    if gw.get("consumers"):
        lines += ["| consumer | requests | share | output tokens | errors | cost USD |", "|---|---|---|---|---|---|"]
        for c in gw["consumers"][:12]:
            lines.append(f"| {c['name']} | {c['requests']} | {c['share'] * 100:.0f}% | {m(c['output_tokens'])} | {c['errors']} | {c['cost_usd']} |")
        lines += ["", "Tokens by account: " + ", ".join(f"{a['account']} {m(a['tokens'])} ({(a['share'] or 0) * 100:.0f}%)" for a in gw.get("accounts", []))]
    else:
        lines.append(f"Unavailable: {gw.get('error', 'no data')}.")
    lines += ["", "Classes: " + ", ".join(f"{k} {v}" for k, v in report["class_counts"].items()) + ". "
              "Fleet Hermes tokens are input + cache-read + cache-write (output excluded); Candybar rows and "
              "receipt episode totals use different units and overlap; never add them. "
              "Generated by `python -m candybar.token_sweep` (Candybar `token-waste-sweep`, weekly); no LLM ran.", ""]
    return "\n".join(lines)


def write_report(report: dict, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    latest_json = out_dir / "latest.json"
    try:
        previous = json.loads(latest_json.read_text())
    except (OSError, ValueError):
        previous = None
    text = render(report, previous)
    stamp = report["generated"][:10]
    for name, body in ((f"{stamp}.md", text), ("latest.md", text),
                       ("latest.json", json.dumps(report, indent=1, sort_keys=True) + "\n")):
        with tempfile.NamedTemporaryFile("w", dir=out_dir, prefix=".sweep-", delete=False) as fh:
            fh.write(body)
        os.chmod(fh.name, 0o644)
        os.replace(fh.name, out_dir / name)
    return out_dir / "latest.md"


def write_result(ok: bool, message: str) -> None:
    path = os.environ.get("CANDYBAR_RESULT_FILE")
    if path:
        try:
            Path(path).write_text(json.dumps({"status": "success" if ok else "fail", "message": message[:500],
                                              "metrics": {"token_spend": 0}}))
        except OSError:
            pass


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="candybar.token_sweep", description=__doc__.splitlines()[0])
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--until", help="exclusive ISO 8601 end instant with timezone, e.g. 2026-12-09T00:00:00Z")
    ap.add_argument("--out-dir", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--base", default=os.environ.get("CANDYBAR_API_URL", DEFAULT_BASE))
    ap.add_argument("--hermes-home", type=Path, default=Path.home() / ".hermes")
    ap.add_argument("--no-write", action="store_true", help="print the report; write no files")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    try:
        end = datetime.fromisoformat(args.until) if args.until else None
        if end is not None and end.utcoffset() is None:
            raise ValueError("--until requires a timezone offset")
        report = sweep(args.base, args.hermes_home, args.days, now=end.timestamp() if end else None)
    except (OSError, ValueError, KeyError) as exc:
        write_result(False, f"sweep failed: {exc}")
        print(f"sweep failed: {exc}", file=sys.stderr)
        return 1
    warns = sum(f["severity"] == "warn" for f in report["findings"])
    message = (f"{report['totals']['hermes_tokens'] // 1_000_000}M tokens, {len(report['findings'])} finding(s) "
               f"({warns} warn); classes {report['class_counts']}")
    if args.no_write:
        print(json.dumps(report, indent=1) if args.json else render(report, None))
    else:
        path = write_report(report, args.out_dir)
        message += f"; wrote {path}"
        print(message)
    write_result(True, message)
    return 0


if __name__ == "__main__":
    sys.exit(main())
