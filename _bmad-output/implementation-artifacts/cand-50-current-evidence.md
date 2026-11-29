# CAND-50 current-runtime evidence — 2026-11-29

Candidate branch: `cand-50-current-proof`
Worktree: `/home/delorenj/code/33GOD/candybar/.worktrees/cand-50-current-proof`
Baseline: `a7df8af17f65735c36bd22376fafc7a82569f92a`
Scratch bundle: `~/.hermes/profiles/candybar-pm/cache/scratch/cand50-current-20261129/`

This evidence is read-only against live runtime. No live send, induced detector fault, state mutation, service restart, registration mutation, timer change or forced watchdog run was performed.

## Independent review disposition

Independent review of candidate `b904dacde4897fb805020588761dd0846f5ba04b` returned **SPEC HOLD** and no introduced application regression. The review found evidence defects in the AC mapping, inventory counts, owner wording and diff whitespace. Those evidence defects are corrected in this branch; quality evidence is pending re-review. Spec acceptance remains held until the owner resolves the watchdog AC1 Telegram wording against the committed local-only runtime.

## Acceptance mapping

| AC | Result | Actual evidence |
|---|---|---|
| 1 | **HOLD** | Live registration/manifest are direct `exec`, enabled, UTC `*/15`, `--local-only`, no profile/target. Legacy `061c4dbedc1c` is disabled, paused, external and local delivery. Scheduled invocation `6ed4840b-857a-57b3-b2a4-ab8f5d3f4f37` (`tick:29932065`) exited 0 with token spend 0. The live AC1 wording still asks to preserve the old Telegram route, while the committed runtime was later changed to local-only; the owner must answer before acceptance. |
| 2 | **PASS** | A real scheduled terminal invocation exists from `tick:29932065`; result success, exit 0, token spend 0. Local receipt and report show state committed, report error null, and no pending outbox. |
| 3 | **PASS — isolated fixtures only** | Isolated transition/outbox regressions cover fsync, unchanged silence, transition notification, detector/delivery failure, preserved pending payload/state, replay before fresh detection, malformed/route mismatch handling and at-least-once semantics. Current live watchdog uses `--local-only`; no live transport acceptance is claimed. |
| 4 | **PASS** | Repo/CI and fixtures reject bypass clocks without mutating them, including rogue timers, unauthorized crontabs and internal recurring Hermes jobs. Service-only execution, disabled jobs, correctly Candybar-owned external Hermes execution and exact exceptions pass. AD-22 `candybar-watchdog.timer` remains independent; crank-watchdog receives no exception. |
| 5 | **PASS** | Malformed/unavailable sources fail closed as unknown and nonzero. Exit semantics were verified: repo doctor exit 0, live doctor exit 2, fixture bypass path exit 1. Conditional rollback evidence is tested against an explicit isolated canonical locked ledger and exact disabled registry/runner identity; missing or conflicting evidence cannot fabricate a pass. |
| 6 | **PASS with unresolved findings** | Exact live doctor output and identity-only inventory are retained. The audit is not clean: two `update-notifier-*` system timer violations have unresolved host-owner responsibility, and Earshot external job `b0a35860840f` is unknown because its only Candybar owner row is paused/disabled. Findings were classified, not mutated or exempted. |
| 7 | **PASS** | The Candybar-owned policy-drift manifest retains `transition_exec --local-only`, with no `--profile`, `--target` or `--failure-sender`, and no provider/quota/model contents. `tests/test_policy_local_only.py` guards local transition/error reporting and refusal to replay legacy pending Telegram delivery; definition sync does not activate a paused job. |
| 8 | **WORKER EVIDENCE COMPLETE; ACCEPTANCE PENDING** | Full suite, focused suite, repo doctor, exact CI policy block, watchdog gate, deploy hygiene, targeted ruff, normalized whole-repo ruff comparison and diff checks are recorded here. Independent review returned SPEC HOLD; corrected evidence is pending re-review before acceptance or landing. |

## Runtime snapshots

- Live doctor JSON SHA-256: `f5069cf2723ccaf27a7b714c847ad539fe8087f4538dc97ebd7af1114f983d35`
- Live identity inventory SHA-256: `244ca10092a1e8f62e2e7b71935679b4690de9e6e7bc9bc7691a51707d390a9b`
- Runtime identity proof SHA-256: `873f872a688dbbc194431a3253d1fd52bfdba6c98200104991a17578ecb32e20`

## Inventory counts from the hashed snapshot

The exact hashed inventory at `2026-11-29T03:46:32.428133+00:00` contains **229 registry rows**, **21 Hermes job rows**, **27 user timer unit rows**, **26 system timer unit rows**, and **11 crontab schedule rows** split as **1 current-user row** and **10 `/etc` rows**. These are row counts, not host totals after later drift.

## Checks run

- Full `heavy uv run pytest -q -rs` → **2198 passed, 80 skipped** in 97.75s. It used temporary `TMPDIR=/home/delorenj/.pytest-tmp-cand50` because the profile scratch path contains `cache`, which this repo's context-sync safety tests intentionally reject; the temporary directory was removed after the run.
- `uv run pytest -q tests/test_cand50_repairs.py tests/test_scheduling_policy.py tests/test_policy_local_only.py` → **66 passed**
- Prior focused transition/drift/policy run → **77 passed**
- `uv run ruff check tests/test_cand50_repairs.py tests/test_scheduling_policy.py tests/test_policy_local_only.py` → **pass**
- `bash scripts/check-watchdog-not-a-candybar.sh` → **pass**
- `bash scripts/check-deploy-hygiene.sh` → **pass**
- Exact checked-in CI scheduling-policy shell block → **exit 0**
- `uv run candybar doctor --repo . --json` → **exit 0**
- `uv run candybar doctor --repo . --live --json` → **exit 2**, two violations and one unknown as classified above
- `git diff --check a7df8af17f65735c36bd22376fafc7a82569f92a HEAD` → run against the final candidate and reported in the handoff; the reviewed candidate `b904dacde4897fb805020588761dd0846f5ba04b` had three evidence-doc whitespace findings that are corrected here

Whole-repo ruff reports 103 pre-existing findings on both the untouched main checkout and this candidate. Findings differ only by checkout path, not by filename/rule/line/message. Candidate does not add a new finding.

## Candidate file changes

- `deploy/migration/ledger.yaml` — reconciles the crank-watchdog definition with the committed local-only manifest and current jev-clairic detector path, preserves original readiness/cutover/scheduled receipts, and adds a read-only reconcile event.
- `tests/test_cand50_repairs.py` — explicit isolated rollback fixtures; rejects decommissioned as rollback proof; isolated child doctor canonical ledger; manifest/ledger reconciliation; paused-external ownership audit guard.
- `tests/test_scheduling_policy.py` — explicit isolated rolled-back ledger fixture instead of depending on mutable host history.
- `_bmad-output/implementation-artifacts/cand-50-live-runtime-audit-20261129.md` — durable current host audit classification.
- `_bmad-output/implementation-artifacts/cand-50-current-evidence.md` — this acceptance map.
- `_bmad-output/implementation-artifacts/cand-50-review-checkpoint-20261129.md` — independent-review checkpoint and next-step record.

## Remaining blockers and owners

1. **CAND-50 owner/operator:** resolve AC1's preserved-Telegram wording against the later committed local-only runtime. Do not auto-restore transport.
2. **Unresolved host owner:** decide the exact disposition for `systemd:system:update-notifier-download.timer` and `systemd:system:update-notifier-motd.timer`; package provenance alone does not identify the responsible host operator.
3. **Earshot parent:** resolve `hermes:earshot-pm:b0a35860840f` by either resuming/linking its exact Candybar row after Earshot review or retiring the external job. CAND-50 must not resume it.
4. **Parent:** obtain independent spec re-review and independent code-quality re-review. No board mutation, push to main, merge or landing by this worker.
