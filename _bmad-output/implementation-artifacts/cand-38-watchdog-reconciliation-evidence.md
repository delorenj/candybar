# CAND-38 — Story 7.6 watchdog reconciliation and repair evidence

Date: 2026-11-29 (America/New_York). Branch:
`cand-38-watchdog-reconcile-20261129`, base **a2e85880d28148f7e2b562144df69c123ccd4863**.
Ticket: CAND-38, project `1487cbf0-6cfb-4a51-ae35-fa451fe42bf7`, workspace `33god`.
No ticket mutations, production drill, install, registration, service control,
real alert send, other-repo edits or scheduling-policy changes were performed.
All failure injection used private tools/state under profile scratch.

## Review correction / source provenance (AC1)

The first evidence-only candidate **c2444bb was rejected** by independent
review `sa-0-b24c2fcf`. Its claims that no code changes were needed and that
the original 12 tests covered all the required failure/transition cases were
incorrect. The existing timer/canary/probe are retained, not rebuilt, but
this revision repairs demonstrated watchdog and safeguard defects:

| Finding | Reproduction and candidate repair |
|---|---|
| F1 high: valid response + `BROKEN` stamped green | Reproduced the reviewer's unchanged adversarial test before edits (failed), then after repair (passed). Curl pipes original response bytes directly into `jq -s -e`; pipeline status under `pipefail` rejects transport or parser failure before any extracted fields are consumed. Exactly one document and expected shapes are required. Fresh pending and startedAt wedged-run semantics remain. |
| F2 high: gate missed legal manifests | Reproduced the reviewer's hidden singleton test before edits (failed), after repair (passed). Gate now imports the **actual** `candybar.project.load_file` loader; scans hidden/unignored legacy, aggregate, singleton and implicit-file-name definitions plus JSON registration names. Legal single quotes/table-key quoting and JSON escapes are parsed, not approximated by regex. Missing scanner or parse/loader errors are non-green. |
| F3: unsupported coverage claims | Original API failure knob broke definitions first, never reaching invocations; only healthz repeated failures, executor recovery, and fresh-no-stamp failure were asserted. Updated harness uses independent endpoint exits and request traces. Committed parameterized regressions now seed a prior stamp, repeat every failure three times, check unchanged mtime, recover twice, and assert one DOWN/one RECOVERED. Sender-failure and atomic-write sensitivity regressions added. |
| F4: live paging claim | Corrected spec pointer and this evidence: live healthy observations do **not** prove pages arrived. Historical drill assertions, source inspection, isolated committed tests and scratch probes are labeled separately below. |
| R1 high, re-review of 1f552d1: Bash stripped raw NUL corruption | Reproduced all four NUL cases before repair. Raw bodies no longer enter Bash variables: a direct curl→jq pipe validates original bytes with `pipefail` retaining both statuses. Internal/trailing raw NUL on both endpoints now fails; direct jq rejection of the same bytes is a committed control. No stripping or temporary response files. |
| R2 medium, re-review of 1f552d1: GNU date rebased relative inputs | Reproduced whitespace, `now`, `0 seconds ago` before repair. jq requires a complete absolute API timestamp (`YYYY-MM-DDTHH:MM:SS[.fraction](Z|±HH:MM)`) before date conversion. All three malformed inputs now fail. Sixteen positive combinations preserve seconds/fractional, Z/zero/negative/positive offset and success/pending forms. |

The unchanged follow-up reviewer file first produced **7 failed, 3 passed**
on 1f552d1. Its 10 cases and the original two reviewer repros all pass after
this bounded source/test repair. F2–F4 and AC7's missing-proof fallback were
accepted by the re-review; no gate, policy or live-runtime expansion was made.

Existing delivery source handles:
- **ef68bc2**: watchdog units/script/installer, canary and AD-22 gate.
- **a319ad4**: reviewed startedAt/wedged-run fix and atomic state writes;
  historical Story 7.6 spec/review assertions (not retained subscriber receipts).
- **e57e661**: Linux-only/Mac-no-watchdog documentation.
- infra **4ad8869**: owning `infra-doctor/config/probes.yaml` file_age probe;
  read-only `git fetch`/ancestry verified it is on `origin/main` in the first pass.
- Candidate source changes: `deploy/watchdog/candybar-watchdog.sh`, gate shell
  wrapper plus Python loader consumer, watchdog tests, inert fixture files,
  CI fixture step, operational README and evidence/spec notes. No prohibited
  scheduling-policy file or other repo was changed.

## AC2 — Independent, page-only Linux watchdog

Read-only observations **2026-11-29 01:58 EST**, from the original main
checkout (candidate source has not been deployed):
- `systemctl --user is-enabled candybar-watchdog.timer` → `enabled`;
  `is-active` → `active`; `list-timers` LAST 01:58, NEXT 02:00.
- `systemctl --user cat candybar-watchdog.timer`: `OnCalendar=*:0/2`,
  `Persistent=true`. `~/.config/systemd/user/candybar-watchdog.{timer,service}`
  are symlinks into the **main checkout** `deploy/watchdog/`. The candidate
  worktree is separate, so edits here do not change the live script.
- Checked-in oneshot `Type=oneshot`,
  `ExecStart=%h/code/33GOD/candybar/deploy/watchdog/candybar-watchdog.sh`.
- `GET https://candybar.delo.sh/candybars` filtered for exact name
  `candybar-watchdog` → **0 rows**. `watchdog-canary` and the unrelated
  `crank-watchdog` row existed; neither was recreated/changed.
- Source inspection: the watchdog calls `is-active`, not restart/remediation;
  writes only its private state/stamp and invokes the notification sender.
- The exact existing AD-22 exception and Linux-only boundary remain intact.
  No new clock or exception. Current doctor approves this watchdog identity,
  while retaining unrelated violations and unknowns (AC8).

## AC3 — Three checks, fail-closed responses and startedAt semantics

Candidate checks remain healthz HTTP 200, newest canary invocation and active
`candybar-executor.service`. Health failure skips redundant canary reads;
executor status is still checked independently.

The candidate validates complete response bodies and expected shapes before
consuming fields: definitions must be one array of objects with name/id;
invocations must be one object containing an array of invocation objects
with an absolute API start timestamp and an explicit null-or-string result.
Raw response bytes pipe directly into jq; `pipefail` rejects either curl or
parser failure, even if a prefix could produce usable fields. No raw body
enters a lossy Bash variable. Empty/malformed/wrong-type data and internal/
trailing raw NUL cannot advance the stamp. Start timestamps must match the
absolute API shape before GNU date conversion: whitespace and relative
expressions fail rather than becoming the observation time. Missing,
unparseable or future dates fail; start age >180s fails. Result `success`
or a genuinely null (pending) result
may pass only while fresh; strings `"none"`/`"null"` are not pending.

**Frozen wording reconciliation:** frozen intent says “finished within 3
minutes.” The a319ad4 review accepted newest-row **startedAt** age instead:
a wedged pending row must age out even if finishedAt never appears. Frozen
intent remains untouched; source/README explain the accepted behavior.
Fresh pending may pass the watchdog, but only a real scheduled terminal
success proves AC4. This revision does not revert the accepted guard.

Committed tests:
- `tests/test_watchdog.py`: original 12 tests retained, corrected endpoint
  failure seam; real jq/date, private curl/systemctl/ntfy/state.
- `tests/test_watchdog_regressions.py`: **40 failure cases**, each with
  all-green setup, pre-existing stamp aged to a fixed nanosecond mtime,
  three failing runs then two healthy runs. Includes HTTP error and curl
  timeout exit 28 with no network; endpoint-specific HTTP/timeout exits even
  after valid partial body; malformed JSON, trailing junk, multiple documents,
  empty/wrong-type/wrong-row bodies and internal/trailing raw NUL on **both**
  endpoints; absent canary/rows; timestamp/result errors including whitespace
  and relative-date inputs; stale/wedged rows; inactive executor. Invocation
  endpoint request counts prove these cases actually reached that endpoint.
- Sixteen positive timestamp cases preserve success/pending across seconds
  and fractional forms with `Z`, `+00:00`, `-05:00`, `+05:30` offsets.
- Same file: sender-failure log contract and positive atomic replacement test
  plus two direct-write negative mutations (AC5).

These are isolated consumer tests, not live network-failure or delivery proof.

## AC4 — Real scheduled canary effect (bounded live observation)

Committed `deploy/smoke/watchdog-canary/candybar.toml` still specifies
`watchdog-canary`, `* * * * *`, exec `["/bin/sh", "-c", "true"]`, timeout 30,
`noise = true`. No trigger/register was needed.

Readbacks at **2026-11-29 06:58 UTC**:
- Canary id **01a1791e-76b9-7883-b301-dbc3cfae6588**.
- `CANDYBAR_API_URL=https://candybar.delo.sh uv run candybar show watchdog-canary`:
  enabled, UTC every minute, noise yes, matching exec argv/timeout;
  48362 invoked/48362 succeeded. List/detail endpoints omit runner;
  CLI show reads the definition as well, and supplied the runner readback.
- Invocation **24f2ae31-1b80-5e17-8ffa-9167905a8c86**:
  trigger `scheduled`, result `success`,
  started **2026-11-29T06:58:00.076758+00:00**,
  finished **2026-11-29T06:58:00.098990+00:00**. It was 18–39 seconds old
  during these reads (well within 180s); the preceding minute also succeeded.

This is bounded real heartbeat → dispatcher → bus → executor → registry/API
terminal-effect proof at that time, not merely a registration or pending row,
and not a deployment receipt for the revised candidate.

## AC5 — Isolated transition, stamp and atomic-state regressions

`test_failure_suppression_stamp_and_recovery` asserts for **every** one of the
40 injected failures: normal exit 0; one DOWN attempt naming healthz/canary/
executor across three failing runs; seeded stamp mtime unchanged; state fail;
one RECOVERED across two healthy runs; stamp advances; failing file removed.
The existing healthy and fresh-pending tests assert silence.

`test_sender_failure_logs_attempt_not_delivery`: captured sender exits 1;
script logs `page send failed (candybar DOWN)`, exits 0 and records fail.
Persistent failure does not retry the send. Recovery attempts/logs likewise.
Captured calls count **attempts**, never subscriber delivery. This preserves
the accepted send-failure contract rather than introducing retry behavior.

`test_atomic_replace_preserves_complete_records`: hardlinks retain the prior
complete `state` and `failing` records after production tmp+rename replacements;
new paths contain updated records, tmp files are gone. Two committed
sensitivity tests mutate **only a private script copy**, separately replacing
state and failing tmp+rename with direct writes, then invoke the unchanged
positive assertions. Both must exit 1 with the intended AssertionError
(`old_state` / `old_failing` content changed). This proves test sensitivity
that the original 12-test suite lacked; no production file is mutated.

## AC6 — Infra-doctor backstop (read-only delivery and private probe)

Owning repo is `/home/delorenj/code/infra`, not changed by this work.
- infra commit **4ad8869**, `infra-doctor/config/probes.yaml`:
  id `candybar-watchdog-alive`, type `file_age`, path
  `/home/delorenj/.local/state/candybar-watchdog/ok`, max_age_seconds **600**,
  **no remediation keys**. Ancestor of read-back origin/main.
- `infra-doctor/sync.sh check` read-only first-pass output: every pair `ok`,
  including `~/.config/infra-doctor/probes.yaml`; deployed probe matches source.
- First-pass private probe used the actual infra-doctor dispatcher with
  `INFRA_DOCTOR_CONFIG`, `_CACHE_DIR`, `_NTFY_ALERT`, `_LAST_RUN` overridden
  to scratch, captured sender: fresh stamp → `OK ... last success 0s ago,
  max 10m`; 20-minute-old stamp → `FAIL ... stale: last success 20m ago,
  max 10m`, one captured OK→FAIL attempt. This was a **scratch probe**, not
  a committed cross-repo test nor a live page.
- Scratch handle:
  `/home/delorenj/.hermes/profiles/candybar-pm/cache/scratch/cand38-infradoctor-sim`.
  Reviewer independently repeated the real probe via `review_probes.py` below.
- The 600s age threshold is **not** a promise of evaluation at exactly 600s;
  detection occurs on the next infra-doctor evaluation. Its clock migration
  is out of scope; no unrelated timer was disabled/changed.

## AC7 — Historical assertion, current health, explicitly missing receipts

Historical source: a319ad4 Story 7.6 spec, Execution checklist and
Implementation/Review Notes (ticket also references review record 8576544):
- Checklist asserts completed executor-stop drill: one DOWN, suppression,
  stamp not advanced, recovery and restored green.
- Implementation note separately asserts cold-start DOWN at 16:50 and
  RECOVERED at 16:52 on 2026-10-26. Cold-start observations are **not** an
  independently joined controlled-outage receipt.

First-pass read-only health on **2026-11-29**: `/healthz` 200, active timer,
terminal successful scheduled canary (AC4), ok-stamp mtime 1795935720 vs
read time 1795935799 (79s fresh). Watchdog journal shows clean two-minute
start/finish pairs through 01:58 EST with no page-send-failure lines in the
retained window. This establishes healthy state, **not page arrival**.

**Missing historical proof:** journal retention starts 2026-11-20. There is
no retained subscriber-side DOWN/RECOVERED receipt, exact controlled-outage
invocation join, repeated-failure page-count receipt or before/after stamp
mtime record from the 2026-10-26 drill. Successful sends were never logged
by the script. The old checklist is an assertion, not a substitute for those
receipts. Isolated regressions prove transitions/stamp behavior only.

AC7 explicitly permits this honest missing-proof reconciliation. A new drill
is **not a required hold** for this candidate: it was not authorized or run.
If an operator later wants new end-to-end delivery proof, prerequisite is a
separately authorized bounded drill with planned restoration and independent
subscriber capture, plus pre/post stamp and invocation receipts; never stop
the production scheduler merely to refresh ticket evidence.

## AC8 — Updated candidate verification

Final source/test candidate checks (2026-11-29; full suite after the R1/R2
byte-preserving pipe and absolute timestamp regressions, docs-only evidence
edits afterward). Gate/CI and previously accepted F2–F4 remain unchanged:

| Check | Actual result |
|---|---|
| Focused: `uv run pytest -q -p no:cacheprovider tests/test_watchdog.py tests/test_watchdog_regressions.py tests/test_watchdog_gate.py` plus both reviewers' unchanged `test_adversarial.py` / `test_followup_adversarial.py` | **97 passed**, 13.67s: 85 committed tests + 12 independent scratch repro/control tests |
| Full: `heavy uv run pytest -q -p no:cacheprovider` | exit **1**, **2267 passed, 81 skipped, 10 failed**, 101.30s; failure identities identical to exact base |
| Exact baseline failure selection, main a2e85880d28148f7e2b562144df69c123ccd4863 before/after | **57 passed, 10 failed**, 2.95s (`test_cand50_repairs.py` ×6, `test_context_sync.py` ×3, `test_scheduling_policy.py` ×1); same failures as candidate, outside owned paths |
| `uv run ruff check` on all owned Python files | exit **0**, All checks passed |
| Full `uv run ruff check . --output-format json` | exit **1**, **103 diagnostics**; compared normalized file/code/line/message identities to exact-base output: all equal (not just counts) |
| `bash -n` watchdog script + gate wrapper | exit **0** |
| `bash scripts/check-deploy-hygiene.sh` | exit **0**, OK (4 surfaces scanned) |
| `bash scripts/check-watchdog-not-a-candybar.sh` | exit **0**, OK |
| `tests/test_watchdog_gate.py` committed fixtures | forbidden legacy double/single quote, hidden explicit/implicit singleton, root implicit singleton, aggregate project/singleton, escaped registration JSON → exit **1**; canary/unrelated names/docs/explicit allowed override → **0**; broken parse/missing rg → **2** |
| CI dependency alignment | `uv sync --frozen` installs the real loader into `.venv` before the shell gate; rg guard retained. CI step now also runs gate fixtures; test pins order/command. No install performed by this worker. |
| `git diff --check` | exit **0** |
| Actual `uv run candybar doctor --repo . --live --json` from **main exact checkout**, a2e8588 before/after | exit **2**, status **unknown**, repo pass; same machine findings below |

Doctor findings retained, not fixed/silenced:
- violations: `systemd:system:update-notifier-download.timer`,
  `systemd:system:update-notifier-motd.timer` (CAND-55 scope).
- unknown: `hermes:earshot-pm:b0a35860840f: external execution has no enabled Candybar owner`.
- AD-22 watchdog remains an approved exact identity.
- not audited: remote hosts, other users' private crontabs, n8n.

Retrievable scratch receipts (profile scratch is temporary; durable results
and failure identities are transcribed above):
`/home/delorenj/.hermes/profiles/candybar-pm/cache/scratch/`
- `cand38-r2-full-pytest.log` (full R1/R2-repaired candidate; supersedes
  `cand38-revision-final-pytest.log` from 1f552d1)
- `cand38-r2-before.log` (unchanged follow-up tests: 7 failed, 3 passed
  before this repair)
- `cand38-r2-ruff.json` (latest 103 diagnostics, identities equal to exact
  base receipt `cand38-revision-baseline-ruff.json`)
- `cand38-r2-doctor.json` (fresh actual main-checkout host audit, same findings)
- `cand38-independent-1f552d1/{test_followup_adversarial.py,review-summary.json}`
  (unchanged follow-up re-review sources; all 10 tests now pass)
- `cand38-revision-baseline-pytest.log` (prior exact-base failing selections;
  same failure identities in this full run, no new failures)
- `cand38-revision-ruff.json`, `cand38-revision-baseline-ruff.json`
- `cand38-revision-doctor.json` (previous actual main-checkout host audit)
- `cand38-independent-c2444bb/{review_probes.py,test_adversarial.py,atomic_sensitivity.py}`:
  independent review reproduction sources and logs. The unchanged two-test
  adversarial selection failed before repair and passed after repair;
  sensitivity coverage is now committed, not just a scratch claim.

Not run: production failure drill/real notification sends (prohibited), CI
execution for this branch (push workflow targets main; PR not created),
new live candidate deployment (await exact-candidate independent review).

## Restoration and handback

No runtime restoration is needed: production main-checkout script/units,
registry, credentials, infra and clocks were untouched. Private failure
fixtures never call real senders/network/systemd controls. Review this
isolated branch before landing; **landing updates the main-checkout script
used by the next watchdog fire without a service restart**. Do not install
or restart units merely to deliver the source fix. Any later rollback must
revert owned source through the ordinary reviewed lane, not discard shared
work or disable the watchdog.

Candidate is checkpointed on the same authorized origin branch. Parent owns
independent spec/quality re-review of the exact returned SHA and subsequent
landing authorization. No ticket state/label/comment was changed.
