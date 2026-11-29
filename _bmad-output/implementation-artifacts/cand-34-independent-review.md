# CAND-34 independent SPEC + QUALITY review

## Verdict

**Full ticket: not accepted. Exact candidate: request changes to acceptance tests, not production code.** The three-file patch is a correctly scoped, honest reconciliation checkpoint, with no production/deploy/policy regression introduced. It must not be presented as completing CAND-34: AC7 remains explicitly unmet, AC2 lacks its required disposable delegated-path proof, and the new guard test can hang indefinitely on a substantive guard regression.

Reviewed candidate `e3d23138dc71b4d38b7abb4e914d8e706cade238`, base `fd938dda7ff9ea61d69700e1ce1b93cfc279e28a`, existing worktree `/home/delorenj/code/33GOD/candybar/.worktrees/cand-34-host-acceptance`. `git ls-remote --exit-code origin refs/heads/cand-34-host-acceptance` returned the exact candidate. Live ticket read using `px --workspace 33god --board 1487cbf0-6cfb-4a51-ae35-fa451fe42bf7 task get CAND-34 --json`; ticket remained In Progress. Independent observations/checks: 2026-11-29 approximately 05:48–06:02 UTC.

## Findings

### F1 — AC7 acceptance blocker: retained paired-deploy and next-fire output proof is absent

- Evidence: `cand-34-current-evidence.md:13`, original `spec-7-2-host-executor.md:58–63`, additive note `:70–72`.
- The historical paragraph asserts recreation/restart and subsequent smoke runs, but contains neither a linked retained deploy/restart transcript nor exact first-next-fire receipts/output. The candidate acknowledges this correctly; it is not a false claim introduced by the patch.
- Independently fetched current API history: scheduled `deploy-smoke` succeeded for five consecutive minutes 05:50–05:54 UTC, exit 0, positive CPU seconds and memory. For example `d74cec18-c2f5-5eab-9d8f-7d903acc6a80`, 05:54:00 UTC, CPU 0.003085 seconds, peak 1048576 bytes. Current definition is enabled, `* * * * *`, UTC; runner readback is `/home/delorenj/candybar/jobs/deploy-smoke.sh`.
- That script's expected stdout is `smoke run: $CANDYBAR_INVOCATION_ID trigger=$CANDYBAR_TRIGGER`. API row keys include terminal outcome/metering but no stdout/output field. Successful rows do not prove that exact output or a historical deploy sequence.
- Narrow action: retain the explicit hold until an existing paired-deploy/first-next-scheduled-output receipt is located and joined. No new restart, installer, schedule or production failure drill is authorized. The parallel receipt researcher/parent owns the wider historical hunt; this review establishes absence in this candidate, not nonexistence everywhere.

### F2 — P2 SPEC/test gap: delegated wrapper selection is not exercised in a disposable fixture

- Location: `tests/test_executor_host_acceptance.py:61–73`; candid disclosure at `cand-34-current-evidence.md:8`.
- The test executes a copied production wrapper but calculates its oracle from the review process's real `/proc/self/cgroup` and `/sys/fs/cgroup` writability. This process is under `hermes-gateway.service`, not `<executor>/main`; both wrapper and oracle take the unscoped path. It never creates the delegated inputs required by AC2.
- Reproduced sensitivity failure: intercept only `Path.read_bytes` for the tracked wrapper, replace its delegated conditional (`deploy/host/run-executor.sh:16`) with `if false; then`, and execute the **unchanged candidate acceptance suite**. Result: **4 passed**. Removing delegated selection entirely is invisible to the new tests on this host.
- Control: unchanged tests **4 passed**; ignoring explicit overrides instead produces the intended assertion failure for `/disposable/cgroup/root` (**1 failed, 3 passed**). Thus the override proof is useful, but is not delegated-path proof.
- Narrow action: exercise copied production wrapper under disposable, controlled cgroup-read/writability inputs for both a writable `.../main` parent and fallback cases; retain explicit empty/nonempty override controls. Keep all real jobs and live executor cgroups untouched. Do not call the existing host-dependent branch complete AC2 evidence.

### F3 — P2 QUALITY: a guard-bypass regression starves the test's own timeout

- Location: `tests/test_executor_host_acceptance.py:85–88,104–109,120–121,132`.
- `fetch`, `read_head` and `connect` are async functions that complete synchronously. The fake sleep sets stop only if the closed-gate branch is reached. If that branch is bypassed, the real role spins over empty fetches without yielding, so `asyncio.wait_for(..., 5)` cannot schedule its timeout.
- Process-local repro: compile the actual role module with only `if gate is not None and not await gate.open():` replaced by `if False:`, then run the unchanged acceptance file. An external `subprocess.run(..., timeout=9)` killed/reaped the probe after **9 seconds**; the purported five-second in-test bound never completed. No source file was changed.
- Positive sensitivity control: leaving the real gate check intact but removing its `continue` causes a real assertion failure at line 133 (**2 fetches instead of 1**; **1 failed, 3 passed**). The reclosure assertion itself has value.
- Narrow action: add a guaranteed event-loop yield to the fake fetch or another loop boundary, plus a bounded fetch-count assertion if useful. Keep an external deadline for mutation probes. This makes complete guard removal fail promptly rather than hanging CI.

## Verified gates and baseline attribution

Commands used the main checkout's existing Python/ruff executables, `PYTHONDONTWRITEBYTECODE=1`, pytest `-p no:cacheprovider`, explicit basetemps under `/home/delorenj/.hermes/profiles/candybar-pm/cache/scratch/cand34-independent`, and disabled live-test gates unless using the private PG fixture.

| Check | Actual independent result |
|---|---|
| Focused `python -m pytest -q tests/test_executor_host.py tests/test_executor_host_acceptance.py tests/test_executor.py tests/test_executor_role.py tests/test_metrics.py tests/test_metering.py tests/test_executor_overlap.py` | **166 passed, 1 skipped**, 2.04s |
| Exact candidate full pytest (through `heavy`) | **2196 passed, 80 skipped, 10 failed**, 89.92s |
| Full moving-main comparison | **2194 passed, 81 skipped, 10 failed**, 93.12s; NOT labelled exact-base full-suite proof |
| Exact-base failing selection from `git archive fd938dd` into profile scratch | **Same 10 failures**, 1.50s |
| Disposable postgres:17-alpine, ephemeral `127.0.0.1:33733`; host-head + registry + executor + claim + manual-invoke integration files | **19 passed, 3 skipped**, 2.57s; 34 existing Alembic deprecation warnings; own container removed in `finally` |
| Changed Python file ruff | **Pass** |
| Whole-tree ruff | **103 findings** in both candidate and comparison checkout, normalized path/code/line/column/message lists identical; none in new test |
| `git diff --check BASE CANDIDATE`; `sh -n` wrapper/entrypoint | **Pass** |
| `bash scripts/check-deploy-hygiene.sh` | **Pass**, 4 surfaces |
| `bash scripts/check-watchdog-not-a-candybar.sh` | **Pass** |
| `uv run --project /home/delorenj/code/33GOD/candybar --no-sync candybar doctor --repo . --live --json` from main checkout | **Exit 2, unknown**, not clean |

The seven policy failures are `test_cand50_repairs.py:268,283` (five parametrized/assertion cases total across those nodes), its real doctor CLI test `:359`, and `test_scheduling_policy.py:44`. Their fixtures assume the copied canonical `systemd:newapi-allowances` entry is rolled-back, but it is now decommissioned. The three context failures are `test_context_sync.py:58,81,168`, rejected at `src/candybar/context_sync.py:52` because required profile scratch is beneath excluded `.hermes`. They are not CAND-34 regressions. No policy exemption, canonical ledger status or path-exclusion rule was altered to make tests pass.

Main advanced concurrently from `fd938dd` to `a2e85880d28148f7e2b562144df69c123ccd4863` while comparison tests ran (CAND-33 changes). I did not switch/reset/merge it. All failing test/source/policy/ledger paths are identical between those revisions. To avoid attributing moving-main output to the exact base, `check_exact_baseline.py` archives the specified base into scratch and reruns precisely the ten failing cases; all ten reproduce.

Reproduction helpers/logs (reviewer-created, profile scratch only): `sensitivity.py` modes `control`, `wrapper-no-delegation`, `wrapper-ignore-overrides`, `guard-fetch-while-closed`, `guard-bypassed`; `check_suites.py`; `check_exact_baseline.py`; `check_pg.py`; `live_predicates.py`. Guard-bypassed mode must be launched under an external deadline. Suite logs: `candidate-full-pytest.log`, `baseline-full-pytest.log`, `baseline-exact-failures.log`, `pg-pytest.log`; normalized ruff inputs: `candidate-ruff.json`, `baseline-ruff.json`. Initial shell/background full-suite attempts did not retain the expected logs; they were discarded and rerun with explicit absolute logging/environment. Automatic shell/mise entry hooks also ran ignored CodeGraph/env setup; no tracked source changes resulted from those hooks.

## Current read-only runtime / AC reconciliation

- **AC1:** Candidate preserves frozen intent, marks historical evidence as historical, and distinguishes missing independent review/output. This report supplies independent spec/quality review, not implementation self-review.
- **AC2 partial:** Installed unit resolves by symlink to main's tracked unit; file bytes match candidate. Active PID 3606253 runs as `delorenj`; `/proc/PID/cmdline` gives checkout `.venv/bin/python .../.venv/bin/candybar daemon --roles executor`, cwd is main checkout, cgroup ends `candybar-executor.service/main`. Installed settings: Delegate yes, subgroup main, KillMode mixed, stop 1min; environment file mode 600, owner delorenj. Secret-free predicates computed in memory confirm live DB host is loopback, schema guard effectively enabled, no script-dir override; no raw environment/DSN/credential was printed or retained. Disposable delegated-branch proof remains F2.
- **AC3 source/current role pass:** Container inspect gives only `--roles heartbeat,dispatcher,api`. NATS read-only `/jsz?config=true&consumers=true` reports `BLOODBANK_COMMANDS` retention `workqueue`; exactly one consumer filters `bloodbank.cmd.cron.candybar.invoke`, durable `candybar-executor-invoke`. Other listed consumers have disjoint filters. Unchanged production source preserves a single pull subscription and the read-only jobs mount.
- **AC4 pass:** Host `:8701/healthz` responds `{"status":"ok"}`; `/metrics` HTTP 200 (2682486 bytes at observation). Prometheus target is `up`, scrape URL `http://host.docker.internal:8701/metrics`, empty lastError, observed lastScrape 2026-11-29T05:53:08Z. Socket, exemplar, disable, cleanup and nonfatal bind tests pass.
- **AC5 source/private-PG pass, test robustness caveat F3:** Existing cache/mismatch/match/DB-failure/missing-script tests plus new role reclosure pass. Private PG verifies real head readback and matching/mismatching gates. Live bypass is not enabled. No production DB head query or schema mutation was performed.
- **AC6 regression pass:** Focused executor/role/metrics/metering/overlap suites pass. No live executor termination or operator job invoked. No production code changed, including AD-20, reaping or scrubbing behavior.
- **AC7 unmet:** F1. Current terminal continuity/metering is observed; historical pair deploy + first-next-fire stdout is not supplied.
- **AC8 qualified:** Independent review and real source gates supplied; all failures/skips reported. Doctor still reports two bypasses (`systemd:system:update-notifier-download.timer`, `systemd:system:update-notifier-motd.timer`) and unknown orphan `hermes:earshot-pm:b0a35860840f`. Registry 229/user timers 27/system timers 26/crontab 11/Hermes 21; remote hosts, other users' private crontabs and n8n not audited. No unfamiliar clock was touched.

Runtime source provenance limit: unit/wrapper/current checkout source bytes correspond, but process start is Nov 23 and container start is Nov 12; current on-disk equality does not prove the already-running Python process or built image loaded the candidate SHA. No image revision label supplies that join. This is an observation limit, not evidence of a runtime defect and not permission to redeploy.

## Scope and handoff

Candidate diff is exactly the specified three owned files, 161 insertions, no production/ledger/scheduling-policy changes. Reviewer did not edit tests/source, mutate Plane, commit, push, merge, switch branches, stash/reset, restart/redeploy/install, change clocks or execute live jobs. Main's pre-existing untracked `runtime/` remains untouched. The only repo file created by this review is this report, outside the candidate commit; active-profile scheduler-review procedural memory was updated with the discovered fixture/deadline/baseline pitfalls.

Parent should request the two narrow test corrections and keep full-ticket acceptance held for retained AC7 evidence. Publishing a reconciliation checkpoint is a separate decision from accepting CAND-34; this report grants neither merge nor deployment authorization.
