"""Advisory lint for LLM candybars: is the agent pass gated, and does its prompt tell it to hoard receipts?

`candybar doctor --passes` runs this. Findings are advisory and visible; they never change the
doctor exit code and nothing is disabled. Four rules, all from the interval-driver skill:

  ungated-llm-pass  an enabled candybar that starts an agent on every fire. An exec row whose argv
                    is itself an agent CLI call (hermes/flume chat, claude -p, codex exec), or a
                    `hermes` runner whose job has no `monitor_script`. The fix is a deterministic
                    gate that prints a stable snapshot and only starts the agent when it changes
                    (the gate is itself the exec row; see crank-attention, penny-watch).
  fat-toolset       a `hermes` agent job with no `enabled_toolsets` allowlist, or one without `no_mcp`: every
                    LLM call of the pass resends every tool schema (a bare "reply OK" costs 236k tokens on
                    the default toolsets, 12k with `-t terminal,file`). Fix with `lean-job.py`.
  unmetered-llm-pass  an exec row that starts an agent, whose runs last 30s or more yet none reports
                    `metrics.token_spend`: its spend is invisible to `candybar cost` and the ranking.
                    Needs run history (`usage`); without it the rule stays silent.
  memory-receipt    a query/prompt the pass reads that tells the agent to record a routine pass
                    receipt (window, counts, "empty pass") in memory or Hindsight. Receipts belong
                    in the pass's own log; routine ones flooded agent-penny's bank (2026-12-08).

Reads the registry and each Hermes profile's cron/jobs.json (job ids, monitor_script and prompt
only), plus the files named by `--query-file`. It never prints prompt text.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from pathlib import Path

from croniter import croniter

AGENT_CLIS = {"hermes", "flume", "claude", "codex", "kimi", "opencode", "gemini"}
QUERY_FLAGS = ("--query-file", "--prompt-file", "-f")

RECEIPT = re.compile(r"\b(pass receipts?|receipts?|empty pass(?:es)?|pass notes?|pass summary|pass log)\b", re.IGNORECASE)
MEMORY = re.compile(r"\b(agent-[\w-]+ memory|memory|hindsight|hindsight_retain|retain)\b", re.IGNORECASE)
NEGATED = re.compile(r"\b(never|do not|don't|must not|not a memory|no routine|stop|instead of|rather than)\b", re.IGNORECASE)
SENTENCES = re.compile(r"(?<=[.!?])\s+|\n+")


def agent_invocation(argv: list[str]) -> bool:
    if not argv:
        return False
    base = Path(argv[0]).name
    rest = set(argv[1:])
    if base in {"hermes", "flume"}:
        return "chat" in rest
    if base == "claude":
        return bool({"-p", "--print"} & rest)
    if base == "codex":
        return "exec" in rest
    return False


def query_files(argv: list[str]) -> list[Path]:
    files = []
    for i, arg in enumerate(argv[:-1]):
        if arg in QUERY_FLAGS and argv[i + 1] != "-":
            files.append(Path(argv[i + 1]).expanduser())
    return files


def memory_receipt_lines(text: str) -> list[str]:
    """Sentences that tell the agent to keep a routine pass receipt in memory or Hindsight."""
    hits = []
    for sentence in SENTENCES.split(text):
        if RECEIPT.search(sentence) and MEMORY.search(sentence) and not NEGATED.search(sentence):
            hits.append(sentence.strip()[:100])
    return hits


def fires_per_week(schedule: str, timezone: str | None) -> int:
    try:
        from zoneinfo import ZoneInfo
        start = datetime(2026, 1, 5, tzinfo=ZoneInfo(timezone or "UTC"))  # a Monday: one full week of fires
        it, n, end = croniter(schedule, start), 0, start + timedelta(days=7)
        while it.get_next(datetime) < end:
            n += 1
        return n
    except (ValueError, KeyError):
        return 0


def hermes_job(home: Path, profile: str, job_id: str) -> dict | None:
    try:
        raw = json.loads((home / "profiles" / profile / "cron/jobs.json").read_text())
    except (OSError, ValueError):
        return None
    jobs = raw.get("jobs") if isinstance(raw, dict) else raw
    return next((j for j in jobs or [] if isinstance(j, dict) and j.get("id") == job_id), None)


UNMETERED_MIN_RUNTIME_S = 30
RULES = ("ungated-llm-pass", "fat-toolset", "unmetered-llm-pass", "memory-receipt")


def lint(rows: list[dict], home: Path, extra_query_files: list[Path] | None = None,
         usage: dict[str, dict] | None = None) -> dict:
    """rows: registry definitions with `runner` (full, argv included), `enabled`, `schedule`, `timezone`, `name`.

    usage: optional {candybar name: {"runs": n, "token_runs": n, "max_runtime_s": s}} from `collect_usage`.
    """
    findings: list[dict] = []
    seen_files: set[Path] = set()

    def memory_findings(name: str, source: str, text: str) -> None:
        for line in memory_receipt_lines(text):
            findings.append({"rule": "memory-receipt", "candybar": name, "source": source, "severity": "warn", "detail": line})

    for row in rows:
        runner = row.get("runner") or {}
        name = row.get("name", row.get("id", "?"))
        if not row.get("enabled"):
            continue
        per_week = fires_per_week(row.get("schedule", ""), row.get("timezone"))
        if runner.get("kind") == "exec":
            argv = runner.get("argv") or []
            if agent_invocation(argv):
                seen = (usage or {}).get(name)
                if seen and seen["runs"] and not seen["token_runs"] and seen["max_runtime_s"] >= UNMETERED_MIN_RUNTIME_S:
                    findings.append({"rule": "unmetered-llm-pass", "candybar": name, "fires_per_week": per_week,
                                     "severity": "info",
                                     "detail": f"{seen['runs']} recent runs (up to {int(seen['max_runtime_s'])}s) none reporting metrics.token_spend; "
                                               "the wrapper must write it to CANDYBAR_RESULT_FILE"})
                findings.append({"rule": "ungated-llm-pass", "candybar": name, "fires_per_week": per_week,
                                 "severity": "warn" if per_week > 28 else "info",
                                 "detail": "exec row starts an agent on every fire; put a deterministic gate in front (interval-driver)"})
            for path in query_files(argv):
                seen_files.add(path)
                try:
                    memory_findings(name, str(path), path.read_text())
                except OSError:
                    continue
        elif runner.get("kind") == "hermes":
            job = hermes_job(home, runner.get("profile", ""), runner.get("job_id", ""))
            if job is None:
                continue
            if not job.get("no_agent") and not job.get("monitor_script"):
                findings.append({"rule": "ungated-llm-pass", "candybar": name, "fires_per_week": per_week,
                                 "severity": "warn" if per_week > 28 else "info",
                                 "detail": f"hermes job {job.get('id')} has no monitor_script; an unchanged snapshot cannot skip it"})
            toolsets = job.get("enabled_toolsets")
            if not job.get("no_agent") and (not toolsets or "no_mcp" not in toolsets):
                findings.append({"rule": "fat-toolset", "candybar": name, "fires_per_week": per_week, "severity": "info",
                                 "detail": f"hermes job {job.get('id')} runs on "
                                           + ("the default toolsets" if not toolsets else f"toolsets {toolsets} without no_mcp")
                                           + "; every call resends the full tool schemas (interval-driver lean-job.py)"})
            memory_findings(name, f"hermes job {job.get('id')} prompt", str(job.get("prompt") or ""))
    for path in extra_query_files or []:
        if path not in seen_files:
            try:
                memory_findings("-", str(path), path.read_text())
            except OSError:
                continue
    findings.sort(key=lambda f: (f["rule"], f["candybar"]))
    return {"status": "advisory", "findings": findings,
            "summary": {rule: sum(f["rule"] == rule for f in findings) for rule in RULES}}


def workforce_query_files(root: Path) -> list[Path]:
    """Every agent desk's query/campaign prompt files, whether or not a candybar names them yet."""
    out: list[Path] = []
    for pattern in ("*/queries/*.md", "*/campaign/queries/*.md", "*/campaign/PLAYBOOK.md"):
        out.extend(sorted(root.glob(pattern)))
    return out


def collect_rows(base: str) -> list[dict]:
    """Registry definitions joined with their full runner (argv included)."""
    from candybar import scheduling_policy as policy
    rows = []
    for row in policy.request(base, "/candybars"):
        stored = policy.request(base, f"/candybars/{row['id']}/runner").get("runner")
        rows.append({**row, "runner": stored or {}})
    return rows


def collect_usage(base: str, rows: list[dict], days: int = 7) -> dict[str, dict]:
    """Recent run history for the exec rows that start an agent: the input `unmetered-llm-pass` needs."""
    from candybar import scheduling_policy as policy
    cutoff = datetime.now().astimezone() - timedelta(days=days)
    usage: dict[str, dict] = {}
    for row in rows:
        runner = row.get("runner") or {}
        if not row.get("id") or not row.get("enabled") or runner.get("kind") != "exec" \
                or not agent_invocation(runner.get("argv") or []):
            continue
        try:
            runs = policy.request(base, f"/candybars/{row['id']}/invocations?limit=500").get("invocations", [])
        except OSError:
            continue
        runs = [r for r in runs if datetime.fromisoformat(r["startedAt"]) >= cutoff]
        usage[row["name"]] = {"runs": len(runs), "token_runs": sum(bool(r.get("tokenSpend")) for r in runs),
                              "max_runtime_s": max((r.get("runtimeMs") or 0 for r in runs), default=0) / 1000}
    return usage
