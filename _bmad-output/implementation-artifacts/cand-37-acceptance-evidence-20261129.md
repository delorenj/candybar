# CAND-37 candidate evidence

Candidate owns only these changed paths:

- `src/candybar/migration/ledger.py`
- `src/candybar/migration/ops.py`
- `tests/test_migrate_ops.py`
- `tests/test_cand37_acceptance.py`

No ledger history, live registration, service, permission, deployment, or native clock was changed.

## AC map

1. **Inventory/reconciliation**: Existing delivery mapped to `migration/{ledger,native,client,ops}.py`, `cli/migrate.py`, `deploy/migration/README.md`, committed `deploy/migration/ledger.yaml`, `api/...`, `registry/...`, `executor/...`, and focused/full test suites. Gaps were not assumed from age: each fix has a failing regression before the fix in `cand37-red.log` / `cand37-full-baseline.log`.
2. **Atomic durable ledger**: Existing atomic temp-file/replace and flock were preserved; candidate adds directory fsync after replace. New tests prove file/directory fsync order, interrupted rename preserves old-or-new ledger and removes temp residue, and contending cross-process writers preserve all history without torn YAML.
3. **Disabled semantics**: Live schema/API and integration tests confirm `enabled boolean NOT NULL DEFAULT true`; API enabled endpoint idempotency and stale-if-match semantics; dispatcher/schedule current/upcoming exclusion while retaining past/recorded rows; executor skip of queued scheduled/misfire fires with `reason=disabled`; manual runs still execute. Evidence: `test_api_enabled.py`, `test_enabled_integration.py`, `test_schedule_window_integration.py`, `test_schedule_stream.py`, `test_executor_disabled.py`, `test_executor_role.py`, `cand37-runtime.json`, `cand37-schema.json`, `cand37-pg.log`.
4. **CLI ledger/reporting**: Existing `plan`, `cutover`, `verify`, `rollback`, `decommission`, and `status` remain; candidate repairs failure recovery in `cutover/rollback` and re-verification safety. Focused CLI/ops suites pass.
5. **Guard refusal**: Existing guard refuses live imminent native fire and `status --probe` waits for a terminal clock instead of accepting unknown as active. Existing focused tests pass.
6. **Cutover ordering / native retirement**: Candidate preserves order and strengthens verify: unknown native state is rejected; verified entries still recheck the native state before returning already-verified; running rows never satisfy retirement.
7. **Offline/failure rollback**: Candidate records rollback command exceptions, restores native before disable on offline rollback, and treats a lost enable response as potentially committed. After native restore it attempts disable convergence and records `disable_pending` instead of leaving both clocks live.
8. **Failed/dropped verification**: Candidate requires finishedAt, terminal result (`success`/`fail`), and finished >= started; dispatched rows cannot count. Prior verification no longer skips native recheck. Historical native-failing parity requires actual success/fail on both sides; unknown is never parity.

## Checks

- Baseline focused (pre-fix): `136 passed, 3 skipped` (`cand37-baseline-focused.log`).
- Red evidence (pre-fix): 10 CAND-37 acceptance failures, full baseline `17 failed, 2203 passed, 81 skipped` including six unrelated CAND-50/policy failures (`cand37-red.log`, `cand37-full-baseline.log`).
- Candidate focused: `163 passed, 1 skipped` (`cand37-focused.log`).
- Throwaway Postgres integration: `16 passed` for registry + schedule-window + enabled integration (`cand37-pg.log`).
- Targeted ruff: clean after fixes (`src/candybar/migration/ledger.py`, `src/candybar/migration/ops.py`, `tests/test_cand37_acceptance.py`, `tests/test_migrate_ops.py`).
- Candidate full suite: `2210 passed, 81 skipped, 6 failed` (`cand37-full.log`, `cand37-full.exit` exit 1). The six remaining failures are exactly the unrelated CAND-50 scheduling-policy/doctor baseline failures already present before this candidate; every CAND-37 failure is fixed.
- Doctor from main: exit 2, status unknown; findings intentionally unchanged (`cand37-doctor.json`): update-notifier timers and unowned `hermes:earshot-pm:b0a35860840f`.
