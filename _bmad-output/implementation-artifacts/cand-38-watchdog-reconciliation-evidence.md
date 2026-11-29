# CAND-38 — Story 7.6 watchdog acceptance reconciliation evidence

Date: 2026-11-29 (America/New_York). Worker: candybar-pm coding subagent.
Branch: `cand-38-watchdog-reconcile-20261129`, base `main` a2e8588.
Ticket: CAND-38 "Story 7.6: Off-candybar self-watchdog (AD-22)".
Mode: reconcile existing delivery, read-only live observation, no disruptive
drill re-run, no runtime mutation. All commands run against the live host are
read-only (`systemctl status/cat/list-timers`, `curl GET`, `journalctl`,
`stat`, `sync.sh check`).

## AC1 — Reconcile existing delivery

Committed delivery (all present on `main` a2e8588):

| artifact | commit | state |
|---|---|---|
| `deploy/watchdog/candybar-watchdog.sh`, `.service`, `.timer`, `install.sh`, `README.md` | ef68bc2 (feat), a319ad4 (review fixes) | unchanged since review |
| `deploy/smoke/watchdog-canary/candybar.toml` | ef68bc2 | matches spec: `* * * * *`, exec `["/bin/sh","-c","true"]`, `noise = true` |
| `scripts/check-watchdog-not-a-candybar.sh` + ci.yml step | ef68bc2 | wired in `.github/workflows/ci.yml` ("Watchdog-is-not-a-candybar gate (AD-22)") |
| `tests/test_watchdog.py` (12 tests) | a319ad4 | all pass (see AC8) |
| `deploy/README.md` watchdog section (line 246) | present | documents install + AD-22 |
| delorenj/infra `infra-doctor/config/probes.yaml` probe | infra repo 4ad8869, ancestor of `origin/main` | deployed, `sync.sh check` clean |

Spec `_bmad-output/implementation-artifacts/spec-7-6-off-candybar-self-watchdog.md`
(status `done`, review triage log with two patched defects) matches the
committed files and the live readbacks below. **No implementation gap found;
no code change required.** Historical drill results (2026-10-26, spec record)
are distinguished from current observations (2026-11-29) throughout; the
historical record is not re-used as current proof.

## AC2 — Watchdog independent and page-only (current readback)

- `systemctl --user list-timers candybar-watchdog.timer` (2026-11-29 01:58 EST):
  NEXT `Sun 2026-11-29 02:00:00 EST`, LAST `01:58:00`, active; `is-enabled` →
  `enabled`, `is-active` → `active`.
- `systemctl --user cat candybar-watchdog.timer` shows `OnCalendar=*:0/2`,
  `Persistent=true`; the unit files are **symlinks** into this repo checkout
  (`~/.config/systemd/user/candybar-watchdog.{timer,service}` →
  `deploy/watchdog/...`), so the checked-in script is what runs.
- Service is `Type=oneshot` running `deploy/watchdog/candybar-watchdog.sh`.
- Registry readback `GET https://candybar.delo.sh/candybars | jq
  '.[] | select(.name=="candybar-watchdog")'` → **0 rows**. (Names matching
  `watchdog`: only `watchdog-canary` and `crank-watchdog`; crank-watchdog
  migration is CAND-50 scope, untouched.)
- Page-only: the script contains no `restart`/`start`/`reset-failed` call —
  its only side effects are the ntfy page, state files and the ok-stamp.
- AD-22 exception preserved exactly: doctor lists
  `systemd:user:candybar-watchdog.timer` under **approved** with reason
  "AD-22 independent Candybar clock watchdog" (see AC8). Linux-only boundary
  documented in `deploy/watchdog/README.md` ("macOS: no watchdog"); no
  Candybar/Hermes/macOS clock created for this watchdog.

## AC3 — Three checks and freshness behavior

Script `deploy/watchdog/candybar-watchdog.sh` implements exactly:

1. `GET $BASE_URL/healthz` (default `https://candybar.delo.sh`) must be HTTP
   200; curl `-f` failure or connection refusal maps to code `000` → FAIL.
2. Canary freshness: resolve canary id from `/candybars`, read
   `/candybars/{id}/invocations?limit=1`, measure **age from `startedAt`**;
   age > 180 s (`MAX_CANARY_AGE_S`) → FAIL even when `finishedAt`/`result`
   are null (wedged run); unparseable/missing `startedAt` → epoch 0 → FAIL;
   terminal `result` not `success` → FAIL; fresh still-running row
   (`result` null, fresh `startedAt`) → pass (pending permitted).
3. `systemctl --user is-active --quiet candybar-executor.service` → FAIL if
   not active.

Isolated coverage (`tests/test_watchdog.py`, stub curl/jq/systemctl/ntfy on
PATH, tmp state dir): all-green silent+stamp; recovery page; healthz 503
pages once across 3 ticks; stale canary (600 s); failed result; never-ran;
not-registered; API 5xx/malformed → FAIL; executor inactive; fresh running
row OK; **wedged run ages out** (startedAt 600 s, finishedAt null → page).
12/12 pass (AC8).

**Wording reconciliation (frozen intent vs accepted implementation):** the
frozen spec intent says canary "finished within 3 minutes". The review-triage
log records a high-severity defect in that first cut (a hard-killed executor
leaves the newest row `result`/`finishedAt` null forever, so reading the
newest *terminal* row's `finishedAt` reads past the wedge and delays the
page arbitrarily) and the accepted fix: freshness is counted from the newest
row's `startedAt`. The implementation and this verification keep that
reviewed behavior; the frozen intent text is preserved, not rewritten, and
this note is the documented reconciliation. Separately, a real scheduled
terminal `success` within 180 s is required by AC4 and observed live.

## AC4 — Canary scheduled end-to-end effect (current readback)

- Manifest `deploy/smoke/watchdog-canary/candybar.toml`: name
  `watchdog-canary`, `schedule = "* * * * *"`, runner exec
  `argv = ["/bin/sh", "-c", "true"]`, `timeout_s = 30`, `noise = true`.
- API readback (`candybar show watchdog-canary`,
  `CANDYBAR_API_URL=https://candybar.delo.sh`, 2026-11-29 01:58 EST):
  schedule `* * * * *` (UTC), state `enabled`, noise `yes`,
  runner `{"argv": ["/bin/sh", "-c", "true"], "kind": "exec", "timeout_s": 30}`,
  **48362 invoked, 48362 succeeded, 0 failed** since 2026-10-26.
- Latest invocations at read time: `2026-11-29T06:58:00Z` trigger
  `scheduled`, result `success`, finished 22 ms after start (39 s before the
  read — ≤ 180 s), preceded by identical scheduled successes every minute.
  This is a real scheduled terminal success, proving
  heartbeat → dispatcher → bus → host executor → registry/API end to end.
  Existing registration reconciled; no re-register or test trigger needed.

## AC5 — Transition paging and stamp behavior (isolated)

From `tests/test_watchdog.py` against the real script with captured
ntfy sender (`$PAGES` log) and isolated state dir:

- Each failure condition (healthz, stale/wedged/failed/missing canary,
  inactive executor, API 5xx) produces exactly **one** DOWN notification
  naming the failing checks across repeated failing runs (3-tick suppression
  asserted); recovery produces exactly **one** RECOVERED notification.
- Healthy unchanged runs stay silent (`page_log() == ""`).
- Only all-green runs touch `~/.local/state/candybar-watchdog/ok`; failure
  paths never touch the stamp (asserted `not rig.stamped()`), so a previous
  stamp's mtime is left unchanged by failures.
- Atomic state writes retained: `state`/`failing` written tmp-file + rename
  with an EXIT trap removing the tmp file (review defect fix, a319ad4).
- Wedged-run regression retained: `test_wedged_run_ages_out`.
- Page-send failure contract: `page()` logs
  `candybar-watchdog: page send failed (...)` to stderr and the exit code
  stays 0 — a local state transition never claims guaranteed delivery.

## AC6 — Watchdog's backstop: infra-doctor `candybar-watchdog-alive`

- Committed: delorenj/infra commit **4ad8869** "infra-doctor:
  candybar-watchdog-alive file_age probe (candybar story 7.6, AD-22)",
  verified ancestor of `origin/main` after `git fetch`.
- Probe config (`infra-doctor/config/probes.yaml`): `type: file_age`,
  `path: /home/delorenj/.local/state/candybar-watchdog/ok`,
  `max_age_seconds: 600`, **no `remediate_*` keys** (other probes carry
  them; this one deliberately does not — page-only like the watchdog).
- Deployed: `infra-doctor/sync.sh check` (read-only) reports `ok` for
  `/home/delorenj/.config/infra-doctor/probes.yaml` and every other synced
  file — deployed config matches the repo.
- Isolated fresh/stale proof with the **real** infra-doctor code
  (`INFRA_DOCTOR_CONFIG`/`CACHE_DIR`/`NTFY_ALERT`/`LAST_RUN` env overrides,
  private scratch dir, captured ntfy stub):
  fresh stamp → `OK candybar-watchdog-alive last success 0s ago, max 10m`;
  stamp aged 20 min → `FAIL ... stale: last success 20m ago, max 10m` plus
  one captured OK→FAIL page. No live state touched; no real page sent.
- Threshold vs cadence: the **600 s** value is the probe's maximum acceptable
  stamp age, independent of when infra-doctor next evaluates (its own timer;
  infra-doctor scheduling is a canonical doctor exclusion and out of scope
  here — no migration).
- Live stamp freshness: `stat` mtime 1795935720 vs `date` 1795935799
  (79 s old) — the watchdog is currently stamping every 2 minutes.

## AC7 — Outage and recovery drill (historical record + current health)

Retained historical proof (spec, 2026-10-26):

- Task record: "Live: install + enable the timer, run the simulated-outage
  test (stop `candybar-executor.service`, wait ≤2 min, confirm exactly one
  page and no stamp; restart, confirm recovery page + stamp), then restore
  and confirm green state" — checked complete in the reviewed spec.
- Implementation Notes: cold-start DOWN page observed live at 16:50 and
  RECOVERED at 16:52 on 2026-10-26 (state file starts "ok"; intended).
- Spec status `done` with review triage log (8576544 per ticket comment).

Current read-only health (2026-11-29): `journalctl --user -u
candybar-watchdog.service` shows clean 2-minute start/finish pairs through
01:58 EST with zero page-send-failure lines; stamp 79 s fresh; canary green;
`healthz` 200. Journal retention begins 2026-11-20, so the 2026-10-26 drill
is not journal-corroborable today; successful ntfy sends were never logged
by design (only send failures are). **Missing observation, stated honestly:**
no retained artifact shows the drill pages arriving at the ntfy subscriber;
the drill outcome rests on the spec record, and re-running a disruptive
drill was neither required nor authorized by the ticket. Any future
end-to-end arrival proof needs a separately authorized safe drill.

## AC8 — Safeguards and checks run

All on branch `cand-38-watchdog-reconcile-20261129` (= main a2e8588, no code
changes were needed) unless noted:

| check | result |
|---|---|
| `uv run pytest -q tests/test_watchdog.py` | **12 passed** (1.23 s) |
| full suite `uv run pytest -q` | 2194 passed, 81 skipped, **10 failed** — all 10 reproduce identically on untouched main a2e8588 (`test_cand50_repairs.py` ×6, `test_context_sync.py` ×3, `test_scheduling_policy.py` ×1); pre-existing baseline failures in CAND-50/policy paths, none in watchdog/owned paths |
| `uv run ruff check .` | 103 errors — byte-identical count on main and worktree (pre-existing baseline; none in watchdog paths) |
| `bash scripts/check-deploy-hygiene.sh` | OK (4 surfaces scanned) |
| `bash scripts/check-watchdog-not-a-candybar.sh` | OK |
| gate CI wiring | `.github/workflows/ci.yml` step "Watchdog-is-not-a-candybar gate (AD-22)" present, rg-install guard retained |
| gate negative fixture (isolated git dir in profile scratch) | bad `candybar.toml` manifest name → exit 1; bad registration JSON → exit 1; clean dir → exit 0 |
| infra-doctor `sync.sh check` (infra repo, read-only) | all `ok`, no drift |
| `uv run candybar doctor --repo . --live --json` (main checkout) | **exit 2 (unknown / incomplete audit)** — retained as-is: violations `systemd:system:update-notifier-download.timer`, `systemd:system:update-notifier-motd.timer` (CAND-55 scope, not touched); unknown `hermes:earshot-pm:b0a35860840f: external execution has no enabled Candybar owner` (CAND-50 scope, not touched); `systemd:user:candybar-watchdog.timer` listed under **approved** "AD-22 independent Candybar clock watchdog". `not_audited`: remote hosts, other users' crontabs, n8n. No clock disabled, no exception weakened. |

Checks not run: disruptive live drill (not authorized, AC7); CI run of the
gate on this branch (gate verified locally including negative fixtures; the
branch changes docs only).

## Restoration / rollback

Nothing was installed, registered, restarted or modified at runtime. The
only new repo content is this evidence document and a verification-note
pointer in the spec. To restore a pre-reconciliation tree, drop this branch;
the live system is untouched.

## Handback state

Candidate committed on `cand-38-watchdog-reconcile-20261129` and pushed to
origin. Independent spec and quality review of this exact candidate is
required before acceptance/landing; no ticket mutation performed.
