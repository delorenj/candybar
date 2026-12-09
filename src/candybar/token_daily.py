"""Daily token-cost rollup: one report day (06:00-05:59 America/New_York), categorised, trended, actioned.

No LLM runs here; the whole report is deterministic and costs 0 model tokens.

    python -m candybar.token_daily run [--date YYYY-MM-DD] [--send] [--no-publish] [--to ADDR]
    python -m candybar.token_daily backfill --days 30          # snapshots only: no email, no artifact
    python -m candybar.token_daily show [--date YYYY-MM-DD]    # print the snapshot summary

``run`` (what Candybar ``token-cost-daily`` fires at 06:20 ET) builds the snapshot for the day that just
closed AND rebuilds every earlier day still inside the 7-day correction window (one collector pass; a day turns
final on its last rebuild, and a missed day is filled in), writes ``~/code/DeLoDocs/Reports/token-cost/<date>.json``
+ ``latest.json`` + ``index.json``, renders the charts (PNG for mail, inline SVG for the page), publishes the
interactive page through the artifacts skill, and with ``--send`` proves the send path, retries an earlier day
whose email failed, and mails the day beside its Dev Journal, with a "corrections" note for any emailed day whose
rebuilt numbers moved materially since Jarad saw them.

Categories (README.md in .candybars/token-cost-daily has the full contract):
  * the WORKFLOW partition sums to the Hermes total: every session belongs to exactly one workflow, the
    one its ROOT session started (a subagent counts where its parent tree began);
  * PM, specialist, triage, scheduled, auxiliary, gateway and allowance views overlap that partition and
    each other. They are never added together; each says what it is a slice of.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import math
import os
import statistics
import subprocess
import sys
import tempfile
import time
import uuid
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from candybar import token_collect as tc

SCHEMA = "token-cost/1"
TZ = "America/New_York"
OUT_DIR = Path(os.environ.get("TOKEN_COST_DIR", Path.home() / "code/DeLoDocs/Reports/token-cost"))
STATE_DIR = Path(os.environ.get("TOKEN_COST_STATE", Path.home() / ".local/state/token-cost"))
TOP_N = 10
CORRECTION_DAYS = 7

# anomaly thresholds (design: robust log-MAD z, conservative starting point, not a calibrated guarantee)
Z_FLAG = 3.5
MIN_ABS = 1_000_000
DESK_MIN = 10_000_000          # a desk's day must rise this much over its median to be flagged
TICKET_FLAGS = 5
HISTORY_DAYS = 14
MIN_HISTORY = 10
NEW_MIN, NEW_SHARE = 5_000_000, 0.05
SHIFT_PP, SHIFT_MIN = 0.10, 5_000_000
TRIAGE_OUTLIER_MIN = 10_000_000
TRIAGE_FAILED_MIN = 3          # sized triage runs that spent tokens and failed, per day, before an action
RESOLVE_AFTER = 3
SUBAGENT_SHARE, SUBAGENT_MIN = 0.6, 20_000_000
PREAMBLE_FLAG = 15_000
SPECIALIST_HEAVY = 20_000_000
UNCLASSIFIED_SHARE, SIGNATURE_MIN = 0.10, 20_000_000
# The PM total is every PM desk AND every director desk (Jarad: "PM (total sessions, essentially confined to Hermes
# fleet agents)"; the brief: "all *-pm/director desks"). Named specialists (Penny, Peter Griffin ...) stay apart.
PM_CLASSES = ("pm", "director")


def sig_id(*parts: str) -> str:
    import hashlib
    return hashlib.sha1("\x1f".join(parts).encode()).hexdigest()[:8]


# --- small helpers --------------------------------------------------------------------------------


def iso(ts: float | datetime) -> str:
    if isinstance(ts, (int, float)):
        ts = datetime.fromtimestamp(ts, timezone.utc)
    return ts.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def pct(values: list[float], q: float) -> float | None:
    """Nearest-rank percentile."""
    if not values:
        return None
    s = sorted(values)
    return s[max(0, math.ceil(q * len(s)) - 1)]


def median(values) -> float | None:
    values = list(values)
    return statistics.median(values) if values else None


def windows_for(days: list[date]) -> list[tc.Window]:
    out = []
    for d in days:
        s, e = tc.report_window(d, TZ)
        out.append(tc.Window(d.isoformat(), s.timestamp(), e.timestamp()))
    return out


def m(n) -> str:
    if n is None:
        return "-"
    n = float(n)
    if abs(n) >= 1e9:
        return f"{n / 1e9:.2f}B"
    if abs(n) >= 1e6:
        return f"{n / 1e6:.1f}M"
    if abs(n) >= 1e3:
        return f"{n / 1e3:.0f}k"
    return f"{n:.0f}"


# --- ticket sizes (TRIAGE track: a Plane estimate per ticket, read through px) ------------------------

SIZE_LABELS = ("XS", "S", "M", "L", "XL", "XXL")


def size_of(ticket: dict) -> str:
    # px show --json (pilot 6f0ec3f, the TRIAGE track's px estimate): ticket.size and ticket.estimate.value
    # carry the t-shirt size; estimate_point is then the point's id, never the size itself.
    est = ticket.get("estimate") if isinstance(ticket.get("estimate"), dict) else {}
    for value in (ticket.get("size"), est.get("value")):
        if value not in (None, "") and str(value).strip().upper() in SIZE_LABELS:
            return str(value).strip().upper()
    for name in ticket.get("label_names") or []:
        low = str(name).lower()
        for prefix in ("size:", "size/", "tshirt:", "t-shirt:", "estimate:"):
            if low.startswith(prefix) and low[len(prefix):].upper() in SIZE_LABELS:
                return low[len(prefix):].upper()
    point = ticket.get("point")
    if point not in (None, ""):
        return str(point).upper() if str(point).upper() in SIZE_LABELS else f"pt {point}"
    if ticket.get("estimate_point"):
        return "sized (unmapped)"
    return "unsized"


def ticket_sizes(refs: list[str], timeout: float = 25) -> dict[str, dict]:
    """ref -> {size, observed_at} from ``px show REF --json``. Current as observed, never historical."""
    def one(ref):
        try:
            out = subprocess.run(["px", "show", ref, "--json"], capture_output=True, text=True, timeout=timeout,
                                 cwd=str(Path.home()))
            data = json.loads(out.stdout)
            return ref, {"size": size_of(data["ticket"]), "observed_at": iso(time.time())}
        except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
            return ref, {"size": "unavailable", "observed_at": iso(time.time())}
    with ThreadPoolExecutor(max_workers=4) as pool:
        return dict(pool.map(one, refs))


# --- one day's snapshot ---------------------------------------------------------------------------


def build_views(label: str, facts: tc.DayFacts, desks: dict, candy: dict, gateway: dict, allow: dict | None,
                lint: list[dict] | None, sizes: dict | None, receipts: dict | None = None) -> dict:
    rows = facts.rows()
    for r in rows:
        d = tc.desk(desks, r["profile"])
        r["class"], r["project"] = d["class"], d["project"]
    total_in = sum(r["input"] for r in rows)
    total_out = sum(r["output"] for r in rows)

    def agg(key_fn, filt=lambda r: True):
        acc = defaultdict(lambda: {"input": 0, "output": 0, "calls": 0, "sessions": 0, "direct": 0, "children": 0})
        for r in rows:
            if not filt(r):
                continue
            a = acc[key_fn(r)]
            a["input"] += r["input"]; a["output"] += r["output"]; a["calls"] += r["calls"]; a["sessions"] += r["sessions"]
            a["children" if r["child"] else "direct"] += r["input"]
        return acc

    wf = agg(lambda r: r["workflow"])
    workflows = [{"key": k, "label": tc.WORKFLOW_LABEL[k], **wf[k], "share": round(wf[k]["input"] / total_in, 4) if total_in else 0}
                 for k in tc.WORKFLOWS if k in wf]
    workflows.sort(key=lambda w: -w["input"])
    by_source = {k: v["input"] for k, v in sorted(agg(lambda r: r["source"]).items(), key=lambda kv: -kv[1]["input"])}
    classes = {k: v["input"] for k, v in agg(lambda r: r["class"]).items()}

    is_pm = lambda r: r["class"] in PM_CLASSES
    pm_total = sum(r["input"] for r in rows if is_pm(r))
    pm_src = agg(lambda r: r["source"], is_pm)
    desk_wf = defaultdict(dict)
    for (prof, key), v in agg(lambda r: (r["profile"], r["workflow"])).items():
        desk_wf[prof][key] = v["input"]
    projects = agg(lambda r: (r["project"], r["profile"], r["class"]), is_pm)
    plist = [{"project": p, "profile": prof, "class": cls, "label": p if cls == "pm" else prof, **v,
              "share": round(v["input"] / pm_total, 4) if pm_total else 0,
              "child_share": round(v["children"] / v["input"], 3) if v["input"] else 0,
              "workflows": desk_wf.get(prof, {})}
             for (p, prof, cls), v in projects.items()]
    plist.sort(key=lambda x: -x["input"])
    top = plist[:TOP_N]
    rest = plist[TOP_N:]
    if rest:
        top = top + [{"project": f"Other ({len(rest)} desks)", "label": f"Other ({len(rest)} desks)", "profile": None,
                      "class": "other", "input": sum(x["input"] for x in rest),
                      "direct": sum(x["direct"] for x in rest), "children": sum(x["children"] for x in rest),
                      "share": round(sum(x["input"] for x in rest) / pm_total, 4) if pm_total else 0}]
    pm_children = sum(x["children"] for x in plist)
    pm_by_class = {k: v["input"] for k, v in agg(lambda r: r["class"], is_pm).items()}

    non_pm = agg(lambda r: r["profile"], lambda r: not is_pm(r))
    specialists = sorted(({"profile": p, "class": tc.desk(desks, p)["class"], **v, "workflows": desk_wf.get(p, {})}
                          for p, v in non_pm.items()), key=lambda x: -x["input"])

    crank = agg(lambda r: "crank", lambda r: r["workflow"] == "crank").get("crank")
    crank_by = sorted(({"profile": p, **v} for p, v in agg(lambda r: r["profile"], lambda r: r["workflow"] == "crank").items()),
                      key=lambda x: -x["input"])
    interactive = sorted(({"profile": p, **v} for p, v in agg(lambda r: r["profile"], lambda r: r["workflow"] == "interactive").items()),
                         key=lambda x: -x["input"])

    def tickets(kind):
        acc = defaultdict(lambda: {"input": 0, "direct": 0, "children": 0, "output": 0, "calls": 0, "roots": 0,
                                   "profile": None, "paths": set(), "run_size": None})
        unmatched = 0
        for r in rows:
            if r["workflow"] != kind:
                continue
            if not r["ticket"]:
                unmatched += r["input"]
                continue
            a = acc[r["ticket"]]
            a["input"] += r["input"]; a["output"] += r["output"]; a["calls"] += r["calls"]; a["profile"] = r["profile"]
            a["children" if r["child"] else "direct"] += r["input"]
            a["paths"].add(tc.triage_path(r["source"]))
            if r.get("size"):
                a["run_size"] = r["size"]
            if not r["child"]:
                a["roots"] += r["sessions"]
        lst = sorted(({"ticket": t, **v, "paths": sorted(v["paths"]), "path": "+".join(sorted(v["paths"]))}
                      for t, v in acc.items()), key=lambda x: -x["input"])
        vals = [t["input"] for t in lst]
        return {"n": len(lst), "total": sum(vals), "mean": int(sum(vals) / len(vals)) if vals else None,
                "median": int(median(vals)) if vals else None,
                "p90": int(pct(vals, 0.9)) if len(vals) >= 10 else None, "p90_note": None if len(vals) >= 10 else "n<10: p90 not shown",
                "retried": sum(t["roots"] > 1 for t in lst), "unmatched_input": unmatched, "tickets": lst}

    def stats(vals):
        vals = list(vals)
        return {"n": len(vals), "total": int(sum(vals)), "mean": int(sum(vals) / len(vals)) if vals else None,
                "median": int(median(vals)) if vals else None,
                "p90": int(pct(vals, 0.9)) if len(vals) >= 10 else None}

    triage = tickets("triage")
    tl = triage["tickets"]
    # The per-ticket number is INCLUSIVE: the ticket's root triage session(s) plus every subagent under them,
    # input side, inside the day. Root-only and with-output figures sit beside it (CAND-63: label the choice).
    triage["definition"] = ("per ticket = its root triage session(s) + all their subagents (inclusive), input side "
                            "(input + cache read + cache write), calls inside this report day; root-only and "
                            "inclusive-with-output means shown beside it")
    triage["root"] = stats(t["direct"] for t in tl)
    triage["with_output"] = stats(t["input"] + t["output"] for t in tl)
    triage["by_path"] = {p: {**stats(t["input"] for t in tl if p in t["paths"]),
                             "sessions": sum(t["roots"] for t in tl if p in t["paths"])}
                         for p in ("bloodbank", "sized") if any(p in t["paths"] for t in tl)}
    triage["over_1m"] = sum(t["input"] >= 1_000_000 for t in tl)
    for t in tl:
        observed = (sizes or {}).get(t["ticket"]) or {}
        if t["run_size"]:
            t["size"], t["size_source"] = t["run_size"], "run"
        elif observed:
            t["size"], t["size_source"] = observed.get("size", "unavailable"), "px"
        elif sizes is not None:
            t["size"], t["size_source"] = "unsized", "none"
    if sizes is not None or any(t["run_size"] for t in tl):
        by = defaultdict(list)
        for t in tl:
            by[t.get("size") or "unsized"].append(t["input"])
        order = {s: i for i, s in enumerate(tc.SIZES)}
        triage["by_size"] = {k: {**stats(v)} for k, v in sorted(by.items(), key=lambda kv: (order.get(kv[0], 99), kv[0]))}
        triage["sizes_observed_at"] = max((s["observed_at"] for s in (sizes or {}).values()), default=None)
        triage["size_note"] = ("size = the size a sized triage run executed at; else the ticket's current Plane estimate "
                               "read through px (current, not historical); 'unsized' until a ticket has one")
    else:
        triage["by_size"] = None
    # the sized runner's own ledger (overlapping: input + cache + output, auxiliary calls included)
    rc = receipts or {}
    recs = rc.get("receipts") or []
    if recs or rc.get("available"):
        by_size_r = defaultdict(list)
        for x in recs:
            by_size_r[x.get("size") or "unsized"].append(x)
        order = {s: i for i, s in enumerate(tc.SIZES)}
        outcomes = defaultdict(int)
        for x in recs:
            outcomes[x["outcome"] + (f" ({x['error_code']})" if x.get("error_code") else "")] += 1
        triage["receipts"] = {
            "available": bool(rc.get("available")), "runs": sum(x["runs"] for x in recs), "receipts": len(recs),
            "tickets": len({x["ticket"] for x in recs}), "total": sum(x["total"] for x in recs),
            "input": sum(x["input"] for x in recs), "over_budget": sum(bool(x["over_budget"]) for x in recs),
            "failed": sum(x["outcome"] == "failed" for x in recs),
            "failed_tokens": sum(x["total"] for x in recs if x["outcome"] == "failed"),
            "retried_tickets": sum(1 for k in {x["ticket"] for x in recs} if sum(y["ticket"] == k for y in recs) > 1),
            "outcomes": dict(sorted(outcomes.items(), key=lambda kv: -kv[1])),
            "by_size": {k: {**stats(x["total"] for x in v), "over_budget": sum(bool(x["over_budget"]) for x in v),
                            "budget": max((x["budget"] or 0 for x in v), default=0) or None,
                            "runs": sum(x["runs"] for x in v)}
                        for k, v in sorted(by_size_r.items(), key=lambda kv: (order.get(kv[0], 99), kv[0]))},
            "state_db_sized_input": (triage["by_path"].get("sized") or {}).get("total", 0),
            "note": "the runner's receipts (~/.local/state/triage/receipts.jsonl): tokens = input + cache + output of "
                    "each run's sessions incl. auxiliary calls; an overlapping ledger, never added to the Hermes total",
            "reason": rc.get("reason")}
    else:
        triage["receipts"] = None
    for t in tl:
        t.pop("run_size", None)
    dispatch = tickets("dispatch")
    for t in dispatch["tickets"]:
        t.pop("run_size", None)
    dispatch["tickets"] = dispatch["tickets"][:25]
    triage["tickets"] = tl[:60]

    cron = agg(lambda r: (r["profile"], r["trigger"]), lambda r: r["workflow"] == "scheduled")
    hermes_cron = sorted(({"profile": p, "trigger": t, **v} for (p, t), v in cron.items()), key=lambda x: -x["input"])
    jobs = (candy or {}).get("jobs") or []
    spending = [j for j in jobs if j["tokens"] or (j["agentic"] and j["runs"])]
    sched = {"candybar_tokens": sum(j["tokens"] for j in jobs), "candybar_runs": sum(j["runs"] for j in jobs),
             "jobs": spending, "unmetered": [j["name"] for j in spending if j["metered"] == "unmetered"],
             "uncovered": [j["name"] for j in jobs if not j["covered"]],
             "hermes_cron": hermes_cron, "hermes_cron_input": sum(x["input"] for x in hermes_cron),
             "errors": (candy or {}).get("errors", [])[:5],
             "lint": [f for f in (lint or []) if f.get("rule") in {"ungated-llm-pass", "fat-toolset", "unmetered-llm-pass", "hot-gate"}]}

    aux = defaultdict(lambda: [0, 0, 0])
    for (profile, task), (i, o, c) in facts.aux.items():
        a = aux[task]; a[0] += i; a[1] += o; a[2] += c
    aux_rows = sorted(({"task": k, "input": v[0], "output": v[1], "calls": v[2]} for k, v in aux.items()), key=lambda x: -x["input"])
    calls = sum(r["calls"] for r in rows)
    pre = facts.preamble
    sig_rows = sorted(({"workflow": wfk, "source": src, "signature": sig, "id": sig_id(wfk, src, sig),
                        "input": int(round(v[0])), "sessions": len(v[1])}
                       for (wfk, src, sig), v in facts.sigs.items() if v[0] >= 1), key=lambda x: -x["input"])
    uncl_in = sum(w["input"] for w in workflows if w["key"] in tc.UNCLASSIFIED)
    return {
        "totals": {"hermes_input": total_in, "hermes_output": total_out, "calls": calls,
                   "sessions": sum(r["sessions"] for r in rows), "profiles_active": len({r["profile"] for r in rows})},
        "workflows": workflows, "by_source": by_source, "desk_classes": classes,
        "pm": {"total": pm_total, "share": round(pm_total / total_in, 4) if total_in else 0,
               "classes": list(PM_CLASSES), "by_class": pm_by_class,
               "by_source": {k: v["input"] for k, v in sorted(pm_src.items(), key=lambda kv: -kv[1]["input"])},
               "children": pm_children, "child_share": round(pm_children / pm_total, 3) if pm_total else 0,
               "desks_active": len(plist), "directors_active": sum(p["class"] == "director" for p in plist),
               "projects": plist, "top": top},
        "specialists": specialists[:20],
        "unclassified": {"input": uncl_in, "share": round(uncl_in / total_in, 4) if total_in else 0,
                         "workflows": list(tc.UNCLASSIFIED), "signatures": sig_rows[:15],
                         "note": "first 6 words of the root session's first message, ticket keys and numbers masked; "
                                 "aggregate names only, kept out of the public page"},
        "crank": {**(crank or {"input": 0, "output": 0, "calls": 0, "sessions": 0}),
                  "per_fire": int(crank["input"] / crank["sessions"]) if crank and crank["sessions"] else None,
                  "by_profile": crank_by[:10]},
        "interactive": interactive[:10],
        "triage": triage, "dispatch": dispatch, "scheduled": sched,
        "aux": aux_rows,
        "preamble": {"n": len(pre), "median": int(median(pre)) if pre else None, "p90": int(pct(pre, 0.9)) if pre else None,
                     "calls_today": calls,
                     "note": "median input-side tokens per call of 1-2 call sessions: a proxy for the fixed prompt + tool-schema preamble, not a measured cost"},
        "spanning": {"sessions": facts.spanning[0], "input": int(facts.spanning[1])},
        "gateway": gateway, "allowance": allow,
        "facts": rows,
    }


def snapshot(day: date, facts: tc.DayFacts, desks, candy, gateway, allow, lint, sizes, generated: datetime,
             coverage_extra: dict, receipts: dict | None = None) -> dict:
    start, end = tc.report_window(day, TZ)
    views = build_views(day.isoformat(), facts, desks, candy, gateway, allow, lint, sizes, receipts)
    complete = not facts.errors
    return {
        "schema": SCHEMA, "date": day.isoformat(),
        "window": {"start": iso(start), "end": iso(end), "timezone": TZ, "start_hour": 6,
                   "hours": round((end - start).total_seconds() / 3600, 2), "contract": tc.WINDOW_CONTRACT},
        "generated": iso(generated), "generation": uuid.uuid4().hex[:12],
        "basis": {"hermes": tc.ATTRIBUTION,
                  "unit": "tokens; input = input + cache read + cache write, output separate; no dollar figures (subscriptions are flat)",
                  "provisional": (generated - end) < timedelta(days=CORRECTION_DAYS),
                  "correction_window_days": CORRECTION_DAYS},
        "coverage": {"hermes": {"complete": complete, "errors": facts.errors[:10]}, **coverage_extra},
        **views,
    }


# --- history, trend, anomalies, watch list -------------------------------------------------------------


def series_of(snap: dict) -> dict[str, float]:
    s = {"total": snap["totals"]["hermes_input"], "pm": snap["pm"]["total"],
         "candybar": snap["scheduled"]["candybar_tokens"]}
    for w in snap["workflows"]:
        s[f"wf:{w['key']}"] = w["input"]
    for p in snap["pm"]["projects"]:
        s[f"desk:{p['profile']}"] = p["input"]
    for p in snap["specialists"]:
        s[f"desk:{p['profile']}"] = p["input"]
    if snap["triage"]["median"] is not None:
        s["triage_median"] = snap["triage"]["median"]
    if snap["preamble"]["median"] is not None:
        s["preamble_median"] = snap["preamble"]["median"]
    return s


def robust_z(x: float, hist: list[float]) -> float | None:
    lh = [math.log1p(max(h, 0)) for h in hist]
    med = statistics.median(lh)
    mad = statistics.median(abs(v - med) for v in lh)
    if mad == 0:
        return None
    return 0.6745 * (math.log1p(max(x, 0)) - med) / mad


def analyse(snap: dict, history: list[dict]) -> dict:
    """Trend + anomaly flags for ``snap`` against prior complete snapshots (oldest first)."""
    prior = [h for h in history if h["date"] < snap["date"] and h["coverage"]["hermes"]["complete"]]
    cur = series_of(snap)
    hs = [series_of(h) for h in prior]
    week_ago = (date.fromisoformat(snap["date"]) - timedelta(days=7)).isoformat()
    lw = next((series_of(h) for h in prior if h["date"] == week_ago), None)
    trend = {}
    for key in ["total", "pm", "candybar"] + [f"wf:{w}" for w in tc.WORKFLOWS]:
        vals = [h.get(key, 0) for h in hs]
        last7 = vals[-6:] + [cur.get(key, 0)]
        prev7 = vals[-13:-6]
        t = {"value": cur.get(key, 0),
             "rolling7": int(sum(last7) / 7) if len(vals) >= 6 else None,
             "wow": None, "wow_basis": "no baseline",
             # the same weekday one week earlier: the day-level comparison ("wow" compares 7-day sums)
             "same_day_last_week": int(lw.get(key, 0)) if lw is not None else None, "dow": None}
        if lw is not None and lw.get(key, 0):
            t["dow"] = round((cur.get(key, 0) - lw[key]) / lw[key], 3)
        if len(prev7) == 7:
            a, b = sum(last7), sum(prev7)
            t["wow"] = round((a - b) / b, 3) if b else None
            t["wow_basis"] = "sum of the last 7 days vs the sum of the 7 before" if b else "zero baseline"
        trend[key] = t
    anomalies = []
    recent = hs[-HISTORY_DAYS:]
    keys = set(cur) | {k for h in recent for k in h}
    for key in sorted(keys):
        if key.startswith(("triage_median", "preamble_median")):
            continue
        x = cur.get(key, 0)
        hist = [h.get(key, 0) for h in recent]
        if len(hist) < MIN_HISTORY:
            continue
        med = statistics.median(hist)
        if all(v == 0 for v in hist):
            if x >= NEW_MIN or x >= NEW_SHARE * cur["total"]:
                anomalies.append({"rule": "new-entrant", "subject": key, "value": int(x), "baseline": 0,
                                  "detail": f"{key.split(':', 1)[-1]} spent {m(x)} after {len(hist)} days at zero"})
            continue
        floor = DESK_MIN if key.startswith("desk:") else MIN_ABS
        if x - med < floor:          # only rises are cost findings; a quiet day is a trend line, not a flag
            continue
        z = robust_z(x, hist)
        if z is None:
            if x >= 2 * med and x - med >= max(floor, NEW_MIN):
                anomalies.append({"rule": "spike", "subject": key, "value": int(x), "baseline": int(med), "score": None,
                                  "detail": f"{key.split(':', 1)[-1]}: {m(x)} vs trailing median {m(med)} (flat history: 2x fallback)"})
            continue
        if z >= Z_FLAG:
            anomalies.append({"rule": "spike", "subject": key, "value": int(x), "baseline": int(med),
                              "score": round(z, 2), "detail": f"{key.split(':', 1)[-1]}: {m(x)} vs trailing {len(hist)}-day median {m(med)} (robust z {z:+.1f})"})
    # category share shifts
    total = cur["total"] or 1
    for w in snap["workflows"]:
        shares = [h.get(f"wf:{w['key']}", 0) / h["total"] for h in recent if h.get("total")]
        if len(shares) < MIN_HISTORY:
            break
        base = statistics.median(shares)
        delta = w["input"] / total - base
        if abs(delta) >= SHIFT_PP and abs(w["input"] - base * total) >= SHIFT_MIN:
            verb = "took" if delta > 0 else "fell to"
            a = {"rule": "share-shift", "subject": f"wf:{w['key']}", "value": round(w["input"] / total, 3),
                 "baseline": round(base, 3), "direction": "up" if delta > 0 else "down",
                 "detail": f"{w['label']} {verb} {w['input'] / total:.0%} of Hermes tokens vs a trailing median of {base:.0%}"}
            if w["key"] == "triage" and delta < 0 and "sized" in ((snap.get("triage") or {}).get("by_path") or {}):
                # the expected effect of 33GOD-167: say so, and do not ask anyone to chase it
                a["known"] = "sized-triage"
                a["detail"] += " (the capped sized triage runner replaced the unbounded bloodbank pass: 33GOD-167)"
            anomalies.append(a)
    # a workflow that had a real share and is now absent never appears in snap["workflows"]: say it went quiet
    present = {w["key"] for w in snap["workflows"]}
    for key in tc.WORKFLOWS:
        if key in present:
            continue
        shares = [h.get(f"wf:{key}", 0) / h["total"] for h in recent if h.get("total")]
        if len(shares) >= MIN_HISTORY and statistics.median(shares) >= SHIFT_PP:
            base = statistics.median(shares)
            anomalies.append({"rule": "share-shift", "subject": f"wf:{key}", "value": 0.0, "baseline": round(base, 3),
                              "direction": "down", "detail": f"{tc.WORKFLOW_LABEL[key]} fell to 0% of Hermes tokens vs a "
                                                             f"trailing median of {base:.0%}"})
    # per-ticket triage outliers
    tri_hist = [t["input"] for h in prior[-HISTORY_DAYS:] for t in h["triage"]["tickets"]]
    if len(tri_hist) >= 10:
        cut = max(TRIAGE_OUTLIER_MIN, 2 * statistics.median(tri_hist))
        over = [t for t in snap["triage"]["tickets"] if t["input"] >= cut]
        for t in over[:TICKET_FLAGS]:
            if t["input"] >= cut:
                anomalies.append({"rule": "triage-outlier", "subject": t["ticket"], "value": t["input"], "of": len(over),
                                  "baseline": int(statistics.median(tri_hist)),
                                  "detail": f"{t['ticket']} triage spent {m(t['input'])} ({t['roots']} session(s), {m(t['children'])} in subagents) vs per-ticket median {m(statistics.median(tri_hist))}"})
    # scheduled passes without a gate (lint), and hot gates
    for f in snap["scheduled"]["lint"]:
        if f.get("rule") == "ungated-llm-pass":
            anomalies.append({"rule": "ungated-pass", "subject": f.get("candybar"), "value": None, "baseline": None,
                              "detail": f.get("detail", "")[:200]})
    # hot gates (wake share over 7 days) stay with the weekly sweep: one day is too few fires to judge a gate
    return {"trend": trend, "anomalies": anomalies, "history_days": len(prior),
            "eligible": snap["coverage"]["hermes"]["complete"]}


def update_watch(previous: list[dict], anomalies: list[dict], day: str, eligible: bool) -> list[dict]:
    """Carry the watch list forward: open on a flag, resolve after 3 clean eligible days, reopen on recurrence."""
    watch = {(w["rule"], w["subject"]): dict(w) for w in previous}
    flagged = {}
    for a in anomalies:            # one-off tickets never recur: they fold into one per-ticket watch item
        key = (a["rule"], "wf:triage-per-ticket") if a["rule"] == "triage-outlier" else (a["rule"], a["subject"])
        if key not in flagged:
            flagged[key] = dict(a, subject=key[1])
            if a["rule"] == "triage-outlier":
                flagged[key]["detail"] = f"{a.get('of', 1)} triage ticket(s) over the outlier line; worst: {a['detail']}"
    for key, a in flagged.items():
        w = watch.get(key)
        if w is None:
            watch[key] = {"rule": a["rule"], "subject": a["subject"], "first_seen": day, "last_seen": day,
                          "occurrences": 1, "status": "open", "clean_days": 0, "evidence": a["detail"]}
        else:
            if w["last_seen"] != day:
                w["occurrences"] += 1
            w.update({"last_seen": day, "status": "reopened" if w["status"] == "resolved" else "open",
                      "clean_days": 0, "evidence": a["detail"]})
    for key, w in watch.items():
        if key in flagged or w["status"] == "resolved" or not eligible:
            continue
        w["clean_days"] = w.get("clean_days", 0) + 1
        if w["clean_days"] >= RESOLVE_AFTER:
            w["status"], w["resolved_on"] = "resolved", day
    # resolved items fall off after 14 days
    keep = [w for w in watch.values() if w["status"] != "resolved" or
            (date.fromisoformat(day) - date.fromisoformat(w.get("resolved_on", day))).days <= 14]
    return sorted(keep, key=lambda w: (w["status"] == "resolved", w["rule"], str(w["subject"])))


# --- recommended actions (deterministic rule engine) --------------------------------------------------


def owner_of(subject: str) -> str:
    if subject.startswith("desk:"):
        return subject[5:]
    if subject.startswith("wf:"):
        return {"wf:triage": "Krebs triage pipeline (33GOD-167)", "wf:dispatch": "the dispatched PM desks",
                "wf:scheduled": "Candybar desk", "wf:crank": "crank (attention officer)",
                "wf:interactive": "Jarad (chat)", "wf:oneshot-pass": "the specialists' pass owners",
                "wf:review": "Krebs review turns (krebs tick)", "wf:voice-memo": "the desks receiving voice memos",
                "wf:ci-failure": "the desks receiving CI-failure events", "wf:coordination": "the coordinating PM desks",
                "wf:owner-directive": "Jarad (owner directives)", "wf:tool-pass": "the scripts launching tool passes",
                "wf:bloodbank-other": "Candybar desk (token_collect signatures)",
                "wf:other": "Candybar desk (token_collect signatures)"}.get(subject, "unassigned")
    return "unassigned"


def actions_for(snap: dict, analysis: dict) -> list[dict]:
    acts = []

    def add(rule, owner, action, saving_lo=None, saving_hi=None, basis="", subject=""):
        acts.append({"rule": rule, "subject": subject, "owner": owner, "action": action,
                     "saving_low": int(saving_lo) if saving_lo is not None else None,
                     "saving_high": int(saving_hi) if saving_hi is not None else None, "basis": basis})

    for a in analysis["anomalies"]:
        if a["rule"] == "spike" and a["subject"].startswith("desk:"):
            excess = a["value"] - (a["baseline"] or 0)
            add("spike", owner_of(a["subject"]), f"Read {a['subject'][5:]}'s sessions for {snap['date']} "
                f"(`rollups state {a['subject'][5:]}`, `candystore context latest --project ...`): was the extra work real?",
                0, excess, "upper bound = the day's excess over its trailing median, if it was waste", a["subject"])
        elif a["rule"] == "new-entrant":
            add("new-entrant", owner_of(a["subject"]), f"Confirm {a['subject'][5:]} is meant to be spending now; give it a gate or a budget if it is a pass.",
                subject=a["subject"])
        elif a["rule"] == "triage-outlier":
            base = a["baseline"] or 0
            add("triage-outlier", "Krebs triage pipeline (33GOD-167)",
                f"Right-size {a['subject']}'s triage: cap triage delegation and size the ticket before work (lean triage pass).",
                0, max(a["value"] - base, 0), "ticket tokens minus the per-ticket median", a["subject"])
        elif a["rule"] == "share-shift":
            if a.get("known"):
                continue
            if a.get("direction") == "down":
                add("share-shift", owner_of(a["subject"]), f"{a['detail']}: confirm the drop is an intended change "
                    "(a leaner pass, a retired workflow) and not work that moved into another lane or stopped by mistake.",
                    subject=a["subject"])
            else:
                add("share-shift", owner_of(a["subject"]), f"{a['detail']}: check what moved work into this lane.", subject=a["subject"])
    ungated = [a["subject"] for a in analysis["anomalies"] if a["rule"] == "ungated-pass"]
    if ungated:
        spent = {j["name"]: j["tokens"] for j in snap["scheduled"]["jobs"]}
        listed = ", ".join(f"{n} ({m(spent.get(n, 0))} today)" for n in ungated[:8])
        add("ungated-pass", "Candybar desk", f"Put a no-LLM gate in front of {len(ungated)} agent pass(es) that start an agent on "
            f"every fire: {listed}.", 0, sum(spent.get(n, 0) for n in ungated),
            "upper bound = what they reported today; the real saving is their idle fires (weekly sweep)", "candybar")
    pm = snap["pm"]
    for p in pm["projects"][:TOP_N]:
        if p["input"] >= SUBAGENT_MIN and p["child_share"] >= SUBAGENT_SHARE:
            add("subagent-fanout", p["profile"],
                f"{p['profile']}: {p['child_share']:.0%} of its {m(p['input'])} went to delegate_task subagents. Share context "
                "instead of re-reading it per child; cap the fan-out per ticket.",
                0.10 * p["children"], 0.25 * p["children"], "10-25% of its subagent tokens (scenario, not measured)", f"desk:{p['profile']}")
    pre = snap["preamble"]
    if pre["median"] and pre["median"] >= PREAMBLE_FLAG and pre["n"] >= 20:
        base = pre["median"] * pre["calls_today"]
        cap = snap["totals"]["hermes_input"]
        add("fat-preamble", "hermes-agent-pm",
            f"The fixed per-call preamble is ~{m(pre['median'])} tokens (median of {pre['n']} short sessions). Trim tool schemas "
            "and system prompt for passes that need few tools (no_mcp, narrower toolsets).",
            min(0.10 * base, cap), min(0.25 * base, cap), "10-25% of preamble x calls today (scenario upper bound, not measured)", "preamble")
    # heavy passes: named specialists AND director desks (directors count in the PM total, but their
    # scheduled/oneshot passes are the same gateable cost as a specialist's)
    heavy = [s for s in snap["specialists"]] + [p for p in pm["projects"] if p.get("class") == "director"]
    heavy.sort(key=lambda x: -(x.get("workflows") or {}).get("oneshot-pass", 0))
    for s in heavy[:6]:
        pw = (s.get("workflows") or {}).get("oneshot-pass", 0)
        if pw >= SPECIALIST_HEAVY:
            add("heavy-pass", s["profile"], f"{s['profile']}'s scheduled/oneshot passes spent {m(pw)}: gate them on change "
                "(skip a pass when its inputs did not move) or lower their cadence.", None, None,
                "no saving shown: needs the pass's idle share (weekly sweep)", f"desk:{s['profile']}")
    un = snap.get("unclassified") or {}
    sigs = un.get("signatures") or []
    big = [g for g in sigs if g["input"] >= SIGNATURE_MIN]
    if big or (un.get("share", 0) >= UNCLASSIFIED_SHARE and sigs):
        named = big[:3] or sigs[:1]
        head = (f"{m(un.get('input'))} ({un.get('share', 0):.0%}) went to no named workflow. Give these first-message signatures a "
                "workflow in token_collect.bloodbank_kind (or confirm they are one-off): ")
        add("unclassified", "Candybar desk (token_collect.bloodbank_kind)",
            head + "; ".join(f"#{g['id']} [{g['source']}] {m(g['input'])} over {g['sessions']} session(s)" for g in named) + ".",
            None, None, "naming the work, not a saving: an unnamed category cannot be trended or gated", "wf:bloodbank-other")
        # the signature text is private (first words of a prompt): mail and rollups only, never the public page
        acts[-1]["action_private"] = head + "; ".join(
            f"'{g['signature']}' [{g['source']}] {m(g['input'])} over {g['sessions']} session(s)" for g in named) + "."
    tri = snap["triage"]
    paths = tri.get("by_path") or {}
    legacy, sized = paths.get("bloodbank"), paths.get("sized")
    if legacy and sized and legacy["n"] and sized["n"] and legacy["mean"] and sized["mean"] and legacy["mean"] > 2 * sized["mean"]:
        # both paths ran today: every legacy ticket is a ticket the sized runner could have taken
        add("legacy-triage", "Krebs triage pipeline (33GOD-167)",
            f"{legacy['n']} ticket(s) still went through the unbounded bloodbank triage (mean {m(legacy['mean'])}) while the "
            f"sized runner averaged {m(sized['mean'])} over {sized['n']}: route the remaining triage events to the sized runner.",
            0, max(legacy["total"] - legacy["n"] * sized["mean"], 0),
            "legacy triage tokens minus the same tickets at the sized mean (scenario)", "wf:triage")
    elif tri["n"] >= 5 and tri["mean"] and tri["mean"] >= 2_000_000 and not sized:
        add("triage-cost", "Krebs triage pipeline (33GOD-167)",
            f"Triage averaged {m(tri['mean'])} per ticket over {tri['n']} tickets (median {m(tri['median'])}): land the lean triage "
            "pass (one bounded read, no implementation, no subagents).",
            0.3 * tri["total"], 0.6 * tri["total"], "30-60% of the day's triage tokens if triage drops to a bounded pass (scenario)", "wf:triage")
    rec = tri.get("receipts") or {}
    if rec.get("over_budget"):
        worst = sorted(((k, v) for k, v in (rec.get("by_size") or {}).items() if v.get("over_budget")), key=lambda kv: -kv[1]["over_budget"])
        add("triage-over-budget", "Krebs triage pipeline (triage-policy hub)",
            f"{rec['over_budget']} sized triage run(s) hit their token budget ("
            + ", ".join(f"{k}: {v['over_budget']} of {v['n']}, budget {m(v['budget'])}" for k, v in worst[:4])
            + "): trim the context pack for that size or raise its budget in the policy hub.", subject="wf:triage")
    if rec.get("failed", 0) >= TRIAGE_FAILED_MIN:
        codes = [k for k in rec.get("outcomes") or {} if k.startswith("failed")]
        add("triage-failed-runs", "Krebs triage pipeline (triage-runner)",
            f"{rec['failed']} of {rec['receipts']} sized triage run(s) spent tokens and then failed ({', '.join(codes[:3])}); "
            f"{rec.get('retried_tickets', 0)} ticket(s) were run more than once. Fix the failing step so a run's tokens are not spent twice.",
            0, rec.get("failed_tokens", 0), "upper bound = the failed runs' own tokens (runner receipts)", "wf:triage")
    if snap["scheduled"]["unmetered"]:
        add("unmetered", "Candybar desk", "These agentic Candybar jobs report no token_spend, so their cost is invisible here: "
            + ", ".join(snap["scheduled"]["unmetered"][:6]) + ".", subject="candybar")
    al = snap.get("allowance") or {}
    if al.get("available") and al.get("pools") and all(p["stale"] for p in al["pools"]):
        add("stale-allowance", "AutomaticAI gateway (client-portal)",
            f"Allowance facts stopped at {al.get('newest_observation')}: the gateway's usage/allowance publisher to Bloodbank is stalled.",
            subject="allowance")
    elif al.get("available"):
        fams = defaultdict(list)
        for p in al.get("pools") or []:
            fams[p.get("family") or p.get("account")].append(p)
        stale = {f: max(p["observed_at"] for p in ps) for f, ps in fams.items()
                 if f in tc.EXPECTED_FAMILIES and all(p["stale"] for p in ps)}
        gone = list(al.get("missing") or [])
        if stale or gone:
            what = [f"{f} last reported {t}" for f, t in sorted(stale.items())] + [f"{f} never reported in 10 days" for f in gone]
            add("stale-allowance", "AutomaticAI gateway (client-portal)",
                "Allowance is blind for part of the subscriptions: " + "; ".join(what)
                + ". Check that pool's allowance collector (tokies cooldowns).", subject="allowance")
    order = {"triage-outlier": 0, "spike": 1, "subagent-fanout": 2, "legacy-triage": 3, "triage-cost": 3,
             "triage-over-budget": 3, "fat-preamble": 4, "ungated-pass": 5}
    acts.sort(key=lambda a: (order.get(a["rule"], 9), -(a["saving_high"] or 0)))
    return acts


# --- storage ---------------------------------------------------------------------------------------


def write_atomic(path: Path, body: str, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, prefix=".tc-", delete=False) as fh:
        fh.write(body)
        fh.flush()
        os.fsync(fh.fileno())
    os.chmod(fh.name, mode)
    os.replace(fh.name, path)


def load(day: str, out_dir: Path | None = None) -> dict | None:
    out_dir = out_dir or OUT_DIR
    try:
        return json.loads((out_dir / f"{day}.json").read_text())
    except (OSError, ValueError):
        return None


def history(before: date, days: int = 35, out_dir: Path | None = None) -> list[dict]:
    out_dir = out_dir or OUT_DIR
    out = []
    for i in range(days, 0, -1):
        s = load((before - timedelta(days=i)).isoformat(), out_dir)
        if s and s.get("schema") == SCHEMA:
            out.append(s)
    return out


SNAPSHOT_MODE = 0o640      # aggregate only, but profile and ticket names: not world-readable


def save(snap: dict, out_dir: Path | None = None, latest: bool = True, bump: bool = True) -> Path:
    """Write one day. ``bump`` marks a rebuild (new revision); a delivery/notice record update keeps the revision."""
    out_dir = out_dir or OUT_DIR
    old = load(snap["date"], out_dir)
    prior_rev = (old or {}).get("basis", {}).get("revision", 0)
    snap["basis"]["revision"] = prior_rev + 1 if bump else max(prior_rev, snap["basis"].get("revision") or 0)
    if old and old.get("delivery") and not snap.get("delivery"):
        snap["delivery"] = old["delivery"]
    if old and old.get("artifact") and not snap.get("artifact"):
        snap["artifact"] = old["artifact"]
    body = json.dumps(snap, indent=1, sort_keys=True, default=str) + "\n"
    path = out_dir / f"{snap['date']}.json"
    write_atomic(path, body, SNAPSHOT_MODE)
    if latest:
        newest = max((p.stem for p in out_dir.glob("20??-??-??.json")), default=snap["date"])
        if newest == snap["date"]:
            write_atomic(out_dir / "latest.json", body, SNAPSHOT_MODE)
    write_index(out_dir)
    return path


def write_index(out_dir: Path | None = None) -> None:
    out_dir = out_dir or OUT_DIR
    rows = []
    for p in sorted(out_dir.glob("20??-??-??.json")):
        try:
            s = json.loads(p.read_text())
        except (OSError, ValueError):
            continue
        rows.append({"date": s["date"], "hermes_input": s["totals"]["hermes_input"], "pm": s["pm"]["total"],
                     "candybar": s["scheduled"]["candybar_tokens"], "anomalies": len(s.get("analysis", {}).get("anomalies", [])),
                     "open_watch": sum(w["status"] != "resolved" for w in s.get("watch", [])),
                     "revision": s["basis"].get("revision"), "provisional": s["basis"].get("provisional"),
                     "complete": s["coverage"]["hermes"]["complete"],
                     "artifact": (s.get("artifact") or {}).get("entry_url"),
                     "emailed": bool((s.get("delivery") or {}).get("sent"))})
    write_atomic(out_dir / "index.json", json.dumps({"schema": SCHEMA, "days": rows}, indent=1) + "\n", SNAPSHOT_MODE)


# --- building --------------------------------------------------------------------------------------


def build(days: list[date], base: str, home: Path, with_sizes: bool, out_dir: Path | None = None,
          gateway_data: dict | None = None) -> list[dict]:
    """Snapshots for ``days`` (chronological, contiguous), each analysed against the history before it, watch list
    replayed. The pass lint is "as of now", so only the newest day takes today's; an older day keeps the lint its
    own run observed."""
    out_dir = out_dir or OUT_DIR
    days = sorted(days)
    wins = windows_for(days)
    t0 = time.time()
    facts = tc.hermes_days(home, wins)
    t_hermes = time.time() - t0
    candy = tc.candybar_days(base, wins, home)
    lint = tc.candybar_lint(base, home)
    gw = tc.gateway_days(wins, gateway_data)
    desks = tc.desk_index(home)
    receipts = tc.triage_receipts(wins)
    # one newest-first walk serves every day's allowance view
    allow_all = tc.allowance_days({w.label: datetime.fromtimestamp(w.end, timezone.utc) for w in wins})
    generated = datetime.now(timezone.utc)
    hist = history(days[0], 35, out_dir)
    sizes_all = None
    if with_sizes:      # one bounded px read per ticket for the whole run, not one per day
        # a sized run already carries its size; only tickets triaged without one need px
        refs = sorted({r["ticket"] for w in wins for r in facts[w.label].rows()
                       if r["workflow"] == "triage" and r["ticket"] and not r.get("size")})
        sizes_all = ticket_sizes(refs[-150:])
    built = []
    for d, w in zip(days, wins):
        f = facts[w.label]
        sizes = None
        if sizes_all is not None:
            refs = {r["ticket"] for r in f.rows() if r["workflow"] == "triage" and r["ticket"]}
            sizes = {k: v for k, v in sizes_all.items() if k in refs}
        allow = allow_all.get(w.label) or {"available": False, "reason": "not collected"}
        cov = {"candybar": {"errors": candy[w.label]["errors"][:5],
                            "uncovered_jobs": sum(not j["covered"] for j in candy[w.label]["jobs"]),
                            "note": "per-row history is the newest 500 runs; older days of busy rows are marked uncovered"},
               "gateway": {"available": gw[w.label].get("available"), "reason": gw[w.label].get("reason")},
               "allowance": {"available": allow.get("available"), "newest": allow.get("newest_observation"),
                             "missing": allow.get("missing"), "pages": allow.get("pages"), "truncated": allow.get("truncated")},
               "triage_receipts": {"available": (receipts.get(w.label) or {}).get("available"),
                                   "receipts": len((receipts.get(w.label) or {}).get("receipts") or [])},
               "ticket_sizes": "observed now via px (current, not historical)" if with_sizes else "not observed for this day",
               "collector_seconds": round(t_hermes, 1)}
        if d == days[-1]:
            day_lint = lint
        else:
            day_lint = ((load(d.isoformat(), out_dir) or {}).get("scheduled") or {}).get("lint") or []
        snap = snapshot(d, f, desks, candy[w.label], gw[w.label], allow, day_lint, sizes, generated, cov,
                        receipts.get(w.label))
        snap["analysis"] = analyse(snap, hist)
        prev = next((h for h in reversed(hist) if h["date"] < snap["date"]), None)
        snap["watch"] = update_watch((prev or {}).get("watch", []), snap["analysis"]["anomalies"], snap["date"],
                                     snap["analysis"]["eligible"])
        snap["actions"] = actions_for(snap, snap["analysis"])
        hist = [h for h in hist if h["date"] != snap["date"]] + [snap]
        built.append(snap)
    return built


def rebuild_span(day: date, out_dir: Path | None = None) -> list[date]:
    """The days one run rebuilds: ``day`` plus every earlier day still inside the correction window that is
    provisional or missing, as one contiguous span. A day that leaves the window gets one last, final rebuild
    (provisional false), so no day stays provisional forever and a missed run heals itself."""
    out_dir = out_dir or OUT_DIR
    span = [day]
    for back in range(1, CORRECTION_DAYS + 1):
        d = day - timedelta(days=back)
        old = load(d.isoformat(), out_dir)
        if old is None or (old.get("basis") or {}).get("provisional", True):
            span = [day - timedelta(days=k) for k in range(back, -1, -1)]
    return span


def sent_view(snap: dict) -> dict:
    """What a reader saw: the numbers a correction notice compares a rebuilt day against."""
    return {"revision": snap["basis"].get("revision"), "hermes_input": snap["totals"]["hermes_input"],
            "workflows": {w["key"]: w["input"] for w in snap["workflows"]}, "pm": snap["pm"]["total"]}


CORRECTION_TOTAL, CORRECTION_SHARE = 0.05, 0.05


def correction_of(snap: dict) -> dict | None:
    """How ``snap`` differs from what Jarad last saw of that day (its email, or a later correction notice)."""
    deliv = snap.get("delivery") or {}
    seen = deliv.get("seen_view") or deliv.get("sent_view")
    if not deliv.get("sent") or not seen:
        return None
    now_v = sent_view(snap)
    t0, t1 = seen["hermes_input"] or 0, now_v["hermes_input"] or 0
    changes = []
    if t0 and abs(t1 - t0) / t0 >= CORRECTION_TOTAL:
        changes.append(f"Hermes total {m(t0)} → {m(t1)}")
    for key in sorted(set(seen["workflows"]) | set(now_v["workflows"])):
        a = (seen["workflows"].get(key, 0) / t0) if t0 else 0
        b = (now_v["workflows"].get(key, 0) / t1) if t1 else 0
        if abs(b - a) >= CORRECTION_SHARE:
            changes.append(f"{tc.WORKFLOW_LABEL.get(key, key)} {a:.0%} → {b:.0%}")
    if not changes:
        return None
    return {"date": snap["date"], "from_revision": seen.get("revision"), "to_revision": now_v["revision"],
            "changes": changes, "view": now_v}


# --- delivery state (idempotency journal, outside git) ------------------------------------------------


class Journal:
    def __init__(self, root: Path | None = None):
        root = root or STATE_DIR
        self.root = root
        root.mkdir(parents=True, exist_ok=True)
        os.chmod(root, 0o700)
        self.path = root / "deliveries.json"
        self.lock_path = root / "deliveries.lock"

    def __enter__(self):
        self._fh = os.fdopen(os.open(self.lock_path, os.O_WRONLY | os.O_CREAT, 0o600), "w")
        os.chmod(self.lock_path, 0o600)
        fcntl.flock(self._fh, fcntl.LOCK_EX)
        try:
            self.data = json.loads(self.path.read_text())
        except (OSError, ValueError):
            self.data = {}
        return self

    def save(self):
        write_atomic(self.path, json.dumps(self.data, indent=1, sort_keys=True) + "\n", 0o600)

    def __exit__(self, *exc):
        fcntl.flock(self._fh, fcntl.LOCK_UN)
        self._fh.close()


def write_result(ok: bool, message: str) -> None:
    path = os.environ.get("CANDYBAR_RESULT_FILE")
    if path:
        try:
            Path(path).write_text(json.dumps({"status": "success" if ok else "fail", "message": message[:500],
                                              "metrics": {"token_spend": 0}}))
        except OSError:
            pass


# --- CLI -------------------------------------------------------------------------------------------


def cmd_backfill(args) -> int:
    end = date.fromisoformat(args.date) if args.date else tc.latest_closed_day()
    days = [end - timedelta(days=i) for i in range(args.days - 1, -1, -1)]
    snaps = build(days, args.base, args.hermes_home, with_sizes=False)
    for s in snaps:
        save(s)
    print(f"backfilled {len(snaps)} day(s) {days[0]}..{days[-1]} into {OUT_DIR}")
    return 0


def cmd_run(args) -> int:
    from candybar import token_delivery as td
    from candybar import token_render as tr
    day = date.fromisoformat(args.date) if args.date else tc.latest_closed_day()
    span = rebuild_span(day) if not args.only_day else [day]
    try:
        snaps = build(span, args.base, args.hermes_home, with_sizes=not args.no_sizes)
    except Exception as exc:  # noqa: BLE001 - the scheduler needs one honest failure line
        write_result(False, f"token-cost {day}: build failed: {type(exc).__name__}: {exc}")
        raise
    for s in snaps:
        save(s)                       # keeps each day's delivery/artifact record, bumps its revision
    snap = snaps[-1]
    older = snaps[:-1]
    msg = [f"token-cost {day}: {m(snap['totals']['hermes_input'])} Hermes tokens, {len(snap['analysis']['anomalies'])} anomalies, "
           f"{len(snap['actions'])} actions"]
    if older:
        finals = [s["date"] for s in older if not s["basis"]["provisional"]]
        msg.append(f"rebuilt {len(older)} earlier day(s) {older[0]['date']}..{older[-1]['date']}"
                   + (f" ({', '.join(finals)} now final)" if finals else ""))
    ok = True
    if args.send:
        pre = td.preflight()
        msg.append("send path " + ("ok" if pre["ok"] else "FAILED") + f": {pre['detail']}")
        ok = ok and pre["ok"]
        # a day whose email failed or is uncertain is retried here, once per run, before today's
        for s in older:
            state = td.delivery_state(s["date"], args.to)
            if state and state.get("state") != "sent":
                line_s, ok_s = deliver(s, args, td, tr, corrections=[])
                msg.append(f"retry {s['date']}: {line_s}")
                ok = ok and ok_s
    snap["corrections"] = [c for c in (correction_of(s) for s in older) if c]
    line_d, ok_d = deliver(snap, args, td, tr, corrections=snap["corrections"], wait_s=args.wait_journal)
    msg.append(line_d)
    ok = ok and ok_d
    delivered = (snap.get("delivery") or {})
    if args.send and delivered.get("sent") and delivered.get("state") == "sent" and not delivered.get("repeat"):
        for c in snap["corrections"]:          # Jarad has now seen the corrected numbers of that day
            s = load(c["date"])
            if s and s.get("delivery"):
                s["delivery"]["seen_view"] = c["view"]
                save(s, bump=False)
    line = "; ".join(msg)
    print(line)
    write_result(ok, line)
    log_run(day, ok, line)
    return 0 if ok else 1


def log_run(day: date, ok: bool, line: str, root: Path | None = None, keep: int = 120) -> None:
    """One line per run (what Candybar's history does not keep: the result message), newest last, bounded."""
    root = root or STATE_DIR
    try:
        root.mkdir(parents=True, exist_ok=True)
        path = root / "runs.jsonl"
        lines = path.read_text().splitlines()[-(keep - 1):] if path.exists() else []
        lines.append(json.dumps({"at": iso(time.time()), "day": day.isoformat(), "ok": ok,
                                 "invocation": os.environ.get("CANDYBAR_INVOCATION_ID"), "line": line[:2000]}))
        write_atomic(path, "\n".join(lines) + "\n", 0o600)
    except OSError:
        pass


def deliver(snap: dict, args, td, tr, corrections: list[dict], wait_s: int = 0) -> tuple[str, bool]:
    """Render, publish and (with --send) mail one day. Returns (status line, ok); records land on the snapshot."""
    day = date.fromisoformat(snap["date"])
    hist = history(day + timedelta(days=1), 35)
    snap["dev_journal"] = td.dev_journal_link(day, wait_s=wait_s)
    snap["corrections"] = corrections
    work = Path(tempfile.mkdtemp(prefix="token-cost-"))
    bundle = tr.render_all(snap, hist, work)
    out, ok = [], True
    if not args.no_publish:
        receipt = td.publish(work / "site", day)
        snap["artifact"] = receipt
        ok = ok and bool(receipt.get("ok"))
        out.append(f"artifact {receipt.get('entry_url')}" if receipt.get("ok") else f"artifact failed {receipt.get('error')}")
    if args.send:
        if not (snap.get("artifact") or {}).get("ok") and not args.allow_no_artifact:
            out.append("not sent: no verified artifact link")
            save(snap, bump=False)
            return "; ".join(out), False
        result = td.send(snap, bundle, to=args.to, force=args.force_send, view=sent_view(snap))
        if result.get("repeat"):
            snap["delivery"] = {**(snap.get("delivery") or {}), "sent": True, "state": "sent",
                                "last_checked": iso(time.time())}
            out.append(f"email already sent ({result.get('id')}); not sent again")
        else:
            snap["delivery"] = result
            out.append(f"email {result.get('state')} {result.get('id') or result.get('detail', '')}".strip())
            ok = ok and bool(result.get("sent"))
            if result.get("sent") and result.get("state") == "sent":
                rb = td.readback(snap, to=args.to)
                snap["delivery"]["readback"] = rb
                out.append(f"gmail readback {'ok' if rb.get('ok') else 'FAILED'}")
                ok = ok and bool(rb.get("ok"))
    save(snap, bump=False)
    return "; ".join(out), ok


def cmd_show(args) -> int:
    day = args.date or (json.loads((OUT_DIR / "latest.json").read_text())["date"])
    s = load(day)
    if not s:
        print(f"no snapshot for {day}")
        return 1
    from candybar import token_render as tr
    print(tr.text_summary(s))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="candybar.token_daily", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("run", "backfill", "show"):
        p = sub.add_parser(name)
        p.add_argument("--date", help="report day label YYYY-MM-DD (default: the day that just closed at 06:00 ET)")
        p.add_argument("--base", default=os.environ.get("CANDYBAR_API_URL", tc.DEFAULT_BASE))
        p.add_argument("--hermes-home", type=Path, default=tc.HERMES_HOME)
        if name == "backfill":
            p.add_argument("--days", type=int, default=30)
        if name == "run":
            p.add_argument("--send", action="store_true", help="email the report (once per day and recipient)")
            p.add_argument("--to", default=os.environ.get("TOKEN_COST_TO", "jaradd@gmail.com"))
            p.add_argument("--no-publish", action="store_true")
            p.add_argument("--no-sizes", action="store_true")
            p.add_argument("--only-day", action="store_true",
                           help="rebuild only --date, not the provisional days before it (default: the whole correction span)")
            p.add_argument("--force-send", action="store_true", help="send again even if the journal says it went")
            p.add_argument("--allow-no-artifact", action="store_true")
            p.add_argument("--wait-journal", type=int, default=int(os.environ.get("TOKEN_COST_WAIT_JOURNAL", "1200")),
                           help="seconds to wait for that day's Dev Journal before sending without it")
    args = ap.parse_args(argv)
    return {"run": cmd_run, "backfill": cmd_backfill, "show": cmd_show}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
