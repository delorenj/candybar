# CAND-51 independent quality review

## Verdict: BLOCK_SOURCE_QUALITY

Candidate **`4e7046fac944de51a23542a48e9281ca59dc0d5e`**, branch `cand-51-finite-delete`, integrated main **`cc950a8785cdcfe311716fc8a1df847a0f302af0`**. One independently reproduced blocking defect violates the explicit finite no-late-execution requirement. Do not approve or land this candidate; return the finding to the existing worker for repair and independent recheck. This does not retract the preceding spec review's actual evidence, which did not exercise this boundary.

## Blocking finding: claimed-but-not-started finite command runs after its minute

**Trigger:** a finite scheduled command is durably claimed during its scheduled minute, but publication of its `invoked` fact fails before spawn (or the executor otherwise stops before the spawn fence). The pending claim is redelivered after the fire minute.

**Observed consequence:** the production `Executor.handle_message` follows the existing-claim recovery path and starts the subprocess two simulated minutes after the scheduled minute. The private subprocess writes its effect and the registry records `success`. This is a new finite-scheduling safety failure, distinct from CAND-64's held cross-executor ownership, systemd association, and hook failures.

**Source:** `src/candybar/executor/worker.py:381-404` routes an existing nonterminal claim to `_handle_lost_run`; lines 408-423 republish `invoked` and call `_execute(..., claimed=True)`; lines 481-498 bypass enabled and backlog checks for claimed work; lines 618-637 fence and spawn without rechecking finite fire time. The normal claim check in `src/candybar/registry/finite.py:109-120` only checks the minute at claim time. The production role wires `fence_invocation_spawn` (`executor/role.py:147-157,211-226`), whose CAS in `registry/store.py:791-803` checks only pending state, not finite provenance or deadline. Even without redelivery, an asynchronous delay between claim and fence can cross the boundary. Recorded provenance survives in the reservation but is not consulted at spawn.

**Reproduction:** `$TMPDIR/cand51_quality_claim_late.py`, run from the candidate worktree against a reviewer-created `postgres:17-alpine` loopback container, database `candybar_test`:

```sh
CAND51_DISPOSABLE_PG=1 DATABASE_URL=postgresql://postgres@127.0.0.1:33731/candybar_test \
  uv run pytest -q "$TMPDIR/cand51_quality_claim_late.py" --tb=short \
  -p no:cacheprovider --basetemp="$TMPDIR/cand51-quality-late-tmp"
```

Exit 0, **1 passed**, is a *defect observation*, not acceptance: the test intentionally asserts the wrong late effect. It uses real migrated disposable PostgreSQL, real reservation/claim/fence/terminal functions and the actual executor and subprocess; injected publisher fails `invoked` once. The executor clock and registry clock are advanced from the scheduled minute to two minutes later; no wall-clock wait or live JetStream is claimed. First delivery NAKs with a `pending` invocation and no effect; retry ACKs, writes `late`, and records `started`/`success`. The private container was stopped afterward. A preceding mock-runner probe also reached runner admission; the final run proved the real private process effect.

**Narrow repair direction:** apply the finite provenance and current-minute guard at the durable pre-spawn fence on both fresh and resumed claims, with transactional synchronization against spawn ownership and a durable non-running terminal/settlement path for an expired pending claim. Do not infer that a `started` or uncertain invocation never ran, and preserve cron/manual semantics and CAND-64's separate hold. Add real-boundary regressions for failure before invoked PubAck, interrupted pending claim, crossing the minute during the initial attempt, finite-to-cron edits, and on-time finite plus cron/manual controls; assert no late subprocess effect, exactly-once settlement and eventual eligible deletion, including retry/rollback races.

## Nonblocking quality finding: opt-in integration suite not selected in CI

`tests/test_finite_integration.py:48-51` requires `CAND51_DISPOSABLE_PG=1`. `.github/workflows/ci.yml:150-151,182-201,218-234` does not set this variable or explicitly select the finite suite in an opted-in PG/NATS job. The default suite therefore skips the finite lifecycle integration tests, including the durable publication/deletion/recovery controls. The preceding spec review ran the gated suite explicitly and reported 42 passes; CI alone does not reproduce that coverage. Recommend wiring the opted-in suite to a disposable PG/NATS CI job without weakening its destructive database guard. This is retained separately from the blocking runtime finding.

## Independent checks on exact source

All test commands ran from `/home/delorenj/code/33GOD/candybar/.worktrees/cand-51-finite-delete`, scratch pytest basetemps where specified; disposable PG on loopback only. No board query was performed because the request prohibited board operations.

- Local HEAD, cached remote branch, read-only `git ls-remote` branch: candidate SHA above. Cached and remote main: base SHA above; base is an ancestor. Worktree clean; `git diff --check base...HEAD` exit 0. The remote refs were rechecked after tests and remained unchanged.
- `uv run pytest -q tests/test_finite_schedules.py tests/test_finite_schemas.py --tb=short -p no:cacheprovider`: **24 passed**, exit 0.
- Disposable PG: `CAND51_DISPOSABLE_PG=1 DATABASE_URL=postgresql://postgres@127.0.0.1:33731/candybar_test uv run pytest -q tests/test_finite_integration.py::test_simulated_finite_ticks_execute_real_effect_once_then_delete tests/test_finite_integration.py::test_terminal_fact_redelivery_survives_delete_and_publication_failure tests/test_finite_integration.py::test_cron_snapshot_backlog_survives_variant_edit --tb=short -p no:cacheprovider --basetemp="$TMPDIR/cand51-quality-controls"`: **5 passed**, exit 0. These are positive controls with injected adapters; they do not exercise the failed pre-spawn boundary. Five Alembic deprecation warnings.
- Defect observation command above: **1 passed**, exit 0; one Alembic deprecation warning. The first exploratory run used a mock runner; the final reproduction uses the real private subprocess.
- No full-suite rerun or additional NATS suite: preceding independent spec review on the exact SHA recorded 3145 passed/148 skipped, separately opted-in PG/NATS 42 passed, legacy 25 passed/1 skipped, and ruff pass. Those are its results, not this reviewer's executions.

## Scope and remaining obligations

Read spec recheck and CAND-51 handback; inspected schedule strategy, durable identity/occurrence and reservation transactions, pre-spawn and terminal recovery paths, migration and role wiring, and CI selection. This is bounded review, not a proof of all interleavings or deployed behavior. Legacy cron reservations with unavailable provenance after variant switching remain fail-closed for repair as noted by the spec reviewer.

AC-07 remains pending: authorized deployment, live one-/three-date scheduled effects and readback/history, governed manual-delete fact, and complete live doctor. Parent-reported doctor was exit 2 (machine audit unknown), with two update-notifier timer violations and missing enabled owners `arnold-communications:62f830c78699` and `earshot-pm:b0a35860840f`; not independently rerun or green. AC-08 Gruvato retirement remains pending and was not attempted. CAND-64's separately held outcome/ownership, systemd association, and hook defects remain unresolved and are not waived. No repository files, board, live registry/database, services, clocks, deployments, commits, pushes, or merges were changed. Only scratch files and an isolated disposable PostgreSQL container were used.
