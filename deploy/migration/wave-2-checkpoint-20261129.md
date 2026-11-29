# CAND-40 Wave 2 — partial-evidence checkpoint

**Not accepted; do not land or close.** AC3 recovery and AC7 alert continuity remain unresolved. This revision repairs the evidence-test gaps found in independent review of `c586e9547100e4af20fbb82f7f371721349ca187`; it does not supply missing alert delivery or repair the shared ledger.

- Worktree: `/home/delorenj/code/33GOD/candybar/.worktrees/cand-40-wave2-reconcile-20261129`
- Branch: `cand-40-wave2-reconcile-20261129` (same authorized checkpoint branch)
- Repository: https://github.com/delorenj/candybar
- Exact original base: `e72d36bd83da387679e1f4a96f5c278ef03853b9`
- Original independent report, retained verbatim: [wave-2-independent-review-c586e9.md](wave-2-independent-review-c586e9.md). Its verdict applies to c586e9, not an approval of this revision.
- Live CAND-40 reread 2026-11-29 08:43 UTC: In Progress, epic-7 / agent:working / lifecycle:triaged, no hold/human/review labels. No ticket writes by this worker.

## Acceptance matrix (live ticket numbering)

| AC | Verdict | Evidence and limits |
|---|---|---|
| 1 Reconcile existing delivery | PASS for retained observation | Seven ledger/manifests agree with read-only API snapshot and independently re-read receipts. Historical October verification and November observation are separate. No cutover repeated. |
| 2 Schedules/runners | PASS for retained observation | Seven schedules/zones/systemd units and next rows agree; DST regression exercises both New York boundaries; deviations retained. No daemon or unit source changed here; no claim of broad post-migration service immutability. |
| 3 Single clock + exact recovery | **UNRESOLVED as a whole** | All seven native timers retired; no pending disable. Historical ordering retained, not replayed. Hermes' exact recovery path is absent after intentional timer deletion; proposed correction below is NOT applied. |
| 4 Owning-repo guards | PASS with private-fixture limits | Seven published guard ancestries + Flume gitlink verified in original and independent observations. Linux installer paths run twice privately. Activation predicate now covers restart family, enable/reenable, presets and dependency/link creation; bloodbank and Skillex mutation controls reach the recorder and must be rejected. This is not actual systemd installation proof. |
| 5 Skillex path + result parity | PASS for retained cause-class evidence | `.path` active/enabled. Historical receipt `a51b1b36-a331-5ac7-bdc4-08a83fa6e10a` and current `ddc16cf2-a84a-5861-be15-e2aa9f42ef8c` now retain exact API stderr tails naming desk refusals; current bounded journal records 61 strict desks, 3 refused, 58 current. Different desks, same safety-refusal class; native pre-cutover cause is retained documentation, not a newly recovered native journal. |
| 6 Scheduled terminal/effects | PASS with bounded inference | Tests now require each retained journal window, receipt-aligned timestamps and actual effect markers: critical hook-health artifact/Redis report (not a healthy platform claim), Candystore sync, roster_written, guard OK, Skillex refusals/no changes, 57-project snapshot, 92-workflow export. n8n no-change is a source/window/old-commit inference, not proof of upstream API state or a captured push. |
| 7 Existing ntfy failure alerting | **UNMET — owner contract decision required** | All seven manager OnFailure values empty, no runner on_failure argv, no direct ntfy route in inspected entrypoints. Only Hermes has indirect infra-doctor stamp monitoring (2700s), which is NOT causal notification proof. No generic fake alert test or live notification can close this gap. |
| 8 Reviewable delivery | PARTIAL checkpoint | Owned files committed/pushed; original independent review retained; scoped checks and actual doctor executed. Full acceptance awaits AC3/7 resolution and independent review of the revised exact SHA. |

## Review findings repaired

1. **Effects/cause could disappear:** original 33 tests survived deletion of every journalWindow plus unrelated Skillex error. Revised positive evidence validation requires windows, in-window effect lines and both historical/current refusal causes. Negative controls remove windows, remove actual effect lines while retaining systemd finish lines, disjoin timestamps, and replace each Skillex error/stderr with an unrelated missing-executable failure. These checks protect retained evidence, not live effects.
2. **Restart bypass:** original anti-resurrection predicate missed timer restarts. Revised predicate rejects start/restart/try-restart/reload-or-restart/reload-or-try-restart, compatibility aliases, isolate, enable/reenable/preset, link/revert/add-wants/add-requires. Mutation controls append real recorded commands to bloodbank and insert `ctl` into Skillex's real Linux install function. A recorder-reach assertion prevents a collection/setup failure from counting as sensitivity proof. Current unmodified installers still preserve Skillex's `.path`.
3. **Digest ambiguity:** `sourceProvenance.currentGuardSha256Encoding` explicitly labels the existing normalized hashes as `sha256(git-show-text.strip().encode('utf-8'))`. They are NOT exact byte digests. `wave-2-source-guards.json` hashes exact bytes or its explicitly described extraction. A regression checks the bloodbank exact/normalized distinction. Independent review already bound the fixtures to named source commits.
4. **Recovery/alert gaps previously understated:** AC3 and AC7 are now machine-readable blockers in the JSON and explicit unmet gates here. Successful generic runner tests do not establish alert parity.

## AC3: exact proposed ledger recovery correction — NOT APPLIED

At original base `deploy/migration/ledger.yaml:2841-2842` the Hermes rollback is:

```yaml
rollback:
- systemctl --user enable --now /home/delorenj/.config/systemd/user/hermes-single-install-guard.timer
```

That file is absent (`recoverySourceExists:false` in the snapshot). Template commit `9a37818679d5b8411e8d1b75aa75d30476d0b8da` deliberately deleted the timer. The current single clock works, but this exact recovery command does not. Do not recreate a native timer merely to pass review.

**Proposed coordinated ledger-only correction**, analogous to Skillex's already-recorded historical restoration: change only this entry's `native.unit_file` and `rollback`, append a source-move deviation/history record while preserving verified status, original source_of_truth, cutover and invocation history. Historical bytes are pinned in `wave-2-source-guards.json` under `hermes-rollback-proposal` (read-only `git show` verified SHA256 `87e859be95ee3e9f8cb1f471f952669426060526e698af5b6a3f3fe1469bf6a9`).

```yaml
native:
  # Retain every other native field unchanged.
  unit_file: /home/delorenj/.local/state/candybar/rollback-units/hermes-single-install-guard.timer
rollback:
- mkdir -p "$HOME/.local/state/candybar/rollback-units"
- git -C /home/delorenj/code/33GOD/hermes-agent-template show fb2d8fd78e6b3e958254cd4bf3e1a574436bf022:scripts/systemd/hermes-single-install-guard.timer > "$HOME/.local/state/candybar/rollback-units/hermes-single-install-guard.timer"
- printf '%s  %s\n' 87e859be95ee3e9f8cb1f471f952669426060526e698af5b6a3f3fe1469bf6a9 "$HOME/.local/state/candybar/rollback-units/hermes-single-install-guard.timer" | sha256sum --check --status
- systemctl --user enable --now "$HOME/.local/state/candybar/rollback-units/hermes-single-install-guard.timer"
```

This is a proposed recovery contract, **not commands executed here**. Before applying even the ledger correction, CAND-40 parent must coordinate with the dirty-ledger owner and CAND-42/CAND-43, preserve all other waves, and obtain independent review. Validate proposed restore/digest behavior in private HOME first. A real rollback, only if separately authorized, must use `uv run candybar migrate rollback systemd:hermes-single-install-guard.timer` through the migration CLI, never execute the activation command standalone; verify exact Candybar `01a1794a-6458-74f6-8a3a-9520331b09a9` disabled and disable_pending clear plus native-state readback. API-outage fallback is not verified single-clock ownership. No live file restoration/activation is authorized by this checkpoint.

## Owners and executable next actions

- **AC3:** parent PM + current shared-ledger owner/CAND-42/CAND-43, template owner if needed. Review the proposed narrowly scoped ledger correction above, privately rehearse pinned source/digest, then apply only after coordination. Rerun migration/ledger/native regressions and independent review. No live rollback is needed to accept a corrected recovery record.
- **AC7:** Jarad/contract owner via parent PM; per-service alert-route owners are **not identified** by available evidence. Decide whether historical alert continuity is applicable. If it is, identify actual existing routes and retrieve causal retained receipts or exercise the actual route privately with missing-directive/success/duplicate controls. If no route existed, explicitly revise scope/contract or authorize separate work; do not self-waive AC7 or invent ntfy delivery. Parent intends lifecycle:needs-input after revised candidate review; worker makes no board mutation.
- **Host doctor findings:** infra/CAND-50 and earshot-pm owner. Review two update-notifier system timer bypasses and `hermes:earshot-pm:b0a35860840f` without enabled Candybar owner. Never silence or disable unfamiliar clocks here.
- **Full-suite baseline failures/lint debt:** owning test/policy maintainers; exact-base reproduction below permits separate triage, not weakening policy in this candidate.

## Changed paths and boundaries

- `tests/test_wave2_acceptance.py`: evidence/cause validators and negative controls; timer activation predicate and real-installer mutations; digest and unresolved recovery regressions.
- `deploy/migration/wave-2-reconciliation-20261129.json`: exact Skillex API stderr tails retained from independent readback, normalized-hash label, n8n source and no-change context, AC3/7 blockers.
- `deploy/migration/wave-2-source-guards.json`: pinned historical Hermes timer bytes for the proposed correction; never installed.
- `deploy/migration/wave-2-independent-review-c586e9.md`: complete original independent review, not scratch-only.
- `deploy/migration/wave-2-checkpoint-20261129.md`: this durable checkpoint.

No shared ledger edit, other-repo source write, live job/installer invocation, notification, deploy/restart, credentials/permissions change, merge, or worktree removal. The other owner's dirty canonical ledger and untracked runtime remain untouched.

## Checks actually executed

- Revised focused selection (wave2, migrate_ops, migrate_ledger_native, systemd_runner, firetimes, executor_overlap): **286 passed, 7 skipped**, exit0, 12.34s. Wave2 alone: **101 passed**, exit0, 8.87s. Changed-file ruff: exit0. A final reinforcing call in the combined snapshot assertion is covered by the final focused rerun; the full-suite result below is from immediately before that one-line addition.
- First revision attempt exposed an incorrect Skillex mutation anchor (17 setup assertions, not sensitivity proof); corrected to the actual `ctl enable --now "${ENABLED[@]}"` Linux line and reran successfully above.
- Original c586e9 full suite: **2365 passed, 81 skipped, 10 failed**, exit1, 129.86s. Original ruff reported 107 including five then-unfixed candidate findings; that was not a clean baseline count. Corrected comparison: revised candidate and exact archive of e72d36b each have **102 identical ruff findings**, exit1, normalized by relative path/code/line/column; zero candidate-file findings.
- Exact-base failure reproduction: `git archive e72d36bd83da387679e1f4a96f5c278ef03853b9` extracted into profile scratch, PYTHONPATH set to archive/src, same locked virtualenv; failing selections **57 passed, 10 failed**, exit1, 3.32s. No modified candidate test loaded. Six failures in test_cand50_repairs (canonical rolled-back-state fixture mismatch), three test_context_sync failures (profile-scratch TMPDIR under excluded `.hermes` ancestor), one test_scheduling_policy exact-exception assertion. This supersedes the earlier insufficient claim that merely deselecting wave2 proved an isolated baseline.
- Canonical checkout `uv run candybar doctor --repo . --live --json` rerun: **exit2, unknown**, repo pass, two update-notifier violations and the earshot-pm unknown above. No Wave2 timer finding. Findings retained; incomplete remote/users/n8n audit is not green.
- Revised full suite: **2436 passed, 81 skipped, 7 failed**, exit1, 126.59s; failures are the six test_cand50_repairs plus one test_scheduling_policy failures also reproduced on exact base. The three context_sync failures from the earlier run/fresh baseline selection did not recur in this full ordered run; they remain demonstrated path-sensitive baseline failures, not three failures of this run. This is a failing full check, not a green result.
- Final scoped rerun after the one-line combined-snapshot reinforcement: **286 passed, 7 skipped**, exit0, 12.58s; changed-path ruff exit0; git diff --check exit0. No independent approval is claimed for this revision.
