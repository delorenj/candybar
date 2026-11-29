# CAND-50 live runtime audit — 2026-11-29

This is a bounded, read-only reconciliation of CAND-50 against the live host. It does not mutate any timer, job, registration, detector state, route, service, inventory or schedule. Raw captures stay in the operator profile scratch, not in the repository:

`~/.hermes/profiles/candybar-pm/cache/scratch/cand50-current-20261129/`

## Live host verdict

**Audit is not clean.** `uv run candybar doctor --repo . --live --json` exited **2** at `2026-11-29T03:58:36Z`. Repo checks pass; machine inventory is unknown because two known-owner timer violations and one external Hermes ownership question remain unresolved.

### Violations — keep visible; no mutation made

| identity | owner | finding | executable next action |
|---|---|---|---|
| `systemd:system:update-notifier-download.timer` | Canonical Ubuntu package manager | Enabled and active, absent from `deploy/scheduling-policy.json`. | Package/system owner must either add an exact owner-approved exception or retire the timer. CAND-50 worker cannot disable it. |
| `systemd:system:update-notifier-motd.timer` | Canonical Ubuntu package manager | Enabled and active, absent from `deploy/scheduling-policy.json`. | Same owner decision as `update-notifier-download.timer`; do not treat a package default as self-approved. |

### Unknown — fail closed

| identity | observed ownership | executable next action |
|---|---|---|
| `hermes:earshot-pm:b0a35860840f` | Enabled external Hermes job; live Candybar row `01a1ec4a-b700-7289-9bfe-74eb9ae67d6c` (`earshot-pm-launch-pass`) is **paused/disabled**. | Earshot parent must either resume/link that exact Candybar row after its own review or retire the external job. CAND-50 must not resume it. |

## Inventory counts

Identity-only inventory snapshot: registry **81**, Hermes **11**, user timers **54**, system timers **26**, user crontabs **11**, `/etc` crontabs **3**. No credentials or runtime dumps were committed.

## AD-22

`candybar-watchdog.timer` remains active/enabled independently. Repo doctor reports it as the exact approved AD-22 exception. It is not a crank-watchdog clock and grants no exception to crank-watchdog.

## Live crank-watchdog status

- Registration `01a186c1-110c-768e-9407-a1a2abe2105b`, direct `exec`, enabled, UTC `*/15 * * * *`.
- Runner uses `--local-only`; the live manifest contains no `--profile` or `--target`.
- Recent scheduled invocation `6ed4840b-857a-57b3-b2a4-ab8f5d3f4f37`, `tick:29932065`, completed exit 0 with token spend 0 at `2026-11-29T03:45:03.777730Z`.
- Local transition receipt says `delivery=local`, `message=recorded locally; no transport`; state matches the local report and no pending outbox exists.
- Legacy Hermes job `061c4dbedc1c` remains disabled, paused, `scheduler=external`, no-agent, and local delivery.

## Conflict to reconcile in review

The live ticket's AC1 still asks to preserve the old Telegram destination. The committed runtime was later changed by `352f845de87ff811d510685dc834ae1a247694d9` to local-only reporting, and the live ledger/manifest now intentionally have no operator transport. This worker did not restore Telegram. Parent/reviewer must reconcile the ticket wording with the later local-only boundary before calling every AC pass.
