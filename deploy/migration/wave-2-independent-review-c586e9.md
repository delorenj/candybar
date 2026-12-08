# Independent CAND-40 spec and quality review

- Reviewed SHA: `c586e9547100e4af20fbb82f7f371721349ca187`
- Exact base: `e72d36bd83da387679e1f4a96f5c278ef03853b9`
- Worktree: `/home/delorenj/code/33GOD/candybar/.worktrees/cand-40-wave2-reconcile-20261129`
- Live Plane contract reread with explicit workspace `33god`, board `1487cbf0-6cfb-4a51-ae35-fa451fe42bf7`. Ticket remains In Progress. No board writes.
- Remote branch resolves to reviewed SHA; remote main resolves to exact base. Candidate worktree clean at beginning and end. Canonical ledger remains another owner's dirty path and runtime remains untracked; neither touched.

## Decision

**Do not accept CAND-40 as complete.** AC7 is explicitly unmet, and Hermes' deleted native timer leaves its exact ledger rollback command unusable. There is no demonstrated scheduler regression in the three-file evidence/test candidate. It is safe to checkpoint the factual observations as **partial evidence only**, not to declare all AC passed. Before an approval-quality evidence landing, repair the test blind spots below and explicitly document the Hermes recovery gap without recreating its intentionally retired timer. Reviewer did not land, edit repository files, run live jobs/installers, send notifications, restart services, or change clocks/credentials/permissions.

## Acceptance matrix

1. **PASS — reconciliation.** Seven committed ledger/manifests agree with retained snapshot and fresh API definition/runner reads. Read-only parsing confirmed the seven Wave2 entries in the dirty canonical ledger exactly equal the candidate's seven records (the unrelated dirty delta is preserved). All are enabled and unarchived, IDs match ledger, seven historical and seven current exact invocation reads match every retained field. No duplicate registration/cutover needed.
2. **PASS — schedules/runners.** All seven schedule/timezone/systemd-unit mappings match live contract. Fresh `/schedule` rows show expected minute marks. Four candidate DST cases pass for Nov fall-back and Mar spring-forward. Existing phase/boot/jitter/accuracy/Persistent deviations remain. No runtime source files changed in this candidate; current manager shows expected units and Candybar env drop-ins. Broad historical service immutability beyond the migration is not asserted.
3. **FAIL as a whole; current single-clock subgate PASS.** All seven fresh timer shows are inactive, is-enabled returns disabled (bloodbank) or not-found (six), no timers.target.wants enabling links. No pending disables. Historical ordering is retained CLI history, not replayed. However `ledger.yaml:2841-2842` still tells recovery to enable `/home/delorenj/.config/systemd/user/hermes-single-install-guard.timer`; that file is absent, as already admitted by snapshot `recoverySourceExists:false` at line 672. The template timer was later deliberately deleted (commit `9a37818679d5b8411e8d1b75aa75d30476d0b8da`); unlike Skillex, exact historical restoration was not reconciled. Document this unusable command and separately authorize/coordinate any recovery; do NOT restore a native clock merely for review.
4. **PASS for current anti-resurrection safeguards, with fixture limitations.** Fresh `git ls-remote` checks in all seven owner repos matched the snapshot's remote main SHAs, and historical guard plus fixture commits are ancestors of those observed remote refs (all exit 0). Pinned complete installer bytes/extracted TOML/README paragraphs independently match `git show` source. Flume main and its template gitlink match the snapshot; template retirement is ancestor of gitlink. Skillex historical rollback bytes match committed old timer, current timer source is absent. Isolated Linux installers execute twice, preserve enabled path and never activate a timer in their current bytes. Tests model process boundaries, not actual systemd installs. See test blind spots below.
5. **PASS for demonstrated cause-class parity and unchanged event trigger.** Fresh `.path` show is active/enabled; isolated pinned installer enables it twice and removes the old timer link. Current receipt `ddc16cf2-a84a-5861-be15-e2aa9f42ef8c` joins the complete 08:07:00–08:07:30 journal to 61 strict desks, 3 refused, 58 current. Read-only durable Skillex run `20261129T080700Z-fc5bf6f6` has synced=0/error=0/refused=3/ok=58, exit1. Historical first scheduled receipt `a51b1b36-a331-5ac7-bdc4-08a83fa6e10a` API stderrTail independently names unowned-entry desk refusals, rather than only exit1. The set of refused desks evolved; this is the same safety-refusal class, not byte-identical messages. Original native pre-cutover cause is retained documentation, not a newly retrieved native journal (bounded 2026-10-26 native search returned no entries). No desk repair performed.
6. **PASS for scheduled terminal/effect evidence, with no-change inference explicitly bounded.** Fourteen exact invocation reads verified; all current receipts have positive CPU seconds/memory/runtime. Full retained journal windows were re-read and every selected line matched, with line counts 8/17/5/54/9/3/3. These show hook artifact+Redis report (critical health is still reported, not falsely healthy), Candystore 1997-directory sync, Pad roster_written, guard OK, Skillex refusal/no-change, Naipkins 57-project snapshot, n8n 92-workflow/96-file export. n8n's installed `sync.sh:7-16` exits silently only at its no-staged-change branch or after quiet commit/pull/push. In this 159ms bounded window only export and service finish occur; current workflows/INDEX staged diff is empty and repo last commit is Nov18. This supports a legitimate no-change inference, not proof of upstream n8n state or a captured push. No manual job runs were used.
7. **FAIL — real owner/contract blocker, not a candidate-introduced regression.** All seven fresh manager `OnFailure` values are empty; runner definitions have no on_failure argv. Direct entrypoint scans show no ntfy route; Hermes only has documented infra-doctor file-age monitoring (`infra-doctor/config/probes.yaml:170-177`, 2700s). Snapshot lines 1355-1360 honestly admits alert continuity unproven. No causal retained alert receipt or isolated alert-route test exists. Generic modeled runner failures at `test_wave2_acceptance.py:237-285` do not prove notification continuity. Identify existing alert owners/routes and prove those causally without live notifications; if no historical route exists, this requires explicit owner contract resolution, not reviewer approval or an unauthorized new alert.
8. **FAIL / partial delivery.** Candidate is pushed, three owned paths only, focused tests/lint pass, actual doctor unknown remains visible, and independent review is now supplied. It still cannot meet full evidence delivery while AC3/7 gaps and sensitivity issues below remain. No plaintext secret shapes found in new JSONs on visual review plus limited token/private-key/Bearer scan; not a comprehensive secret audit.

## Candidate test/quality findings

### P2: parity and effect evidence can disappear without a regression failure

`tests/test_wave2_acceptance.py:75-84` checks only result, exit code, tick, metering. It never consumes journalWindow or causal Skillex error evidence. Private collection-time mutation removed **every job's journalWindow** and changed the current Skillex errorMessage to `unrelated missing executable`. The unchanged whole test file still returned **33 passed in 2.30s**. Thus these tests must not be represented as guarding AC5/6 causal evidence. Add focused assertions over retained bounded effect/cause evidence; preserve missing-effect and unrelated-cause controls. Current observations themselves were independently verified authentic.

### P2: installer anti-resurrection predicate misses restart

`tests/test_wave2_acceptance.py:191-197` blocks enable/reenable and literal `start` of a timer but not `restart` (which starts an installed inactive timer). A process-local mutation appended `systemctl --user restart bloodbank-agent-hooks-health.timer` to the exact real installer; that installer installs a retained timer file, yet the same positive test **passed (1 passed, 32 deselected in 0.45s)**. Separately, inserting `ctl restart skillex-hermes-resync.timer` inside its real Linux installer function also survived (1 passed). Paired `ctl start ...timer` mutation failed at line197 with the expected recorded argv, confirming the harness reached the consumer and this is assertion sensitivity, not collection/environment failure. Broaden activation verbs and exercise both controls; no live manager touched.

### P3: digest normalization is undocumented

Snapshot `sourceProvenance.sources[].currentGuardSha256` hashes `git show` output after `.strip()`, whereas source-guards `sha256` hashes exact complete bytes or explicitly extracted content. For example bloodbank exact blob is `c4abda...`, snapshot is `e10c78...`; independently confirmed the latter equals SHA256(stripped blob). All six reported current-source hashes follow that normalization, so this is NOT fabricated source, but label the normalization or store exact blob digests to remove ambiguity. Self-hash checks alone do not bind content to the named commit; independent review did bind it.

### Scope/owner issues rather than regressions

- AC7 missing alert continuity is an existing owner/contract gap. Do not fabricate a route or mark it approved.
- Hermes stale recovery path is an existing post-migration source move; candidate needs evidence/recovery disclosure, not unapproved restoration.
- Full-suite worker claim of 2365 pass/81 skip/10 baseline failures and repository ruff107 was not rerun independently within this bounded review. Do not relabel it independent proof.
- Doctor: exit2 unknown; two update-notifier system timer bypasses and external earshot-pm job without enabled Candybar owner. None are Wave2; leave visible and route to their owners/CAND-50, not repair here.

## Checks actually run

- Exact candidate `tests/test_wave2_acceptance.py`: **33 passed in 2.17s**.
- Changed-path ruff: **All checks passed**. `git diff --check base candidate`: exit0.
- `tests/test_migrate_ops.py tests/test_migrate_ledger_native.py tests/test_systemd_runner.py`: **124 passed, 7 skipped in 4.50s**, live systemd/GPU flags off.
- `tests/test_firetimes.py tests/test_executor_overlap.py`: **61 passed in 1.61s**.
- Total independent normal focused tests: **218 passed, 7 skipped** (separate selections).
- Real checkout `uv run --no-sync candybar doctor --repo . --live --json`: **exit2**, repo pass; machine unknown with two update-notifier bypasses plus earshot external-owner unknown.
- Private missing-effects/unrelated-cause mutation: **33 passed** (undesired survival).
- Private real Linux installer restart injection: **1 passed** (undesired survival); paired start injection: **1 failed at intended anti-activation assertion**.
- Initial broader test command referenced nonexistent `tests/test_timezones_dst.py`, collected nothing (exit4); corrected to actual `test_firetimes.py` and reran above. An initial read used nonexistent n8n `scripts/sync.sh`; resolved installed path `/home/delorenj/code/delonet-n8n-workflows/sync.sh` and read actual source.

## Private report artifacts

`/home/delorenj/.hermes/profiles/candybar-pm/cache/scratch/cand40-independent/readonly-live.json` retains exact invocation API readbacks, complete bounded effect journals, source ancestry and current manager observations. Private scripts/plugins are sibling scratch files `cand40-independent-probe.py`, `cand40_sensitivity.py`, `cand40_controls.py`. Only private scratch was written by this review; repository and live infrastructure unchanged.
