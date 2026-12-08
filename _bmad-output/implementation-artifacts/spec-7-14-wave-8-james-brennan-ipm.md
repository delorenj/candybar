---
title: 'Story 7.14: Wave 8 — James Brennan / IPM'
type: 'feature'
created: '2026-10-26'
status: 'done'
route: 'dispatch'
review_loop_iteration: 0
baseline_commit: '216657b461cd32d02da41fde9dc30f8cedaeab10'
context:
  - '{project-root}/_bmad-output/implementation-artifacts/epic-7-context.md'
  - '{project-root}/_bmad-output/planning-artifacts/cron-inventory.md'
  - '{project-root}/deploy/migration/README.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** The 8 James Brennan / IPM jobs run on hand-installed or installer-managed systemd user timers; they are unmetered, uninventoried, and their installers would resurrect the timers on re-run. Story 7.14 moves them onto candybar with ordering preserved (`ipm-metrics` :00/:05… → `ipm-internal-dashboard` +1 min; `james-brennan-nightly-suite` 03:11 → `james-brennan-nightly-fix` 04:23).

**Approach:** Give the untracked units a tracked home and resolve the ipm-observability worktree; patch the four james-brennan installers and the skillex `activity-report install-timer` path so re-installs never re-enable the timers; then drive all 8 through `candybar migrate` (plan --write, commit, cutover, verify) as `systemd`-runner candybars — only the `.timer` units retire, the `.service` units stay untouched.

**Decisions recorded (non-interactive run; no human to ask):**
- The epic AC's "Given Waves 5-6 done" is waived: the orchestrator dispatched waves concurrently; each wave is self-contained per the ledger.
- `activity-report@james-brennan`'s rollback must `enable --now activity-report@james-brennan.timer` **by name**: its FragmentPath is the template (`activity-report@.timer`), so the ledger's default enable-by-path would enable the template, not the instance. Its ledger entry carries explicit disable/rollback commands.
- `sync-jim-dropbox`'s tracked home is delorenj/zshyzsh `systemd/` (its script already lives there); interval-timer phase is not preserved (accepted deviation, jitter dropped).
- ipm-observability's tracked home is delorenj/DeLoContainers: units at `systemd/user/ipm-metrics.{timer,service}`, payload at `stacks/monitoring/ipm-observability/`, install script that copies but does NOT enable the timer. The worktree branch (0 commits ahead of origin/main) gets its uncommitted work committed, merged to main, pushed, and the worktree removed.
- skillex gating: `activity_report.schedule.scheduler: "candybar"` in the project's `.project.json` makes `install-timer` write units/drop-in but skip `systemctl enable --now`.
- `sync-jim-dropbox` (exit 2 CLI drift) and `activity-report@james-brennan` (exit 2 after a full successful dry run) are `native_failing: true` — parity, not success, is the bar.

## Boundaries & Constraints

**Always:**
- Ledger-first: every cutover goes through `uv run candybar migrate` against `deploy/migration/ledger.yaml`; commit the ledger after every state change.
- Source-of-truth commit (owning repo, pushed) recorded in `source_of_truth.commit` BEFORE cutover — the CLI refuses without it.
- Cutover order is the CLI's: register disabled → retire native → enable. Never both schedulers live, never neither.
- Runner is `systemd` for all 8: `{kind: systemd, unit: <name>.service}`; units, drop-ins (`schedule.conf`, `dry.conf`), hardening and alerting stay exactly as installed.
- Cron + tz from the inventory verbatim: `*/5` / `1-59/5` / `17 6` / `*/10` (UTC) / `30 3` / `11 3` / `0 3` / `23 4`, all `America/New_York` except sync-jim-dropbox (UTC).
- Stage only own files in every repo (shared dirty trees: skillex, all-skills, zshyzsh, docker, james-brennan); `git pull --rebase origin main` before every push; commits end with the Claude Code attribution line.

**Never:**
- Never `candybar run` the three external-side-effect jobs (nightly-suite dispatches CI, daily-update publishes portal rows, nightly-fix hands runs to navi-pm) — first scheduled fire is the proof.
- Never edit the 8 `.service` units or the activity-report drop-ins as part of migration.
- No daemon code changes, so no container redeploy (other waves run concurrently).
- No new plaintext secrets anywhere (`env.op` files carry `op://` refs only — verified).

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Happy cutover | `migrate cutover <id> --wait 600` between fires | candybar registered enabled; timer retired (probe confirms); ledger `cutover` | CLI auto-restores native + leaves candybar disabled |
| Guard window | cutover within min(2m, period/4) of next fire (all the */5 and */10 jobs) | refused, exit 1; `--wait` polls until the window opens | n/a |
| Native service running | sync-jim-dropbox mid-run (15min Timeout) | cutover refused while the unit is active | retry after it exits |
| Parity verify | sync-jim-dropbox / activity-report first (manual or scheduled) run exits 2 | `migrate verify` passes on `native_failing` parity | a success or a different failure mode fails verify |
| Template-instance rollback | `migrate rollback systemd:activity-report@james-brennan.timer` | explicit commands enable the instance by name; template file untouched | daemon down → `disable_pending`, exit 3, re-run finishes |
| Installer re-run after cutover | any patched installer / `activity-report install-timer --project james-brennan` | units written/refreshed, timer NOT enabled | n/a |

</frozen-after-approval>

## Code Map

- `deploy/migration/ledger.yaml` + `src/candybar/migration/{ledger,native,ops}.py` -- the 8 new entries and the CLI that drives them; ledger candybar block fields: name, description, tags, schedule, timezone, runner (never `enabled`)
- `src/candybar/registry/manifest.py` (`SLUG_RE`) -- candybar names are kebab-case: `activity-report@james-brennan` registers as `activity-report-james-brennan`
- `src/candybar/executor/systemd_runner.py` -- auto-installs `<unit>.d/50-candybar.conf` env drop-in + holder reference on first start; meters from unit properties after exit
- `~/docker/.worktrees/feat-ipm-call-observability` (delorenj/DeLoContainers) -- uncommitted: `mise.toml` ipm:check task, `scripts/ipm-check.py`, `tests/test_ipm_{check,dashboard}.py`, grafana `dashboards/IPM/` + provisioning change; branch is 0 ahead of origin/main
- `~/.local/share/ipm-observability/{ipm_metrics.py,ipm-observability-requirements.txt,ipm-observability.env.op}` + `~/.config/systemd/user/ipm-metrics.{timer,service}` -- untracked payload + units to commit into DeLoContainers
- `~/code/james-brennan/scripts/install-{billing-ledger,daily-update,nightly-fix}-timer.sh` + `devops/internal-dashboard/install.sh` -- drop the `enable --now` of the four retired timers
- `~/code/skillex/all-skills/activity-report/scripts/ar/{schedule.py,config.py}` + `scripts/tests/test_schedule.py` -- `scheduler: candybar` config gate on the enable step
- `~/code/james-brennan/.project.json` -- set `activity_report.schedule.scheduler: "candybar"`
- `~/.config/zshyzsh/systemd/` (delorenj/zshyzsh) -- tracked home for `sync-jim-dropbox.{timer,service}` + install script that does not enable the timer
- `~/.local/bin/james-brennan-nightly` -- launcher used by both nightly units; unchanged

## Tasks & Acceptance

**Execution:**
- [ ] DeLoContainers -- commit ipm worktree work + tracked home for ipm-metrics units/payload (install script with no `enable --now`); push branch, merge to main, push main, remove worktree -- AC2
- [ ] zshyzsh -- `systemd/sync-jim-dropbox.{timer,service}` + `systemd/install-sync-jim-dropbox.sh` (copies units, does not enable); commit+push -- AC2
- [ ] james-brennan -- patch 4 installers to stop enabling timers; set `.project.json` scheduler flag; commit+push -- AC4
- [ ] skillex (all-skills submodule) -- `scheduler: candybar` gate in `install_timer_cmd` + config validation + test; commit+push submodule, bump pin in skillex, push -- AC3
- [ ] `deploy/migration/ledger.yaml` -- 8 entries (explicit commands for the template instance); `plan --write` each; commit+push -- AC1
- [ ] cutover all 8 via CLI (`--wait` for the */5 jobs); internal healthy jobs get one manual `candybar run` (must succeed); the two native-failing get one manual run (parity exit 2); commit+push ledger -- AC1
- [ ] sprint-status 7-14, spec updates; board CAND-46; commit+push -- bookkeeping

**Acceptance Criteria:**
- Given the live deployment, when all 8 cutovers land, then each job has a ledger entry, runs under candybar with the inventory cron+tz, its timer is disabled, and `systemctl --user list-timers` shows no native fire for it.
- Given the ordering chains, when the night runs, then ipm-internal-dashboard fires one minute after ipm-metrics and nightly-fix after nightly-suite (visible in `/schedule` and invocation rows).
- Given a re-run of any patched installer or `activity-report install-timer --project james-brennan`, when it completes, then the retired timer is not re-enabled.
- Given `sync-jim-dropbox` and `activity-report@james-brennan` fail natively (exit 2), when they run under candybar, then the invocation records the same failure and `migrate verify` accepts it on parity.
- Given the three external-side-effect jobs, when this story reports, then they are cut over and listed as pending-first-fire (never manually run).

## Implementation Notes

- **Foundation live:** `https://candybar.delo.sh/healthz` 200; `candybar-executor.service` active on the host; `deploy-smoke-systemd` canary's scheduled rows have `success` and nonzero MemoryPeak/CPU; timezone and DST scheduling pinned by `fire_times()` tests and live registration (`America/New_York`). All 8 runner `.service` units are installed on the host and none carries `OnFailure=`.
- **Source-of-truth landed:** delorenj/DeLoContainers main `fe111c627fd3a1af525c9765b33f4f5c31cda69e` (ipm-metrics tracked home, collector payload, installer that never enables timer); delorenj/zshyzsh main `2e31426c73a0e54c6f8af7d0bd0e235e81771a38` (sync-jim-dropbox tracked units + installer); AutomaticAI-io/james-brennan main PR #790 (`e4bfb2d21ace40506cd65188e798cea93a5c84c2`, four installers no longer enable their timers) and PR #791 (`f5f90be169adedee0db9cb1cf9991d66a03b70a9`, `.project.json` activity_report.schedule.scheduler=candybar); delorenj/skills main `9bc8d6c08c5ecfdc5bd3bf84e5e9dad35eba69f0` (install-timer gate + test), delorenj/skillex pin `fbdd702924b7447867a9c2aa31d3190346363091`; delorenj/monitoring main `b9bc0df` (IPM dashboard contract test + cross-repo runner). The IPM feature worktree was merged and removed; monitoring dashboard was already present in its extracted repo byte-identical to the worktree version.
- **Cutovers:** all 8 through `candybar migrate plan --write` and `cutover` in one wave. The high-frequency jobs waited for the native jitter guard; no timer disabled by hand. All 8 native timers report disabled, all candybars enabled and native=retired. The ledger `source_of_truth.commit` values point at the commits above. `activity-report@james-brennan`'s explicit rollback enables the *instance by name* (template FragmentPath would otherwise misaddress it).
- **Manual internal verification:** ipm-metrics manual success and first scheduled 17:45Z success (runtime 2760ms, memory 87MB); ipm-internal-dashboard manual success and first scheduled 17:51Z success (runtime 31.0s, memory 84.5MB), proving the +1 minute order after ipm-metrics at 17:50Z; james-brennan-billing-ledger manual success; sync-jim-dropbox manual fail exit 2 (native parity), its first scheduled 17:50Z fail exit 2 metered (34.3s, 21.7MB) and verified by `migrate verify`; activity-report dry-run manual **fail exit 2** after completing both internal and external compose passes, emitting two `bloodbank.project.activity.recorded` dry-run events and skipping portal/verify/retain/durable copy per its unchanged `dry.conf` (runtime 636.3s, memory 501MB). This is native result parity; first scheduled fire remains pending 2026-10-27 07:30Z. The three external jobs were **not** manually run and are pending first scheduled fire on 2026-10-27.
- **Installer re-run proof:** all three james-brennan timer installers, `activity-report install-timer --project james-brennan`, the DeLoContainers ipm installer and the zshyzsh sync installer were re-run after cutover: every timer remained disabled; activity-report's `schedule.conf` and hand-added `dry.conf` were unchanged. internal-dashboard/install.sh has external Cloudflare/AWS/Docker steps, so its disable gate was reviewed statically and not re-run.
- **Tests:** activity-report full suite 256 passed (schedule tests 9/9); DeLoContainers ipm-check tests 4/4; monitoring dashboard contract 15/15 through `heavy python3 scripts/ipm-dashboard-check.py ~/docker/ipm-observability/ipm_metrics.py`; all 8 committed manifests parse and equal their ledger candybar blocks exactly. No daemon code changed, so no container redeploy.
- **Shared-tree concurrency:** other wave agents wrote the same ledger while this wave was running. The ledger CLI locks, but a hand-written append before the CLI acquired its lock was briefly overwritten by a concurrent CLI write; entries were re-appended, `plan --write` ran under the lock, and the plan was pushed before cutovers. Another wave's commits carried the eight cutover statuses to HEAD before a separate cutover commit could be made. No other wave's hunks were staged in this wave's commits.

## Spec Change Log

## Review Triage Log

Inline review layers (no subagent launcher in this session; same deviation as foundation stories): blind-hunter, edge-case, and verification-gap over the wave's own commits/diffs and the live ledger. Final review found no surviving code defect. The following were caught and fixed during implementation:

| # | Finding | Verdict | Evidence / route |
|---|---------|---------|------------------|
| 1 | Template instance `activity-report@james-brennan.timer` default rollback would enable `activity-report@.timer` by FragmentPath, not the instance | medium | Verified by `systemctl show FragmentPath`; ledger entry uses explicit enable-by-instance-name; no native scheduler was toggled before this was in the ledger |
| 2 | IPM worktree lived in DeLoContainers, but its `stacks/monitoring/` target was deleted when monitoring was extracted to its own repo | medium | Merge conflict exposed it. Resolved: collector, checks, tracked units in DeLoContainers main; dashboard already byte-identical in delorenj/monitoring; dashboard test and explicit cross-repo runner landed there. Merge kept only the `mise.toml` task in DeLoContainers, not a resurrected monitoring tree |
| 3 | Concurrent wave CLI rewrote the shared ledger while this wave's hand-append was still uncommitted | low | The eight entries disappeared once, before any cutover. Re-appended, ran `plan --write` under the ledger lock and pushed. Cutovers were driven by the CLI; all eight entries are in HEAD with correct states. No two schedulers were live |
| 4 | A static test of `install-timer` with `scheduler=candybar` could silently call `enable --now` | low | Added `test_candybar_scheduler_writes_units_but_never_enables`, ran 9 schedule tests and 256 full activity-report tests. A live re-install kept the timer disabled and drop-ins intact |

## Design Notes

- **All 8 are `systemd` runners** (AD-18): the `.service` units keep `Environment`, `op run` wrappers, `TimeoutStartSec`, `Nice`/`IOSchedulingClass`, sandboxing (`ProtectSystem=strict` on billing-ledger) and the activity-report drop-ins (`schedule.conf` + hand-added `dry.conf`, `ACTIVITY_REPORT_DRY=1`). The executor starts them with `systemctl --user start --wait` and meters from unit properties; the runner installs the `50-candybar.conf` env drop-in itself on first start.
- **`activity-report@james-brennan.timer` is a template instance**: `FragmentPath` resolves to `activity-report@.timer`, so the ledger's systemd default rollback (enable by resolved path) would enable the template — wrong. Its entry carries explicit `disable: [systemctl --user disable --now activity-report@james-brennan.timer]` / `rollback: [systemctl --user enable --now activity-report@james-brennan.timer]`.
- **Deviations (recorded per-entry):** `ipm-metrics` AccuracySec=1s dropped; `ipm-internal-dashboard` AccuracySec=10s dropped and its native :30s offset becomes +1 cron minute (inventory-sanctioned); `sync-jim-dropbox` loses interval semantics and 2min jitter — cron `*/10` fixes the phase to :00/:10/…; nightly/daily timers' AccuracySec=1min dropped.

## Verification

**Commands:**
- `uv run candybar migrate status --wave 7.14` -- all 8 entries reach `cutover` (then `verified` as fires land)
- `systemctl --user list-timers --all | grep -Ei 'ipm|james|jim-dropbox|activity'` -- no NEXT elapse for retired timers
- `curl -s https://candybar.delo.sh/candybars` -- 8 new candybars, correct timezone each
- `uv run candybar run <name>` (internal jobs only) -- exit 0 and a `success` invocation row (parity exit 2 for the two native-failing)
- `bash ~/code/james-brennan/scripts/install-billing-ledger-timer.sh` (etc.) -- completes without enabling the timer

**Manual checks:**
- `/schedule` rows for the two ordering chains show the +1min / 03:11→04:23 ordering in UTC-correct instants (EDT on 2026-10-26; after the 2026-11-01 fall-back, EST shifts both chains together).

## CAND-46 reconciliation checkpoint (2026-11-29)

This section supersedes the **pending-first-fire** prose above, not the frozen
historical intent. The live CAND-46 eight-criterion description was read with
`px --workspace 33god --board 1487cbf0-6cfb-4a51-ae35-fa451fe42bf7 task get CAND-46 --json`.
It was In Progress, unassigned, triaged and unheld. No board write was made.
Candidate base: `7f618e8fca990ad50a1ff1c5e6e41e04ce9e9c05`; isolated branch
`cand-46-wave8-reconcile-20261129`. Current user direction takes precedence over
the frozen `pull --rebase` instruction: this branch used `git pull --no-rebase
origin main`. No rebase, shared-checkout branch switch, stash, broad stage, main
landing, live invocation, installer execution on the host, scheduler mutation,
notification, portal write, deployment, restart or credential change was done.

**Result: evidence checkpoint, not full acceptance.** Five jobs operate; two were
archived later and billing was decommissioned. No job was revived to recover the
old eight-active-jobs picture. The neighbouring abstraction is **retained wave
acceptance receipts** (`belsky-doctrine`): regression tests verify exact first-run
joins, cause-class distinctions and effects instead of treating status flags or
wrapper exit zero as proof.

### Read-only API/native snapshot

`deploy/migration/evidence/wave-8-2026-11-29.json` retains the selected API fields,
all eight first terminal rows, latest scheduled rows, native properties, safe
journal excerpts, schedule readback, source publication joins, private installer
receipts and real doctor findings. The primary snapshot completed
`2026-11-29T10:05:23Z`; it is historical evidence, not a permanent health claim.
Definitions and `GET /candybars/<id>/runner` match all eight committed manifests
and ledger candybar blocks. Seven remain ledger `verified`; billing is
`decommissioned`. Every `disable_pending` is false.

| Job | Current API enabled / archived | Latest retained scheduled invocation | Next readback (UTC) |
|---|---|---|---|
| ipm-metrics | false / true | `204a5ac7-638c-5c08-9443-4a9144498c4c`, Nov 12 20:00, fail/1 `collection_failed` | none |
| ipm-internal-dashboard | true / false | `74c5e62d-7b81-5a8a-9d94-1bb14c47ea4e`, Nov 29 10:01, success/0 | Nov 29 10:06 |
| james-brennan-billing-ledger | false / false | `ce263a9d-614e-5fb8-b33d-7895dc72f9dc`, Oct 29 10:17, success/0 | none |
| sync-jim-dropbox | false / true | `79904557-c0a8-587b-9bce-46ff7110baea`, Nov 12 20:00, fail/2 missing curator.py | none |
| activity-report-james-brennan | true / false | `c09b67dd-3d6e-5602-ab20-fcebc220ae7c`, Nov 29 08:30, success/0 | Nov 30 08:30 |
| james-brennan-nightly-suite | true / false | `ae9f8272-23dc-50d2-808c-6c21b7081f0b`, Nov 29 08:11, success/0 | Nov 30 08:11 |
| james-brennan-daily-update | true / false | `1006935f-4f2d-5662-b419-3266ffc9f794`, Nov 29 08:00, success/0 | Nov 30 08:00 |
| james-brennan-nightly-fix | true / false | `83388c5f-dc5d-5d4d-8bdf-2399ee198dce`, Nov 29 09:23, success/0 | Nov 30 09:23 |

The archive updates are real retained Bloodbank facts, read through CandyStore:
`04d11daf-8a27-457d-b502-1db89eb4ee44` (ipm-metrics, Nov 12 20:02:30Z) and
`23486226-283c-4851-86f2-cbf1681346ca` (Dropbox, 20:03:28Z), both changes
`{enabled:false, archived:true}`. They prove **what changed**, not who requested
it or why; actor is the scheduler and causation is absent. Bounded CandyStore
queries and Hermes history did not recover an owner rationale. Preserve archives;
parent/owning operators must locate the original direction before describing them
as owner-approved retirement. No inference of ongoing firing from old failures.

All eight native `systemctl --user show` reads exited 0. Seven timers are
loaded/disabled/inactive/dead with empty `NextElapseUSecRealtime`; billing is
not-found/inactive/dead with no next elapse. `migrate status --wave 7.14 --probe
--json` also reports all eight `native=retired`. Dashboard's Oct 29 ledger event
explicitly records its resurrection and re-retirement; it is off now.

### First scheduled terminal joins and ordering

Every listed UUID was retrieved by `GET /invocations/<uuid>` and matched to the
ledger verification id, finish timestamp, candybar id and scheduled trigger:

| Job | Original scheduled terminal UUID | Fire UTC | Result / exit |
|---|---|---|---|
| ipm-metrics | `8e423c2d-db9d-5737-bce2-f75918bf6728` | Oct 26 17:45 | success / 0 |
| ipm-internal-dashboard | `1a05958c-8bf1-56af-a432-253770c412a9` | Oct 26 17:51 | success / 0 |
| billing-ledger | `59ad9862-9f18-5656-9636-c94f9adbe653` | Oct 27 10:17 | success / 0 |
| sync-jim-dropbox | `358acc4f-86d9-5432-9978-7af68e3fadd6` | Oct 26 17:50 | fail / 2 |
| activity-report | `34c89c49-bf35-5452-be33-4cf8247f2814` | Oct 27 07:30 | success / 0 |
| nightly-suite | `86a07db2-2f33-55fc-bd0c-264e180ac0ce` | Oct 27 07:11 | success / 0 |
| daily-update | `b7b0b9ba-be0e-5d1c-aea7-4f820b0f1ef4` | Oct 27 07:00 | success / 0 |
| nightly-fix | `f7b6c193-ac96-5a79-80c4-67bad07ea277` | Oct 27 08:23 | success / 0 |

Historical `/schedule` readback for Oct 26 17:45–17:57Z shows successful metrics
at :50 followed by successful dashboard at :51 (also :55/:56). The dashboard
:46 row lacks a lastResult: do not relabel it a successful first fire. Today's
nightly scheduled rows show 03:11 EST before 04:23 EST, 72 minutes apart. New
regressions use the real shared `fire_times` across Oct 31, Nov 1 fall-back and
Mar 14 spring-forward. They prove minute ordering, not completion dependencies
or a future live DST drill. Native jitter/phase, Dropbox interval→fixed UTC
phase and Persistent→coalesce deviations remain unchanged in the ledger.

CandyStore creation/update facts for every job prove registered-disabled before
enabled. The retained spec/CLI-driven ledger cutover records and migration tests
establish the retire-native middle step; a distinct historical native-disable
journal was not recovered (the retained user journal starts Nov 20). No claim
of independently re-observed October native timing is made.

### Intended effects and failure cause

Complete bounded unit journals were read from two seconds before each latest
invocation's start through two seconds after finish (all reads exit 0). The
checked-in receipt keeps only relevant factual excerpts, not client prose,
full digests, report bodies, cloud data or environment values.

- Dashboard 10:01:00.078–10:01:25.155Z: journal says snapshot.json was written,
  every source ok. Read-only file inspection at that point found
  `generated_at=2026-11-29T10:01:00+00:00` and mtime inside that run. No authenticated
  browser or Cloudflare reconfiguration was attempted.
- Activity report 08:30:00.098–08:35:38.032Z: both internal and external compose
  exited 0, each assembled `dry_run=true`, emitted its normal dry-run fact and
  logged `dry run: skipping verify, portal, retain and the durable copy`, then
  audience done. It still uses the unchanged `ACTIVITY_REPORT_DRY=1` drop-in.
  Manual historical UUID `448be33a-f525-4d3c-8690-4d51c1ca6676` remains fail/2,
  with a tail confirming external dry-run completion; later scheduled success
  is an improvement, not a reason to force failure. The original raw native
  exit-2 cause cannot be independently recertified from the retained journal.
- Suite 08:11:00.051–08:11:14.881Z: dispatched and registered GitHub run
  [46241384114](https://github.com/AutomaticAI-io/james-brennan/actions/runs/46241384114).
  A separate read-only `gh run view` returns workflow_dispatch, completed/success,
  head `f2773e13042c7bf69feab79c6879bb7e94c83259`, created 08:11:03Z, updated
  08:16:28Z. Fix 09:23:00.067–09:23:01.522Z reports that **same** run green,
  nothing to fix. This proves today's correct no-handoff branch, not a newly
  induced failed-run handoff or a delivered test notification.
- Daily update 08:00:00.205–08:09:15.896Z: bounded journal reports verified
  internal and client rows for Nov 28 (UUIDs in the receipt). These are the
  scheduled verifier's database readback, not a new portal publish by this worker
  and not an independently rendered client-screen check.
- Dropbox's original scheduled stderr is the recorded CLI-drift class:
  `curator.py ... invalid choice: ...JamesBrennan` (expected subcommands
  architect/file/plan/apply/serve). Its **last** exit 2 instead says Python
  cannot open `DeLoDocs/_vault/scripts/curator.py`. That is a different failure,
  **not parity**, despite native_failing=true. It is archived, not currently
  broken every ten minutes. No Dropbox/curator repair belongs in this candidate.
- Metrics' last fail/1 `collection_failed` and Nov 12 textfile mtime are stale
  archived output, not a current metrics-update pass. Billing's historical
  scheduled success is retained and its service, timer and installer are gone.

### Source publication, installed definitions and recovery

Read-only `git ls-remote origin refs/heads/main` plus `merge-base --is-ancestor`
returned 0 for every historical source below, against the actual returned remote
head (not merely cached origin/main):

- [DeLoContainers fe111c6](https://github.com/delorenj/DeLoContainers/commit/fe111c627fd3a1af525c9765b33f4f5c31cda69e):
  units `systemd/user/ipm-metrics.*`, collector `ipm-observability/ipm_metrics.py`,
  installer `scripts/install-ipm-metrics.sh`. Current remote `51de44dc...`.
  `git worktree list --porcelain` contains no feat-ipm-call-observability; no
  worktree or extracted `stacks/monitoring` payload was recreated.
- [monitoring b9bc0df](https://github.com/delorenj/monitoring/commit/b9bc0dfd0c153af5abad6aa096cabd8096767703):
  dashboard/check ownership remains `grafana/provisioning/dashboards/IPM/`,
  `tests/test_ipm_dashboard.py`, `scripts/ipm-dashboard-check.py`; remote
  `e398f4f0...`. No duplicate collector/dashboard added to Candybar.
- [zshyzsh 2e31426](https://github.com/delorenj/zshyzsh/commit/2e31426c73a0e54c6f8af7d0bd0e235e81771a38):
  Dropbox tracked units and installer under `systemd/`; remote `5b14f145...`.
- [James installer PR #790 e4bfb2d](https://github.com/AutomaticAI-io/james-brennan/commit/e4bfb2d21ace40506cd65188e798cea93a5c84c2),
  [config PR #791 f5f90be](https://github.com/AutomaticAI-io/james-brennan/commit/f5f90be169adedee0db9cb1cf9991d66a03b70a9),
  remote `f2773e13...`; local shared checkout was `8406417f...`, not changed.
  [billing removal d0a4c043](https://github.com/AutomaticAI-io/james-brennan/commit/d0a4c0436911082ae53dcb9af40e0fe1a1e7c049)
  explains the ledger's Milkshake 10.4 retirement, not a missing installer bug.
- [skills 9bc8d6c](https://github.com/delorenj/skills/commit/9bc8d6c08c5ecfdc5bd3bf84e5e9dad35eba69f0),
  [Skillex pin fbdd702](https://github.com/delorenj/skillex/commit/fbdd702924b7447867a9c2aa31d3190346363091):
  the pin names exactly 9bc8d6c. Current Skillex HEAD `1eba56f...` pins
  `09c32fc...`; the skills checkout advanced independently to `0dcddda...`
  during this investigation (an unrelated delohome edit). Tests/probes pin
  their captured revisions, and no pin/skill/root was modified by this worker.

SHA256 readback found all seven retained installed .service files byte-identical
to their selected owning HEAD blobs. Nice=10, idle I/O, per-job timeouts and empty
OnFailure remain; original billing's strict sandbox is historical because the
unit was deliberately removed. ntfy/portal payload paths were not changed.
The receipt includes installed service digests and exact safe schedule.conf /
dry.conf text. No new delivery/alert was induced.

Rollback commands remain the exact ledger arrays, **not commands run in this
reconciliation**. Retained timer files exist for the seven non-decommissioned
entries. Their commands are `systemctl --user enable --now
/home/delorenj/.config/systemd/user/<name>.timer`, except activity-report must
use `systemctl --user enable --now activity-report@james-brennan.timer` by name.
Archived metrics/Dropbox must not be restored without separate owner direction;
billing's historical rollback path no longer exists and `migrate rollback`
refuses its decommissioned state. Use only the CLI for an authorized transition.
An API-outage rollback can restore native first with disable_pending=true:
that is availability recovery, **not** a single-clock pass until exact Candybar
readback confirms disabled and disable_pending clears. No rollback drill ran.

### Executed regressions and safe installer probe

`scripts/probes/wave8_installers.py` reads committed owner blobs and runs copied
installers inside bubblewrap `--unshare-all`, a private filesystem, cleared
environment, no host HOME/runtime sockets and no network. Real shell flow and
unit copies run; Cloudflare/AWS/op/docker/payload/manager calls are **recording
fakes**, not live infrastructure proof. Output must be a fresh tree under profile
TMPDIR. It never silently falls back to host execution if bwrap is unavailable.

The initial `601f4ab` run had seven paths exit 0 and nine PATH-only negative
controls rejected. Independent review found that this did **not** cover swallowed
absolute manager calls; those results are historical, not the repaired guard's
acceptance. The review repair below supersedes the initial installer receipt and
six-test sensitivity claim. No host-write escape was found; namespace isolation
was independently corroborated.

Reproduce (fresh output path required):

```bash
uv run python scripts/probes/wave8_installers.py \
  --james /home/delorenj/code/james-brennan --docker /home/delorenj/docker \
  --zsh /home/delorenj/.config/zshyzsh --skills /home/delorenj/code/skillex/all-skills \
  --james-revision 8406417f2626afbb334a254798ca31ab9bd680b4 \
  --docker-revision 51de44dc32f17c7ede9e0ef8b5f09f2af2ef1013 \
  --zsh-revision 5b14f145211601984e0d64278c5083d9d6bf40d4 \
  --skills-revision 0dcddda88004f4aa20964688442612ea22614797 \
  --out "$TMPDIR/cand46-installers-review"
heavy uv run pytest -q tests/test_wave8_acceptance.py --basetemp "$TMPDIR/cand46-review-pytest"
uv run ruff check tests/test_wave8_acceptance.py scripts/probes/wave8_installers.py
```

Real initial `601f4ab` check outcomes (logs and `.exit` files in profile scratch
`cand46/`; invalidated focused/owned checks are superseded below):

- New receipt/manifest/DST/effect/cause regressions: **6 passed**. Negative
  controls delete effect excerpts, alter first UUID and replace same-exit stderr;
  unchanged validation rejects them.
- Migration ops, ledger/native, systemd runner, API timezone plus new tests:
  **141 passed, 7 skipped** (live opt-in runner tests not enabled), final focused
  rerun 4.90s. Two earlier selection typos exited 4/no tests; they are not proof.
- Full candidate: **2363 passed, 10 failed, 89 skipped**, final rerun 124.85s, exit 1.
  Exact untouched base before edits: **2357 passed, same 10 failed, 89 skipped**,
  125.49s, exit 1. Six failures are tests/test_cand50_repairs.py expecting a
  rolled-back newapi owner, one is tests/test_scheduling_policy.py for the same
  stale assumption, and three tests/test_context_sync.py reject the profile
  scratch path ancestor. The scratch constraint was preserved; no unrelated
  policy/discovery test was relaxed. No PG/NATS/live-systemd opt-in suite ran.
- Full ruff: **102 existing findings**, exit 1; exact base archive also 102,
  normalized file/code/line/message sets identical. Owned two Python paths pass.
- Copied owner tests: activity-report **291 run, 5 skipped, exit 0** with absolute
  copied scripts PYTHONPATH. The unmodified owner test harness first failed 19
  tests because its temporary run.sh copy could not import ar; the package
  PYTHONPATH run actually exercised both dry-run audiences. No owner source was
  patched. IPM **4 passed**, monitoring dashboard **15 passed**, billing removal
  **6 passed**. The first IPM invocation wrongly used unittest (0 tests/exit 5);
  a pytest attempt needed the copied mise.toml, then all four passed. These
  harness/setup attempts are not counted as passes.
- Required doctor ran from **MAIN checkout** as `uv run candybar doctor --repo .
  --live --json`: **exit 2, unknown**, repo pass; real bypasses
  systemd:system:update-notifier-download.timer and update-notifier-motd.timer;
  unknown hermes:earshot-pm:b0a35860840f external execution with no enabled owner.
  Not audited: remote hosts, other users' private crontabs, n8n. Nothing was
  disabled or exempted to make green.
- BMAD renderer was present only as ignored tooling in the shared checkout,
  absent in the clean worktree; the attempted worktree renderer returned
  spawn error. No BMAD installation or workflow completion is claimed. Work used
  the repo-native bounded tests/evidence lane; independent review is still due.

### Current live-ticket AC verdicts and next actions

| AC | Verdict | Exact gap / next action |
|---|---|---|
| 1 | PARTIAL | Eight definitions/manifests/firsts, billing and dashboard histories reconciled. Archive facts recovered, but owner rationale for metrics/Dropbox not recovered. Candybar PM + James/IPM owner: locate Nov 12 direction, join it to the two archive fact UUIDs; preserve state. |
| 2 | PARTIAL | Operating five definitions/next times and nightly order pass; historical metrics→dashboard successes and real DST helper pass. No current metrics chain exists because metrics is archived. Do not resume it for evidence; explain approved archive when recovered. |
| 3 | PASS, historical limit | All eight native clocks off, billing decommissioned, rollback instance/path distinctions preserved. Creation/enabling facts plus historical CLI record retained; distinct October native-disable journal unavailable. No new transition or rollback executed. |
| 4 | PASS | Pushed historical owning commits are remote-main ancestors; tracked homes and extracted monitoring ownership verified. No duplicated payloads or recreated worktree. |
| 5 | PASS, isolated only; re-review pending | Seven installer paths exercised with real copied flow/unit writes and deny-recorders; 52 mutation controls reject activation including swallowed absolute manager calls. Versioned activity config/pin checked. No live re-install claim. |
| 6 | PARTIAL | Installed retained service bytes/drop-ins and today's two dry audiences pass. Historical manual exit 2 reconciled with scheduled success. Independent original native causal receipt unavailable; latest Dropbox exit 2 is demonstrably NOT original cause parity. James/IPM + zshyzsh/DeLoDocs owners own causal evidence/repair, not this wave's scheduler. |
| 7 | PASS for operating five; archived limits explicit | All eight historical terminal joins pass; current five have bounded effect evidence. Nightly green branch correctly makes no fix handoff; no new failure/send induced. Archived metrics/Dropbox stale failures are not current success. Billing historical success + retirement only. |
| 8 | PENDING / non-green baseline disclosed | Owned evidence/tests implemented, required tests and doctor actually run with known failures/unknown retained. Independent spec and quality review must be obtained by parent on the pushed candidate before any main landing. |

**Hold:** no full-ticket completion claim. Parent should send the exact branch/SHA
for independent spec and quality review, recover missing owner/causal provenance
rather than recreate October evidence, and route any actual payload remediation
to its owning repo. Policy findings belong to CAND-50/infra and the Earshot owner;
no changes to shared ledger or policy were necessary here.

### Independent review R1/R2 repair checkpoint (2026-11-29)

Reviewer `sa-0-fdbab66f` independently corroborated the retained facts but rejected
`601f4aba72aaf271c9a431ae598ece250b752e0a`'s harness sensitivity. Both defects were
reproduced before repair on this same branch/worktree:

- **R1:** each of the reviewer's five corruptions independently passed the positive
  receipt test: deleting all effect windows, replacing five latest rows with the
  archived metrics fail/1, injecting restart calls, and emptying cutover/source
  sections. The combined corruption was therefore not protected by six green tests.
- **R2:** copied dashboard installer plus `/usr/bin/systemctl --user restart
  ipm-internal-dashboard.timer || true` exited 0 and passed the gate. The namespace
  prevented a host write, but the real sandbox systemctl's failed bus connection
  was unrecorded and swallowed. PATH-only restart was correctly rejected.

The neighbouring abstraction is **complete Wave 8 evidence joins and manager-call
observation** (`belsky-doctrine`), not a new migration framework. Repairs touch only
this appended spec, the retained receipt, `tests/test_wave8_acceptance.py` and
`scripts/probes/wave8_installers.py`:

- One positive receipt validator now requires exact cardinality and unique
  membership for all eight jobs/cutovers, seven installed service identities plus
  both activity drop-ins, seven installer paths and every negative control.
  Missing, duplicate and substituted rows cannot disappear through empty loops or
  dictionary deduplication. Each service requires its exact path/revision/captured
  digest, not merely two equal mutable hashes. Drop-in path/text/digest all match.
- First and latest invocations join definition name/UUID and runner to the ledger;
  scheduled trigger, valid cron tick, idempotency key, bounded start/terminal times,
  terminal result/exit and captured latest UUID are required. Each effect window
  must equal that invocation's start/finish. The operating five require success/0,
  latest scheduled tick at the snapshot, nonempty intended-effect excerpt and exact
  next fire. Activity's embedded journal timestamps must fall inside its window.
  Archived metrics/Dropbox remain fail/1 and fail/2; billing remains disabled.
- Every cutover requires the exact captured created/enabled fact IDs, candybar
  identity, schedule/zone, disabled-before-enabled ordering and cutover-time bound.
  This does not conjure the unavailable October native-disable journal.
- Positive installer receipts consume the probe's fail-closed manager-argv gate,
  requiring user scope and only exact daemon-reload/read-only timer queries for
  that installer's units. Unknown manager methods/options fail, independent of
  wrapper status. Activity unit list, dry preservation and exact configs are checked.
- The namespace read-only overlays systemctl, loginctl, systemd-run and busctl at
  installed absolute executable paths as well as PATH. `/bin` aliases `/usr/bin`;
  host-resolved manager targets are overlaid too. The original networkless,
  cleared-environment/private-HOME/no-runtime-sockets isolation is retained.
- The actual copied dashboard installer ran 13 mutation verbs in four forms:
  PATH failure, swallowed PATH, swallowed `/usr/bin/systemctl` and swallowed
  `/bin/systemctl`. **All 52 calls were recorded and rejected**: 13 shell exits
  97, 39 swallowed shell exits 0. Controls retain manager argv and units, and the
  positive gate is reapplied; `rejected=true` alone cannot satisfy acceptance.
  Extra verbs include reload-or-try-restart, reenable, preset-all and isolate.
- Source revision flags allow reproducing the originally captured owner blobs
  without switching/writing sibling checkouts. The final receipt uses the exact
  original revisions above. An additional HEAD-based private run also passed, but
  its independently advanced owner revisions are not substituted for the snapshot.

**Executed repair checks** (profile scratch `cand46/`; gate `.exit` is authoritative):

- `r1r2-focused-verified.log/.exit`: **367 passed, 7 skipped**, 39.40s, exit 0,
  through `heavy`. Same five-file focused selection as the original checkpoint;
  Wave 8 now contributes 232 tests, including per-job omission/substitution,
  per-source/drop-in, per-cutover, per-installer and swallowed absolute controls.
- `r1r2-ruff-verified.log/.exit`: both owned Python paths pass, exit 0.
- `installers-r1r2-final.log/.exit` and its receipt: seven real copied flows and
  private unit writes pass, exit 0, 52 rejected activation controls. Both dry
  audiences remain live-read historical evidence; the installer only installs
  private units/config and never runs those payloads.
- Unchanged `reviewer_sensitivity_601f4ab.py`: all five formerly accepted
  corruptions now **rejected** by the positive test. `run_review_combined.py`
  drives the actual positive pytest item through `cand46_review_override.py`:
  `r1r2-combined.exit` is **1**, one expected AssertionError on missing window,
  not collection/setup failure; the enclosing sensitivity runner exits 0.
- Unchanged reviewer extra-control body, only its existing scratch output root
  made unique: swallowed PATH **and absolute** restarts now record restart and
  are rejected with shell exit 0. Namespace check still sees no host HOME/buses,
  no network route and read-only /usr. Eight additional absolute manager alias
  cases are exercised in the committed tests.
- Full pytest/full Ruff/doctor and owner suites were **not rerun after repair**;
  earlier focused/full/Ruff counts in the receipt are explicitly tied to
  `601f4ab`; owner suites and doctor retain the original observation context.
  No application code, policy or ledger changed; full-suite baseline
  failures are not relabeled green. The first new test attempt exposed an
  unrounded scheduler-window start; corrected to UTC minute before the passing
  final focused run. A positive run against the old installer receipt correctly
  failed missing activity units before the real rerun replaced that section.

The API/native/journal snapshot remains **2026-11-29T10:05:23Z**, not fresh health
from the repair pass. Effect windows are retained journal-query metadata joined
to invocation identity, not cryptographic journal attestations; most selected
journal message bodies lack embedded timestamps. No live job/service/installer,
notification, portal write, scheduler mutation, deployment, restart, board/main
landing or skill edit was performed during this repair.

**Acceptance still held:** AC1/2 archive rationale and AC6 original native causal
receipts are outstanding; AC7 remains operating-five proof with archived/billing
limits, not eight current successes. Doctor's existing bypass/unknown findings
remain visible. Parent must obtain independent re-review of this repair's exact
pushed SHA before directing any landing. The four owned paths are the durable
checkpoint; the candidate commit/remote SHA is returned in the handoff (not
self-embedded in this document). Missing provenance actions and owners in the AC
matrix remain unchanged.
