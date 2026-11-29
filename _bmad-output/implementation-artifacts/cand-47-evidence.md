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
Actual read-only API `GET /schedule?from=2026-11-29T11:00:00Z&to=2026-11-29T11:31:00Z`
returned three unskipped rows: `dev-journal-nightly` 11:00Z (06:00 EST),
`dev-journal-ensure-nightly` 11:15Z (06:15 EST), and
`sync-daily-reports-to-s3` 11:30Z (06:30 EST). This confirms the next-fire
order, not dependency or report delivery. Recorded deviations (Persistent/misfire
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
- Deterministic tests cover live-response parsing, HTTP 403/500, malformed
  JSON/schema and running scheduled invocations without connecting to a host.
  Read-only live checks (including jev-rollup route) require explicit
  `CANDYBAR_WAVE9_LIVE=1`; connection refusal skips, HTTP/malformed fails.
- Operation: API readback reported 4853 invoked, 4852 succeeded, one failed;
  latest fires (05:00, 05:10 EST 2026-11-29) success. The historical 644-mode
  first manual run is recorded in the ledger; this readback alone does not join
  that particular failure to its invocation. No live fault injected or test
  notification sent.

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

## AC7 — BLOCKED: scheduled execution and effects

- Original first scheduled terminal results are joined to ledger history (AC1
  table; invocation IDs in ledger `verification` blocks). This is historical,
  not proof of current report effects.
- One same-day scheduled chain, **2026-11-26 for report date 2026-11-25**,
  from API `/candybars/{id}/invocations?limit=10`:
  `dev-journal-nightly` 11:00:00Z/06:00 EST success exit=0,
  ID `a7b0f18e-f7d0-5caa-bc64-811e6304f430`;
  `dev-journal-ensure-nightly` 11:15:00Z/06:15 EST success exit=0,
  ID `e0e893ca-972b-5f20-8422-276bf78b7e9c`;
  `sync-daily-reports-to-s3` 11:30:00Z/06:30 EST success exit=0,
  ID `d692db11-5af9-519b-b16c-a18f34dbdca4`. These are terminal
  invocation receipts, **not** proof that all desired effects occurred.
- The date-keyed local report marker
  `archive/2026/11/2026-11-25/current.json` points to generation
  `764b9e7b835746c2aefb12b4c112ae44`; its generation `report.json`
  declares report date `2026-11-25`. The matching date's
  `artifacts/2026-11-25/deliveries.json` has `ok=true` vault, Slack and S3
  receipts for that same generation. These date/generation joins are available
  effects evidence; **the per-invocation-to-generation linkage was not
  verified**, nor was an independent remote S3 object readback. Treat complete
  AC7 effect attribution as blocked, not passed.
- `sync-daily-reports-to-s3`: API summarized 34/34 invocations successful;
  11-27 and 11-28 scheduled receipts succeeded. Exit 0 is not remote object
  verification.
- `dev-journal-reconcile`: scheduled exit=3 matches historical ledger
  invalid-legacy-date parity, but **current stderr/date signature was not
  inspected**. `native_failing: true` alone is insufficient to pass a current
  failure as identical; retain this as an unverified current-parity gap.
- **Current report blocker:** nightly exit=1 on 11-27 and 11-28, and
  ensure-nightly exit=3 on both mornings. Published report records identify
  required `dev-activity` collection failure during **deep pagination** of
  the Candystore `/events` endpoint at offsets 35000/33000 respectively:
  "Remote end closed connection without response". This does *not* establish
  a whole-service outage; earlier pages may have succeeded. Candybar dispatched
  on schedule but a valid report was not produced. Owner: Candystore events
  deep-pagination path and delonet-daily-report dev-activity collector. Repair
  of reporting content is outside CAND-47; do not manually rerun generators.
- No manual job invocation in this reconciliation. After owner repair,
  read the next natural scheduled history and generation/distribution/mirror
  receipts, join them by date and generation, and verify current reconcile
  exit-3 signature separately before accepting AC7.

## AC8 — Reviewable evidence and checks

- Spec updated: `spec-7-15-wave-9-dev-journal-and-reporting.md` reconciles the
  pending-first-fire note with the completed verifications (Spec Change Log +
  Verification note; frozen intent block untouched).
- Ledger: no mismatch found; no ledger edit needed (shared-ledger changes
  coordinated with CAND-50).
- New test: `tests/test_wave9_reporting_acceptance.py` — deterministic
  HTTP/schema/active-invocation checks by default; read-only API checks only
  with `CANDYBAR_WAVE9_LIVE=1`. A terminal scheduled receipt is not an
  effects assertion.
- `uv run ruff check tests/test_wave9_reporting_acceptance.py`: targeted
  lint; repo-wide ruff was **not clean** on main or this branch (102 existing
  findings reported, not enumerated here).
- Initial pytest attempt with `-x` stopped at the first unrelated
  `test_cand50_repairs.py` failure after **416 passed, 1 failed** (exit status
  of pytest was masked by the shell output pipe, so do not treat as full-suite
  status). A later run deselecting that case reported **2357 passed, 89
  skipped, 9 failed, 1 deselected**; the listed failures from a separate
  grep run total **10**, not nine (6× `test_cand50_repairs.py`, 3×
  `test_context_sync.py`, 1× `test_scheduling_policy.py`). These runs were
  not retained as untruncated full logs, and initial pipe-exit masking means
  **full-suite baseline attribution is incomplete**, not a verified pass.
  Focused Wave 9 and migration/runner checks below are the repeatable gate.
- Focused current gate (2026-11-29):
  `uv run pytest -q tests/test_wave9_reporting_acceptance.py
  tests/test_migrate_ledger_native.py tests/test_migrate_ops.py
  tests/test_exec_runner.py tests/test_systemd_runner.py
  tests/test_hermes_runner.py tests/test_runner_integration.py
  tests/test_executor_runner_dispatch.py` → **exit 0, 200 passed,
  25 skipped**. `CANDYBAR_WAVE9_LIVE=1 uv run pytest -q
  tests/test_wave9_reporting_acceptance.py` → **exit 0, 20 passed**;
  read-only live tests prove definitions and terminal scheduled receipt
  existence only, not report/distribution effects. `uv run ruff check
  tests/test_wave9_reporting_acceptance.py` → **exit 0, All checks passed**.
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

- The 11-27/11-28 nightly exit=1 needs investigation/repair of deep
  pagination on Candystore `/events` at offsets 35000/33000 (Candystore and
  delonet-daily-report dev-activity collector owners); do not call the entire
  service down. Observe the next natural scheduled 06:00/06:15/06:30 chain,
  join its effects and inspect reconcile failure signature before AC7 passes.
- Earlier broad-suite attempts are incomplete/unreliable as a gate; targeted
  repeatable checks and exact exits are recorded below. The unrelated failure
  families belong to CAND-50/51/53; no code touched there.
- Independent re-review of this repaired candidate still required before landing.

## Independent review and repair of candidate `0c15035`

Review findings: (1) AC7 was incorrectly called passing on invocation success
without effect joins or current healthy generation; (2) a deep-pagination
connection close was overstated as whole Candystore outage; (3) 9-failure
summary disagreed with ten named failures and an output pipe masked exit
status; (4) live probes skipped HTTP 403/500 because `HTTPError` subclasses
`OSError`, and the suite had no deterministic API contract cases; (5) the
next-fire claim had no API readback. This revision makes AC7 blocked, records
exact 11-26 invocation IDs plus available date/generation receipts with limits,
adds actual `/schedule` next-fire rows, scopes live checks to explicit opt-in,
and uses deterministic 403/500, malformed-response and active-run tests. No
independent second review yet; this is a checkpoint for the parent to route.
