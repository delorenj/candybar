# token-cost-daily

The daily token-cost rollup that Jarad receives alongside the Dev Journal. It uses no LLM, so the job spends 0 model tokens
(`metrics.token_spend = 0` in the result file).

The code is split across four modules:

- `src/candybar/token_collect.py`: the collector library, shared with the weekly `token_sweep`.
- `src/candybar/token_daily.py`: views, analysis, watch list, actions, storage and the CLI.
- `src/candybar/token_render.py`: SVG/PNG charts, the interactive page and the email body.
- `src/candybar/token_delivery.py`: artifact publish, Resend send and Gmail readback.

Tests: `tests/test_token_daily.py`.

## Day

A report day runs from 06:00 to 05:59 America/New_York, which makes it 23 or 25 hours on DST days. The window comes from the one
shared helper, `delonet-daily-report/scripts/report_window.py` (`window_for_date`, `latest_closed_date`,
`WINDOW_CONTRACT_VERSION = 1`). If that helper is missing or speaks another contract, the job fails closed.

## Schedule

The job fires at 06:35 ET. `dev-journal-nightly` fires at 06:30 (30 minutes after the shared day closes, so late events land) and takes
about a minute, and `dev-journal-ensure-nightly` runs at 06:50. Since SKRILL-70 the Dev Journal uses the same 06:00-05:59 day
(`day_start_hour: 6`, cut over with `day_start_from` in `~/.config/delonet-daily-report/report.json`).
`run --send` waits up to 20 minutes (`--wait-journal 1200`) for `Reports/<day>/dev-journal.md` so it can link the
journal. If the journal never appears, the email goes out anyway and says so.

## Each run

1. Read every Hermes profile `state.db` read-only. Each session's recorded tokens are spread evenly over its
   assistant messages (one per API call), each at its own timestamp. This is a **request-time estimate**: it is exact for
   sessions whose calls all fall within the day, and approximate for sessions that span days. Each session counts once, under the
   workflow of its root session (parent links are followed). The workflows are `scheduled`, `triage`, `dispatch`,
   `review` (Krebs review turns), `voice-memo`, `ci-failure`, `coordination` (desk-to-desk intake), `owner-directive`,
   `bloodbank-other`, `crank`, `oneshot-pass`, `tool-pass` (script-launched, source `tool`), `interactive`
   (telegram, cli, local, desktop ...), `unlinked-subagent` and `other`, and they sum to the Hermes total.
   `triage` holds both triage paths: the legacy Bloodbank `Triage <KEY>` sessions and the sized runner
   (`Triage the ticket <KEY> at size <S> ...`, source `oneshot` or `tool`, live since 2026-12-09 ~15:50Z). The
   sized runs carry their t-shirt size from the first message.
   `bloodbank-other` and `other` are the unclassified buckets: the report lists their top first-message
   signatures (first 6 words, ticket keys and numbers masked) so new work shows up by name, and the `unclassified`
   action asks for a workflow once one signature passes 20M or the buckets pass 10%. Signature text stays in the
   private snapshot, the email and rollups; the public page shows only an id.
   The PM total counts PM desks and director desks (registry role); named specialists stay apart.
2. Candybar runs and `tokenSpend` per job (this overlaps Hermes cron and oneshot sessions), the gateway's hourly per-consumer
   log through `tokies` (7 days kept), and `bloodbank.llm.allowance.observed` per pool from Candystore. Allowance is
   one newest-first walk paged by a time cursor (not an offset), so a quiet pool behind a busy one is still found; each
   day gets the latest observation per pool at or before its end. Pools are grouped by family (Codex =
   `openai-personal`, Claude, Kimi, OpenRouter); a family with no observation or one older than 24h raises
   `stale-allowance`.
3. The sized triage runner's receipts (`$TRIAGE_STATE_DIR` or `$XDG_STATE_HOME/triage`, `receipts.jsonl`; dry runs
   skipped) give per-size runs, budget, over-budget and failed counts. Receipts reconcile with the sized `state.db`
   input. A ticket's size is the run size, else `px show --json`, else "unsized".
   **Triage per ticket is inclusive**: the root triage session(s) plus every subagent, input side, inside the day.
   Root-only and inclusive-with-output are shown beside it, and the two paths are split (`by_path`).
4. Analysis against the last 14 complete days:
   - Trends: a 7-day rolling mean and week-over-week change.
   - Spikes: robust z (MAD on log tokens) of 3.5 or more, with a 2x fallback when the history is flat. Only rises are flagged.
   - New entrants, share shifts of 10pp or more (direction-aware: a drop is said as a drop, and the triage drop
     from the sized-runner move is annotated as known), triage-ticket outliers, and ungated passes (lint).
   - Triage actions: `legacy-triage` (both paths ran and legacy costs over 2x sized per ticket),
     `triage-over-budget`, `triage-failed-runs` (3 or more failed receipts).
5. The watch list carries forward. An item resolves after 3 clean days and reopens if the problem recurs.
6. Actions come from a deterministic rule engine. Each one has an owner and a saving range with its basis.
7. Write `~/code/DeLoDocs/Reports/token-cost/<day>.json`, `latest.json` and `index.json` atomically (mode 0640);
   DeLoDocs autocommit pushes them. Each run rebuilds the closed day AND every earlier day still provisional (or
   missing) inside the 7-day correction window, in one collector pass; a day's last rebuild marks it final.
   Every rebuild bumps `basis.revision`. If an emailed day moved materially (total by 5% or a workflow share by
   5 points) since Jarad saw it, the next email carries a "Corrections to earlier emails" note, once.
8. Publish the interactive page with the artifacts skill
   (`https://s3.delo.sh/projects/candybar/<day>/token-cost/index.html`) and read it back anonymously.
9. Preflight the send path from wherever the run executes (the Candybar daemon included): op resolves the Resend
   key, Resend accepts it and `delo.sh` is verified, and gog can search Gmail. This runs even when the day's email
   already went, so every scheduled fire proves tomorrow's send.
10. Send one HTML email through Resend (`token-cost@delo.sh`, key `RESEND_API_KEY_REF` in `~/.config/33god/host.env`) with
   inline CID PNG charts, then read it back from Gmail with `gog`. Delivery is idempotent per day and recipient: the journal at
   `~/.local/state/token-cost/deliveries.json` (0600, flock) plus the Resend `Idempotency-Key`. An `uncertain` send
   (timeout, dropped connection) is searched for in Gmail before any retry and never re-sent blind; a `failed` send
   (Resend refused) is retried under a new attempt key. The next morning's run retries any earlier day in the
   correction window whose email failed or is uncertain, before sending its own.

## Run it by hand

```bash
cd ~/code/33GOD/candybar
.venv/bin/python -m candybar.token_daily show                       # latest snapshot, bounded summary
.venv/bin/python -m candybar.token_daily run --date 2026-12-08      # rebuild + publish, no email
.venv/bin/python -m candybar.token_daily run --send                 # what the job runs (skips if already sent)
.venv/bin/python -m candybar.token_daily backfill --days 30         # history (no publish, no email)
```

`rollups state tokens` prints the latest day as one bounded page.
