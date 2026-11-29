# CAND-45 — Wave 7 (AutomaticAI gateway operations) reconciliation evidence

Date: 2026-11-29. Scope: reconcile the existing wave-7.13 delivery against the
ticket's 8 ACs. No application-code changes; no runtime mutations; no board
edits. Worktree `.worktrees/cand-45-wave7-reconcile-20261129`, branch
`cand-45-wave7-reconcile-20261129`, base `main @ 7f618e8`.

## AC1 — Nine ledger entries reconciled against API readback

Readback: `uv run candybar show <job>` for all nine (2026-11-29 ~04:41 local).

| Job | Ledger status | API state | Schedule/tz match | Notes |
|---|---|---|---|---|
| newapi-allowances | decommissioned (handoff) | enabled, tag `project:client-portal` | `*/5 * * * *` UTC ✓ | Owned by client-portal `.candybars/newapi-allowances.candybar.toml` (same id `01a1793a-…`, `enabled=false` in file is not synced — API shows enabled). Running: 4820 invoked; recent runs success. |
| newapi-vm-health | verified | enabled | `*/5 * * * *` UTC ✓ | 9700/9700 success. |
| newapi-db-pull | verified | enabled | `5 8 * * *` America/New_York ✓ | Fires 08:05 local (Sat 11-28 08:05 success, 1m22s). |
| newapi-claude-token | decommissioned | archived | n/a (retired) | 823/823 fail exit 1; archived 2026-11-12. Not revived. |
| newapi-oauth-connections | verified | enabled | `*/5 * * * *` UTC ✓ | Recent runs success (op vault ops green). |
| newapi-openrouter-sync | verified | enabled | `47 3 * * *` America/New_York ✓ | Sun 11-29 03:47 success. |
| newapi-staff-sso | verified | enabled | `7 * * * *` UTC ✓ | Fires hourly at :07 (04:07, 03:07, 02:07 UTC success). |
| newapi-token-watch | verified | enabled | `30 8 * * *` America/New_York ✓ | Sat 11-28 08:30 success. |
| aai-free-scout | verified | **paused** | `37 4 * * *` America/New_York ✓ | Last fire Thu 11-12 04:37 success. See discrepancy D1. |

**D1 (recorded, not resumed):** `aai-free-scout` is `paused` in the registry;
no ledger or spec entry records who paused it or why. Treated as a later
intentional pause per the ticket; left paused. Owner confirmation requested
via parent PM.

The spec's "Pending first scheduled fire" notes (openrouter-sync, token-watch,
free-scout, staff-sso, db-pull) are historical: all five have since fired on
schedule and are ledger-verified.

## AC2 — Schedule/timezone/service identity

- All eight active candybars use runner `{"kind": "systemd", "unit": <name>.service"}` — the original `.service` units, no exec replacements.
- Actual fire times (above) match the contract, including staff-sso minute :07 UTC and db-pull 08:05 America/New_York (after the ~07:35 excluded anacron dump).
- Documented deviations retained per ledger entry: `RandomizedDelaySec` jitter dropped, `OnBootSec`/`OnActiveSec` boot re-arm dropped, `Persistent=true` catch-up replaced by candybar misfire policy. No completion dependencies added; DST semantics unchanged.

## AC3 — Native clocks off; rollback valid

- `systemctl --user is-enabled/is-active <job>.timer` for all nine: **not-found / inactive**. `systemctl --user list-timers --all` shows no newapi-*/aai-free-scout timer. No competing native clock.
- Cutover evidence retained in ledger history (plan → cutover → verify per entry; allowances shows the 2026-10-26 rollback and the 2026-11-12 re-cutover before handoff).
- Rollback commands present for all non-decommissioned entries. vm-health rollback re-validated 2026-11-29: `git -C ~/code/client-portal cat-file -e f337c6f7:gateway/ops/systemd/newapi-vm-health.timer` succeeds — the removed timer is restorable from the recorded source revision (client-portal `@ 0f79ec1d` deleted the file; ledger history records the rollback update).
- API-outage caveat retained: rollback restores the native timer but is not a single-clock pass until candybar is confirmed disabled.
- Decommissioned entries (allowances handoff, claude-token archive): never rolled back.

## AC4 — Installer/docs anti-resurrection (client-portal, read-only here)

Committed + pushed evidence (client-portal `origin/main` contains both):
- `f337c6f7` "chore(gateway): retire nine ops timers onto candybar (wave 7.13)" — `install-systemd.sh` `RETIRED_TIMERS` covers all nine timers plus `newapi-oauth-recovery.timer`; retired timers are skipped and stale links removed only when not operator-enabled; dangling links for decommissioned `newapi-claude-token.service`/`newapi-oauth-recovery.service` removed.
- `0f79ec1d` "chore(gateway): remove the retired newapi-vm-health.timer".
- `gateway/ops/README.md` (~L552-579) and `gateway/ops/OPENROUTER-PASSTHROUGH.md` (~L195-201): token-watch and host-automation sections now state the `.timer` is retired, schedule owned by candybar, never re-enable.

**Isolated installer execution (never live):** ran `install-systemd.sh` with a
fake `systemctl` on PATH and `XDG_CONFIG_HOME` redirected to scratch
(`$TMPDIR/cand45-installer-test`), with planted stale links. Result: zero
`.timer` links in the target after install; stale `newapi-db-pull.timer` and
`newapi-oauth-recovery.timer` links removed; dangling `newapi-claude-token.service`
link removed; 12 `.service` links created; the only systemctl calls were
`is-enabled --quiet` probes and one `daemon-reload`. No `enable --now` of any
retired timer is possible: the link loop `continue`s on retired names.

**Allowances ownership:** client-portal `.candybars/newapi-allowances.candybar.toml`
defines the same registration (name/schedule/tz/runner identical; same candybar
id in API). No duplicate registration exists — `candybar show newapi-allowances`
returns exactly one job carrying the `project:client-portal` tag.

## AC5 — Service definitions preserved; exit-1-as-success regression

`systemctl --user show` (selected properties only, no Environment values):
- vm-health: `SuccessExitStatus=1`, `TimeoutStartUSec=3min` (unit `TimeoutStartSec=180`) — matches repo unit; ntfy route in `newapi-vm-health.service` unchanged (ntfy-alert wrapper; no test alert sent).
- oauth-connections: `SuccessExitStatus=3 75`, `TimeoutStartUSec=10min` — matches.
- db-pull 15min, staff-sso `infinity` (.env.op wrapper), openrouter-sync 5min, token-watch 5min, aai-free-scout 4h — all match committed units.
- All eight carry the candybar executor's transient `EnvironmentFiles=/run/user/1000/candybar/inv/<unit>.env (ignore_errors=yes)`; units' own hardening/env config unchanged (units ship no Protect*/NoNewPrivileges directives — preserved as-is, not weakened by the migration).
- Regression: `tests/test_systemd_runner.py::test_success_exit_status_maps_exit1_to_success` — passes (1 passed). Live corroboration: vm-health 9700/9700 recorded success while the unit exits 1 on ntfy-push runs via `SuccessExitStatus=1`; a genuine failed `Result` still records failure (see claude-token `Result=exit-code` failures recorded as `fail`).

## AC6 — User-manager environment reaches jobs

- `OP_SERVICE_ACCOUNT_TOKEN`: proven by newapi-oauth-connections scheduled runs succeeding (its `op` vault renew/sync operations require the token) — 5786 successes, recent runs green 2026-11-29. Unit comments document the op/ntfy PATH dependency; no secrets printed (property names only).
- free-scout: `aai-free-scout.service` header documents `OP_SERVICE_ACCOUNT_TOKEN`, `DISPLAY`, `WAYLAND_DISPLAY` come from the user manager; its last scheduled run (2026-11-12) succeeded with a 600MB browser workload, consistent with display env being present. Historical failures (exit 1 after 13m browser runtime) match the recorded native failure mode, not missing environment.
- Allowances' current failures (1196/2016 in the 7d window, though the latest runs are green) are a payload/provider-side condition recorded since the native era (`native_failing: true`), not missing environment. Owner: client-portal; out of scope here.

## AC7 — First-fire joins + current outcomes and intended effects

| Job | First scheduled invocation (ledger verify join) | Current scheduled outcome / intended effect |
|---|---|---|
| allowances | 5489318d 2026-10-26 success; re-cutover 22497904 2026-11-12 fail exit 1 = recorded native parity | Scheduled every 5 min; latest runs success (allowances collected) |
| vm-health | 705d1f8f 2026-10-26 17:25 success | 9700/9700 success; VM health checked, ntfy on problems |
| db-pull | 64760ca4 2026-10-27 12:05 success (34.5s) | Daily 08:05 ET success; DB pulled + restore-tested (1m22s Sat) |
| claude-token | 85a791f2 2026-10-26 17:30 fail exit 1 = 219/219 native parity | Archived; 823/823 parity; retirement preserved |
| oauth-connections | 0bb303bf 2026-10-26 17:25 success | Scheduled every 5 min, recent success; OAuth grants renewed |
| openrouter-sync | 67bcc953 2026-10-27 07:47 success | Daily 03:47 ET success; catalog/pricing synced |
| staff-sso | e7826c7b 2026-10-26 18:07 success | Hourly :07 success; staff provisioning runs |
| token-watch | 94713e7f 2026-10-27 12:30 success | Daily 08:30 ET success; tokens renewed/alerted |
| aai-free-scout | 40d2fe7f 2026-10-27 09:21 fail exit 1 = recorded native parity (13m browser runtime) | Later scheduled successes (11-09, 11-10, 11-12); currently paused (D1) |

Parity claims match actual recorded native failures (exit 1 with the same
recorded failure mode), not merely `native_failing=true`. No external-side-effect
job was manually triggered; all proof is from scheduled fires.

## AC8 — Checks run

- `uv run pytest tests/test_systemd_runner.py tests/test_migrate_ops.py tests/test_migrate_ledger_native.py -q` — **124 passed, 7 skipped** (worktree, main@7f618e8 + this doc).
- `uv run pytest tests/test_systemd_runner.py::test_success_exit_status_maps_exit1_to_success -q` — 1 passed.
- `uv run ruff check tests/` — clean (scoped to changed paths; `ruff check .` on untouched main shows 102 pre-existing findings, all under `agents/hermes/pm/.scripts/` — not this ticket's paths, not weakened).
- `uv run candybar doctor --repo . --live --json` (base checkout) — **exit 2, status unknown**: repo check `pass` (AD-22 watchdog exception approved); machine check `unknown` with findings `systemd-user: unavailable inventory`, `systemd-system: unavailable inventory`, `hermes:earshot-pm:b0a35860840f: external execution has no enabled Candybar owner` (earshot owner: another wave). Findings kept visible; no policy weakened, no unfamiliar clock touched. The unavailable systemd-user inventory is compensated for the nine wave-7 jobs by the direct `systemctl --user` reads in AC3/AC5.
- Not run (out of authority): any `candybar run`, register/resume, migrate mutation, live install, daemon/gateway restart, full test suite beyond the scoped files.

## Outstanding discrepancies

- **D1**: aai-free-scout paused without a recorded owner/reason (left paused; parent PM to confirm with owner whether to record or resume).
- Doctor machine audit incomplete (inventory unavailable) — visible, not a pass.
