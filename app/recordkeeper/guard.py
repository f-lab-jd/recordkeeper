"""Pre-action guard for agents that hold or lend against Coinbase tokenized stocks on Base.

An agent asks: "may I <intent> <token> right now?"  The guard answers ALLOW, HOLD or BLOCK with
reasons that cite the rule (Base integration docs) and the evidence (Coinbase record, Base reads).

Rules come from https://docs.base.org/build-on-base/integrate-defi/list-tokenized-stocks :
  * a pending multiplier update is live while effectiveAt() > block.timestamp
  * maturation emits no event; the NAV feed is paused around corporate actions
  * "never settle or liquidate against a frozen feed"; feeds hold the last value off-hours
  * paused_features 0 = TRANSFER paused
"""
from datetime import datetime, timezone
from decimal import InvalidOperation, ROUND_DOWN, Decimal
from zoneinfo import ZoneInfo

from . import sources as S
from .ledger import WAD, classify, iso, match_onchain

INTENTS = {
    "liquidate": "Sell or seize collateral priced by the NAV feed",
    "settle": "Settle an option, loan or trade against the NAV feed",
    "rebalance": "Trade toward target weights or share counts",
    "value": "Mark a position to market for a report or credit limit",
    "display": "Show a holder their share-equivalent balance",
}
SEVERITY = {"ALLOW": 0, "HOLD": 1, "BLOCK": 2}
DOCS = "https://docs.base.org/build-on-base/integrate-defi/list-tokenized-stocks"
NY = ZoneInfo("America/New_York")
FEED_HEARTBEAT = 24 * 3600


def market_open(now):
    """US regular session, Mon-Fri 09:30-16:00 New York time. Exchange holidays are not modelled."""
    t = datetime.fromtimestamp(now, NY)
    minutes = t.hour * 60 + t.minute
    return t.weekday() < 5 and 570 <= minutes < 960


def session_open(now):
    """Unix time of today's 09:30 New York open (meaningful only while market_open(now))."""
    t = datetime.fromtimestamp(now, NY)
    return int(t.replace(hour=9, minute=30, second=0, microsecond=0).timestamp())


def decide(intent, facts, now):
    """Pure function. facts: token, chain, feed, open_actions, paused_features, applied_lag_median_h."""
    if intent not in INTENTS:
        raise ValueError(f"intent must be one of {sorted(INTENTS)}")
    reasons = []

    def add(verdict, code, text, intents):
        if intent in intents:
            reasons.append({"verdict": verdict, "code": code, "reason": text})

    transfer_intents = {"liquidate", "settle", "rebalance"}
    price_intents = {"liquidate", "settle"}

    if 0 in (facts.get("paused_features") or []):
        add("BLOCK", "transfer_paused", "TRANSFER is paused on the token contract.", transfer_intents)

    chain = facts.get("chain") or {}
    if "error" in chain or not chain:
        add("HOLD", "onchain_unreadable", "Could not read the token's multiplier state from Base.",
            set(INTENTS))
    else:
        cur, new, eff = int(chain["multiplier_wad"]), int(chain["scheduled_wad"]), int(chain["effective_at"])
        if eff > now and new != cur:
            mins = (eff - now) // 60
            text = (f"Multiplier changes {Decimal(cur) / WAD} -> {Decimal(new) / WAD} at {iso(eff)} "
                    f"(in {mins // 60}h {mins % 60}m). Share-based targets and the NAV feed are in a "
                    f"corporate-action window.")
            add("HOLD", "scheduled_update", text, {"liquidate", "settle", "rebalance"})
            add("ALLOW", "scheduled_update", text + " Show both the current and scheduled share equivalents.",
                {"display", "value"})

    feed = facts.get("feed")
    if feed is None:
        add("BLOCK", "no_nav_feed", "No Chainlink NAV feed is configured for this token, so there is no "
            "onchain reference price to settle against.", price_intents)
        add("HOLD", "no_nav_feed", "No onchain NAV feed; value only from a disclosed offchain source.", {"value"})
    elif "error" in feed:
        add("BLOCK", "feed_unreadable", "The NAV feed could not be read.", price_intents | {"value"})
    elif feed.get("answer") is None or feed["answer"] <= 0 or not feed.get("updated_at") or feed["updated_at"] <= 0 or feed.get("round_id") == 0:
        add("BLOCK", "feed_invalid", "The NAV feed returned an invalid price or zero timestamp; treat it as unusable.",
            price_intents | {"value"})
    else:
        age = now - feed["updated_at"]
        hours = round(age / 3600, 1)
        if market_open(now) and age > FEED_HEARTBEAT + 3600:
            add("BLOCK", "feed_stale", f"Market is open but the NAV feed last updated {hours}h ago "
                "(heartbeat is 24h): treat it as frozen.", price_intents)
            add("HOLD", "feed_stale", f"NAV feed is {hours}h old during market hours.", {"value", "rebalance"})
        elif market_open(now) and feed["updated_at"] < session_open(now):
            add("HOLD", "feed_quiet_session", f"Market is open but the NAV feed has not published since today's "
                f"09:30 ET open (last update {hours}h ago). It may be paused for a corporate action or the price "
                "may not have moved 0.5%; wait for a fresh round before settling.", price_intents)
        elif not market_open(now):
            add("BLOCK", "feed_offhours", f"US market is closed; the NAV feed holds its last value "
                f"({feed['answer']} from {hours}h ago). Base docs: never settle or liquidate against a "
                "frozen feed.", price_intents)
            add("ALLOW", "feed_offhours", f"Off-hours value {feed['answer']} is {hours}h old; label it as such.",
                {"value"})

    last = facts.get("last_applied")
    if last and (last.get("onchain") or {}).get("status") == "mismatch":
        text = (f"The latest applied ratio for this token ({last.get('description')}, {last.get('applied_at')}, "
                f"{last['id']}) does not match onchain uiMultiplier ({last['onchain'].get('ui_multiplier')}).")
        add("BLOCK", "onchain_mismatch", text + " Do not settle, liquidate, rebalance or mark value until reconciled.",
            {"liquidate", "settle", "rebalance", "value"})
        add("HOLD", "onchain_mismatch", text + " Warn holders before displaying share equivalents.", {"display"})
    if last and (last.get("check") or {}).get("status") == "unusual":
        text = (f"The latest applied ratio for this token ({last.get('description')}, {last.get('applied_at')}, "
                f"{last['id']}) is flagged: {last['check']['note']}")
        add("HOLD", "ratio_flagged", text + " Hold valuation-dependent actions until it is confirmed.",
            {"liquidate", "settle", "value"})
        add("ALLOW", "ratio_flagged", text + " Show the share count with this warning.", {"display", "rebalance"})

    for a in facts.get("open_actions") or []:
        if a.get("state") == "matured_unconfirmed":
            add("HOLD", "matured_unconfirmed", f"An onchain schedule matured at {a.get('effective_at')} but "
                f"Coinbase still lists {a['id']} as ANNOUNCED; the feed may stay paused until confirmed.",
                {"liquidate", "settle", "rebalance"})
        else:
            med = facts.get("applied_lag_median_h")
            wait = f" Applied actions so far took a median {round(med / 24, 1)} days from notice to ratio change." \
                if med else ""
            if "split" in (a.get("description") or "").lower():
                add("HOLD", "open_split", f"{a.get('description')} announced {a.get('announced_at')} ({a['id']}) "
                    "is not applied: share counts will change by a large factor at a time not yet scheduled "
                    "onchain. Do not rebalance toward share-count targets until it applies.", {"rebalance"})
            add("ALLOW", "open_notice", f"{a.get('description') or 'Corporate action'} announced "
                f"{a.get('announced_at')} ({a['id']}) is not applied yet. Keep accounting in raw units; share "
                f"equivalents will change when it applies.{wait}", set(INTENTS))

    verdict = max((r["verdict"] for r in reasons), key=SEVERITY.get, default="ALLOW")
    return {"intent": intent, "verdict": verdict, "reasons": reasons, "rules": DOCS, "checked_at": iso(now)}


def read_feed(feed_address, block_tag):
    r, dec = S.rpc_batch([S.eth_call(feed_address, S.LATEST_ROUND, block_tag), S.eth_call(feed_address, S.DECIMALS, block_tag)])
    if isinstance(r, Exception) or isinstance(dec, Exception):
        return {"address": feed_address, "error": "feed read failed"}
    try:
        round_id = S.word(r, 0)
        answer = S.signed_word(r, 1) / 10 ** S.word(dec)
        updated_at = S.word(r, 3)
    except S.SourceError:
        return {"address": feed_address, "error": "feed read failed"}
    return {"address": feed_address, "round_id": round_id, "answer": answer, "updated_at": updated_at}


def find_token(query):
    q = query.strip().lower()
    for t in S.tokens():
        if t["contract_address"].lower() == q or (t.get("symbol") or "").lower() == q:
            return t
    raise S.SourceError(f"{query} is not a listed Coinbase tokenized stock")


def gather(query, ledger=None):
    """Collect live facts for one token. `ledger` (from ledger.build) is optional, for lag stats."""
    token = find_token(query)
    address = token["contract_address"].lower()
    block = S.latest_block()
    tag = hex(block["number"])
    now = block["timestamp"]
    reads = S.rpc_batch([S.eth_call(address, s, tag) for s in (S.UI_MULTIPLIER, S.NEW_UI_MULTIPLIER, S.EFFECTIVE_AT)])
    if any(isinstance(x, Exception) for x in reads):
        chain = {"error": "read failed"}
    else:
        try:
            chain = {"multiplier_wad": str(S.word(reads[0])), "scheduled_wad": str(S.word(reads[1])),
                     "effective_at": S.word(reads[2])}
        except S.SourceError:
            chain = {"error": "read failed"}
    feeds = S.nav_feeds()
    feed = read_feed(feeds[address], tag) if address in feeds else None
    actions = [a for a in S.corporate_actions() if (a.get("contract_address") or "").lower() == address]
    rows = [classify(S.corporate_action(a["id"]), chain, now) for a in actions]
    match_onchain(rows, {address: chain})
    open_actions = [r for r in rows if r["state"] != "applied"]
    applied = sorted((r for r in rows if r["state"] == "applied"), key=lambda r: r.get("applied_at") or "")
    med = (ledger or {}).get("summary", {}).get("lag_hours", {}) or {}
    return {
        "token": {"symbol": token.get("symbol"), "address": address, "name": token.get("name"),
                  "decimals": token.get("decimals")},
        "block": block["number"], "now": now,
        "chain": chain, "feed": feed, "open_actions": open_actions,
        "last_applied": applied[-1] if applied else None,
        "paused_features": token.get("paused_features") or [],
        "applied_lag_median_h": med.get("median"),
    }


def position(facts, raw_units):
    """Share equivalents for a raw token amount now and after any scheduled update (presentation only)."""
    try:
        raw = Decimal(str(raw_units))
    except (InvalidOperation, ValueError) as e:
        raise ValueError("raw_amount must be a finite non-negative number") from e
    if not raw.is_finite() or raw.is_signed():
        raise ValueError("raw_amount must be a finite non-negative number")
    chain = facts["chain"]
    cur = Decimal(chain["multiplier_wad"]) / WAD
    out = {"raw": str(raw_units), "share_equivalents": str((raw * cur).quantize(Decimal("0.000001"), rounding=ROUND_DOWN))}
    if int(chain["effective_at"]) > facts["now"] and chain["scheduled_wad"] != chain["multiplier_wad"]:
        new = Decimal(chain["scheduled_wad"]) / WAD
        out.update(after_scheduled=str((raw * new).quantize(Decimal("0.000001"), rounding=ROUND_DOWN)),
                   effective_at=iso(int(chain["effective_at"])))
    return out


def wallet_positions(address, token_addresses):
    """balanceOf and balanceOfUI for an address across tokens (read-only)."""
    arg = S.address_arg(address)
    addrs = sorted(set(a.lower() for a in token_addresses))
    calls = [S.eth_call(t, sel + arg) for t in addrs for sel in (S.BALANCE_OF, S.BALANCE_OF_UI)]
    res = S.rpc_batch(calls)
    held, unread = [], []
    for i, t in enumerate(addrs):
        raw, ui = res[2 * i], res[2 * i + 1]
        if isinstance(raw, Exception) or isinstance(ui, Exception):
            unread.append(t)  # unknown, not zero
            continue
        try:
            raw_val, ui_val = S.word(raw), S.word(ui)
        except S.SourceError:
            unread.append(t)
            continue
        if raw_val:
            held.append({"token": t, "raw": str(raw_val), "ui": str(ui_val)})
    return {"held": held, "unreadable": unread}


def now_utc():
    return int(datetime.now(timezone.utc).timestamp())
