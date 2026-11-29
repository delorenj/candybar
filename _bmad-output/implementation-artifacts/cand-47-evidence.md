# CAND-47 — Wave 9 (7.15) reconciliation evidence

Date: 2026-11-29. Branch: `cand-47-wave9-reconcile` (base `main` @ 7f618e8).
Worker: supervised coding worker under candybar-pm. All probes read-only; no
job was manually invoked, no native clock touched, no notification sent.

## AC1 — Existing delivery reconciled

All five canonical ledger entries (`deploy/migration/ledger.yaml`, wave `7.15`)
carry `status: verified` with scheduled-first-fire verification rows:

| Ledger id | Candybar | Verified at | Verification invocation result |
|---|---|---|---|
| hermes:33god-pm:8da3f24263f9 | dev-journal-nightly | 2026-10-27T14:39Z | scheduled success exit=0 (06:00 fire) |
| systemd:dev-journal-ensure-nightly.timer | dev-journal-ensure-nightly | 2026-10-27T14:39Z | scheduled success exit=0 (06:15 fire) |
| systemd:dev-journal-reconcile.timer | dev-journal-reconcile | 2026-10-26T18:00Z | scheduled fail exit=3 (native parity, `native_failing: true`) |
| systemd:sync-daily-reports-to-s3 | sync-daily-reports-to-s3 | 2026-10-27T14:39Z | scheduled success exit=0 (06:30 fire) |
| hermes:33god-pm:9b5dadbd1e4d | jev-rollup-cadence | 2026-10-26 (13:50 fire) | scheduled success exit=0 |

Committed manifests exist for all five under `deploy/migration/manifests/`.
API readback (`candybar show <name>`) matches the ledger on schedule,
timezone, runner and enabled state for all five — no mismatch. No
owner-directed pause/retirement after cutover; all five are `enabled`.
The older spec's "chain remains pending tomorrow's first scheduled fires"
note is historical; the ledger verification rows above supersede it (spec
reconciled in this branch).

## AC2 — Definitions and timing preserved

API readback (2026-11-29 ~05:12 EST):

- `dev-journal-nightly`: `0 6 * * *` America/New_York, exec
  `[/home/delorenj/code/infra/scripts/dev-journal-hermes-nightly.sh]`, timeout 3600.
- `dev-journal-ensure-nightly`: `15 6 * * *` NY, systemd `dev-journal-ensure-nightly.service`.
- `dev-journal-reconcile`: `0 * * * *` NY, systemd `dev-journal-reconcile.service`.
- `sync-daily-reports-to-s3`: `30 6 * * *` NY, systemd `sync-daily-reports-to-s3.service`.
- `jev-rollup-cadence`: `*/10 * * * *` NY, exec the versioned jev-clairic
  script, `env TZ=America/New_York`, timeout 300, on_failure telegram hook.

The two no-agent Hermes scripts run as `exec` (never the hermes runner).
Next-fire sequence 06:00 → 06:15 → 06:30 local confirmed by schedules and by
the same-day chain evidence (AC7). Recorded deviations (Persistent/misfire
coalesce, ticker jitter ~19s → on-the-minute) are retained in the ledger.

## AC3 — Single-clock safety and rollback

- `systemctl --user list-timers --all | grep -E 'dev-journal|sync-daily|jev'`:
  no rows. `is-enabled` on all three retired timers: `not-found`. No competing
  native clock.
- `hermes -p 33god-pm cron list`: `8da3f24263f9 [paused]`,
  `9b5dadbd1e4d [paused]`. jobs.json read-only inspection: both
  `scheduler: "external"`, `no_agent: true`. Pin + pause intact; jobs.json not
  modified.
- `uv run candybar migrate status --probe --wave 7.15`: all five
  `verified … enabled native=retired`.
- Rollback commands retained verbatim in the ledger: Hermes entries unpin
  (`--scheduler internal`) before `resume`; systemd entries `enable --now` by
  absolute unit-file path under `/home/delorenj/code/infra/systemd/user/`.

## AC4 — Tracked homes and re-enablers

- `/home/delorenj/code/infra/scripts/dev-journal-hermes-nightly.sh`: mode 755,
  header documents candybar ownership, the retired Hermes wrapper and the
  rollback pointer; it is a shim into the skill's `scripts/nightly.sh` (single
  implementation, no duplication in candybar).
- `/home/delorenj/.agents/tools/jev-clairic/hermes/jev-rollup-cadence.sh`:
  mode 755 (the 644-mode defect from first cutover stays fixed).
- Source-of-truth commits recorded in the ledger: infra `4cd5952` (timer
  retirement headers + systemd/user README), infra `7c1b7d2` (nightly script
  home), agents `584098d` / `9a1cce1` (jev-rollup snapshot + exec bit),
  skills `5ffb526`, `c10180c`, `d798fea` (collector), skillex pin `eec54dd`.
- Collector/skills repos moved past those SHAs since; current skillex HEAD
  `1eba56f`, last fleet_health collector change `74f8eab`. No installer or doc
  re-enables a retired clock (timer units carry RETIRED headers; no installer
  exists for the hand-enabled units).

## AC5 — jev-rollup behavior preserved

- API runner readback: `env.TZ = America/New_York`, argv is the versioned
  script, `on_failure` = `hermes send --to telegram:7564050286 --subject
  "[candybar] jev-rollup-cadence failed" -- "$CANDYBAR_FAILURE_MESSAGE"`.
- New `tests/test_wave9_reporting_acceptance.py::test_jev_rollup_tz_and_failure_route`
  asserts all three against the live API (skipped when unreachable).
- Operation: 4852/4853 scheduled invocations succeed; latest fires (05:00,
  05:10 EST 2026-11-29) success. The single recorded failure is the historical
  644-mode first manual run. No live fault injected; no test notification sent.

## AC6 — Reporting inventory verified

- Collector: `/home/delorenj/code/skillex/all-skills/delonet-daily-report/scripts/collectors/fleet_health.py`,
  tests `tests/test_fleet_health.py` (includes stubbed API-success and
  API-unavailable cases; unavailable API renders a partial section with a
  caveat rather than crashing — covered by the suite).
- `python3 -m unittest discover tests -k fleet_health`: **60 passed, OK**
  (2026-11-29).
- Live rendering: the 2026-11-27 report's fleet-health section (status
  `complete`) shows `candybars_enabled=138, candybars_total=225` metrics and
  renders externally pinned Hermes jobs as `scheduler=external
  (candybar-managed by dev-journal-nightly / jev-rollup-cadence / …)` — not
  ticker-owned.

## AC7 — Scheduled execution and effects

- Original first scheduled terminal results are joined to ledger history (AC1
  table; invocation ids in the ledger `verification` blocks).
- Current same-day chain (last fully successful day, Thu 2026-11-26):
  06:00 nightly success (4m07s), 06:15 ensure-nightly success, 06:30
  sync-daily-reports-to-s3 success — all `trigger=scheduled`.
- `sync-daily-reports-to-s3`: 34/34 scheduled runs success, incl. 11-27/11-28.
- `dev-journal-reconcile`: steady-state scheduled exit=3, matching the
  documented pre-existing invalid-date failure (`native_failing: true`,
  deviation recorded since 2026-09-24). Parity holds; not a new failure.
- **Current operational failure (out of scope to fix, recorded honestly):**
  `dev-journal-nightly` failed exit=1 on 2026-11-27 and 2026-11-28 after 13
  consecutive successful days (11-14 → 11-26). Cause per the published
  generation record: required report section `dev-activity` did not run —
  the collector cannot reach the Candystore events API
  (`http://127.0.0.1:8683/events…`, "Remote end closed connection") for two
  days running. `dev-journal-ensure-nightly` exit=3 on the same mornings is
  the downstream recovery pass reporting the same unpublished/invalid report.
  This is an upstream data-source outage in the report content, not a
  scheduling or migration defect: candybar fired both jobs on schedule and
  recorded terminal failures. Owner for the repair: Candystore service
  (port 8683 on big-chungus) / delonet-daily-report dev-activity collector;
  explicitly out of CAND-47 scope ("changing reporting content"; "fixing
  reconcile's pre-existing invalid-date failure").
- Nothing was manually invoked; all evidence above is scheduled-fire history.

## AC8 — Reviewable evidence and checks

- Spec updated: `spec-7-15-wave-9-dev-journal-and-reporting.md` reconciles the
  pending-first-fire note with the completed verifications (Spec Change Log +
  Verification note; frozen intent block untouched).
- Ledger: no mismatch found; no ledger edit needed (shared-ledger changes
  coordinated with CAND-50).
- New test: `tests/test_wave9_reporting_acceptance.py` — 12 passed, ruff clean.
  Live-API contract for all five definitions, jev-rollup TZ/failure route,
  chain ordering, scheduled-invocation terminal results.
- `uv run ruff check .`: clean (worktree).
- `uv run pytest -q --ignore=tests/integration` (worktree = clean main +
  this branch's files): 2357+ passed; **9 pre-existing failures on main
  @ 7f618e8, none from this branch**:
  - 6× `tests/test_cand50_repairs.py` — CAND-50 in-flight scope.
  - 2× `tests/test_context_sync.py`, 1× `test_watch_context_uses_native_watcher`
    — watcher/context-sync territory (CAND-51/CAND-53).
  - 1× `tests/test_scheduling_policy.py::test_rolled_back_native_clock_exact_exception_only`.
- Skillex suite (read-only run): 502 tests, 1 failure —
  `test_host_overlay.Delivery.test_no_host_owned_literals_in_the_module`
  ('DeLoSecrets' literal in `deliver.py` docstring), introduced after the
  Wave 9 collector change (last collector commit `74f8eab`); unrelated to
  fleet_health, owner: delonet-daily-report skill.
- `uv run candybar doctor --repo . --live --json` from the MAIN checkout:
  **exit 2** (could-not-audit is never green). No wave-9 finding. Retained
  real output in scratch (`cand47-doctor.json`); summary:
  - violations: `systemd:system:update-notifier-download.timer`,
    `systemd:system:update-notifier-motd.timer` (OS vendor timers,
    pre-existing, not wave 9; left visible, not disabled).
  - unknown: `hermes:earshot-pm:b0a35860840f` external execution without an
    enabled Candybar owner (pre-existing, other wave/repo).
  - approved exceptions listed unchanged (AD-22 watchdog etc.). Policy not
    weakened; nothing auto-disabled.

## Not done / blockers

- The 11-27/11-28 nightly exit=1 needs the Candystore events API repaired by
  its owner; the next natural 06:00 fire will show recovery in
  `candybar history dev-journal-nightly` once the data source is back.
- Pre-existing main-branch test failures above are owned by CAND-50/51/53;
  not widened into this branch.
- Independent review still required before landing (parent routes).
