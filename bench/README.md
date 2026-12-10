# Recordkeeper benchmark and snapshot verification

Comparison target: Recordkeeper's pre-action guard (`app/recordkeeper/guard.py`, mirrored in `app/site/app.js`) compared against a naive ERC-20 reader that calls `balanceOf()` and Chainlink `latestRoundData()` without checking corporate-action schedules, market hours, feed freezes, ratio outliers, or onchain multiplier mismatches.

Conditions: `make bench` runs offline on Python 3.11+ (with optional Node for Python/JS parity) against the committed Base mainnet snapshot (`app/site/data/ledger.json`) and 14 deterministic guard scenarios across all 5 intents (70 decisions, plus 1,000 pure-decision latency iterations).

Limitations: the offline benchmark measures deterministic guard coverage, Python/JS parity, snapshot consistency, and pure-function latency, not live RPC network latency (use `python3 bench/bench.py --live` to time live Base RPC calls). Exchange holidays are not modelled, and dividend ratio checks flag jumps above +10% or at/below 0% without comparing against declared per-share cash amounts.
