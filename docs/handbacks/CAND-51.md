# CAND-51 implementation checkpoint — UNFINISHED / BLOCKED

## Current disposition — Candybar PM owner

**Source candidate:** `da095f9a1525ad89994aced42fd86cde7b2c2b08`,
branch `cand-51-finite-delete` in
`/home/delorenj/code/33GOD/candybar/.worktrees/cand-51-finite-delete`.
**Independent spec delta: BLOCK_SOURCE_SPEC.** The earlier bounded source pass
on `4e7046fac944de51a23542a48e9281ca59dc0d5e` is superseded by this
failure, not acceptance of the current candidate. Required independent quality
approval has **not** been obtained.

A finite claim can pass the durable fence during its minute, stall before the
actual runner starts, then launch late and record success. The independent
post-fence probe on `da095f9` observed that wrong outcome with real disposable
PostgreSQL and a private subprocess, using simulated time; its exit 0 / 1 pass
**asserts the defect**, not acceptance. The preceding quality probe on `4e7046f`
likewise asserted the wrong late effect (exit 0 / 1 pass); its pending-claim
case is distinct from the current post-fence defect. Evidence copies and exact
bindings are in [`../evidence/cand-51/`](../evidence/cand-51/).

The implementation worker's gates on `da095f9` were **3145 passed, 155
skipped** (full pytest), **55 passed** (disposable PG/NATS focused suites),
and ruff/diff checks passed. These do not exercise the failing post-fence seam
and do not override the independent block. CI's hosted finite-suite execution
has not been proved. Main has advanced to
`9a2beaf2178ac14829ecccf416d42dd88e2dda67`; integration and review of that
main delta are pending. This documentation checkpoint does not alter the
reviewed application candidate.

**Next executable action in the existing worktree:** repair the actual finite
launch boundary using retained occurrence provenance so an elapsed finite minute
cannot start late, without changing cron/manual behavior or reclassifying an
uncertain/already-started run. Convert the post-fence defect observation into a
positive real-boundary regression, with on-time, cron/manual, rollback and
recovery controls; then obtain the spec and quality rechecks invalidated by the
change. Do not represent a mere post-fence read as an atomic physical-spawn
proof without addressing the pause window.

Parent-reported live doctor: **exit 2, machine audit unknown**, with
`update-notifier-download.timer` and `update-notifier-motd.timer` violations,
and missing enabled owners `arnold-communications:62f830c78699` and
`earshot-pm:b0a35860840f`; not independently rerun or green. No deployment,
live feature proof, Gruvato retirement or main landing has occurred. CAND-64's
separately held ownership, systemd association and hook defects remain open.
All older sections below are historical evidence; their next-step or source
verdict wording does not supersede this disposition.

## 2027-01-01 quality-review pre-spawn repair (historical)

Independent quality review of `4e7046fac944de51a23542a48e9281ca59dc0d5e`
blocked release: a finite claim could persist before invoked publication,
then execute late after pending-claim redelivery. Its real-PG subprocess probe
observed the incorrect effect; it was a defect observation, not a passing
acceptance test. Current fetched main remains `cc950a8785cdcfe311716fc8a1df847a0f302af0`.

The pre-spawn decision now serializes under the retained identity lock and
checks durable reservation provenance (or matching claimed occurrence if no
reservation). An expired finite **pending**, never-fenced claim atomically
settles its occurrence as `missed` and records a non-running terminal failure;
the normal retained terminal fact is republished with stable ID. Started or
uncertain claims are not classified missed. Cron/manual pending claims retain
normal recovery. A crash after a successful spawn fence remains the separate
CAND-64 uncertain-outcome hold; this change does not claim to repair that race.
The guard is at the durable fence, not a physical atomic guarantee over a later
OS process spawn after a process pause.

Real executor/subprocess and disposable PG regressions cover failed invoked
publication and next-minute redelivery, initial-attempt crossing, finite-to-cron
edit, on-time finite, cron/manual recovery, rollback, concurrent fence decisions,
replay, occurrence settlement and eligible deletion. Publication is injected;
no live daemon restart is claimed. Initial test setup accidentally advanced the
clock before finite registration (4 failed, 2 passed); moving the simulated
clock after registration fixed the fixture, without weakening validation.

Source gates after final code edits:

- `heavy uv run pytest -q --tb=short`: **3145 passed, 155 skipped**, 211.91s.
- With disposable loopback PG/NATS and `CAND51_DISPOSABLE_PG=1`,
  `CANDYBAR_TEST_NATS=1`, `CANDYBAR_TEST_PG=1`, `heavy uv run pytest -q
  tests/test_finite_integration.py tests/test_finite_schemas.py
  tests/test_finite_schedules.py tests/test_executor_claim_integration.py
  --tb=short`: **55 passed**. Alembic path_separator warnings remain.
- `uv run ruff check .` and `git diff --check origin/main`: **passed**.
- `.github/workflows/ci.yml` now selects the opt-in finite integration suite
  against the CI Postgres service and a dedicated disposable JetStream before
  the shared CI bus starts. The equivalent suite passed locally against the
  separately created disposable services; the actual GitHub Actions workflow
  has not yet run on the hosted runner.

Parent must request independent spec delta review, then the same quality
reviewer's recheck. Neither review, live canaries, deployment, main landing,
nor Gruvato retirement is claimed here. The previously recorded doctor exit 2
and CAND-64 hold remain unchanged.

## 2027-01-01 independent spec findings and repair candidate

Independent review of `f7a93e4cf60f0fc3c01df9347538fedf758e177e`
blocked AC-02/03/05: deleted identities acknowledged a retained terminal key
before republishing its terminal fact, and a queued cron invocation was judged
against an edited finite definition. The reviewer reproduced both against
real executor and disposable PostgreSQL (injected publisher, not real broker).
Other criteria remained partial; AC-07 and AC-08 were not accepted.

This continuation merges main `cc950a8785cdcfe311716fc8a1df847a0f302af0`
(merge `dd705ba9f2d1a494bb6e6ef05809cdcd7eb26aaa`). Terminal row lookup now
precedes tombstone suppression so recorded outcomes can republish with stable
identity while novel stale commands remain silent. Scheduled reservations now
retain the original cron and timezone as well as finite provenance; backlog
checks use that snapshot for cron coalescing and retain the finite late fence.
A missing original cron on a legacy reservation whose definition is now finite
fails closed for repair instead of silently skipping or executing it.
Regression tests cover deletion after terminal commit, failed and duplicate
terminal publication, rollback, silent new stale commands, cron-to-finite
latest/coalesced behavior and the earlier finite/cron/manual controls.

Exact repair-source gates (no source edits during these runs):

- `heavy uv run pytest -q --tb=short`: **3145 passed, 148 skipped** in
  202.91s; opt-in disposable integration tests are skipped by this gate.
- With `CAND51_DISPOSABLE_PG=1`, `CANDYBAR_TEST_NATS=1` and disposable
  loopback PG/NATS, `heavy uv run pytest -q tests/test_finite_integration.py
  tests/test_finite_schemas.py tests/test_finite_schedules.py --tb=short`:
  **42 passed**. Terminal-fact tests inject the publication adapter, while
  the PubAck-loss test exercises real JetStream; neither proves a live daemon.
- With `CANDYBAR_TEST_PG=1`, `CANDYBAR_TEST_NATS=1` and a fresh disposable
  `*_test` database, `heavy uv run pytest -q tests/test_registry_integration.py
  tests/test_heartbeat_integration.py tests/test_schedule_stream_integration.py
  tests/test_manual_invoke_integration.py tests/test_executor_claim_integration.py
  --tb=short`: **25 passed, 1 skipped**. The initial attempt used a disposable
  DB without the required `_test` suffix and was refused by the fixture:
  **12 passed, 1 skipped, 13 setup errors**; corrected by a fresh `_test` DB,
  not by changing the guard.
- `uv run ruff check .` and `git diff --check origin/main`: **passed**.
  Alembic emitted its existing `path_separator` deprecation warnings.

The earlier full-suite 3 context-sync failures were **not diagnosed**: the
independent reviewer ran the candidate full suite normally with 3145 passed,
145 skipped, and both candidate and base context-sync selections passed 7/7
using the mandatory scratch basetemp. Do not attribute the earlier failures to
`cache` or claim the cause established.

Parent-supplied live doctor result: **exit 2, machine audit unknown**, with
`update-notifier-download.timer` and `update-notifier-motd.timer` violations,
and missing enabled owners `arnold-communications:62f830c78699` and
`earshot-pm:b0a35860840f`. This is not a green machine audit and was not
independently rerun by this worker. Preserve all findings.

Independent spec recheck by the same reviewer and subsequent independent quality
review are required; no self-approval, main landing, deployment, live canaries,
or Gruvato retirement is authorized here. CAND-64's separately held ownership,
systemd association and hook defects remain unresolved.

## 2027-01-01 durable reservation continuation (source candidate)

The branch now commits invocation reservations and original envelopes before
broker publication, retains an unresolved guard on unknown PubAck, retries the
same envelope on the existing dispatcher tick, and records schedule provenance
for admission after variant edits. Resolved reservations are retained to fence
stale redelivery; this does not repair the separate held CAND-64 ownership
races. The manual invoke 503 reports command/invocation IDs and warns that a
blind retry can launch a second invocation. The finite contract EOF whitespace
was corrected. Independent spec review and then independent quality review are
still mandatory, before any release or live canary.

Disposable PG/NATS `tests/test_finite_integration.py`, `test_finite_schemas.py`
and `test_finite_schedules.py`: **39 passed**, including lost PubAck after an
actual JetStream publish, 409 delete guard, stable-ID retry, finite-to-cron
late refusal and replay, plus finite/cron/manual execution controls. These
exercise API route endpoint and executor worker with real PG/NATS, not the
complete long-running daemon. The earlier probe reproduced both defects.

A full suite attempt after the initial implementation reported **3139 passed,
145 skipped, 6 failed**: two test doubles did not account for the reservation
lookup, one dispatcher role double rejected the new callback, and three
context-sync tests failed for a cause not established. The two doubles and role
wiring were subsequently fixed. A subsequent serial full-suite run returned
**3142 passed, 145 skipped, 3 failed**: the three context-sync failures remained
then. The independent review's later full run and scratch-basetemp checks passed;
see the current section above. A repeated legacy integration run on
an already-used disposable database failed its intentional history-preserving
migration downgrade; a fresh dedicated disposable database rerun passed
**25 passed, 1 skipped**. Never weaken the downgrade guard.

All release operations, live canaries, Gruvato retirement, and independent
reviews remain outside this worker's delivery.

Date: 2027-01-01. Branch: `cand-51-finite-delete`.
Base: `14fe06ff85c6a83d5c2339fdb5c07bf0c327da18`.

**Status: UNFINISHED / NOT ACCEPTED / NOT DEPLOYED.** This is a scoped source
candidate for the parent's independent spec review, then independent quality
review. The implementation worker performed tests, not independent review.
No board writes, main merge, deployment/restart, live registration or live DB
mutation was performed. All PG/NATS writes were to explicitly created,
disposable loopback containers/databases.

## 2027-01-01 continuation — still blocked, not review-ready

Merged fetched `origin/main` at `652efd2567e5351f9449265983a88bb896e146df`
into this branch without conflicts (merge commit
`a1f2c1a8fef1c3e8cb42ca1a2d6de616537ec911`). CAND-64's held
`9acc14f1e55024a1b13bd31160ad403d3154fc18` evidence was read; its
ownership, systemd association and failure-hook defects remain unresolved.

Three initially hypothetical failures were reproduced using the scratch probe
against private loopback PostgreSQL and JetStream (dynamic ports):

- An accepted finite scheduled command can run after its occurrence's date and
  after an edit to cron. The real executor was entered, one runner call and a
  success row resulted. The test simulates elapsed time by moving the persisted
  occurrence into the past. This remains **unfixed**. A repair must preserve
  dispatch-time variant provenance under edit/claim serialization without
  suppressing a legitimate later cron command at the same minute.
- If JetStream persists an invoke but the PubAck is lost, `publish_invoke`
  rolls back its reservation and delete succeeds despite queued work. The
  probe reads the actual stored JetStream message before injecting the lost
  response. This remains **unfixed**. Reservation durability must precede
  uncertain publication and recovery must not strand known refusals or erase
  a possibly accepted command.
- An expired known-deleted command emitted a skipped fact. Executor tombstone
  lookup now precedes dedupe/expiry and fails closed on lookup errors. The
  disposable-PG actual-entrypoint test covers both fresh and expired deleted
  commands; the original scratch probe now passes this case.

Commands run in this continuation (ports were allocated to disposable containers):

- `CAND51_DISPOSABLE_PG=1 DATABASE_URL=postgresql://postgres@127.0.0.1:33717/candybar_test NATS_URL=nats://127.0.0.1:33718 uv run pytest -q tests/test_finite_integration.py::test_deleted_command_is_suppressed_without_unknown_failure_or_spawn $TMPDIR/cand51_spec_probe.py --tb=short`: **2 passed, 2 failed**, the two failures above.
- `CAND51_DISPOSABLE_PG=1 CANDYBAR_TEST_NATS=1 DATABASE_URL=postgresql://postgres@127.0.0.1:33717/candybar_test NATS_URL=nats://127.0.0.1:33718 heavy uv run pytest -q tests/test_finite_integration.py tests/test_finite_schemas.py tests/test_finite_schedules.py --tb=short`: **36 passed**, before the tombstone change.
- `CANDYBAR_TEST_PG=1 CANDYBAR_TEST_NATS=1 DATABASE_URL=postgresql://postgres@127.0.0.1:33717/candybar_test NATS_URL=nats://127.0.0.1:33718 heavy uv run pytest -q tests/test_registry_integration.py tests/test_heartbeat_integration.py tests/test_schedule_stream_integration.py tests/test_manual_invoke_integration.py tests/test_executor_claim_integration.py --tb=short`: **25 passed, 1 skipped**, before the tombstone change.
- `heavy uv run pytest -q --tb=short`: **3,145 passed, 142 skipped** in 239.72s; this ran concurrently with the tombstone edit and is not an exact-final-source gate. The two probe failures are outside the ordinary suite.
- `uv run ruff check .`: **pass** on merged source including the tombstone change; upstream main has removed the earlier lint failures.
- `git diff --check origin/main HEAD`: **fails**, existing extra blank line at EOF in `src/candybar/events/finite_contract.py`.

This checkpoint is NOT ready for independent spec review. Resolve both above
bugs with persistent real-entrypoint regressions, rerun exact-final full and
integration gates, then obtain independent spec review followed by quality
review. The live/release/Gruvato obligations below remain with the parent.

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
.github/workflows/ci.yml (quality-review CI selection only)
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
