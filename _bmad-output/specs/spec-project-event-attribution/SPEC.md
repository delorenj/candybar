---
id: SPEC-project-event-attribution
companions:
  - source-and-activation.md
sources: []
---

# Registered job origin in scheduler events

## Why

Fix Candybar attribution for every authoritatively project-bound job, not one named job. In the fixed Dec 25–26 audit window, Candybar contributed 44,763 unresolved events. Registration ownership exists for a measured subset but is absent from invocation lifecycle envelopes; scheduler ticks are genuinely projectless. The report must not confuse these cases.

## Capabilities

- **CAP-1**
  - **intent:** Consumers can identify the registered origin project of a project-bound job independently of its execution target.
  - **success:** A validated registration produces the same canonical project on invoked, successful/failed terminal, abandoned and redelivered lifecycle facts; unknown stays unknown throughout that invocation.
- **CAP-2**
  - **intent:** Consumers can distinguish intrinsically projectless scheduling activity from missing job attribution.
  - **success:** Scheduler ticks remain without a project and are explicitly reported as projectless, while unbound, deleted, unsupported and ambiguous job identities remain unresolved rather than being filed under a global project.

## Constraints

- Use current Candybar registration, PJangler identity, Bloodbank schemas and Candystore projection contracts. First source slice admits exactly one `project:<id>` tag whose ID exactly matches the canonical registry. Unsupported aliases are not normalized or guessed.
- Snapshot attribution, including unknown, durably once per invocation; preserve effectively-once execution, claim-before-spawn, stable event IDs and replay identity. Binding changes must not change an existing invocation's facts.
- Attribution capture fails open. Registry failure, timeout or malformed identity cannot block execution or relax existing execution/bus guarantees.
- Origin is not the job name, runner workdir, target agent, steward classification or execution project. Do not assign all scheduler activity to Candybar, infra or 33GOD.
- Source implementation is Krebs-owned and independently reviewed. Reviewed-source landing uses existing authority; actual tool refusals and live restrictions remain binding. No live changes are part of this PM investigation.

## Non-goals

- Historical event rewrites, blanket backfill, historical reattribution claims, I-19 lineage/reparent work or waiting for all I-19 delivery.
- Registration/schedule mutations, executor restarts for investigation, a new clock, event platform, identity resolver ownership or approval bureaucracy.
- Guessing projects for the untagged/noncanonical remainder or changing unrelated migration and runner tickets.

## Success signal

A reviewed, landed source repair covers the project-job tests and preserves projectless/unknown cases. Later documented activation yields a naturally scheduled project-bound invocation and terminal whose exact IDs project correctly in Candystore, plus an explicit tick-projectless read-side result. Measure fresh eligible coverage separately from the historical benchmark; neither source landing nor a dispatch receipt establishes live reduction.
