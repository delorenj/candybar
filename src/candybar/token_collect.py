"""One read-only collector for every token rollup: the weekly sweep and the daily cost report share it.

No LLM runs here. Sources, all read-only:

  * every Hermes profile's ``state.db`` (sessions, their parent links, assistant-message timestamps);
  * the Hermes agents registry (which profile is a PM desk, a director or a named specialist);
  * the Candybar registry and each row's invocation history (``tokenSpend`` per run);
  * the AutomaticAI gateway's hourly usage log by consumer, through ``tokies`` (requests + output);
  * Candystore's ``bloodbank.llm.allowance.observed`` facts (provider-reported allowance use).

Attribution by request time
---------------------------
``sessions`` keeps cumulative token counters, not per-call usage, and ``messages.token_count`` is empty.
What the database does timestamp is every API response: one ``assistant`` message per call
(``api_call_count`` matches the assistant-message count). So a session's recorded tokens are spread
evenly over its calls, each placed at its own timestamp. A day gets ``tokens x calls-in-day / calls``.
That is an estimate: real calls late in a session carry more context than early ones, and a session
still running keeps moving its own average. It is exact for any session whose calls all fall inside one
day, which is most of them. ``ATTRIBUTION`` carries this text into every report.

Token unit: ``input`` = input + cache-read + cache-write (what the sweep has always called tokens);
``output`` is kept separately. Reasoning tokens are not added: they are part of output upstream.
"""
from __future__ import annotations

import bisect
import glob
import importlib.util
import json
import os
import re
import sqlite3
import subprocess
import urllib.parse
import urllib.request
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

HERMES_HOME = Path.home() / ".hermes"
DEFAULT_BASE = "http://127.0.0.1:8700"
CANDYSTORE = os.environ.get("CANDYSTORE_URL", "http://127.0.0.1:8683")
WINDOW_MODULE_DEFAULT = Path.home() / ".agents/skills/delonet-daily-report/scripts/report_window.py"
WINDOW_CONTRACT = 1

ATTRIBUTION = ("request-time estimate: each Hermes session's recorded tokens are spread evenly over its API calls "
               "(assistant messages), each placed at its own timestamp. Exact for sessions whose calls all fall in "
               "the day; approximate for sessions that span days (their later, larger-context calls are under-weighted).")

# "local" and "desktop" are a person typing into a local Hermes session (pane or desktop app): chat too.
INTERACTIVE = {"telegram", "cli", "discord", "slack", "whatsapp", "signal", "api_server", "webhook", "matrix",
               "email", "sms", "homeassistant", "mattermost", "tui", "acp", "dingtalk", "feishu", "wecom",
               "local", "desktop"}
WORKFLOWS = ["scheduled", "triage", "dispatch", "review", "voice-memo", "ci-failure", "coordination", "owner-directive",
             "bloodbank-other", "crank", "oneshot-pass", "tool-pass", "interactive", "unlinked-subagent", "other"]
WORKFLOW_LABEL = {
    "scheduled": "Scheduled (Hermes cron)",
    "triage": "Triage (bloodbank + sized runner)",
    "dispatch": "Dispatch / implementation",
    "review": "Review turns (Krebs tick)",
    "voice-memo": "Voice memo intake",
    "ci-failure": "CI failure follow-ups",
    "coordination": "Cross-desk coordination / intake",
    "owner-directive": "Owner directives (relayed)",
    "bloodbank-other": "Other bloodbank events",
    "crank": "Crank officers",
    "oneshot-pass": "Oneshot passes",
    "tool-pass": "Scripted passes (source tool)",
    "interactive": "Interactive chat",
    "unlinked-subagent": "Subagents, parent not found",
    "other": "Other sources",
}
# The two buckets that hold spend no named workflow claims. The report lists their top first-message
# signatures so a new workflow shows up by name instead of hiding in "other".
UNCLASSIFIED = ("bloodbank-other", "other")
# A Plane project identifier may start with a digit (33GOD-167); it needs at least one letter.
_KEY = r"(?=[A-Z0-9]*[A-Z])[A-Z0-9]{2,12}-\d{1,6}"
TICKET = re.compile(rf"\b({_KEY})\b")
# "Groom the ticket that was just created ..." is the same intake pass under its name before 2026-11-14.
TRIAGE_HEAD = re.compile(rf"^(?:Triage the ticket that just entered \S+|Groom the ticket that was just created) "
                         rf"on the \S+ board: ({_KEY})")
# Since 2026-12-09 krebs runs triage as a sized, capped Hermes one-shot (krebs/tick/triage-runner.mjs,
# triage-policy.mjs): source "oneshot" ("tool" for the first runs that morning), first message
# "Triage the ticket <KEY> at size <S> (policy triage-policy.v1 <digest>, run <nonce>)". Same workflow, new path.
SIZES = ("XS", "S", "M", "L", "XL", "XXL")
SIZED_TRIAGE_HEAD = re.compile(rf"^Triage the ticket ({_KEY}) at size ({'|'.join(sorted(SIZES, key=len, reverse=True))})\b")


def triage_receipts_path() -> Path:
    """Every sized run appends one receipt here (size, outcome, per-run tokens, session ids, over_budget).
    Resolved at call time, the runner's own rule: $TRIAGE_STATE_DIR, else $XDG_STATE_HOME/triage."""
    base = os.environ.get("TRIAGE_STATE_DIR") or Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "triage"
    return Path(base) / "receipts.jsonl"
DISPATCH_HEAD = re.compile(rf"^({_KEY}) [—-]")
# The dispatch phrase follows the ticket's full title, so it can sit well past 200 characters
# (seen at 288 on 2026-12-08: HEYMA-18). FIRST_USER_CHARS is how much of the first message is read.
FIRST_USER_CHARS = 1000
CRANK = re.compile(r"crank (attention )?officer", re.I)
TITLE_STAMP = re.compile(r"\s*·\s*\w{3} \d{2} \d{2}:\d{2}\s*$")
# Signatures read off 2026-11-07..12-08 "other bloodbank" spend (first user message, anchored at its start).
CI_FAILURE_HEAD = re.compile(r"^(?:The nightly test suite failed|The (?:CI|build|test) (?:run |job )?failed|CI failed)")
COORDINATION_HEAD = re.compile(
    r"^(?:Coordination request|Work request from|Cross-project intake|Authori[sz]ed bounded ordinary owner-PM intake"
    r"|Owner-scoped intake referral|Urgent provider-owner intake|\S+ PM coordinating"
    r"|{k} owner-boundary recovery coordination)".format(k=_KEY))
# Looser, checked last and only on bloodbank messages nothing above claimed: desk-to-desk interface work and
# a director's request to a desk ("Marge Simpson (Director of HR) ...") read as coordination too.
COORDINATION_WORDS = re.compile(r"\b(?:coordinat\w*|interface[- ](?:agreement|proposal)|cross-project|intake)\b"
                                r"|^[A-Z][\w-]+(?: [A-Z][\w-]+)? \((?:Director|Head) of", re.I)
OWNER_HEAD = re.compile(r"^(?:Operator Jarad|Jarad (?:wants|asked|explicitly)|OWNER CORRECTION|Owner[- ]authori[sz]"
                        r"|Owner authorization|Owner-approved|PRIORITY IMPLEMENTATION ORDER)")
_SIG_REF = re.compile(_KEY)
_SIG_NUM = re.compile(r"\d+")


def tokens_expr(alias: str = "s") -> str:
    """The input-side token sum the sweep has always reported (input + cache read + cache write)."""
    return (f"coalesce({alias}.input_tokens,0)+coalesce({alias}.cache_read_tokens,0)"
            f"+coalesce({alias}.cache_write_tokens,0)")


# --- the shared report day ------------------------------------------------------------------------


def window_module():
    """The ONE report-day helper (delonet-daily-report/scripts/report_window.py), loaded from the installed
    skill. ``DDR_WINDOW_MODULE`` overrides the path (tests). Fails closed: no silent vendored copy."""
    path = Path(os.environ.get("DDR_WINDOW_MODULE") or WINDOW_MODULE_DEFAULT).expanduser()
    spec = importlib.util.spec_from_file_location("ddr_report_window", path)
    if spec is None or spec.loader is None or not path.is_file():
        raise RuntimeError(f"report-day helper not found at {path} (install the delonet-daily-report skill)")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    if getattr(mod, "WINDOW_CONTRACT_VERSION", None) != WINDOW_CONTRACT:
        raise RuntimeError(f"report-day helper at {path} speaks contract "
                           f"{getattr(mod, 'WINDOW_CONTRACT_VERSION', None)}, expected {WINDOW_CONTRACT}")
    return mod


def report_window(day: date, tz: str = "America/New_York") -> tuple[datetime, datetime]:
    return window_module().window_for_date(day, tz, 6)


def latest_closed_day(now: datetime | None = None, tz: str = "America/New_York") -> date:
    return window_module().latest_closed_date(now or datetime.now(timezone.utc), tz, 6)


# --- desks ----------------------------------------------------------------------------------------


def profile_dbs(home: Path) -> dict[str, Path]:
    dbs = {Path(p).parent.name: Path(p) for p in sorted(glob.glob(str(home / "profiles/*/state.db")))}
    if (home / "state.db").exists():
        dbs.setdefault("default", home / "state.db")
    return dbs


def desk_index(home: Path) -> dict[str, dict]:
    """profile -> {class: pm|director|specialist, role, project}. The registry first, the name second."""
    out: dict[str, dict] = {}
    try:
        import yaml
        agents = (yaml.safe_load((home / "agents-registry.yaml").read_text()) or {}).get("agents") or {}
    except (OSError, ValueError, ImportError, AttributeError):
        agents = {}
    for name, a in agents.items():
        if not isinstance(a, dict):
            continue
        prof = a.get("profile_name") or name
        role = str(a.get("role") or "")
        proj = Path(a["project_path"]).name.lower() if a.get("project_path") else None
        out[prof] = {"role": role, "class": desk_class(prof, role), "project": proj or project_of(prof)}
    return out


def desk_class(profile: str, role: str = "") -> str:
    if role == "pm" or profile.endswith("-pm"):
        return "pm"
    if "director" in role or profile.endswith("-director"):
        return "director"
    return "specialist"


def project_of(profile: str) -> str:
    return profile.removesuffix("-pm").removesuffix("-director")


def desk(desks: dict[str, dict], profile: str) -> dict:
    return desks.get(profile) or {"role": "", "class": desk_class(profile), "project": project_of(profile)}


# --- session classification ------------------------------------------------------------------------


def bloodbank_kind(first_user: str) -> str:
    head = (first_user or "")[:200]
    if head.startswith(("Triage the ticket", "Groom the ticket that was just created")):
        return "triage"
    if "has just dispatched it to you" in head or "Krebs has just dispatched" in head:
        return "dispatch"
    # A long ticket title pushes the phrase past 200 characters; then only a ticket-anchored message counts.
    if DISPATCH_HEAD.match(head) and "has just dispatched it to you" in (first_user or "")[:FIRST_USER_CHARS]:
        return "dispatch"
    if "fresh thread on purpose" in head:
        return "fresh-thread-retry"
    if head.startswith("[coordinator"):
        return "coordinator-intake"
    # Two workflows the data shows inside "other" (2026-11-07..12-08: ~0.69B and ~0.40B tokens incl. subagents).
    if head.startswith("Review turn from krebs tick"):
        return "review"
    if head.startswith("[Voice memo transcript"):
        return "voice-memo"
    # And three more (2026-11-07..12-08): CI-failure events, desk-to-desk coordination, relayed owner directives.
    if CI_FAILURE_HEAD.match(head):
        return "ci-failure"
    if COORDINATION_HEAD.match(head):
        return "coordination"
    if OWNER_HEAD.match(head):
        return "owner-directive"
    if COORDINATION_WORDS.search(head[:100]):
        return "coordination"
    return "other"


def signature(first_user: str) -> str:
    """A short, stable, aggregate name for a first message: its first 6 words, ticket keys and numbers masked.

    Never a body: it exists so unclassified spend can be named and given its own workflow."""
    head = " ".join((first_user or "").split())[:80]
    if not head:
        return "(no user message)"
    head = _SIG_NUM.sub("N", _SIG_REF.sub("REF", head))
    return " ".join(head.split()[:6])[:56]


def ticket_ref(first_user: str) -> str | None:
    """The ticket a triage or dispatch session is about, from an anchored first-message signature only."""
    head = (first_user or "")[:300]
    m = SIZED_TRIAGE_HEAD.match(head) or TRIAGE_HEAD.match(head) or DISPATCH_HEAD.match(head)
    return m.group(1) if m else None


def triage_size(first_user: str) -> str | None:
    """The t-shirt size a sized triage run was executed at (from its first message), else None."""
    m = SIZED_TRIAGE_HEAD.match((first_user or "")[:120])
    return m.group(2) if m else None


def triage_path(source: str) -> str:
    """Which triage path a triage session took: the legacy bloodbank event or the sized runner."""
    return "bloodbank" if source == "bloodbank" else "sized"


def workflow(source: str, first_user: str) -> str:
    if source == "cron":
        return "scheduled"
    # The sized triage runner is triage whatever source launched it (oneshot now, tool on 2026-12-09 morning).
    if SIZED_TRIAGE_HEAD.match((first_user or "")[:120]):
        return "triage"
    if source == "bloodbank":
        kind = bloodbank_kind(first_user)
        return {"triage": "triage", "dispatch": "dispatch", "fresh-thread-retry": "dispatch",
                "review": "review", "voice-memo": "voice-memo", "ci-failure": "ci-failure",
                "coordination": "coordination", "coordinator-intake": "coordination",
                "owner-directive": "owner-directive"}.get(kind, "bloodbank-other")
    if source == "oneshot":
        return "crank" if CRANK.search((first_user or "")[:200]) else "oneshot-pass"
    if source == "tool":
        # a script or tool launched the session with a pass contract (gruvato-pm's continuous loop, QA reviewers)
        return "tool-pass"
    if source in INTERACTIVE:
        return "interactive"
    if source == "subagent":
        return "unlinked-subagent"
    return "other"


# --- Hermes facts, by request time ------------------------------------------------------------------


@dataclass
class Window:
    label: str          # the report day, YYYY-MM-DD
    start: float        # epoch seconds, inclusive
    end: float          # epoch seconds, exclusive


@dataclass
class DayFacts:
    """Everything one report day needs from state.db, aggregated (never a prompt or a transcript)."""
    facts: dict = field(default_factory=lambda: defaultdict(lambda: [0.0, 0.0, 0, set()]))
    aux: dict = field(default_factory=lambda: defaultdict(lambda: [0, 0, 0]))
    # (workflow, source, signature) -> [input, root sessions] for the UNCLASSIFIED workflows only
    sigs: dict = field(default_factory=lambda: defaultdict(lambda: [0.0, set()]))
    preamble: list = field(default_factory=list)
    spanning: list = field(default_factory=lambda: [0, 0.0])   # sessions crossing a boundary, their tokens here
    errors: list = field(default_factory=list)

    def rows(self) -> list[dict]:
        keys = ("profile", "workflow", "source", "child", "ticket", "trigger", "size")
        out = []
        for k, (i, o, c, s) in self.facts.items():
            row = dict(zip(keys, k))
            row.update({"input": int(round(i)), "output": int(round(o)), "calls": c, "sessions": len(s)})
            if row["input"] or row["output"] or c:
                out.append(row)
        return sorted(out, key=lambda r: -r["input"])


def _connect(db: Path) -> sqlite3.Connection:
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=10)
    con.execute("pragma busy_timeout=10000")
    return con


def _roots(sessions: dict[str, tuple]) -> dict[str, str]:
    """session id -> root session id, following parent_session_id with depth and cycle guards."""
    root: dict[str, str] = {}
    for sid in sessions:
        seen, cur = [sid], sid
        while True:
            parent = sessions[cur][0]
            if not parent or parent not in sessions or parent in seen or len(seen) > 32:
                break
            seen.append(parent)
            cur = parent
        for s in seen:
            root.setdefault(s, cur)
    return root


def hermes_days(home: Path, windows: list[Window]) -> dict[str, DayFacts]:
    """One indexed pass per profile db over the whole span of ``windows``; facts bucketed per window."""
    out = {w.label: DayFacts() for w in windows}
    if not windows:
        return out
    lo, hi = min(w.start for w in windows), max(w.end for w in windows)
    starts = [w.start for w in sorted(windows, key=lambda w: w.start)]
    ordered = sorted(windows, key=lambda w: w.start)
    for profile, db in profile_dbs(home).items():
        try:
            _profile_pass(profile, db, lo, hi, ordered, starts, out)
        except sqlite3.Error as exc:
            for f in out.values():
                f.errors.append(f"{profile}: {type(exc).__name__}: {str(exc)[:120]}")
    return out


def _profile_pass(profile, db, lo, hi, ordered, starts, out) -> None:
    con = _connect(db)
    try:
        sessions = {r[0]: r[1:] for r in con.execute(
            f"""select id, parent_session_id, source, started_at,
                       max(coalesce(last_activity_at, started_at), coalesce(ended_at, started_at)),
                       {tokens_expr()}, coalesce(output_tokens,0), coalesce(api_call_count,0), title from sessions s""")}
        cands = [sid for sid, r in sessions.items() if (r[4] or r[5]) and r[2] < hi and r[3] >= lo]
        if not cands:
            return
        root = _roots(sessions)
        first: dict[str, str] = {}
        for rid in {root[s] for s in cands}:
            if sessions[rid][1] in {"bloodbank", "oneshot", "subagent", "tool"} or workflow(sessions[rid][1], "") == "other":
                row = con.execute("select substr(content,1,?) from messages where session_id=? and role='user' "
                                  "order by id limit 1", (FIRST_USER_CHARS, rid)).fetchone()
                first[rid] = (row[0] if row else "") or ""
        stamps: dict[str, list[float]] = defaultdict(list)
        for i in range(0, len(cands), 400):
            chunk = cands[i:i + 400]
            q = f"select session_id, timestamp from messages where role='assistant' and session_id in ({','.join('?' * len(chunk))})"
            for sid, ts in con.execute(q, chunk):
                stamps[sid].append(ts)
        aux = con.execute(
            """select u.task, coalesce(u.input_tokens,0)+coalesce(u.cache_read_tokens,0)+coalesce(u.cache_write_tokens,0),
                      coalesce(u.output_tokens,0), coalesce(u.api_call_count,0), u.last_seen
                 from session_model_usage u where u.task != '' and u.last_seen >= ? and u.last_seen < ?""",
            (lo, hi)).fetchall()
    finally:
        con.close()
    for task, i, o, c, seen in aux:
        k = bisect.bisect_right(starts, seen) - 1
        if 0 <= k < len(ordered) and seen < ordered[k].end:
            a = out[ordered[k].label].aux[(profile, task)]
            a[0] += i; a[1] += o; a[2] += c
    for sid in cands:
        parent, source, started, last, tin, tout, calls, title = sessions[sid]
        rid = root[sid]
        rsource = sessions[rid][1]
        fu = first.get(rid, "")
        wf = workflow(rsource, fu)
        ticket = ticket_ref(fu) if wf in {"triage", "dispatch"} else None
        size = triage_size(fu) if wf == "triage" else None
        trigger = (TITLE_STAMP.sub("", sessions[rid][7] or "") or "?") if wf == "scheduled" else None
        child = sid != rid
        ts = sorted(stamps.get(sid) or [last])
        n_all = len(ts)
        for w in ordered:
            n = bisect.bisect_left(ts, w.end) - bisect.bisect_left(ts, w.start)
            if not n:
                continue
            share = n / n_all
            day = out[w.label]
            f = day.facts[(profile, wf, rsource, child, ticket, trigger, size)]
            f[0] += tin * share; f[1] += tout * share; f[2] += n; f[3].add(sid)
            if wf in UNCLASSIFIED:
                g = day.sigs[(wf, rsource, signature(fu))]
                g[0] += tin * share; g[1].add(f"{profile}/{rid}")
            if n < n_all:
                day.spanning[0] += 1; day.spanning[1] += tin * share
            elif 1 <= calls <= 2 and tin:
                day.preamble.append(tin // calls)


# --- sized triage receipts ---------------------------------------------------------------------------


def triage_receipts(windows: list[Window], path: Path | None = None) -> dict[str, dict]:
    """Per window: the sized triage runner's own receipts (one line per ticket run), aggregated by size.

    An overlapping ledger, never added to Hermes totals: the runner counts input + cache + output of the run's
    sessions (auxiliary calls included), the report's unit is input side. ``matched`` is how many receipt
    sessions the state.db facts also saw, the reconciliation between the two."""
    path = path or triage_receipts_path()
    out = {w.label: {"available": path.is_file(), "receipts": []} for w in windows}
    if not path.is_file():
        for r in out.values():
            r["reason"] = f"no receipts file at {path}"
        return out
    ordered = sorted(windows, key=lambda w: w.start)
    starts = [w.start for w in ordered]
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as exc:
        for r in out.values():
            r.update(available=False, reason=f"{type(exc).__name__}: {exc}")
        return out
    for line in lines:
        try:
            rec = json.loads(line)
            ts = datetime.fromisoformat(str(rec["ts"]).replace("Z", "+00:00")).timestamp()
        except (ValueError, KeyError, TypeError):
            continue                       # a torn line is not an observation
        if rec.get("dry_run"):
            continue
        k = bisect.bisect_right(starts, ts) - 1
        if not (0 <= k < len(ordered) and ts < ordered[k].end):
            continue
        runs = [r for r in rec.get("runs") or [] if isinstance(r, dict)]
        tok = [r.get("tokens") or {} for r in runs]
        out[ordered[k].label]["receipts"].append({
            "ticket": rec.get("key"), "profile": rec.get("profile"), "size": rec.get("size") or (runs[-1].get("size") if runs else None),
            "mode": rec.get("mode"), "outcome": rec.get("outcome") or "unknown", "error_code": rec.get("error_code"),
            "runs": len(runs), "input": sum(int(t.get("input_side") or 0) for t in tok),
            "output": sum(int(t.get("output") or 0) for t in tok),
            "total": int(rec.get("tokens_total") or sum(int(t.get("total") or 0) for t in tok)),
            "calls": int(rec.get("calls_total") or sum(int(t.get("calls") or 0) for t in tok)),
            "budget": max((int(r.get("token_budget") or 0) for r in runs), default=0) or None,
            "over_budget": any(r.get("over_budget") for r in runs) or rec.get("error_code") == "token_budget",
            "sessions": [r["session_id"] for r in runs if r.get("session_id")]})
    return out


# --- Candybar --------------------------------------------------------------------------------------


def _get(base: str, route: str, timeout: float = 15):
    with urllib.request.urlopen(base.rstrip("/") + route, timeout=timeout) as r:
        return json.loads(r.read(8_000_001))


def candybar_days(base: str, windows: list[Window], home: Path = HERMES_HOME, rows: list[dict] | None = None) -> dict:
    """Per window: each Candybar row's runs, reported tokens and coverage. Plus the pass lint (gates)."""
    from candybar import agent_pass_lint as lint
    result = {w.label: {"jobs": [], "errors": []} for w in windows}
    try:
        rows = lint.collect_rows(base) if rows is None else rows
    except OSError as exc:
        for r in result.values():
            r["errors"].append(f"registry unreachable: {exc}")
        return result
    for row in rows:
        if not row.get("id") or row.get("archived"):
            continue
        try:
            runs = _get(base, f"/candybars/{row['id']}/invocations?limit=500").get("invocations", [])
        except (OSError, ValueError) as exc:
            for r in result.values():
                r["errors"].append(f"{row.get('name')}: {exc}")
            continue
        runner = row.get("runner") or {}
        agentic = (runner.get("kind") == "hermes") or (runner.get("kind") == "exec" and lint.agent_invocation(runner.get("argv") or []))
        stamps = [(datetime.fromisoformat(r["startedAt"]).timestamp(), r) for r in runs if r.get("startedAt")]
        oldest = min((s for s, _ in stamps), default=None)
        for w in windows:
            day = [r for s, r in stamps if w.start <= s < w.end]
            if not day and not agentic:
                continue
            tokens = [r.get("tokenSpend") or 0 for r in day]
            covered = not (len(runs) >= 500 and oldest is not None and oldest > w.start)
            result[w.label]["jobs"].append({
                "name": row["name"], "enabled": bool(row.get("enabled")), "kind": runner.get("kind"),
                "schedule": row.get("schedule"), "agentic": bool(agentic), "runs": len(day),
                "token_runs": sum(t > 0 for t in tokens), "tokens": sum(tokens),
                "failed": sum(r.get("result") == "fail" for r in day), "covered": covered,
                "metered": "reported" if any(tokens) else ("unmetered" if agentic and day else "none"),
            })
    for r in result.values():
        r["jobs"].sort(key=lambda j: (-j["tokens"], -j["runs"], j["name"]))
    return result


def candybar_lint(base: str, home: Path = HERMES_HOME, rows: list[dict] | None = None) -> list[dict]:
    """The weekly sweep's gate lint (ungated-llm-pass, fat-toolset ...), as of now."""
    from candybar import agent_pass_lint as lint
    try:
        rows = lint.collect_rows(base) if rows is None else rows
        return lint.lint(rows, home, lint.workforce_query_files(Path.home() / ".agents/workforce"), {})["findings"]
    except (OSError, ValueError, KeyError) as exc:
        return [{"rule": "lint-unavailable", "candybar": "-", "severity": "info", "detail": str(exc)[:160]}]


# --- gateway ------------------------------------------------------------------------------------------


def tokies_json(*args: str, timeout: float = 90) -> dict:
    out = subprocess.run(["tokies", *args, "--json"], capture_output=True, text=True, timeout=timeout, check=True).stdout
    return json.loads(out)["data"]


def gateway_ledger(days: int, timeout: float = 90) -> dict:
    """The gateway's own 7-day ledger by consumer (token name): requests and output tokens only."""
    rng = "7d" if days >= 7 else "24h"
    try:
        data = tokies_json("trends", "--range", rng, "--by", "consumer", timeout=timeout)
        consumers = sorted(data.get("consumers") or [], key=lambda c: -(c.get("requests") or 0))
        total = sum(c.get("requests") or 0 for c in consumers) or 1
        return {"range": rng, "truncated": bool(data.get("truncated")),
                "consumers": [{"name": c["name"], "requests": c.get("requests") or 0,
                               "output_tokens": c.get("output_tokens") or 0,
                               "errors": (c.get("outcomes") or {}).get("error", 0),
                               "share": round((c.get("requests") or 0) / total, 3),
                               "cost_usd": round(c.get("upstream_cost_usd") or 0, 2)} for c in consumers[:15]],
                "accounts": [{"account": a["account"], "tokens": a.get("tokens") or 0, "share": a.get("share")}
                             for a in (data.get("token_share") or [])[:8]]}
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as exc:
        return {"error": f"{type(exc).__name__}: {str(exc)[:120]}"}


def consumer_label(name: str) -> str:
    """aai:hermes-penny:179... -> hermes-penny; a bare name stays."""
    parts = name.split(":")
    if len(parts) >= 2 and parts[0] == "aai":
        return parts[1]
    return name


def gateway_days(windows: list[Window], data: dict | None = None) -> dict:
    """Per window: requests and output tokens per gateway consumer, from the hourly usage log (7 days kept)."""
    try:
        data = data if data is not None else tokies_json("trends", "--range", "7d", "--by", "consumer", "--bucket", "1h")
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as exc:
        return {w.label: {"available": False, "reason": f"tokies: {type(exc).__name__}: {str(exc)[:100]}"} for w in windows}
    since = datetime.fromisoformat(data["covered_from"].replace("Z", "+00:00")).timestamp()
    until = datetime.fromisoformat(data["until"].replace("Z", "+00:00")).timestamp()
    step = data.get("bucket_s") or 3600
    asof = datetime.fromisoformat(data["as_of"].replace("Z", "+00:00")).timestamp()
    t0 = datetime.fromisoformat(data["since"].replace("Z", "+00:00")).timestamp()
    out = {}
    for w in windows:
        if w.start < since or w.end > min(until, asof + step):
            out[w.label] = {"available": False, "reason": "outside the gateway's 7-day hourly log"}
            continue
        lo, hi = int((w.start - t0) // step), int((w.end - t0) // step)
        consumers = []
        for s in data.get("series") or []:
            req = sum((s.get("requests") or [])[lo:hi])
            outp = sum((s.get("output_tokens") or [])[lo:hi])
            if req or outp:
                consumers.append({"name": consumer_label(s["key"]) if s["key"] != "(other)" else "(other consumers)",
                                  "key": s["key"], "requests": req, "output_tokens": outp})
        consumers.sort(key=lambda c: -c["requests"])
        out[w.label] = {"available": True, "truncated": bool(data.get("truncated")), "consumers": consumers,
                        "requests": sum(c["requests"] for c in consumers),
                        "output_tokens": sum(c["output_tokens"] for c in consumers),
                        "note": "requests and output tokens only: the gateway keeps input tokens per account, not per consumer"}
    return out


# --- allowance --------------------------------------------------------------------------------------


# account id -> (plan family, label). Jarad's pools: Codex, Claude, Kimi; the rest is context.
POOLS = {"openai-personal": ("Codex", "Codex (OpenAI personal)"), "claude-personal": ("Claude", "Claude personal"),
         "claude-intelliforia": ("Claude", "Claude Intelliforia"), "claude-damien": ("Claude", "Claude Damien"),
         "kimi-personal": ("Kimi", "Kimi"), "openrouter-free": ("OpenRouter", "OpenRouter free")}
PROVIDER_FAMILY = {"openai": "Codex", "anthropic": "Claude", "moonshot": "Kimi", "openrouter": "OpenRouter"}
EXPECTED_FAMILIES = ("Codex", "Claude", "Kimi")
ALLOWANCE_PAGE = 1000          # Candystore's page cap
ALLOWANCE_MAX_PAGES = 600


def _ts(value: str) -> datetime:
    return datetime.fromisoformat(str(value).replace("Z", "+00:00"))


def allowance_days(ats: dict[str, datetime], lookback_days: int = 10, base: str = CANDYSTORE,
                   page: int = ALLOWANCE_PAGE, max_pages: int = ALLOWANCE_MAX_PAGES) -> dict[str, dict]:
    """label -> the newest provider-reported allowance use per (account, window) at or before that label's time.

    One newest-first walk over the whole span, paged by a TIME cursor. Candystore pages are newest first and
    capped at 1000, and one busy pool (per-request response headers, up to ~10k a day) used to push every
    quieter pool's last observation past a fixed offset cap, so a pool silently vanished (2026-12-09: Kimi and
    OpenRouter missing from the 12-08 report). Stale is said, never zero; a Codex/Claude/Kimi pool with no
    observation in the lookback is named in ``missing``."""
    if not ats:
        return {}
    order = sorted(ats.items(), key=lambda kv: kv[1], reverse=True)
    floor = order[-1][1] - timedelta(days=lookback_days)
    latest: dict[str, dict[tuple, dict]] = {label: {} for label in ats}
    hi, pages, truncated = order[0][1], 0, False
    try:
        while hi > floor:
            if pages >= max_pages:
                truncated = True
                break
            q = urllib.parse.urlencode({"type": "bloodbank.llm.allowance.observed",
                                        "from": floor.strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
                                        "to": hi.strftime("%Y-%m-%dT%H:%M:%S.%fZ"), "limit": page})
            events = _get(base, f"/events?{q}", timeout=30).get("events") or []
            pages += 1
            for e in events:
                d = e.get("data") or {}
                seen = d.get("observed_at") or e.get("time")
                try:
                    t = _ts(seen)
                except (TypeError, ValueError):
                    continue
                key = (d.get("account_id"), d.get("window"))
                for label, at in order:
                    if t <= at and t >= at - timedelta(days=lookback_days):
                        cur = latest[label].get(key)
                        if cur is None or seen > cur["observed_at"]:
                            fam, name = POOLS.get(d.get("account_id"), (PROVIDER_FAMILY.get(d.get("provider"), "other"),
                                                                          d.get("account_id")))
                            latest[label][key] = {
                                "account": d.get("account_id"), "label": name, "family": fam, "window": d.get("window"),
                                "provider": d.get("provider"), "utilization_percent": d.get("utilization_percent"),
                                "reset_at": d.get("reset_at"), "observed_at": seen, "source": d.get("source")}
            if len(events) < page:
                break
            oldest = min(_ts(e["time"]) for e in events if e.get("time"))
            hi = oldest if oldest < hi else hi - timedelta(microseconds=1)
    except (OSError, ValueError) as exc:
        return {label: {"available": False, "reason": f"candystore: {exc}"} for label in ats}
    out = {}
    for label, at in ats.items():
        rows = []
        for r in latest[label].values():
            r = dict(r)
            r["age_hours"] = round((at - _ts(r["observed_at"])).total_seconds() / 3600, 1)
            r["stale"] = r["age_hours"] > 24
            rows.append(r)
        rows.sort(key=lambda r: (EXPECTED_FAMILIES.index(r["family"]) if r["family"] in EXPECTED_FAMILIES else 9,
                                 r["account"] or "", r["window"] or ""))
        newest = max((r["observed_at"] for r in rows), default=None)
        fams = {r["family"] for r in rows}
        missing = [f for f in EXPECTED_FAMILIES if f not in fams]
        out[label] = {"available": bool(rows), "pools": rows, "newest_observation": newest, "missing": missing,
                      "pages": pages, "truncated": truncated,
                      "reason": None if rows else f"no allowance observation in the {lookback_days} days before "
                                                  f"{at.strftime('%Y-%m-%dT%H:%M:%SZ')}"}
    return out


def allowance(at: datetime, lookback_days: int = 10, base: str = CANDYSTORE) -> dict:
    """The newest provider-reported allowance use per (account, window) at or before ``at``."""
    return allowance_days({"at": at}, lookback_days, base)["at"]
