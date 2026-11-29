# CAND-39 — Story 7.7 Wave 1 acceptance reconciliation evidence

## Reviewed delivery and installed proof — 2026-11-29 09:18 UTC

**Reviewed source delivered; board acceptance remains with candybar-pm.** Parent
reported reviewer `sa-0-09b97adf` **ACCEPTED SPEC + QUALITY** for exact Candybar
`d3672d8a9b02ddfbc1ac9113628ebf4b1a828726`, srvls
`af22ae35f1721d51618e04a39da5850c5a331e14`, and infra
`294fc66cdd3e5b0e179c73907a6907eabb17e9eb`. The live ticket was reread in full
before integration: unchanged In Progress, unassigned, no hold or new restriction.
The carrier used standing owning-repo source-delivery authority; no board write.

### Published source and preservation

Each canonical checkout was already on main. In each repo,
`git pull --no-rebase origin main` preceded the reviewed-branch merge and push.
Read-only remote-main queries and ancestry checks proved every exact reviewed
commit is included; reviewed file contents survived integration unchanged.

| repo | pushed integration commit | result |
|---|---|---|
| srvls | [`8e22e1722a9624e0566c3608970f5944b0a16ad5`](https://github.com/delorenj/srvls/commit/8e22e1722a9624e0566c3608970f5944b0a16ad5) | reviewed `af22ae3…` included; pushed by 09:13:34Z |
| infra | [`997df3b352ab65bc3e39691ad00ae938dc9fab94`](https://github.com/delorenj/infra/commit/997df3b352ab65bc3e39691ad00ae938dc9fab94) | reviewed `294fc66…` included; pushed by 09:13:38Z |
| Candybar | [`d8b0e77833c93074b3084ec03ff02cf6ffb77792`](https://github.com/delorenj/candybar/commit/d8b0e77833c93074b3084ec03ff02cf6ffb77792) | reviewed `d3672d8…` included; pushed by 09:14:36Z |

The dirty canonical ledger was reread under its migration lock. Its bytes matched
the reviewed candidate and its diff matched **only** the previously produced
weekly CLI verification (status, verification fields, one append-only event).
The carrier checkpointed that precise delta as
[`8a2a710`](https://github.com/delorenj/candybar/commit/8a2a710), using explicit
`git add -- deploy/migration/ledger.yaml` and `git commit --only --` path scope,
then pulled/merged while still holding the lock. No ledger rewrite occurred.
Before and after SHA-256 remained
`50bf674e6ca9b2eae01487630e1cd9e1b88cbb489086d68c4718b5ca609cf213`.
No other wave/history changed. Canonical ledger is now committed, not dirty.

Infra's unrelated tracked diff and complete porcelain status compared identical
before/after merge. Existing untracked files and Candybar `runtime/` were left
untouched. No checkout switch, stash, reset, rebase, unit installation, manual
housekeeping invocation, alert, rollback, or daemon/executor/gateway restart.
Infra's already committed normal Nov 29 snapshot `93aef5b…` was preserved in
ancestry and pushed with the ordinary integration, not rerun or edited.

### Installed four-mode and scheduled-effect proof

At **09:17:19.384536Z**, actual CLI invocations of
`/home/delorenj/code/infra/bin/srvls` (table, `--json`, `--md`, `--prom`) resolved
to **`/home/delorenj/code/srvls/srvls` on landed main**. Successful API GETs before
and after proved lifecycle/definition stability across the CLI reads:

- API: **229 unique registrations**; JSON: **229 Candybar items**, 782 total items.
- Every one of the ten exact wave-1 names, schedules and states appeared in all
  four modes; complete NY timezone text survived table/Markdown rendering.
  JSON and parsed Prometheus labels carried explicit cron and timezone for all ten.
- Real `prometheus_client.parser.text_string_to_metric_families` parsed the
  installed `--prom` output: **258 samples**, **229 unique info identities**,
  all labels equal current API registration name/cron/timezone/state.
- Existing aggregate contract remained **136 enabled / 93 disabled** Candybars.
  A separate real-parser control round-tripped quote/backslash/newline labels
  and proved a duplicate name emits one last-observation info series.
- Infra landed source assertions passed **10/10**: retirement README rows,
  RETIRED notices, retained `[Install]`, and live/source service bytes. Zellij's
  README row explicitly names `zellij-ark-adopt.service`; no unit was installed.

The **first normal srvls-metrics scheduled terminal receipt after integration**
was observed without triggering anything manually:

| field | retained value |
|---|---|
| invocation | `0a8d786f-24bc-5083-9b23-3eab98d7e267` |
| registration | `01a17941-6b32-7ab3-b126-f61d74d9593d` |
| trigger / tick | `scheduled` / `tick:29932395` |
| started / finished UTC | `2026-11-29T09:15:00.736068+00:00` / `2026-11-29T09:15:02.446890+00:00` |
| result / exit | `success` / `0` |
| runtime / memory peak | `1706 ms` / `36786176 B` |
| CPU load / CPU seconds | `0.1287` / `0.219485` |

The unchanged installed service writes
`/home/delorenj/.local/state/node-exporter-textfile/srvls.prom` via temporary
file + rename. Readback mtime **09:15:02.432295Z** lies inside that exact receipt
window; bounded systemd journal shows Starting **09:15:00.771947Z** and Finished
**09:15:02.441124Z**. Parsed textfile: **259 samples**, **229 info series**, all
ten wave-1 identity/schedule/zone/state labels correct; aggregate Candybars remain
136 enabled / 93 disabled. Point-in-time textfile SHA-256:
`1762d48bf030401bf6ab3420f8b4f39a4862693d7164f635d0d1e460aa169beb`.
Different total sample counts from subsequent CLI reads reflect changing native
inventory, not a Candybar identity/count mismatch. Supporting read-only capture
and assertion script: profile scratch `cand39-landed-live.{json,py}`; durable
receipt identity, metrics, effect hash and source links are retained here.

### Landed gates and remaining limits

- Canonical landed code with `CAND39_SRVLS_SOURCE=/home/delorenj/code/srvls/srvls`
  ran the seven-file focused command retained below, basetemp
  `$TMPDIR/cand39-landed-regressions`: **241 passed, 7 skipped in 15.32s**, zero
  xfails. Skips require throwaway live systemd unit installation, still not run.
- Changed-path ruff **passed**. Whole-repo ruff: **exit 1, 102 findings**, exactly
  equal path/code/row/column to pre-integration main
  `e72d36bd83da387679e1f4a96f5c278ef03853b9` exported to profile scratch. This is
  not the older candidate base's 103-finding count and is not a green full gate.
  Whole-repo pytest was not rerun.
- Landed srvls unittest **6 OK in 7.024s**; smoke **PASS** (780 items / 259 prom
  samples at that observation); approval registry **75 stories / 150 rows PASS**
  and approval mutation regressions **PASS**.
- Exact canonical `uv run candybar migrate status --wave 7.7 --probe --json`
  returned **10 verified/enabled/native retired, disablePending=false**, exit 0.
- Exact canonical `uv run candybar doctor --repo . --live --json` returned
  **exit 2**, repo pass / machine unknown, at 09:15Z: unchanged update-notifier
  download/motd violations and `hermes:earshot-pm:b0a35860840f` ownership unknown.
  Findings remain visible for CAND-50; audit scope limits below still apply.

**AC4 and AC5's source/installed delivery gates are now satisfied.** AC1–3,
AC6–7 retain the reviewed evidence below, supplemented by the fresh migration
probe and new scheduled metrics receipt. AC8 has exact independent source review,
published owning-repo commits and executed landed scoped gates; the whole-host
audit and unrelated lint remain incomplete, not green. Parent owns final ticket
acceptance/closure. The remainder is the **retained pre-integration review
snapshot**, including its then-pending wording; it must not be read as current
publication, dirty-ledger or installed-binary status.

## Pre-integration review snapshot

**Review candidate, not landed or accepted.** The current ticket's eight ACs
supersede the original implementation plan. No job was invoked, re-registered,
cut over, rolled back or re-run during this reconciliation. The sole migration
write was `migrate verify` for the existing weekly receipt; all subsequent host
checks were read-only. No daemon, executor, gateway, timer or alert was changed.

## Candidate delivery and evidence boundaries

- Candybar: branch `cand-39-wave1-reconcile-20261129`, worktree
  `/home/delorenj/code/33GOD/candybar/.worktrees/cand-39-wave1-reconcile-20261129`.
  Initial checkpoint `3424ffbaefbe173299679975c985f6b4aa30f0a1`; the follow-up
  commit carrying this corrected report and hardened tests is the review head.
- srvls: pushed candidate
  [`af22ae35f1721d51618e04a39da5850c5a331e14`](https://github.com/delorenj/srvls/commit/af22ae35f1721d51618e04a39da5850c5a331e14),
  branch `cand-39-registry-output-20261129`, worktree
  `/home/delorenj/code/srvls/.worktrees/cand-39-registry-output-20261129`.
- Infra: pushed candidate
  [`294fc66cdd3e5b0e179c73907a6907eabb17e9eb`](https://github.com/delorenj/infra/commit/294fc66cdd3e5b0e179c73907a6907eabb17e9eb),
  branch `cand-39-retired-docs-20261129`, worktree
  `/home/delorenj/code/infra/.worktrees/cand-39-retired-docs-20261129`.
- Existing delivered sources: infra
  [`cc7383805549e7ec4af3c428150109cef85ff1fc`](https://github.com/delorenj/infra/commit/cc7383805549e7ec4af3c428150109cef85ff1fc)
  and srvls `5defafc`. `git ls-remote` plus ancestry checks confirmed both
  are ancestors of their observed remote main heads (infra `60d476cf…`,
  srvls `591b4024…`). Candidate refs were read back separately; not on main.
- Original live capture: profile scratch `cand39-live.json`, observed
  **2026-11-29 08:14 UTC**. It contains definitions, native properties,
  byte comparisons, first/current receipts and bounded service journals.
- Follow-up: profile scratch `cand39-rereview-live.json`, observed
  **2026-11-29 08:51:18 UTC**, produced by `cand39-rereview-live.py`.
  It records successful live registry ↔ candidate srvls output comparisons,
  next fires and direct first/Docker receipt GETs. These scratch files are
  supporting local captures; the durable receipt identities and results are
  recorded below, not dependent on scratch retention.

## AC1 — Reconcile registry, ledger, manifests and pauses: observed PASS

`uv run candybar migrate status --wave 7.7 --probe --json` from the canonical
checkout returned **10 verified, 10 enabled, 0 disablePending, 10 native retired**.
There is exactly one API registration per wave-1 name, and each id agrees with
the ledger. Definitions and runner GETs agree with the ten tracked manifests.
There were no paused/archived wave-1 jobs; no lifecycle flags were changed.
`tests/test_wave1_acceptance.py` pins exact membership and all ten contracts.

The only ledger delta is weekly `cache-prune`: `cutover → verified`, its
verification fields, and one appended `verify` history event. Other jobs and
waves are unchanged. At **08:42:50 UTC**, under the canonical migration lock,
canonical and candidate ledger bytes both had SHA-256
`50bf674e6ca9b2eae01487630e1cd9e1b88cbb489086d68c4718b5ca609cf213`.
The canonical ledger remains dirty with this shared delta. **Do not discard,
restore or overwrite it to land the candidate.** Recompare under lock against
fresh main and preserve any subsequent other-wave changes.

## AC2 — Schedule, runner, next fire, hardening, deviations, DST: observed PASS

All runners are `kind=systemd`. At the 08:51 UTC observation, `/schedule` from
the next minute boundary returned the following upcoming, non-skipped fires;
each matched the shared `fire_times` helper with the API cron and zone.

| candybar | cron | timezone | runner unit | API next fire (UTC, Nov 29) |
|---|---|---|---|---|
| cache-prune-codex-tmp | `17 * * * *` | America/New_York | cache-prune-codex-tmp.service | 09:17 |
| cache-prune-daily | `23 5 * * *` | America/New_York | cache-prune-daily.service | 10:23 |
| cache-prune | `7 5 * * 0` | America/New_York | cache-prune.service | 10:07 |
| docker-prune | `41 5 * * *` | America/New_York | docker-prune.service | 10:41 |
| state-maintain | `40 5 * * *` | America/New_York | state-maintain.service | 10:40 |
| user-logrotate | `17 5 * * *` | America/New_York | user-logrotate.service | 10:17 |
| zellij-ark | `*/2 * * * *` | UTC | zellij-ark-adopt.service | 08:52 |
| gnome-shell-restart | `0 * * * *` | America/New_York | gnome-shell-restart.service | 09:00 |
| srvls-metrics | `*/5 * * * *` | UTC | srvls-metrics.service | 08:55 |
| srvls-snapshot | `10 4 * * *` | America/New_York | srvls-snapshot.service | 09:10 |

Actual ledger deviations (not inferred generic jitter):

- codex-tmp: `RandomizedDelaySec=3min dropped`;
  daily/docker/logrotate: `10min dropped`; weekly/state-maintain: `15min dropped`.
- zellij-ark: `OnUnitActiveSec=2min → cron */2`, phase not preserved;
  `OnBootSec=1min` start dropped; `AccuracySec=15s` wakeup coalescing dropped.
- srvls-metrics: `OnUnitActiveSec=5min → cron */5`, phase not preserved;
  `OnBootSec=2min` dropped; `RandomizedDelaySec=20s dropped`.
- gnome-shell-restart and srvls-snapshot have **empty deviation lists**.
- Persistent timer behavior is superseded by the documented dispatcher cursor
  / AD-6 misfire policy, not another ledger deviation: only the latest missed
  non-skipped fire runs, using its scheduled idempotency identity; earlier
  missed fires inside the 24h window are coalesced/skipped. A fresh install
  with no cursor never misfires. This is not identical to native timer startup.

All ten live service files resolve to infra and are byte-identical to their
tracked source. Retirement `cc73838` changed/imported scheduling sources, not
existing service execution/hardening. Live `ProtectSystem=no` and
`NoNewPrivileges=no` remain as authored; this is preservation, not a new
hardening claim. The runner integration is the existing `50-candybar.conf`.

Actual preserved `OnFailure` routes: cache-prune×3 and docker-prune →
`cache-prune-alert.service`; state-maintain → `state-maintain-alert.service`;
user-logrotate → `user-logrotate-alert.service`. **zellij-ark-adopt,
gnome-shell-restart, srvls-metrics and srvls-snapshot have no OnFailure** in
source or live readback. No runner failure hook was added; no alerts were fired.

DST regressions cover six fixed NY wall-time schedules on 2026-11-01 and
2027-03-14, and both fall-back hours for hourly codex-tmp/GNOME. All pass.

## AC3 — Native retirement and CLI transitions: observed PASS

All ten live native timer probes returned `LoadState=not-found`,
`ActiveState=inactive`, empty `UnitFileState`, empty realtime next, monotonic
next `infinity`; `is-enabled` returned **exit 4, `not-found`**. These are
retired/unlinked timers, not the previously claimed loaded-disabled timers.
There were zero matching enabling links in the config/runtime/system user
unit wants directories. Source `.timer` files remain for authorized recovery.

Retained history records the CLI cutover sequence (disabled registration →
native retirement → activation); zellij also records rollback/re-cutover (AC7).
No new transitions or raw native toggles were performed. The independent AD-22
watchdog is outside wave 1 and was not changed.

Recovery is the ledger CLI, for example
`uv run candybar migrate rollback systemd:zellij-ark`; its exact recorded native
command is `systemctl --user enable --now /home/delorenj/code/infra/systemd/user/zellij-ark.timer`.
All other entries retain their own analogous absolute source path. This is
recovery documentation, **not a command run during this task**. An outage
rollback is not certified until its exact Candybar is disabled and
`disable_pending` clears (migration README's availability-first limitation).

## AC4 — Tracked homes and installation safeguards: candidate complete, LANDING PENDING

The original import/retirement commit `cc73838` is published on infra main.
gnome-shell-restart, srvls-metrics and srvls-snapshot live paths resolve to
`infra/systemd/user/`; their bytes match source. All ten timer sources retain
RETIRED notices and `[Install]` for ledger path-based recovery; none was
installed or enabled by this work. Existing srvls README directs operators to
the tracked infra sources, marks old timer snippets historical, and says the
services are scheduled by Candybar.

The missing ten wave-1 rows in infra's retired-timer table are fixed by pushed
candidate `294fc66…` (only `systemd/user/README.md`, ten added rows). A read-only
assertion verified all ten notices, `[Install]` sections, service/recovery
sources and README rows. Shared infra changes were untouched. **The new rows
are not yet delivered on main, so AC4 is not declared accepted.**

## AC5 — srvls coverage: candidate PASS, installed integration pending landing

Original collector/README `5defafc` is on srvls main. Candidate `af22ae3…`:

- preserves complete table schedule/timezone using dynamic SCHED width;
- adds raw JSON `cron` and `timezone` without removing existing fields;
- adds escaped `srvls_candybar_info{name,schedule,timezone,state} 1`, bounded
  to one series per unique registration name (last duplicate wins);
- preserves existing aggregate metric counts. No invocation/session IDs,
  descriptions, paths or URLs enter info labels. This bounded inventory info
  metric is an engineering contract, not an unresolved policy decision.

At 08:51 UTC the live GET `/candybars` succeeded with **229 registrations**;
actual candidate `collect_all()` returned **229 Candybar items** (781 total
inventory items). All ten wave-1 names/cron/timezones/states matched API data
and appeared in table/JSON/Markdown/Prometheus output; info labels matched.
This exercises the candidate against production read-only; it is not a claim
that the scheduled installed binary already has the candidate change.

The installed collector already includes all ten jobs in its table/JSON/MD;
retained infra snapshot `docs/inventory/2026-11-28.md` contains them. Existing
scheduled Prometheus textfile covers aggregate counts; it will gain identity
series only after reviewed srvls integration. Silence on API failure was
never used as proof of registry coverage.

Owning-repo tests `tests/test_candybar_outputs.py` use a private HTTP server and
exercise all ten exact schedules across all four modes, paused state, correct
backslash/quote/newline escaping, duplicate-name bounded identity and unchanged
aggregate counts. A connected nonresponsive private server exercises the real
five-second timeout and leaves a native item intact. Subprocess run,
check_output and Popen plus non-allowlisted HTTP/socket connects fail closed;
the fixture's own loopback socket remains usable. Candybar's opt-in seam has
matching escape guards and no strict xfails. Results are in AC8.

## AC6 — First and current scheduled receipts plus effects: observed PASS

`uv run candybar migrate verify systemd:cache-prune.timer` from the canonical
checkout at 08:14 UTC recorded the existing first scheduled receipt; it did not
run cleanup. It appended one verify event and set the weekly verification.
The retained first receipts below were directly GET-read again at 08:51 UTC;
all are **trigger=scheduled, result=success, exit=0**. CPU load is retained for
all; historical API `cpuSeconds` is null (not fabricated).

| job | retained first invocation | start UTC | runtime ms | memory peak B | cpuLoad |
|---|---|---|---|---|---|
| cache-prune-codex-tmp | c930cb71-918f-5b10-a7b5-652d89d18a1d | 2026-10-26 18:17:00 | 160 | 10125312 | 0.3666 |
| cache-prune-daily | 41e3d561-e198-59c2-85a6-5cff35e60b2e | 2026-10-27 09:23:00 | 6711 | 179417088 | 0.7931 |
| cache-prune | 547b21ea-a9a8-5e03-99d4-0cf294a8cac7 | 2026-11-01 10:07:00 | 72906 | 3637362688 | 0.6085 |
| docker-prune | f0c53df2-c091-5410-91b2-00e8f97f18a7 | 2026-10-27 09:41:00 | 10263 | 80699392 | 0.5603 |
| state-maintain | 193384c3-7e7e-5af7-9b74-24243a8683ac | 2026-10-27 09:40:00 | 5097 | 461082624 | 0.5791 |
| user-logrotate | 7be7474e-82e1-58fd-a81b-90e5bb582b2b | 2026-10-27 09:17:00 | 3268 | 250232832 | 0.7682 |
| zellij-ark | 0093d4a5-bb45-576b-9134-ef9717c245f6 | 2026-10-26 17:36:00 | 643 | 13639680 | 0.8645 |
| gnome-shell-restart | c6484dba-fa13-57ca-a00b-0f6666f2dbe2 | 2026-10-26 18:00:00 | 185 | 4337664 | 1.0022 |
| srvls-metrics | df5c10a9-181d-5a36-9cce-e2a9a345721e | 2026-10-26 17:30:00 | 1697 | 28966912 | 0.2163 |
| srvls-snapshot | 1b8fcb56-4f95-5a84-889f-11c222e2d7fb | 2026-10-27 08:10:00 | 2167 | 37842944 | 0.1274 |

Latest completed scheduled receipts **as of the 08:14 UTC capture** (not a
claim that fast jobs stopped firing afterward). All scheduled/success/exit 0:

| job | invocation | start UTC | runtime ms | memory peak B | cpuLoad | CPU seconds |
|---|---|---|---|---|---|---|
| cache-prune-codex-tmp | 6974ae47-853a-5945-82a7-b935e1600050 | 2026-11-29 07:17:00 | 191 | 11984896 | 0.2312 | 0.044155 |
| cache-prune-daily | d3e0ee89-9ed4-539a-81b3-1e37f0fc553e | 2026-11-28 10:23:00 | 11885 | 484483072 | 0.7296 | 8.670846 |
| cache-prune | a27d91e5-542d-528e-99bc-aa6209ba1c95 | 2026-11-22 10:07:00 | 96496 | 6606503936 | 0.5328 | 51.4129 |
| docker-prune | 98238760-61bb-5f93-bad6-3276dcb5ab52 | 2026-11-28 10:41:00 | 12829 | 76697600 | 0.6358 | 8.156296 |
| state-maintain | 08afed0d-fe06-53be-a88a-f066103fb696 | 2026-11-28 10:40:00 | 434 | 29581312 | 0.4329 | 0.187867 |
| user-logrotate | a41ab51b-b36b-5a2c-ae5a-ea63e5093b23 | 2026-11-28 10:17:00 | 45613 | 3742814208 | 0.5654 | 25.789486 |
| zellij-ark | a7e70259-2b21-567e-a31f-eeb3ae9d645b | 2026-11-29 08:14:00 | 269 | 9068544 | 0.8841 | 0.237831 |
| gnome-shell-restart | 4757553a-c3c4-5672-adaa-1297e983a42b | 2026-11-29 08:00:00 | 248 | 4497408 | 0.4996 | 0.1239 |
| srvls-metrics | 68a8b07b-0ca6-50be-b038-14e0b5eddc6c | 2026-11-29 08:10:00 | 1166 | 33239040 | 0.2019 | 0.235397 |
| srvls-snapshot | 2605c0f3-8f19-58b5-9a79-d69801b64c92 | 2026-11-28 09:10:00 | 1392 | 34451456 | 0.2265 | 0.3153 |

Effect joins use journal windows from one second before API start through one
second after finish, plus installed entrypoint inspection where silent:

- codex-tmp: 07:17Z journal removes 11 + 24 stale dirs; `failed_steps=0`.
- daily: 10:23Z journal removes aged updater/runner artifacts; keeps running
  versions/headless Chrome; `failed_steps=0`, approximately 12121 MiB freed.
- weekly: Nov 22 10:07–10:08:36Z journal cleans caches/stale builds, preserves
  running or service-named projects; `failed_steps=0`, approximately 13393 MiB
  freed. Metering matches journal 51.412 CPU seconds / 6.1G peak.
- Docker: direct GET `/invocations/98238760-61bb-5f93-bad6-3276dcb5ab52`
  confirms **scheduled**, `tick:29931041`, 10:41:00.022712–10:41:12.856651Z.
  This is NOT a manual smoke receipt. The bounded service journal is
  05:41:00–05:41:12 EST: `start (dry=0 cutoff=7d)`, images removed/untagged=10,
  anonymous volumes removed=19, `done failed=0`, CPU 8.156s / peak 73.1M.
  The API's CPU 8.156296s and 76697600B agree with that rounded journal.
- state-maintain: 10:40Z journal reduces hook-hub receipts 369→359 MiB;
  other DB retention completes and transcript sweeps legitimately find 0 files.
- user-logrotate: 10:17–10:17:45Z journal completes rotation + sweep;
  log-sweep deletes a stale log, reclaimed amount rounds to 0.0M; existing
  status/config files remain present. No forced rotation was run.
- ark: 08:14Z journal shows start/finish of **zellij-ark-adopt.service**.
  Source uses `zellij-ark -q`, so it does NOT emit an "already adopted" line.
  Successful quiet adoption is joined to current safe state: at 08:51Z the
  only live zellij server PID 1635929 is in
  `background.slice/zellij-server-ark.service/adopted`, and ark unit is active.
  This supports the intended adoption/idempotent outcome; it does not prove
  whether that particular run moved a PID versus found it already safe.
- GNOME: 08:00Z start/finish has no restart output. Unchanged source counts
  `lsof` rows and calls `Meta.restart` only above **100000**. A safe read at
  08:48Z counted **1431**, and GNOME PID 6434 started **Nov 12 12:46:07 EST**,
  over 16 days earlier. This supports a legitimate threshold no-work outcome,
  **not a dispatched restart**. The historical count at the exact fire was
  not logged; source, bounded journal and process continuity are the evidence.
- metrics: 08:10Z receipt and service journal agree with the captured
  `srvls.prom` 03:10 EST mtime; later read shows its normal 08:50Z update and
  aggregate Candybar counts 136 enabled / 93 disabled, matching 229 registry
  entries. Candidate info labels were not claimed as already installed.
- snapshot: Nov 28 09:10Z receipt and journal join the existing inventory file;
  infra commit `ac96ddfca7d3e90b1f3327ed75efbeb31b23cfc8` records the nightly
  Nov 28 snapshot and is an ancestor of observed remote main. The service's
  ExecStartPost commits; it does not itself prove an immediate push.

## AC7 — Retained one-job rollback proof: historical PASS, not repeated

The [original spec's Implementation Notes](spec-7-7-wave-1-infra-housekeeping.md#implementation-notes)
retain the native-fire observation: **13:34:00 EDT, Oct 26**, service
`ExecMainStartTimestamp` advanced while the Candybar was disabled. Ledger:

1. 17:28:30Z initial cutover, enabled.
2. 17:33:01.289059Z native restored by rollback.
3. 17:33:01.392896Z exact Candybar `01a17941-ac64-7f65-bd20-f20d8d84e0bf` disabled.
4. Retained spec observation at 17:34:00Z, before re-cutover.
5. 17:34:37.621030Z re-cutover, next fire 17:36Z.
6. Scheduled receipt `0093d4a5-bb45-576b-9134-ef9717c245f6`, success, 643ms,
   13639680B, cpuLoad 0.8645; verify event at 17:38:04.819661Z.

Current native retirement/disablePending=false are verified in AC1/AC3.
**The October journal is no longer retained; it was not re-probed as proof.**
This criterion relies on the retained contemporaneous spec observation plus
append-only history and API receipt, as permitted by the live AC. No drill
was repeated and no historical journal output was reconstructed.

## AC8 — Reviewable evidence and gates: PARTIAL until independent review/integration

This report corrects the initial checkpoint's inaccurate deviation amounts,
OnFailure routes, timer states, rollback journal claim, GNOME restart claim,
and srvls policy/ownership blockers. The old spec links here without changing
its frozen intent. Historical receipt data, current read-only observations,
private tests, pending delivery and audit findings are separated.

Executed gates on this corrected candidate:

```bash
CAND39_SRVLS_SOURCE=/home/delorenj/code/srvls/.worktrees/cand-39-registry-output-20261129/srvls \
  uv run pytest -q -rs -p no:cacheprovider \
  tests/test_wave1_acceptance.py tests/test_wave1_srvls.py \
  tests/test_migrate_ledger_native.py tests/test_migrate_ops.py \
  tests/test_systemd_runner.py tests/test_runners.py tests/test_firetimes.py \
  --basetemp "$TMPDIR/cand39-rereview-final2"
# 241 passed, 7 skipped in 14.89s; zero xfails.
```

- The seven skips explicitly require `CANDYBAR_TEST_SYSTEMD=1` and would
  install throwaway live units; they were not enabled for this no-side-effect
  reconciliation. Runner/migration private-fixture checks did execute.
- Default (without opt-in source) two-file run: **25 passed, 8 skipped in
  0.63s**. Those eight skips are all srvls seam tests, not a passing integration
  run. The explicit command above ran all eight.
- Changed-path `uv run ruff check tests/test_wave1_acceptance.py
  tests/test_wave1_srvls.py`: **All checks passed**. `git diff --check`: clean.
- Additional whole-repo `uv run ruff check .`: **exit 1, 103 errors**. Exact
  pre-candidate base `36a24991eb80f565aa3cadfa6fe85bc19b060bfd`, exported to
  profile scratch, returned the **same 103 (path/code/row/column) findings**.
  Mostly pre-existing `agents/hermes/pm` scripts, plus existing usage/autosync
  and ledger lint. None were hidden or fixed outside this scope. Whole-repo
  pytest was not rerun; the scoped gate above is not a full-suite claim.
- srvls `python3 -m unittest discover -s tests -p 'test_*.py' -v`:
  **6 tests OK in 7.024s** (2 existing collector tests + 4 new tests with
  all-mode/ten-job subtests). This is separate from the previously reported
  upstream 13-test regression selection; those counts are not combined.
- srvls `bash tests/test_smoke.sh`: **PASS**, 780 inventory items, 257 prom
  samples; JSON/MD/table parse and inspect-injection checks passed. These
  inventory totals are point-in-time, not a constant.
- srvls approval/fixture regressions also passed: 75 stories / 150 canonical
  criterion rows; Story 1.2 approval and mutation regressions PASS. These are
  source-contract tests, not additional live scheduled-execution receipts.
- Infra source-only notice/README/recovery assertions: **10/10 PASS**; no
  install or native enable command was used.

Exact required doctor command run from **canonical**
`/home/delorenj/code/33GOD/candybar`:

```bash
uv run candybar doctor --repo . --live --json
# exit 2; status unknown; repo pass; machine unknown.
```

Unrelated retained findings: system `update-notifier-download.timer` and
`update-notifier-motd.timer` violations; external owner unknown
`hermes:earshot-pm:b0a35860840f`. Counts: registry 229, systemd-user 27,
systemd-system 26, crontab 11, Hermes 21. Remote hosts/other users' private
crontabs/n8n were not audited. No wave-1 bypass was reported; **doctor is not
green**. CAND-50 owns scheduling-policy follow-up; no exemptions were added.

## Remaining delivery gates

- Parent obtains independent spec + quality re-review of **all exact candidate
  commits** before landing; no board writes or acceptance by this worker.
- After review, parent integrates owning-repo candidates and verifies installed
  output. AC4's README and AC5's improved installed output remain pending until
  that integration. No extra owner approval or Prometheus policy decision is
  required for these ordinary source changes.
- Preserve shared canonical ledger delta: locked fresh comparison before
  integration; never reset, overwrite, rebase or stash someone else's changes.
- Keep unrelated doctor/lint findings visible. Review and source delivery may
  be assessed independently of the incomplete whole-host audit.
