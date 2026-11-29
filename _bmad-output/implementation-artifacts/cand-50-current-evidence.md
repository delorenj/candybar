# CAND-50 current-runtime evidence — 2026-11-29

Candidate branch: `cand-50-current-proof`  
Worktree: `/home/delorenj/code/33GOD/candybar/.worktrees/cand-50-current-proof`  
Baseline before candidate commit: `a7df8af17f65735c36bd22376fafc7a82569f92a`  
Scratch bundle: `~/.hermes/profiles/candybar-pm/cache/scratch/cand50-current-20261129/`

This evidence is read-only against live runtime. No live send, induced detector fault, state mutation, service restart, registration mutation, timer change or forced watchdog run was performed.

## Acceptance mapping

| AC | Result | Actual evidence |
|---|---|---|
| 1 | **review hold / partial** | Live registration/manifest are direct `exec`, enabled, UTC `*/15`, `--local-only`, no profile/target. Legacy `061c4dbedc1c` is disabled, paused, external and local delivery. Scheduled invocation `6ed4840b-857a-57b3-b2a4-ab8f5d3f4f37` (`tick:29932065`) exited 0 with token spend 0. However, live AC1's preserved-Telegram wording conflicts with committed local-only runtime; do not silently call this pass. |
| 2 | **pass** | Recent scheduled terminal invocation exists and came from tick `tick:29932065`; result success, exit 0, token spend 0. Local receipt and report show state committed, report error null, and no pending outbox. |
| 3 | **pass** | Isolated transition/outbox regressions cover fsync, preserved pending, retry-before-detection, malformed/route mismatch, detection failure, and at-least-once remote/local commit boundary. Current live watchdog uses `--local-only`, so no live transport was exercised or claimed. |
| 4 | **pass** | `uv run candybar doctor --repo . --json` exit 0. Exact CI shell block from `.github/workflows/ci.yml` ran successfully in this worktree. Conditional rollback tests now create explicit isolated ledger fixtures and reject `decommissioned` as insufficient. |
| 5 | **pass** | Policy manifest retains `transition_exec --local-only`, with no `--profile`, `--target` or `--failure-sender`. `tests/test_policy_local_only.py` guards the checked-in argv and forces temporary isolated home fixtures. No profile writes were made. |
| 6 | **pass with unresolved findings** | Exact live doctor output and identity inventory captured; exit 2. Two known-owner Ubuntu timer violations and one Earshot external-owner unknown are classified in `cand-50-live-runtime-audit-20261129.md`. No timer or job was changed. |
| 7 | **pass** | AD-22 `candybar-watchdog.timer` remains active/enabled and repo-approved. Crank-watchdog has no policy exception; live registration is enabled and recent scheduled evidence succeeded. |
| 8 | **pass for worker evidence / pending reviews** | Full suite, focused suite, repo doctor, exact CI policy block, watchdog gate, deploy hygiene, targeted ruff, normalized whole-repo ruff comparison, diff check and durable artifacts are recorded here. Independent spec and code-quality reviews are still required before landing. |

## Runtime snapshots

- Live doctor JSON SHA-256: `f5069cf2723ccaf27a7b714c847ad539fe8087f4538dc97ebd7af1114f983d35`
- Live identity inventory SHA-256: `244ca10092a1e8f62e2e7b71935679b4690de9e6e7bc9bc7691a51707d390a9b`
- Runtime identity proof SHA-256: `873f872a688dbbc194431a3253d1fd52bfdba6c98200104991a17578ecb32e20`

## Checks run

Focused verification before final evidence commit:

- Full `heavy uv run pytest -q -rs` → **2198 passed, 80 skipped** in 97.75s. It used temporary `TMPDIR=/home/delorenj/.pytest-tmp-cand50` because the profile scratch path contains `cache`, which this repo's context-sync safety tests intentionally reject; the temporary directory was removed after the run.
- `uv run pytest -q tests/test_cand50_repairs.py tests/test_scheduling_policy.py tests/test_policy_local_only.py` → **66 passed**
- Prior focused transition/drift/policy run → **77 passed**
- `uv run ruff check tests/test_cand50_repairs.py tests/test_scheduling_policy.py tests/test_policy_local_only.py` → **pass**
- `bash scripts/check-watchdog-not-a-candybar.sh` → **pass**
- `bash scripts/check-deploy-hygiene.sh` → **pass**
- Exact checked-in CI scheduling-policy shell block → **pass**
- `git diff --check` → **pass**
- `uv run candybar doctor --repo . --json` → **exit 0**
- `uv run candybar doctor --repo . --live --json` → **exit 2**, two violations and one unknown as classified above

Whole-repo ruff reports 103 pre-existing findings on both the untouched main checkout and this candidate. Findings differ only by checkout path, not by filename/rule/line/message. Candidate does not add a new finding.

## Candidate file changes

- `deploy/migration/ledger.yaml` — reconciles the crank-watchdog definition with the committed local-only manifest and current jev-clairic detector path, preserves original readiness/cutover/scheduled receipts, and adds a read-only reconcile event.
- `tests/test_cand50_repairs.py` — explicit isolated rollback fixtures; rejects decommissioned as rollback proof; isolated child doctor canonical ledger; manifest/ledger reconciliation; paused-external ownership audit guard.
- `tests/test_scheduling_policy.py` — explicit isolated rolled-back ledger fixture instead of depending on mutable host history.
- `_bmad-output/implementation-artifacts/cand-50-live-runtime-audit-20261129.md` — durable current host audit classification.
- `_bmad-output/implementation-artifacts/cand-50-current-evidence.md` — this acceptance map.

## Remaining blockers

1. Parent must obtain independent spec review and independent code-quality review; no landing or board mutation by this worker.
2. Parent must reconcile live AC1's Telegram wording with the later local-only committed runtime. This candidate preserves local-only behavior and documents the conflict.
3. Live doctor remains exit 2. Owners/next actions: Canonical/Ubuntu for two `update-notifier-*` timers; Earshot parent for `b0a35860840f` / paused `01a1ec4a-b700-7289-9bfe-74eb9ae67d6c`. No exemption or mutation was made.
