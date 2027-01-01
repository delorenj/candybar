# candybar

Event-driven cron framework for the 33GOD pipeline. One clock — the heartbeat
publisher — emits minute ticks onto Bloodbank (`bloodbank.cron.tick.fired`);
every downstream behavior (schedule evaluation, dispatch, execution,
accounting, live-view updates) is a consumer of bus facts and commands. No
crontab, no private timers, no scheduler libraries that own clocks.

**Candybar is the single clock for all recurring work on this host.** Do not
add a crontab entry, a new systemd `.timer`, a Hermes recurring job, an n8n
Schedule Trigger or a private sleep/poll loop; register a candybar instead.
Execution can still be a `.service`, an external-pinned Hermes job, an n8n
webhook or any exec argv. See [`AGENTS.md`](AGENTS.md) for the operator
rules and [Doctor](#doctor-scheduling-policy-lint) for the audit.

Roles live in one Python asyncio deployable (heartbeat, dispatcher, executor,
api), selected by CLI role flag; the Postgres registry is the sole inventory
and the daemon its only writer.

## Layout

```text
src/candybar/        # the one deployable (roles: heartbeat, dispatcher, executor, api, cli, events, registry)
sdks/python/         # candybar-sdk (pip)     — Story 4.1 (done)
sdks/node/           # candybar-sdk (npm)     — Story 4.2
sdks/rust/           # candybar-sdk (crate)   — Story 4.3 (done)
deploy/              # container + Traefik labels, alembic env — Story 1.9
schemas/             # draft JSON schemas to PR into bloodbank/schemas/ — Story 1.2
```

## Develop

```bash
mise install          # toolchain (python)
uv sync               # install the pinned stack
uv run pytest -q      # tests
uv run ruff check .   # lint
uv run candybar --help
```

CI runs ruff + pytest on GitHub-hosted runners on every push to `main`,
plus the heartbeat JetStream integration tests against a pinned nats-server,
the registry integration tests against a pinned postgres:17-alpine, and the
documented PromQL under promtool (pinned prom/prometheus:v3.5.0).

## Registry (Postgres, AD-10)

The registry lives in the `candybar` database on the shared homelab Postgres;
the daemon is its sole writer and all DB access is in `src/candybar/registry/`
(enforced by a guard test). Migrations are alembic, run from the repo root:

```bash
export DATABASE_URL=postgresql://candybar:<password>@localhost:5432/candybar
uv run alembic -c deploy/alembic.ini upgrade head
```

The role password lives in DeLoSecrets (`op://DeLoSecrets/Candybar Postgres Role/password`).
Live-PG tests: `CANDYBAR_TEST_PG=1 DATABASE_URL=... uv run pytest tests/test_registry_integration.py`.

## Register a candybar

For a job that lives in a repo, prefer a project candybar
([below](#project-candybars-epic-8)): `candybar create` writes it and
`candybar register` in the repo syncs it. The original form, still fully
supported, is a directory with a `candybar.toml` manifest (AD-8):

```toml
[candybar]
name = "my-job"            # unique lowercase slug
description = "what it does"
tags = ["team-x"]
schedule = "*/5 * * * *"   # standard 5-field cron, read as wall time in `timezone`
timezone = "UTC"           # optional IANA zone, e.g. "America/New_York" (default "UTC")
entrypoint = "./run.sh"    # resolved against the manifest dir; must exist
noise = false              # optional
```

```bash
uv run candybar daemon --roles api   # serves POST /candybars on 127.0.0.1:8700
uv run candybar register ./my-job    # -> 201 + row + bloodbank.cron.candybar.created
```

`register` is **create-only**: it never updates. To change an existing
candybar use `candybar edit` (schedule, timezone, name, description, tags,
noise) or `PATCH /candybars/<id>` (the runner). The `[candybar.runner]` table
form is preferred over `entrypoint` for scripts, because the API validates an
`entrypoint` file against its own filesystem.

Where manifests live: a job's own repo (committed next to its source), or for
migrated jobs `deploy/migration/manifests/<name>/candybar.toml`. Canaries are
`deploy/smoke/*/`, and the policy-drift job is `deploy/policy/candybar.toml`.
Some older registrations have their definition of record only in
`deploy/migration/ledger.yaml`'s `candybar:` block.

Invalid cron/name/timezone → `application/problem+json` (422); duplicate name → 409;
bus down → 503 and no row. API bind: `CANDYBAR_API_HOST`/`CANDYBAR_API_PORT`;
CLI target: `CANDYBAR_API_URL`.

### Finite date lists and physical deletion (CAND-51 candidate)

A definition has exactly one schedule variant: the existing five-field
`schedule`, or a nonempty `dates` list of exact local wall-clock minutes.
For example, a plain manifest can contain:

```toml
[candybar]
name = "three-checks"
dates = ["2099-01-01T09:00", "2099-01-02T09:00", "2099-01-03T09:00"]
timezone = "America/New_York"
enabled = false
[candybar.runner]
kind = "exec"
argv = ["/bin/true"]
```

The distant dates are documentation, not a live registration. Choose actual
future minutes when creating a job. Dates accept `YYYY-MM-DDTHH:MM` or
`YYYY-MM-DDTHH:MM:00`, never offsets, `Z`, fractions, or nonzero seconds.
The whole registration is rejected if any date is past, duplicated (including
equivalent spellings), nonexistent in its IANA zone, or ambiguous at a DST
fold. UTC fire times are shared by dispatch, backlog handling, skips, schedule
window/next, stream rows and CLI display; no cron expression is synthesized.
Recurring cron retains its existing Vixie DST and catch-up behavior.

```bash
candybar create --no-tui --name three-checks --timezone America/New_York \
  --date 2099-01-01T09:00 --date 2099-01-02T09:00 --date 2099-01-03T09:00 \
  --exec /bin/true --disabled --print
candybar edit three-checks --date 2099-01-04T09:00 --date 2099-01-05T09:00
candybar delete three-checks
candybar history <deleted-uuid>
```

The wizard remains cron-oriented; repeated `--date` is supported in
`create --no-tui` and `edit`. POST/PATCH accept the same `dates` array.
A supplied schedule variant replaces the other atomically; both variants or
explicit null are invalid. Omission preserves the variant. Claimed/settled
finite dates survive edits, and timezone changes are refused after a claim.
Historical occurrences survive switching back to cron. A manual run never
consumes a finite date.

Finite jobs **never run late**: elapsed, unclaimed dates are durably settled
as missed on ordinary tick recovery. Pausing retains the definition and its
unconsumed dates; resume durably settles elapsed dates, and the next ordinary
scheduler tick re-evaluates exhaustion.
Publication, elapsed time and a running invocation are not completion. Only
every listed occurrence's durable terminal disposition (success, failure,
skip or overlap), plus no accepted/claimed invocation or active steward task,
makes an enabled finite definition eligible for automatic deletion.

`DELETE /candybars/{uuid}` physically removes an idle definition: 204 on
success and a repeated known-deleted UUID, 404 for a never-known UUID, 409
while accepted/claimed invocations or queued/running steward tasks exist.
There is no force/cancel option. Archive/unarchive remain separate and
reversible. A reused name gets a fresh UUID; invocation lookup and history by
the deleted UUID remain available under existing retention.

Migration `0012` adds retained `candybar_records`, durable
`candybar_occurrences`, accepted invocation reservations, and a bounded
deletion outbox. Identity-row locks serialize edits, claims, settlement and
deletion. History-bearing FKs no longer cascade from the active definition.
Active removal, tombstone and a stable-ID deletion envelope commit together;
only then is the envelope published. The API attempts delivery and ordinary
dispatcher ticks retry pending outbox entries. PubAck followed by a local
commit failure can duplicate delivery with the **same envelope ID**:
at least once, not exactly once. No new timer or worker clock is added.
Downgrade refuses to discard finite/retained history or pending work.

Canonical governance is Bloodbank `e03ab5c95b6ffe6c9b4f588c608a627d4ceeee4d`:
created cron v1 is unchanged, created finite-only v2 has exact v2 handles,
and `bloodbank.cron.candybar.deleted` v1 carries explicit nullable
`last_invocation_id`. The semantic validator is enforced on parse and before
NATS transport. See `schemas/README.md` for the canonical mirror layout.
SSE emits `definition.deleted` with `candybarId`, `definition: null`, and
`rows: []`; consumers remove that UUID's definition and rows. Delayed
created/updated overlays cannot resurrect a tombstoned UUID.

This branch is an implementation candidate, not deployment or acceptance
evidence. Disposable tests are documented in `docs/handbacks/CAND-51.md`;
parent-owned independent reviews and live release proof remain separate.

## Project candybars (Epic 8)

A repo owns its candybars, the way mise owns tasks: one file each, many in
one file, or both.

```text
<repo>/.candybars/nightly-backup.candybar.toml   # one candybar per file ([candybar])
<repo>/.candybar.toml                            # many: one [candybars.<name>] table each
```

```toml
# .candybars/nightly-backup.candybar.toml (`name` defaults to the file stem)
[candybar]
schedule = "0 3 * * *"
timezone = "America/New_York"

[candybar.runner]
kind = "exec"
argv = ["./scripts/backup.sh", "--quiet"]   # relative to the repo root
```

```toml
# .candybar.toml
[candybars.digest]
description = "Nightly digest"
schedule = "30 6 * * 1-5"

[candybars.digest.runner]
kind = "n8n"
webhook = "candybar/nightly-digest"

[candybars.cache-prune]
schedule = "0 * * * *"

[candybars.cache-prune.runner]
kind = "systemd"
unit = "cache-prune.service"
```

The project is the git toplevel of the working directory; its name is the
repo's basename (a linked worktree keeps its main repo's name). Outside git
it is the nearest directory holding `.candybars/` or `.candybar.toml`. In
project files:

- relative paths (`argv[0]` or `on_failure[0]` with a slash, `workdir`,
  `entrypoint`) resolve against the repo root, without following symlinks
  (`./.venv/bin/python` stays the venv's);
- an exec runner with no `workdir` starts in the repo root;
- an `entrypoint` registers as the equivalent exec runner (the script, run
  from its own directory), because the API refuses a host path it cannot see;
- every candybar gets the `project:<name>` tag (it is added for you; a
  `project:` tag naming another project is an error). That tag is how the
  registry knows who owns what.

### Candybar desks

A candybar that owns more than one command can keep a **desk**: a folder named
after it, next to its file. The desk holds the candybar's script, the
documentation of the effort it drives, and whatever state it writes (for
example a daily log). The loader reads only `.candybars/*.candybar.toml`, so
nothing in a desk is ever registered.

```text
<repo>/.candybars/1pass-migration.candybar.toml   # the schedule and runner
<repo>/.candybars/1pass-migration/                # its desk
    README.md      # the effort, end to end: start here
    check.py       # what the runner calls (argv relative to the repo root)
    STATUS.md      # rewritten by every run
    log/           # one entry per run
```

A job that writes its desk commits and pushes only the desk's paths
(`git commit -- <desk paths>`), never the rest of the tree. The first desk is
`delorenj/infra`'s `.candybars/1pass-migration/`.

### Create one

```bash
candybar create        # TUI: basics, schedule (presets + live preview), runner, options, destination, review
candybar create --no-tui --name nightly-backup --schedule "0 3 * * *" \
    --exec "./scripts/backup.sh --quiet" --disabled          # the same, from flags (agents, scripts)
```

The wizard previews the next fire times in the chosen zone (the host's by
default), shows the exact file text and its validation result, and writes
`.candybars/<name>.candybar.toml` (or appends to `.candybar.toml` with
`--project-file`, or `--out PATH`; outside a project `./<name>.candybar.toml`).
"Write & register" (or `--register`) registers it in one go. Flag mode also
takes `--systemd UNIT`, `--hermes PROFILE:JOB_ID`, `--n8n PATH_OR_URL
[--data JSON]`, `--entrypoint SCRIPT`, `--timeout`, `--on-failure`,
`--env KEY=VAL`, `--workdir`, `--tags`, `--noise` and `--print` (validate and
print, write nothing). Every file it writes is read back through the same
loader `register` uses before it lands.

### Register and list the project

```bash
candybar register              # every candybar this repo defines
candybar register --dry-run    # what would change
candybar register --update     # also PATCH drifted fields (and adopt an untagged row of the same name)
candybar register --prune      # also archive orphans: tagged with this project, defined nowhere
candybar register -n digest    # just one
candybar ls                    # this project's candybars (also `candybar list`); --global for the registry
```

All files are validated first; any error registers nothing (exit 2). Then
each candybar is registered, `unchanged`, `drifted` (rerun with `--update`),
left alone because it is archived, reported as `exists` (registered without a
project tag; `--update` adopts it) or a `conflict` (the name belongs to
another project; exit 1). `enabled` is creation-time state only: `pause` and
`resume` own it afterwards, so a sync never flips it.

`candybar ls` inside a repo lists the project's candybars with their registry
`STATE` (enabled, paused, archived, unregistered), their `COST` (see "Cost") and `SYNC` (`ok`, `new`,
`drift:<fields>`, `orphan`, `unowned`, `conflict:<project>`) and the file each
comes from; `--json` gives both the local definition and the registry row.
Outside a project, or in one with no candybars, it is the registry-wide list,
as is `--global` anywhere.

### Single-use candybars

A single-use candybar waits for one thing, alerts once, then retires itself. `scripts/single_use.py` arms it:

```bash
scripts/single_use.py arm acme-reply --say "Acme replied to your email." --schedule "*/5 7-21 * * *" -- \
  /usr/bin/python3 -I $PWD/scripts/mail_from_since.py me@example.com "$(date +%s)" someone@example.com
scripts/single_use.py cancel acme-reply
```

- **The check** is any command: exit 0 means it happened, 75 means not yet, anything else is an error. `arm` runs it
  once first and refuses a broken one. Three errors in a row send one ntfy notice, and it keeps trying.
- **The alert** is spoken by Earshot at the active seat, or on the phone's alarm channel when that seat is muted. The
  Earshot bucket is public, so keep private text out of `--say`.
- **Waking an agent**: `--wake SESSION_ID --wake-say "..."` also types those words, tagged `[crank]`, into the pane
  where that session is live, so it continues the work. The session has to stay open. If it is closed, or its box holds
  an unsent draft, the next fire tries again without repeating the alert.
- **Retiring** in this legacy helper archives the row and removes its local file. A failed alert is retried on the
  next fire. After `--days` (default 14) it retires with an ntfy note.
- The check command and wake text live in `~/.local/state/candybar/single-use/`, not in a repo or the registry. An archived row keeps
  its name, so put a date in the name.

## Automatic sync on save

**The manifest is discovered from your project or saved file—no global project
list and no per-repo host configuration.** Both project layouts and plain legacy
`candybar.toml` use the same validation/reconciliation machinery.

```bash
candybar sync                         # discover this project's manifests and sync once
candybar sync path/to/candybar.toml    # sync the saved legacy manifest
candybar sync .candybars/job.candybar.toml  # validate/sync the whole owning project
candybar sync --dry-run --json        # preview, no registry writes
candybar watch                       # native events scoped to this project, Ctrl-C to stop
```

The Neovim integration installs **once**: a `BufWritePost` hook asynchronously
calls `candybar sync <absolute-saved-file>` for Candybar TOML files, with errors
shown in the editor. Lua does not parse manifests or call the API. It works in
new repositories without enrollment. Project-entry tooling can activate a native
project-scoped watcher to cover agent, script and Git changes as well; entering a
project alone is not a substitute for watching subsequent saves.

The old host-wide `candybar-watch.service` enrollment model is retired. Explicit
`candybar watch --config PATH` remains available as a compatibility escape hatch,
not the normal workflow. No global config is read by plain `sync` or `watch`.

- Project siblings validate together; duplicate names and foreign ownership are
  refused before writes. Legacy paths remain relative to the manifest directory.
- Sync operations are serialized across editor hooks and native watchers, then
  read current files and API state; there is no second reconciliation logic.
- One watcher per watched tree: `candybar watch` takes a non-blocking flock keyed on
  the resolved tree (`$XDG_RUNTIME_DIR/candybar/watch-<key>.lock`). A second one
  (another shell's entry hook) stands by without watching or calling the API and
  takes over when the first exits. The kernel drops the lock when the holder dies.
- A watcher lives as long as the shell that started it: it exits within a few
  seconds of that shell going away, however it went. The entry hook names its shell
  in `CANDYBAR_WATCH_LAUNCHER`; without it the parent process at start counts.
- The migration ledger lock (`deploy/migration/`) is held by a watcher only around
  the single registry write of an actively migrated definition (never across
  registry reads or no-op passes); it waits up to 10s for a running `candybar
  migrate`, then reports unsynced and retries. `candybar migrate` verbs wait up to
  30s (`CANDYBAR_LEDGER_LOCK_WAIT_S` overrides) before refusing.
- Files own definition fields, not lifecycle: pause/archive/skip remain intact.
  New registrations start paused even if TOML says `enabled = true`; prove them
  and use `candybar resume <name>` explicitly.
- Removing a file never deletes or archives a job. Invalid saves leave the last
  valid registry definition intact. Successful mutations are read back.
- Legacy migration sources require exact active ledger registration IDs;
  planned/rolled-back/decommissioned entries remain excluded. The ledger is not
  rewritten on save: deliberately reconcile it before rollback/re-cutover.
- Saving authoritative manifests can replace definition edits made directly in
  Holocene/API. These integrations never commit files or push Git repositories.

## Runner kinds (Stories 7.3 and 7.4, AD-18, AD-19; n8n)

A candybar defines how the executor starts it with **exactly one** of
`entrypoint` (above: a bare executable, the `exec` default) or a `[candybar.runner]`
table. A runner names things on the host the executor runs on, so neither the
CLI nor the API checks the files it points at.

```toml
# exec: an argv in its own cgroup scope, fully metered
[candybar.runner]
kind = "exec"
argv = ["/usr/bin/restic", "backup", "--quiet"]   # absolute path or a bare command (PATH)
workdir = "/srv/vault"                            # absolute; default: the user's home
env = { RESTIC_REPOSITORY = "/mnt/backups" }      # non-secret literals only
timeout_s = 6000                                  # SIGTERM, then SIGKILL after 10s
on_failure = ["ntfy-publish", "--topic", "alerts"]
```

```toml
# systemd: start an existing user service and meter it from the unit
[candybar.runner]
kind = "systemd"
unit = "cache-prune.service"
```

```toml
# hermes: trigger a Hermes agent-mode job and wait for its durable attempt
[candybar.runner]
kind = "hermes"
profile = "33god-pm"        # hermes -p <profile>
job_id = "a1b2c3d4e5f6"     # the Hermes job id (hex), not its name
timeout_s = 3600            # default; bounds the whole wait (the CLI is killed 60s later)
```

```toml
# n8n: POST to an n8n webhook workflow and wait for its answer
[candybar.runner]
kind = "n8n"
webhook = "candybar/nightly-digest"   # -> $CANDYBAR_N8N_URL/webhook/candybar/nightly-digest
# url = "https://n8n.delo.sh/webhook-test/..."   # or a whole URL (exactly one of the two)
data = { lane = "ops" }                # optional static JSON, handed to the workflow as `data`
timeout_s = 3600                       # default; bounds the wait (the client is killed 30s later)
```

| | `exec` | `systemd` |
| --- | --- | --- |
| Starts | `argv` as a child of the executor | `systemctl --user start --wait <unit>` |
| Keeps | nothing but what you give it | the unit's `EnvironmentFile`, hardening, `TimeoutStartSec`, `OnFailure=`; only its `.timer` retires |
| Verdict | exit code, refined by the AD-8 result file | `Result` / `ExecMainStatus` of the unit |
| Memory | cgroup `memory.peak` of the scope | the unit's `MemoryPeak` |
| CPU load | scope `cpu.stat` delta / wall runtime | `CPUUsageNSec` / (`ExecMainExitTimestamp` - `ExecMainStartTimestamp`) |
| Stderr tail | the child's stderr | the journal for that run's `InvocationID` (failures only; stdout and stderr are merged there) |
| GPU | pmon pids in the process tree | pmon pids in the unit's cgroup |

- **Env for systemd jobs.** The AD-8 vars reach a unit through a drop-in the
  runner installs once, `~/.config/systemd/user/<unit>.d/50-candybar.conf`
  (`EnvironmentFile=-%t/candybar/inv/%n.env`), and an env file it rewrites before
  each start: no `daemon-reload` per run. A unit that never reads them is
  unaffected. A `CANDYBAR_RESULT_FILE` the unit writes is honoured like an
  exec job's; a unit under `ProtectSystem=strict` may not be able to, and then
  the exit code decides.
- **Why there is a holder.** systemd 257 garbage-collects a *successful*
  oneshot the instant it stops, taking `MemoryPeak`, `CPUUsageNSec` and the
  `InvocationID` with it (a failed one stays loaded). The runner therefore lists
  every unit it starts as `After=` of `candybar-unit-holder.service`
  (`deploy/host/`, a plain `sleep infinity`), because systemd keeps a unit loaded
  while an active unit references it. `After=` adds the reference and no
  behaviour. Without the holder everything still runs and passes or fails
  correctly; the unit just meters 0.
- **The `hermes` runner (AD-19).** It runs
  `hermes -p <profile> cron run <job_id> --wait --timeout <timeout_s>` through
  the exec spawn path, so the CLI is metered like any exec child (and, because
  Hermes runs the attempt inside that CLI, so is the agent) while Hermes keeps
  delivery, sessions, `context_from` and monitor gates. Exit 0 is success, 1 is
  failure; the CLI's final `cron-run-result: {...}` line supplies the failure
  message and the attempt's input + output tokens as the token spend (0 when
  Hermes recorded none). Two requirements on the Hermes side, both shipped in
  delorenj/hermes-agent:
  - the job must be pinned `scheduler: external`
    (`hermes cron edit <id> --scheduler external`), or Hermes' own ticker would
    fire it as well. The ticker honours the pin (story 7.17 shipped it with the
    batched gateway restart); a new pin on a running gateway needs
    `hermes-gateway-restart --reason ...`, never a raw `systemctl` restart.
  - a trigger that finds the job already running **joins** that attempt instead
    of starting another: never two concurrent attempts of one job.
  The executor finds the CLI as `hermes` on its `PATH` (`~/.local/bin/hermes`
  in the unit), or as `CANDYBAR_HERMES`. Before any fleet cutover verify the
  **running** gateway has the external-pin code; a source checkout alone is not
  proof. A new pin may need a coordinated batched restart, never restart merely
  to exercise this runner.
  Build an LLM pass as an interval driver (`interval-driver` skill): a
  `monitor_script` snapshot gate makes an unchanged board cost 0 tokens, and a
  roadmap brief keeps a real pass near 70k tokens instead of ~1M.
  The PM launch pass is the standing example: candybar `<repo>-pm-launch-pass`
  (earshot: `earshot-pm-launch-pass`, `23 8-22 * * *`) fires the repo PM's
  external-pinned job; `flume launch enable <repo>` writes and registers the
  manifest, and `flume launch disable` pauses it when the repo's `.launch.yaml`
  goes `mode: steady`. Launch-director and EM passes are retired.
- **Hermes no-agent jobs do not use this runner.** A `no_agent` Hermes job is a
  script whose stdout is delivered verbatim; migrate it as an `exec` runner that
  runs the script directly, and reproduce its `failure_deliver` with an
  `on_failure` hook (an argv that delivers `$CANDYBAR_FAILURE_MESSAGE` to the
  same target, e.g. `ntfy-publish`). That keeps no agent machinery in the path
  and nothing to pin.
- **The `n8n` runner.** Candybar owns when the workflow runs; n8n owns its
  steps. The executor spawns its stdlib webhook client
  (`python -m candybar.n8n_webhook`), which POSTs
  `{"candybar": {id, invocationId, trigger, tickId}, "data": {...}}` and waits
  for the response, so timeouts, shutdown and the AD-8 result behave as for any
  job. The webhook base is `CANDYBAR_N8N_URL` on the executor host (default
  `https://n8n.delo.sh`). Build the workflow like this:
  - **Webhook node:** method POST. Respond **"Using 'Respond to Webhook' Node"**
    (or "When Last Node Finishes"). "Immediately" only proves the trigger
    landed, so every run would read as a success.
  - **No Schedule Trigger.** Candybar is the workflow's only clock; a
    Schedule Trigger alongside it is a second, invisible scheduler.
  - **Verdict.** A non-2xx answer (n8n gives `500 Error in workflow` in
    last-node mode), no answer within `timeout_s` (wall clock, for the whole
    exchange), or no connection is a failure. Redirects are never followed: a
    3xx (an SSO portal, a moved URL) is a failure naming its `Location`. So is a 2xx with an **empty body**: n8n 2.18 sends exactly that
    when a Respond-node workflow errors before it responds. Any other 2xx is a
    success, unless the JSON (an object, or a list's first item) carries a
    namespaced verdict: `{"candybar": {"status": "success"|"fail", "message":
    "...", "tokenSpend": 1234, "costUsd": 0.02}}`. Tokens and cost are
    recorded as the invocation's spend.
  - **Metering.** Runtime is the workflow's real wall time. Memory and CPU are
    the client's (near zero), because the work runs inside n8n's process.
  - **Activate it.** An inactive workflow answers 404 "webhook is not
    registered", and that 404 is recorded as the failure message. The canary
    is `deploy/smoke/n8n/`.
- **`on_failure`** (any kind) is an argv run once, best effort and unmetered,
  right after a recorded failure, with the AD-8 env plus
  `CANDYBAR_FAILURE_MESSAGE`; it is capped at 60s. It is skipped, with a
  warning, for a `systemd` runner whose unit already has `OnFailure=` (that unit
  pages for itself), for a redelivery, and for a failure the executor's own
  shutdown caused.
- **Overlap.** A unit that is already starting or running is refused, not
  joined. It is recorded as `skipped(reason=overlap)` (AD-20), not as a failure.
- **Executor restart.** Stopping the executor terminates the `systemctl` client,
  not the unit: a long unit keeps running under systemd, and its invocation is
  recorded `failed` ("executor stopped").
- Read what a candybar runs with `GET /candybars/<id>/runner`
  (`{runner, entrypoint}`, exactly one non-null); it is outside the Holocene
  contract. `PATCH` with a `runner` replaces the entrypoint and the other way
  round.

## Timezones and DST (Story 7.1, AD-16)

A candybar's cron is read as **local wall time** in its `timezone` (an IANA
name, default `UTC`, so every pre-Epic-7 candybar is unchanged). The cron string
is stored exactly as written; only which UTC instants it selects depends on the
zone. Ticks, `tick_id`, idempotency keys, events and every API timestamp stay
UTC.

One helper, `dispatcher/firetimes.fire_times(schedule, tz, start_utc, end_utc)`,
is the only source of fire instants. The dispatcher's tick match, the schedule
window and next-fire reads, misfire planning and the skip walks all call it, so
they cannot disagree. It applies the Vixie-cron DST rules (croniter alone fires
`40 1 * * *` twice on the fall-back night):

| Case | Rule | `America/New_York` example |
| --- | --- | --- |
| Repeated hour, fixed hour field | fires once, at the first occurrence | `40 1 * * *` on 2026-11-01 fires at 05:40Z only |
| Repeated hour, hour field `*` | fires at both occurrences (real-time cadence) | `*/30 * * * *`, `0 * * * *` run every real 30 min / hour |
| Gap, fixed hour field | fires once at the first existing minute after the gap | `30 2 * * *` on 2027-03-14 fires at 07:00Z (03:00 EDT) |
| Gap, hour field `*` | the skipped wall minutes are not caught up | `30 * * * *` has no 02:30 that day |

`skip-rest-of-day`'s `date` is a date in the candybar's zone. `GET /candybars`
and the `created` / `updated` facts carry `timezone`; `PATCH /candybars/{id}`
can change it.

## Definitions API (CAP-8, Story 5.1)

The shapes are `_bmad-output/specs/spec-cron-framework/holocene-view-contract.md`,
field for field (`tests/contract_shapes.py` parses them out of that file):

```bash
curl https://candybar.delo.sh/candybars          # [{id, name, description, tags, schedule, timezone, noise, enabled, archived, createdAt, cost}, ...] oldest first
curl https://candybar.delo.sh/candybars/<id>     # the same + {totalInvoked, totalSuccessful}
curl -X POST https://candybar.delo.sh/candybars -H 'content-type: application/json' \
  -d '{"name":"my-job","schedule":"*/5 * * * *","entrypoint":"/abs/run.sh"}'   # 201, single shape
curl -X PATCH https://candybar.delo.sh/candybars/<id> -H 'content-type: application/json' \
  -d '{"schedule":"0 * * * *"}'                 # 200, single shape
```

`PATCH` takes any non-empty subset of `name`, `description`, `tags`,
`schedule`, `timezone`, `entrypoint`, `runner`, `noise`. The merged definition is validated like a
manifest. If anything actually changed, one `bloodbank.cron.candybar.updated`
fact goes out first, with `changes` = only the changed fields, and then the
row is written. Sending the stored values back is a 200 with no fact. Unknown
or read-only keys and `null` → 422; unknown id → 404; name taken → 409; bus
down → 503 with the row unchanged. `createdAt` is always UTC. The executor's
`entrypoint` and `runner` (Story 7.3) are accepted on writes but never echoed.

### Enabled flag (Story 7.5, AD-21)

```bash
curl -X POST https://candybar.delo.sh/candybars/<id>/enabled \
  -H 'content-type: application/json' -d '{"enabled":false}'   # 200, single shape
```

A disabled candybar stays registered and listed (`enabled: false`) but is
never dispatched: no tick or misfire command goes out for it, it has no
`current`/`upcoming` `/schedule` row (only past fires that actually ran), and
the host executor skips any of its queued scheduled/misfire commands with a
`skipped` fact (`reason=disabled`). A manual `candybar run` still runs it.
The body is the wanted state, not a toggle; the noise flow applies (one
`updated` fact with `changes: {"enabled": ...}` first, then the row; no fact
when nothing changes; 404 / 422 / 503 as on the noise routes). `POST
/candybars` accepts `"enabled": false`. `candybar migrate` (below) drives it.

### Archive, profiles and the steward (steward-contract.md)

```bash
curl -X POST https://candybar.delo.sh/candybars/<id>/archived \
  -H 'content-type: application/json' -d '{"archived":true}'     # 200, single shape
curl -X POST https://candybar.delo.sh/candybars/<id>/steward \
  -H 'content-type: application/json' -d '{"action":"evaluate"}'  # 202 Task (queued)
curl https://candybar.delo.sh/candybars/<id>/profile             # overview, project, evaluation
curl 'https://candybar.delo.sh/steward/tasks?active=1'           # queued + running tasks
```

The full contract (shapes, status codes, behavior) is
[`steward-contract.md`](_bmad-output/specs/spec-cron-framework/steward-contract.md).
In short:

- **Archive.** `archived: true` also disables the candybar in one write (one
  `updated` fact, `changes: {archived, enabled}`); unarchiving leaves it
  disabled, and `POST /enabled {enabled:true}` on an archived candybar is a
  409 (unarchive first). Archived candybars are still listed with
  `archived: true`; `candybar ls` and Holocene hide them.
- **Profile.** One per candybar, created lazily: the steward's `overview`
  (template v3, every field required), the `project` (ledger, Jev or a
  manual override that enrich never replaces) and the latest `evaluation`.
  `PUT /candybars/{id}/profile` merges per top-level key and validates both
  shapes (422).
- **Steward tasks.** `enrich`, `fix` and `evaluate` are requested here
  (`refactor` only ever comes from an evaluate). The API publishes the
  `bloodbank.cmd.cron.candybar.steward` command and the
  `bloodbank.cron.steward_task.queued` fact first, then stores the task; a
  second queued-or-running task of the same action is a 409 carrying the
  active `taskId`, a fix is a 409 while a fix or refactor is active, and an
  archived candybar cannot be fixed (409). `POST /steward/tasks/{id}/cancel`
  fails a queued or running task ("cancelled by operator"); a cancelled
  follow-up settles its evaluation (`followUpStatus: failed`,
  `followUpNote: "cancelled by operator"`).
- **The steward role** (`candybar-steward.service` on the host, below) runs
  each task through an OpenCode session in the job's own home (never this
  repo just because the job's ledger entry lives here; the ledger repo's
  checkout is found by its git remote, symlinks resolve to the repo they
  point into, a `transition_exec` wrapper to the script it wraps) and
  applies the answer. Evaluate writes
  `~/code/DeLoDocs/Reports/<NY date>/candybar-evaluate-<name>-<HHMM>-<task8>.{md,json}`,
  copies both to `delo/daily-reports/<date>/`, and runs the follow-up:
  Suboptimal queues a `refactor`, Drifted a `fix`, Orphaned archives,
  Nominal does nothing; the evaluation records `followUpStatus`. A
  protected candybar never gets an automatic refactor or archive (those
  are only flagged); its fix still runs. A fix the agent reports repaired
  is proven by one manual run, waited on (`fixed | not_fixed`); a refactor
  is never run by the steward, its next scheduled fire proves it
  (`done | not_applied`). One that committed code queues an enrich to
  refresh the overview (a failure to queue it never fails the change).
  Fix and refactor run one at a time per repo (git root of the job's
  checkout).
- **Finished tasks remain local by default.** The steward role runs a
  durable notifier consumer (`candybar-steward-notify`) on
  `bloodbank.evt.cron.steward_task.>`; routine completion, fix, enrichment,
  evaluation, failure and recovery facts are acknowledged locally without
  invoking a sender. The registry, task history, reports, Bloodbank facts and
  Holocene remain available for inspection. Set
  `CANDYBAR_STEWARD_NOTIFY_TARGET=telegram:<operator chat id>` explicitly in
  `~/.config/candybar/steward.env` only when an operator route is intended;
  `CANDYBAR_STEWARD_NOTIFY_PROFILE` selects the sender (default `33god-pm`).
  The route sends terminal facts published after the notifier starts and never
  replays a quiet backlog on opt-in. Operator cancellations are not announced;
  failed sends retry six times before logging and acknowledging the copy.
- **Protected candybars** are tagged `smoke`, `canary`, `watchdog`,
  `policy` or `ops`, named `*watchdog*`, `*backstop*`, `*canary*`,
  `*smoke*`, `*policy*`, `*backup*` or `*restic*`, tagged `backup(s)`, or
  named in `deploy/scheduling-policy.json`. Live on 2026-11-04 (19):
  - canaries and smoke: `deploy-smoke`, `gpu-burn` (tagged smoke);
    `deploy-smoke-exec`, `deploy-smoke-hermes`, `deploy-smoke-n8n`,
    `deploy-smoke-systemd`, `watchdog-canary` (tagged canary);
  - backups: `backup-drill`, `forever-ago-vault`,
    `forever-ago-voxxy-voices`, `ifvault-nightly`,
    `milkshake-ledger-backup`, `restic-dbdumps`, `restic-vault`,
    `restic-vault-prune`;
  - ops, watchdogs and backstops: `crank-watchdog`,
    `scheduling-policy-drift` (tagged ops), `milkshake-mercury-backstop`
    (named `*backstop*`);
  - policy exceptions: `newapi-allowances`.

### Noise collection (Story 5.5)

```bash
curl -X PUT    https://candybar.delo.sh/candybars/<id>/noise   # 200, single shape, noise: true
curl -X DELETE https://candybar.delo.sh/candybars/<id>/noise   # 200, single shape, noise: false
curl -X PUT    https://candybar.delo.sh/noise/batch -H 'content-type: application/json' \
  -d '{"ids":["<id>","<id>"]}'                                 # 200, {"ids": [...]} the collection
```

`PUT /noise/batch` replaces the collection. Afterwards exactly the given ids
are noise, and every other candybar is not. So send the whole set you want:
`[]` clears it, and duplicate ids count once. The answer lists the resulting
collection, oldest candybar first.

Each candybar whose flag actually changes gets one
`bloodbank.cron.candybar.updated` fact with `changes: {"noise": ...}`. The
fact goes out first, then the row is written. A call that changes nothing (the
flag already has that value) publishes nothing. `/schedule` rows,
`GET /candybars` and the stream's `definition.changed` all show the new flag.

The batch is all or nothing. Any unknown id → 422 naming it, and nothing
changes. A bus failure → 503, and no flag is written. Facts already sent for
earlier candybars stand until you retry, and a retry of the same batch
converges. A database failure rolls the whole batch back. A bad body (missing
or null `ids`, a malformed id, extra keys, more than 10,000 ids) → 422. On the
single routes: unknown id → 404, bus down → 503 with the row unchanged.

candybar stores only the explicit collection. Marking crons that repeat more
often than every 10 minutes is the view's job, computed from the cron string;
a minutely job stays `noise: false` until someone adds it.

### Skip operations (Story 5.6)

```bash
curl -X POST https://candybar.delo.sh/candybars/<id>/skip \
  -H 'content-type: application/json' -d '{"fireTime":"2026-10-26T10:10:00Z"}'
# 200 {"skipped":true,"fireTime":"2026-10-26T10:10:00+00:00"}

curl -X POST https://candybar.delo.sh/candybars/<id>/skip-rest-of-day \
  -H 'content-type: application/json' -d '{"date":"2026-10-26"}'
# 200 {"skipped":true,"date":"2026-10-26"}
```

`POST /candybars/{id}/skip` skips the single fire `fireTime` (a UTC minute;
any offset is converted). `POST /candybars/{id}/skip-rest-of-day` suppresses
every fire of that date in the candybar's timezone (UTC unless it has one) —
`date` covers the whole local date, and the next local day dispatches normally. The dispatcher honors both on its next tick:
`/schedule` rows for the suppressed fires read `skipped: true` with the
upcoming times recomputed, and the stream's `skip.applied` event arrives with
the write itself (the route publishes the `bloodbank.cron.candybar.skipped`
fact first, then stores the row).

Both routes are idempotent: repeating a call answers 200 and keeps the first
row. A `fireTime` the schedule never produces, or a date the schedule never
fires on, is a 404 (`{"title":"No such fire", ...}`) — as is an unknown id. A
naive or off-minute `fireTime`, a non-date `date`, or extra body keys are a
422. A bus failure answers 503 with nothing stored.

## Schedule window (CAP-8, Story 5.2)

```bash
curl 'https://candybar.delo.sh/schedule?from=2026-10-26T00:00:00Z&to=2026-10-27T00:00:00Z'
# [{candybarId, name, schedule, fireTime, state, lastResult?, skipped, noise}, ...]
```

You get one row per fire of every registered candybar in `from <= fireTime < to`,
ordered by `(fireTime, name)`. Fire times come from the dispatcher's own
`fire_times` helper and skip helpers (each cron read in its candybar's
timezone). `fireTime` is always UTC, and only fires after the candybar's
registration are listed. `from` and `to` need an offset; use `Z`, because a raw
`+` in a query string decodes as a space.

- `state`: `past` means the fire time has been reached. `current` is the single
  next fire across all candybars that is not skipped; the window contains it only
  when that fire falls inside the window. `upcoming` is everything later.
- `skipped`: an `occurrence` or `rest_of_day` skip covers the fire, and no run was
  recorded for it.
- `lastResult`: present only on past rows whose fire has a recorded run (scheduled
  or misfire), and never null. Manual runs are not schedule rows.

You get a 422 problem when `from`/`to` is missing or has no offset, when
`to <= from`, when the window is longer than 31 days, or when it holds more than
20,000 fires.

### Next fire (poll fallback, Story 5.3)

```bash
curl https://candybar.delo.sh/schedule/next
# {candybarId, name, schedule, fireTime, state: "current", skipped: false, noise}
```

This returns the single `current` row, the same row `/schedule` marks current
in any window that contains it. Poll it when the stream is unavailable. It is
cheap: it reads the definitions and the skips stored at or after the next
tick, never the history, and does one `next_fire` lookup per candybar. Each
definition carries its own answer as `nextFire` (`GET /candybars` and every
single-definition response): however far out it is, or null when the candybar
never fires again. A
skipped day costs one step, not one per fire. Budget: under 50 ms (in-memory)
and under 100 ms (real Postgres) for 200 candybars. You get a 404 problem when
nothing will fire: the registry is empty, or no schedule fires again.

### Live updates (SSE, Story 5.4)

```bash
curl -N 'https://candybar.delo.sh/schedule/stream?from=2026-10-26T00:00:00Z&to=2026-10-27T00:00:00Z'
# retry: 3000
#
# id: 3f9c1a7e02b4-0
# event: ready
# data: {"type":"ready","seq":0,"key":"ready","at":"...","cut":"...","current":{...row...}}
#
# id: 3f9c1a7e02b4-1
# event: current.advanced
# data: {"type":"current.advanced","seq":1,"key":"current","at":"...","cut":"...","current":{...row...}}
```

One SSE channel, fed by the bus. The api role reads every `bloodbank.evt.cron.*`
fact through an ephemeral, ordered JetStream consumer, with no durable and no
acks. It dedupes ticks on `tick_id`, and turns each fact into events that carry
`/schedule` rows:

| Event | When | Payload (besides `type`, `seq`, `key`, `at`) |
|---|---|---|
| `invocation.started` | `invoked` | `candybarId`, `invocationId`, `trigger`, `row` |
| `invocation.completed` | `completed` / `failed` | the same, plus `result`; `row.lastResult` |
| `skip.applied` | `skipped` | `candybarId`, `reason`, `row` (`skipped` only for operator skips) |
| `definition.changed` | `created` / `updated` | `change`, `definition`, `changes`; `rows` with a window |
| `current.advanced` | a tick or definition change moves the current row | `cut`, `current` (a row, or null) |

A manual run has no schedule row, so its invocation events carry `row: null`
and the key `invocation:<id>`.

Patch rule for a consumer:
- On `current.advanced`, rows with `fireTime < cut` become `past`, the row
  matching `current` becomes `current`, and the rest become `upcoming`.
- A row event replaces the row at its key, `<candybarId>@<fireTime>`.
- `definition.changed` sets `name`, `schedule` and `noise` on that candybar's
  rows. With a window, it replaces those rows with `rows` instead.

The `from`/`to` window is optional: give both or neither, with the same limits
as `/schedule`. Row events outside the window arrive as id-only frames, which
move the client's cursor and dispatch nothing.

Every payload is absolute, so applying one twice changes nothing.

Ids are `<boot>-<n>`, and the last 1,024 events are kept. A reconnect whose
`Last-Event-ID` is still in that buffer replays exactly the missed events. Any
other id gets a `reset`: refetch `/schedule`. So does an api restart, which
changes the boot. `seq` counts within one boot, so on a `reset` also forget the
seqs you applied.

Each tick sends a `: keepalive` comment, so there is no timer of its own. Stop
closes every stream, so the role still stops inside docker's grace.

## Run a candybar now

```bash
uv run candybar run <id>   # POST /candybars/<id>/invoke -> 202
```

The api role publishes one `bloodbank.cmd.cron.candybar.invoke` command with
`trigger=manual` and `idempotency_key = candybar:<id>:manual:<command_id>`
(AD-12); the executor runs it exactly like a scheduled fire, so the
invocation row, registry counters, metrics, and `invoked`/`completed`/`failed`
facts all carry `trigger=manual`, and the child sees `CANDYBAR_TRIGGER=manual`
(with an empty `CANDYBAR_TICK_ID`). Every run is a new invocation. The CLI
returns once the command is accepted, not when the job finishes. Invocation
lifecycle facts carry `data.project` only when the single `project:<id>` tag
exactly matches PJangler's registry. The executor snapshots known or unknown
with its pre-spawn claim; changes to bindings cannot reattribute a claimed run.
Registry lookup failure leaves the project unknown, and scheduler ticks have
no project. Deploy only after the matching Bloodbank schemas are available.
Unknown id → 404,
malformed id → 422, bus down → 503: each prints the problem+json body and
exits 1. Needs the `api` and `executor` roles running.

## Operate from the terminal

The CLI wraps the API for day-to-day control. Every command takes a candybar
**name or id**, reads `CANDYBAR_API_URL` (`export
CANDYBAR_API_URL=https://candybar.delo.sh` off-box), and prints JSON with
`--json`. Exit codes: 0 ok, 1 API refused/unreachable (or a failed `run
--wait`), 2 unknown candybar or bad arguments, 3 `run --wait` timed out.

```bash
candybar ls [--all] [--archived] [--tag T] [--hide-noise]   # paused hidden unless --all, archived unless --archived
candybar show <name> [-n 5]                      # definition, runner, totals, cost breakdown + what-ifs, latest runs
candybar cost [<name>] [--all] [-n 20] [--refresh]   # what each candybar costs, most expensive first (see "Cost")
candybar next                                    # the single next fire
candybar schedule [--ahead 12] [--back 2] [-c <name>] [--hide-noise]   # fires around now, with results
candybar history <name> [-n 20] [--failed]       # runs with runtime, memory, CPU, tokens, error
candybar run <name> [--wait] [--timeout 3600]    # fire now; --wait prints the result
candybar pause|resume <name>                     # stop/restart scheduling (POST /enabled)
candybar archive|unarchive <name>                # archive (also pauses) / unarchive (stays paused)
candybar steward enrich|fix|evaluate <name> [--wait]   # queue a steward task; --wait follows it
candybar steward tasks [--active] [-c <name>]    # steward tasks, newest first
candybar steward cancel <task-id>                # fail a queued/running task, interrupt its session
candybar profile <name>                          # overview, project, latest evaluation
candybar skip <name> [--at TIME | --today | --date YYYY-MM-DD]   # default: its next unskipped fire
candybar edit <name> [--schedule ..] [--timezone ..] [--name ..] [--description ..] [--tags a,b] [--noise/--no-noise]
candybar tail [--hide-noise] [--ticks] [--json]  # live invocations, skips, definition changes (SSE)
```

Times print in the local zone of the machine the CLI runs on; `skip --at` reads a
naive time the same way, and `--today`/`--date` are dates in the candybar's own
timezone.

## Cost

Every candybar carries a `cost`: what it takes to run, as per-run averages, a
projection to one day at its **current schedule**, and a green, yellow or red
tier, so you can pick an interval by reading a number. It is a required field
of the API shape (never null, on the list and on every single-definition
response), and manifest authors never write it. There is nothing to declare:
the runner kind and the runs themselves say what was measured.

```bash
candybar cost                  # most expensive first: tier, name, and each dimension per day
candybar cost <name>           # one candybar: per run, per day, tiers, and what hourly or daily would cost
candybar cost --refresh        # recompute every candybar's totals first (backfill, or after a window change)
candybar ls                    # a COST column: ● RED 3.8k core-s/day, ● YEL, ● GRN, ○ unmeasured
candybar show <name>           # the same breakdown, with its latest runs
```

`● RED` / `● YEL` / `● GRN` carry the tier in the tag as well as the colour, so
a pipe or a colour-blind read keeps it. The hollow grey `○ unmeasured` is **not**
green: it means nothing was measured (no runs yet, or no run reported the
figure).

**Dimensions**, each projected to a day (per-run average x fires per day):

| dimension | unit | measured by |
|---|---|---|
| `cpu` | core-seconds/day | the executor: cgroup `cpu.stat`, or the unit's `CPUUsageNSec` (systemd runner) |
| `gpu` | GPU-seconds/day | `nvidia-smi pmon` (1.0 = one GPU saturated for a second) |
| `memory` | GiB-hours/day | peak memory x wall time: a footprint, not a bill |
| `tokens` | tokens/day | self-reported by the job (result file) or the runner (Hermes) |
| `usd` | dollars/day | self-reported (`cost_usd`) |

The overall tier is the **worst measured dimension**, and `driver` names it
(`cost.driver`, the figure beside the dot in `ls`).

**Thresholds** (per day, yellow at / red at), set from the live 7-day
distribution on 2026-11-11 (enabled jobs, projected at their schedules; CPU
p50 was 5 core-s/day, p90 145, p95 916):

| dimension | yellow | red | what that caught on 2026-11-11 |
|---|---|---|---|
| cpu core-s/day | 300 | 1,800 | red: crank-beat, ipm-internal-dashboard, telnyx-s3-intake, skillex-hermes-resync. Yellow: holocene-pad-roster, bloodbank-agent-hooks-health, mobile-deploy-hub-macwatch, deploy-smoke-hermes |
| gpu s/day | 300 | 1,800 | uncalibrated: nothing used the GPU in the window |
| memory GiB-h/day | 0.5 | 2 | red: gruvato-em-pass. Yellow: telnyx-s3-intake, restic-dbdumps, crank-beat |
| tokens/day | 250k | 2M | red: crank-beat (~10M). Yellow: token-optimization, token-usage-report, aperture-lane-beat |
| usd/day | $0.10 | $1.00 | $1/day is the order of the $20-40/month OpenRouter budget. Nothing reports USD yet |

Half a core all day (1,800 core-s) is red because that is a job holding a
quarter of an idle desk's capacity forever; five core-minutes a day (300) is
the point a job starts to show up in the top 15. Override any subset with
`CANDYBAR_COST_THRESHOLDS='{"cpu": [300, 1800], "tokens": [100000, 1000000]}'`
(`[yellow, red]`, read by the api role); a bad value falls back to the defaults
and is reported as `configError` on `GET /costs` and `GET /candybars/{id}/cost`
and as a warning by `candybar cost`.

**How it stays current.** The executor refreshes a candybar's totals when one
of its invocations reaches a terminal state (one `INSERT ... SELECT ... ON
CONFLICT` into `candybar_costs`, after the terminal row commits; best-effort,
so a failure never un-records a run). There is no timer or poll. The window is
7 days (`CANDYBAR_COST_WINDOW_DAYS`, 1-90, read by the executor and api). The
**projection is computed at read time** from the stored totals and the current
schedule (fires per day counted by the same DST-correct `fire_times` the
dispatcher uses; a weekly or monthly cron is counted over a year), so changing a
schedule, a threshold or the window's reading needs no recompute.
`candybar cost --refresh` (`POST /costs/refresh`) rebuilds every row. The table
holds sums and counts only; averages and tiers are derived.

**What counts as measured, and what does not.**

- **CPU, GPU and memory** come from the executor's own meters. A run it could not
  meter (no cgroup scope; a systemd run recorded before the 2026-11-11 fix) is
  not counted, and a candybar with no metered run reads `unmeasured` in those
  dimensions. An **n8n** candybar is never metered: the workflow runs inside n8n
  and the runner only sees its webhook client, so its CPU and memory stay
  `unmeasured` (its self-reported tokens do count).
- **GPU** reads 0 both when nothing used the GPU and when `nvidia-smi` is
  missing, so it is `unmeasured` until a run in the window actually used the GPU.
- **Tokens and USD** count only what runs reported. The SDKs write
  `token_spend: 0` when a job never set it, so 0 and "did not report" look alike
  in a row: a candybar counts as reporting tokens only when some run in the
  window reported more than 0, and until then its token tier is `unmeasured`,
  never green. The average is over all runs, and `measuredRuns.tokens` plus a
  note ("99 of 1966 runs reported tokens") show how much of it was reported.
- A schedule that never fires (manual-only) is projected from the runs it
  actually had; a projection far above the observed runs per day (overlap skips,
  a young schedule) carries a note.

**Token and USD attribution by runner kind** (audited 2026-11-11):

| runner | tokens | USD |
|---|---|---|
| `exec` | only if the job writes `metrics.token_spend` (SDK `ctx.add_tokens`) | only if the job writes `metrics.cost_usd` |
| `systemd` | the same, through the result file the drop-in's env points at | the same |
| `hermes` | yes: input + output tokens from the `cron-run-result:` line (Hermes reads them from `cron/usage_audit.jsonl`) | no: the line carries no cost, and Hermes records `cost_usd` as null for gateway routes |
| `n8n` | only what the workflow's verdict reports (`tokenSpend`) | only what it reports (`costUsd`) |

No runner reports USD today, so the USD tier is `unmeasured` everywhere until a
job or the Hermes result line starts to.

**Systemd CPU fix (2026-11-11).** The systemd runner divided the unit's whole
`CPUUsageNSec` by the wall span of only its LAST `ExecStart`
(`ExecMain*Timestamp`), so a oneshot with `ExecStartPre` lines or several
`ExecStart` lines reported 10 to 100,000 times too much CPU
(milkshake-ledger-backup averaged 320,790 busy-core-seconds a run for a true 4.3).
The load is now over the whole activation, and migration 0010's
`invocations.cpu_seconds` records core-seconds directly (NULL = not measured).
Systemd rows written before the fix keep a NULL `cpu_seconds`, so they never
count; the journal cannot recover them.

**API.** `GET /candybars` and every single-definition response carry
`cost`; `GET /candybars/{id}/cost` adds the thresholds and a `whatIf` at every
15 minutes, hourly and daily; `GET /costs` returns every candybar most
expensive first (tier, then how far the driving dimension is through its red
bar) with the live thresholds; `POST /costs/refresh[?candybarId=]` recomputes.
The shape is in `_bmad-output/specs/spec-cron-framework/holocene-view-contract.md`.
The stream's definition rows do not carry it; re-read the list.

## Migrate a cron job onto candybar (Story 7.5, AD-21)

```bash
uv run candybar migrate plan <inventory-id> --write   # validate, probe the native scheduler, fill default commands
uv run candybar migrate cutover <inventory-id>        # register disabled -> retire native -> enable
uv run candybar migrate verify <inventory-id>         # first scheduled fire is the proof (exit 3 until then)
uv run candybar migrate rollback <inventory-id>       # restore native FIRST, then disable (works with the daemon down)
uv run candybar migrate decommission <inventory-id> --reason '...'  # retire for good (rollback then refuses)
uv run candybar migrate status [--json] [--probe]
```

Drives the committed ledger `deploy/migration/ledger.yaml` as a REST client of
the api role (never a registry writer). Schema, guard window, per-kind
commands and the by-hand rollback: [`deploy/migration/README.md`](deploy/migration/README.md).

## Doctor: scheduling policy lint

```bash
cd ~/code/33GOD/candybar
uv run candybar doctor --repo .                  # repo gate: new .timer files and Cloudflare Worker crons fail, .service is fine
uv run candybar doctor --repo . --live --json    # read-only host audit
```

```bash
uv run candybar doctor --passes                  # advisory: ungated passes, fat toolsets, unmetered rows, memory receipts
```

`doctor --passes` is advisory and never changes the exit code. It lists enabled
candybars that start an agent on every fire (an exec row whose argv is itself
`hermes`/`flume ... chat`, `claude -p` or `codex exec`, or a `hermes` runner whose
job has no `monitor_script`) so an unchanged snapshot can skip them for 0 tokens
(`interval-driver` skill; the gate itself is the exec row, as in `crank-attention`
and Penny's `penny-watch`). It also flags query and prompt files (the `--query-file`
of an exec row, a Hermes job prompt, and every `~/.agents/workforce/*/queries` and
`campaign` file) that tell an agent to keep a routine pass receipt in memory or
Hindsight. Digests firing four times a day or less are `INFO`; anything busier is `WARN`. Nothing is disabled.

`doctor --passes` also reports `fat-toolset` (a Hermes agent job on the default toolsets or without
`no_mcp`, so every call resends every tool schema) and `unmetered-llm-pass` (an exec row that runs an agent
for 30s or more but never reports `metrics.token_spend`).

The weekly `token-waste-sweep` candybar (`.candybars/token-waste-sweep/`, `python -m candybar.token_sweep`,
no LLM) is the recurring version: it ranks token spend per trigger from every profile's `state.db` plus Candybar
run history, classes each `gated-OK`, `ungated-wasteful` or `useful-but-heavy`, flags hot gates, idle passes,
near-identical repeated outputs and heavy triage, and writes
`~/code/DeLoDocs/Reports/token-sweep/latest.md` (and `latest.json`, `YYYY-MM-DD.md`). Candybar-reported tokens
were only 1% of Hermes spend on 2026-12-08: the rest is bloodbank-triggered PM sessions and their subagents,
which no clock owns, so the sweep reads `state.db` too.

### Weekly triage accounting (33GOD-177 / CAND-63)

REPORT/token-sweep owns this reconciliation; Krebs owns production of receipts,
not reporting. CAND-63's `token_collect.triage_receipts` remains unchanged for
its daily consumers. The weekly adapter is `candybar.triage_weekly.weekly_triage`;
its `triage_weekly` output is the canonical deduplicated triage view, while
`sized_triage` is the earlier, overlapping receipt-episode diagnostic and may
coerce missing usage to zero. Do not use that legacy diagnostic for accounting.

The default window is the trailing seven 24-hour days, UTC, `[start,end)`;
`python -m candybar.token_sweep --until 2026-12-09T00:00:00Z --no-write --json`
pins the exclusive end. Receipts use their episode timestamp, sessions their
start timestamp; a matched receipt owns attribution even across the boundary.
Live gateway trends and registry definitions are current snapshots, not replayed
historical data, so fixed-window repeatability requires unchanged inputs.

Count individual model runs, not ticket keys or receipt episodes: escalation runs
and distinct retry nonces remain separate. Join receipt versions by explicit
`(profile, session_id)` or unambiguous `(profile, nonce)` including transitive links;
a nonce attached to multiple sessions is ambiguous and does not merge them.
A receipt with a missing, null, empty or whitespace-only profile is always
unresolved, even when its session or nonce is unique among observed profiles:
identifiers are profile-scoped and uniqueness cannot be established from partial
sources. It is excluded from definite runs, whether it overlaps a session or is
a potentially distinct receipt-only run. A nonce-only receipt with multiple
candidate sessions (or malformed identity fields) is also unresolved. These
are reported as unresolved identity groups; known distinct sessions remain
counted. This makes counts a lower bound when identity cannot be resolved.
With neither identifier, only identical receipt/run payloads deduplicate. Earliest
receipt episode timestamp owns attribution regardless of input order; differing
version timestamps are flagged. Incompatible numeric input or total values for the same
identity make the run unknown, even with a matching session, and are flagged.
Receipt numeric aggregates alone are not evidence of completeness: the producer
coalesces null components. For nonconflicting receipts use a uniquely linked
session's fully populated input/cache components as a root-session measurement,
otherwise unknown; unmatched triage sessions are included. A route-unavailable
planning entry with no launch evidence is excluded and counted separately;
launched failures remain runs. Receipt files missing, malformed rows and unreadable
session DBs are shown in JSON and Markdown coverage. Receipt fields consumed by
either view are shape-validated; malformed field names and record counts are
reported and the legacy sized diagnostic is unavailable, without blocking the
weekly view. Invalid sizes go to the unknown bucket; malformed identity fields
are not used to create aliases. The diagnostic is conservatively unavailable for
any malformed receipt in the file, even outside the requested window. Runs absent from both sources cannot be counted, and runtime retries remain
unknown (33GOD-175 is not assumed landed).

The common metric is observed root-session input + cache-read + cache-write. A
missing input or cache component, or an uncorroborated receipt, is unknown,
not zero. Totals sum measured runs only and are null when none are measured;
means divide by measured runs, not all observed runs. Root-session values may
exclude auxiliary/child usage: these are observed estimates, not complete billing
or retry accounting. The sized contribution is
a subset; source breakdowns partition the aggregate and must not be added to the
subset. The preexisting fleet input-only totals, Candybar self-reports, gateway
output-only data and legacy receipt input+output totals overlap and are not
additive. Daily CAND-63 facts use a separate request-time report-day attribution;
the shared identity boundary here is the explicit receipt/session identifiers,
not a change to that daily calculation.

`doctor` enforces the single-clock rule. `--repo` also reads every `wrangler.json`,
`wrangler.jsonc` and `wrangler.toml` and fails on a non-empty `triggers.crons` (top
level or `env.<name>`), naming the file, line and expression: a Cloudflare Worker cron
is a clock outside Candybar. An empty list passes, because that is how a deploy
removes a live trigger. The live audit reads the registry,
every Hermes profile job store, user and system systemd timers, and user and
`/etc` crontabs, and reports native recurring clocks that are not Candybars.
Exit 0 passes, 1 means bypass clocks were found, and 2 means an inventory
source was unavailable (never read 2 as green). It does not cover remote hosts,
other users' crontabs, or n8n without `--n8n-export`. On macOS the live audit reads
launchd instead of systemd (plists plus the `gui/<uid>` and `user/<uid>` domains,
`StartInterval`/`StartCalendarInterval` are the clocks; see
[`deploy/mac/README.md`](deploy/mac/README.md)); the Linux collector is unchanged. Findings are
observations: do not auto-disable or migrate unfamiliar timers. The policy
code is `src/candybar/scheduling_policy.py`, `scheduling_drift.py`,
`transition_exec.py` and `deploy/scheduling-policy.json` (exact-id exceptions,
no wildcards; AD-22's `candybar-watchdog.timer` is the only standing one). The
`scheduling-policy-drift` candybar (`deploy/policy/candybar.toml`) runs the
audit on a schedule. Details: [`deploy/migration/README.md`](deploy/migration/README.md).

## Write a candybar in Python (SDK)

`sdks/python` is the pip package `candybar-sdk` (import `candybar_sdk`, zero
dependencies, no NATS). Decorate a function with `@candybar`, call
`main.run()`, report usage with `ctx.add_tokens(...)`, and register the file
with a normal `candybar.toml`; the SDK writes the AD-8 result file, and an
unhandled exception becomes `{status: "fail"}` with its message. The image
ships the SDK, so jobs under the jobs mount can import it. See
[`sdks/python/README.md`](sdks/python/README.md) and the
[`hello` example](sdks/python/examples/hello) (`candybar register sdks/python/examples/hello`).

## Write a candybar in Rust (SDK)

`sdks/rust` is the crate `candybar-sdk` (zero dependencies, no NATS, Rust >=
1.99.1). `fn main() -> ExitCode { candybar_sdk::run(job) }` runs your handler,
which reports usage with `ctx.add_tokens(...)`/`ctx.add_cost(...)` and returns
`()`, a message, an `Outcome`, or a `Result`. The SDK writes the AD-8 result
file; an `Err` or a panic becomes `{status: "fail"}` with its message. Build
the binary and register it with a normal `candybar.toml` whose `entrypoint`
points at it. See [`sdks/rust/README.md`](sdks/rust/README.md) and the
[`hello` example](sdks/rust/examples/hello) (`cargo build --release
--manifest-path sdks/rust/examples/hello/Cargo.toml`, then
`candybar register sdks/rust/examples/hello`).

## Run the daemon

```bash
export NATS_URL=nats://localhost:4222   # dev default; the deploy wires the real value
uv run candybar daemon                  # all implemented roles
uv run candybar daemon --roles heartbeat
```

The heartbeat role publishes one `bloodbank.cron.tick.fired` fact per UTC
minute boundary (`tick_id = tick:<unix_epoch_minute>`, JetStream `Nats-Msg-Id`
= event id for dedupe). It is the only component allowed to own a clock (AD-1).
Live-bus tests: `CANDYBAR_TEST_NATS=1 uv run pytest tests/test_heartbeat_integration.py`
(add `CANDYBAR_TICK_E2E=1` for the literal 5-minute subscriber window).

**Misfires (AD-6).** The dispatcher keeps its last fully dispatched tick
minute in the registry (`dispatch_cursor`). When the next tick it consumes
lands more than one minute past that cursor, it coalesces the gap. This
happens after daemon downtime, a bus outage or a dropped tick. For each
candybar:

- Only the latest missed fire runs, with `trigger=misfire` and the missed
  minute's `tick_id`. Its idempotency key matches the scheduled one, so a fire
  time runs at most once whatever its trigger.
- Each earlier missed fire inside the 24h window before the tick is recorded
  as `bloodbank.cron.candybar.skipped` with `reason=misfire_coalesced`.
- Fires from before a candybar was registered are never counted as missed.

If only the dispatcher role was down while the heartbeat kept publishing,
the queued ticks are acked without dispatch, and the newest one coalesces the
whole backlog. A fresh install, which has no cursor yet, never misfires.

**Skipping one occurrence (AD-13).** A row in the registry `skips` table
with `kind=occurrence` and a UTC `fire_time` suppresses that one fire of that
candybar. The dispatcher reads skips on every tick, before it emits any
command. A skipped fire gets no invoke command and no `invocations` row.
Instead it is recorded as `bloodbank.cron.candybar.skipped` with
`reason=occurrence`. Later fires dispatch normally.

- Inside a misfire gap, a skipped fire is never the one that runs; the latest
  missed fire that is not skipped runs instead.
- Skips only affect scheduled fires. `candybar run` is unaffected, and so is a
  fire whose tick was already dispatched before the skip was stored.
- The shared helpers in `dispatcher/schedule.py` (`next_fire`,
  `fires_between`, `previous_fire`) omit skipped fires, so the dispatcher
  and the Epic 5 schedule API compute the same fire times.

Write a skip through `registry.store.add_occurrence_skip`. It is idempotent
and rejects an unknown candybar. The HTTP endpoints are `POST /candybars/{id}/skip`
and `/skip-rest-of-day` (see the Definitions API) and `candybar skip`.

**Skipping the rest of a day (AD-13).** A `skips` row with
`kind=rest_of_day` and a `day` (a date in the candybar's timezone) suppresses
every fire of that candybar on that local date — no invoke commands and no
`invocations` rows until the next local midnight, then the schedule dispatches normally again. Each suppressed
fire is recorded as `bloodbank.cron.candybar.skipped` with
`reason=rest_of_day` at the tick it would have fired (a gap that spans a
skipped day records its fires when the gap closes). The same gap rules as
occurrence skips apply: a day-skipped latest missed fire hands the misfire
run to the latest fire that is not skipped, and the shared helpers omit the
whole date. Write one through `registry.store.add_rest_of_day_skip`; same
idempotence and validation contract as `add_occurrence_skip`.

## Metrics (Prometheus, AD-9)

The api role serves `GET /metrics` (same port as the API) for everything the
executor records in the same process. Series are labeled `{candybar_id, result}`
only (`result` is `success` or `fail`). Each invocation's id is attached as an
`invocation_id` **exemplar**, never as a label, so cardinality stays at two
series per candybar.

| metric | type | unit |
|---|---|---|
| `candybar_invocations_total` | counter | invocations |
| `candybar_invocation_runtime_milliseconds` | histogram (10ms–1h buckets) | wall ms |
| `candybar_invocation_memory_peak_bytes` | gauge (latest invocation's peak) | bytes |
| `candybar_invocation_memory_bytes` | histogram (1 MiB–32 GiB buckets) | bytes |
| `candybar_invocation_cpu_load_ratio` | histogram (0.01–32 buckets) | busy cores |
| `candybar_invocation_gpu_load_ratio` | histogram (0.01–8 buckets) | busy GPUs |
| `candybar_token_spend_total` | counter | self-reported LLM tokens (input + output) |

Memory and CPU are measured by the executor from each invocation's cgroup v2
scope (Story 3.1): memory is `memory.peak`, and CPU load is the `cpu.stat`
`usage_usec` delta divided by wall runtime, so 1.0 means one core was busy the
whole run. An unscoped run, or a host without the memory controller delegated,
reports 0. The same values are stored on the `invocations` row
(`memory_peak_bytes`, `cpu_load`) and carried in the `completed`/`failed` event
`data.metrics`.

GPU load (Story 3.2) comes from `nvidia-smi pmon`:
- While at least one invocation runs, one shared `pmon -d 1 -s u` process samples per-PID SM utilization. It stops when the last invocation finishes.
- A PID counts toward an invocation when its session id is the child's pid (every child starts its own session) or when it is in the invocation's cgroup scope.
- `gpu_load` is the per-sample sum of the member PIDs' SM% divided by 100, averaged over the samples taken during the run (1.0 = one GPU saturated).
- A host without `nvidia-smi` reads 0 silently. A failing `nvidia-smi` (no driver, unsupported device) reads 0 and logs one warning. `CANDYBAR_NVIDIA_SMI=""` turns GPU metering off, or names another binary.
- The value is stored in the row's `gpu_load` column and in `data.metrics.gpu_load`.

The container sees the GPU and the host PIDs that pmon reports through `gpus: all` and `pid: host` in `deploy/compose.yml`. `scripts/gpu-burn-candybar.py` is a dependency-free CUDA load job (driver API through ctypes) for proving GPU attribution end to end.

Token spend (Story 3.3) is self-reported: the result file's
`metrics.token_spend` (the SDKs' `ctx.add_tokens(...)`). The counter rises by
that amount once per execution, on the invocation's own `result` series, so
tokens a failed run reports still count, on `result="fail"`. Bare
executables, non-LLM jobs and unparsable result files add 0. `cost_usd` is
stored and returned by the API, but it has no Prometheus series.

Every observation carries the `invocation_id` exemplar on every family,
including a token increment of 0. OpenMetrics allows exemplars only on
counters and histogram buckets. The memory gauge therefore carries no
exemplar; its histogram twin does. The CPU
and GPU load families are histograms for the same reason: they give the same
`_sum`/`_count` a summary would, and can also carry the exemplar.

Exemplars are only emitted in the OpenMetrics format, which the endpoint
negotiates from the `Accept` header. Prometheus 3.x asks for it by default, but
it stores exemplars only with `--enable-feature=exemplar-storage`.

```promql
# success vs fail rate per candybar
sum by (candybar_id, result) (rate(candybar_invocations_total[5m]))
# failure ratio per candybar (0, not "no data", for a candybar that never failed)
sum by (candybar_id) (rate(candybar_invocations_total{result="fail"}[5m]))
  / sum by (candybar_id) (rate(candybar_invocations_total[5m]))
# p95 runtime per candybar (ms)
histogram_quantile(0.95, sum by (candybar_id, le) (rate(candybar_invocation_runtime_milliseconds_bucket[5m])))
# memory hogs: worst peak per candybar over a day (bytes)
topk(5, max by (candybar_id) (max_over_time(candybar_invocation_memory_peak_bytes[1d])))
# CPU burners: average busy cores per candybar
sum by (candybar_id) (rate(candybar_invocation_cpu_load_ratio_sum[1h]))
  / sum by (candybar_id) (rate(candybar_invocation_cpu_load_ratio_count[1h]))
# GPU burners: average busy GPUs per candybar
sum by (candybar_id) (rate(candybar_invocation_gpu_load_ratio_sum[1h]))
  / sum by (candybar_id) (rate(candybar_invocation_gpu_load_ratio_count[1h]))
# token burn: tokens per hour per candybar, and the top 5 burners over a day
sum by (candybar_id) (increase(candybar_token_spend_total[1h]))
topk(5, sum by (candybar_id) (increase(candybar_token_spend_total[1d])))
```

These queries are unit-tested by promtool in CI
(`deploy/prometheus/candybar-queries.test.yml`).

**From an exemplar to the full record.** An exemplar gives you an
`invocation_id`. The api role returns the stored `invocations` row for it:

```bash
curl https://candybar.delo.sh/invocations/<invocation_id>
curl 'https://candybar.delo.sh/candybars/<candybar_id>/invocations?limit=20'   # newest first, 1..500, default 50
```

Each record has `runtimeMs`, `memoryPeakBytes`, `cpuLoad`, `cpuSeconds`
(null when the runner could not measure the run), `gpuLoad`, `tokenSpend` and
`costUsd` (null when not reported). It also has the
identity, trigger and outcome fields: `id`, `candybarId`, `trigger`,
`tickId`, `idempotencyKey`, `result`, `exitCode`, `errorMessage`,
`stderrTail`, `startedAt` and `finishedAt`. The row is written just before the
process starts, so an invocation still running has `result` and `finishedAt`
null, and `startedAt` is the start of the run that is executing now, also when
the executor resumed a claim that an earlier one left behind. An unknown id or
an unknown candybar returns 404, and a malformed id or a `limit`
out of range returns 422, all as problem+json.

## Deploy (AD-15)

One container composes all roles behind Traefik at
`https://candybar.delo.sh`, scraped by the homelab Prometheus, backed by the
host Postgres (`candybar` database) and Bloodbank NATS — zero new
infrastructure.

```bash
# 1. Resolve secrets (DATABASE_URL) from DeLoSecrets into the gitignored .env
~/docker/stacks/_lib/op-inject.sh deploy/.env.template deploy/.env

# 2. Build + run
docker compose -f deploy/compose.yml up -d --build

# 3. Smoke
curl -s https://candybar.delo.sh/healthz          # {"status":"ok"}
curl -s https://candybar.delo.sh/metrics | head   # Prometheus series
```

- The entrypoint applies `alembic upgrade head` before exec'ing the daemon
  (the daemon is the registry's sole writer, so boot-time migration cannot
  race).
- The container runs the control plane only (heartbeat, dispatcher, api). Jobs
  execute on the **host**: `candybar-executor.service` is a `systemd --user`
  unit (AD-17, `deploy/host/`), so a job can use `systemctl --user`, `op`,
  docker, `~/` and the hermes CLI. See `deploy/README.md`.
- Each invocation runs in its own cgroup v2 scope under the host executor
  unit's delegated cgroup, which is what memory/CPU metering reads. The
  container sets `CANDYBAR_CGROUP_ROOT=""` because nothing runs in it.
- `~/candybar/jobs` is mounted read-only in the container only so the API can
  check that a registered `entrypoint` file exists (the host executor runs the
  same absolute path; override with `CANDYBAR_JOBS_DIR`).
- `docker stop` completes in ~1s when idle: both pull-consumer roles
  unsubscribe before draining. Restart/rejoin duplicates nothing —
  idempotency keys plus durable consumers make redelivery a republish from
  the registry row, never a re-execution.
- Secrets are `op://DeLoSecrets/...` references in `deploy/.env.template`;
  rotation = vault edit + re-inject + `up -d`. `scripts/check-deploy-hygiene.sh`
  (CI + `pytest`) fails any LAN IP or plaintext-secret shape on a deploy
  surface.
- DNS needs nothing: `candybar.delo.sh` is single-level, covered by the
  wildcard CNAME through the Cloudflare tunnel.

