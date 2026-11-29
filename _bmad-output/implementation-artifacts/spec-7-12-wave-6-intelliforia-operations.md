---
title: 'Story 7.12: Wave 6 — IntelliForia operations (4 jobs)'
type: 'feature'
created: '2026-10-26'
status: 'done'
route: 'dispatch'
review_loop_iteration: 0
baseline_commit: '8576544'
context:
  - '{project-root}/_bmad-output/planning-artifacts/architecture/architecture-candybar-2026-10-25/ARCHITECTURE-SPINE.md'
  - '{project-root}/_bmad-output/planning-artifacts/cron-inventory.md'
  - '{project-root}/_bmad-output/implementation-artifacts/epic-7-context.md'
  - '{project-root}/deploy/migration/README.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** The IntelliForia nightly chain (prod pull 04:15 → client health 05:30 → weekday staging track-main 07:05, plus the Monday 08:30 health summary) runs on four hand/user-maintained systemd timers. Epic 7 moves every migrate-classified job onto candybar with wall-clock semantics preserved (America/New_York; DST ends 2026-11-01) and every cutover reversible through the AD-21 ledger.

**Approach:** migrate all four as `systemd`-runner candybars (AD-18: the `.service` units stay byte-identical — Environment, SuccessExitStatus=75, ExecStartPre/Post chains, TimeoutStartSec, Nice/IOSchedulingClass all stay in force; only the `.timer` units retire). Record each in `deploy/migration/ledger.yaml`, change the source of truth in IntelliForia/intelliforia so a re-install cannot resurrect a timer (commit+push), then `candybar migrate cutover` per job. Internal jobs (the two client-health jobs) get one manual `candybar run` smoke; external-side-effect jobs (pull-prod, staging-track-main) verify by first scheduled fire only.

## Boundaries & Constraints

**Always:** cron + tz exactly as inventoried (`15 4 * * *`, `30 5 * * *`, `30 8 * * 1`, `5 7 * * 1-5`, all America/New_York); runner `{kind: systemd, unit: <name>.service}`; cutover only via `candybar migrate` (register disabled → retire native → enable); ledger committed after every state change; owning-repo changes committed and pushed BEFORE cutover with the sha in `source_of_truth.commit`; `RandomizedDelaySec` drops recorded as deviations; never both schedulers live, never neither.

**Never:** editing the four `.service` units' behavior; `candybar run` on pull-prod or staging-track-main; touching the Hermes gateway; redeploying the candybar container (no daemon code changes in this story); migrating excluded jobs.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| normal cutover | timer active, far from fire | candybar registered disabled → timer disabled → candybar enabled; ledger `cutover` | any failure after native touch auto-restores the timer |
| pull-prod exits 75 | droplet unreachable during ExecStartPost | systemd `Result=success` (SuccessExitStatus=75) → candybar `success` | runner reads `Result`; unit unchanged |
| client-health fires while pull-prod runs | pull-prod.service active | unit's ExecStartPre waits it out (unchanged unit) | n/a |
| staging fires while pull-prod runs | refresh active | track-main.sh stands down for the day (unchanged) | n/a |
| manual run of client-health | pull-prod idle, prod copy fresh (<30h) | success, snapshot written, ntfy sent | fail → rollback via ledger |
| re-install of client-health | install.sh re-run | services refreshed, timers NOT re-enabled | notice printed |
| reboot catch-up | machine slept through 04:15 | candybar misfire coalesce-to-latest replaces Persistent=true | recorded deviation-free (AD-6 mapping) |

</frozen-after-approval>

## Code Map

- `deploy/migration/ledger.yaml` (this repo) — four new entries, ids `systemd:intelliforia-pull-prod.timer`, `systemd:intelliforia-client-health.timer`, `systemd:intelliforia-client-health-monday.timer`, `systemd:intelliforia-staging-track-main.timer`, wave `7.12`. Driven by `uv run candybar migrate {plan --write, cutover}`; the CLI fills `unit_file` and default disable/rollback commands (`disable --now <timer>` / `enable --now <resolved unit file>`, AD-21 path-form for systemd 257).
- `src/candybar/migration/ops.py` — cutover/verify/rollback verbs (reuse, do not modify).
- `src/candybar/executor/systemd_runner.py` — installs each unit's `50-candybar.conf` drop-in and holder reference on first start; verdict from `Result`/`ExecMainStatus` (SuccessExitStatus=75 → `Result=success`); metering from `MemoryPeak`/`CPUUsageNSec` (reuse, do not modify).
- IntelliForia/intelliforia (`~/code/intelliforia`, origin IntelliForia/intelliforia, branch main):
  - `infra/pull-prod/systemd/intelliforia-pull-prod.{service,timer}` (NEW) — tracked home for the hand-maintained units (copied verbatim from `~/.config/systemd/user/`); `infra/pull-prod/install.sh` (NEW) installs the service (and `intelliforia-repo-sync` to `~/.local/bin` if absent) and explicitly does NOT enable the timer.
  - `infra/client-health/install.sh` — stop copying/enabling the two timers; install `.service` files only (keep the CLIENT_HEALTH_NOTIFY_CAIT=1 preservation), print the candybar notice.
  - `infra/staging/README.md` + `infra/staging/systemd/intelliforia-staging-track-main.timer` — install block drops `enable --now …timer`; timer file header marks it retired-by-candybar (kept for rollback).
  - `mise.toml` comment at `staging:track-main` — note candybar scheduling.
- Live units (`systemctl --user cat`): pull-prod (OnCalendar 04:15, RandomizedDelaySec=15m, Persistent, SuccessExitStatus=75, log file under ~/.local/state/intelliforia/), client-health (05:30, jitter 300, ExecStartPre waits on pull-prod, `CLIENT_HEALTH_NOTIFY_CAIT=0`, script reads ntfy token via `op read` at runtime), client-health-monday (Mon 08:30 America/New_York), staging-track-main (Mon..Fri 07:05, Persistent).
- Secrets: no env changes — the script's `op read op://DeLoSecrets/…` runs inside the unchanged unit with its existing PATH.

## Tasks & Acceptance

**Execution:**
- [x] Confirm foundations live: `/healthz` 200, `candybar-executor.service` active, `deploy-smoke-systemd` canary succeeding with metering (17:00Z run, memory 3.0 MB)
- [x] intelliforia repo: `infra/pull-prod/` tracked home + install.sh; `infra/client-health/install.sh` stops enabling timers; staging README/timer/mise comment updated; commit + push (9ff09c5d)
- [x] Ledger: add 4 entries (wave 7.12), `plan --write`, record the intelliforia commit sha, commit ledger (d14d229)
- [x] Cut over all four jobs with `candybar migrate cutover`; commit ledger (0b0b1c7)
- [x] Manual `candybar run` smoke for `intelliforia-client-health` and `intelliforia-client-health-monday` (internal); both succeeded
- [x] Spec + sprint-status updates; commit + push candybar

**Acceptance (from epics.md Story 7.12):**
- Ordering holds: pull-prod 04:15 → client-health 05:30 (ExecStartPre wait intact — unit unchanged) and staging-track-main 07:05 weekdays stands down while pull-prod is active
- pull-prod units have a tracked home in IntelliForia/intelliforia `infra/` before cutover; all intelliforia changes committed and pushed
- `SuccessExitStatus=75` maps to candybar success; a non-listed exit maps to fail (via systemd `Result`, unit unchanged)
- `CLIENT_HEALTH_NOTIFY_CAIT=0` and the `op://` ntfy token flow preserved verbatim (units untouched; script resolves via `op` on its existing PATH)
- staging-touching jobs (pull-prod, staging-track-main) verify by first scheduled fire only — never manually run

## Implementation Notes

- Wave-5 dependency ("Given Wave 5 done") is not met (ledger is empty; waves run concurrently per the orchestrator). Proceeding: nothing in wave 6 depends on wave 5's jobs, and the intra-chain ordering is preserved by the unchanged units.
- Cutover window: all four next native fires are ≥15h out at cutover time (13:1x EDT); the 2-minute guard is nowhere near binding.
- `intelliforia-client-health.timer` installed copy is a plain file (not a `systemctl link`), but rollback still enables by resolved path per the AD-21 default.

## Results (2026-10-26)

**Cutovers (all four, one scheduler each at every step):**

| inventory id | candybar | id | first fire |
|---|---|---|---|
| systemd:intelliforia-pull-prod.timer | intelliforia-pull-prod | 01a17938-39bc-74a6-a5d3-26e2d01f9f75 | Tue 04:15 EDT (2026-10-27T08:15Z) |
| systemd:intelliforia-client-health.timer | intelliforia-client-health | 01a17938-56bc-7741-aba0-83c8ba8cf906 | Tue 05:30 EDT |
| systemd:intelliforia-client-health-monday.timer | intelliforia-client-health-monday | 01a17938-5cb9-7594-a7a6-f6a3e96e3a4b | Mon 2026-11-02 08:30 EST (13:30Z — correct across the Nov 1 DST end) |
| systemd:intelliforia-staging-track-main.timer | intelliforia-staging-track-main | 01a17938-6222-7abf-b39e-41495eff680f | Tue 07:05 EDT |

**Verification:**
- Foundations live before cutover: `/healthz` 200, `candybar-executor.service` active, `deploy-smoke-systemd` canary succeeding with metering (17:00Z, memory 3.0 MB).
- `migrate status --wave 7.12 --probe`: all four `cutover`, candybar enabled, native=retired.
- Manual runs (internal jobs): `intelliforia-client-health` success in 1.3 s (journal: "health snapshot … (12 organizations)", "no tripwires fire today"), metered memory 39 MB / cpu 0.53; `intelliforia-client-health-monday` success, exit 0, metered 36 MB. Both ran through the candybar drop-in/holder path on the unchanged units.
- External jobs (pull-prod, staging-track-main) were NOT manually run (AD-21); their first scheduled fires tomorrow morning are the proof. Ledger `verify` stays pending for all four until then.

**Commits:** intelliforia 9ff09c5d (source of truth); candybar d14d229 (plan), 0b0b1c7 (cutover ledger).

## Independent Review (2026-10-26)

Review layers ran inline (no subagent capability in this session — same documented deviation as 7.1-7.6).

- **AC1 (ordering):** schedules registered exactly as inventoried; the ExecStartPre wait and track-main stand-down live in the unchanged units/scripts. Holds by construction; observable at tomorrow's 04:15/05:30/07:05 fires.
- **AC2 (tracked home + pushed):** infra/pull-prod/ created with verbatim unit copies + repo-sync; install.sh refuses (exit 1, warning) to leave an enabled timer outside a rollback. Holds.
- **AC3 (SuccessExitStatus=75):** the systemd runner's verdict comes from the unit's `Result` property (systemd_runner.py), and systemd reports `success` for exit 75 under `SuccessExitStatus=75`. The unit is unchanged, so the mapping is systemd's own. Holds by construction; a live 75 needs an unreachable droplet and was not forced.
- **AC4 (env preserved):** `CLIENT_HEALTH_NOTIFY_CAIT=0` is a unit `Environment=` line (untouched); the ntfy token is `op read` by the script at runtime over the unit's PATH (untouched). The manual run exercised exactly this path and succeeded.
- **AC5 (no manual runs of staging-touching jobs):** honored.
- **Rejected candidate finding:** pull-prod's RandomizedDelaySec=15m drop means the candybar fires at 04:15 sharp where the timer fired 04:15-04:30. Recorded as an accepted deviation in the ledger (the jitter existed to avoid hammering prod at a round number alongside on-the-hour jobs; 04:15 is not on the hour and the inventory classified the job migrate with the cron `15 4 * * *`).
- **Rejected candidate finding:** both client-health manual runs started in the same second. They are distinct units with no shared lock; the nightly pull-prod ordering guard only matters against pull-prod, which was idle. Not a defect.

**Deferred:** none. Ledger `verify` for the four entries completes at their first scheduled fires (orchestrator/owner follow-up; external jobs tracked in the story's pendingFirstFire report).

## CAND-44 reconciliation (read-only evidence, 2026-11-29 UTC)

Reconciliation of the existing wave-6 delivery against the ticket's eight acceptance criteria. No cutover, run, resume, restart or other live mutation was performed; every check below is a read-only API/systemctl/journal observation, a ledger read, or an isolated fixture test. Branch `cand-44-wave6-reconcile-20261129` (worktree `.worktrees/cand-44-wave6-reconcile-20261129`), base `7f618e8`.

### AC1 — Monday verification gap resolved from actual scheduled history

The ledger entry `systemd:intelliforia-client-health-monday.timer` still reads `status: cutover` with a null verification receipt. API history (`candybar history intelliforia-client-health-monday --json`) shows the receipt exists in fact — four scheduled terminal successes since cutover, newest first:

| invocation | scheduled fire (UTC) | result | runtime | memory peak | cpu_load |
|---|---|---|---|---|---|
| 54c24cd1-fb24-5da4-b851-45f7cae5c72f | 2026-11-23T13:30:00Z | success exit 0 | 391 ms | 45,305,856 B | 0.64 |
| 345c1737-9bb8-56ff-9ae1-083305ea575a | 2026-11-16T13:30:00Z | success exit 0 | 403 ms | 38,187,008 B | 0.56 |
| ff07712f-7a90-5d96-aa79-bda2fd899bc3 | 2026-11-09T13:30:00Z | success exit 0 | 252 ms | 47,943,680 B | 1.23 |
| a401a6d8-d4bd-5bde-8417-d542480fabef | 2026-11-02T13:30:00Z | success exit 0 | 344 ms | 34,259,968 B | 0.85 |

`a401a6d8…` at 2026-11-02T13:30Z is the first scheduled fire after `cutover_at` — exactly the 13:30Z instant the cutover record predicted (Monday 08:30 EST after the 2026-11-01 DST end). The join to the ledger's `verification` block is recorded here; the ledger write itself (`migrate verify` semantics) is a shared-ledger edit deferred to the parent/ledger-owner coordination per the ticket's scope note. No pass was fabricated and no job was resumed or toggled; all four jobs were found enabled and healthy, so there were no intentional pauses or retirements to preserve.

### AC2 — API readback matches the contract

`candybar show` for all four (2026-11-29 ~04:2xZ): schedule, timezone America/New_York, runner `{kind: systemd, unit: <name>.service}` and state enabled exactly as the ledger records; jitter drops and Persistent→coalesce deviations remain recorded in the ledger and Monday's original non-persistent setting is kept (`deviations: []`, `Persistent=false` in the native schedule). DST pins in `tests/test_cand44_wave6_reconciliation.py` prove the registered crons keep local wall-clock across both transitions (04:15/05:30 at 09:15Z/09:30Z EST and 08:15Z/08:30Z EDT; Monday 08:30 → 13:30Z; staging 07:05 weekdays → 12:05Z EST / 11:05Z EDT). Runs counters at readback: pull-prod 34 invoked/34 succeeded, client-health 34/34, monday 5/5 (4 scheduled + the historical 10-26 manual smoke), staging 24/24. No discrepancy found.

### AC3 — no competing native clock; rollback retained

`systemctl --user list-timers --all` shows no intelliforia timer; each of the four timers is `disabled`/`inactive`. The ledger retains cutover evidence (register disabled → native retired → enabled, per-entry history) and usable rollback commands enabling by resolved unit-file path (AD-21). `disable_pending: false` on all four entries. No rollback is in flight, so the API-outage rollback caveat is not triggered.

### AC4 — tracked home, pushed; installer guards proven in an isolated sandbox

`git merge-base --is-ancestor 9ff09c5d origin/main` in `~/code/intelliforia` confirms the source-of-truth commit is pushed. `infra/pull-prod/` holds the service, the rollback timer and `intelliforia-repo-sync`. `tests/test_cand44_wave6_reconciliation.py` executes the real `infra/pull-prod/install.sh` and `infra/client-health/install.sh` against a stub `systemctl` with private HOME/XDG_CONFIG_HOME: both installers copy services (and rollback timers) but issue **no enable call**, print the candybar notice, and exit 1 with a WARNING when a timer is pretended enabled — a re-install cannot resurrect a retired timer. The client-health installer preserves an owner's `CLIENT_HEALTH_NOTIFY_CAIT=1` choice across re-install and defaults to `=0` otherwise; the staging timer file header and README carry the retired-by-candybar markers and the do-not-enable instruction. No live infrastructure was reinstalled for this proof.

### AC5 — service/script chain unchanged

`systemctl --user cat` on the four services shows the inventoried directives in force: pull-prod `SuccessExitStatus=75`, both `ExecStartPre` lines (log truncate + repo-sync), `ExecStartPost` refresh-data chain, `TimeoutStartSec=3600`, `Nice=10`, `IOSchedulingClass=idle`; nightly client-health `ExecStartPre` waits while `intelliforia-pull-prod.service` is active, `CLIENT_HEALTH_NOTIFY_CAIT=0`, `TimeoutStartSec=3600`; monday `--summary` with `TimeoutStartSec=300`; staging `track-main.sh` with `TimeoutStartSec=2700`. Each also shows `EnvironmentFile=-%t/candybar/inv/%n.env` — the systemd-runner's own drop-in, expected. **Documented discrepancy (comment-only):** the installed copies of `intelliforia-client-health.service`, `intelliforia-staging-track-main.service`, `intelliforia-pull-prod.{service,timer}` predate the 2026-10-26 tracked-home header edits, so their comment headers still describe pre-cutover timer-enable instructions; diffing live against the repo copies shows only comment-line differences — every functional directive is byte-identical. Re-running the installers refreshes the comments (and never enables timers); left as-is because touching live units is out of scope. The `op://` ntfy token resolution and Cait gating live in the unchanged `scripts/client_health.py` (`NTFY_URL = https://ntfy.delo.sh/Intelliforia`, `NTFY_TOKEN_REF = op://…`, Cait only when `CLIENT_HEALTH_NOTIFY_CAIT=1`).

### AC6 — SuccessExitStatus=75 verdict regression (isolated)

`tests/test_cand44_wave6_reconciliation.py` drives the real systemd runner against a stub `systemctl`/`journalctl`: `Result=success` with `ExecMainStatus=75` (systemd's own mapping under the unchanged unit's `SuccessExitStatus=75`) records a Candybar success with no journal fetch; a non-listed exit (`Result=exit-code`, `ExecMainStatus=1`) records a failure with the exit status and the journal tail for that invocation id. No live 75 was induced (it needs an unreachable droplet); no notification was sent and no secret was read.

### AC7 — scheduled results plus intended-effect evidence

No job was manually triggered. Recent natural scheduled fires and their effects, from API history and read-only journals (correlated by service, cadence and timestamps; the API is the source for terminal/metering):

| job | latest sampled scheduled success (UTC) | metering | effect readback |
|---|---|---|---|
| pull-prod | 2026-11-29T08:15Z (04:15 EST) | 6m58s, 513.3 MB peak, cpu_load 0.10 (journal: consumed 40.8 s CPU) | journal start/finish of the prod-dump rebuild; the staging data refresh runs in the unchanged `ExecStartPost` |
| client-health | 2026-11-28T10:30Z (05:30 EST) | 545 ms, 39.5 MB, cpu_load 0.48 | journal: `health snapshot: …/2026-11-28.json (12 organizations)`, `no tripwires fire today` |
| client-health-monday | 2026-11-23T13:30Z | 391 ms, 45.3 MB, cpu_load 0.64 | journal start/finish; the per-client summary is delivered to the ntfy topic by the unchanged script (prints only on skip/failure paths), so a clean journal plus exit 0 is the bounded evidence — no notification was induced |
| staging-track-main | 2026-11-27T12:05Z | 7.9 s, 49.3 MB, cpu_load 0.08 | 11-26 journal shows the real deploy path (`repo-sync` to `a7cfb109`, pin/image/container labels compared, "staging is not on origin/main — deploying", preflight, image build/ship); the 7.9 s runs are the already-on-main no-op path |

Historical receipts for the three `verified` entries remain the ledger's recorded invocations (`10fce7ac…`, `646c98b6…`, `fa088f62…`); Monday's historical receipts are the table in AC1. Registration/dispatch alone is not claimed as proof anywhere.

### AC8 — checks run, and checks not run

- `uv run pytest -q tests/test_cand44_wave6_reconciliation.py tests/test_systemd_runner.py tests/test_migrate_ops.py tests/test_migrate_ledger_native.py tests/test_wave5_acceptance.py tests/test_wave1_acceptance.py tests/test_wave3_dst.py` — **185 passed, 7 skipped** (8.61 s). The new file alone: **26 passed** (0.63 s). All fixtures are private; no test touches live sends, services or the registry.
- `uv run ruff check tests/test_cand44_wave6_reconciliation.py` — clean.
- `uv run candybar doctor --repo . --live --json` from this checkout — **exit 2 (status unknown)**: repo check passes; machine violations `systemd:system:update-notifier-download.timer` and `systemd:system:update-notifier-motd.timer` and unknown ownership `hermes:earshot-pm:b0a35860840f` remain visible — the same pre-existing findings CAND-43 recorded on 2026-11-29 earlier; none involves the wave-6 jobs and none was silenced or disabled. Exit 2 is "could not audit", never green; remote hosts, other users' crontabs and n8n-without-export stay outside its audit.
- Not run: the full pytest suite and full-repo ruff (no daemon/policy code changed; scoped selection above covers the touched paths), any live installer re-run, any `candybar run`.

**Remaining actions (owner):** (1) apply the ledger `verify` join for `systemd:intelliforia-client-health-monday.timer` (invocation `a401a6d8-d4bd-5bde-8417-d542480fabef`, scheduled success 2026-11-02T13:30Z) — shared-ledger edit, parent/ledger-owner coordination; (2) independent spec and quality review of this candidate; (3) push/merge after review — parent-owned. No Plane state, labels or assignee were changed.
</content>
