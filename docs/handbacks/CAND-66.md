# CAND-66 — failed candidate preservation checkpoint

**Status: remote WIP, not accepted delivery. Do not land on main or deploy/restart.** Implementation stopped after independent re-review failed. No board writes are authorized by this handoff.

## Ownership and identities

- Blocker owner: **candybar-pm**, for an explicit originating-project policy disposition for unbound migrated jobs. Advisory Jev/manual profile classification must not be treated as verified origin.
- Candybar worktree: `/home/delorenj/code/33GOD/candybar/.worktrees/cand-66-gallery-evaluations`, branch `cand-66-gallery-evaluations`. Original base `14fe06ff85c6a83d5c2339fdb5c07bf0c327da18`; first candidate `6033580711595db629169b5ef3f3790ded822710`; failed repair candidate `b0f513634e75a13acaf8810cfa34d364e9c5d905`. The checkpoint commit is the child of that candidate.
- Candybar candidate-owned paths relative to base: `README.md`, `_bmad-output/specs/spec-cron-framework/steward-contract.md`, `src/candybar/cli/control.py`, `src/candybar/cli/steward.py`, `src/candybar/steward/model.py`, `src/candybar/steward/notify.py`, `src/candybar/steward/reports.py`, `src/candybar/steward/worker.py`, `tests/test_cli_control.py`, `tests/test_cli_steward.py`, `tests/test_evaluation_publication.py`, `tests/test_evaluation_repair.py`, `tests/test_steward.py`, `tests/test_steward_hardening.py`, `tests/test_steward_round2.py`, and this checkpoint `docs/handbacks/CAND-66.md`.
- Artifacts worktree: `/home/delorenj/code/33GOD/artifacts/.worktrees/cand-66-exception-removal`, branch `cand-66-exception-removal`, base `768c203571eecd4f4ec0e587190163b8f14856cf`, candidate `f08ea0c56515df107f463eea67e37a94a56de403`; owned path `docs/exceptions.md` only. Exception removal must be coordinated with actual direct-writer migration; it is not evidence that the running writer changed.

## Changes preserved

Candybar candidate replaces direct evaluation `mc cp` with installed `publish.py`, verifies terminal receipt and served bytes, preserves local Markdown/JSON, surfaces verified URLs, and retains parent-specific URL in the JSON. The repair moves report names to full UUID identity, selects registered project tags rather than advisory profile classification, and keeps the notifier URL outside clipped prose. These are source changes only, not deployed behavior. Token-cost feeds, executor/recovery and scheduling policy were not changed.

## Review verdicts and open findings

1. **Original independent review: FAIL, spec and quality gates.** It found advisory-profile attribution instead of registered ownership, lost parent URL after profile replacement, UUIDv7 first-eight report collisions, and clipped notifier URLs. Full review retained in the session scratch at `/home/delorenj/.hermes/profiles/candybar-pm/cache/scratch/cand66-independent-review.md`; scratch is not a permanent archive.
2. **Repair independent re-review: FAIL.** User relayed two blocking findings: (a) tag-only attribution drops existing migrated evaluation paths that have no project tag; (b) `project:alpha/beta` is accepted but the publisher normalizes it to `alpha-beta`, causing wrong identity. A unique tag alone is not enough to prove compatible artifact project identity. Do not infer origin for unbound jobs from advisory classification. The repair has not been accepted.

## Evidence and limits

- Repair worker focused suite: **344 passed**, exit 0; scoped Ruff exit 0; cost/token suite **46 passed**, exit 0. User reports a subsequent parent rerun **390 passed, scoped Ruff exit 0**; this checkpoint records the supplied result, not an independently repeated run.
- Earlier worker full suite: **3113 passed, 129 skipped, 1 failed**, exit 1: `test_six_original_mappings_have_committed_manifests_and_exact_rollback`, manifest schedule `53 5 * * 1` versus ledger `53 5 * * *`. Earlier repository-wide Ruff: **169 findings**, exit 1, none on then-scoped changed Python paths.
- Original independent review full suite in its scratch environment: **3110 passed, 129 skipped, 4 failed**, exit 1; three `test_context_sync` failures also reproduced at unchanged base with that scratch path, as did the schedule/ledger mismatch. Reviewer found repository-wide Ruff **169 errors** by category at both candidate and unchanged base. These are actual failures, not a green gate; exact full-review evidence is in the above scratch record. Full suite and repo-wide Ruff were not rerun during repair.
- The prior worker performed one authorized sanitized publication through the real report path: served bytes matched 874 local bytes; the full publisher receipt was not retained. URL: https://s3.delo.sh/projects/candybar/2026-12-31/candybar-evaluate-cand-66-sanitized-probe-1555-759d0538/candybar-evaluate-cand-66-sanitized-probe-1555-759d0538.md . Authenticated Holocene gallery association remains **unverified** (catalog request returned HTTP 307). No new live publication was made during repair.

## Next executable action

Candybar-PM should determine and record the authoritative project identity and handling for unbound migrated jobs, including exact validation/mapping across registered project names and artifact slugs. Then, in the **existing Candybar worktree**, use that disposition to scope the next implementation and positive actual-entrypoint regressions for unbound, conflicting, ambiguous and normalization-changing identities; rerun checks and return the exact new commit to the same independent reviewer. Preserve both worktrees and the artifacts candidate until policy and migration coordination are resolved. Do not treat branch preservation as review acceptance or deployment authority.
