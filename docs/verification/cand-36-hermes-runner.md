# CAND-36 Hermes runner reconciliation (candidate; independent review pending)

`belsky-doctrine`: this verifies the AD-19 contract for *any* external-pinned Hermes agent job, not a special-case fleet job. No schedule, deployment, gateway restart, operator delivery, or board write was made here. Frozen Story 7.4: `_bmad-output/implementation-artifacts/spec-7-4-hermes-runner.md` (historical records are not current acceptance).

## Source and proof boundaries

- Candybar main baseline `a2e8588`: `src/candybar/executor/hermes_runner.py`, `tests/test_hermes_runner.py`; `src/candybar/executor/targets.py`, `runner.py`, `worker.py`, `runners.py` remain shared and unchanged in this candidate. Current adapter changes reject missing/unrecognized result status; malformed terminal output must fall back to process outcome rather than treating arbitrary JSON as a failed attempt.
- Hermes read-only checkout `~/.hermes/hermes-agent`, local HEAD `07e5bbfc85`; upstream AD-19 commit `5dd46b9feea73fe1c5cde947a4ae57147e7eedca` is reachable via GitHub API at `https://github.com/delorenj/hermes-agent/commit/5dd46b9feea73fe1c5cde947a4ae57147e7eedca`. The historical spec names `20a9721964`, an earlier variant; do not conflate it with current main. Current files: `cron/jobs.py`, `cron/scheduler.py`, `hermes_cli/cron_wait.py`, `hermes_cli/cron.py`, `hermes_cli/subcommands/cron.py`, `tests/cron/test_scheduler_external.py`, `tests/hermes_cli/test_cron_run_wait.py`.
- Historical spec reports old stub/live and deployment checks (2026-10-26) and an inline self-review only. Its old canary is `no_agent`, a transport smoke test, not evidence for LLM delivery, context chaining or monitor gates. Gateway restart claimed in Story 7.17 is historical, not proof of the current running gateway binary.

## Eight acceptance criteria (current candidate status)

| AC | Evidence/status |
| --- | --- |
| 1 Reconcile delivery | Source maps above and historical spec linked. Candidate review still required. |
| 2 One owner | Hermes source and isolated upstream tests show external persistence, natural-due suppression, post-trigger suppression and nonmanual claim refusal; not independently rerun here (upstream test environment lacks pytest; alternate runner hit missing `ruamel` and `psutil`). No current running gateway-code proof. |
| 3 Durable wait | Hermes `cron_wait.py` emits terminal result/usage and has source tests for paused/refusal, absent row and dead owner. **Gap found in real CLI:** an inline script failure produces a durable failed row, but `_job_action` returns 1 at `hermes_cli/cron.py:910-913`; `run_and_wait` at `cron_wait.py:137-140` then emits `trigger refused` with null execution ID and zero usage. This violates final attempt identity/error/usage. A strict xfail pins the defect. Owning Hermes worker must distinguish a failed inline attempt from a refusal and wait/read that row; no Candybar-side workaround. |
| 4 Host adapter | Stub subprocesses cover argv, default and explicit CLI, model validation, spawn failure, outer timeout (+60s via code), exit-primary and no-line fallback. No shell interpolation. |
| 5 Accounting | Stub suite covers success/failure tokens, failed attempts, zero for missing/invalid/NaN/Inf/negative/boolean, oversized bound, last line and malformed fallback. Real no-agent success reports zero; real failed row's message remains blocked by AC3 defect. Agent-mode token audit remains unproven live. |
| 6 Concurrency | Isolated real CLI double trigger finished, both callers succeeded and exactly one row in `executions.db`. `HOME`, `HERMES_HOME` and XDG roots point under test scratch; `-p default` resolution follows that root (Hermes `profiles.py:2315-2343`), no operator/fleet job triggered. |
| 7 Supported paths | README and deploy guidance reconcile historical gateway wording, CLI resolution/timeout and direct `exec` plus `on_failure` for no-agent. Smoke fixture explicitly transport-only. |
| 8 Independent evidence | Stub/real test output below; independent spec+quality review outstanding. Parent owns current API canary/history/effect and checkout doctor; neither is claimed here. Agent-mode delivery/context/monitor proof still absent. |

## Executed checks

- `CANDYBAR_TEST_HERMES=1 uv run pytest -q tests/test_hermes_runner.py --basetemp /home/delorenj/.hermes/profiles/candybar-pm/cache/scratch/cand36-pytest-isolated`: **42 passed, 1 xfailed** in 34.36s after isolation, resolved-home script assertion and result-parse updates. The first unmarked run exposed AC3 (`38 passed, 1 failed`); the real failure test is now an explicit strict xfail, not a claimed pass. Current xfail must turn green after the upstream fix.
- `uv run ruff check src/candybar/executor/hermes_runner.py tests/test_hermes_runner.py`: all checks passed. `uv run ruff check .` fails with 103 findings outside owned paths (including `agents/hermes/pm/.scripts/`); not remediated here. `git diff --check`: clean.
- Attempted direct upstream suite in read-only Hermes checkout: its `.venv` has no pytest. Running source tests from Candybar's pytest venv produced 18 setup errors (`ruamel` missing; teardown lacks `psutil`), not upstream test results. No upstream dependency install or source edit was made.
- Full Candybar `uv run pytest -q --basetemp .../cand36-full-pytest`: **2197 passed, 82 skipped, 10 failed** in 96.44s. Failures are in `tests/test_cand50_repairs.py` (6), `tests/test_context_sync.py` (3), `tests/test_scheduling_policy.py` (1), none in owned paths. Baseline status was not separately established; do not call these regressions or pre-existing without a controlled comparison.

## Reviewer and owner next actions

1. Hermes owning worker: repair inline-failure wait at its source; run upstream external scheduler and wait tests plus a real isolated failing script; deliver its candidate/source proof. Candybar test's strict xfail should become XPASS and must then be removed.
2. Independent reviewers: review both integration halves against the frozen spec and eight ACs, especially failure/usage attempt correlation and the isolated test environment. This candidate is not to be merged before review.
3. Parent: append current canary API history + terminal invocation/attempt/effect correlation and `uv run candybar doctor --repo . --live --json` findings from the checkout. Registration or historical smoke is insufficient. Verify running gateway code before future fleet cutover; no restart here.
