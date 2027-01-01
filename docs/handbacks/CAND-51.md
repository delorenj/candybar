# CAND-51 implementation checkpoint — explicitly unfinished acceptance

Date: 2027-01-01. Branch: `cand-51-finite-delete`.
Base: `14fe06ff85c6a83d5c2339fdb5c07bf0c327da18`.

**Status: UNFINISHED / NOT ACCEPTED / NOT DEPLOYED.** This is a scoped source
candidate for the parent's independent spec review, then independent quality
review. The implementation worker performed tests, not independent review.
No board writes, main merge, deployment/restart, live registration or live DB
mutation was performed. All PG/NATS writes were to explicitly created,
disposable loopback containers/databases.

## Delivered source

- A clock-free shared cron/dates strategy, strict local-minute/DST/duplicate/
  past validation, and the schedule union across API, manifests, reconciliation,
  CLI create/edit/display, schedule window/next and SSE.
- Durable retained identity, occurrence membership/claim/settlement and accepted
  invocation reservations in migration `0012`. Claim-before-spawn and the
  existing execution result machinery remain in place. Manual execution does
  not consume a finite date. Claimed/settled evidence survives edits and variant
  switches; timezone changes after a claim are rejected.
- Identity-row locks serialize claims, edits, skips, settlement and deletion.
  Missed dates never use cron's coalescing-to-latest execution fallback.
  Pause holds definitions across recovery; resume settles elapsed dates, and
  ordinary tick recovery re-evaluates exhaustion. Operator skips settle
  unclaimed occurrences durably; an executor's expired queued command does
  not consume a date while the definition is paused.
- One physical deletion operation for manual and exhausted schedules. Active/
  queued work blocks removal. History-bearing FKs target retained records,
  not cascading active definitions. UUID history, invocation lookup and dedupe
  evidence survive; reused names get new UUIDs. Downgrade refuses historical
  loss instead of dropping retained data.
- Active removal, tombstone and stable-envelope-ID deletion outbox commit
  together. Publishing happens after commit, with bounded retry on existing
  API/tick paths. PubAck followed by failed local marking can duplicate the
  exact envelope: this is at least once.
- Known-deleted invoke/steward commands are suppressed. SSE emits
  `definition.deleted` with `definition: null` and `rows: []` and fences stale
  created/updated overlays. Archive remains separate and reversible.
- SDK audit: Python, Node and Rust packages implement invocation/result
  protocols, not registration/event parsers. No required cron field exists
  there to remove; all three registration docs now describe the dates union.
- Two disabled, harmless source canaries under `deploy/smoke/finite-one/` and
  `finite-three/`. Their year-2099 dates are fixtures, not release-time dates or
  proof that anything is installed.

Decision: generalize at the level of **every Candybar definition**, rather
than implementing a one-off date runner or another clock. Basis:
`belsky-doctrine`, `reversible-beats-cautious`. The deletion outbox is bounded
to deletion facts; existing unrelated API writes were not converted to a new
outbox platform. No scheduling policy/exemption was weakened.

## Canonical Bloodbank governance

Read-only source was landed Bloodbank
`e03ab5c95b6ffe6c9b4f588c608a627d4ceeee4d`, including the consumer handoff,
event-naming section 13.1, canonical schemas and semantic validator.
Bloodbank itself was not changed.

The mirror root is `schemas/`, preserving exact paths and shared refs:

| Path below mirror root | SHA256 |
| --- | --- |
| `bloodbank/cron/candybar.created.json` | `11fbec4c5a62905b7cc563705f63ee9d040f8aef2dcf58ca743feb6b1033df8a` |
| `bloodbank/cron/candybar.deleted.json` | `e3880adae76d36aa3dc21ec676b716d83a19633d77788c174aeb51c6a01bf8bc` |
| `_common/cloudevent_base.v1.json` | `11c79c39b1c9981c48a05affd4723f120b268e55d2d2a38ce9356a0d32c2fd54` |
| `_common/types.v1.json` | `b189bace8456645becaf9e137bc4df69c63f7d214ecb26001b8b8d495aa35216` |

Each file was compared byte-for-byte against `git show` of that commit.
`assert_cron_invariants` was also compared against its canonical function
body and matched exactly. It is enforced on parsing and before NATS
transport. Offline JSON Schema tests resolve the shared refs locally and
exercise revision coupling. The legacy flat created v1 and updated v1 files
were not changed; the v1 payload schema comparison passes.

## Exact verification

Use **only a disposable** Postgres listening on loopback, with database
`candybar_test`, and disposable NATS. Never substitute the live DSNs.
`PGPORT`/`NATSPORT` below mean ports returned by `docker port` for those
disposable containers, not host service defaults.

```sh
CAND51_DISPOSABLE_PG=1 CANDYBAR_TEST_NATS=1 \
DATABASE_URL="postgresql://postgres@127.0.0.1:${PGPORT}/candybar_test" \
NATS_URL="nats://127.0.0.1:${NATSPORT}" \
uv run pytest -q tests/test_finite_integration.py \
  tests/test_finite_schemas.py tests/test_finite_schedules.py --tb=short
```

Result: **36 passed**. This includes real PostgreSQL migrations/transactions,
concurrent repeated deletion, active/queued work guards, rollback/no false
fact, recoverable stable-ID publication to real JetStream, pause/restart,
claimed-date editing/variant evidence, UUID API history, SSE anti-resurrection,
resume/skip settlement, and one-/three-date simulated ticks executing real
subprocess effects once each despite command redelivery.

```sh
CANDYBAR_TEST_PG=1 CANDYBAR_TEST_NATS=1 \
DATABASE_URL="postgresql://postgres@127.0.0.1:${PGPORT}/candybar_test" \
NATS_URL="nats://127.0.0.1:${NATSPORT}" \
uv run pytest -q tests/test_registry_integration.py \
  tests/test_heartbeat_integration.py tests/test_schedule_stream_integration.py \
  tests/test_manual_invoke_integration.py tests/test_executor_claim_integration.py --tb=short
```

Result on a **fresh** disposable database: **24 passed, 1 skipped**. The skip
is the separately gated literal heartbeat wall-time proof. A repeated run
against the already-used disposable database correctly hit the downgrade
guard because earlier tests had retained history. Reset only the disposable
database before running this legacy migration suite; do not weaken the guard.

Additional focused regression checks:

- `uv run pytest -q tests/test_api_enabled.py   tests/test_executor_disabled.py tests/test_skips.py
  tests/test_skip_rest_of_day.py tests/test_cli_control.py
  tests/test_finite_schedules.py --tb=short`: **285 passed**.
- Steward/registry focused checks: **148 passed** for
  `tests/test_steward.py`, `test_steward_hardening.py`, `test_steward_round2.py`.
- Canonical function/file comparisons and both disabled manifest loads passed.
- `uv run candybar doctor --repo . --json`: **exit 0, repo policy pass**.
  No `--live` audit was attempted.
- Owned Python paths: `uv run ruff check $(git diff --name-only
  14fe06ff85c6a83d5c2339fdb5c07bf0c327da18 HEAD -- '*.py')` passes.
  `git diff --check` passes.
- Repo-wide `uv run ruff check .` is **not green**: **169 existing findings**.
  A clean archive of the requested base also has 169. Comparing normalized
  `(path, rule, message)` identities found **zero new findings**. Unrelated
  lint/policy sources were left untouched.
- `heavy uv run pytest -q --tb=short`: **3,126 passed, 141 skipped,
  1 failed** in 212.57s. The sole failure is the independently reproduced
  base Wave 11 mismatch described below. No test was weakened or excluded
  to turn that result green.
- After the small final UUID steward-history read change,
  `uv run pytest -q tests/test_api_steward.py tests/test_finite_schedules.py
  tests/test_finite_schemas.py --tb=short`: **75 passed**; the corresponding
  real-PG API delete/history test also passed.
- The literal heartbeat wall-time proof, other gated GPU/cgroup/SDK matrix
  tests and live release checks were not silently treated as executed.

## Remaining blockers and next step

1. **Parent-owned independent spec review, then independent quality review
   have not happened.** `/advisor` is unavailable here and is not represented
   as completed review. Review especially the new reservation/identity lock
   ordering, historical variant edits and recovery boundaries.
2. The branch inherits the base's explicitly documented incomplete CAND-64/
   CAND-65 invocation-admission ownership-loss path. This worker did not
   replace it or lift its existing hold. Do not treat CAND-51 tests as proof
   that unrelated replay/ownership defects are fixed.
3. The Wave 11 reconciliation test fails because a committed manifest says
   `53 5 * * 1` while its ledger says `53 5 * * *`. The identical failure
   was reproduced from a clean archive of the exact requested base. This
   worker did not edit the ledger, manifest or scheduling policy to hide it.
4. Actual installed daemon crash/restart, three real wall-clock scheduled
   effects, live history/readback, Holocene consumer adoption of
   `definition.deleted`, live doctor and Gruvato retirement remain unproven.
   Those are release/acceptance work, explicitly outside this worker's
   authority. Failure injection in disposable tests is not that live proof.
5. The machine-wide `git unpushed` sweep is not clean because of unrelated
   repositories/worktrees. They were not staged, changed or landed; only
   this branch's explicitly owned paths are checkpointed.

**Next:** parent assigns a fresh spec reviewer to this checkpoint, then a fresh
quality reviewer, and returns actionable findings to this same implementation
lane. No main landing or deployment is authorized by this handback.

## Explicit owned paths

```text
README.md
pyproject.toml
uv.lock
schemas/README.md
schemas/_common/cloudevent_base.v1.json
schemas/_common/types.v1.json
schemas/bloodbank/cron/candybar.created.json
schemas/bloodbank/cron/candybar.deleted.json
sdks/node/README.md
sdks/python/README.md
sdks/rust/README.md
deploy/alembic/versions/0012_finite_schedules.py
deploy/smoke/finite-one/candybar.toml
deploy/smoke/finite-three/candybar.toml
src/candybar/schedules.py
src/candybar/api/app.py
src/candybar/api/schedule.py
src/candybar/api/shapes.py
src/candybar/api/stream.py
src/candybar/autosync.py
src/candybar/bus.py
src/candybar/cli/candybar.usage.kdl
src/candybar/cli/control.py
src/candybar/cli/create.py
src/candybar/dispatcher/role.py
src/candybar/dispatcher/schedule.py
src/candybar/dispatcher/worker.py
src/candybar/events/__init__.py
src/candybar/events/builders.py
src/candybar/events/envelope.py
src/candybar/events/finite_contract.py
src/candybar/events/parse.py
src/candybar/events/vocabulary.py
src/candybar/executor/role.py
src/candybar/executor/worker.py
src/candybar/migration/client.py
src/candybar/project.py
src/candybar/registry/finite.py
src/candybar/registry/manifest.py
src/candybar/registry/models.py
src/candybar/registry/store.py
src/candybar/steward/worker.py
tests/conftest.py
tests/test_api_definitions.py
tests/test_cand65_recovery.py
tests/test_events.py
tests/test_finite_integration.py
tests/test_finite_schedules.py
tests/test_finite_schemas.py
tests/test_registry.py
tests/test_registry_integration.py
docs/handbacks/CAND-51.md
```
