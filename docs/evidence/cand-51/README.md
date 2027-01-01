# CAND-51 review evidence

These are byte-for-byte copies of independent reviewer reports and scratch probes,
preserved at the unfinished checkpoint. Probe files use a `.py.txt` suffix so
they are evidence, not collected tests. To rerun one in an explicitly disposable
environment, copy it to `$TMPDIR` with a `.py` suffix and use the report's command;
the original probes hard-code the existing worktree's `tests` path and require the
fixture's guarded loopback `candybar_test` database. Never use a live database.

| Evidence | Reviewed candidate | Result and scope |
| --- | --- | --- |
| `cand51-spec-review-final.md` | `f7a93e4cf60f0fc3c01df9347538fedf758e177e` | BLOCKED; two source defects reproduced. |
| `cand51-spec-review-recheck.md` | `4e7046fac944de51a23542a48e9281ca59dc0d5e` | Bounded source pass; superseded for the current candidate by the delta block. |
| `cand51_recheck_terminal_fact.py.txt`, `cand51_recheck_cron_switch.py.txt` | `4e7046fac944de51a23542a48e9281ca59dc0d5e` | Adapted positive probes: 2 passed, as recorded in the recheck; injected adapters. |
| `cand51-quality-review.md`, `cand51_quality_claim_late.py.txt` | `4e7046fac944de51a23542a48e9281ca59dc0d5e` | BLOCK_SOURCE_QUALITY; probe exit 0 asserts the incorrect late effect, not acceptance. |
| `cand51-spec-delta.md`, `cand51_delta_postfence_probe.py.txt` | `da095f9a1525ad89994aced42fd86cde7b2c2b08` | BLOCK_SOURCE_SPEC; probe exit 0 asserts the incorrect post-fence late effect, not acceptance. |

Reports preserve observed ephemeral loopback ports and commands for historical
attribution. Those ports are not instructions to connect to an existing service.
The archived probes and reports are not substitutes for a positive regression or
independent recheck of the eventual new candidate.
