---
title: 'Story 7.17: Wave 11 — Hermes agent jobs'
type: 'feature'
created: '2026-10-26'
status: 'in-review'
route: 'dispatch'
review_loop_iteration: 0
baseline_commit: '8576544'
context:
  - '{project-root}/_bmad-output/planning-artifacts/epics.md'
  - '{project-root}/_bmad-output/planning-artifacts/cron-inventory.md'
  - '{project-root}/_bmad-output/planning-artifacts/architecture/architecture-candybar-2026-10-25/ARCHITECTURE-SPINE.md'
  - '{project-root}/_bmad-output/implementation-artifacts/epic-7-context.md'
  - '{project-root}/deploy/migration/README.md'
  - '{project-root}/deploy/migration/ledger.yaml'
---

## Intent

Historical intent (2026-10-26): move the six then-live Hermes agent-mode cron jobs off the Hermes ticker onto Candybar's `hermes` runner (AD-19), so their schedules live in the Candybar registry while execution, sessions, monitors and delivery stay in Hermes. **This is the original migration plan, not the current fleet state.** The 2026-11-29 read-only reconciliation is in [CAND-49 Wave 11 evidence](../../deploy/migration/wave11-cand49-evidence.md); the eight criteria on the live CAND-49 ticket govern acceptance. No cutover, restart, run, send or registry mutation was repeated in that reconciliation.

**Jobs (inventory ids):**

| id | profile | name | native schedule | candybar cron | timezone | side effects |
| --- | --- | --- | --- | --- | --- | --- |
| `hermes:33god-pm:777c511a009c` | 33god-pm | cronjob_manage (crank beat) | `*/5 * * * *` | `*/5 * * * *` | America/New_York | external (send-keys into panes) |
| `hermes:33god-pm:f3db72089593` | 33god-pm | aperture-lane-beat | every 120m | `0 */2 * * *` | UTC | external (commit+push, dispatch) |
| `hermes:delodocs-pm:fc39bd8b33c8` | delodocs-pm | delodocs-triage-second-pass | `0 9 * * *` | `0 9 * * *` | America/New_York | internal |
| `hermes:dumply:8aecd027dbd0` | dumply | daily-story | `30 20 * * *` | `30 20 * * *` | America/New_York | external (Telegram w/ Carrie, Plane) |
| `hermes:peter-griffin:b240575fae0c` | peter-griffin | Daily token usage + anomaly report | `53 5 * * *` | `53 5 * * *` | America/New_York | external (report files) |
| `hermes:peter-griffin:3684c5aa8eac` | peter-griffin | Daily token optimization | `23 6 * * *` | `23 6 * * *` | America/New_York | external (one prod change) |

## Boundaries & Constraints

**Always during the original 2026-10-26 cutover:** cutover order per AD-21 — register candybar `enabled=false`, pin the Hermes job `scheduler: external` (`hermes cron edit <id> --scheduler external`), then enable the candybar; every entry recorded in `deploy/migration/ledger.yaml` with exact rollback (`hermes cron edit <id> --scheduler internal`); the candybar's `runner` is `{kind: hermes, profile, job_id, timeout_s}`; timezone per the inventory row; source-of-truth changes committed and pushed to the owning repo BEFORE `migrate cutover` (its `source_of_truth.commit` gate requires it); the ONE `hermes-gateway-restart --reason` runs after ALL six jobs are pinned external, never during; the crank deadman (`061c4dbedc1c`, excluded from this *wave*, later migrated by CAND-50) is untouched in this wave; the peter-griffin ordering (06:23 gates on 05:53's manifest <2h old) is checked on first scheduled fires; external-side-effect jobs are never manually `candybar run`.

**Never during the original migration:** changing what the agent does, its prompt, monitor, deliver target or workdir; pausing/removing the Hermes job record as part of cutover (the runner triggers it); migrating crank-watchdog `061c4dbedc1c` as part of Wave 11; running `candybar run` on any of the five external jobs (only `delodocs-triage-second-pass`, then internal-only, received one historical manual verification run); restarting hermes-gateway more than once or without `hermes-gateway-restart --reason`; touching other waves' jobs. Later owner-directed DeLoDocs retirement (Nov 4), crank-beat pause (Nov 18), and Dumply Sunday cadence (Nov 11) supersede the original "never pause" and daily-cadence assumptions; do not undo them to satisfy this historical plan.

**Decision (recorded):** `f3db72089593` keeps the inventory's mapping `every 120m` → `0 */2 * * *` UTC. The native interval is anchored to the last run (currently ~:13 odd hours); the candybar phase-locks it to even hours at :00. That is the documented accepted deviation for interval→cron jobs ("phase is not preserved; only the interval matters", cron-inventory.md).

**Manifest home (recorded):** migrated-job manifests live under `deploy/migration/manifests/<slug>/candybar.toml` in this repo — the ledger is already here, the waves all register from one place, and the owning repos' sources of truth are Hermes job records, not candybar manifests. (The spine's structural seed does not pin a wave-manifest directory; this adds it next to `ledger.yaml`.)

## Source-of-truth changes per job (do before cutover, commit+push)

1. `hermes:33god-pm:777c511a009c` — delorenj/agents `~/.agents/tools/jev-clairic/hermes/cron-jobs.json` (the recreate-snapshot): add `"scheduler": "external"` to the `777c511a009c` entry so a recreate restores the pinned form, not a ticker-live job. Commit+push delorenj/agents (stage only that file; other agents share the index).
2. `hermes:33god-pm:f3db72089593` — the Hermes record and monitor were originally unversioned. Track the monitor script in `~/.agents/tools/jev-clairic/hermes/aperture-lane-monitor.sh` and add a recreate snapshot entry with `"scheduler": "external"` for `f3db72089593` in the adjacent `cron-jobs.json`. The installer copies the script to the live profile; the snapshot keeps a re-created job pinned external.
3. `hermes:delodocs-pm:fc39bd8b33c8` — unversioned (DeLoDocs vault is not git). Ledger records the live jobs.json diff.
4. `hermes:dumply:8aecd027dbd0` — unversioned (`~/.hermes/profiles/dumply/cron/jobs.json`). Ledger records the diff.
5. `hermes:peter-griffin:b240575fae0c` — unversioned. Ledger records the diff.
6. `hermes:peter-griffin:3684c5aa8eac` — unversioned. Ledger records the diff.

## I/O & Edge-Case Matrix

| Scenario | State | Expected | Handling |
| --- | --- | --- | --- |
| register before restart | gateway still runs old ticker code | pin is inert; candybar registered disabled | allowed — the cutover only enables candybars AFTER the restart |
| cutover before restart | `scheduler: external` not yet honored | ticker keeps firing AND candybar would fire → double-run | NEVER enable candybars before the batched restart; order is pin-all → restart → enable-all |
| restart kills a running beat | crank beat in flight at restart | hermes-gateway-restart waits for idle by design; in-flight turn ends first | batch the restart, run it once, after pins |
| a migrated job fails first fire | result fail | `migrate verify` exit 1 → rollback via ledger (restore internal, disable candybar) | rolledBack in story report |
| peter-griffin ordering | 3684c5aa8eac at 06:23 reads 05:53 manifest | manifest <2h old gates eligibility; `optimization_ready=false` still bars production mutation | 2026-10-27 persisted gate receipt checks age 25.755m and refuses mutation; see reconciliation |
| crank deadman | watchdog historically read `~/.hermes/profiles/33god-pm/cron/output/777c511a009c/*.md` | Hermes-runner attempts historically wrote output there | historical fresh-file/deadman proof needs its contemporaneous receipt; present output retention starts Nov 18 |
| dumply delivery | `telegram:-5546637302` interactive session | actual transport confirmation must be joined separately from a Candybar success | first post-cutover attempt's usage audit says `response_silent=true` and the retained execution says `delivery_outcome=suppressed`; no Telegram delivery proved |
| verify window | 4 of 6 jobs fire next morning (05:53/06:23/09:00/20:30 local) | verify can't complete same-day | mark cutover in ledger, `verify` pending → status 3; first fires prove it |

## Tasks & Acceptance

**Execution:**
- [x] Write the six manifests under `deploy/migration/manifests/<slug>/candybar.toml` (names: `crank-beat`, `aperture-lane-beat`, `delodocs-triage-second-pass`, `dumply-daily-story`, `token-usage-report`, `token-optimization`), each `runner = {kind="hermes", profile=..., job_id=..., timeout_s=3600}`, tags `[migrated, hermes-agent, wave-7-17]`, timezone per inventory. Noise: default false EXCEPT `crank-beat` (`*/5` = 288 fires/day → `noise=true` like the every-minute canaries; it is a high-frequency agent heartbeat).
- [x] Commit `aperture-lane-monitor.sh` to delorenj/agents `tools/jev-clairic/hermes/` and run its `install.sh` (idempotent copy) so the live script now has a tracked home; add `"scheduler": "external"` to `777c511a009c` and `f3db72089593` in `hermes/cron-jobs.json`; commit+push delorenj/agents (path-scoped). The monitor copy matched MD5; `install.sh` then failed on its pre-existing `skills/operator-tools` path (profile skills are now flat under skillex). The aperture snapshot entry was added in delorenj/agents `e4988580ecdfa561d10a645e50ff605879bd0cda`, and the ledger points to that commit.
- [x] Add the six ledger entries (`uv run candybar migrate plan <id> --write` per job; hermes kind defaults already fill disable=`edit --scheduler external` / rollback=`edit --scheduler internal`); fix up candybar names/manifest-derived fields; commit ledger.
- [x] Register all six candybars `enabled=false` (via `candybar migrate cutover` up to its pin step — the CLI's hermes cutover edits the scheduler, so run cutovers in the safe window: register disabled → pin external → STOP before enable; if the CLI's cutover is atomic, run pin steps by hand and register via API/manifest, then record `candybar_id` in the ledger).
- [x] `hermes-gateway-restart --reason "epic-7 wave 7.17: activate scheduler:external pin for six migrated agent jobs"` — exactly once, after all six pins.
- [x] Enable the six candybars; confirm none double-fires (ticker no longer fires external jobs). Two crank ticks at 17:30 and 17:35 UTC each produced exactly one Hermes output file and one candybar invocation.
- [x] Historical note claims crank deadman green after the first Candybar beat. The underlying Oct 26 output/deadman receipt has **not been recovered** from current retained files, so this old checkbox is not CAND-49 effect proof; see evidence.
- [x] `delodocs-triage-second-pass` (internal): one manual `candybar run` after enable, must succeed; record verification. Invocation `e469178a-7679-4585-90b6-73d4735a1320` succeeded in 47.6s at 17:48Z, tokenSpend=139985; the host executor's Prometheus counter agrees.
- [x] Historical migration steps completed; all six ledger entries have `verification` for a scheduled invocation, with DeLoDocs subsequently decommissioned (Nov 4). The preceding bullets describe the **2026-10-26 snapshot** and must not be read as current acceptance. Exact invocation and usage joins are in [CAND-49 evidence](../../deploy/migration/wave11-cand49-evidence.md).
- [ ] External effects remain separately gated: the original Dumply scheduled attempt was suppressed, not confirmed delivered; the historical crank output/deadman proof has not been recovered from retained Oct 26 artifacts; the Hermes wait-contract defects belong to CAND-36.
- [ ] CAND-49: review this reconciliation and the linked evidence; preserve the historical sprint-status record. Do not mark the story accepted or merge this checkpoint until the missing independent proof and review gates are resolved.

**Acceptance (Given/When/Then):**
- **Given** stories 7.1-7.6 done and live **When** the wave lands **Then** each job's Hermes record is `scheduler: external`, its candybar fires `hermes -p <profile> cron run <id> --wait` on the recorded cron+tz, and rollback is `scheduler: internal` per the ledger
- **Given** the crank beat migrated **When** it fires under candybar **Then** the excluded crank-watchdog still sees fresh beats in the hermes output dir
- **Given** the peter-griffin pair migrated **When** 06:23 fires **Then** it gates on the 05:53 manifest <2h old (verified on first scheduled fires)
- **Given** a hermes-runner invocation **When** it completes **Then** token spend from the attempt record lands in candybar metrics (AD-8 result file), and dumply still delivers to Telegram
- **Given** all six pinned external **When** the one batched `hermes-gateway-restart` runs **Then** it runs exactly once, after every pin, and the ticker never fires a migrated job again

## Open Questions (2026-11-29 reconciliation)

- Which retained October 26 crank output/deadman receipts establish the original observed effect? The current output directory starts November 18; a success invocation is not a preserved effect receipt.
- Can the owning Hermes/Telegram delivery logs independently confirm delivery for the original Dumply slot? The first post-cutover attempt was `response_silent=true` / `delivery_outcome=suppressed`. A later November 15 scheduled attempt has a durable Hermes `delivered` receipt, but transport-side recipient acceptance was not independently checked.
- Who owns the still-enabled Candybar for the paused crank beat? Its seven-day cost window reports 2016 failures and no observed Hermes attempts on sampled ticks; no scheduler state was changed here.
- CAND-36 must resolve the upstream `--wait` identity/error/paused/timeout defects before full runtime acceptance. The host doctor is also `unknown`, not clean; see evidence.

## Spec Change Log

- 2026-11-29: CAND-49 reconciliation added read-only six-job API/Hermes/ledger/manifest comparisons and separate [evidence](../../deploy/migration/wave11-cand49-evidence.md). Historical cutover checkboxes are not current health or effect proof; the first Dumply attempt was suppressed, crank remains paused while Candybar fires, DeLoDocs is retired, and the Peter gate deferred production mutation. Shared ledger is preserved unchanged pending review; all eight ticket criteria remain partial or checkpoint-only.

- 2026-10-26: drafted from epics.md Story 7.17 + cron-inventory.md + live job records.
- 2026-10-26: restored the missing aperture source of truth: delorenj/agents `e4988580ecdfa561d10a645e50ff605879bd0cda` adds `f3db72089593` to the pinned recreate snapshot, and ledger now points there (captured in candybar `b919d70` alongside a concurrent wave's verification). No live job behavior changed.
- 2026-10-26: aperture first scheduled fire 18:00Z succeeded in 3.9s (104.9MB peak), invocation `593f6318-f11a-5483-b658-bc2bfcd33cc4`; `migrate verify` marked it verified, ledger commit `31daa7e`. Six source_of_truth commits were normalized to full canonical SHAs in `75e6f80`. DeLoDocs manual run provided a nonzero token-spend proof; its first scheduled fire remains due 2026-10-27 09:00 EDT.
- 2026-10-26: implementation: six manifests entered main via concurrent wave-7.13 commit `9227b60` (that agent staged the shared manifests dir while they were present); my ledger entries and spec committed in `216657b`, `85985fb`. Delorenj/agents source-of-truth commit `03761d6`; all six registered disabled, pinned `scheduler=external`, one batched gateway restart (pid 584698 → 3248021), then six candybars enabled; ledger state commits `79ce5de`, `bf7bb8f`. Concurrent wave commits temporarily clobbered the ledger; wave-7.13 agent restored all entries in `1365145` (my six included), with live ids and cutover timestamps preserved. Crank-beat first fire verified in `1a9cca2` (17:30Z scheduled success, 170MB peak, 20.9s, no double-fire at 17:35Z). DeLoDocs manual run succeeded at 17:48Z (139985 tokens, counter matches). Aperture, dumply, peter-griffin pair and DeLoDocs first scheduled fire pending.
