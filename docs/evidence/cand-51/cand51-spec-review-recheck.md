# CAND-51 independent spec recheck

## Verdict

**PASS for the independently reviewed source candidate, with no confirmed blocking source defects remaining in this recheck.** This is not final release acceptance: AC-07 live proof, independent quality review and release, and AC-08 Gruvato retirement remain pending. It is not permission to deploy or operate the live registry.

- Exact candidate: `4e7046fac944de51a23542a48e9281ca59dc0d5e`.
- Integrated current remote main: `cc950a8785cdcfe311716fc8a1df847a0f302af0`, confirmed an ancestor of candidate. Remote branch and local HEAD both matched candidate; worktree clean at final check. Remote main still matched at final check.
- Reviewed prior candidate `f7a93e4cf60f0fc3c01df9347538fedf758e177e` through the merge of main `dd705ba` and fix `4e7046f`. Intervening main includes CAND-55 ledger/exception removal, executor backlog clock injection, CI integration fixture fixes, and next-route latency test budget. Main was already integrated; no merge/fetch or source edits were performed.
- Prior full review and criterion evidence: `$TMPDIR/cand51-spec-review-final.md`. This recheck is bounded to those findings, repaired surfaces, intervening main and selected integration evidence, not a claim to have independently proved every interleaving or live effect.

## Prior blocking findings rechecked

1. **Terminal fact after deletion — resolved in tested boundary.** `src/candybar/executor/worker.py:372-393` now reads the dedupe record first and republishes a terminal record before applying deleted-UUID suppression. A fresh stale command remains suppressed, and failed republish NAKs. Committed `test_terminal_fact_redelivery_survives_delete_and_publication_failure` exercises both exhaustion and manual deletion, rollback control, repeated publish failure, stable event identity and stale command suppression. Original reviewer scratch probe reran and passed after making its injected transport fail once instead of permanently (necessary for the repaired path to demonstrate successful retry). Real executor and migrated disposable PostgreSQL; simulated timing and injected transport, not live JetStream delivery.
2. **Cron-to-finite queued fire — resolved in tested boundary.** Dispatcher now stores the dispatch snapshot with `finite`, cron expression and zone; executor role wires `pending_context` into backlog judgment (`executor/worker.py:858-878`). Committed `test_cron_snapshot_backlog_survives_variant_edit` exercises actual dispatcher and executor with PG, a valid cron survivor and an independently coalesced minutely control after both switch to finite. The reviewer’s old scratch probe reran with the added `reserved_context` callback and now-injection and passed along with its unchanged-cron control. The earlier finite-to-cron late refusal and lost-PubAck tests ran in the 42-test suite.

## Actual tests, exact candidate

All commands ran in `/home/delorenj/code/33GOD/candybar/.worktrees/cand-51-finite-delete`. PG/NATS integration used reviewer-created disposable loopback containers only, ports 33729/33730, then stopped them. No live DSNs were used.

- `uv run pytest -q --tb=short`: **exit 0, 3145 passed, 148 skipped** in 196.39s. Three newly added PG cases are part of the skipped gated tests in this default run; not misrepresented as executed there.
- `CAND51_DISPOSABLE_PG=1 CANDYBAR_TEST_NATS=1 DATABASE_URL=postgresql://postgres@127.0.0.1:33729/candybar_test NATS_URL=nats://127.0.0.1:33730 uv run pytest -q tests/test_finite_integration.py tests/test_finite_schemas.py tests/test_finite_schedules.py --tb=short`: **exit 0, 42 passed**. Includes all three added parametrized regression cases.
- Fresh disposable database `cand51_legacy_test`, `CANDYBAR_TEST_PG=1 CANDYBAR_TEST_NATS=1`, same loopback services, `uv run pytest -q tests/test_registry_integration.py tests/test_heartbeat_integration.py tests/test_schedule_stream_integration.py tests/test_manual_invoke_integration.py tests/test_executor_claim_integration.py --tb=short`: **exit 0, 25 passed, 1 skipped**.
- `CAND51_DISPOSABLE_PG=1 DATABASE_URL=postgresql://postgres@127.0.0.1:33729/candybar_test uv run pytest -q "$TMPDIR/cand51_recheck_terminal_fact.py" "$TMPDIR/cand51_recheck_cron_switch.py" --tb=short`: **exit 0, 2 passed**. These are scratch copies of the prior reviewer probes; terminal adapter now recovers after one injected failure, and cron probe wires the new optional provenance callback and supported clock injection. Both use injected sinks, not an end-to-end NATS executor daemon.
- `uv run ruff check .`: **exit 0**. `git diff --check cc950a8785cdcfe311716fc8a1df847a0f302af0 HEAD`: **exit 0**.

## Criterion status and remaining obligations

| AC | Source review status | Limits |
|---|---|---|
| 01 | No blocking defect found | Union/date validation and patch checks from original review and current focused suite; not every race independently re-probed. |
| 02 | No blocking defect found | Cron provenance regression and finite controls passed; actual installed scheduler not exercised. |
| 03 | No blocking defect found | Original defects repaired in bounded PG executor tests; inherited CAND-64 cross-executor outcomes, systemd association and hooks remain a separate held risk, not represented as fixed. |
| 04 | No blocking defect found | API/registry delete and history controls exercised on disposable PG; live API/CLI proof remains pending. |
| 05 | No blocking defect found | Terminal retry, deletion outbox and stale suppression tested; Bloodbank canonical-byte comparison remains the prior worker's read-only evidence, not independently repeated here. |
| 06 | No blocking defect found | Paused recovery and settlement are exercised in disposable fixtures; no installed-daemon restart proof. |
| 07 | **Pending release acceptance** | Fresh independent quality review follows source review; deployment, live one-/three-date scheduled runs and intended effects, readback/history, and complete live doctor are not done. Parent-reported doctor exit 2 and its timer/owner findings remain visible, not green. |
| 08 | **Pending** | Gruvato retirement explicitly not performed; gated on checks and live feature proof. |

Nonblocking evidence limit: `executor/worker.py:868-872` deliberately retries a legacy cron reservation whose original schedule is unavailable after a variant switch, rather than guessing. This protects against an incorrect late run/skip, but recovery of such unknown-provenance reservations requires operator/implementation repair; the recheck did not establish that a legacy reservation of this form exists in the target deployment. No claim of blanket recovery or deployment readiness follows. Parent says the unsafe admission lock was already removed live by CAND-65; that does not confer deployment authorization or resolve CAND-64.

No source files, board, live database, or deployment were modified; only scratch probe copies/report and disposable loopback resources were used.
