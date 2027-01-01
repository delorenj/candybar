# CAND-51 spec delta review — BLOCKED

Candidate `da095f9a1525ad89994aced42fd86cde7b2c2b08`; delta from `4e7046fac944de51a23542a48e9281ca59dc0d5e`. Remote branch and clean local HEAD match candidate. Remote main is now `9a2beaf2178ac14829ecccf416d42dd88e2dda67`; this candidate has not integrated it. Release worker must inspect and integrate the new main delta and obtain review of the exact resulting candidate. This is a bounded source review, not AC-07/08 live acceptance.

## Blocking finding: a finite spawn can still occur after its minute if execution stalls after the new fence

**Contract:** `_bmad-output/specs/spec-cron-framework/finite-schedules-contract.md:10,14` and AC-02/03 require finite missed fires never run late; claim/publication alone is not terminal.

**Location:** `src/candybar/registry/store.py:801-829` checks current minute and persists `launch_state="started"` before returning. `src/candybar/executor/worker.py:626-643` awaits the committed fence and then starts the actual runner without another deadline check or a fence linked to the physical start. A scheduling pause, DB commit/response delay, or resumed process between the successful on-time fence and `_run` can cross the minute boundary. The persisted `started` state no longer distinguishes an actually started child from the not-yet-spawned work. The resumed executor runs the finite job late and records success, not a missed disposition. The handback explicitly acknowledges that the fence does not guarantee a later OS spawn stays within the minute; the approved contract does not exempt that interval.

**Executed defect observation:** `$TMPDIR/cand51_delta_postfence_probe.py`, based on the preceding quality probe, drives the real executor, real reservation/claim/fence and a private subprocess with migrated disposable PostgreSQL. The injected fence adapter first awaits and commits the unmodified real fence while the clock is in the scheduled minute, then advances the simulated clock by two minutes before returning the successful decision to the executor. The private child writes `late`, its row is `started`/`success`, and the message ACKs. Command:

```
CAND51_DISPOSABLE_PG=1 DATABASE_URL=postgresql://postgres@127.0.0.1:33732/candybar_test \
  uv run pytest -q "$TMPDIR/cand51_delta_postfence_probe.py" --tb=short \
  -p no:cacheprovider --basetemp="$TMPDIR/cand51-delta-postfence"
```

**Exit 0, 1 passed** intentionally asserts the wrong outcome; this is a defect observation, not a positive regression. The clock is simulated, the process and PG are real and private, and the pause occurs at the actual fence/runner boundary; no real two-minute wall-clock delay or live daemon restart is claimed. A correction must address the deadline at the actual start boundary while preserving durable ownership and not reclassifying an uncertain or already-started execution; include a positive real-boundary regression that blocks at this exact seam, plus on-time, manual, cron, rollback and recovery controls. Do not claim a simple post-fence read proves an atomic physical-spawn guarantee without addressing the remaining pause window.

## What was repaired and checked

- The earlier **pending** claim after invoked-publication failure is handled when the delay occurs before the new fence. The original quality defect-observation probe now exits 1 at its intentionally wrong assertion because the late-effect file does not exist. That observation does not alone establish a correct terminal state; the committed positive tests cover missed settlement, terminal failure, rollback, same-key race, finite-to-cron, on-time finite, cron/manual recovery and deletion.
- Exact candidate focused command with disposable loopback PG/NATS:
  `CAND51_DISPOSABLE_PG=1 CANDYBAR_TEST_NATS=1 CANDYBAR_TEST_PG=1 DATABASE_URL=postgresql://postgres@127.0.0.1:33732/candybar_test NATS_URL=nats://127.0.0.1:33733 uv run pytest -q tests/test_finite_integration.py tests/test_finite_schemas.py tests/test_finite_schedules.py tests/test_executor_claim_integration.py --tb=short -p no:cacheprovider --basetemp="$TMPDIR/cand51-delta-pytest"`: **exit 0, 55 passed**. These do not hold execution after the successful fence.
- Earlier spec reviewer probes `$TMPDIR/cand51_recheck_terminal_fact.py` and `cand51_recheck_cron_switch.py` on same disposable PG: **exit 0, 2 passed**. They do not prove all restart/delivery interleavings.
- Changed Python paths `uv run ruff check src/candybar/executor/role.py src/candybar/executor/worker.py src/candybar/registry/store.py tests/test_finite_integration.py`: **exit 0**. `git diff --check 4e7046f da095f9`: **exit 0**. No full-suite rerun requested; worker's 3145 passed/155 skipped is their report, not this reviewer's execution.
- `.github/workflows/ci.yml:177-189` adds the finite opt-in suite with a separate JetStream and the CI Postgres service. Fixture guard requires loopback and `candybar_test`; service credentials matched in a local structural check. Actual GitHub-hosted workflow has not run; local disposable tests do not prove CI execution.

AC-07 live release proof and AC-08 Gruvato retirement remain pending, but are not the reason for this source block. Existing CAND-64 cross-executor and systemd/hook issues remain separately held; this post-fence late start is a specific finite no-late violation, not a claim that the broader CAND-64 work is complete. No source, board, live registry/database, service, commit, push or deployment was changed. Reviewer-created loopback containers were stopped; probes/report remain in scratch.
