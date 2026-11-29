# deploy/watchdog — the off-candybar self-watchdog (AD-22, Story 7.6)

A `systemd --user` timer that watches candybar from OUTSIDE candybar. A
scheduler must never be its own watchdog, so this unit pair is never
registered as a candybar — `scripts/check-watchdog-not-a-candybar.sh` fails CI
if it ever is.

Every 2 minutes `candybar-watchdog.sh` checks:

1. `https://candybar.delo.sh/healthz` answers 200 — the whole edge path plus
   the heartbeat/dispatcher/api container.
2. The every-minute canary candybar `watchdog-canary` (manifest in
   `deploy/smoke/watchdog-canary/`) has a latest invocation whose `startedAt`
   is at most 180 seconds old and whose result is success or still pending.
   A wedged pending row ages out even without `finishedAt`. Both API response
   bodies must parse completely with the expected shape; a failed transport,
   malformed response or missing/unparseable start time fails closed.
   Actual scheduled terminal success is verified separately for acceptance.
   See the Story 7.6 evidence for reconciliation with frozen "finished within
   3 minutes" intent.
3. `candybar-executor.service` is active — the host executor (AD-17).

Paging (via `~/.local/bin/ntfy-alert`): one send attempt on the OK→FAIL
transition naming the failing checks, and one on recovery. No re-page while
an outage persists; state lives in `~/.local/state/candybar-watchdog/`.
A send failure is logged and still exits 0; it does not retry until another
transition. State changes and captured sender calls are not delivery receipts.
The script never restarts anything — page-only.

Ok-stamp: on full success the script touches
`~/.local/state/candybar-watchdog/ok`. infra-doctor's `file_age` probe
`candybar-watchdog-alive` (delorenj/infra `infra-doctor/config/probes.yaml`,
600s) fails when the stamp goes stale, so a stopped watchdog timer cannot go
unnoticed — the watchdog has a watchdog.

| file | role |
|---|---|
| `candybar-watchdog.sh` | the three checks, transition paging, ok-stamp |
| `candybar-watchdog.service` | oneshot running the script |
| `candybar-watchdog.timer` | `OnCalendar=*:0/2`, `Persistent=true` |
| `install.sh` | idempotent link + enable + start |

Install: `deploy/watchdog/install.sh`. Remove:
`systemctl --user disable --now candybar-watchdog.timer` and delete the
infra-doctor probe (or it will page about the stale stamp, correctly).

A disruptive simulated-outage drill needs separate authorization. The
historical procedure stopped `candybar-executor.service`, observed the next
watchdog fire (one DOWN attempt, previous stamp mtime unchanged), restored
the executor, then observed one recovery attempt and a fresh stamp. Do not
repeat it merely to refresh evidence; capture subscriber arrival separately
if delivery proof is required.

The AD-22 source gate uses the production loader to check effective names
in legacy `candybar.toml`, hidden `.candybar.toml` aggregates and
`.candybars/*.candybar.toml` (including filename-inferred names), plus JSON
registration names. Run `uv sync --frozen` before
`bash scripts/check-watchdog-not-a-candybar.sh`; CI already syncs the pinned
Python environment first. `rg` enumerates hidden/unignored files; scan,
parse and loader errors fail rather than pass vacuously. Committed inert
`.fixture` examples are materialized privately by `tests/test_watchdog_gate.py`.

## macOS: no watchdog (AD-22, W5-1)

Operator decision 2026-11-12: the Mac peer install ships **no** watchdog. This
directory is a `systemd --user` timer and is Linux-only; nothing here is
installed on macOS, and no launchd `StartInterval`/`StartCalendarInterval`
equivalent may be added (that would be a second clock, and the Darwin
`doctor --live` collector flags it). This is a recorded decision, not an
exception: `deploy/scheduling-policy.json` carries no `launchd:` entry. See
[`deploy/mac/README.md`](../mac/README.md#ad-22-no-watchdog-on-the-mac).
