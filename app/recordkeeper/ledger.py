"""Build a ledger of every Coinbase tokenized-stock corporate action, cross-checked against Base.

States (one per action):
  applied               issuer says APPLIED (multiplier change confirmed by Coinbase)
  scheduled             issuer says ANNOUNCED and the token has a live onchain schedule
                        (effectiveAt() > block.timestamp) -> share equivalents change at a known time
  matured_unconfirmed   issuer still says ANNOUNCED but the onchain schedule has already matured
                        (no event is emitted at maturation, so log-only indexers miss this)
  announced             issuer says ANNOUNCED, nothing scheduled onchain yet
Per Base docs: pending updates are detected with effectiveAt() > block.timestamp, never effectiveAt()==0.
"""
import re
from datetime import datetime, timezone
from decimal import Decimal
from statistics import median

from . import sources as S

APPLIED = "CORPORATE_ACTION_STATUS_APPLIED"
ANNOUNCED = "CORPORATE_ACTION_STATUS_ANNOUNCED"
WAD = Decimal(10) ** 18
BASESCAN = "https://basescan.org/tx/"


def ts(text):
    return int(datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()) if text else None


def iso(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if seconds else None


def read_onchain(token_addresses):
    """uiMultiplier / newUIMultiplier / effectiveAt for each token at one pinned block."""
    block = S.latest_block()
    tag = hex(block["number"])
    addrs = sorted(set(a.lower() for a in token_addresses))
    calls = [S.eth_call(a, sel, tag) for a in addrs for sel in (S.UI_MULTIPLIER, S.NEW_UI_MULTIPLIER, S.EFFECTIVE_AT)]
    res = S.rpc_batch(calls)
    out = {}
    for i, a in enumerate(addrs):
        trio = res[3 * i:3 * i + 3]
        if any(isinstance(x, Exception) for x in trio):
            out[a] = {"error": "onchain read failed"}
            continue
        try:
            cur, new, eff = (S.word(x) for x in trio)
        except S.SourceError:
            out[a] = {"error": "onchain read failed"}
            continue
        out[a] = {"multiplier_wad": str(cur), "scheduled_wad": str(new), "effective_at": eff}
    return block, out


def classify(action, chain, now):
    """Pure function: action record + onchain read for its token + block time -> ledger row."""
    status = action.get("status")
    announced = ts(action.get("announced_at"))
    row = {
        "id": action["id"],
        "symbol": action.get("symbol"),
        "token": (action.get("contract_address") or "").lower(),
        "description": action.get("description"),
        "issuer_status": "APPLIED" if status == APPLIED else "ANNOUNCED" if status == ANNOUNCED else status,
        "announced_at": action.get("announced_at"),
        "applied_at": action.get("applied_at"),
        "source": f"{S.API}/corporate-actions/{action['id']}",
        "receipts": [BASESCAN + a["tx_hash"] for a in action.get("announcements") or [] if a.get("tx_hash")],
        "age_days": round((now - announced) / 86400, 1) if announced else None,
    }
    if status == APPLIED:
        before, after = action.get("multiplier_before"), action.get("multiplier_after")
        applied = ts(action.get("applied_at"))
        row.update(state="applied",
                   lag_hours=round((applied - announced) / 3600, 2) if applied and announced else None,
                   multiplier_before=before, multiplier_after=after,
                   share_change_pct=float((Decimal(str(after)) / Decimal(str(before)) - 1) * 100)
                   if before and after else None)
        row["check"] = ratio_check(row.get("description"), before, after)
        return row
    c = chain or {}
    if "error" in c or not c:
        row.update(state="announced", onchain="unreadable")
        return row
    cur, new, eff = int(c["multiplier_wad"]), int(c["scheduled_wad"]), int(c["effective_at"])
    row["multiplier"] = str(Decimal(cur) / WAD)
    if eff > now and new != cur:
        row.update(state="scheduled", effective_at=iso(eff), seconds_to_effect=eff - now,
                   scheduled_multiplier=str(Decimal(new) / WAD),
                   share_change_pct=float((Decimal(new) / Decimal(cur) - 1) * 100))
    elif announced and announced < eff <= now:
        # A schedule created after this notice has already matured; Coinbase has not marked it APPLIED.
        row.update(state="matured_unconfirmed", effective_at=iso(eff))
    else:
        row.update(state="announced")
    return row


SPLIT = re.compile(r"(\d+)\s*-\s*for\s*-\s*(\d+)", re.I)


def ratio_check(description, before, after):
    """Sanity-check an applied ratio against what its description says. Flags; never corrects."""
    if not before or not after:
        return {"status": "missing", "note": "Issuer record has no ratio."}
    ratio = Decimal(str(after)) / Decimal(str(before))
    text = description or ""
    m = SPLIT.search(text)
    if m and "reverse" not in text.lower():
        expected = Decimal(m.group(1)) / Decimal(m.group(2))
        ok = abs(ratio - expected) <= expected * Decimal("0.001")
        return {"status": "consistent" if ok else "unusual",
                "note": f"{text}: expected x{expected}, observed x{ratio:.6f}."}
    if "reverse" in text.lower():
        ok = ratio < 1
        return {"status": "consistent" if ok else "unusual",
                "note": f"Reverse split should shrink share equivalents; observed x{ratio:.6f}."}
    if "dividend" in text.lower():
        if ratio <= 1:
            return {"status": "unusual", "note": f"A dividend should raise the multiplier; observed x{ratio:.6f}."}
        if ratio > Decimal("1.10"):
            return {"status": "unusual", "note": f"Observed +{(ratio - 1) * 100:.2f}% for a cash dividend, far above "
                    "typical single-payment yields. Verify with the issuer before relying on it."}
        return {"status": "consistent", "note": f"+{(ratio - 1) * 100:.4f}% share equivalents: direction and size "
                "(under +10%) fit a cash dividend. The amount itself is not checked against the payout."}
    return {"status": "unchecked", "note": "No rule for this action type."}


def match_onchain(rows, chain):
    """For each token's most recent applied action, compare the issuer's multiplier_after with the
    token's current uiMultiplier read at the pinned block. Older applied actions are 'superseded'."""
    latest = {}
    for r in rows:
        if r["state"] == "applied" and (r["token"] not in latest or (r.get("applied_at") or "") > (latest[r["token"]].get("applied_at") or "")):
            latest[r["token"]] = r
    for r in rows:
        if r["state"] != "applied":
            continue
        c = chain.get(r["token"]) or {}
        if r is not latest.get(r["token"]):
            r["onchain"] = {"status": "superseded"}
        elif "multiplier_wad" not in c or not r.get("multiplier_after"):
            r["onchain"] = {"status": "unreadable"}
        else:
            onchain = Decimal(c["multiplier_wad"]) / WAD
            issuer = Decimal(str(r["multiplier_after"]))
            ok = abs(onchain - issuer) <= onchain * Decimal("1e-12")  # issuer value is a JSON double
            r["onchain"] = {"status": "match" if ok else "mismatch", "ui_multiplier": str(onchain)}


def summarize(rows):
    applied = [r for r in rows if r["state"] == "applied" and r.get("lag_hours") is not None]
    lags = sorted(r["lag_hours"] for r in applied)
    open_rows = [r for r in rows if r["state"] != "applied"]
    med = median(lags) if lags else None
    stale_after = max(30 * 24, 3 * med) if med else 30 * 24
    for r in open_rows:
        r["stale"] = bool(r.get("age_days") is not None and r["age_days"] * 24 > stale_after)
    return {
        "actions": len(rows),
        "applied": len(applied),
        "open": len(open_rows),
        "scheduled": sum(r["state"] == "scheduled" for r in rows),
        "matured_unconfirmed": sum(r["state"] == "matured_unconfirmed" for r in rows),
        "tokens_with_open_actions": len({r["token"] for r in open_rows}),
        "stale_open": sum(r.get("stale", False) for r in open_rows),
        "stale_after_days": round(stale_after / 24, 1),
        "unusual_ratios": sum((r.get("check") or {}).get("status") == "unusual" for r in rows),
        "onchain_match": sum((r.get("onchain") or {}).get("status") == "match" for r in rows),
        "onchain_mismatch": sum((r.get("onchain") or {}).get("status") == "mismatch" for r in rows),
        "lag_hours": {"min": lags[0], "median": med, "max": lags[-1]} if lags else None,
    }


def build():
    actions = S.corporate_actions()
    # The list endpoint omits ratios and receipts; fetch the detail record for each action.
    actions = [S.corporate_action(a["id"]) for a in actions]
    all_tokens = {a["contract_address"] for a in actions if a.get("contract_address")}
    block, chain = read_onchain(all_tokens)
    now = block["timestamp"]
    rows = [classify(a, chain.get((a.get("contract_address") or "").lower()), now) for a in actions]
    match_onchain(rows, chain)
    rows.sort(key=lambda r: (r["state"] == "applied", -(ts(r["announced_at"]) or 0)))
    feeds = S.nav_feeds()
    listed = {t["contract_address"].lower(): t for t in S.tokens()}
    tracked = {r["token"] for r in rows}
    token_info = {a: {"symbol": listed.get(a, {}).get("symbol"), "decimals": listed.get(a, {}).get("decimals"),
                      "paused_features": listed.get(a, {}).get("paused_features") or [],
                      "nav_feed": feeds.get(a)} for a in sorted(tracked)}
    return {
        "read_at": iso(now),
        "tokens": token_info,
        "block": block["number"],
        "block_hash": block["hash"],
        "sources": {"issuer": S.API + "/corporate-actions", "rpc": S.RPC},
        "summary": summarize(rows),
        "rows": rows,
    }
