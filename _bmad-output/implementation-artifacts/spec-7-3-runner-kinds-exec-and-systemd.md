---
title: 'Story 7.3: Runner kinds (exec and systemd)'
type: 'feature'
created: '2026-10-26'
status: 'in-review'
route: 'dispatch'
review_loop_iteration: 0
baseline_commit: '7b4bcbd'
context:
  - '{project-root}/_bmad-output/planning-artifacts/architecture/architecture-candybar-2026-10-25/ARCHITECTURE-SPINE.md'
  - '{project-root}/_bmad-output/implementation-artifacts/epic-7-context.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** The executor can only exec a bare path, so a migrated systemd job would lose its `EnvironmentFile`, hardening, `TimeoutStartSec` and `OnFailure=` alerting, and an exec job cannot carry argv, workdir, env literals, a timeout or a failure hook.

**Approach (AD-18):** `candybars.runner` (jsonb) selects `exec` (`{argv[], workdir?, env{}?, timeout_s?, on_failure?}`) or `systemd` (`{unit}`; `systemctl --user start --wait`, metered from the unit after exit). The bare `entrypoint` stays the exec default. The AD-8 env reaches systemd jobs through a once-installed drop-in `50-candybar.conf` (`EnvironmentFile=-%t/candybar/inv/%n.env`) whose env file the runner rewrites per start. `on_failure` is an argv run once, best effort and unmetered, after a recorded `failed`, with `CANDYBAR_FAILURE_MESSAGE`; never on a systemd runner whose unit already has `OnFailure=`.

## Boundaries & Constraints

**Always:** `entrypoint` stays valid and unchanged for existing rows (NULL runner); `env` holds non-secret literals only; no `daemon-reload` per run; metering is best effort and reads 0, never failing a run; every runner failure goes through the one record path.

**Never:** the hermes runner (7.4), overlap/backlog skips (AD-20), the ledger or `enabled` flag (7.5), migrating any job; a host/container routing field; per-run `daemon-reload`.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| exec runner | argv, workdir, env, timeout_s | runs argv from workdir (default home) with literals under the AD-8 vars; SIGTERM then SIGKILL after timeout | timeout recorded `failed` naming the timeout |
| systemd success | loaded, inactive unit | start --wait rc 0; MemoryPeak, CPUUsageNSec / main-process span metered | unreadable props meter 0, still success |
| systemd failure | unit exits 3 | `failed`, exit_code 3, journal tail for that InvocationID | no journal: client stderr |
| unit start fails | never ran (resources, not-found) | `failed` with systemctl's own message | none |
| drop-in round trip | first start of a unit | drop-in + holder reference written, one reload; second start rewrites only the env file | drift is restored |
| on_failure | recorded fresh failure | argv runs once with protocol env + failure message | skipped if unit has OnFailure=; hook errors swallowed |
| overlap | unit already active | refused, not joined | recorded failed (AD-20 skip is later) |

</frozen-after-approval>

## Code Map

- `src/candybar/runners.py` -- pure `ExecRunner` / `SystemdRunner` models, `canonical_runner`, `runner_label`; the one validator the manifest, API and executor share
- `src/candybar/registry/{manifest,models,store}.py` + `deploy/alembic/versions/0006_candybar_runner.py` -- `entrypoint` xor `runner`; nullable jsonb (`none_as_null`); the NOT NULL `entrypoint` column holds the runner's label; `get_run_target`; PATCH switches shapes
- `src/candybar/api/app.py` -- runner on register/PATCH (filesystem check only for a plain entrypoint, per the 7.2 note); `GET /candybars/{id}/runner` (outside the contract); the contract-verbatim single shape is unchanged
- `src/candybar/executor/runner.py` -- `run_invocation` takes `argv/workdir/env/timeout_s` beside the legacy `entrypoint`; timeout kill; `RunOutcome.detail`
- `src/candybar/executor/systemd_runner.py` -- the systemd runner (drop-in, holder, metering, journal tail)
- `src/candybar/executor/targets.py` -- `run_target` (the executor's default `run`) and `run_on_failure`
- `src/candybar/executor/worker.py` -- hands `entrypoint=` or `runner=` to run; fires the hook after a fresh recorded failure
- `deploy/host/` -- `candybar-unit-holder.service`, `candybar-smoke.service`, `install.sh`
- tests: `test_runners.py`, `test_exec_runner.py`, `test_systemd_runner.py` (stub + `CANDYBAR_TEST_SYSTEMD=1` live), `test_executor_runner_dispatch.py`, `test_runner_integration.py` (live PG), `test_registry_integration.py`

## Design Notes

- **Reality check that overturned the premise.** On systemd 257 a *successful* oneshot is garbage-collected the instant it stops: `show` returns `MemoryPeak=[not set]`, `CPUUsageNSec=[not set]`, an empty `InvocationID` and zero timestamps. A failed unit stays loaded. The AC's "unit properties persist for an exited oneshot" is false as written. A unit that an active unit references stays loaded, so the runner lists each started unit as `After=` of a long-running `candybar-unit-holder.service` (generated drop-in, one reload per new unit). `After=` adds the reference and no behaviour. Both facts are pinned: a live test proves the loss without the holder, and the metered end-to-end test proves the fix. Rejected: polling `show` while the unit runs (misses short jobs, final CPU unknown); `RemainAfterExit` (changes the unit's semantics: the next start becomes a no-op); a D-Bus `RefUnit` (needs a persistent bus connection and a new dependency); an `ExecStopPost` meter (instruments the unit).
- **`entrypoint` xor `runner`.** The NOT NULL `entrypoint` column holds the path, or for a runner row a short label (`systemd:<unit>`, argv[0]). The definition seen by PATCH is the runner for a runner row, so supplying one replaces the other and the `updated` fact reports the implicit switch (`runner: null`). `runner` is held canonical (defaults applied, unset optionals dropped) so a re-PATCH of the stored value is a no-op.
- **`exec` workdir** defaults to the user's home (what cron and `systemd --user` give jobs), unlike the legacy entrypoint, which keeps running from its own directory.
- **systemd result file.** `CANDYBAR_RESULT_FILE` points under `%t/candybar/inv/`; a unit that writes it is honoured, and a sandboxed unit that cannot just falls back to the exit code.
- **Journal tail** is fetched for failures only and is stdout+stderr merged (the journal does not distinguish).
- **Stop.** The executor's shutdown terminates the `systemctl` client, not the unit; the invocation is recorded `failed` (stopped) and no hook fires.
- **API surface.** `runner` is deliberately absent from the Holocene contract shapes, like `entrypoint`; `GET /candybars/{id}/runner` exposes it for verification and for 7.5's `candybar migrate`.

## Verification

- Unit suite with live Postgres/NATS and `CANDYBAR_TEST_SYSTEMD=1`: 991 passed, 16 skipped; ruff clean on `src` and the new tests (11 pre-existing `E741` in untouched fault-injection/misfire tests); deploy-hygiene gate OK.
- `CANDYBAR_TEST_SYSTEMD=1`: 6 live tests on the real systemd 257 user manager (the GC premise, end-to-end metering with env reaching the unit, failing unit with journal tail, unstartable unit, unknown and overlapping unit, `OnFailure=` skip).
- Live deploy (2026-10-26 ~15:16Z): container rebuilt per deploy/README.md (alembic 0005 -> 0006 ran, `/healthz` 200), `candybar-executor` restarted (schema guard open at head 0006), `candybar-unit-holder` installed and active. `deploy-smoke` fired on the new executor at 15:16, 15:17 and 15:18. Canaries `deploy-smoke-exec` and `deploy-smoke-systemd` (manifests in `deploy/smoke/`, noise, `*/15`) registered through the CLI: a manual run of each recorded `success` with memory 3.1 MB / 3.8 MB and CPU 0.22 / 0.33; the unit's journal shows the AD-8 env (invocation id, trigger) reached it; the generated drop-in and holder `After=` line are in place.

## Independent Review (inline layers, 2026-10-26)

No subagent tool was available; blind, edge-case and verification-gap layers ran inline against the staged diff.

- **Patched:** a hook that raised in the worker would have stranded the command until ack_wait (now caught and logged, with a test); the overlap refusal now names `SubState` so an `active (exited)` `RemainAfterExit` unit is diagnosable; `ProcessRegistry.terminate` takes a signal for the timeout's SIGKILL escalation; a killed job whose grandchild holds the pipes no longer hangs `communicate()`.
- **Rejected:** validating `on_failure` against the unit's `OnFailure=` at registration (the container cannot see the unit; enforced at run time and in `candybar migrate`, 7.5); exposing `runner` on the Holocene shapes (contract-verbatim; `/runner` instead).
- **Deferred:** AD-20 (overlap `skipped`, executor-backlog coalescing) has no owning story in 7.3-7.6; see `deferred-work.md`.

## Spec Change Log

- 2026-10-26: deployed and verified live; implemented; the "properties persist" AC premise was falsified on systemd 257 and replaced by the holder (Design Notes).

## CAND-35 reconciliation candidate (2026-11-29; not a deployment or independent review)

This section describes **checkout checks**, not a claim that the candidate is
installed. The 2026-10-26 deployment and inline self-review above are historical
receipts, not acceptance of this candidate. Current deployed-canary reads below
observe the existing deployment, which predates this holder-drift fix. The
independent gates below reviewed exactly `fc28674a296edcb9b310bb3d52e83e8a5ed3b8a1`:
quality APPROVE, spec FAIL. Neither verdict is an approval of the subsequent GPU
test/evidence revision. Main landing remains blocked; no acceptance criterion or
CPU behavior has been changed to turn the failed spec gate green.

| AC | Current reconciliation / boundary |
|---|---|
| 1 — reconcile | **NOT ACCEPTED: independent spec FAIL at `fc28674`; owner decision pending on AC5.** `runners.py`, registry manifest/model/store and migration 0006, API runner route, `executor/{runner,systemd_runner,targets,worker}.py` remain the implementation. No migration or deployment was repeated; only holder-header drift was demonstrated failing in `test_runner_acceptance.py` before the minimal `ensure_installed` fix. AD-20 worker overlap skips remain untouched. The CPU requirement/implementation conflict is explicit below, not silently revised. |
| 2 — storage | 0006 adds nullable JSONB; `test_registry_integration.py::test_runner_column_is_nullable_jsonb_and_old_rows_keep_running_their_entrypoint` uses isolated PG. `test_runners.py` covers manifest/API validation, register, switching and canonical no-op PATCH. Runner readback is `/candybars/{id}/runner`; Holocene shapes remain unmodified. |
| 3 — exec | `test_exec_runner.py` covers cwd distinctions, literal env with AD-8 precedence, SIGTERM/SIGKILL timeout, exit/result/hook; `test_runner_acceptance.py` adds a real subprocess argv-boundary/no-shell-interpolation check and a real shortened hook timeout under the unchanged 60s production cap. `test_metering.py` covers exec metering; live delegated-cgroup integration was not run in this candidate check. |
| 4 — systemd | `test_systemd_runner.py` pins `start --wait`, refusal and stderr/journal handling; `test_runner_systemd_fixture.py` uses **uniquely named disposable real user units** and the real runner/worker terminal path for success, exit 3 and unstartable units, with literal EnvironmentFile, hardening, TimeoutStartSec and native OnFailure (local marker only). No operator unit or real notification target was started. |
| 5 — accounting | **NOT ACCEPTED: literal live AC5 requires CPUUsageNSec/main-process monotonic span, but existing `_outcome` divides by the whole `start --wait` activation (`runtime_ms * 1000`) per the Nov 11 correction.** Existing tests intentionally pin whole-activation arithmetic; they do not satisfy the conflicting main-process-span requirement. MemoryPeak, ExecMainStatus/Result, unavailable-property zeroes and InvocationID journal/stderr fallback have passing evidence. The disposable systemd 257 fixture retains oneshot accounting without RemainAfterExit/restart. Generic physical NVIDIA sampler suite: 26 passed (exec, not systemd). The new private `test_systemd_gpu_attribution.py` closes the stub bridge gap through actual `run_systemd` -> real cgroup path helper -> actual `GpuSampler` with fixture proc/sysfs/pmon inputs: 2 passed; scope-disconnection sensitivity: 1 failed/1 passed on intended GPU assertion. Physical GPU-using systemd proof is not supplied. No CPU code or frozen AC was changed. |
| 6 — AD-8 | `test_systemd_runner.py` and acceptance tests check `50-candybar.conf` env-file and holder text, one reload on install, idempotent unchanged second start with fresh env and no reload. The new header-drift test proves that a bare `After=` without `[Unit]` (previously counted held) is repaired. Real fixture checks fresh invocation IDs, a reported `token_spend=41` result file, and unchanged second-start holder mtime; exit-code fallback is exercised by units without result files. |
| 7 — failure hooks | `test_exec_runner.py`, `test_executor_runner_dispatch.py` and `test_runner_acceptance.py` cover exactly once after record, no hook on success/redelivery/shutdown, best-effort error handling, protocol and failure-message env, 60s configured cap with bounded timeout. Real fixture sees native OnFailure local marker for exit 3 and no executor hook, but the same hook executes on the unstartable no-OnFailure unit. |
| 8 — verification | **NOT ACCEPTED: independent spec FAIL; scheduled exec stdout join still missing, and the GPU-test revision is not independently approved.** Prior focused suite: 251 passed, 9 skipped against isolated PG/NATS plus disposable real manager. GPU-follow-up regression selection: 171 passed, 9 skipped; targeted lint passed. Prior full default suite with Node/Rust required: 2200 passed, 82 skipped, **10 failed** (7 untouched policy conditional-rollback cases; 3 context-sync scratch-path exclusions); not rerun for the test/docs-only follow-up. Prior repo-wide ruff: 103 baseline-attributed errors. Prior read-only doctor exit 2 (`repo=pass`, `machine=unknown`) retains two update-notifier system timers and unknown `hermes:earshot-pm:b0a35860840f` owner, with remote hosts, other users' crontabs and n8n unaudited; not rerun in this follow-up. No policy or native clock changed. |

Current read-only canary receipt (2026-11-29, 06:00 UTC scheduled tick
`tick:29932200`, **deployed pre-candidate code**): `/runner` returns
`deploy-smoke-exec` argv `/bin/sh -c ... echo "smoke-exec $SMOKE_LITERAL"`
with `SMOKE_LITERAL=ok`, workdir `/tmp`; history has terminal success
`8d5c28c5-adf0-5626-847f-2ed9fbeb421e`, 34 ms, memory 3297280 B,
CPU 0.012364 s. `/runner` returns `deploy-smoke-systemd` unit
`candybar-smoke.service`; history has terminal success
`9b960f1c-1517-54d1-b75e-1c40730d65c0`, 35 ms, memory 3063808 B,
CPU 0.010618 s. Bounded user journal at 06:00 UTC logs
`candybar-smoke ok invocation=9b960f1c-1517-54d1-b75e-1c40730d65c0 trigger=scheduled`
and executor journal records that same invocation and the exec invocation as
success; the exec canary's expected literal output is specified by its runner,
but was **not** independently joined to an exec stdout receipt. These are
current readbacks of a prior deployment, not proof the candidate was deployed.

Verification commands and limits: focused runner/executor/registry suite with
`DATABASE_URL`/`NATS_URL` pointed at separate disposable containers and
`CANDYBAR_TEST_PG=1 CANDYBAR_TEST_NATS=1 CANDYBAR_TEST_RUNNER_FIXTURE=1`
returned **251 passed, 9 skipped**. The nine skips include the older
`CANDYBAR_TEST_SYSTEMD` suite, deliberately not enabled because it uses the
production holder. Both fixture containers and all fixture user units were
removed afterward. The full suite's 10 failures and repo-wide lint defects
are not silently considered passing. The seven policy failures reproduce on an
archive of the exact base commit `a2e85880` (7 failed, 53 passed across the
CAND-50/policy selections); the three context-sync failures arise under this
profile's scratch path containing the excluded component `cache`. Full-suite
failures were not repaired in this runner scope. No CAND-50 or context-sync/policy
code was changed here. Doctor JSON and API readback snapshots are in profile scratch
(`cand35-doctor-final.json`, `cand35-canaries-final.json`) for reviewer
inspection; scratch is not a committed artifact. `deploy/README.md` describes
the safe disposable fixture procedure.

### Independent gates and GPU follow-up (2026-11-29)

Both reviews are bound to **exactly**
`fc28674a296edcb9b310bb3d52e83e8a5ed3b8a1`, not its later descendant:

- **Independent QUALITY/CODE: APPROVE.** Report:
  `/home/delorenj/.hermes/profiles/candybar-pm/cache/scratch/cand35-quality-fc28674a-review.md`
  (SHA-256 `01791c4ec35c670da9f1fc7f2743ae8b2e6c44ff98011944cb091d0c3a69a031`).
  No blocking quality findings; one nonblocking pre-existing context-sync
  scratch-path portability issue. Reviewer independently observed 286 passed,
  9 skipped with disposable PG/NATS/manager, and baseline-identical 103 Ruff
  diagnostics. Its holder-header and native-OnFailure sensitivity checks are
  findings about that reviewed candidate, not a new whole-candidate approval.
- **Independent SPEC: FAIL.** Report:
  `/home/delorenj/.hermes/profiles/candybar-pm/cache/scratch/cand35-independent-spec/review.md`
  (SHA-256 `d7af00b7f4789f23b3d4b7caee79d40bd9837c9544ff5244368432674c3d6fd4`).
  Verdicts: AC1/AC5/AC8 FAIL, AC2/AC3/AC4/AC6/AC7 PASS. Three findings:
  conflicting CPU denominator, missing scheduled exec stdout correlation, and
  an unpinned systemd-to-GPU cgroup bridge. The review's old scope-disconnection
  mutation stayed green (147 passed/9 skipped), so the previous evidence claim
  of systemd GPU attribution was insufficient.

**CPU acceptance conflict remains unresolved, not waived.** The frozen matrix
and literal live AC5 say CPUUsageNSec divided by the main-process monotonic span.
Existing Nov 11 implementation and regression test deliberately divide unit-wide
CPUUsageNSec by the **whole activation** to avoid overstating multicommand
oneshot load. Independent review demonstrated 1 CPU-second / 20-second activation
returns 0.05, whereas a 2-second main-process span would demand 0.5. The earlier
AC5 evidence sentence claiming the main-span arithmetic was proven was wrong
and is corrected above. AC1 and AC5 are **not accepted** pending the owner's
explicit contract decision. CPU implementation/tests and the frozen intent have
not been changed in this follow-up. Parent must ask the owner whether AC5 should
accept the Nov 11 whole-activation correction or require a separately approved
behavior change; the worker cannot decide by silently revising the requirement.

**GPU bridge gap repaired locally, awaiting independent delta review.** New
`tests/test_systemd_gpu_attribution.py` calls actual `run_systemd`, the actual
`unit_cgroup_dir`/nested slice helper and actual `GpuSampler.track`, pmon reader,
PID membership and `finish`. Only manager responses, proc/sysfs inputs and the
pmon producer are private fixtures. It supplies a unit PID with SM samples 60%
and 40% and a foreign PID at 90%; neither is in the systemctl client's session.
The private unit cgroup contributes exactly 0.5; removing the unit PID from
`cgroup.procs` contributes 0.0 despite the unchanged pmon rows. The unchanged
test fails if `unit_cgroup_dir` is process-locally replaced with `None`:
**control 2 passed (exit 0); disconnected 1 failed/1 passed (exit 1)** at
`assert 0.0 == 0.5`. This is a private bridge proof, not physical GPU/systemd or
production-manager execution. No application source or production configuration
was edited by this revision.

Actual follow-up commands/results:

```bash
uv run pytest -q tests/test_systemd_gpu_attribution.py tests/test_runner_acceptance.py tests/test_runners.py tests/test_exec_runner.py tests/test_systemd_runner.py tests/test_executor_runner_dispatch.py tests/test_executor_overlap.py tests/test_gpu.py
# 171 passed, 9 skipped in 12.30s (6 legacy real-manager, 3 physical GPU gated)
uv run ruff check src/candybar/executor/systemd_runner.py tests/test_runner_acceptance.py tests/test_runner_systemd_fixture.py tests/test_systemd_gpu_attribution.py
# All checks passed
.venv/bin/python /home/delorenj/.hermes/profiles/candybar-pm/cache/scratch/cand35-gpu-followup/sensitivity.py
# unchanged tests: control exit 0, disconnected exit 1 on the intended assertion
```

Sensitivity logs/runner and `sensitivity-results.json` are under
`/home/delorenj/.hermes/profiles/candybar-pm/cache/scratch/cand35-gpu-followup/`;
results JSON SHA-256:
`a86e113f8d92d26a0166d386b5b58ee211bab5633cc6a5008139bc3da02bf46f`.
No full-suite, isolated-PG/NATS, physical-GPU or real-manager fixture rerun was
performed for this test/docs-only revision; the earlier results retain their
original revision boundaries, not refreshed acceptance of this descendant.

**Exec stdout proof remains incomplete (AC8 FAIL).** Read-only journal search
for `smoke-exec ok|stdout tail`, bounded to 2026-11-29 05:59:55–06:15:10 UTC,
returned no matching lines (journalctl exit 1, empty stdout/stderr). A separate
bounded query did find terminal success for the independent review's scheduled
06:15 exec invocation `29ef319e-3ab3-52c6-98d4-cf2740eb8619` in 42 ms.
The live service uses `StandardOutput=journal`; source `runner.py` emits exec
stdout only at DEBUG while daemon setup uses INFO. Terminal success is not an
expected-output receipt. Scratch `exec-stdout-search.json` records the empty
search. No log level, canary, service, job or deployment was changed to produce
missing historical output. The parent's acceptance question must retain this
missing join (supply an existing bounded receipt, or obtain an explicit contract
decision); this worker does not waive it.

The prior quality APPROVE and spec FAIL remain immutable evidence for `fc28674`.
They do **not** approve the new GPU test or revised evidence; fresh independent
delta review is required before accepting that repair. Preserve the descendant
on the same feature branch, hold AC1/AC5/AC8 for the owner, and do not merge,
deploy, close the ticket, or clean up the worktree in this handback.
