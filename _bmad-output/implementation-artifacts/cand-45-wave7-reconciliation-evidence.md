# CAND-45 — Wave 7 reconciliation checkpoint (not acceptance)

2026-11-29; branch `cand-45-wave7-reconcile-20261129`, base `7f618e8`.
This correction supersedes the acceptance claims in candidate `e46f397`, which
independent review **rejected**. Only this document and the non-frozen spec
change log are changed. No application code, ledger, owner repo, runtime,
credential, ticket or service activation changes.

## Acceptance status

| AC | Checkpoint |
|---|---|
| 1 | Nine entries reconciled below. Handoff/archive/pause preserved. Historical verify bookkeeping is not causal parity or intended-effect proof. |
| 2 | Fresh Dec 2 definitions, global `/schedule/next`, and one-minute per-job next-fire windows match the contract; seven enabled jobs have expected UTC fires, scout paused and Claude archived have none. See Dec 2 supplement. |
| 3 | Nine native timers absent/inactive on clean-path readback. Seven non-decommissioned rollback recipes replay successfully against a fake systemctl; vm-health restored timer parses. This is not live rollback certification. |
| 4 | Pushed installer/docs provenance and three private installer cases verified. Installer intentionally preserves an already operator-enabled timer; it does not guarantee removal of every existing competing clock. |
| 5 | Dec 2 compares all explicit directives in eight retained service sources to pre-cutover revision and installed files, plus loaded allowlisted properties. Later OAuth timeout/accepted-exit changes are intentional owner changes, not migration preservation. Runner regression and unchanged vm-health ntfy function verified; see supplement. |
| 6 | **Incomplete.** Successful scheduled vault persistence is evidenced, but inherited manager credential source and scout display/browser environment are not proven. |
| 7 | **Incomplete.** First-fire bookkeeping joined below; bounded current effects distinguish mutations, no-ops and skipped runs. Allowances/scout causal parity and several historical/current effect joins remain missing. |
| 8 | Correction + scoped checks complete; independent re-review pending. Doctor is **not green**, wider ruff has pre-existing findings. Ticket remains incomplete. |

## AC1/2 — Registry and schedule reconciliation

Initial readback: `uv run candybar show <name>` for all nine at approximately
2026-11-29 09:41Z. CLI presents local EST timestamps; UTC conversions below
are explicit. Counts are a snapshot, not an effect receipt.

| Name | Ledger / API | Schedule / timezone | Readback distinction |
|---|---|---|---|
| newapi-allowances | decommissioned handoff / enabled | `*/5 * * * *`, UTC | Same UUID `01a1793a-d2a0-7070-b267-4f6d3e41a3b5`, tag `project:client-portal`; owner file `.candybars/newapi-allowances.candybar.toml`. Creation-time `enabled=false` does not sync runtime enablement. Recent successes do not alone prove collection. |
| newapi-vm-health | verified / enabled | `*/5 * * * *`, UTC | 9700 successes is runner outcome only, not a health or notification receipt. |
| newapi-db-pull | verified / enabled | `5 8 * * *`, America/New_York | 2026-11-28 08:05 EST = 13:05Z. |
| newapi-claude-token | decommissioned / archived | historical `*/30 * * * *`, UTC | 823 failures; retirement preserved, no reactivation. |
| newapi-oauth-connections | verified / enabled | `*/5 * * * *`, UTC | Success can mean sync/no renewal, or accepted exit 3/75; inspect payload evidence. |
| newapi-openrouter-sync | verified / enabled | `47 3 * * *`, America/New_York | 2026-11-29 03:47 EST = 08:47Z. |
| newapi-staff-sso | verified / enabled | `7 * * * *`, UTC | Local 04:07/03:07/02:07 EST are **09:07Z/08:07Z/07:07Z**, not 04:07Z/03:07Z/02:07Z. |
| newapi-token-watch | verified / enabled | `30 8 * * *`, America/New_York | 2026-11-28 08:30 EST = 13:30Z; no expiry/action in that run. |
| aai-free-scout | verified / paused | `37 4 * * *`, America/New_York | Last scheduled success 2026-11-12 04:37 EST = 09:37Z; skipped/not-viable results, not signup/deployment. |

All nine registry runner identities are `systemd`, `<name>.service`. Scout is
paused; its historical pause owner/reason is unknown in the inspected records.
**Preserve the pause:** this is a recorded observation, not a human blocker or
an invitation to resume. Allowances' owner file matches the existing UUID's
name/schedule/tz/runner; no new registration was created. A single `show` result
is not an exhaustive search for differently named duplicates.

Ledger deviations retained: jitter removal, boot re-arm removal and substitution
of Candybar misfire/backlog behavior for Persistent catch-up. Staff remains :07;
db-pull remains 08:05 local after the approximately 07:35 excluded dump (ordering,
not a completion dependency). No DST or schedule changes.

## AC3 — Clock and rollback proof boundaries

Correction reran `/usr/bin/systemctl --user is-enabled/is-active <name>.timer`
for all nine in a child with a clean PATH: **not-found / inactive** for each.
Ledger plan/cutover/verify histories record the completed transitions; the
migration engine's disabled registration → native retirement → activation order
is documented in `deploy/migration/README.md`. No transition was repeated.

Seven non-decommissioned rollback command lists were executed with **only a
fake systemctl**, private HOME/XDG_CONFIG_HOME, and vm-health's destination
redirected into scratch: vm-health, db-pull, oauth-connections, openrouter-sync,
staff-sso, token-watch and scout. All source paths existed and contained
`[Timer]`; all replays exited 0. This validates command/source availability,
not actual timer activation or API disabling. Decommissioned allowances and
claude-token entries are excluded and must never be rolled back.

vm-health's exact source is
`f337c6f7049094132085b332604f24c974d8de1a:gateway/ops/systemd/newapi-vm-health.timer`.
The ledger restores it to the user unit directory before daemon-reload and
enable-by-path. Restored bytes SHA256:
`4011ec0dd49b2a2671ee4dbbde0c53d4617ca01d6179d51cf97244eff792f81b`.
`systemd-analyze --user verify <private-restored-file>` exited 0; it also warned
about an unrelated dangling `code-tunnel.service` source. The source was removed
later by client-portal `0f79ec1d`; the ledger records recovery from git.

Actual recovery is **not authorized in this task**. Use the ledger migration
procedure if separately authorized. During an API outage, restoration can leave
both schedulers active; rollback is not a single-clock pass until the exact
Candybar registration is confirmed disabled and `disable_pending` clears.

## AC4 — Pushed owner-source provenance and installer execution

Read-only client-portal source snapshot actually executed:
`0071dc9f719752c979792468dc9fe3706d8c4f48` (confirmed ancestor of `origin/main`).
Its ancestors include:
- `f337c6f7`: original nine timer exclusions and retirement docs.
- `047b292c`: **later** oauth-recovery exclusion and decommissioned dangling-link
  cleanup. These must not be attributed to f337c6f7.
- `0f79ec1d`: removed vm-health timer; recovery source retained above.

README token-watch/host-automation enable sections and
`gateway/ops/OPENROUTER-PASSTHROUGH.md` install section point to Candybar and
state the wave's retired timers must not be re-enabled. Old historical prose
elsewhere is not a current activation instruction.

Private tests rerun in the correction (installer copied from the pinned git
snapshot, no live install):
- Fresh target: exit 0, 12 service links, zero timer links; fake daemon-reload only.
- Disabled stale db-pull/oauth-recovery timers + dangling claude-token service:
  exit 0, removed links, zero timers, 12 services; fake is-enabled probes + reload.
- Operator-enabled db-pull timer: exit 0, **preserves that timer intentionally**;
  removes the other stale/dangling links. No fake enable/start calls.

Thus reinstall does not add the retired clocks, but deliberately does not
force-disable an operator-enabled clock. Clock audits remain necessary.

### Reproducible private installer / rollback recipe

Save this block as `$TMPDIR/cand45-private-proof.py`, then from the candidate
worktree run `.venv/bin/python "$TMPDIR/cand45-private-proof.py"`. It needs the
existing PyYAML dependency. Only scratch paths are written; no real systemctl
is invoked. `systemd-analyze verify` only parses the private restored file.

```python
import hashlib
import json
import os
from pathlib import Path
import subprocess as sp
import tempfile
import yaml

owner = Path('/home/delorenj/code/client-portal')
sha = '0071dc9f719752c979792468dc9fe3706d8c4f48'
root = Path(tempfile.mkdtemp(prefix='cand45-proof-', dir=os.environ['TMPDIR']))
source = root / 'source'
paths = sp.check_output(['git', '-C', str(owner), 'ls-tree', '-r',
                        '--name-only', sha, '--', 'gateway/ops/systemd',
                        'gateway/ops/install-systemd.sh'], text=True).splitlines()
for name in paths:
    dest = source / name
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(sp.check_output(['git', '-C', str(owner), 'show', f'{sha}:{name}']))
bin_dir = root / 'bin'
bin_dir.mkdir()
fake = bin_dir / 'systemctl'
fake.write_text('''#!/usr/bin/python3
import json, os, sys
from pathlib import Path
a = sys.argv[1:]
with open(os.environ['RECORD'], 'a') as f: f.write(json.dumps(a) + '\\n')
if a[:3] == ['--user', 'is-enabled', '--quiet']:
    sys.exit(0 if a[-1] == os.environ.get('ENABLED_TIMER') else 1)
if a == ['--user', 'daemon-reload']: sys.exit(0)
if a[:3] == ['--user', 'enable', '--now'] and len(a) == 4:
    p = Path(a[3])
    sys.exit(0 if p.is_file() and '[Timer]' in p.read_text() else 50)
sys.exit(99)
''')
fake.chmod(0o700)

def fixture(name):
    home = root / name
    target = home / '.config/systemd/user'
    target.mkdir(parents=True)
    env = dict(os.environ, HOME=str(home), XDG_CONFIG_HOME=str(home / '.config'),
               PATH=f'{bin_dir}:/usr/bin:/bin', RECORD=str(home / 'calls.jsonl'))
    env.pop('ENABLED_TIMER', None)
    return target, env

ops = source / 'gateway/ops'
for case in ['fresh', 'disabled-stale', 'operator-enabled']:
    target, env = fixture(case)
    if case != 'fresh':
        for name in ['newapi-db-pull.timer', 'newapi-oauth-recovery.timer',
                     'newapi-claude-token.service']:
            (target / name).symlink_to(ops / 'systemd' / name)
    if case == 'operator-enabled':
        env['ENABLED_TIMER'] = 'newapi-db-pull.timer'
    sp.run(['/bin/bash', str(ops / 'install-systemd.sh')], env=env,
           capture_output=True, text=True, check=True, timeout=15)
    timers = sorted(p.name for p in target.glob('*.timer'))
    assert timers == (['newapi-db-pull.timer'] if case == 'operator-enabled' else [])
    assert not (target / 'newapi-oauth-recovery.timer').is_symlink()
    assert not (target / 'newapi-claude-token.service').is_symlink()
    calls = [json.loads(x) for x in Path(env['RECORD']).read_text().splitlines()]
    assert all(a == ['--user', 'daemon-reload'] or
               a[:3] == ['--user', 'is-enabled', '--quiet'] for a in calls)
    print(case, 'PASS', timers, 'service_links', len(list(target.glob('*.service'))))

jobs = yaml.safe_load(Path('deploy/migration/ledger.yaml').read_text())['jobs']
for job in jobs:
    if job['wave'] != '7.13' or job['status'] == 'decommissioned':
        continue
    target, env = fixture('rollback-' + job['candybar']['name'])
    for command in job['rollback']:
        command = command.replace('/home/delorenj/.config/systemd/user', str(target))
        sp.run(['/bin/bash', '-euo', 'pipefail', '-c', command], env=env,
               capture_output=True, text=True, check=True, timeout=15)
    calls = [json.loads(x) for x in Path(env['RECORD']).read_text().splitlines()]
    restored = Path(calls[-1][-1])
    assert restored.is_file() and '[Timer]' in restored.read_text()
    digest = hashlib.sha256(restored.read_bytes()).hexdigest()
    if job['id'] == 'systemd:newapi-vm-health':
        assert digest == '4011ec0dd49b2a2671ee4dbbde0c53d4617ca01d6179d51cf97244eff792f81b'
        sp.run(['/usr/bin/systemd-analyze', '--user', 'verify', str(restored)],
               check=True, timeout=15)
    print(job['id'], 'private replay PASS', digest, 'live_activation_tested=False')
```

## AC5 — Runner semantics, not payload proof

Selected loaded properties: vm-health `SuccessExitStatus=1`, timeout 3min;
oauth-connections `SuccessExitStatus=3 75`, timeout 10min; db-pull 15min;
staff-sso infinity; openrouter-sync/token-watch 5min; scout 4h. Transient
Candybar invocation EnvironmentFiles are present. Earlier selected hardening
properties were false/no; this is not an exhaustive historical directive diff.
No raw Environment values were requested. Existing vm-health ntfy behavior was
not changed or manually exercised; no test alert was sent.

`test_success_exit_status_maps_exit1_to_success` pins `Result=success` with
`ExecMainStatus=1` as success. The suite also tests genuine failed Result.
Do not infer vm-health's actual payload exit code from the aggregate success
counter or treat accepted OAuth exit 3/75 as proof of vault renewal.

## AC6 — Effective vault access versus manager attribution (incomplete)

A retained OAuth scheduled receipt and bounded journal window show refresh
persistence **before** channel sync (AC7). That supports effective vault access
and renewal/persistence for that invocation, not every green invocation.
`gateway/ops/aai.py:137-169` reads the canonical token file and replaces
`OP_SERVICE_ACCOUNT_TOKEN` when it contains a token. Consequently success
cannot establish that the credential came from the user manager. No token file
or raw manager environment was read in this correction.

Scout's unit comments describe manager-supplied DISPLAY/WAYLAND_DISPLAY, but
comments and memory consumption do **not** prove the environment reached a
scheduled browser child. Its last success was skipped/not-viable work. Inherited
credential provenance and scout display/browser delivery remain unproven.
Allowances' failure cause is unknown from the truncated receipt: no provider,
auth or missing-environment attribution is justified.

## AC7 — Historical first fires versus current effects (incomplete)

Historical ledger joins (not newly proven effects):

| Name | Recorded invocation / terminal time (UTC) |
|---|---|
| allowances | Original `5489318d-e9f2-5211-aa7b-49ea0885b505` success 2026-10-26; later re-cutover `22497904-8265-58d4-8714-2a40e52bd193` fail 2026-11-12 17:05:07Z. Its truncated exit-1 summary does not establish causal parity. |
| vm-health | `705d1f8f-e8f6-538e-8adf-7eb587cd0c8e`, 2026-10-26 17:25:04Z success. |
| db-pull | `64760ca4-3fa8-54c2-b847-85b5437d5419`, 2026-10-27 12:05:34Z success. |
| claude-token | `85a791f2-97a7-5745-be3d-0a2af8e3b8d9`, 2026-10-26 17:30:00Z fail exit 1; ledger records historical native-failure parity. 823 failures is a count, not independent same-cause proof; archive preserved. |
| oauth-connections | `0bb303bf-db5e-578b-9157-46005de78cae`, 2026-10-26 17:25:03Z success. |
| openrouter-sync | `67bcc953-ae5a-5cae-b961-edd28aae0ecb`, 2026-10-27 07:47:02Z success. |
| staff-sso | `e7826c7b-2140-570f-82e5-89cfe7402714`, 2026-10-26 18:07:05Z success. |
| token-watch | `94713e7f-f967-56be-befb-df23b3db9329`, 2026-10-27 12:30:01Z success. |
| scout | `40d2fe7f-ef5a-5d6c-a561-e64293133e52`: **start 2026-10-27 08:37Z, end 09:21:04Z**, 2644699ms (~44m), fail. Ledger's parity acceptance is bookkeeping, not same-cause acceptance. |

Current/retained effect receipts supplied by independent review; this correction
also re-read bounded journal windows for the five non-scout rows below, printing
only whitelisted literal-presence booleans, no raw log content. UUID/window joins
are the reviewer's retained references, not a fresh API invocation export here.

| Job / invocation | Retained payload result and limit |
|---|---|
| DB `c9008027-78c6-5e7b-b737-7312102d1b1e`, 2026-11-28 13:05–13:06:24Z | Pull + restore verification: 1190091 rows, 13 users, 33 channels, 156 tokens. Journal window contains restore and those counts; stronger than runner success alone. |
| OAuth `e94197b2-8195-582c-aedf-9bbe2fc24637`, 2026-11-28 00:00:07.938234Z | Refresh persisted before channel sync; subsequent sync/ok. Journal contains refresh/persist/sync/ok. Proves this renewal/persistence, **not manager credential source**. |
| OpenRouter `4fa7efdb-d0d5-50d4-8191-0f7ff6f16742`, 2026-11-29 08:47Z | 13 free-only routes checked/applied, 466 price cards written, no repricing required. Do not claim a price change. |
| Staff `a16bb7da-2303-5570-a237-6543a64c4ef9`, 2026-11-29 09:07Z | Existing staff rows enabled; root untouched per retained review receipt. Journal recheck contains enabled/staff but not the literal root. No new staff creation demonstrated. |
| Token-watch `a29a5c94-a91c-5518-8138-61e9b3b091ad`, 2026-11-28 13:30Z | `no member token expires within 14 days` — valid no-op, **no renewal/action**. |
| Scout `55375428-57bf-5a35-8967-8eaf2e050441`, 2026-11-12 | Three run records skipped/not_viable; **no signup/deploy** despite runner success. Remains paused. |

Scout causal mismatch: retained `20261027-0837-unorouter` failed at **integrate**;
pre-native Oct 24–26 runs had integrate=ok and failed at **deploy**. These are
not same-cause parity. The previous document's 13m runtime and same-failure
claims were wrong and are withdrawn. Allowances' later exit 1 lacks causal stderr;
`native_failing=true` does not repair that gap. Current allowances collection and
VM-health payload results still need effect receipts joined to scheduled UUIDs.

## AC8 — Real checks and visible failures

Correction commands run from candidate worktree unless noted:
- `uv run pytest tests/test_systemd_runner.py tests/test_migrate_ops.py tests/test_migrate_ledger_native.py -q`: exit 0, **124 passed, 7 skipped** (4.94s).
- `uv run ruff check tests/test_systemd_runner.py tests/test_migrate_ops.py tests/test_migrate_ledger_native.py`: exit 0, all checks passed.
- `uv run ruff check tests/ --output-format concise`: exit 1, **3 existing findings**: `test_autosync.py:598` RUF059, `:634` I001; `test_usage_portability.py:3` I001.
- `uv run ruff check . --output-format json`: exit 1, **102 findings**: 98 under agents, 3 under tests, 1 `scripts/export_usage.py:3` I001. No out-of-scope lint fixes.
- Three private installer cases + seven rollback command replays: passed. The
  **embedded recipe itself was extracted and executed successfully**, not only
  the reviewer's transient script. Restored vm-health parse: exit 0, unrelated
  code-tunnel warning above.

**Earlier doctor result withdrawn:** the previous installer exported its fake
systemctl into the persistent terminal PATH; its log subsequently recorded
list-units. The unavailable-inventory audit was therefore nonrepresentative,
not evidence that real systemd inventories were unavailable.

Rerun from **base checkout `/home/delorenj/code/33GOD/candybar`** in a clean child:

```bash
env -u FAKE_SYSTEMCTL_LOG -u XDG_CONFIG_HOME \
  PATH=/home/delorenj/.local/bin:/usr/local/bin:/usr/bin:/bin \
  uv run candybar doctor --repo . --live --json
```

Result **exit 2, status unknown**, repo pass; real inventories **27 user / 26
system timers**. Machine violations (not hidden or disabled):
- `systemd:system:update-notifier-download.timer`
- `systemd:system:update-notifier-motd.timer`

Machine unknown:
`hermes:earshot-pm:b0a35860840f: external execution has no enabled Candybar owner`.
Remote hosts/other users' private crontabs/n8n not audited. Owner routing for
policy findings is CAND-50/infra and earshot respectively; no exemption added.

Not run: full pytest, any live install, activation/migration/register/resume,
manual job fire, credential read/change or daemon restart. Independent re-review
is still required before parent landing; ticket is not ready to close.

## Outstanding AC6/7 evidence — client-portal owner, read-only recovery

No human question or scout resume is needed to retain an honest checkpoint.
Client-portal owner can recover existing evidence without scheduling anything:
1. Run `uv run candybar history --help` and `uv run candybar show --help` in the
   base checkout; use documented read-only history/show commands to retrieve
   scheduled UUIDs. Do not infer effects from registration, success or memory.
2. For each UUID's UTC start/end, read a **bounded** retained unit journal, e.g.
   `journalctl --user -u newapi-oauth-connections.service --since '2026-11-28 00:00:00 UTC' --until '2026-11-28 00:01:00 UTC' -n 500 --no-pager -o json`.
   Parse in memory; emit only allowlisted timestamps, status names, aggregate
   counts and presence booleans. Never publish raw logs, tokens or Environment.
3. Correlate existing allowances observation artifacts and VM-health payload
   outcomes to scheduled UUIDs; recover native stderr and matching scheduled
   stderr for allowances causal parity. If absent, keep the gap (do not run jobs).
4. Inspect retained scout run records for actual browser/display evidence and
   signup/deploy outcome, preserving the known integrate-versus-deploy mismatch.
   Skips do not demonstrate browser environment or delivery. Leave scout paused.
5. Manager attribution needs retained **secret-free source provenance** before
   aai.py's file override, or a source-supported historical receipt; a successful
   vault write alone is insufficient. If no such retained proof exists, AC6
   remains incomplete; any future instrumentation/change needs separate authority.

## Independent-review finding resolutions

- **F1:** Removed success-count/memory ⇒ effect/env claims; separated refresh,
  sync-only, accepted statuses, no-ops and skipped scout runs. AC6/7 incomplete.
- **F2:** Corrected scout 44m start/end and integrate/deploy mismatch; removed
  allowances provider/env attribution and unproven causal parity.
- **F3:** Reran lint; exact targeted pass and broader 3/102 failures visible.
- **F4:** Isolated clean child PATH; invalidated contaminated audit; recorded
  real 27/26 counts, both bypasses and earshot unknown without fixing them.
- **F5:** Corrected installer commit attribution; pinned executed source;
  reran all three private cases/seven rollback replays; durable recipe above.
- **F6:** Corrected local-to-UTC conversion; accepted pause as observation,
  removed invented owner-confirmation/resume ask; companion spec corrected.

## Dec 2 read-only recovery supplement

Live ticket read first at 11:12Z: eight ACs, In Progress, no hold/relation.
Restrictions remain in force. The clean owned branch was merged with
`git pull --no-rebase origin main` before edits; merge commit
`ffa7f5a4ed0d5f811ea37ebfdab711e4483c9cdc` includes main `6459b17`.
Only this document and the spec change log are edited; no ledger, policy, owner
repository, credentials, live installs, manual invocations or lifecycle mutations.
The following fresh evidence supplements, rather than rewrites, the Nov 29 record.

### AC1/2/3 — fresh definitions, next fires and clocks

At **2026-12-02 11:17:19Z**, GET `/candybars` returned exactly nine original
names, each with its original systemd runner identity. A full list was filtered
by the nine exact names; this does not exclude an alias with a different name.
Allowances retains UUID `01a1793a-d2a0-7070-b267-4f6d3e41a3b5` and
`project:client-portal`; scout remains disabled/unarchived, Claude disabled/archived.
GET `/schedule/next` explicitly returned `deploy-smoke` at **11:18Z** (global
next, not falsely attributed to a Wave 7 job). Per-job next-fire reads used the
production `next_fire` helper from the next whole minute, followed by GET
`/schedule?from=<expected>&to=<expected+1 minute>` and exact candybarId filtering.
This bounds the read without an oversized registry-wide daily schedule query.
All seven operating job rows matched the helper and committed contract:

| Job | Next UTC fire returned by schedule API |
|---|---|
| allowances, vm-health, oauth-connections | Dec 2 11:20Z |
| db-pull | Dec 2 13:05Z = 08:05 EST |
| openrouter-sync | Dec 3 08:47Z = 03:47 EST |
| staff-sso | Dec 2 12:07Z |
| token-watch | Dec 2 13:30Z = 08:30 EST |
| scout / Claude-token | no future row in queried minute; disabled / archived |

All nine explicit `/usr/bin/systemctl --user is-enabled/is-active <name>.timer`
reads again returned **not-found / inactive**, exit 4 for each verb. No transition
is outstanding and no rollback was performed. Original rollback safety limits
and decommission exclusions above still apply.

### AC4/5 — source versus installed versus loaded service directives

Read-only `git ls-remote origin refs/heads/main` for client-portal returned
`25485c00542508708f1c365a605d237bcb7dec62`, equal to its current HEAD;
`git merge-base --is-ancestor 0071dc9f719752c979792468dc9fe3706d8c4f48
25485c00542508708f1c365a605d237bcb7dec62` exited 0. Thus the executed installer
snapshot remains published, not merely a cached local ref.

For each of the eight retained services (including paused scout, excluding
removed Claude-token), all explicit non-comment directives were parsed by
section/key preserving repeated values, comparing original owner source
`f337c6f7049094132085b332604f24c974d8de1a` to current owner HEAD and installed
`~/.config/systemd/user/<name>.service`. All eight installed files match current
source directives and share the source inode. Complete changed-key sets:

| Service | Original → current explicit changed keys |
|---|---|
| db-pull, allowances, vm-health | Environment |
| openrouter-sync, staff-sso | Environment, ExecStart |
| oauth-connections | Environment, SuccessExitStatus, TimeoutStartSec |
| token-watch, scout | none |

Environment values were neither printed nor copied. Later PATH/op-router owner
work is recorded in `fc3412ea` and staff's `0d2f9e0d`; OpenRouter's payload
change is recorded in `60c213bb`. OAuth's accepted exits were added in
`047b292c`, and timeout changed **240 → 600 seconds** in later owner work.
These are disclosed intentional post-cutover changes, not a claim that the
original settings stayed byte-identical. No historical explicit EnvironmentFile,
OnFailure or hardening directive was removed in these changed-key sets.

Loaded allowlisted properties were read for all eight: EnvironmentFiles has the
optional Candybar invocation file, OnFailure is empty; TimeoutStartUSec is
15min db-pull, 5min OpenRouter/token-watch, infinity staff, 4h scout,
3min allowances/vm-health and 10min OAuth. SuccessExitStatus is `1` for vm-health,
`3 75` for OAuth and empty for the others. PrivateTmp/PrivateDevices,
ProtectKernelTunables/Modules/ControlGroups/Home/System, NoNewPrivileges,
LockPersonality, MemoryDenyWriteExecute, RestrictRealtime/SUIDSGID are no;
RestrictAddressFamilies is unrestricted. CapabilityBoundingSet is the full
manager default. These are observed defaults, not newly imposed hardening.
This comparison covers explicit source directives plus these loaded properties,
not every implicit systemd default or a historical manager environment snapshot.

The `Effects.notify` implementation in `gateway/ops/cloud/vm-health.py` matches
its f337c6f7 version exactly (extracted function SHA256
`d13bcd6d1119861f0da2f424b61a25acafd5f68ba0cd5f67de1109449305aff0`),
including `ntfy-alert`, title/priority and `--tags cloud`. No alert was sent.

### AC7 — new intended-effect joins, not green-counter inference

| Scheduled invocation | Fresh bounded journal evidence |
|---|---|
| allowances `2f3466a5-80c9-5ff7-837b-9cfe6aead929`, Dec 2 11:15:00.048078–11:15:06.830846Z; **fail exit 1** | Five journal records; parsed payload summary has **4 windows**, statuses **4 ok, 1 credential_error, 2 unfunded**, observed_at **11:15:00.115723Z**. This is partial collection, not a healthy complete collection. Installed `collect-allowances.py:819–827` enqueues before printing this summary; the summary supports successful local enqueue control flow, not independent remote bus delivery. No provider names/account IDs/secrets published. |
| vm-health `48ffaaa3-cf4c-5f4a-9a14-9383735af53d`, Dec 2 11:15:00.301966–11:15:04.006008Z; **success exit 0** | Six journal records; exact payload literal `every container is up and healthy; the public endpoint answers through Caddy`, transfer/memory notes, no `PROBLEM ` prefix. `~/.local/state/automaticai-gateway/vm-health/last-run` contains **2026-12-02T11:15:03Z**, inside this invocation. Proves this health outcome and deadman update; not a notification-delivery test. |

GET original allowances UUID `5489318d-e9f2-5211-aa7b-49ea0885b505` confirms
scheduled success, Oct 26 17:25:00.056669–17:25:06.003740Z, no retained stderr.
GET later `22497904-8265-58d4-8714-2a40e52bd193` confirms scheduled failure,
Nov 12 17:05:00.266539–17:05:07.328716Z, stderr present but no causal
`allowance collection failed`, Traceback, unavailable, unauthorized, 401 or 403
literal. Exact bounded journal reads for both return **0 records**, as does
native Oct 24–26 before 17:25Z (bounded to 100 records). The current credential
error cannot be retroactively assigned to either historical run.

### Concrete remaining dependencies — not a generic owner handoff

- **Historical allowances parity:** recover an existing archived unit journal
  or collector summary covering **Nov 12 17:05:00–17:05:08Z** and a comparable
  pre-cutover native failure. The local user journal has neither; the API's
  truncated stderr lacks cause. Oct 26's original invocation succeeded and must
  not be substituted for the later failed re-cutover. Without an archived log,
  this historical causal comparison cannot be recreated by a future job run.
- **Manager credential provenance (AC6):** existing `gateway/ops/aai.py:137–169`
  overrides inherited OP_SERVICE_ACCOUNT_TOKEN from the canonical file. Neither
  successful OAuth persistence nor current service definitions identify its
  historical source. Needed artifact: a retained secret-free per-invocation
  source-selection receipt before that override for OAuth scheduled UUID
  `e94197b2-8195-582c-aedf-9bbe2fc24637` (Nov 28 00:00Z), or equivalent historical
  process provenance. None was found in the
  inspected records. If none exists, owner must decide whether to authorize
  future secret-free instrumentation and revise the historical-evidence gate;
  future instrumentation cannot manufacture past provenance. Do not read tokens.
- **Scout browser/display and causal mismatch (AC6/7):** concrete retained path
  `~/.local/state/automaticai-gateway/free-scout/runs/20261027-0837-unorouter/`
  contains `run.json`, `signup.result.{json,log}`, `apikey.result.{json,log}`,
  `integrate.result.{json,log}`, and `spec.json`. Signup log mentions kapture but
  contains no DISPLAY/WAYLAND_DISPLAY literal; that mention is not delivery
  proof. Recover a retained browser/desktop child environment-presence receipt
  joined to that run, if available. Native Oct 24–26 deploy failure versus this
  integrate failure is a known different cause, not merely a missing label.
  Last `20261112-0937-public-ai` and other Nov 12 records remain skipped/not_viable.
  Owner must choose acceptance of documented different-cause historical failure
  or a separately authorized future evidence contract; **do not resume scout**.

AC1–4 are supported subject to the explicit alias/rollback/private-fixture limits;
AC5 now has comprehensive explicit-source comparison and observed later changes.
AC6/7 remain incomplete, and AC8 awaits independent exact-candidate review.
No owner ticket/relation/label was created by this worker.

### Dec 2 checks and limitations

- `uv run pytest tests/test_systemd_runner.py tests/test_migrate_ops.py tests/test_migrate_ledger_native.py -q`: **124 passed, 7 skipped**, 4.98s; exact three-file ruff: **all checks passed**.
- Embedded private recipe extracted and executed again: three installer cases,
  seven rollback replays pass; vm-health parser exits 0 with the same unrelated
  dangling code-tunnel warning. Fakes remain child-local, never exported.
- Actual doctor from base in clean child PATH: **exit 2 unknown**, repo pass;
  registry **254**, user timers **27**, system timers **26**, crontab **11**,
  Hermes **22**. Both update-notifier-download/motd timer violations and
  `hermes:earshot-pm:b0a35860840f` ownership unknown remain visible, unchanged.
- `uv run ruff check . --output-format json`: **exit 1, 113 findings**
  (109 agents, 3 tests, 1 scripts). No candidate Python edits or lint fixes.
- Full `uv run pytest -q` **attempted, not completed**: timeout exit 124 at
  65 seconds around 58%, with multiple failing cases already visible; no final
  counts/tracebacks and no baseline attribution are claimed. A bounded `-q -x`
  retry also timed out at 20s before any traceback. `tests/test_api_cli.py`
  diagnostic selection does not exist (exit 4, no tests). Do not report full
  suite green or label failures pre-existing without exact-base reproduction.
- Read-only probes retained in profile scratch as `cand45-dec2-recover.py` and
  `cand45-dec2-effects.py`; output contains allowlisted metadata/aggregates only.
  No live installer, job run, migration/register, pause/resume, credential read,
  raw environment output, client send, spend or service restart was performed.
