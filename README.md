# Recordkeeper

**A read-only agent that keeps tokenized-stock records right through dividends and splits on Base, and tells other agents when not to act.**

**Live app:** https://f-lab-jd.github.io/recordkeeper/ · **Repo:** https://github.com/f-lab-jd/recordkeeper · **Agent log:** [`app/site/data/agent/`](app/site/data/agent/) (one commit per tick)

[![scheduled agent ticks](https://github.com/f-lab-jd/recordkeeper/actions/workflows/ledger-refresh-schedule.yml/badge.svg?event=schedule)](https://github.com/f-lab-jd/recordkeeper/actions/workflows/ledger-refresh-schedule.yml?query=event%3Aschedule) The agent runs unattended on GitHub Actions every 3 hours (`17 */3 * * *` UTC). Every run, scheduled or manual, passed or failed, is listed in the [run history](https://github.com/f-lab-jd/recordkeeper/actions/workflows/ledger-refresh-schedule.yml); the live app shows the scheduled-run count, failures and the current streak. The two manual runs of Dec 9 are listed under the earlier workflow name, [`refresh-ledger`](https://github.com/f-lab-jd/recordkeeper/actions/workflows/446862126).

Coinbase tokenized stocks on Base (B20) never rebase. When a dividend is reinvested or a stock splits, every holder's token balance stays the same and only the token's `uiMultiplier` changes. Base's integration guide lists several traps that follow from this. A pending change is live only while `effectiveAt() > block.timestamp`. A scheduled change matures with no event. The Chainlink NAV feed freezes around corporate actions and outside market hours, and protocols should "never settle or liquidate against a frozen feed". One token does not permanently equal one share.

Recordkeeper turns those rules into something an agent can call.

| What | How |
|---|---|
| **Ledger** | Every action from the Coinbase Tokenized Stocks API, read alongside `uiMultiplier` / `newUIMultiplier` / `effectiveAt` for every token at one pinned Base block; each token's latest applied ratio is compared with its onchain `uiMultiplier` (`match` / `mismatch` / `unreadable`, older rows `superseded`). States: `applied`, `scheduled`, `matured_unconfirmed`, `announced` (flagged `stale` when it waits far longer than applied actions did). |
| **Ratio check** | Each applied ratio is compared with the action's own description: "8-for-1" should be ×8, a reverse split should shrink share equivalents, and a cash dividend should be a small increase. Outliers are flagged for review and never silently corrected. |
| **Guard** (`check_intent`) | `liquidate`, `settle`, `rebalance`, `value` or `display` a token right now → **ALLOW / HOLD / BLOCK**, with reasons that cite the rule and the evidence. |
| **Agent loop** | Each tick diffs the ledger against the previous one, then writes alerts (`alerts.jsonl`) and a digest with share-equivalent changes and action items for the holdings you watch. |
| **MCP server** | `python3 -m recordkeeper mcp` exposes `check_intent` and `corporate_action_ledger` to any MCP client. |
| **Web app** | `app/site/` is a static page. It renders the agent's ledger snapshot and runs the guard and a wallet check live against Base RPC from the browser. |

Read-only by design: no private keys, no signing, no transactions, no API keys, and no wallet data stored.

Base Builder Code: `bc_0v8rodks`. Because Recordkeeper only reads Base and never sends a transaction, no onchain activity is attributed to this code.

## What it found (Base mainnet, 2026-12-09 07:24 UTC, block 68,053,358)

- **77** corporate actions across **74** tokens. **15** are applied and **62** are open, one per token. None is scheduled onchain yet.
- From notice to ratio change, applied actions took a **median of 14.5 days** and up to **30.7 days**. Four applied in the same transaction as their notice.
- **3** reverse splits are announced but not applied (OPNWc, BLNKc, CANc). One applied 8-for-1 split (SNDKc) moved the multiplier 1 → 8.
- **4** notices have waited **46–67 days** with no ratio change.
- **1** applied "Cash Dividend" (PMc) raised share equivalents by **+55.88%**. The onchain `uiMultiplier` (1.558821…) matches the issuer record, and Recordkeeper flags it as unusual for its description.
- Only **5 of 74** of these tokens have an onchain Chainlink NAV feed, so for the rest the guard blocks onchain settlement.

Every token's latest applied ratio is compared with its onchain `uiMultiplier` on each run; the counts are in `summary.onchain_match` / `onchain_mismatch` of the snapshot (Dec 9, block 68,057,593: 15 match, 0 mismatch). JNJc, PFEc, SNDKc, PMc and AAPLc were also checked by hand.

## Run it

Requires Python 3.11+ (standard library only). Node is optional and only used for the parity test and the demo recorder.

```bash
cd app
python3 -m recordkeeper ledger --out data/ledger.json          # build the ledger
python3 -m recordkeeper guard AAPLc liquidate --raw 12.5       # ALLOW / HOLD / BLOCK + share equivalents
python3 -m recordkeeper watch --portfolio portfolio.example.json --snapshot site/data/ledger.json   # agent loop (15 min ticks)
python3 -m recordkeeper replay --start 2026-12-01T00:00:00Z --portfolio portfolio.example.json     # replay recorded history
python3 -m recordkeeper mcp                                    # MCP server on stdio
python3 -m http.server -d site 8000                            # web app at http://127.0.0.1:8000
python3 -m unittest discover -s tests -t .                     # 28 tests, offline
```

MCP client config:

```json
{"mcpServers": {"recordkeeper": {"command": "python3", "args": ["-m", "recordkeeper", "mcp"], "cwd": "<repo>/app"}}}
```

`RECORDKEEPER_RPC` overrides the Base RPC endpoint (default `https://mainnet.base.org`).

## Guard rules

| Condition |  liquidate / settle | rebalance | value | display |
|---|---|---|---|---|
| TRANSFER paused (`paused_features` has 0) | BLOCK | BLOCK | — | — |
| Scheduled multiplier change (`effectiveAt > now`) | HOLD | HOLD | ALLOW + both share counts | ALLOW + both share counts |
| Schedule matured, issuer not yet APPLIED | HOLD | HOLD | — | — |
| No onchain NAV feed | BLOCK | — | HOLD | — |
| NAV feed > 25 h old in market hours | BLOCK | HOLD | HOLD | — |
| Market open, but no NAV round since today's 09:30 ET open | HOLD | — | — | — |
| US market closed (feed holds last value) | BLOCK | — | ALLOW, labelled | — |
| Latest applied ratio flagged unusual (e.g. PMc) | HOLD | ALLOW + warning | HOLD | ALLOW + warning |
| Split announced, not applied | — | HOLD | — | — |
| Any other open notice | ALLOW + note | ALLOW + note | ALLOW + note | ALLOW + note |

Multipliers, schedules and NAV feeds (with `decimals()`) are read from Base at decision time. The action list, `paused_features` and the feed list come from the Coinbase API via the latest agent snapshot, which the scheduled workflow (`.github/workflows/ledger-refresh-schedule.yml`) refreshes every 3 hours; `pages.yml` then republishes the site. Market hours are Mon–Fri 09:30–16:00 New York time. Exchange holidays are not modelled. Source: [Base tokenized-stock integration guide](https://docs.base.org/build-on-base/integrate-defi/list-tokenized-stocks).

## Layout

```
app/recordkeeper/   sources.py (API + RPC) · ledger.py · guard.py · agent.py · mcp.py · __main__.py
app/site/           static web app (index.html, app.js, style.css, data/ledger.json snapshot)
app/tests/          unit tests + Python/JS guard parity test
app/demo/           demo video (MP4 + SRT), recorder script, captured CLI/MCP output
legacy/v2.1/        earlier single-action receipt reader (kept for reference)
```

## Built during Stocks Maxxing

`legacy/v2.1` (a single-action receipt reader with 4 verified cases) existed before this build. Everything under `app/` was written during the season: the ledger, ratio checks, guard, agent loop, MCP server, web app, tests and demo.

## Disclaimer

This is an informational tool. It is not investment, legal or tax advice. It does not trade, and it gives no rights in any company. It is not affiliated with or endorsed by Coinbase, Base or any issuer. Coinbase tokenized stocks are available only to eligible persons outside the United States.

## License

MIT
