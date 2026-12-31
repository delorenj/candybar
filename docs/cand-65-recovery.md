# CAND-65: restore scheduled execution

Fix the shared executor for every enabled Candybar job, including the three enabled Crank sessions; preserve every operator disable (`belsky-doctrine`).

## Observed failure

On 2026-12-30 at 15:05:59 UTC the host executor stopped consuming: its cached expected schema was 0010, while the live registry had been migrated to 0011. The container also lacks 0011. The every-minute smoke job stopped at 15:05 UTC. Process-active and API health alone are not execution health.

At 2026-12-31 approximately 02:20 UTC the executor durable had over 11,000 pending commands and zero acknowledgement-pending commands. The old executor had no observed children. A read-only registry query found four unresolved claims: two legacy rows (gib-house-bot and mobile-deploy-hub-catchup, dated December 12) and two captured `itest-claim-*` rows dated December 30. None belongs to an enabled Crank session. Preserve these rows and their uncertainty; do not infer their outcomes or rerun them.

## Bounded recovery

1. Keep schema 0011, all history, all registration choices, and the schema guard. Do not downgrade/stamp the database or deploy the failed CAND-64 recovery branch.
2. Repair current executor conservatively: a durable pending claim may resume only through its atomic pending-to-started spawn fence; never respawn or abandon a started/legacy claim on redelivery. Block another fresh execution of that same job while a claim made by the running executor remains unresolved. Claims from a previous executor stay unknown but do not block the next fire (one executor runs at a time and systemd reaps its processes on stop). Keep terminal replay, retry the current process's observed terminal result without respawn, and preserve fresh-job execution. Serialize fresh admission on the registration row, not on a connection-liveness assumption.
3. Test in disposable services, independently review the candidate, land and push it. CAND-64's complete cross-executor recovery and attribution acceptance remain open, not silently waived by this incident fix.
4. Refresh live identity, unresolved claims and child inventory immediately before stopping the already-fenced old executor. Prove it exited before starting a schema-compatible executor. Refresh the control-plane image from the reviewed source through its documented deployment path.
5. Let existing schedules resume. Preserve existing stale-command/coalescing/disabled checks; do not purge the command queue or manufacture successful invocations.
6. Verify a natural smoke terminal success and the enabled Crank bindings' actual fire logs. Compare registration enable/archive settings against the captured baseline. Record any unresolved jobs separately.

## Acceptance

- Natural scheduled execution is current again, including actual outcomes for enabled Crank sessions.
- Operator-disabled projects remain disabled; old crank-beat remains archived.
- Unfinished legacy/captured claims are retained without guessed failure, retry or duplicate spawn.
- Focused executor/registry tests and independent correctness review pass; report broader failures honestly.
- No schema-guard bypass, live database downgrade, new clock, queue purge or activation of the held CAND-64 candidate.
