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

The initial candidate left `systemd:intelliforia-client-health-monday.timer` at `cutover` with a null receipt. During review repair, the parent authorized the exact local-ledger verification command. `uv run candybar migrate verify systemd:intelliforia-client-health-monday.timer` exited 0; diff inspection confirmed **only Monday status, receipt and appended verification history changed**, with no runtime mutation. The entry now reads `verified`, invocation `a401a6d8-d4bd-5bde-8417-d542480fabef`, `at: 2026-11-02T13:30:00.567481Z` (terminal finish, not scheduled fire). Four actual scheduled terminal successes were sampled, newest first:

| invocation | scheduled fire (UTC) | result | runtime | memory peak | cpu_load |
|---|---|---|---|---|---|
| 54c24cd1-fb24-5da4-b851-45f7cae5c72f | 2026-11-23T13:30:00Z | success exit 0 | 391 ms | 45,305,856 B | 0.64 |
| 345c1737-9bb8-56ff-9ae1-083305ea575a | 2026-11-16T13:30:00Z | success exit 0 | 403 ms | 38,187,008 B | 0.56 |
| ff07712f-7a90-5d96-aa79-bda2fd899bc3 | 2026-11-09T13:30:00Z | success exit 0 | 252 ms | 47,943,680 B | 1.23 |
| a401a6d8-d4bd-5bde-8417-d542480fabef | 2026-11-02T13:30:00Z | success exit 0 | 344 ms | 34,213,888 B | 0.85 |

`a401a6d8-d4bd-5bde-8417-d542480fabef` is the first scheduled fire after cutover: tick `tick:29893770` is 2026-11-02T13:30:00Z, actual `startedAt=2026-11-02T13:30:00.112864+00:00`, `finishedAt=2026-11-02T13:30:00.567481+00:00`, `runtimeMs=344`. These are different measurements: runtime is the runner's measured activation, not necessarily API start-to-finish duration. Its ledger verification proves terminal execution, **not successful summary delivery**. No job was resumed or toggled; all four were found enabled, and there were no observed pauses/retirements to reverse.

### AC2 — API readback matches the contract

`candybar show` for all four (2026-11-29 ~09:2xZ / 04:2x EST): schedule, timezone America/New_York, runner `{kind: systemd, unit: <name>.service}` and state enabled exactly as the ledger records; jitter drops and Persistent→coalesce deviations remain recorded in the ledger and Monday's original non-persistent setting is kept (`deviations: []`, `Persistent=false` in the native schedule). DST pins in `tests/test_cand44_wave6_reconciliation.py` prove the registered crons keep local wall-clock across both transitions (04:15/05:30 at 09:15Z/10:30Z EST and 08:15Z/09:30Z EDT; Monday 08:30 → 13:30Z; staging 07:05 weekdays → 12:05Z EST / 11:05Z EDT). Runs counters at readback: pull-prod 34 invoked/34 succeeded, client-health 34/34, monday 5/5 (4 scheduled + the historical 10-26 manual smoke), staging 24/24. No discrepancy found.

### AC3 — no competing native clock; rollback retained

`systemctl --user list-timers --all` shows no intelliforia timer; each of the four timers is `disabled`/`inactive`. The ledger retains cutover evidence (register disabled → native retired → enabled, per-entry history) and usable rollback commands enabling by resolved unit-file path (AD-21). `disable_pending: false` on all four entries. No rollback is in flight, so the API-outage rollback caveat is not triggered.

### AC4 — tracked home, pushed; installer guards proven in an isolated sandbox

`git merge-base --is-ancestor 9ff09c5d origin/main` in `~/code/intelliforia` confirms the source-of-truth commit is pushed. `infra/pull-prod/` holds the service, the rollback timer and `intelliforia-repo-sync`. `tests/test_cand44_wave6_reconciliation.py` executes the real `infra/pull-prod/install.sh` and `infra/client-health/install.sh` against a stub `systemctl` with private HOME/XDG_CONFIG_HOME: both installers copy services (and rollback timers) but issue **no enable call**, print the candybar notice, and exit 1 with a WARNING when a timer is pretended enabled — a re-install cannot resurrect a retired timer. The client-health installer preserves an owner's `CLIENT_HEALTH_NOTIFY_CAIT=1` choice across re-install and defaults to `=0` otherwise; the staging timer file header and README carry the retired-by-candybar markers and the do-not-enable instruction. No live infrastructure was reinstalled for this proof.

### AC5 — service/script chain unchanged

`systemctl --user cat` on the four services shows the inventoried directives in force: pull-prod `SuccessExitStatus=75`, both `ExecStartPre` lines (log truncate + repo-sync), `ExecStartPost` refresh-data chain, `TimeoutStartSec=3600`, `Nice=10`, `IOSchedulingClass=idle`; nightly client-health `ExecStartPre` waits while `intelliforia-pull-prod.service` is active, `CLIENT_HEALTH_NOTIFY_CAIT=0`, `TimeoutStartSec=3600`; monday `--summary` with `TimeoutStartSec=300`; staging `track-main.sh` with `TimeoutStartSec=2700`. Each also shows `EnvironmentFile=-%t/candybar/inv/%n.env` — the systemd-runner's own drop-in, expected. **Documented discrepancy (comment-only):** the installed copies of `intelliforia-client-health.service`, `intelliforia-staging-track-main.service`, `intelliforia-pull-prod.{service,timer}` predate the 2026-10-26 tracked-home header edits, so their comment headers still describe pre-cutover timer-enable instructions; diffing live against the repo copies shows only comment-line differences — every functional directive is byte-identical. Re-running the installers refreshes the comments (and never enables timers); left as-is because touching live units is out of scope. The `op://` ntfy token resolution and Cait gating live in the unchanged `scripts/client_health.py` (`NTFY_URL = https://ntfy.delo.sh/Intelliforia`, `NTFY_TOKEN_REF = op://…`, Cait only when `CLIENT_HEALTH_NOTIFY_CAIT=1`).

### AC6 — SuccessExitStatus=75 verdict regression (isolated)

`tests/test_cand44_wave6_reconciliation.py` drives the real systemd runner against a stub `systemctl`/`journalctl`: `Result=success` with `ExecMainStatus=75` (systemd's own mapping under the unchanged unit's `SuccessExitStatus=75`) records a Candybar success with no journal fetch; a non-listed exit (`Result=exit-code`, `ExecMainStatus=1`) records a failure with the exit status and the journal tail for that invocation id. No live 75 was induced (it needs an unreachable droplet); no notification was sent and no secret was read.

### AC7 — terminal execution proven; intended-effect acceptance INCOMPLETE

No job was manually triggered. Exact API `GET /invocations/{id}` reads during repair yielded the following. Tick/fire is the nominal UTC minute decoded from `tickId`; actual start and finish are separate API timestamps. `runtimeMs` is the runner measure, not necessarily the API timestamp delta. All rows are `trigger=scheduled`, `result=success`, `exitCode=0`.

| job / sampled UUID | tick/fire UTC | actual startedAt → finishedAt (UTC) | runtimeMs / memoryPeakBytes / cpuSeconds |
|---|---|---|---|
| pull-prod `20cb6dcb-810d-5ead-9fa0-43135837af74` | 2026-11-29 09:15 (`tick:29932395`) | 09:15:00.097428 → 09:21:58.376474 | 418274 / 538234880 / 40.793583 |
| health `ac8e5a7c-96c1-5693-88b1-2421cb71b6d5` | 2026-11-28 10:30 (`tick:29931030`) | 10:30:00.045684 → 10:30:00.640878 | 545 / 41414656 / 0.261224 |
| monday `54c24cd1-fb24-5da4-b851-45f7cae5c72f` | 2026-11-23 13:30 (`tick:29924010`) | 13:30:00.161495 → 13:30:00.623250 | 391 / 45305856 / 0.250533 |
| staging `403f8e12-0a37-5c06-b31d-1778beea64d5` | 2026-11-27 12:05 (`tick:29929685`) | 12:05:00.031307 → 12:05:07.931343 | 7895 / 51699712 / 0.632251 |

Original scheduled ledger receipts were read individually, all terminal successes: pull `10fce7ac-3a66-5e1f-aa05-a21a21025566` (2026-10-27 start 08:15:00.108219Z, finish 08:21:40.452831Z, 400340 ms/460292096 B); health `646c98b6-b876-5e7f-bdd0-b26c5583acb3` (start 09:30:00.163258Z, finish 09:30:00.620239Z, 450 ms/39440384 B); staging `fa088f62-9a9f-5623-9c3f-cf4459deb2a4` (start 11:05:00.094923Z, finish 11:05:08.450285Z, 8350 ms/49856512 B). Their historical `cpuSeconds` is null (not zero); original cpuLoad values remain in the ledger. Monday's first receipt is detailed in AC1.

Bounded journal observations: nightly health 11-28 wrote a snapshot and reported no tripwires; staging 11-26 began a deploy of `a7cfb109` and image shipping. The short 11-27 staging runtime alone does **not** prove an already-on-main no-op; the initial inference is withdrawn.

**Parent-supplied independent recovery evidence (read-only worker):** existing `~/.local/state/intelliforia/pull-prod.log` records the Nov 29 invocation from 04:15-05:00 (09:15Z) through 09:21:58Z, matching `20cb6dcb-810d-5ead-9fa0-43135837af74`. It records completed local restore and staging refresh from the same dump, newest data age 0h, revision `7819ae59`, postrestore unauthenticated gate 401/authenticated application 200 and the refresh-complete message. This recovers the Nov 29 **pull-prod local+staging refresh effect**, without persisting any client content. It does **not** certify staging-track-main's separate invocation, no-op or health outcome.

**F1 / AC6 and AC7 unresolved:** clean Monday journal plus exit 0 does **not** prove summary delivery. The unchanged owning script's `run_summary()` ignores `deliver()`'s boolean and returns 0; a non-2xx opener response can make `send_ntfy()` return False silently. The isolated test exercises actual source with an empty synthetic snapshot, ntfy returning False and Cait denied, and demonstrates exit 0 with zero deliveries. The independent recovery worker checked `~/code/33GOD/monitoring/ntfy/config/server.yml`: cache duration is **24h**, Intelliforia has no cache rows, earliest retained any-topic entry is Nov 28, and server INFO logs contain aggregate statistics rather than per-publish audit receipts. Nov 2/23 Monday receipts have expired; no further historical recovery is claimed. No bodies, client content or secrets are persisted here, no notification was sent, and no owner script was fixed. AC6's scheduled token/delivery-path demonstration and AC7's Monday intended effect remain **NOT PASS**, regardless of terminal verification.

### AC8 — revised gates, required private-host acceptance and limits

Source consumers require `7819ae59a41a873f4a4d0f09d8f977be49d1fc1a` from IntelliForia. Every one of the 16 consumed paths (listed in `PRIVATE_FILES` in the test) must match its `git show REV:path` bytes and the revision must be an ancestor of `origin/main`; dirty/wrong-source inputs fail before execution. No private implementation code is committed. Installer executions use private copies/HOME/config and stub systemctl. Actual client-health consumers deny socket, urllib and subprocess boundaries, injecting synthetic in-memory transports only. Health waits consume parsed **active** ExecStartPre directives; active→active→idle waits twice, idle waits zero times; commenting out the directive is a checked negative control. The full private staging script runs with a restricted PATH, private locks and denied sync/ssh/git/docker/op/mise: active and activating stand down without sync, idle reaches the denied sync; removal of the guard demonstrably reaches denied sync. Actual `deliver()` at Cait env 0 produces zero Cait callbacks, while an inverted predicate in the private copy is caught. Required host rollback tests check independently specified absolute paths exist and their active timer directives match committed owner sources.

Required host command (missing/wrong source is failure, not skip):

```bash
CAND44_REQUIRE_PRIVATE=1 CAND44_SOURCE=/home/delorenj/code/intelliforia \
  uv run pytest -q tests/test_cand44_wave6_reconciliation.py
```

- New file required host mode: **34 passed** (1.28 s).
- Same required-mode prefix plus `tests/test_systemd_runner.py tests/test_migrate_ops.py tests/test_migrate_ledger_native.py tests/test_wave5_acceptance.py tests/test_wave1_acceptance.py tests/test_wave3_dst.py`: **193 passed, 7 skipped** (12.67 s; final rerun 9.03 s). Earlier run: **192 passed, 7 skipped, 1 failed** in existing `test_the_systemctl_client_is_registered_so_shutdown_can_reach_it` (shutdown timing returned spawn_error/None); unchanged rerun passed. No source repair was made for that timing-sensitive test.
- Public-CI simulation with absent source, no required flag: **16 passed, 18 skipped** (explicitly optional, not host acceptance).
- Required-mode missing-source and wrong-repo controls each exited **1**, one setup error, as expected (`required CAND44_SOURCE missing` / `required provenance object missing`).
- `uv run ruff check tests/test_cand44_wave6_reconciliation.py`: pass. The earlier working-tree-only `git diff --check` passed but missed a new blank EOF line already committed in the candidate: independent `git diff 7f618e8 HEAD --check` exited 2. The final checkpoint removes that blank line only. Whitespace-adjusted candidate rerun: **193 passed, 7 skipped (9.27 s)** and scoped ruff pass; `git diff 7f618e8 --check` passes against the full candidate contents. The committed checkpoint is additionally checked with `git diff 7f618e8 HEAD --check` before publication.
- Exact `uv run candybar doctor --repo . --live --json` re-run from **main checkout** during repair: **exit 2/status unknown**, repo pass; same two system update-notifier violations and earshot external-owner unknown, unchanged and visible. The earlier worktree audit is not substituted for this main-checkout requirement.
- Not run: full pytest/full-repo ruff, live installer or any manual job execution/notification transport. Parent reports independent new-file pytest **34 passed (1.43 s)** with `CAND44_REQUIRE_INTELLIFORIA=1`, and ruff pass; the enforced fail-closed mode remains `CAND44_REQUIRE_PRIVATE=1` as documented above.

**Independent review and preservation:** re-review of `fe0101cd5f0cc71d5c069ecc449c421a8f8a8a3b` returned **QUALITY PASS_WITH_NONBLOCKING_NIT** for branch preservation, **story INCOMPLETE (AC6/7)** and **no merge approval**; relevant suite review result was 193 passed/7 skipped. The sole whitespace nit is corrected in this checkpoint. The candidate is preserved on `origin/cand-44-wave6-reconcile-20261129`; resolve it with `git ls-remote origin refs/heads/cand-44-wave6-reconcile-20261129`. No main landing is authorized or claimed.

**Remaining gaps / executable next action:** notification-service/IntelliForia owner must capture **topic/status/time/message-ID metadata only**, within 24h after the **next natural Monday Nov 30, 2026 at 13:30Z** fire. No send, payload change or new schedule is permitted. Historical Nov 2/23 receipts are expired; do not retry their recovery or infer acceptance from exit 0. Separately, the IntelliForia staging owner must retrieve a completed revision/health result or explicit stand-down for staging-track-main's own scheduled invocation. Nov 29 pull local+staging refresh effect is now recovered, so it is no longer listed as a gap. Until Monday delivery and separate track-main effect evidence exist, AC6/7 remain incomplete: this is a durable checkpoint, **not completion**. Parent owns the hold/comment and later integration. No Plane write, live mutation or private-source edit occurred; worktree and branch are retained.

## CAND-44 supervised reconciliation refresh (2026-12-02, 11:02–11:08Z)

This dated section supersedes the **next-action/status** statements above, not
historical receipts or frozen intent. Started with clean owned recovery worktree
at `2dcf009d2210c6ec87b525aace3f5e0a377991c1`; merged current origin/main
`6459b176b4b97bb9a6adafa958e01a9b5c668dd7` using
`git pull --no-rebase origin main` in that worktree (merge `5e896941`).
No conflicts. Shared main and IntelliForia source/runtime changes belonging to
others were preserved. No board writes, manual runs, notifications, subscription
requests, installations, restarts, credentials reads or SSH commands were used.
Source commit is for independent parent review; no push/landing in this turn.

### Current definitions, scheduled terminals and effects (AC1–3, AC6–7)

Read-only local API definitions/runners still match all four ledger contracts:
America/New_York, unchanged cron and corresponding systemd service, enabled and
not archived. All four native timers are disabled/inactive; rollback files remain
available and `disable_pending` remains false. No ledger entry needed changing:
Monday's first scheduled receipt is already reconciled, and a later payload
failure does not erase that historical terminal verification. Existing first-fire
UUID joins and null historical CPU values above remain the evidence of first
execution. API `/schedule` next-fire reads: staging Dec 2 12:05Z, pull Dec 3
09:15Z, nightly Dec 3 10:30Z, Monday Dec 7 13:30Z. Broad registry windows exceeded
the API result/window limit (422); narrow job-time windows succeeded.

Exact `GET /invocations/{id}` reads (all scheduled; runtime is runner measure):

| job / UUID | actual start → finish UTC | result / exit | runtime ms / memory B / CPU seconds |
|---|---|---|---|
| pull `9f304821-ae67-5537-86b7-398f514c5872` | Dec 2 09:15:00.052592 → 09:15:03.077748 | fail / 1 | 3015 / 246853632 / 1.778059 |
| nightly `b9037d16-c485-56cb-8057-4db9571761db` | Dec 2 10:30:00.043374 → 10:30:01.444671 | success / 0 | 1392 / 66015232 / 0.416426 |
| Monday `5454e939-93bd-50f9-8ac1-2dba4f198ed9` | Nov 30 13:30:00.033381 → 13:30:00.299994 | success / 0 | 209 / 33665024 / 0.123610 |
| staging `f0974ed3-3c04-55f1-99bb-994393f7aada` | Dec 1 12:05:00.032488 → 12:05:07.313769 | success / 0 | 7275 / 46374912 / 0.620149 |

**New actual failure — pull-prod:** its existing truncated logfile contains this
Dec 2 run (04:15 EST), repo sync at `2f904f77`, followed by Heroku config-vars
access refusal (`Error ID: forbidden`), pull script nonzero status 2, and failed
mise task. This is an upstream permission prerequisite failure before refresh,
not a scheduler failure and not SuccessExitStatus=75. No current local/staging
refresh success is claimed. Dec 1's scheduled pull was terminal success
`4280416b-b40c-59ac-a206-b2fed2ca1ab6` (360130 ms, 495341568 B, 26.155510 CPU s),
but today's logfile truncation prevents independently recovering its payload
effect here. The prior Nov 29 local+staging refresh proof remains historical.
No credential inspection, permission repair or rerun was attempted.

**Nightly path demonstrated now (AC6):** systemd invocation
`e5d6aae9e9bc4d6999d52efa76fead08` starts/finishes within the API interval and
logs the Dec 2 snapshot at 10:30:01.293678Z. File metadata confirms the dated
snapshot write; state records `last_run_at=2026-12-02T10:30:00` and a successful
tripwire delivery at that same run time (no rule/client names or counts retained).
Unlike Dec 1's explicit no-tripwires journal outcome, Dec 2 did fire a tripwire.
A read-only SQLite query of the existing ntfy cache selected **only** message-ID,
time, event and published metadata: topic Intelliforia has accepted/published
message `mJiRVHqMi1yI`, time `2026-12-02T10:30:01Z`, event `message`, published=1.
This time/state/source join demonstrates the existing nightly ntfy path; it is
server acceptance, not a downstream-reader or Cait receipt. Both active health
units still have `CLIENT_HEALTH_NOTIFY_CAIT=0`; real deployed client-health bytes
match the checked pushed source, including unchanged ntfy destination and op://
resolution. No test send or token resolution was performed by this worker.

**Monday delivery still NOT PROVEN (AC7):** Nov 30 journal start/finish share
`USER_INVOCATION_ID=9d96b993b2d349c8a2a60892fdb97556` inside the API interval,
with no delivery metadata. The unchanged source still ignores `deliver(False)`.
Cache retention remains 24h; at Dec 2 11:03Z its earliest row was Dec 1 11:02Z,
and the Nov 30 13:29–13:32Z Intelliforia metadata query returns zero rows.
Existing ntfy Docker logs for that interval contain zero lines. Health state has
only `fired` and `last_run_at`, not Monday acceptance IDs. The dated snapshot is
not a delivery receipt. Bounded discovery stops here: no message bodies, private
DB copies, subscriber endpoints or speculative endless historical search.

**Staging gap recovered, as explicit no-op, not a new health check (AC7):** Dec 1
journal start and finish share `USER_INVOCATION_ID=517714dda99e4839b68c08a4d3395ce0`;
all script lines carry the same `_SYSTEMD_INVOCATION_ID`, inside the API interval.
At 12:05:07.139030–12:05:07.139384Z it records origin/main, droplet pin, image,
and running web/worker all at `abbf0eaa88f3bf5842a5567ed11c8212079ad169`, both
containers running, then **“staging already runs origin/main — nothing to do.”**
Systemd finishes at 12:05:07.306438Z. This proves this job's own scheduled
revision-equality stand-down, not the pull-prod postrestore check and not a fresh
HTTP health check. No staging deploy/SSH was induced to obtain it.

### Source probes, verification and AC map (AC4–5, AC8)

Private checkout HEAD/local origin/main are `abbf0eaa88f3bf5842a5567ed11c8212079ad169`;
remote main read via `git ls-remote` and deployed checkout HEAD are newer
`2f904f77abb2e364a69613b3cd5b9bc5e666085f`. Do not describe the private checkout
as latest main. All 16 consumed files are unchanged between the pinned local
pushed revision and the deployed checkout, and the pinned revision is deployed
HEAD ancestry. The unrelated dirty `infra/staging/refresh-data.sh` is not consumed
or edited. Tests now name the available pushed `abbf0eaa` revision honestly;
required mode still fails missing/wrong/unpushed provenance before execution.
Added two isolated real-source `send_ntfy` cases: synthetic reference resolver
and opener verify the actual destination, POST, authorization construction and
201 acceptance versus 503 refusal; socket/urllib/subprocess live boundaries are
denied. These synthetic responses are regression inputs, never live receipts.

- Required private relevant suite: **195 passed, 7 skipped (9.19 s)**:
  `CAND44_REQUIRE_PRIVATE=1 CAND44_SOURCE=/home/delorenj/code/intelliforia uv run pytest -q tests/test_cand44_wave6_reconciliation.py tests/test_systemd_runner.py tests/test_migrate_ops.py tests/test_migrate_ledger_native.py tests/test_wave5_acceptance.py tests/test_wave1_acceptance.py tests/test_wave3_dst.py`.
  Before adding the two cases, required new-file suite: 34 passed (1.69 s).
- `uv run ruff check tests/test_cand44_wave6_reconciliation.py`: pass.
- `git diff 6459b17 --check`: pass before this evidence append; full candidate
  whitespace and owned-path checks are repeated at commit.
- Exact doctor from **main checkout**, `uv run candybar doctor --repo . --live --json`:
  **exit 2/status unknown**, repo pass; update-notifier-download.timer and
  update-notifier-motd.timer violations; earshot-pm external execution without
  enabled Candybar owner unknown. Findings preserved, no policy changes.
- Not run: full pytest/full-repo ruff, live installer, manual job/notification,
  live failure induction. Independent spec/quality review remains parent-owned.

AC status: **1–5 supported** by retained receipts plus current definitions/native
checks and re-executed required source/runner/installer probes; **6 supported** by
the isolated success/failure regression, source consumer tests and newly joined
natural nightly server acceptance; **7 incomplete** (Monday acceptance missing,
Dec 2 prod refresh actually failed; staging own no-op now recovered);
**8 candidate checks recorded, independent review pending**. No AC was weakened.

### Durable prerequisite handoff — do not repeat anonymous lifecycle:blocked

Read-only owning-board discovery found **INT-406**, “Nightly client health with
three tripwires to Cait”, Ready for Testing,
<https://trello.com/c/NzQaHNAz>. Its owner is the correct prerequisite for retaining
Monday acceptance metadata, without enabling Cait: obtain natural Monday Dec 7
13:30Z topic/time/status/message-ID before Dec 8 13:30Z expiry, or explicitly
record the failed delivery; retain it durably against the exact Candybar and
systemd invocation. Parent should arrange a bounded Candybar-owned evidence
capture/monitor through that owner (not a native timer/poll loop), or obtain an
owner-side durable acceptance receipt implementation in the INT-406 scope.
This worker did not create or schedule such a capture. Trello INT-406 is not a
Plane `blocked_by` relation by itself: parent must use an actionable tracked
prerequisite/bridge or monitored external dependency, not just reapply a label.

The separate current pull-prod failure needs an IntelliForia operations-owned
prerequisite: restore the job's authorized Heroku config-vars access and then
verify the **next natural** local+staging refresh, no manual pull. Bounded INT
board title discovery found no matching open pull-prod repair ticket; do not
mislabel an unrelated security ticket as that blocker. Parent should file/route
that exact prerequisite on the owning board (and retain a Plane dependency
bridge if required by Krebs). No reserved permission repair is authorized here.
INT-368 (<https://trello.com/c/fPssOpp4>), the existing morning-staging owner ticket,
was read; its revision-equality acceptance relates to the recovered stand-down,
so staging evidence is no longer an anonymous outstanding dependency.
</content>
