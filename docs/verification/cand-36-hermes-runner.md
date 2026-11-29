# CAND-36 Hermes runner reconciliation (candidate; blocked, independent review round 2 pending)

`belsky-doctrine`: this verifies the AD-19 contract for *any* external-pinned Hermes agent job, not a special-case fleet job. No schedule, deployment, gateway restart, operator delivery, or board write was made here. Frozen Story 7.4: `_bmad-output/implementation-artifacts/spec-7-4-hermes-runner.md` (historical records are not current acceptance).

## Source and proof boundaries

- Candybar main baseline `a2e8588`: `src/candybar/executor/hermes_runner.py`, `tests/test_hermes_runner.py`; `src/candybar/executor/targets.py`, `runner.py`, `worker.py`, `runners.py` remain shared and unchanged in this candidate. Adapter changes: `parse_result_line` requires a string status in `{completed, failed, unknown}` (a list/dict status previously crashed the membership test with `TypeError`); malformed terminal output falls back to process outcome.
- Hermes read-only checkout `~/.hermes/hermes-agent`, local HEAD `07e5bbfc85`; upstream AD-19 commit `5dd46b9feea73fe1c5cde947a4ae57147e7eedca` is reachable via GitHub API at `https://github.com/delorenj/hermes-agent/commit/5dd46b9feea73fe1c5cde947a4ae57147e7eedca`. The historical spec names `20a9721964`, an earlier variant; do not conflate it with current main. Current files: `cron/jobs.py`, `cron/scheduler.py`, `hermes_cli/cron_wait.py`, `hermes_cli/cron.py`, `hermes_cli/subcommands/cron.py`, `tests/cron/test_scheduler_external.py`, `tests/hermes_cli/test_cron_run_wait.py`.
- Historical spec reports old stub/live and deployment checks (2026-10-26) and an inline self-review only. Its old canary is `no_agent`, a transport smoke test, not evidence for LLM delivery, context chaining or monitor gates. Gateway restart claimed in Story 7.17 is historical, not proof of the current running gateway binary.

## Upstream blockers (independent review sa-0-e5fcc6c2; blockers 1-2 reproduced live here)

All three are in delorenj/hermes-agent and belong to its owning worker. **No Candybar-side workaround is added or acceptable**; each Candybar-visible defect is pinned by a strict xfail that must be removed when the upstream fix lands.

1. **Failed inline attempt loses identity/error.** `hermes_cli/cron.py` `_job_action` returns 1 after an inline failed attempt (`cron.py:910-913`); `cron_wait.run_and_wait` (`cron_wait.py:137-140`) treats that as a refusal and emits `trigger refused` with null execution ID and zero usage, discarding the durable failed row's error. Reproduced live: script exiting 3, durable row says `failed`/`exited with code 3`, CLI result says `trigger refused`. Pinned by `test_live_failed_attempt_carries_its_error` (strict xfail).
2. **Immediate paused run replays the recent completed attempt as success.** A trigger on a paused job produces no attempt, but `cron_wait._find_attempt`'s 2s claim slack (`_CLAIM_SLACK`) matches the attempt that just completed, so the waiter reports the old attempt's ID and `completed` instead of a bounded refusal. Reproduced live: run once (success), `cron pause`, run again immediately -> reported success with zero new execution rows. Pinned by `test_live_paused_job_trigger_is_a_bounded_refusal` (strict xfail).
3. **CLI inline `--timeout` does not bound the synchronous trigger.** `run_and_wait`'s deadline only governs the ledger poll *after* `trigger()` returns; a hanging inline attempt blocks inside `_job_action` indefinitely, so `--timeout` never fires. In-scope mitigation: the executor kills the CLI `timeout_s + 60s` after start (`kill_after_seconds`), so the invocation stays bounded, but the recorded outcome is the kill, not Hermes' timeout result. Source-verified; no live hang test (it would cost the full kill window).

## Eight acceptance criteria (live ticket order; current candidate status)

| AC | Evidence/status |
| --- | --- |
| 1 Reconcile existing delivery | Source map above; historical vs current separated. This document plus review rounds 1-2. Candidate review still required. |
| 2 Keep one scheduling owner | Hermes source + upstream tests (`tests/cron/test_scheduler_external.py`) show external persistence, natural-due suppression, post-trigger suppression and non-manual claim refusal. Not independently rerun here (upstream checkout lacks pytest; Candybar venv run errored on missing `ruamel`/`psutil`). No current running-gateway-code proof. |
| 3 Wait for the durable attempt | **Blocked upstream.** Exit/result contract holds for success and true refusals; blockers 1-3 break failure identity/error, paused refusal and trigger-time bounding. Stub-side bounded-wait cases (no row, dead owner, timeout) covered by upstream `tests/hermes_cli/test_cron_run_wait.py` (source-verified, not rerun). |
| 4 Use the host-executor adapter | Stub subprocesses pin argv construction, default timeout 3600, `CANDYBAR_HERMES` / `CANDYBAR_TEST_HERMES_BIN` overrides, model validation, spawn failure, exit-primary, no-line fallback, and the executor kill at `timeout_s + 60s`. No shell interpolation. |
| 5 Preserve result and token accounting | Stub suite: completed/failed mapping, failure message propagation, crash/no-line fallback, zero for missing/boolean/negative/NaN/Inf/oversized (`TOKEN_SPEND_MAX`), non-string status, last-line wins, malformed-line fallback. Real no-agent success reports 0 tokens. Real failed-attempt message/usage blocked by blocker 1. Agent-mode usage audit unproven live. |
| 6 Never execute a job concurrently with itself | Isolated real CLI double trigger: **both callers joined the in-flight attempt and exited 0; exactly one row in `executions.db`.** The claim CAS refuses the second *attempt* internally; the second *caller* is joined, not refused by return code. Homes/profile resolution isolated (fixture asserts `HERMES_HOME` resolution and script-side home); no operator/fleet job triggered. |
| 7 Document the supported paths | README + deploy/README reconcile historical gateway-restart wording, CLI resolution, wait/result/timeout contract, and no-agent-as-`exec` with `on_failure` preserving `failure_deliver`. Smoke fixture documented as transport-only. |
| 8 Supply independently reviewable evidence | This report + real test output below. Parent-supplied facts (verified by parent, not this worker): doctor from the exact checkout exited 2 ("could not audit", never green), evidence file `/home/delorenj/.hermes/profiles/candybar-pm/cache/scratch/cand36-doctor.json`; API history shows the scheduled no-agent canary succeeded 2026-11-29T06:30:00.316195Z -> 06:30:05.832832Z, invocation `ab9354c1-17ce-57ef-94fa-275be39af1eb`, 0 tokens. That is transport-only scheduled proof, **not agent-mode proof**; correlation of the invocation with its Hermes attempt and intended effect is pending parent detail and is not claimed here. |

## Executed checks

- `CANDYBAR_TEST_HERMES=1 uv run pytest -q tests/test_hermes_runner.py --basetemp /home/delorenj/.hermes/profiles/candybar-pm/cache/scratch/cand36-pytest-isolated`: **48 passed, 2 xfailed** in 45.95s. Round 1 unmarked run exposed blocker 1 (`38 passed, 1 failed`); both reproduced upstream blockers are strict xfails, not claimed passes.
- `uv run ruff check src/candybar/executor/hermes_runner.py tests/test_hermes_runner.py`: all checks passed. `uv run ruff check .`: 103 findings, all outside owned paths (including `agents/hermes/pm/.scripts/`); not remediated here. `git diff --check`: clean.
- Upstream suite rerun: not possible without mutating the read-only checkout's environment (no pytest in its `.venv`; Candybar venv run -> 18 setup errors on `ruamel`/`psutil`). No upstream install or edit was made.
- Full Candybar `uv run pytest -q --basetemp .../cand36-full-pytest`: **2197 passed, 82 skipped, 10 failed** in 96.44s. Failures: `tests/test_cand50_repairs.py` (6), `tests/test_context_sync.py` (3), `tests/test_scheduling_policy.py` (1); none in owned paths and **not baseline-attributed** (no controlled baseline comparison was run).

## Candidate status and next actions

Candidate is **blocked, not accepted**. Do not merge; xfails stay until the upstream fixes land.

1. Hermes owning worker: fix blockers 1-3 in delorenj/hermes-agent (inline-failure wait must read the durable failed row; paused/refused triggers must not match a recent completed attempt inside the claim slack; `--wait --timeout` must bound the synchronous trigger itself). Both strict xfails should turn XPASS and then be removed here.
2. Parent: append doctor exit-2 findings and the canary invocation/attempt/effect correlation when available; verify the pushed branch hash independently.
3. Independent re-review of both halves after the upstream candidate exists; verify running-gateway code before any future fleet cutover (no restart here).
