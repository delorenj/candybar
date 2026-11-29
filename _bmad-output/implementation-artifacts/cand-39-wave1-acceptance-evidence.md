# CAND-39 — Story 7.7 Wave 1 acceptance reconciliation evidence

Evidence candidate, **not landed**. Branch `cand-39-wave1-reconcile-20261129`,
worktree `/home/delorenj/code/33GOD/candybar/.worktrees/cand-39-wave1-reconcile-20261129`.
Observed live 2026-11-29 ~03:14–04:35 EST (08:14–09:35 UTC). No job was invoked,
re-registered, cut over, rolled back or re-run; every live read below is a
registry API read, a `systemctl show`/`is-enabled` read, or a journal read.

Live observation capture: `~/.hermes/profiles/candybar-pm/cache/scratch/cand39-live.json`
(read-only probe `cand39-observe.py`; locked fresh ledger read, `/candybars`,
per-job GETs, `/schedule` two-hour window, systemd properties, journals).

## AC1 — Registry ↔ ledger ↔ manifests, no duplicates, pauses preserved: PASS

- `uv run candybar migrate status --wave 7.7 --probe --json` (canonical checkout):
  all 10 entries `verified`, `enabled: true`, `disablePending: false`,
  `native: retired`. Weekly `cache-prune` now reports
  `verifiedBy: 547b21ea-a9a8-5e03-99d4-0cf294a8cac7` (see AC6).
- Registry readback: exactly one `/candybars` registration per job (matched by
  name AND id); per-job GET schedule/timezone/runner matches the ledger and the
  manifest byte-for-byte contract (enforced by `tests/test_wave1_acceptance.py`
  — 10 parametrized manifest↔ledger contract checks, all passing).
- No paused wave-1 job exists; nothing to preserve (all ten `enabled: true`).
- Ids (ledger → candybar_id): codex-tmp `…fd6d`, daily `…4f58`, weekly `…3e8d`,
  docker-prune `…764c`, state-maintain `…e893`, user-logrotate `…4056`,
  zellij-ark `…4e0bf`, gnome-shell-restart `…dfca`, srvls-metrics `…9593d`,
  srvls-snapshot `…9fc48` (full ids in ledger/capture).

## AC2 — Schedules, runners, hardening, OnFailure, deviations, DST: PASS

- Contract (enforced as regression): `17 * * * *` NY codex-tmp;
  `23 5 * * *` NY daily; `7 5 * * 0` NY weekly; `41 5 * * *` NY docker;
  `40 5 * * *` NY state; `17 5 * * *` NY logrotate; `*/2 * * * *` UTC
  zellij-ark→`zellij-ark-adopt.service` (accepted deviation);
  `0 * * * *` NY gnome-shell; `*/5 * * * *` UTC srvls-metrics;
  `10 4 * * *` NY srvls-snapshot. All runners `kind: systemd`.
- Deviations recorded in ledger: `RandomizedDelaySec=15min` dropped on
  cache-prune×3/docker-prune/state-maintain/user-logrotate/gnome-shell/srvls-snapshot;
  `RandomizedDelaySec=30s` dropped on srvls-metrics; `Persistent=true` dropped
  on codex-tmp/daily/weekly/docker/gnome/srvls-snapshot (dispatcher catch-up
  policy supersedes); zellij-ark guard = period/4 = 30 s.
- Hardening preserved: live `systemctl --user show` of all 10 services matches
  the infra source bytes (`sourceLiveSameBytes=true`, sha256 in capture) —
  `ProtectSystem`, `NoNewPrivileges`, `ProtectHome`/`PrivateTmp` etc. unchanged;
  metering confined to the candybar drop-in `50-candybar.conf`.
- OnFailure preserved: cache-prune-codex-tmp, cache-prune-daily, cache-prune,
  docker-prune → `cache-prune-alert.service`; state-maintain →
  `state-maintain-alert.service`; user-logrotate → `user-logrotate-alert.service`;
  zellij-ark-adopt → `zellij-ark-alert.service`; gnome-shell →
  `gnome-shell-alert.service`; srvls-metrics/srvls-snapshot have none natively
  (unchanged — no new alerting added).
- DST pins (`tests/test_wave1_acceptance.py`): fixed wall times hold across
  2026-11-01 fall-back (UTC-5) and 2027-03-14 spring-forward (UTC-4) for the six
  fixed-time NY jobs; hourly jobs (codex-tmp :17, gnome :00) fire in BOTH
  fall-back hours (05:00Z and 06:00Z on 2026-11-01). 238-test gate passed.

## AC3 — Native timers retired, CLI-only transitions, AD-22 untouched: PASS

- `systemctl --user show <timer>` for all ten: `LoadState=loaded`,
  `ActiveState=inactive`, `UnitFileState=disabled`, no
  `NextElapseUSecRealtime`/`Monotonic` (0) → no pending native fire.
- Zero `*.wants/<timer>` links under `~/.config/systemd/user`,
  `/run/user/1000/systemd/user`, `/etc/systemd/user`.
- All transitions are ledger history actions (`plan`/`cutover`/`verify`
  CLI entries; zellij-ark also `rollback` + re-`cutover`, see AC7) — no manual
  `systemctl enable` anywhere in history.
- AD-22 `candybar-watchdog.timer` (system scope) untouched and out of scope.
- `uv run candybar doctor --repo . --live --json` (canonical checkout) exit 2
  ("could not audit"): no wave-1 timer among violations. Pre-existing findings
  kept visible, unrelated to wave 1: system `update-notifier-download.timer`
  /`update-notifier-motd.timer` violations and
  `hermes:earshot-pm:b0a35860840f` external-execution-without-owner unknown.
  These are out of scope (scheduling-policy lane CAND-50); doctor exit 2 is
  "not auditable", never a green light.

## AC4 — Infra sources, installation docs, no resurrection: PASS (with one noted doc gap)

- All ten `.service` sources exist at `/home/delorenj/code/infra/systemd/user/`
  and are byte-identical to live `~/.config/systemd/user` units (symlinked by
  install). Retirement commit `cc73838` ("systemd/user: retire wave-1
  housekeeping timers to candybar (33GOD/candybar wave 7.7)") is on infra
  `origin/main`; `git diff cc73838 -- <10 services>` shows the services were NOT
  modified by retirement — only timers retired. No `.bak` files.
- Recovery path: ledger `rollback` command per entry
  (`systemctl --user enable --now <unit_file>`), exercised once on zellij-ark
  (AC7); timer source files still exist in infra (`timerSourceExists=true`), so
  rollback needs no re-materialization.
- Noted gap (pre-existing, out of this lane to fix): infra
  `systemd/user/README.md` "Retired timers (candybar migration, Epic 7)" table
  lists only wave-7.15 timers (dev-journal-ensure-nightly,
  dev-journal-reconcile, sync-daily-reports-to-s3) — the ten wave-1 timers are
  absent from that table. The infra working tree is dirty with unrelated user
  files, so I did not commit there. Owner: infra repo owner; suggested next
  command: append the ten wave-1 rows to that table in a path-scoped commit.
- Resurrection safeguard: candybar-side regression `tests/test_wave1_acceptance.py`
  pins the exact ten-job ledger/manifest contract so a drifted or resurrected
  registration is caught by the repo gate.

## AC5 — srvls registry coverage (table/json/prom/md, known-fixture, live, timeout fallback): PARTIAL — two genuine gaps

Read-only contract probe `tests/test_wave1_srvls.py`
(`CAND39_SRVLS_SOURCE=/home/delorenj/code/srvls/srvls`, private fixtures; never
touches the live API or systemd):

- PASS (4 fixed tests, table/json/prom/md): known registry fixture with one
  enabled + one paused candybar appears in all four output modes; enabled state
  maps to `enabled`, paused maps to `disabled`; JSON preserves full schedule
  text `23 5 * * * (America/New_York)`; native usr-svc fallback item survives
  collection alongside candybar items. srvls's own suite (`tests/test_candybar.py`,
  13 tests, unittest) also passes on its clean main `591b402`.
- PASS (timeout): real non-responsive TCP server accepted the connection and
  answered nothing; `collect_all()` returned after the documented `timeout=5`
  (measured 5.0–6.5 s window) with the native item intact and zero candybar
  items — isolated fallback works.
- Live coverage PASS: `/home/delorenj/code/infra/bin/srvls` (symlink to srvls
  main) table shows all ten wave-1 jobs with `candybar` source; 2026-11-28
  snapshot markdown `/home/delorenj/code/infra/docs/inventory/2026-11-28.md`
  (auto-committed by srvls-snapshot job) contains all ten rows under
  `## candybar`; textfile `/home/delorenj/.local/state/node-exporter-textfile/srvls.prom`
  mtime 2026-11-29 03:10 EST matches srvls-metrics' 08:10 UTC fire.
- GAP 1 (strict xfail): table mode truncates the SCHED column at 16 chars —
  `23 5 * * * (America` loses the timezone. Table JSON/MD preserve it; the
  table view silently drops it. Fix belongs in srvls (dynamic SCHED width);
  I prototyped and reverted it — srvls is a separate repo, no change landed.
- GAP 2 (strict xfail): Prometheus mode emits only aggregate
  `srvls_items{type="candybar",state="enabled"} 1` / `{state="disabled"} 1`
  counts — no per-registration name/schedule identity. Per the monitoring
  strategy (Prometheus owns numeric series; per-identity labels like job names
  are cardinality, and schedule text is not numeric), per-job schedule identity
  arguably does NOT belong in Prometheus at all — so AC5's "prom registry
  coverage" requirement needs an explicit decision: either accept aggregate
  counts as the prom contract, or route per-job identity to Candystore/a bounded
  projection. Owner: srvls owner + monitoring strategy owner.
- srvls repo is clean at `591b402`; feature commit `5defafc` (collect_candybar,
  all four output modes, inspect branch) is on `origin/main`. No srvls change
  was made by me; the temporary worktree was removed and its branch deleted.

## AC6 — First scheduled + current scheduled results, runtime/memory/CPU, intended effects: PASS

Weekly receipt reconciled via locked CLI, no re-run:

- `uv run candybar migrate verify systemd:cache-prune.timer` (canonical checkout,
  locked fresh ledger read) recorded the retained first scheduled fire
  `547b21ea-a9a8-5e03-99d4-0cf294a8cac7` (scheduled, tick:29892127,
  2026-11-01T10:07:00Z — exactly the fire the cutover detail predicted),
  success exit=0, runtime 72906 ms, memory 3 637 362 688 B, cpuLoad 0.6085.
  Ledger entry moved `cutover → verified`; the appended history record is the
  only mutation (4-hunk diff, docker-prune line-range only from context overlap
  — no other wave touched). Delta preserved verbatim in this candidate's
  `deploy/migration/ledger.yaml`; canonical checkout reverted after capture.
- All ten jobs: retained first scheduled verification receipts exist in the
  ledger and resolve via `/invocations/<id>` (ids in AC1/ledger). Current
  scheduled results (all `success`, exit 0, trigger `scheduled`, metered):

| job | latest scheduled fire (UTC) | runtime | mem peak | cpu | effect evidence |
|---|---|---|---|---|---|
| cache-prune-codex-tmp | 2026-11-29 07:17 | 191 ms | 11.98 MB | 0.2312 | journal: sweep exit 0 |
| cache-prune-daily | 2026-11-28 10:23 | 11.9 s | 484 MB | 0.7296 | journal: daily sweep |
| cache-prune (weekly) | 2026-11-22 10:07 | 96.5 s | 6.61 GB | 0.5328 / 51.41 cpu-s | journal: weekly sweep (uv/bun/npx/mise/pnpm/go caches, HF, targets, venvs, node_modules) |
| docker-prune | 2026-11-28 10:41 | 12.8 s | 76.7 MB | 0.6358 | journal: `docker system prune` output |
| state-maintain | 2026-11-28 10:40 | 434 ms | 29.6 MB | 0.4329 | journal: state maintenance |
| user-logrotate | 2026-11-28 10:17 | 45.6 s | 3.74 GB | 0.5654 / 25.79 cpu-s | journal: logrotate runs; `~/.local/state/user-logrotate/status` + `hermes.conf` present |
| zellij-ark | 2026-11-29 08:14 | 269 ms | 9.07 MB | 0.8841 | adopt journal: "already adopted/no-op" (intended no-work path) |
| gnome-shell-restart | 2026-11-29 08:00 | 248 ms | 4.50 MB | 0.4996 | journal: restart command dispatched; shell uptime continuity evidence below |
| srvls-metrics | 2026-11-29 08:10 | 1.17 s | 33.2 MB | 0.2019 | textfile `srvls.prom` mtime 03:10 EST == fire time |
| srvls-snapshot | 2026-11-28 09:10 | 1.39 s | 34.5 MB | 0.2265 | infra commit auto-created `docs/inventory/2026-11-28.md` on origin/main |

- Intended no-work honored: zellij-ark adopt run reports already-adopted; no
  duplicate sessions. gnome-shell-restart: each hourly fire exits 0 in ~250 ms;
  the user's live session was never disrupted (no manual restart was performed;
  evidence is journal timestamps only).

## AC7 — Retained zellij-ark rollback evidence, no repeated drill: PASS

- Ledger history for `systemd:zellij-ark`: `cutover` ok → `rollback` ok
  (2026-10-26, restore native timer) → native fire observed
  (journal 2026-10-26 17:32:50–17:34:38 UTC shows the native
  `zellij-ark.timer`-driven service run between rollback and re-cutover) →
  re-`cutover` ok → `verify` ok by first scheduled candybar fire
  `0093d4a5-bb45-576b-9134-ef9717c245f6` (17:36:00 UTC, 643 ms, success).
- Rollback path uses the ledger's own CLI action; no hand-rolled systemctl.
- Drill NOT repeated per ticket scope; retained evidence satisfies the AC.

## AC8 — Spec evidence, regression gates, doctor from canonical checkout: PASS (gaps above kept open)

- This artifact separates historical receipts (ledger/registry), current
  observations (2026-11-29 live capture), and acceptance gaps (AC4 doc table,
  AC5 two srvls gaps, doctor exit-2 environment findings).
- Gates (this worktree):
  - `uv run pytest -q -p no:cacheprovider tests/test_wave1_acceptance.py
    tests/test_wave1_srvls.py tests/test_migrate_ledger_native.py
    tests/test_migrate_ops.py tests/test_systemd_runner.py tests/test_runners.py
    tests/test_firetimes.py --basetemp "$TMPDIR/cand39-pytest2"`
    → **238 passed, 7 skipped, 2 xfailed in 14.47s** (skips are pre-existing
    platform/systemd skips; the 2 strict xfails are the srvls AC5 gaps above).
  - `uv run ruff check tests/test_wave1_acceptance.py tests/test_wave1_srvls.py`
    → clean after the lambda→list fix.
  - `git diff --check` clean.
- New files (owned by this candidate):
  - `tests/test_wave1_acceptance.py` — exact 10-job membership, manifest↔ledger
    contract, disable/rollback commands, source-of-truth commit, cutover
    history presence, DST pins.
  - `tests/test_wave1_srvls.py` — opt-in (`CAND39_SRVLS_SOURCE`) private-fixture
    srvls contract probe; skipped by default so the repo suite never needs the
    srvls checkout.
- Modified: `deploy/migration/ledger.yaml` — only the
  `systemd:cache-prune.timer` verify receipt + history line (the CLI's own
  locked write), plus nothing else. Verified hunk count = 4 (context overlap
  renders docker-prune header lines in hunks; no docker-prune field changed —
  byte-diff confirmed by `git diff` inspection).

## Residual open items (owner + next command)

1. AC5 prom identity decision — srvls owner + monitoring owner: decide whether
   aggregate `srvls_items{type="candybar"}` counts satisfy prom coverage or
   whether per-job identity belongs in Candystore. Next: comment on the srvls
   board / open a ticket; no code change is authorized from this lane.
2. AC5 table truncation — srvls owner: widen SCHED column dynamically
   (`w_sched = max(16, max(len schedule))`). Prototype verified, not landed.
3. AC4 infra README retired-timers table — infra owner: append the ten wave-1
   rows to `systemd/user/README.md` in a path-scoped commit (infra tree is
   dirty with unrelated user files; I did not touch it).
4. Doctor exit 2 environment findings (`update-notifier-*` violations,
   earshot-pm unknown owner) — scheduling-policy lane (CAND-50). Kept visible.

Do not land before independent review.
