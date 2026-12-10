# Baseline and adjacent entries

## Functional baseline

- **Naive ERC-20 and Chainlink reader** (documented failure modes in [Base tokenized-stock integration guide](https://docs.base.org/build-on-base/integrate-defi/list-tokenized-stocks)): reads `balanceOf()` and `latestRoundData()` without checking `uiMultiplier`, `effectiveAt() > block.timestamp`, off-hours/frozen NAV feeds, `paused_features`, or applied-ratio anomalies. Across the 14 deterministic scenarios (70 intent evaluations) in `bench/bench.py`, this baseline raises 0 `HOLD`/`BLOCK` protections where Recordkeeper raises deterministic `HOLD`/`BLOCK` verdicts with cited rules.

## Adjacent Base Stocks Maxxing entries (primary source: [Base Stocks Maxxing project list](https://www.base.org/stocksmaxxing))

- **X PrimeFlow** (Programmable track, Live on Base): monitors token multipliers and contracts.
- **Stock Split Agent** (demo): models split mechanics via custom Sepolia contracts rather than Coinbase's live Base corporate-action records.
- **Aegis StockGuard**, **Insight**, **StockMandate**, **Pre-trade Exit Check** (Agentic track, Demo): pre-trade or oracle/mandate checks.

Recordkeeper's scope is the full Coinbase B20 corporate-action lifecycle (`announced` -> `scheduled` -> `matured_unconfirmed` -> `applied`), verified against Base `uiMultiplier` at one pinned block and exposed as a zero-key MCP pre-action guard (`check_intent`) plus a static browser verifier. No unverified performance claims are made about third-party entries.
