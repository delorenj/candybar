# token-waste-sweep

Weekly, deterministic, no LLM. Ranks where the fleet's tokens went in the last 7 days and flags waste.
Code: `src/candybar/token_sweep.py` (run as `python -m candybar.token_sweep`). Tests: `tests/test_token_sweep.py`.

Reads, read-only:

- every Hermes profile's `~/.hermes/profiles/*/state.db` (sessions by source: cron, oneshot, bloodbank, subagent);
- the Candybar registry and each row's recent runs (`tokenSpend`), plus the pass lint (`candybar doctor --passes`).

Writes `~/code/DeLoDocs/Reports/token-sweep/{latest.md,latest.json,YYYY-MM-DD.md}` (DeLoDocs autocommit
commits them; the dev journal and rollups read `latest.md`). `latest.json` is the previous sweep the next
run diffs against ("N new finding(s), M resolved").

Why both ledgers: on 2026-12-08 Candybar-reported tokens were 1.1% of what Hermes sessions spent. The big
spenders (bloodbank-triggered PM sessions and their `delegate_task` subagents) have no clock.

## What it flags

| rule | meaning |
|---|---|
| `ungated-llm-pass` | an enabled row starts an agent on every fire (lint) |
| `hot-gate` | a gated agent pass whose gate woke the agent on more than half its fires, at 100k+ tokens/day |
| `fat-toolset` | a Hermes agent job with the default toolsets or no `no_mcp` (every call resends every tool schema) |
| `unmetered-llm-pass` | an exec row that runs an agent for 30s+ yet reports no `metrics.token_spend` |
| `memory-receipt` | a query/prompt that tells an agent to keep routine pass receipts in memory or Hindsight |
| `idle-passes` | 25%+ of a trigger's tokens (and 1M+) went to sessions that only said `[SILENT]` or made no tool call |
| `repeated-output` | consecutive outputs of one cron/oneshot pass are near-identical (digits ignored) at 700k+ tokens/week |
| `heavy-triage` | bloodbank triage sessions average over 1M tokens |
| `weekly-surge` | a profile spent 2x+ the week before and 50M+ |

Each trigger and each Candybar row is classed `gated-OK`, `ungated-wasteful` or `useful-but-heavy`.
"Tokens per outcome" is the proxy tokens per active session (a session with at least one tool call).
Thresholds are constants at the top of the module.

## Run it by hand

```bash
cd ~/code/33GOD/candybar
uv run python -m candybar.token_sweep --no-write        # print, write nothing
uv run candybar run token-waste-sweep --wait            # what the clock does
```
