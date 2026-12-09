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

The job fires at 06:20 ET. `dev-journal-nightly` fires at 06:00 and takes about a minute, and `dev-journal-ensure-nightly` runs at 06:15.
`run --send` waits up to 20 minutes (`--wait-journal 1200`) for `Reports/<day>/dev-journal.md` so it can link the
journal. If the journal never appears, the email goes out anyway and says so.

## Each run

1. Read every Hermes profile `state.db` read-only. Each session's recorded tokens are spread evenly over its
   assistant messages (one per API call), each at its own timestamp. This is a **request-time estimate**: it is exact for
   sessions whose calls all fall within the day, and approximate for sessions that span days. Each session counts once, under the
   workflow of its root session (parent links are followed). The workflows are `scheduled`, `triage`, `dispatch`,
   `review` (Krebs review turns), `voice-memo`, `bloodbank-other`, `crank`, `oneshot-pass`, `interactive`, `unlinked-subagent` and `other`, and they sum to the Hermes total.
2. Candybar runs and `tokenSpend` per job (this overlaps Hermes cron and oneshot sessions), the gateway's hourly per-consumer
   log through `tokies` (7 days kept), and the latest `bloodbank.llm.allowance.observed` per pool from Candystore.
3. Ticket sizes come through `px show --json`. They read "unsized" until the TRIAGE track sets an estimate.
4. Analysis against the last 14 complete days:
   - Trends: a 7-day rolling mean and week-over-week change.
   - Spikes: robust z (MAD on log tokens) of 3.5 or more, with a 2x fallback when the history is flat. Only rises are flagged.
   - New entrants, share shifts of 10pp or more, triage-ticket outliers, and ungated passes (lint).
5. The watch list carries forward. An item resolves after 3 clean days and reopens if the problem recurs.
6. Actions come from a deterministic rule engine. Each one has an owner and a saving range with its basis.
7. Write `~/code/DeLoDocs/Reports/token-cost/<day>.json`, `latest.json` and `index.json` atomically; DeLoDocs autocommit
   pushes them. A day stays provisional for 7 days, and every rebuild bumps `basis.revision`.
8. Publish the interactive page with the artifacts skill
   (`https://s3.delo.sh/projects/candybar/<day>/token-cost/index.html`) and read it back anonymously.
9. Send one HTML email through Resend (`token-cost@delo.sh`, key `RESEND_API_KEY_REF` in `~/.config/33god/host.env`) with
   inline CID PNG charts, then read it back from Gmail with `gog`. Delivery is idempotent per day and recipient: the journal at
   `~/.local/state/token-cost/deliveries.json` (0600, flock) plus the Resend `Idempotency-Key`.

## Run it by hand

```bash
cd ~/code/33GOD/candybar
.venv/bin/python -m candybar.token_daily show                       # latest snapshot, bounded summary
.venv/bin/python -m candybar.token_daily run --date 2026-12-08      # rebuild + publish, no email
.venv/bin/python -m candybar.token_daily run --send                 # what the job runs (skips if already sent)
.venv/bin/python -m candybar.token_daily backfill --days 30         # history (no publish, no email)
```

`rollups state tokens` prints the latest day as one bounded page.
