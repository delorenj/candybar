# Owning-PM observation and handback

This is read-only discovery, not an implementation or board-mutation turn.
Automatic protected state/label/comment writes are disabled; --apply always refuses.
PX-34 provides a real capability/refusal API, not CAS, idempotency or lease fencing.
Never fall back to ordinary Pilot move/edit/comment after refusal. No refusal comment.

The snapshot outranks old roadmaps. It is not request authorization or proof of
idle workers, resolved dependencies, an answered question, or eligibility. Missing
sources remain unavailable. All native comments (including [pm] prefixes) are kept:
a marker is not an actor/receipt. Quiet or unavailable snapshots produce no writes.

Hand this bounded observation to the exact owning PM. They may separately accept
or reject an AUTHORIZED request after reading its request authority, restrictions,
acceptance criteria, dependency relations, file collisions and current launch cut.
For hold rechecks preserve the original question/hold until its answer/dependency
is evidenced; agent:failed needs diagnosis and recovery, not a blind label removal.
Human tickets get NO writes, including comments. Busy/queued/detached liveness is
unknown here: no new turn may be inferred safe from this report.

Continuous replenishment is independent of held work: two held tickets consume
zero implementation slots. Inspect prioritized independent Backlog without waiting
for owner answers. Acceptance and Todo triage are distinct; only Krebs starts
implementation up to the scope cap. Never claim, alter agent:working, or dispatch.
List exact exclusions, not 'nothing eligible' from a partial/unknown read. When
page.next_offset is non-null, invoke a bounded later observation with --offset;
no automatic fairness or full-queue eligibility is claimed by this window.

Use develop/launch/polish/live from the canonical mode reader. Launch cut and
scope restrictions remain binding. This path does not classify or modify the
launch writer (FLUME-122). No other clock, schedule or direct command publication
is installed here. Repeated or concurrent reads are harmless; local observations
are neither durable dispositions nor authorization for later stale writes.
