# CAND-50 independent-review checkpoint — 2026-11-29

This checkpoint preserves the ordinary-work branch without claiming completion.

## Candidate

- Branch: [`cand-50-current-proof`](https://github.com/delorenj/candybar/tree/cand-50-current-proof)
- Previous independently reviewed candidate: [`b904dacde4897fb805020588761dd0846f5ba04b`](https://github.com/delorenj/candybar/commit/b904dacde4897fb805020588761dd0846f5ba04b)
- Worktree: `/home/delorenj/code/33GOD/candybar/.worktrees/cand-50-current-proof`
- Current checkpoint commit: recorded in the parent handoff after this file is committed and the origin ref is verified.
- No push to `main`, merge, landing, board write or live runtime mutation is authorized by this checkpoint.

## Independent review record

Independent review of `b904dacde4897fb805020588761dd0846f5ba04b` returned **SPEC HOLD**, found no introduced application regression, and did not block branch preservation. The review found evidence defects only:

1. Inventory counts in the live-audit document did not match the hashed raw inventory.
2. Ubuntu package provenance was incorrectly treated as proof of the responsible host operator.
3. AC rows 4, 5 and 7 were misnumbered against the live ticket.
4. AC1 needed an explicit HOLD and AC3 needed isolated-only wording, not live transport acceptance.
5. `git diff --check a7df8af17f65735c36bd22376fafc7a82569f92a HEAD` found trailing whitespace in the evidence document.

Those defects are corrected in this branch. Spec remains **HOLD** pending an owner answer on watchdog Telegram preservation versus the committed local-only runtime. Quality evidence is corrected and pending re-review.

## Owned paths

- `deploy/migration/ledger.yaml`
- `tests/test_cand50_repairs.py`
- `tests/test_scheduling_policy.py`
- `_bmad-output/implementation-artifacts/cand-50-current-evidence.md`
- `_bmad-output/implementation-artifacts/cand-50-live-runtime-audit-20261129.md`
- `_bmad-output/implementation-artifacts/cand-50-review-checkpoint-20261129.md`

## Actual checks retained

- Full `heavy uv run pytest -q -rs`: **2198 passed, 80 skipped** in 97.75s.
- Focused `uv run pytest -q tests/test_cand50_repairs.py tests/test_scheduling_policy.py tests/test_policy_local_only.py`: **66 passed**.
- Prior focused transition/drift/policy run: **77 passed**.
- Targeted ruff on the changed test files: **pass**.
- Whole-repo ruff: **103 pre-existing findings** on both untouched main and candidate; normalized comparison found **no added and no removed findings**.
- Exact checked-in CI scheduling-policy shell block: **exit 0**.
- `bash scripts/check-watchdog-not-a-candybar.sh`: **pass**.
- `bash scripts/check-deploy-hygiene.sh`: **pass**.
- `uv run candybar doctor --repo . --json`: **exit 0**.
- `uv run candybar doctor --repo . --live --json`: **exit 2**; two violations and one unknown remain classified below.
- Exact post-commit `git diff --check a7df8af17f65735c36bd22376fafc7a82569f92a HEAD`: reported in the parent handoff for the final checkpoint commit.

## Live audit blockers and owners

- **CAND-50 owner/operator:** resolve AC1's preserved-Telegram wording against the later committed local-only runtime. Next action after the answer: review the current branch, then let the worker perform ordinary authorized landing if reviews accept. Never auto-restore transport.
- **Unresolved host owner:** decide the disposition of `systemd:system:update-notifier-download.timer` and `systemd:system:update-notifier-motd.timer`. Package provenance identifies the Ubuntu package, not the responsible host operator; no CAND-50 exemption or disable is allowed.
- **Earshot parent:** resolve `hermes:earshot-pm:b0a35860840f`, whose only Candybar owner row `01a1ec4a-b700-7289-9bfe-74eb9ae67d6c` is paused/disabled. CAND-50 must not resume it.
- **Parent:** obtain independent spec re-review and independent code-quality re-review before acceptance or landing.
