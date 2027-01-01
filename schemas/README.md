# schemas

Draft JSON schemas for the `bloodbank.cron.*` vocabulary (Story 1.2, AD-3).

`cron/` holds verbatim copies of the canonical schemas registered in the
bloodbank repo at `schemas/bloodbank/cron/` (domain registration:
`bloodbank/docs/event-naming.md`, bloodbank commit `f6b992d`; metering fields added in `0f9992c`, story 3.1; optional `timezone` on `candybar.created` in `1d858f2`, story 7.1; optional `enabled` on `candybar.created` in `a358079`, story 7.5; the steward command `candybar.steward` and the `steward_task.*` lifecycle in `38633e9`, steward-contract.md). The bloodbank
tree is canonical; these drafts exist so this repo is self-describing. Keep
them byte-identical to the canonical set — a schema change means a new
canonical revision in bloodbank first, then a refresh here.

## CAND-51 canonical mirror

The approved mirror root is this `schemas/` directory. The new governed
documents and their unchanged shared dependencies are copied byte-for-byte
from landed Bloodbank `e03ab5c95b6ffe6c9b4f588c608a627d4ceeee4d`:

```text
bloodbank/cron/candybar.created.json
bloodbank/cron/candybar.deleted.json
_common/cloudevent_base.v1.json
_common/types.v1.json
```

Their relative references remain exact; do not flatten them into `cron/` or
invent `.v2.json` siblings. The legacy flat `cron/candybar.created.json`
remains the unchanged closed v1 document; `cron/candybar.updated.json` is
unchanged (SHA256 `2fb2432a1fcd8d07ea2774e3cb77b36786d0b6e0d8a5d94f2d2943302aa7c6cd`).

`tests/test_finite_schemas.py` resolves the shared references locally without
network retrieval and proves v1/v2 handle coupling and the preserved v1
payload schema. JSON Schema shape checks do not establish calendar dates,
equivalent minute uniqueness, real IANA zones or ordering identity.
`src/candybar/events/finite_contract.py` carries the canonical
`assert_cron_invariants` body; parsing and NATS publication enforce it.
Producer past/DST/claim/settlement policy lives separately in
`schedules.py` and `registry/finite.py`, not in the wire validator.
