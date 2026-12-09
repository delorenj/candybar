---
title: '33GOD-177 weekly triage reporting'
type: 'feature'
created: '2026-12-09'
status: 'in-progress'
route: 'oneshot'
review_loop_iteration: 0
context: []
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

Provide one deterministic, replayable UTC half-open trailing-week triage aggregate for sized and existing triage without dropping fleet coverage. Deduplicate representations using run/session identity, never ticket identity. Report measured token totals, run counts and means, sized contribution and explicit missing/partial usage; document precedence, denominators, differing metrics and CAND-63 report ownership. Test boundaries, repeatability, duplicates and incomplete usage. Do not change the collector's existing daily contract, producer, scheduler, runtime or 33GOD-175.

</frozen-after-approval>

## Implementation Notes

- Worktree-only source and tests; parent owns independent review and integration.
