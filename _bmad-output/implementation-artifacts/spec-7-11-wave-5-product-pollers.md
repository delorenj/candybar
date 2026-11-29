---
title: 'Story 7.11: Wave 5 — product pollers (telnyx-s3-intake, gruvato-acoustid-check, mobile-deploy-hub-catchup, mobile-deploy-hub-macwatch)'
type: 'feature'
created: '2026-10-26'
status: 'in-review'
route: 'dispatch'
review_loop_iteration: 0
baseline_commit: '216657b461cd32d02da41fde9dc30f8cedaeab10'
context: []
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Four product pollers (HeyMa telnyx-s3-intake every minute, gruvato-acoustid-check every 3h, mobile-deploy-hub catchup + macwatch every 2 min) still run on systemd user timers, and the AD-20 overlap-skip they depend on (deferred from 7.3, owed before any overlap-capable job migrates) is not implemented — today an overlapping systemd start is recorded `failed`.

**Approach:** First land AD-20 in the executor (overlap `skipped` + executor-backlog coalescing) with tests and a redeploy. Then migrate each of the four jobs through the AD-21 ledger (`candybar migrate plan/cutover/verify`): systemd-runner candybars with the inventory's cron + America/New_York, the `.service` units untouched (OnFailure alerting preserved), timers disabled, and each owning repo's source of truth (HeyMa README install step, gruvato unit-header install comment, mobile-deploy-hub `tools/catchup/units/install.sh`) changed and pushed so a re-install cannot resurrect a timer.

## Boundaries & Constraints

**Always:**
- Cutover order per AD-21: register `enabled:false` → retire native scheduler → enable; ledger committed before and after each state change; `source_of_truth.commit` recorded before cutover.
- Wall-clock semantics: cron strings from `cron-inventory.md` verbatim, timezone `America/New_York`; jitter (`RandomizedDelaySec`) dropped and recorded as a deviation.
- Units with `OnFailure=` (telnyx, gruvato) get NO `on_failure` hook on the runner (AD-18 forbids the duplicate; cutover refuses it).
- External-side-effect jobs (both mobile-deploy-hub jobs) are never `candybar run` to test: they verify by first scheduled fire.
- Internal jobs (telnyx, gruvato) get one manual `candybar run` after cutover, which must succeed (gruvato: succeed-or-exit-2-parity if its quota alert is open natively).
- Rollback on any failure: `candybar migrate rollback <id>` immediately; report in rolledBack.
- After the daemon code change, redeploy the container AND restart `candybar-executor` per deploy/README.md (pair deploy, AD-17); confirm `/healthz` 200 and a `deploy-smoke` fire.

**Never:**
- Never leave both schedulers live for a job, and never neither.
- Never edit the four `.service` units' directives (Environment, KillMode, TimeoutStartSec, Slice/Nice, OnFailure stay).
- Never register the candybar-watchdog or any liveness guard as a candybar; no liveness-guard migration in this wave.
- Never restart hermes-gateway (no hermes jobs in this wave).
- No schema/event-vocabulary changes: `skipped.data.reason` is a free string (`overlap`, `executor_backlog_coalesced` need no schema rev).
- No manual runs of the external-side-effect jobs; no per-wave wrapper scripts.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| exec overlap | invoke arrives while same candybar's exec child runs in-process | `skipped` fact `reason=overlap`, command acked, no second child | publish failure → nak(delay=1) |
| systemd overlap (executor-started) | invoke arrives while the executor's own start of the unit is still running | in-process live set catches it: `skipped(overlap)`, acked | as above |
| systemd overlap (external/manual start) | unit `activating`/`active` from a hand start or a pre-restart run | pre-start probe catches it: `skipped(overlap)`, acked | probe raises (user manager down) → nak(delay=1), never a spurious fail |
| overlap race residual | unit goes busy between probe and `start --wait` | runner's existing refusal stands, recorded `failed` (loud, rare) | unchanged |
| manual run during live run | `trigger=manual` while live | same overlap skip (AD-20 has no manual exemption) | as above |
| backlog, one stale command | scheduled command >2 min old, a later non-skipped fire exists ≤ now | `skipped(executor_backlog_coalesced)`, acked | schedule/tz/skip read failure → nak(delay=1) (retry beats wrong skip) |
| backlog survivor | stale scheduled command, no later non-skipped fire ≤ now | runs with `trigger=misfire` (invoked event, claim row, AD-8 env all say misfire) | N/A |
| backlog all-skipped tail | later fires exist but every one is operator-skipped | the command runs (it is the latest non-skipped) | N/A |
| backlog, own fire skipped post-dispatch | the command's fire got an operator skip after its command was published | `skipped` with the operator-skip kind, acked | N/A |
| fresh command | fire ≤2 min old | runs normally, no skip reads | N/A |
| cutover guard | cutover within min(2 min, period/4) of a native/candybar fire, jitter pending, or native run active | `migrate cutover` refuses; `--wait` polls until clear | exit 1/3 per CLI contract |

</frozen-after-approval>

## Code Map

- `src/candybar/executor/worker.py` -- `_execute` checks disabled, then backlog (for every previous-minute scheduled command, not only >120s old), then overlap before `invoked`; `_skip_disabled` generalized to `_skip(reason)` (fact-only, deterministic `uuid5(EXEC_NAMESPACE, f"skipped:{reason}:{key}")`, ack; nak on publish failure). `Executor._live: set[UUID]` (not `ProcessRegistry`) is reserved synchronously after the backlog check, released in `finally`; applies to exec/hermes/executor-started systemd runs.
- `src/candybar/executor/systemd_runner.py` -- `unit_busy(host, unit) -> bool | None` probes LoadState/ActiveState (None when systemd unreachable). In-runner BUSY_STATES refusal remains the race backstop.
- `src/candybar/executor/role.py` -- wires `unit_busy` (SystemdHost.from_env), `fire_context` (schedule+timezone) and `skip_set` (widened skip-window read, `group_skips`, tz-aware) ports.
- `src/candybar/registry/store.py` -- `get_fire_context(session, candybar_id) -> tuple[str, str] | None`; `list_skips` is reused for operator skips (AD-10: SQL stays in registry/).
- `src/candybar/dispatcher/schedule.py` -- reuse `previous_fire()`/`SkipSet` (`previous_fire` calls AD-16 `fire_times()`); no separate cron math.
- `tests/test_executor_overlap.py`, `tests/test_systemd_runner.py` -- 17 overlap/backlog cases plus unit_busy probe cases; old disabled-skip tests remain green.
- `deploy/migration/ledger.yaml` -- four new entries (ids verbatim from cron-inventory.md), driven by `uv run candybar migrate plan <id> --write` then cutover/verify.
- Owning repos: `~/HeyMa/components/telnyx-s3-intake/README.md` (install step drops `enable --now` of the timer, notes candybar + rollback), `~/code/gruvato/deploy/gruvato-acoustid-check.service` header comment (same), `~/code/mobile-deploy-hub/tools/catchup/units/install.sh` (Linux branch stops `enable --now`-ing both timers; still copies all four unit files so rollback-by-path works; comment points at the ledger).
- Reuse, do not modify: the four `.service` units; `deploy/host/*`; the dispatcher's skip paths; `build_candybar_skipped`.

## Tasks & Acceptance

**Execution:**
- [x] AD-20 daemon change (files per Code Map) + tests; full suite green; redeploy container + restart `candybar-executor`; `/healthz` 200 and a post-deploy `deploy-smoke` fire
- [x] Foundation live check recorded: executor active, systemd canary's latest invocation success, tz field on `/candybars`
- [x] HeyMa source-of-truth change committed+pushed; ledger entry `systemd:telnyx-s3-intake` (cron `* * * * *`, tz America/New_York, runner `{kind: systemd, unit: telnyx-s3-intake.service}`, jitter 5 s deviation); cutover via CLI
- [x] Forced-long-run overlap proof on telnyx: hand-start `telnyx-s3-intake.service` across a minute boundary; the candybar fire is recorded `skipped(overlap)` (executor journal + skipped fact), no concurrent units
- [x] One manual `candybar run` of telnyx succeeds; `migrate verify` passes on its next scheduled fire
- [x] gruvato source-of-truth change committed+pushed; ledger entry `systemd:gruvato-acoustid-check.timer` (cron `7 */3 * * *`, jitter 120 s deviation); original cutover and manual smoke succeeded, followed by its first scheduled success at 19:07Z on 2026-10-26. The ledger is `verified`; see CAND-43 reconciliation below. No new run was induced.
- [x] mobile-deploy-hub `install.sh` change committed+pushed; ledger entries for `systemd:mobile-deploy-hub-catchup.timer` (`*/2 * * * *`) and `systemd:mobile-deploy-hub-macwatch.timer` (`1-59/2 * * * *`); cutovers; NO manual runs — both first scheduled fires succeeded and are `verified`
- [x] `sprint-status.yaml` 7-11 → review; `deferred-work.md` AD-20 entry marked resolved; commit+push candybar

**Acceptance Criteria:**
- Given the four timers enabled, when the wave lands, then each job has a ledger entry (`verified` for internal jobs after first scheduled fire; `cutover` + pendingFirstFire for the external two), its timer is disabled and out of `timers.target.wants`, its `.service` is byte-identical to before, and `candybar migrate status --probe` shows no native scheduler active
- Given telnyx's unit is hand-started across a minute boundary, when the candybar fire arrives, then it is recorded `skipped` with `reason=overlap` and exactly one instance of the unit ran (AD-20)
- Given the executor was down past a fire, when it returns with queued commands, then only the latest non-skipped fire runs (trigger `misfire`); the rest are recorded `skipped(executor_backlog_coalesced)` — proven by a live pause/resume drill on the executor with a test candybar or by integration test
- Given gruvato's unit keeps `OnFailure=gruvato-acoustid-alert.service`, when a candybar-started run exits 2, then the alert unit fires (ntfy path intact) and the runner carries no `on_failure`
- Given mobile-deploy-hub ships a new release (`tools/hosts.mjs` re-runs `install.sh`), when that happens after cutover, then the timers stay disabled (install.sh no longer enables them)
- Given any job fails on candybar, when discovered, then `migrate rollback` restores the timer first and disables the candybar

## Implementation Notes

- Unattended workflow run (orchestrator-dispatched): the step-02 approval checkpoint and step-03/04 human halts are recorded as proceeded-through, matching the documented deviation of stories 7.1-7.6. Review layers will run inline (no subagent tool in this session).
- Story owns the deferred AD-20 item (deferred-work.md, from 7.3): it names telnyx-s3-intake and mobile-deploy-hub-catchup — this wave's jobs — as the settle deadline.
- AD-20 skip facts are fact-only (no invocations row), the same record path as 7.5's `reason=disabled` skip; the "+ registry row" wording in AD-20 refers to the dispatcher's skip-entry rows for operator skips. Skips are visible via the executor journal and the `bloodbank.cron.candybar.skipped` event. An overlap-skipped fire has no invocation row (nothing ran).
- Overlap applies to manual triggers too (AD-20 states the rule without exemption); a skipped manual run surfaces via the `skipped` event and executor journal, not as an API invocation row.
- Backlog threshold constant: 120 s (AD-20's "more than 2 minutes").
- Design refinement during implementation (2026-10-26): the "backlog walk cap 1440" matrix row was replaced — `previous_fire()` walks straight back from `now`, so the check is O(stored skips), not O(backlog minutes), and needs no cap. The replacement row pins the case where the command's OWN fire was operator-skipped after dispatch (latest non-skipped fire is older than the command's fire): it is recorded `skipped` with the operator-skip kind, not `executor_backlog_coalesced`.
- Live foundation check (17:31Z): executor active; `/healthz` 200; systemd canary's latest scheduled invocation `success` with nonzero memory/cpu; `/candybars` returned `timezone` on every row. Final daemon pair-deploy at 18:12Z (after the exact-minute boundary fix), post-deploy `deploy-smoke` success at 18:13Z, memory 262144B; public `/healthz` 200. Unit suite after 3 DST cases, tick-parse guard and exact-boundary regression: 1111 passed, 71 skipped; ruff clean. The backlog tests pin America/New_York fall-back fixed-hour, fall-back wildcard-hour and spring-gap semantics using the shared fire-time helper.
- Source-of-truth retirement commits pushed: HeyMa `fe19f9f900d25b29fe325e16f5e07839eddc7dc8`, gruvato `b3346622926fb6010a8da3300decbafce288f415`, mobile-deploy-hub `403dc4c39b3697533c2475e7b17f6dff2818c41e` (+ installer regression tests `fff1e30`). The current installed hub release's `install.sh` copy was updated to match the repo; a hub release re-installs the non-enabling script. All four `.service` unit directives are unchanged; `OnFailure` is still present on both telnyx and gruvato. Re-ran the installed hub `install.sh v1.2.25` at 14:04 EDT: both timers stayed inactive; the two focused Node suites passed 57/57. The current release's installer remains byte-identical to the repo version.
- All four jobs cut over by `candybar migrate`, timers retired; four committed `deploy/migration/manifests/<name>/candybar.toml` files match the ledger definitions exactly. This sentence originally recorded an interim state before Gruvato's first scheduled fire. CAND-43 readback on 2026-11-29 found **all four verified** and every native timer retired; see below. No external job was manually run.
- First scheduled fires: telnyx 17:47Z success, memory 75460608B; catchup 17:50Z success, memory 43098112B; macwatch 17:51Z success, memory 31342592B. Internal manual runs: telnyx 17:47:38Z success, gruvato 17:48:34Z success. Gruvato's native check last succeeded 16:08:05Z, no alert open.
- Forced-long-run overlap proof: hand-started `telnyx-s3-intake.service` at 13:52:39 EDT across its 13:53 scheduled fire, finished 13:53:05 with exit 0; executor logged `telnyx-s3-intake skipped (overlap)` at 13:53:00, and no second unit run was started. The `skipped` fact is deterministic per (reason, key).
- Executor pause/resume drill 17:37:08–17:41:00Z: tick commands queued while executor stopped. The first code cut coalesced older 17:38 but allowed 17:40 to run just after 17:41, which overlap-skipped the 17:41 fire — a real ordering defect caught live. Two regression fixes landed: `9fc8b20` checks every earlier-minute command for a later fire (2m threshold now only relabels a survivor to misfire); `73e31d7` decides backlog before reserving the overlap slot, so a slow DB read cannot block the current fire. Both re-deployed and tested, no rollback of migrated jobs needed. The drill cost one DOWN/RECOVERED watchdog page and interrupted an unrelated long-running task on the executor (recorded fail); do not repeat it lightly.

## Spec Change Log

## Review Triage Log

- `worker._backlog_decision` initial >2min-only check — **high, patched** (`9fc8b20`): live executor-pause drill at 17:41Z proved a 17:40 queued command (only 60s old) ran and overlap-skipped the current fire. Every previous-minute command now checks for a later non-skipped fire; the >2min threshold only changes a surviving run's trigger to `misfire`. Regression: `test_a_previous_minute_command_does_not_steal_the_current_minutes_run`.
- `worker._execute` first cut reserved the live slot before awaiting the backlog DB reads — **medium, patched** (`73e31d7`): a command later coalesced could still overlap-skip the current fire during the read. Backlog is decided before the await-free live-slot reservation. Regression: `test_a_stalled_backlog_read_does_not_claim_the_overlap_slot`.
- `worker._backlog_decision` used `ceil_minute(now)` as the exclusive `previous_fire` bound — **high, patched** (`249fbc1`): at exactly HH:MM:00, the just-due fire was excluded, so an earlier command falsely survived. The exclusive bound is now the NEXT minute. Regression freezes the worker clock at a minute boundary.
- `worker._tick_fire` caught ValueError only — **low, patched** (`7470db9`): an out-of-range integer tick could raise OverflowError/OSError, crashing the task without ack/nak. It now treats these as unparseable; regression pins the boundary.
- mobile-deploy-hub had two tests asserting `install.sh` enables the retired timers — **medium, patched** (`fff1e30`): a normal hub test run would fail after the source-of-truth change; worse, restoring the old assertion would resurrect the schedulers. The tests now assert files remain for rollback and the installer never enables either timer; 57 focused tests pass.
- Spring/fall DST regression gap — **medium, covered** (`1a2abbc`): the original AD-20 tests used UTC only despite this wave's New York wall-clock requirement. Three deterministic tests now pin fixed-hour fall-back, wildcard-hour fall-back and spring-gap backlog rulings via shared `previous_fire`/`fire_times`.
- Gruvato `OnFailure=` is still `gruvato-acoustid-alert.service` (live `systemctl show`), and the runner manifest has no `on_failure`. Deliberately did not induce a quota-alert failure to avoid an artificial ntfy page. The first scheduled success subsequently occurred at 19:07Z on 2026-10-26 (ledger verification `b609caaa-ba31-5563-abbb-2cbd6713ec3c`). CAND-43's isolated exit-2 fixture in `tests/test_wave5_acceptance.py` covers failed runner result and one modeled unit-owned alert activation without a real send.

## CAND-43 reconciliation (read-only evidence, 2026-11-29 UTC)

This is a later acceptance check, not a repeat migration. The frozen intent above and the original 2026-10-26 drill log remain historical. The source-of-truth commits above are ancestors of the owning repositories' local `origin/main`; subsequent owner deletions are HeyMa `cd0f4f6`, Gruvato `3f2cf89`, hub `b05f557`. No timer was restored, job run invoked, Candybar registration changed, infrastructure deployed, or Plane ticket mutated for this check. Raw API/journal captures were kept outside the repository in the profile scratch; the values below are an allowlisted summary, not a copied private call log.

### AC1–2: definition, drift and next fire

At **2026-11-29 04:30:11Z**, `GET /candybars/{uuid}` and `/runner` returned an enabled, unarchived `systemd` definition for each row below; name, description, tags, schedule, timezone and unit matched its committed `deploy/migration/manifests/<name>/candybar.toml` and the `wave: '7.11'` ledger entry. The manifest and ledger definitions compare equal in the isolated `test_wave5_acceptance.py` contract test. The separate read-only `/schedule` window from 04:42Z to 09:43Z returned the first upcoming time shown below; each equals `dispatcher.schedule.next_fire()` in the New York zone for that read. These are **UTC** instants; they are not promises about a later read.

| Job / ledger id | UUID | Cron (`America/New_York`) / runner unit | First upcoming at 04:42Z read |
| --- | --- | --- | --- |
| `telnyx-s3-intake` / `systemd:telnyx-s3-intake` | `01a17952-2ab7-78f1-a008-f994a0aaf1c7` | `* * * * *` / `telnyx-s3-intake.service` | 04:43Z |
| `gruvato-acoustid-check` / `systemd:gruvato-acoustid-check.timer` | `01a17953-d39d-708b-a96c-7cceefab032b` | `7 */3 * * *` / `gruvato-acoustid-check.service` | 05:07Z |
| `mobile-deploy-hub-catchup` / `systemd:mobile-deploy-hub-catchup.timer` | `01a17954-67f1-75f3-8f29-19df110d8a9c` | `*/2 * * * *` / `mobile-deploy-hub-catchup.service` | 04:44Z |
| `mobile-deploy-hub-macwatch` / `systemd:mobile-deploy-hub-macwatch.timer` | `01a17954-c1ed-7e0a-9f4c-dc1213778ea4` | `1-59/2 * * * *` / `mobile-deploy-hub-macwatch.service` | 04:43Z |

The ledger preserves Telnyx `RandomizedDelaySec=5s` and `OnBootSec=60s` dropped, Gruvato `RandomizedDelaySec=120s` dropped, Telnyx/Gruvato/catchup `Persistent=true` replaced by Candybar misfire policy, catchup/macwatch `AccuracySec=15s` dropped, and **macwatch `Persistent=false`** with no catch-up mapping. Existing `test_executor_overlap.py::test_backlog_uses_shared_dst_fire_times` covers both New York fall-back folds and spring gap, and previous-minute/late-command coalescing, including latest-non-skipped misfire survival. It does not assert that macwatch gains native `Persistent=true` semantics.

### AC3–4: one clock, owner provenance and recovery limit

`uv run candybar migrate status --wave 7.11 --probe --json` from the Candybar checkout returned four `verified`, `enabled: true`, `disablePending: false`, `native: retired` rows. The ledger histories retain the cutover's disabled registration → native retirement → activation (migration procedure in `deploy/migration/README.md`) and each scheduled `verify` receipt. `systemctl --user show` found all four `.timer` units `LoadState=not-found`, `ActiveState=inactive`, with empty fragment path; their owner source files were intentionally deleted on Nov 10/11/21, not merely disabled. The `.service` units are still loaded. `sha256sum` of installed units matched owning-repo HEAD bytes: Telnyx `a77fdf7a…a689c40d8aaf0`, Gruvato `e52ea9fb…f372c0a42ee4`, catchup `d19ded74…f315e420c39bc`, macwatch `4760dbe0…fd3f81`. The existing Candybar env drop-ins are `50-candybar.conf`, not edits to unit source. `systemctl show` retains Telnyx `OnFailure=telnyx-s3-intake-alert.service` and Gruvato `OnFailure=gruvato-acoustid-alert.service`; both alert units are loaded. Installed hub `install.sh` hashes equal the owning-repo version (`162ce48b…78f88f924c75`).

HeyMa README and Gruvato `.service` header say Candybar owns the cadence (migration commits `fe19f9f` / `b334662`, present in `origin/main`); hub migration commit `403dc4c` and deletion commit `b05f557` are likewise present in `origin/main`. Current hub `tools/hosts.mjs` calls the release-copy installer, which copies **services only** and removes stray old timer copies. `node --test tools/catchup/install-forward-only.test.mjs tools/catchup/catchup.test.mjs tools/hostkey.test.mjs tools/hosts/hosts.test.mjs` in the owning repo: **140 pass, 0 fail** using hermetic fixtures. Separately, an isolated HOME/systemctl-shim run of the current `install.sh` with both obsolete timers pre-created exited 0, removed both timers, installed both services, and made only a shimmed `daemon-reload` call. It did not touch a live service or device.

**Recovery is no longer the ledger's original rollback-by-path.** The four `rollback:` arrays are historical cutover records; their timer paths no longer exist. Do not run `migrate rollback` with those paths, reintroduce a native timer, or use `migrate decommission` on an operating Candybar. For an incident, preserve the Candybar definition and diagnose the existing service/runner; if an owner explicitly decides to restore a native clock, prepare and approve its source-of-truth and exact ledger commands in a separate migration, then coordinate retiring Candybar **before** activating the other clock and verify the native and registry state. The generic ledger rollback procedure is availability-first and can leave two clocks when the API is down; `disable_pending: true` is **not** a one-clock pass until the registration is confirmed disabled and pending clears. This reconciliation took no recovery action.

### AC5–6: overlap, backlog and alert ownership

The original Telnyx hand-start across 13:53 EDT on 2026-10-26 remains the historical live proof: `skipped(overlap)` with no second unit start, recorded above. The isolated `test_executor_overlap_uses_real_runner_and_claims_once` cases now drive **`Executor.handle_message → run_target → run_systemd`** for Telnyx, catchup and macwatch. `SystemdHost` points every manager, journal, unit and runtime operation to pytest-private paths. A file-gated `systemctl start --wait` shim holds the first request while the test delivers the next valid fire derived from that job's committed manifest and the shared New York `next_fire()` helper (one minute for Telnyx, two minutes for each hub job). This compresses logical fire time; it does not wait for a real scheduled fire or execute an owning service's `ExecStart`.

The cases observe **one private systemctl start request, one successful in-memory claim, one terminal success record and one `CandybarSkippedEvent(reason=overlap)`**. Before releasing the first request, they assert the skipped key created no claim, invocation row or second invoked fact. After release, only the first key has a terminal record. The first-start wait, second command and completion waits are bounded; release occurs in `finally`, and the shim has its own deadline. Existing AD-20 tests still cover externally busy units, manual-trigger overlap, skip publish/dedupe, previous-minute backlog, latest-non-skipped survival and New York DST. These are real executor/runner integration tests over a **modeled manager and in-memory store**, not live systemd or PostgreSQL concurrency proof. No executor outage or real mobile action was induced.

`test_gruvato_on_failure_is_pinned_unit_owned_without_duplicate_hook` embeds the exact `deploy/gruvato-acoustid-check.service` blob from published owner commit **`3f2cf8930343cd6a7ef252a744c582effc0a1d7f`**, SHA-256 **`e52ea9fbf7d296c14420fd22be2ff372c0a42ee4d17c8ad3ae03b146ce1699d0`**; a read-only `git show <commit>:<path> | sha256sum` recheck matched this digest. The test verifies the digest before installing the blob privately with its alert target renamed to a random `cand-43-*` marker unit. The shim reads the installed unit's actual `OnFailure=` directive and the private marker unit's `ExecStart`, and executes only the allowlisted local marker script when modeling exit 2. The real runner resolves `Result=exit-code` / `ExecMainStatus=2` as failure, and exactly one marker line is observed. A deliberately injected duplicate `on_failure` marker hook is suppressed by the real `run_on_failure`, which reads the same unit directive through private `show`.

Two controls break the alert condition: **removing `OnFailure` while retaining exit 2 yields zero manager-alert events/marker executions**, and **success exit 0 with `OnFailure` retained also yields zero alerts**. In the no-directive failure case, the injected hook does execute once, proving that the hook path is not merely a no-op. All four committed runner manifests separately remain free of `on_failure`. This proves parsed-directive-driven **modeled manager activation** and Candybar hook suppression; installed-unit readback above proves configuration only. **Neither is evidence that actual systemd delivered an ntfy notification.** No live failure, manager activation or outbound alert was induced.

### AC7: scheduled invocation joined to outcome

`GET /invocations/{id}` confirmed all four ledger `verification.invocation_id` values are scheduled terminal successes, exit 0. Original receipts, respectively: Telnyx `b958e9f7-c33a-5c29-9d43-5447484cffd3` at 2026-10-26 17:47Z (25,720ms, 75,460,608B), Gruvato `b609caaa-ba31-5563-abbb-2cbd6713ec3c` at 19:07Z (98ms, 20,938,752B), catchup `d451ded3-4765-5519-a702-955e52a7fc70` at 17:50Z (701ms, 43,098,112B), macwatch `48f2f5f4-9158-56aa-bb0d-83649dd3e42c` at 17:51Z (3,542ms, 31,342,592B). These are **historical receipt/readback**, not newly executed checks.

The 04:30Z API history read and read-only recent service journals provide **current** joins:

| Job | Latest sampled scheduled terminal success (UTC) | Runtime / memory / CPU seconds | Effect readback (no private content) |
| --- | --- | --- | --- |
| Telnyx | `ed71cb1b-4c0a-5ec9-9474-5dc6873d5ecc`, 04:30Z | 616ms / 45,867,008B / 0.409844s | service journal has `run_complete`, `delivered: 0` (valid no-new-recordings outcome) |
| Gruvato | `59d6112c-2a0e-5b1d-8248-8e998b6f843c`, 02:07Z | 227ms / 21,827,584B / 0.086232s | service quota-check JSON reports `searches: 3`, `refused: 0`, `needsAttention: false`, `overage: refuse`; no alert open |
| Catchup | `bfddd697-4cc8-521b-9f1c-ff1934cd5aed`, 04:30Z | 266ms / 45,707,264B / 0.170723s | service journal reports `HUB_CATCHUP_IDLE` for QA and Android: nothing pending; no install claimed |
| Macwatch | `23652a16-999b-5d55-84e2-b843ae1a98d7`, 04:29Z | 4,114ms / 32,804,864B / 0.941389s | service journal records start/finish with no `HUB_MACWATCH_{WAIT,CANCELLED,ERROR}` line in the sampled window; source `watch()` logs only actions/errors, so this is a **bounded no-action inference**, not independent GitHub CI state verification |

Journals correlate by service, cadence and timestamps, not by a Candybar invocation ID printed into every service log; the API is the source for terminal/metering. No manual mobile run occurred. No claim is made that an installation, cancellation, or intake delivery occurred during this quiet window.

### AC8: checks and limits

Revised candidate checks: `uv run pytest -q tests/test_wave5_acceptance.py tests/test_executor_overlap.py tests/test_systemd_runner.py tests/test_migrate_ledger_native.py tests/test_migrate_ops.py`: **153 passed, 7 skipped** (5.18s). `uv run ruff check` on those files and `git diff --check`: **pass**. The Wave 5 file alone: **7 passed** (1.25s); its negative/positive controls are assertions within the Gruvato case, not separate test-count entries. The owning hub's hermetic Node result remains **140 passed, 0 failed**, independently confirmed in review; no new live installer run was needed.

The original candidate's full `uv run pytest -q` result remains **2190 passed, 80 skipped, 10 failed**: six failures in `test_cand50_repairs.py`, one in `test_scheduling_policy.py`, three in `test_context_sync.py` resolving pytest temporary paths under profile `cache/scratch` as an excluded Candybar context. Independent review ran the affected selection on exact baseline `a7df8af17f65735c36bd22376fafc7a82569f92a` and candidate `62be4f3768091e316f8835c9b9068051ae687dc7`: **the same 10 failures and 57 passes** on each. The full suite was not rerun after these isolated test/evidence revisions. Full `uv run ruff check .` remains **103 pre-existing findings**, independently identical on baseline/candidate and rechecked during this revision. They are **not confined to Hermes scripts**: findings also include `scripts/export_usage.py`, `src/candybar/migration/ledger.py`, `tests/test_autosync.py` and `tests/test_usage_portability.py`. Scoped lint is green; neither full gate is claimed green and no unrelated files were repaired.

`uv run candybar doctor --repo . --live --json` was run from the **original checkout**, exited **2/unknown**: repository policy pass; unrelated systemd-system `update-notifier-download.timer`, `update-notifier-motd.timer` violations and unknown Hermes `earshot-pm:b0a35860840f` ownership remain visible. This does not certify all host schedules. Remote hosts, other users' private crontabs and n8n without an export remain outside its audit. Independent re-review and landing are parent-owned; this branch has not been pushed or landed and no Plane state was changed.

## Design Notes

Why the overlap probe lives in the worker, not only in the runner: the skip must be recorded BEFORE `invoked` is published and the claim row commits, or a skipped run would masquerade as a started invocation. The runner's own BUSY_STATES refusal stays as the backstop for the check-then-start race (a hand `systemctl start` landing between probe and start) and still records `failed` — loud and rare beats silent.

Backlog coalescing needs no inter-command coordination: "a later non-skipped fire ≤ now exists" is a pure function of (fire, now, schedule, skips), so exactly one command in any queued burst survives regardless of processing order.

## Verification

**Commands:**
- `uv run pytest -q` -- existing suite green plus the new AD-20 tests
- `uv run ruff check .` -- clean
- `curl -s https://candybar.delo.sh/healthz` -- 200 after redeploy
- `uv run candybar migrate status --wave 7.11 --probe` -- four entries, native schedulers inactive
- `uv run candybar migrate verify <id>` -- internal jobs reach `verified`; external jobs exit 3 until first scheduled fire
- `systemctl --user list-timers --all | grep -E 'telnyx|acoustid|mobile-deploy'` -- timers inactive
- `journalctl --user -u candybar-executor.service --since -10min | grep -i 'overlap\|coalesced'` -- the forced-long-run proof

**Manual checks (if no CLI):**
- `GET /candybars/{id}/invocations?limit=3` for each migrated job after its first scheduled fire: trigger `scheduled`, metered (memoryPeakBytes > 0 for systemd units)
