# Token report delivery to the vault (FLUME-82)

Two Candybars run Peter Griffin's token jobs on Mondays (America/New_York):

| Candybar | Schedule | Does |
| --- | --- | --- |
| `token-usage-report` | `53 5 * * 1` | Read-only token report for the last finished quarter-day |
| `token-optimization` | `23 6 * * 1` | One action pass; needs a report less than two hours old |

Each run publishes its evidence to the vault as `Reports/<covered-date>/token-ops.md`.
Yesterday's spend, every day and without a model, is `token-cost-daily`
(`rollups state tokens`). `rollups status` says when the weekly note is late.

## The six-hour cadence is retired (CAND-60)

Four checkpoints a day (`7 0,6,12,18` and `37 0,6,12,18`) were proposed on
2026-11-11 and never registered. On 2026-12-08 the daily runs went weekly because
the pair cost about 1.4M tokens a day and repeated the same unchanged blocker.
Four runs a day would cost several times that, and `token-cost-daily` covers the
daily view for nothing. The proposed manifests are gone; `git log -- deploy/token-ops/proposed`
has them.

The two Hermes jobs still name the old hours in their own `schedule` field. That
field does nothing: both are `scheduler=external`, so only Candybar starts them.

## Adapter

`deploy/migration/token_ops_vault.py` is deterministic execution, not a plugin clock:

```text
publish --date YYYY-MM-DD   # publish existing finalized evidence, no inference
run report|action          # run the existing external Hermes job once, then verify/publish
notify-failure             # explicit Telegram failure hook, no inference
```

The configured vault comes from `~/.config/delonet-daily-report/report.json`, `distribution.vault`; `by-date` currently resolves to `/home/delorenj/code/DeLoDocs/Daily Reports/<covered-date>/token-ops.md`. Only that owned note is replaced; `dev-journal.md` and its daily delivery are unchanged. The publisher validates report completion, calendar bounds and all manifest hashes, includes finalized action receipts, shows missing quarters explicitly, and preserves original evidence timestamps. It reads back the note hash, records publication receipts under Peter's `reports/token-ops-delivery`, and retains earlier note generations on content changes. Exact repeats do not rewrite the note or receipt.

No Candybar calls `run` today: the two jobs above start through the plain Hermes runner and publish from their own prompts. The `run` path uses the same `hermes cron run --wait --timeout 3600` integration as the maintained Hermes runner. It preserves external pins, continuity, join semantics and native failure targets. It requires matching evidence after the terminal attempt, and writes input+output tokens to Candybar's AD-8 `metrics.token_spend`. `on_failure` pages for execution/publication failure. Urgent incident alerts remain explicit, ticket-backed Hermes sends; quiet routine delivery never authorizes suppressing them. The notifier was tested with offline transports; no fake test alert was sent to the operator.

## Tests

```bash
uv run pytest -q tests/test_token_ops_vault.py tests/test_hermes_runner.py
uv run ruff check deploy/migration/token_ops_vault.py tests/test_token_ops_vault.py
```
