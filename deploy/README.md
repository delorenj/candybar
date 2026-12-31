# deploy

## Registry migrations (Story 1.4)

`alembic.ini` + `alembic/` (initial migration creates `candybars` /
`invocations` / `skips`, owner-only, DSN from `DATABASE_URL`). Run from the
repo root:

```bash
uv run alembic -c deploy/alembic.ini upgrade head
```

## Container envelope (Story 1.9, split by Story 7.2)

One docker container composes the **control-plane** roles (heartbeat +
dispatcher + api) behind Traefik at `candybar.delo.sh`, on the existing `proxy`
and `bloodbank-network` networks. The **executor** is not in it: it runs on the
host as a `systemd --user` unit (below, AD-17). The homelab Prometheus scrapes
two endpoints: the container's `/metrics` and the executor's own `:8701`.

| file | role |
|---|---|
| `compose.yml` | the container: build, networks, Traefik labels, healthcheck, `--roles heartbeat,dispatcher,api` |
| `.env.template` | `DATABASE_URL` as an `op://DeLoSecrets/...` whole-field reference |
| `container-entrypoint.sh` | image entrypoint: `alembic upgrade head`, then `exec candybar daemon "$@"` |
| `host/` | the host executor unit, wrapper, env template and installer (below) |
| `prometheus/candybar-queries.test.yml` | promtool tests for the documented PromQL (Story 1.7) |

Notes:

- The container runs nothing a job needs. It mounts `~/candybar/jobs` read-only
  at the same path only because the API validates that a registered
  `entrypoint` is an existing file (422 otherwise) against its own
  filesystem, while the host executor runs the same absolute path.
- The container sets `CANDYBAR_CGROUP_ROOT=""`: no invocations run in it, so
  there is nothing to delegate.
- `scripts/check-deploy-hygiene.sh` (repo root) gates every push: no LAN IPs,
  no plaintext-secret shapes on any deploy surface.

## macOS profile (W5-1)

[`mac/README.md`](mac/README.md) and [`compose.mac.yml`](compose.mac.yml) describe the
exec-runner-only profile for a Mac running Colima: the control plane in a container
(overlay, no Traefik / `proxy` / Linux mounts, loopback ports), a dedicated PG17 registry
container, and a `launchd` executor with `CANDYBAR_CGROUP_ROOT=""`. No watchdog on the
Mac (AD-22, recorded decision). Render proof, asserted by `tests/test_compose_mac.py`:

```bash
CANDYBAR_DB_PASSWORD=dummy docker compose -f deploy/compose.yml -f deploy/compose.mac.yml config
```

## Project/editor autosync (current)

No repository enrollment is needed. `candybar sync [SAVED_FILE|PROJECT]` resolves
local context and performs one API reconciliation; `candybar watch [PROJECT]`
uses native events for that context. The one-time LazyVim `BufWritePost` and Zsh
`chpwd` integrations live in the canonical `zshyzsh` dotfiles repo. Editor saves
run asynchronously, errors appear in Neovim, and rapid saves coalesce per file.
Shell activation starts a checkout-scoped watcher in the background; leaving
the checkout or exiting the shell stops it. Logs:
`~/.local/state/candybar/project-watch.log` (or `$XDG_STATE_HOME`). New shells
load the hook automatically; existing shells can `source "$ZC/candybar.zsh"`.
Existing Neovim sessions can run `:lua require("config.candybar").setup()`.

The central enrolled `candybar-watch.service` has been **disabled and stopped**.
The old config is ignored by plain `sync` and `watch`; it remains available only
when explicitly passed with `--config`. The following installer/config material
is compatibility documentation, not a requirement for adding projects.

## Legacy configured host watcher (opt-in compatibility)

The optional `host/candybar-watch.service` runs `candybar watch` from this
checkout's venv. It uses native filesystem events, not a timer, and writes only
through the API (`https://candybar.delo.sh` in the unit). It does not need database
credentials or restart the executor/steward. Run `uv sync --frozen` first.

```bash
bash deploy/host/install-watch.sh      # fresh install creates empty config and stops
# Edit ~/.config/candybar/watch.toml to enroll projects, small roots, or legacy files.
uv run candybar watch --dry-run       # inspect all proposed changes and errors
bash deploy/host/install-watch.sh      # preview again, enable/start only if valid
systemctl --user is-active candybar-watch.service
journalctl --user -u candybar-watch -f
```

The example is `host/watch.toml.example`. This host's reviewed enrollment is
`host/watch.delonet.toml` (79 existing definitions at rollout, two inactive
migration sources excluded). To use it here:

```bash
install -m 600 deploy/host/watch.delonet.toml ~/.config/candybar/watch.toml
uv run candybar watch --dry-run
bash deploy/host/install-watch.sh
```

That enrollment excludes SDK/smoke fixtures and foreign worktrees; it does not
claim that registry-only jobs have a local manifest. Add a new owning project to
`projects`, a legacy manifest to `legacy`, or an intentionally scoped discovery
root to `roots` as its source becomes authoritative.

The installer never overwrites an existing config. `--dry-run` writes nothing,
including on a fresh install with no config. Preview and the installed worker
use the **same** endpoint: `CANDYBAR_API_URL` when set, otherwise
`https://candybar.delo.sh`. A generated drop-in persists that endpoint, the
selected XDG config, and this checkout's `ExecStart`, `WorkingDirectory` and
`PATH`; it does not depend on the user manager inheriting the shell environment.
The unit is linked from this checkout. Config changes restart and reconcile.
Native-backend errors exit rather than falling back to polling. After an outage,
bounded retries re-read the newest manifests; exhaustion is logged as unsynced
and a later save or service restart retries it.

Both project layouts and plain legacy `candybar.toml` are supported. Migration
manifests consult their ledger and never cut over, revive, or create a missing
ledger-owned registration. Duplicate names across authoritative files fail
validation. New non-migration jobs start paused; existing pause/archive/skip
state is preserved. Deletions never prune. The watcher does **not** rewrite the
committed migration ledger: after editing an active migration manifest, reconcile
its ledger definition deliberately **before a future rollback/re-cutover**. The
cutover command uses the ledger snapshot and could otherwise restore old fields;
ordinary autosync does not perform or trigger that operation. See the root README's
[autosync contract](../README.md#automatic-sync-on-save) before enrollment.

This service is deliberately separate from `host/install.sh`: refreshing the
executor/steward must not silently enroll manifests or start autosync.

## Host executor (Story 7.2, AD-17)

`host/candybar-executor.service` runs `candybar daemon --roles executor` from
the repo checkout's `.venv` as the user, with `Delegate=yes` and
`DelegateSubgroup=main` (the daemon sits in `<unit>/main`; per-invocation
cgroup v2 scopes are created in the unit cgroup above it, so memory and CPU
meter exactly as before). It reaches NATS and Postgres on host loopback and
attaches the same `candybar-executor-invoke` durable the container used: the
WorkQueue stream is unchanged, and there is no host/container routing field.

| file | role |
|---|---|
| `host/candybar-executor.service` | the unit (linked into `~/.config/systemd/user`, so this file stays the source of truth) |
| `host/run-executor.sh` | `ExecStart`: resolves the delegated cgroup, then execs the executor from `.venv` |
| `host/executor.env.template` | `DATABASE_URL` as an `op://` reference |
| `host/candybar-unit-holder.service` | keeps started systemd units loaded so their accounting survives (Story 7.3, below) |
| `host/candybar-smoke.service` | a no-side-effect oneshot the `deploy-smoke-systemd` canary starts (Story 7.3) |
| `host/install.sh` | renders `~/.config/candybar/executor.env` (mode 600), links + enables the units, (re)starts the executor |

- **Metrics:** the executor serves its own `/metrics` + `/healthz` on `:8701`
  (`CANDYBAR_EXECUTOR_METRICS_HOST|PORT`; an empty port disables it). The
  monitoring repo's `candybar-executor` job scrapes it through
  `host.docker.internal`. A bind failure is logged and never stops the executor.
- **Schema guard:** the executor consumes nothing while the registry's
  `alembic_version` differs from the head of its own checkout's
  `deploy/alembic`. It is a guard, not a lock: it waits (logging a warning,
  rechecking every 5s) and opens by itself when the container has migrated.
  It fails closed: if it cannot read its own migration scripts it refuses to
  start. `CANDYBAR_SCHEMA_GUARD=off` skips it (tests, one-off dev runs).
- **CAND-64 rollout fence (required):** before migrating to 0011, stop intake and
  gracefully drain every old executor instance, including fetched/in-flight
  tasks and children; verify all old executor processes have exited. The schema
  guard checks only before fetching and is not a lock against already-fetched
  work. Keep old instances stopped throughout migration and thereafter; do not
  roll back to an old executor while captured rows exist. Confirm canonical
  Bloodbank schemas first, then migrate and start only matching new executors.
  This is a release prerequisite, not an authorization to deploy.
- **CAND-65 outage recovery:** the live executor no longer uses CAND-64's advisory admission lock. Fresh claims serialize on the registration row and refuse another unresolved invocation for the same job made since this executor started; a claim left by a previous executor keeps its unknown outcome but no longer blocks the next fire. This relies on running one executor at a time. A durable pending claim may resume through the atomic spawn fence; started and legacy unknown outcomes stay unresolved, never abandoned or retried on inference. An observed terminal result is retried in the same process without respawn. See [`docs/cand-65-recovery.md`](../docs/cand-65-recovery.md). This bounded recovery does not accept or deploy the held `fix/cand-64-ownership` branch or close CAND-64's cross-executor outcome recovery.
- **Logs:** `journalctl --user -u candybar-executor -f`.
- **Jobs' environment:** the unit's `PATH` leads with the repo `.venv/bin`
  (python + `candybar_sdk`) and the mise shims (node, ...). Secrets reach jobs
  from the user manager's environment or `op` inside the job, never the repo.

### Runner kinds on the host (Story 7.3, AD-18)

The executor starts a candybar as an `exec` argv or a `systemd` unit (README,
"Runner kinds"). The systemd runner depends on two things this directory ships:

- `candybar-unit-holder.service`, enabled and running. systemd 257 collects a
  successful oneshot the moment it stops, accounting included; the runner
  maintains `~/.config/systemd/user/candybar-unit-holder.service.d/60-held-units.conf`
  (one `After=<unit>` per candybar-started unit) so each stays loaded long enough
  to read `MemoryPeak` and `CPUUsageNSec`. It never needs a restart.
- the per-unit drop-in `<unit>.d/50-candybar.conf`, written by the runner on the
  first start of a unit (one `daemon-reload`, which does not touch running units).

Neither is something to edit by hand; the runner restores both if they drift.
The host runner's disposable regression:

```bash
CANDYBAR_TEST_RUNNER_FIXTURE=1 uv run pytest -q tests/test_runner_systemd_fixture.py
```

It installs uniquely named transient user units, uses a separate holder, and
removes only its own units/drop-ins in `finally`.
Do not set `CANDYBAR_TEST_SYSTEMD=1` on an operator host for this check: the
older live suite uses the production holder. The fixture's unheld oneshot is a
negative control for the systemd 257 accounting-GC behavior; its held jobs test
preserved `EnvironmentFile`, `NoNewPrivileges`, `TimeoutStartSec` and native
`OnFailure=` without sending a notification. It tests the current checkout, not
the deployed executor. A first install or repaired drop-in needs a reload;
unchanged starts rewrite only the invocation env file (no per-run reload).
Retiring a migrated unit's timer leaves its drop-in and holder line in place
(harmless). The canaries `deploy-smoke-exec` and `deploy-smoke-systemd` are the
live proof of both kinds after a redeploy (`candybar run <id>`; no side effects; manifests in `deploy/smoke/`, registered with `candybar register`).

### The hermes runner on the host (Story 7.4, AD-19)

The `hermes` runner invokes `hermes -p <profile> cron run <job_id> --wait
--timeout <seconds>` on the host, via `PATH` or `CANDYBAR_HERMES`. Its stdout's
final `cron-run-result` line refines exit-code failure with the attempt error
and input + output token count; without a usable line the process outcome wins.
Hermes is requested to wait up to the timeout (default 3600s), but current
Hermes does **not** enforce it while the inline trigger is still running;
its deadline is checked only after the trigger returns (CAND-36 upstream
blocker). Independently, the Candybar executor kills the CLI after the
requested timeout plus 60s and records the process failure, not a Hermes
`cron-run-result` timeout. Verify the running gateway has the external-pin
code before any fleet cutover. The historical wave 7.17 restart is not an
instruction to restart it for this verification. `deploy/smoke/hermes/` is a
transport-only no-agent canary, not proof of agent-mode delivery or monitor
gates. For no-agent migration, use an `exec` runner directly with an
`on_failure` argv to preserve `failure_deliver` (README, "Runner kinds").

## Host steward (steward-contract.md section 4)

`host/candybar-steward.service` runs `candybar daemon --roles steward` from the
repo checkout's `.venv`: an event-driven worker, not a clock. It attaches the
`candybar-steward` durable on `BLOODBANK_COMMANDS` (filter
`bloodbank.cmd.cron.candybar.steward`, disjoint from the executor's), runs at
most two tasks at a time, and is schema-gated like the executor (it consumes
nothing until the registry's alembic head matches its checkout).

| file | role |
|---|---|
| `host/candybar-steward.service` | the unit (linked into `~/.config/systemd/user`) |
| `host/run-steward.sh` | `ExecStart`: execs the steward role from `.venv` |
| `host/steward.env.template` | `DATABASE_URL` and `CANDYBAR_JEV_KEY` as `op://` references (by item UUID) |
| `steward/templates/{enrich,fix,evaluate,refactor}.md` | the versioned prompts (front matter `template_version`) |

- **OpenCode:** the steward drives the user's OpenCode background service
  over its v2 HTTP API, reading the URL and Basic-auth secret from
  `~/.local/state/opencode/service.json` (the file the `opencode` client
  maintains; the URL moves when the service restarts) on every session.
  Models: `automaticai/auto` for evaluate, `automaticai/auto/fast` for the
  rest. Budgets: enrich 15 min, evaluate 20 min, fix and refactor 30 min,
  then the session is interrupted and the task fails. Enrich and evaluate
  sessions deny the edit/write/patch tools and subagent delegation (OpenCode
  `permissions`: `edit`, `write`, `patch`, `subagent`, `task`).
- **Jev:** enrich's project classification uses the steward's own LiteLLM
  virtual key on the jev-litellm ingress (alias `candybar-steward`, $1/day,
  120 rpm; vault item `icxowfdsbslgo2yyqfxuxhqaym`). The job's own checkout
  (the ledger repo's, or the runner's home when the ledger entry lives in this
  repo) that is a pjangler project wins without a Jev call.
- **Reports:** evaluate writes
  `~/code/DeLoDocs/Reports/<date>/candybar-evaluate-<name>-<HHMM>-<task8>.{md,json}`
  and `mc cp`s both to `delo/daily-reports/<date>/` (the unit's PATH has
  `/usr/local/bin/mc`).
- **Failures** never wedge the consumer: any exception fails the task with an
  `error`; the command is acked once that is recorded (nak'd and retried when
  the write fails). A redelivered command whose task is `running` (the steward
  died mid-task) is failed as abandoned, never re-run. On startup the steward
  fails every task left `running` and every `queued` one older than the
  command stream's max_age (24 h), and logs it
  (`steward: startup reaper failed N task(s)`).
- **Cancel:** `candybar steward cancel <task-id>` fails a queued or running
  task ("cancelled by operator"), settles a follow-up's evaluation, and
  interrupts its OpenCode session (it says when the interrupt failed; the
  steward then stops the run within a minute).
- **Changes:** a fix is proven by one manual run; a refactor is never run
  by the steward (its next scheduled fire proves it). Fix and refactor run
  one at a time per repo. The ledger repo's checkout is looked up by git
  remote in `~/docker`, `~/.agents`, `~/.hermes/hermes-agent`, `~/HeyMa`
  and `~/code` (two levels), once per process: restart the steward after
  cloning a repo a job lives in.
- **Logs:** `journalctl --user -u candybar-steward -f`; the task list is
  `candybar steward tasks --active`.

`host/install.sh` renders `~/.config/candybar/steward.env` beside
`executor.env`, links and enables the unit, and restarts it with the executor.
A pair deploy therefore restarts all three: the container (migrations), then
`systemctl --user restart candybar-executor candybar-steward`.

## Off-candybar watchdog (Story 7.6, AD-22)

`watchdog/` is a `systemd --user` timer (every 2 min) that watches candybar
from OUTSIDE candybar — never registered as a candybar (CI gate:
`scripts/check-watchdog-not-a-candybar.sh`). It checks `/healthz`, that the
every-minute `watchdog-canary` candybar (`deploy/smoke/watchdog-canary/`)
finished within 3 minutes, and that `candybar-executor.service` is active;
pages ntfy once per outage and once on recovery; touches an ok-stamp that
infra-doctor's `candybar-watchdog-alive` file_age probe watches. Install with
`deploy/watchdog/install.sh`; details in `deploy/watchdog/README.md`.

### Deploying (a pair)

Any change that touches the daemon redeploys both halves, container first, so
a new migration is applied before the executor's guard looks. For CAND-64/0011,
the required [stop-and-drain rollout fence](#host-executor-story-72-ad-17)
precedes the container step; this generic order alone is not safe:

```bash
~/docker/stacks/_lib/op-inject.sh deploy/.env.template deploy/.env   # gitignored, mode 600
docker compose -f deploy/compose.yml up -d --build                   # control plane (+ alembic upgrade head)
systemctl --user restart candybar-executor candybar-steward          # host roles, same git SHA
```

The first time on a host, `deploy/host/install.sh` does the unit installs and
the restart. A change to the registry (a new migration, such as 0006's `runner`
column, 0007's `enabled` flag, 0008's archive flag or 0010's `cpu_seconds`
column and `candybar_costs` table, profiles and steward
tasks) is why the order is container first. Then prove it: `curl -s https://candybar.delo.sh/healthz`, and
the next minute tick must show a `deploy-smoke` invocation
(`journalctl --user -u candybar-executor` or
`GET /candybars/<id>/invocations`).

After 0010 (the cost aggregate, README "Cost") run `uv run candybar cost
--refresh` once: it fills `candybar_costs` for every candybar from the runs
already recorded, and from then on the executor keeps each row current when
one of that candybar's invocations finishes. `GET /candybars` carries a
non-null `cost` on every candybar before and after that backfill (an
unaggregated one reads `unmeasured`). The executor and steward hold at the
schema guard until the container's `alembic upgrade head` has run, so a
host restart before the container is up just waits.

Rollback to the single-container shape: `systemctl --user disable --now
candybar-executor`, then restore the pre-7.2 `deploy/compose.yml` (the
executor role starts again with no `--roles` flag).
