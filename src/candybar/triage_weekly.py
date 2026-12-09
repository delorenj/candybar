"""Read-side weekly triage reconciliation; no producer or daily-report mutation."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from candybar.token_collect import (
    SIZED_TRIAGE_HEAD,
    bloodbank_kind,
    profile_dbs,
    triage_receipts_path,
)


def _number(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _stamp(value):
    try:
        dt = datetime.fromisoformat(str(value))
        return dt.timestamp() if dt.tzinfo else None
    except (ValueError, TypeError, OverflowError):
        return None


def _read_sessions(home, start, end):
    rows, errors = [], []
    for profile, db in profile_dbs(home).items():
        try:
            with sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5) as con:
                found = con.execute("""select s.id, s.source, s.started_at, s.input_tokens,
                    s.cache_read_tokens, s.cache_write_tokens,
                    (select content from messages m where m.session_id=s.id and m.role='user'
                     order by m.id limit 1)
                    from sessions s where s.started_at >= ? and s.started_at < ?""", (start, end)).fetchall()
        except sqlite3.Error as exc:
            errors.append(f"{profile}: {type(exc).__name__}: {exc}")
            continue
        for sid, source, at, inp, read, write, msg in found:
            sized = SIZED_TRIAGE_HEAD.match((msg or "")[:120])
            if not sized and not (source == "bloodbank" and bloodbank_kind(msg or "") == "triage"):
                continue
            components = [_number(x) for x in (inp, read, write)]
            tokens = sum(x for x in components if x is not None) if all(x is not None for x in components) else None
            nonce = re.search(r"\brun ([A-Za-z0-9_-]+)\)", msg or "") if sized else None
            rows.append({"profile": profile, "session": str(sid), "nonce": nonce.group(1) if nonce else None,
                         "at": at, "source": source, "size": sized.group(2) if sized else None,
                         "sized": bool(sized), "tokens": tokens})
    return rows, errors


def _receipt_rows(path, start, end):
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        return [], {"available": False, "reason": f"{type(exc).__name__}: {exc}", "invalid_lines": 0}
    rows, invalid, preflight, invalid_usage = [], 0, 0, 0
    for line in lines:
        try:
            rec = json.loads(line)
            if not isinstance(rec, dict) or _stamp(rec.get("ts")) is None:
                raise ValueError("invalid receipt")
            runs = rec.get("runs") or []
            if not isinstance(runs, list):
                raise TypeError("invalid runs")
        except (ValueError, TypeError):
            invalid += 1
            continue
        if rec.get("dry_run"):
            continue
        for index, run in enumerate(runs):
            if not isinstance(run, dict):
                invalid += 1
                continue
            profile = str(rec.get("profile") or "")
            session = str(run.get("session_id") or "")
            nonce = str(run.get("nonce") or "")
            if (rec.get("error_code") == "route_unavailable" and not session and not nonce
                    and not any(k in run for k in ("exit", "wall_ms", "killed", "tokens"))):
                preflight += int(start <= _stamp(rec["ts"]) < end)
                continue
            # No ticket-level collapse: anonymous versions only deduplicate byte-identical payloads.
            digest = hashlib.sha256(json.dumps([rec, index], sort_keys=True, separators=(",", ":")).encode()).hexdigest()
            key = ("session", profile, session) if session else (("nonce", profile, nonce) if nonce else ("payload", digest))
            tok = run.get("tokens") if isinstance(run.get("tokens"), dict) else {}
            if start <= _stamp(rec['ts']) < end and any(
                k in tok and tok[k] is not None and _number(tok[k]) is None for k in ('input_side', 'total')
            ):
                invalid_usage += 1
            rows.append({"key": key, "profile": profile, "session": session, "nonce": nonce, "at": _stamp(rec["ts"]),
                         "source": "sized_receipt", "size": run.get("size") or rec.get("size"),
                         "sized": True, "tokens": _number(tok.get("input_side")),
                         "total": _number(tok.get("total")), "budget": _number(run.get("token_budget")),
                         "over_budget": run.get("over_budget"), "outcome": rec.get("outcome"),
                         "ticket": rec.get("key"), "digest": digest})
    return rows, {"available": True, "reason": None, "invalid_lines": invalid, "preflight_records": preflight,
                  "invalid_usage_records": invalid_usage}


def _summary(rows):
    measured = [r["tokens"] for r in rows if r["tokens"] is not None]
    return {"runs": len(rows), "measured_runs": len(measured), "unknown_runs": len(rows) - len(measured),
            "input_tokens": sum(measured) if measured else None,
            "mean_input_tokens": sum(measured) / len(measured) if measured else None}


def weekly_triage(home: Path, start: float, end: float, path: Path | None = None) -> dict:
    """Reconcile known model runs, not ticket episodes; unknown identity never merges by ticket."""
    receipts, coverage = _receipt_rows(path or triage_receipts_path(), start, end)
    sessions, errors = _read_sessions(home, start, end)
    nonce_sessions = defaultdict(set)
    for r in receipts + sessions:
        if r['profile'] and r['nonce'] and r['session']:
            nonce_sessions[(r['profile'], r['nonce'])].add(r['session'])
    # Union only explicit identifiers. A version can add a session ID to a known nonce.
    parents = list(range(len(receipts)))
    def root(i):
        while parents[i] != i:
            parents[i] = parents[parents[i]]
            i = parents[i]
        return i
    aliases = {}
    for i, r in enumerate(receipts):
        ids = [("payload", r["digest"])]
        if r["profile"] and r["session"]:
            ids.append(("session", r["profile"], r["session"]))
        if r["profile"] and r["nonce"] and len(nonce_sessions[(r['profile'], r['nonce'])]) <= 1:
            ids.append(("nonce", r["profile"], r["nonce"]))
        for identity in ids:
            if identity in aliases:
                parents[root(i)] = root(aliases[identity])
            else:
                aliases[identity] = i
    groups = defaultdict(list)
    for i, r in enumerate(receipts):
        groups[root(i)].append(r)
    linked = {(r["profile"], r["session"]) for r in receipts if r["profile"] and r["session"]}
    nonces = {(r["profile"], r["nonce"]) for r in receipts if r["profile"] and r["nonce"]
              and len(nonce_sessions[(r['profile'], r['nonce'])]) <= 1}
    session_map = {(r["profile"], r["session"]): r for r in sessions}
    nonce_map = {(r["profile"], r["nonce"]): r for r in sessions if r["nonce"]
                 and len(nonce_sessions[(r['profile'], r['nonce'])]) == 1}
    receipt_rows, conflicts, timestamp_conflicts = [], 0, 0
    for group in groups.values():
        # Earliest episode time is stable under reordering; conflicting times remain visible.
        chosen = dict(min(group, key=lambda r: (r['at'], r['digest'])))
        values = {r['tokens'] for r in group if r['tokens'] is not None}
        totals = {r['total'] for r in group if r['total'] is not None}
        conflict = len(values) > 1 or len(totals) > 1
        conflicts += int(conflict and any(start <= r['at'] < end for r in group))
        timestamp_conflicts += int(len({r['at'] for r in group}) > 1 and
                                   any(start <= r['at'] < end for r in group))
        chosen['tokens'] = None
        if not conflict:
            matches = [session_map.get((r['profile'], r['session'])) or nonce_map.get((r['profile'], r['nonce']))
                       for r in group]
            matches = {s['session']: s for s in matches if s is not None and s['tokens'] is not None}
            if len(matches) == 1:
                chosen['tokens'] = next(iter(matches.values()))['tokens']
                chosen['source'] = 'sized_session_fallback'
        receipt_rows.append(chosen)
    rows = [r for r in receipt_rows if start <= r["at"] < end]
    rows += [r for r in sessions if (r["profile"], r["session"]) not in linked
             and (r["profile"], r["nonce"]) not in nonces]
    sources = defaultdict(list)
    sizes = defaultdict(list)
    for r in rows:
        sources[r["source"]].append(r)
        if r["sized"]:
            sizes[r["size"] or "unknown"].append(r)
    return {**_summary(rows), "sized": _summary([r for r in rows if r["sized"]]),
            "by_source": {k: _summary(v) for k, v in sorted(sources.items())},
            "by_size": {k: _summary(v) for k, v in sorted(sizes.items())},
            "coverage": {"receipts": coverage, "session_errors": errors,
                         "duplicate_receipt_runs": len(receipts) - len(receipt_rows),
                         "conflicting_usage_versions": conflicts, "conflicting_timestamps": timestamp_conflicts,
                         "ambiguous_nonces": sum(len(ids) > 1 for ids in nonce_sessions.values()),
                         "runtime_retries": "unknown: not fully observable in current producer"}}
