# Recordkeeper

A read-only agent that tracks Coinbase tokenized-stock corporate actions on Base, checks every applied ratio against onchain `uiMultiplier`, and tells other agents when not to liquidate, settle, or rebalance.

**Live app:** https://f-lab-jd.github.io/recordkeeper/ (no login, no wallet; runs a live Base mainnet guard check on load)
**Repo:** https://github.com/f-lab-jd/recordkeeper · **Demo video (86 s, subtitled):** [`app/demo/recordkeeper-demo.mp4`](app/demo/recordkeeper-demo.mp4) · **Agent log:** [`app/site/data/agent/digest.md`](app/site/data/agent/digest.md) and [`alerts.jsonl`](app/site/data/agent/alerts.jsonl)
**Quick verify (offline):** `make verify` (runs 36 unit and Python/JS parity tests plus `bench/bench.py`)

Base Builder Code: `bc_0v8rodks`. Recordkeeper is read-only and sends no transactions, so zero onchain activity is attributed to this code.

The agent workflow is [`ledger-refresh-schedule.yml`](.github/workflows/ledger-refresh-schedule.yml). It is configured with a 3-hour cron (`17 */3 * * *` UTC), but GitHub has not fired a scheduled run for this repository yet, so every Actions run so far was started manually (`workflow_dispatch`). All runs, triggers, and outcomes are public in the [run history](https://github.com/f-lab-jd/recordkeeper/actions/workflows/ledger-refresh-schedule.yml); the two manual runs from Dec 9 appear under the earlier workflow name [`refresh-ledger`](https://github.com/f-lab-jd/recordkeeper/actions/workflows/446862126).

## Official criteria evidence map

Sources: [Base Stocks Maxxing Quest Page](https://www.base.org/stocksmaxxing), [Official Rules](https://www.base.org/stocksmaxxing/rules), and [Base tokenized-stock integration guide](https://docs.base.org/build-on-base/integrate-defi/list-tokenized-stocks).

| Official requirement or criterion | Evidence in this repository |
|---|---|
| Agentic Stock Finance track: "Build agents that research, earn or trade around tokenized stocks in novel ways." (Quest Page) | Pre-action guard [`guard.py#L45-L137`](app/recordkeeper/guard.py#L45-L137), stateful diff and digest loop [`agent.py#L17-L103`](app/recordkeeper/agent.py#L17-L103), stdio MCP server [`mcp.py#L12-L45`](app/recordkeeper/mcp.py#L12-L45), and live browser guard at https://f-lab-jd.github.io/recordkeeper/#guard-h |
| Base network integration: "be built on, or meaningfully integrate with, the Base network" (Rules §6) | Reads B20 `uiMultiplier`, `newUIMultiplier`, `effectiveAt`, `balanceOf`, `balanceOfUI` and Chainlink `latestRoundData` / `decimals` at one pinned Base mainnet block in [`sources.py#L16-L22`](app/recordkeeper/sources.py#L16-L22), [`ledger.py#L33-L52`](app/recordkeeper/ledger.py#L33-L52), and [`app.js#L5`](app/site/app.js#L5) |
| Base integration guide rules: pending check `effectiveAt() > block.timestamp`, silent maturation, frozen NAV feeds ("never settle or liquidate against a frozen feed"), transfer pause | Guard decision matrix in [`guard.py#L58-L135`](app/recordkeeper/guard.py#L58-L135), mirrored in [`app.js#L74-L128`](app/site/app.js#L74-L128), verified across 70 Python/JS parity cases in [`test_parity.py#L12-L60`](app/tests/test_parity.py#L12-L60) |
| Builder Code attribution (Quest Page Resources / Final Submission Form) | Registered Builder Code `bc_0v8rodks`. Disclosed honestly as 0 onchain tx because Recordkeeper is read-only |
| Original work and pre-existing code disclosure (Rules §6) | `legacy/v2.1/` (single-action receipt reader) predates the season. Everything in `app/` and `bench/` was written starting Dec 9, 2026 (verifiable in git history) |
| Compliance and non-misrepresentation (Rules §6) | Read-only tool, no trading for US or non-US users, no rights in underlying companies, no affiliation with Coinbase, Base, or issuers (see Disclaimer below and `app/site/index.html`) |
| Product, Traction, and Build in public (Rules §7 and [@base thread](https://x.com/base/status/2118282384437022894)) | Product: live zero-login app, 86 s demo video, MCP tool, `make verify`. Traction: honest disclosure of 0 onchain volume/tx by read-only design. Build in public: public commits, Actions run log, and X progress posts submitted by the entrant |

## How Base is used

Coinbase tokenized stocks on Base (B20) do not rebase. When a dividend is reinvested or a stock splits, each holder's raw token balance stays fixed and `uiMultiplier` changes. Base's integration guide documents four operational hazards: a pending update is live only while `effectiveAt() > block.timestamp`, maturation emits no event, Chainlink NAV feeds freeze around corporate actions and outside US market hours, and protocols must never settle or liquidate against a frozen feed.

```text
Coinbase Tokenized Stocks API       Base mainnet RPC (pinned block)
(actions, paused_features, feeds)   (B20 uiMultiplier/effectiveAt + Chainlink NAV)
               \                                 /
                +---------------+---------------+
                                |
                                v
           Recordkeeper core (app/recordkeeper/)
           ledger.py  ->  ratio_check() + match_onchain()
           guard.py   ->  decide() -> ALLOW / HOLD / BLOCK
           agent.py   ->  diff() -> alerts.jsonl + digest.md
                     /                      \
                    v                        v
        MCP server (stdio)          Static web app (app/site/)
        check_intent / ledger       GitHub Pages + live browser RPC
```

Verified Base mainnet contracts and receipts read by Recordkeeper:
- AAPLc B20 token: [`0xb200000000000000000000c2e324d24d7eecd1fb`](https://basescan.org/address/0xb200000000000000000000c2e324d24d7eecd1fb) and Chainlink NAV feed [`0x787f13dEa48Db0897CbCDD985de77809D837F988`](https://basescan.org/address/0x787f13dEa48Db0897CbCDD985de77809D837F988)
- SNDKc 8-for-1 stock split applied receipt: [`0x3f1dbf96…`](https://basescan.org/tx/0x3f1dbf9658e3fc8f6d38d57793c7d864fe58647c9aae2fbf6c88eb25b67bdf65) (multiplier 1 -> 8, matches onchain)
- PMc flagged "Cash Dividend" (+55.88%) applied receipt: [`0xf2a1b9ef…`](https://basescan.org/tx/0xf2a1b9ef2dcb909ce294a590c326decf6fdcbc1e08b069a11aae4b3ec0aafa3c) (matches onchain `uiMultiplier` 1.558821…)

Core components:

| Component | Implementation |
|---|---|
| Ledger | Reads every Coinbase corporate action alongside `uiMultiplier`, `newUIMultiplier`, and `effectiveAt` at one pinned Base block. Compares each token's latest applied ratio against onchain `uiMultiplier` (`match` / `mismatch` / `unreadable`; older rows `superseded`). States: `applied`, `scheduled`, `matured_unconfirmed`, `announced` (flagged `stale` after `max(30d, 3x median)`). |
| Ratio check | Compares each applied ratio against its own description (8-for-1 expects x8, reverse splits expect `< 1`, cash dividends expect `> 1` and `<= 1.10`). Outliers are flagged and never silently edited. |
| Guard (`check_intent`) | Evaluates `liquidate`, `settle`, `rebalance`, `value`, or `display` and returns `ALLOW`, `HOLD`, or `BLOCK` with rule citations and evidence. |
| Agent loop | Diffs each snapshot against the prior state, guards against block regression, writes append-only `alerts.jsonl` and `digest.md`, and atomically updates `agent-state.json`. |
| MCP server | `python3 -m recordkeeper mcp` serves `check_intent` and `corporate_action_ledger` over stdio JSON-RPC 2.0. |
| Web app | `app/site/` runs on GitHub Pages with no backend or wallet. Loads the committed snapshot, auto-runs a live Base mainnet guard check on load, offers 4 one-click test presets, and runs live wallet balance reads (`balanceOf` / `balanceOfUI`). |

## What it found (Base mainnet, 2026-12-10 07:15 UTC, block 68,482,898)

Every number below is read from [`app/site/data/ledger.json`](app/site/data/ledger.json) and reproduced offline by `make bench` (see [`bench/results.json`](bench/results.json)):

- **80** corporate actions across **77** tokens: **15** applied and **65** open (one per token). **0** scheduled onchain, **0** matured unconfirmed.
- Notice to ratio change across applied actions (n=15): **median 14.5 days**, **max 30.7 days**. **4** actions applied in the same transaction as their notice (`lag_hours == 0`).
- **3** reverse splits are announced and unapplied (`BLNKc`, `CANc`, `OPNWc`). **1** applied 8-for-1 split (`SNDKc`) moved `uiMultiplier` from 1 to 8.
- **6** open notices have waited **44.3 to 68.3 days** (> 43.6-day stale threshold) without a ratio change.
- **1** applied "Cash Dividend" (`PMc`) raised share equivalents by **+55.88%**. Onchain `uiMultiplier` (`1.558821201905386994`) matches the issuer record, and Recordkeeper flags it as unusual for its description.
- **15 of 15** applied tokens match onchain `uiMultiplier` (`onchain_match = 15`, `onchain_mismatch = 0`).
- **5 of 77** tracked tokens have an onchain Chainlink NAV feed (`AAPLc`, `GOOGLc`, `METAc`, `NVDAc`, `SNDKc`); for the other 72 tokens, the guard blocks onchain settlement and liquidation.
- Between the Dec 9 snapshot (block 68,136,617) and Dec 10 (block 68,482,898), the agent diff recorded **5** alerts in [`alerts.jsonl`](app/site/data/agent/alerts.jsonl): 3 new dividend notices (`DHRc`, `JPMc`, `AMGNc`) and 2 notices crossing the stale threshold (`LLYc`, `GSc`).

Note on the demo video: [`app/demo/recordkeeper-demo.mp4`](app/demo/recordkeeper-demo.mp4) was recorded on 2026-12-10 05:25 UTC against the Dec 9 snapshot (block 68,136,617, when 77 actions / 62 open / 4 stale were present).

## Benchmark and verification

Run `make bench` (or `python3 bench/bench.py`) to verify all snapshot figures, check Python/JS guard parity, and compare Recordkeeper against a naive ERC-20 reader baseline (see [`bench/README.md`](bench/README.md) and [`bench/baseline.md`](bench/baseline.md)):

- Snapshot audit (`app/site/data/ledger.json`, block 68,482,898): 0 summary discrepancies against raw rows.
- Deterministic guard matrix (`n=70`: 14 scenarios x 5 intents): **35** ALLOW, **16** HOLD, **19** BLOCK. Recordkeeper triggers protective `HOLD`/`BLOCK` verdicts in **35 of 70** unsafe combinations where a naive `balanceOf()` + `latestRoundData()` baseline triggers **0 of 70**. Python/JS parity failures: **0**.
- Pure `guard.decide()` latency (`n=1,000`, offline Python): mean **0.0054 ms**, p50 **0.0055 ms**, p95 **0.0084 ms**, **0** failures. Use `python3 bench/bench.py --live` to time live Base RPC reads.

## Run it

Requires Python 3.11+ (standard library only). Node is optional and used only for the Python/JS parity test and demo recorder. Copy `.env.example` only if you want to override `RECORDKEEPER_RPC` (default `https://mainnet.base.org`); no API keys or private keys are used.

```bash
make verify                                                        # 36 offline tests + bench/bench.py
cd app
python3 -m recordkeeper ledger --out data/ledger.json              # build fresh ledger from Coinbase + Base
python3 -m recordkeeper guard AAPLc liquidate --raw 12.5           # ALLOW / HOLD / BLOCK + share equivalents
python3 -m recordkeeper watch --once --portfolio portfolio.example.json --snapshot site/data/ledger.json
python3 -m recordkeeper replay --start 2026-12-01T00:00:00Z --portfolio portfolio.example.json
python3 -m recordkeeper mcp                                        # MCP server on stdio
python3 -m http.server -d site 8000                                # web app at http://127.0.0.1:8000
```

MCP client config:

```json
{"mcpServers": {"recordkeeper": {"command": "python3", "args": ["-m", "recordkeeper", "mcp"], "cwd": "<repo>/app"}}}
```

## Guard rules

| Condition | liquidate / settle | rebalance | value | display |
|---|---|---|---|---|
| TRANSFER paused (`paused_features` has 0) | BLOCK | BLOCK | — | — |
| Onchain multiplier unreadable | HOLD | HOLD | HOLD | HOLD |
| Scheduled multiplier change (`effectiveAt > now`) | HOLD | HOLD | ALLOW + both share counts | ALLOW + both share counts |
| Schedule matured, issuer not yet APPLIED | HOLD | HOLD | — | — |
| Latest applied ratio mismatches onchain `uiMultiplier` | BLOCK | BLOCK | BLOCK | HOLD |
| No onchain NAV feed | BLOCK | — | HOLD | — |
| NAV feed unreadable or invalid (`<= 0` price / zero timestamp) | BLOCK | — | BLOCK | — |
| NAV feed > 25 h old in market hours | BLOCK | HOLD | HOLD | — |
| Market open, no NAV round since today's 09:30 ET open | HOLD | — | — | — |
| US market closed (feed holds last value) | BLOCK | — | ALLOW, labelled | — |
| Latest applied ratio flagged unusual (e.g. `PMc`) | HOLD | ALLOW + warning | HOLD | ALLOW + warning |
| Split announced, not applied | — | HOLD | — | — |
| Any other open notice | ALLOW + note | ALLOW + note | ALLOW + note | ALLOW + note |

Multipliers, schedules, and NAV feeds (including `decimals()` and signed `int256` price) are read live from Base at decision time. In the static web app, the action list, `paused_features`, and feed addresses come from `app/site/data/ledger.json` because the Coinbase API blocks browser CORS. Market hours are Mon–Fri 09:30–16:00 America/New_York.

## Layout

```text
app/recordkeeper/   sources.py (API + RPC) · ledger.py · guard.py · agent.py · mcp.py · __main__.py
app/site/           static web app (index.html, app.js, style.css, data/ledger.json, data/agent/)
app/tests/          36 offline unit tests + Python/JS guard parity test
app/demo/           demo video (MP4 + SRT), recorder script, captured CLI/MCP output
bench/              reproducible snapshot audit, guard matrix benchmark, baseline, results.json
legacy/v2.1/        pre-season single-action receipt reader (kept for reference)
.env.example        optional RPC override template (no secrets)
Makefile            test, bench, verify, serve targets
```

## Built during Stocks Maxxing

`legacy/v2.1/` (a single-action receipt reader with 4 cases) existed before this build and is not claimed as season work. Everything under `app/` and `bench/` was written during the Stocks Maxxing season starting Dec 9, 2026: the ledger, ratio checks, onchain multiplier matching, pre-action guard, agent diff loop, MCP server, static web app, tests, benchmark, and demo.

## Limitations

- Read-only by design: no contracts deployed, no tokens launched, zero onchain transactions, and no onchain volume or Builder Code attribution.
- Web app corporate-action list, `paused_features`, and NAV feed addresses rely on the committed snapshot (`app/site/data/ledger.json`) because Coinbase's API does not send browser CORS headers. Multipliers, schedules, and Chainlink rounds are read live from Base RPC.
- US exchange holidays are not modelled in `market_open()`; only weekdays 09:30–16:00 America/New_York are checked.
- `ratio_check()` flags dividends that are `<= 0%` or `> +10%` as unusual, but does not verify declared cash payout per share against equity market price.
- GitHub Actions `schedule` has not fired automatically on this repository yet; recorded runs are manual (`workflow_dispatch`).
- Public Base RPC (`https://mainnet.base.org`) rate-limits bursts (HTTP 429). Unreadable tokens are reported as unknown and never coerced to zero.

## Disclaimer

This is an informational tool. It is not investment, legal, or tax advice. It does not trade, and it grants no rights in any underlying company. It is not affiliated with or endorsed by Coinbase, Base, or any issuer. Coinbase tokenized stocks are available only to eligible persons outside the United States.

## License

MIT
