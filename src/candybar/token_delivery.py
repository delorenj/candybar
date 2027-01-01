"""Delivery for the daily token-cost report: the artifact page, the Dev Journal link, the email, the readback.

  * page: published through the artifacts skill (artifact-service; MinIO behind https://s3.delo.sh), then read
    back anonymously before its link is used anywhere;
  * Dev Journal: that day's ``~/code/DeLoDocs/Reports/<date>/dev-journal.md`` (Candybar dev-journal-nightly, 06:00),
    linked on GitHub (DeLoDocs is a private repo Jarad is signed in to). The Dev Journal goes out by email on its
    own (n8n dev-journal-processor, from dev-journal@delo.sh, a few minutes after the nightly), so this report is a
    separate message that links both the journal file and that email's Gmail thread;
  * email: Resend, the fleet's existing sender (the Dev Journal digest uses it), with every chart as an inline PNG
    attachment referenced by Content-ID (Gmail drops SVG and scripts). One message per day and recipient: a lock,
    a local journal (~/.local/state/token-cost/deliveries.json) and Resend's Idempotency-Key. A send that ended
    "uncertain" (timeout, connection drop) is never repeated blind: the next run searches Gmail for it first. A
    "failed" send (Resend said no) is retried by the next run under a new attempt key;
  * preflight: every ``run --send`` proves the send path from wherever it runs (the Candybar daemon included):
    the Resend key resolves through op, Resend accepts it and the sending domain is verified, and gog can search
    Gmail, even on a day whose email already went;
  * readback: the message is found again in Gmail with ``gog`` and its inline image parts are counted.
"""
from __future__ import annotations

import json
import os
import subprocess
import threading
import time
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path

from candybar import token_collect as tc
from candybar import token_daily as td
from candybar import token_render as tr

RESEND = "https://api.resend.com/emails"
UA = "candybar-token-cost/1"
PUBLISH = Path.home() / ".agents/skills/artifacts/scripts/publish.py"
DELODOCS = Path.home() / "code/DeLoDocs"
DEFAULT_FROM = "Token Cost <token-cost@delo.sh>"
# Bounded in-invocation polls (the Dev Journal file, the Gmail readback) pause on an Event, like autosync's retry
# backoff: they are retries inside one run, never a schedule. Candybar's heartbeat stays the only clock (AD-1).
_PAUSE = threading.Event()


def pause(seconds: float) -> None:
    _PAUSE.wait(max(seconds, 0))


def host_setting(key: str) -> str | None:
    if os.environ.get(key):
        return os.environ[key]
    try:
        for line in (Path.home() / ".config/33god/host.env").read_text().splitlines():
            line = line.strip()
            if line.startswith(f"{key}="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    except OSError:
        pass
    return None


def resend_key() -> str:
    key = os.environ.get("RESEND_API_KEY")
    if key:
        return key.strip()
    ref = host_setting("RESEND_API_KEY_REF")
    if not ref:
        raise RuntimeError("no RESEND_API_KEY and no RESEND_API_KEY_REF in ~/.config/33god/host.env")
    out = subprocess.run(["op", "read", ref], capture_output=True, text=True, timeout=60, check=False)
    if out.returncode != 0 or not out.stdout.strip():
        raise RuntimeError(f"op read {ref} failed: {out.stderr.strip()[:160]}")
    return out.stdout.strip()


# --- Dev Journal ---------------------------------------------------------------------------------------


def dev_journal_link(day: date, wait_s: int = 0, poll_s: int = 30) -> dict:
    """The Dev Journal for ``day``: wait (bounded) for the 06:00 run to write it, then link it on GitHub."""
    rel = f"Reports/{day.isoformat()}/dev-journal.md"
    local = DELODOCS / rel
    deadline = time.time() + max(wait_s, 0)
    while not local.is_file() and time.time() < deadline:
        pause(min(poll_s, max(deadline - time.time(), 0)))
    url = f"https://github.com/delorenj/DeLoDocs/blob/main/{rel}"
    if not local.is_file():
        return {"url": None, "local": False, "on_github": False,
                "note": f"The Dev Journal for {day} was not written by send time; see rollups status."}
    window = journal_window(day)
    on_github = False
    try:
        out = subprocess.run(["gh", "api", f"repos/delorenj/DeLoDocs/contents/{rel}", "--jq", ".sha"],
                             capture_output=True, text=True, timeout=30, check=False)
        on_github = out.returncode == 0 and bool(out.stdout.strip())
    except (OSError, subprocess.SubprocessError):
        pass
    note = None if on_github else "The Dev Journal link works once the DeLoDocs autocommit pushes it (it was local-only at send time)."
    return {"url": url, "local": True, "on_github": on_github, "window": window, "note": note,
            "email_url": dev_journal_email(day)}


DDR_CONFIG = Path(os.environ.get("DDR_CONFIG") or Path.home() / ".config/delonet-daily-report/report.json")
#: Journals up to this date were generated before SKRILL-70: dev activity read the UTC calendar day.
LAST_UTC_DAY_JOURNAL = date(2026, 12, 8)


def journal_window(day: date, config_path: Path | None = None) -> str:
    """What the Dev Journal for ``day`` covers, from the same helper and config the journal used.

    ``report_bounds`` (delonet-daily-report/report_window.py) with the live ``report.json``: the
    calendar day, the ``day_start_from`` cutover bridge, or 06:00-05:59 (the token-cost day).
    """
    if day <= LAST_UTC_DAY_JOURNAL:
        return "UTC calendar day for dev activity, local calendar day for turn facts (written before SKRILL-70)"
    try:
        config = json.loads((config_path or DDR_CONFIG).read_text(encoding="utf-8"))
        bounds = getattr(tc.window_module(), "report_bounds", None)
        if bounds is None:
            return "unknown (report_window.py has no report_bounds)"
        start, end, span = bounds(day, config)
    except (OSError, ValueError, RuntimeError) as exc:
        return f"unknown ({type(exc).__name__})"
    same = (start, end) == tc.report_window(day, str(config.get("timezone") or td.TZ))
    stamp = f"{start:%Y-%m-%dT%H:%MZ} to {end:%Y-%m-%dT%H:%MZ}"
    return f"{span} ({stamp}){', the same day as this report' if same else ''}"


def dev_journal_email(day: date) -> str | None:
    """The Dev Journal's own morning email (n8n dev-journal-processor, from dev-journal@delo.sh) as a Gmail link."""
    try:
        res = gog("gmail", "search", f'in:anywhere from:dev-journal@delo.sh subject:"Dev Journal — {day.isoformat()}"',
                  "--max", "3")
    except (RuntimeError, ValueError, OSError, subprocess.SubprocessError):
        return None
    threads = res.get("threads") or []
    return f"https://mail.google.com/mail/u/0/#all/{threads[0]['id']}" if threads else None


# --- artifact ------------------------------------------------------------------------------------------


def publish(site: Path, day: date, project: str = "candybar", name: str = "token-cost") -> dict:
    """Publish the page and read it back anonymously. ok only for a published page that answers with the day."""
    try:
        out = subprocess.run(["python3", str(PUBLISH), str(site), "--name", name, "--project", project,
                              "--date", day.isoformat(), "--entry", "index.html"],
                             capture_output=True, text=True, timeout=180, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "error": f"publish: {exc}"}
    receipt = {}
    for line in out.stdout.splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                receipt = json.loads(line)
            except ValueError:
                pass
    if not receipt:
        try:
            receipt = json.loads(out.stdout[out.stdout.index("{"):out.stdout.rindex("}") + 1])
        except ValueError:
            receipt = {}
    url = receipt.get("entry_url") or (out.stdout.strip().splitlines() or [""])[-1].strip()
    result = {"ok": False, "state": receipt.get("state"), "entry_url": url if url.startswith("https://") else None,
              "command_id": receipt.get("command_id"), "published_at": td.iso(time.time())}
    if out.returncode != 0 or not result["entry_url"]:
        result["error"] = (out.stderr or out.stdout).strip()[-300:]
        return result
    if result["state"] == "pending":
        result["error"] = "artifact-service has not answered yet (pending)"
        return result
    try:
        req = urllib.request.Request(result["entry_url"], headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=30) as r:
            body = r.read().decode("utf-8", errors="replace")
        result["readback"] = {"status": 200, "bytes": len(body), "has_date": day.isoformat() in body}
        result["ok"] = day.isoformat() in body
    except (OSError, urllib.error.URLError) as exc:
        result["error"] = f"anonymous readback failed: {exc}"
    return result


# --- email ---------------------------------------------------------------------------------------------


def subject_for(snap: dict) -> str:
    flags = len([a for a in snap["analysis"]["anomalies"] if a["rule"] != "ungated-pass"])
    return f"Token cost {snap['date']}: {td.m(snap['totals']['hermes_input'])} Hermes tokens, {flags} flag(s)"


def sender_domain(sender: str) -> str:
    return sender.rsplit("@", 1)[-1].strip(" >").lower()


def preflight(timeout: float = 30) -> dict:
    """Prove the send path without sending: op resolves the Resend key, Resend accepts it and the sending domain is
    verified, and gog can search Gmail (the readback). Never prints or stores the key."""
    checks = {}
    sender = host_setting("TOKEN_COST_FROM") or DEFAULT_FROM
    try:
        key = resend_key()
        checks["op"] = "ok"
    except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "detail": f"resend key: {str(exc)[:160]}", "checks": {"op": "failed"}}
    try:
        req = urllib.request.Request("https://api.resend.com/domains",
                                     headers={"Authorization": f"Bearer {key}", "User-Agent": UA})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            domains = {d.get("name"): d.get("status") for d in (json.loads(r.read()).get("data") or [])}
        want = sender_domain(sender)
        checks["resend"] = f"{want} {domains.get(want, 'not on the account')}"
        resend_ok = domains.get(want) == "verified"
    except urllib.error.HTTPError as exc:
        body = exc.read().decode(errors="replace")[:200]
        # a sending-only key may not list domains, but Resend only says "restricted" to a key it accepted
        resend_ok = exc.code in (401, 403) and "restricted_api_key" in body
        checks["resend"] = f"HTTP {exc.code}{' (sending-only key: accepted)' if resend_ok else ''}: {body[:80]}"
    except (OSError, ValueError) as exc:
        resend_ok, checks["resend"] = False, f"unreachable: {str(exc)[:100]}"
    try:
        gog("gmail", "search", 'in:anywhere subject:"Token cost"', "--max", "1", timeout=timeout)
        checks["gog"] = "ok"
    except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as exc:
        checks["gog"] = f"failed: {str(exc)[:100]}"
    ok = checks["op"] == "ok" and resend_ok and checks["gog"] == "ok"
    return {"ok": ok, "checks": checks, "detail": ", ".join(f"{k} {v}" for k, v in checks.items())}


def delivery_state(day: str, to: str) -> dict | None:
    """The journal's record for one day and recipient, or None if no send was ever attempted."""
    with td.Journal() as j:
        return j.data.get(f"token-cost/{day}/{to}")


def gmail_has(day: str, to: str) -> bool | None:
    """True if a token-cost message for ``day`` is in Gmail, False if not, None if Gmail could not be asked."""
    if to != "jaradd@gmail.com":
        return None
    try:
        res = gog("gmail", "search", f'in:anywhere subject:"Token cost {day}"', "--max", "3")
    except (RuntimeError, ValueError, OSError, subprocess.SubprocessError):
        return None
    threads = res.get("threads") or res.get("results") or (res if isinstance(res, list) else [])
    return bool(threads)


def send(snap: dict, bundle: tr.Bundle, to: str = "jaradd@gmail.com", force: bool = False,
         sender: str | None = None, view: dict | None = None) -> dict:
    key = f"token-cost/{snap['date']}/{to}"
    with td.Journal() as j:
        prior = j.data.get(key)
        if prior and prior.get("state") == "sent" and not force:
            return {**prior, "sent": True, "state": "sent", "repeat": "already sent; not sent again"}
        attempt = int((prior or {}).get("attempt") or 1)
        if prior and prior.get("state") in {"uncertain", "sending"} and not force:
            # the last try may have gone out: look before sending again (Resend's key only lasts 24h)
            found = gmail_has(snap["date"], to)
            if found:
                rec = {**prior, "state": "sent", "sent": True, "recovered": "found in Gmail after an uncertain send",
                       "at": td.iso(time.time())}
                j.data[key] = rec
                j.save()
                return rec
            if found is None:
                return {**prior, "sent": False, "detail": "uncertain send and Gmail cannot be searched: not re-sent blind"}
        elif prior and prior.get("state") == "failed" and not force:
            attempt += 1             # Resend refused it: a new attempt key, so a cached refusal is not replayed
        links = tr.report_links(snap)
        html = tr.email_html(snap, bundle.charts, bundle.cids, links)
        text = tr.text_summary(snap)
        payload = {"from": sender or host_setting("TOKEN_COST_FROM") or DEFAULT_FROM, "to": [to],
                   "subject": subject_for(snap), "html": html, "text": text,
                   "attachments": tr.inline_attachments(bundle),
                   "headers": {"X-Token-Cost-Date": snap["date"], "X-Token-Cost-Generation": snap["generation"]}}
        idem = key.replace("/", "-") + (f"-a{attempt}" if attempt > 1 else "") + (f"-{int(time.time())}" if force else "")
        j.data[key] = {"state": "sending", "at": td.iso(time.time()), "subject": payload["subject"], "idempotency_key": idem,
                       "attempt": attempt}
        j.save()
        try:
            req = urllib.request.Request(RESEND, data=json.dumps(payload).encode(), method="POST",
                                         headers={"Authorization": f"Bearer {resend_key()}", "Content-Type": "application/json",
                                                  "User-Agent": UA, "Idempotency-Key": idem})
            with urllib.request.urlopen(req, timeout=60) as r:
                resp = json.loads(r.read())
            rec = {"state": "sent", "sent": True, "id": resp.get("id"), "at": td.iso(time.time()), "to": to,
                   "subject": payload["subject"], "inline_images": len(payload["attachments"]), "idempotency_key": idem,
                   "transport": "resend", "attempt": attempt}
            if view:
                rec["sent_view"] = view
        except urllib.error.HTTPError as exc:
            rec = {"state": "failed", "sent": False, "detail": f"HTTP {exc.code}: {exc.read().decode(errors='replace')[:300]}",
                   "at": td.iso(time.time()), "to": to, "attempt": attempt}
        except (OSError, urllib.error.URLError, RuntimeError, ValueError) as exc:
            # uncertain: the next run searches Gmail by subject before it tries again
            rec = {"state": "uncertain", "sent": False, "detail": str(exc)[:300], "at": td.iso(time.time()), "to": to,
                   "subject": payload["subject"], "idempotency_key": idem, "attempt": attempt}
        j.data[key] = rec
        j.save()
        return rec


def gog(*args: str, timeout: float = 60) -> dict:
    out = subprocess.run(["gog", "-a", "jaradd@gmail.com", "--no-input", *args, "-j"], capture_output=True, text=True,
                         timeout=timeout, check=False)
    if out.returncode != 0:
        raise RuntimeError((out.stderr or out.stdout).strip()[:300])
    return json.loads(out.stdout)


def _walk_parts(part: dict):
    yield part
    for p in part.get("parts") or []:
        yield from _walk_parts(p)


def readback(snap: dict, to: str = "jaradd@gmail.com", wait_s: int = 120) -> dict:
    """Find the message in Gmail and count its inline image parts. Only jaradd@gmail.com is signed in to gog."""
    if to != "jaradd@gmail.com":
        return {"ok": False, "detail": "readback only for jaradd@gmail.com (the gog account)"}
    query = f'in:anywhere subject:"Token cost {snap["date"]}"'
    deadline = time.time() + wait_s
    threads = []
    while time.time() < deadline:
        try:
            res = gog("gmail", "search", query)
            threads = res.get("threads") or res.get("results") or (res if isinstance(res, list) else [])
        except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as exc:
            return {"ok": False, "detail": f"gog search: {exc}"}
        if threads:
            break
        pause(10)
    if not threads:
        return {"ok": False, "detail": f"no Gmail thread for {query} within {wait_s}s"}
    tid = threads[0].get("id") or threads[0].get("threadId")
    try:
        th = gog("gmail", "thread", "get", tid)
    except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "detail": f"gog thread get: {exc}", "thread_id": tid}
    msgs = (th.get("thread") or th).get("messages") or []
    found = []
    for msg in msgs:
        payload = msg.get("payload") or {}
        heads = {h["name"].lower(): h["value"] for h in payload.get("headers") or []}
        imgs = []
        for p in _walk_parts(payload):
            ph = {h["name"].lower(): h["value"] for h in p.get("headers") or []}
            if (p.get("mimeType") or "").startswith("image/"):
                imgs.append({"cid": ph.get("content-id"), "disposition": (ph.get("content-disposition") or "")[:20]})
        found.append({"id": msg.get("id"), "subject": heads.get("subject"), "to": heads.get("to"), "date": heads.get("date"),
                      "images": len(imgs), "with_content_id": sum(bool(i["cid"]) for i in imgs),
                      "inline": sum(i["disposition"].startswith("inline") for i in imgs), "labels": msg.get("labelIds")})
    mine = [f for f in found if f["subject"] and f["subject"].startswith(f"Token cost {snap['date']}")]
    want = len(bundle_keys(snap))
    ok = len(mine) >= 1 and all(f["with_content_id"] >= want for f in mine)
    return {"ok": ok, "thread_id": tid, "messages": mine, "count": len(mine), "query": query, "checked_at": td.iso(time.time()),
            "expected_images": want}


def bundle_keys(snap: dict) -> list[str]:
    return [c.key for c in tr.charts_for(snap, [])]
