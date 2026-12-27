# Source and activation plan

## Measured opportunity, not a historical rewrite

Window: 2026-12-25T11:00:00Z inclusive to 2026-12-26T11:00:00Z exclusive. Read-only indexed Candystore aggregation reproduced **44,763** unresolved Candybar-produced events. Exact UUID joins to current supported Candybar definitions and the PJangler registry were observed at 2026-12-27T01:43:14Z.

| Current authoritative join category | Event volume |
| --- | ---: |
| Exactly one project tag naming an exact canonical registry ID | 10,843 |
| Project tag not an exact canonical registry ID | 8,428 |
| Registered job without a project tag | 24,054 |
| Intrinsically projectless scheduler ticks | 1,438 |
| Total | 44,763 |

The first category contains **10,818 invoked/completed/failed events**: 5,409 invoked, 5,102 completed and 307 failed. The other 25 are skipped/created/updated, outside this first three-type carriage slice. First-slice opportunity is **24.17% of Candybar's bucket**, **13.22% of all 81,824 unresolved events**. At the same event mix, future unknown volume would drop to 71,006/99,823 (71.13% versus 81.97%). This is a benchmark, not a forecast or verified reduction. Current bindings do not prove event-time historical ownership. No historical rows changed.

Metadata-only selected UUID readbacks establish `project:hailmary`, `project:genesis` and `project:mobile-deploy-hub` on three actual definitions. Their IDs, counts, exact readbacks, aggregate SQL and observation times are retained in the private coordination checkpoint. No job-name or runner/target inference was used. Noncanonical examples include `bloodbank`, `33GOD`, `green-in-between` and `delonet-n8n-workflows`; their spelling is not canonical identity proof. Do not count these as attributable yet. No project tag does not prove projectless: that category remains unresolved unless an owner-supported explicit global classification exists.

## Existing seam

- `README.md:138-151`, `src/candybar/project.py:136-145`, `registry/models.py:51-80`: registry job ownership is `project:<repo-name>` in `candybars.tags`. The existing first-tag helper is insufficient for ambiguous attribution; reject conflicting tags.
- PJangler owns project identity (`../features.toml`); its supported service returns `/v1/registry`, and `pjangler/src/project/registryClient.ts:74-89` defines canonical manifest identity. Consume that owner contract; do not create a second alias authority.
- `events/envelope.py:145-157,187-207`, `events/builders.py:141+`, `executor/worker.py:181-240,521-551,684-708`: invocation identity has no project field; invoked publication and terminal reconstruction omit it. Invoked is currently published before the durable claim, making replay-consistent capture a real design constraint.
- `registry/store.py:116-154`, `dispatcher/worker.py:65-102`, `api/app.py:971-990`: scheduled/manual paths carry job/invocation identity, not origin project.
- Bloodbank `schemas/bloodbank/cron/candybar.{invoked,completed,failed}.json` have closed payloads. Declare optional `data.project` there before emission, with matching Candybar typed models/builders and schema copies. Use existing types; no invented event.
- Candystore `candystore/query.py:71-106` already resolves `data.project` only against canonical registered IDs; `data.project_id` is not consumed. Its directory/repo precedence must not substitute execution identity for origin. Do not inject a workdir to make attribution appear to work.
- Steward `profile.project` can be inferred by Jev and is not authoritative job-origin registration.

## Smallest implementation slice

1. From a registered Candybar UUID, read its explicit project ownership and validate exactly one exact canonical ID against the supported PJangler contract. Produce known or unknown without name/target/cwd fallback. Reuse an owner-supported existing identity client where available; do not independently rederive registry identities.
2. Carry the optional canonical string as `data.project` through current lifecycle models/builders. Keep target identity separate and unchanged.
3. Durably capture known **or unknown** once before publishing any attribution-bearing lifecycle fact; retain it for terminal reconstruction, abandoned paths and redelivery. An additive nullable invocation snapshot plus an explicit captured/legacy distinction is a candidate, not a prescribed migration. Preserve claim-before-spawn and do not move a bus failure into duplicate execution. Legacy rows must not gain guessed current ownership.
4. Coordinate the small additive canonical schema change with Bloodbank and verify projection with Candystore. Local preparation does not wait for broad contract approval or I-19; canonical schema compatibility is required before new-field emission.
5. Ticks stay projectless. Candystore owns an explicit exact-type projectless reporting distinction, not a fabricated project assignment; untagged jobs remain unknown. The read-side change preserves raw bytes and is independently owned, not permission for historical backfill.

## Required regression matrix

- Project-bound scheduled/manual/misfire invocations; invoked, success/failure terminal, abandoned path all share origin.
- Global/untagged job and scheduler tick remain without fabricated project; an explicit global decision is distinct from missing binding.
- Deleted/unregistered project or job, stale/wrong alias and multiple project tags remain unknown. Name reuse never aliases an old UUID.
- Registry unavailable, malformed and timeout: attribution unknown, execution preserved.
- Tempting job name, target agent/project and runner cwd must not populate origin.
- Binding changed/deleted after capture; first publication failure, crash boundaries, terminal publication failure and redelivery retain both known and unknown snapshot, stable event IDs and one execution.
- Old commands/rows and mixed-version rollout remain compatible. Validate positive/negative envelopes against canonical schemas and exact Candystore resolution; preserve existing execution/deduplication tests.

Run focused tests, full `uv run pytest -q`, `uv run ruff check .`, required disposable PostgreSQL/NATS integration where touched, independent spec review followed by independent quality review. Checks in this investigation were read-only measurement/source tracing and doctor, not implementation tests.

## Delivery and activation

Candybar PM owns acceptance and activation coordination; Krebs selects the implementation worker. Bloodbank PM owns canonical schemas. Candystore PM owns projection/reporting acceptance. Do not ask again for ordinary reviewed-source landing permission. Check current path ownership before executor/registry/Alembic work; CAND-34 and CAND-36 are held acceptance work, CAND-51 is separately blocked finite/delete work, not a reason to rebuild or reparent them.

After source gates and independent review, the authorized release worker uses `deploy/README.md:281-299`: same-revision container build/migration first, then matching host roles. Investigating does not authorize executing that rollout now. Respect actual scoped restrictions/tool refusals without inventing an operator sign-off ritual.

Prove a natural existing project-bound job's invocation and terminal (no side-effecting manual run merely for proof), fetch exact stored raw facts by ID, verify canonical project/read-side result, and show ticks explicitly projectless while unsupported identities remain unknown. Record deployed revision and activation time separately from source landing. Use existing event-driven completion callbacks; add no clock or routine notification.

## Investigation checks and remaining ownership

The read-only SQL used a fixed indexed time range, `BEGIN READ ONLY`, 5-second statement timeout, metadata aggregation only and rollback. Supported API reads returned 427 definitions and 62 PJangler projects. Three selected UUID definition readbacks confirmed stored ownership tags; no schedules, runners, services or historical events were changed.

`uv run candybar doctor --repo . --live --json` exited **2 / unknown**. Repository check passes; machine findings retain `update-notifier-download.timer` and `update-notifier-motd.timer` bypasses plus unowned external Hermes rows for Arnold Communications and Earshot. Infra/OS and respective agent owners classify these; this ticket must not auto-disable them or silence policy. Remote hosts, other private crontabs and n8n were not audited.
