"""The Recordkeeper agent loop: snapshot -> diff -> alerts -> action items for each watched portfolio.

It never trades or signs. Its output is what a human or another agent needs to keep records right:
what changed, which receipts prove it, how share equivalents moved, and which actions to pause.
"""
import json
import os
from copy import deepcopy
from decimal import ROUND_DOWN, Decimal
from pathlib import Path

from .ledger import iso, summarize, ts

KINDS = ("new_notice", "scheduled", "schedule_cancelled", "matured_unconfirmed", "applied", "stale_notice")


def diff(prev, curr):
    """Compare two ledger snapshots (dicts from ledger.build) and return alerts, oldest first."""
    before = {r["id"]: r for r in (prev or {}).get("rows", [])}
    alerts = []
    for r in curr["rows"]:
        old = before.get(r["id"])
        kind = None
        if old is None and r["state"] != "applied":
            kind = "new_notice"
        elif old is None and r["state"] == "applied":
            kind = "applied"
        elif old["state"] != r["state"]:
            if r["state"] in ("scheduled", "matured_unconfirmed", "applied"):
                kind = r["state"]
            elif old["state"] == "scheduled" and r["state"] == "announced":
                kind = "schedule_cancelled"
        elif r.get("stale") and not old.get("stale"):
            kind = "stale_notice"
        if kind:
            alerts.append({"kind": kind, "at": r.get("applied_at") if kind == "applied" else curr["read_at"],
                           "symbol": r["symbol"], "token": r["token"], "action_id": r["id"],
                           "description": r.get("description"), "row": r})
    alerts.sort(key=lambda a: ts(a["at"]) or 0)
    return alerts


def action_items(alert, holdings, policy):
    """Translate one alert into concrete steps for a portfolio. holdings: {symbol: raw token amount}."""
    r, sym = alert["row"], alert["symbol"]
    items = []
    held = holdings.get(sym)
    if alert["kind"] == "applied":
        before, after = r.get("multiplier_before"), r.get("multiplier_after")
        if held is not None and before and after:
            b = (Decimal(str(held)) * Decimal(str(before))).quantize(Decimal("0.000001"), rounding=ROUND_DOWN)
            a = (Decimal(str(held)) * Decimal(str(after))).quantize(Decimal("0.000001"), rounding=ROUND_DOWN)
            items.append(f"Update {sym} share equivalents for {held} tokens: {b} -> {a} "
                         f"(raw token balance unchanged).")
        if policy.get("keeper") and held is not None:
            items.append(f"Re-enable {sym} liquidation/settlement only after the NAV feed publishes a "
                         f"post-action value (check updatedAt > {r.get('applied_at')}).")
    elif alert["kind"] == "scheduled":
        if held is not None:
            items.append(f"{sym} multiplier changes at {r.get('effective_at')}: freeze share-based rebalancing "
                         f"and liquidations for {sym} until then; raw balance {held} stays the same.")
    elif alert["kind"] == "matured_unconfirmed":
        if held is not None:
            items.append(f"{sym} schedule matured onchain at {r.get('effective_at')} without an event and "
                         f"without issuer confirmation: re-read balanceOfUI and keep {sym} keepers paused.")
    elif alert["kind"] == "schedule_cancelled":
        if held is not None:
            items.append(f"{sym} scheduled change was cancelled: discard the projected share count.")
    elif alert["kind"] == "new_notice":
        if held is not None:
            items.append(f"{sym}: {r.get('description') or 'corporate action'} announced. Nothing changes yet; "
                         f"watch for the onchain schedule. Do not treat 1 {sym} as 1 share.")
    elif alert["kind"] == "stale_notice":
        if held is not None:
            items.append(f"{sym} notice {r['id']} is {r.get('age_days')} days old with no ratio change: ask the "
                         f"issuer or flag it in reports as unresolved.")
    return items


def run_once(curr, state_path, portfolio, out_dir):
    """One agent tick. Reads the previous snapshot, writes alerts and a digest, stores the new snapshot."""
    state_path, out_dir = Path(state_path), Path(out_dir)
    prev = json.loads(state_path.read_text()) if state_path.is_file() else None
    if (prev and not curr.get("replay") and not prev.get("replay")
            and curr.get("block") is not None and prev.get("block") is not None
            and curr["block"] < prev["block"]):
        raise ValueError(f"refusing to regress ledger state from block {prev['block']} to {curr['block']}")
    alerts = diff(prev, curr) if prev else []  # first tick only stores the baseline
    holdings = (portfolio or {}).get("holdings", {})
    policy = (portfolio or {}).get("policy", {})
    for a in alerts:
        a["action_items"] = action_items(a, holdings, policy)
    out_dir.mkdir(parents=True, exist_ok=True)
    with (out_dir / "alerts.jsonl").open("a") as f:
        for a in alerts:
            f.write(json.dumps({k: v for k, v in a.items() if k != "row"}) + "\n")
    (out_dir / "digest.md").write_text(digest(curr, alerts, holdings, first_run=prev is None))
    state_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = state_path.with_suffix(state_path.suffix + ".tmp")
    tmp.write_text(json.dumps(curr))
    os.replace(tmp, state_path)
    return alerts


def digest(curr, alerts, holdings, first_run=False):
    s = curr["summary"]
    lag = s.get("lag_hours") or {}
    where = "replayed from issuer timestamps" if curr.get("replay") else f"Base block {curr['block']:,}"
    lines = [f"# Recordkeeper digest — {curr['read_at']} ({where})", "",
             f"{s['actions']} corporate actions tracked: {s['applied']} applied, {s['open']} open on "
             f"{s['tokens_with_open_actions']} tokens, {s['scheduled']} scheduled onchain, "
             f"{s['matured_unconfirmed']} matured without issuer confirmation, {s['stale_open']} stale "
             f"(> {s['stale_after_days']} days).",
             f"Notice → ratio change so far: median {round((lag.get('median') or 0) / 24, 1)} days, "
             f"max {round((lag.get('max') or 0) / 24, 1)} days." if lag else "", ""]
    if first_run:
        lines += ["First run: baseline stored. Alerts start from the next tick.", ""]
    mine = [a for a in alerts if a["symbol"] in holdings]
    other = [a for a in alerts if a["symbol"] not in holdings]
    lines += [f"## Your holdings ({len(mine)} alerts)", ""]
    for a in mine:
        lines.append(f"- **{a['kind']}** {a['symbol']} — {a['description'] or ''} · [record]({a['row']['source']})"
                     + "".join(f" · [receipt]({u})" for u in a["row"]["receipts"][-1:]))
        lines += [f"  - {i}" for i in a["action_items"]]
    if not mine:
        lines.append("- Nothing changed for your holdings.")
    lines += ["", f"## Everything else ({len(other)} alerts)", ""]
    lines += [f"- {a['kind']} {a['symbol']} {a['description'] or ''}" for a in other[:40]]
    return "\n".join(lines) + "\n"


def rewind(curr, as_of):
    """Reconstruct what the ledger looked like at `as_of` from the issuer's own timestamps.

    Actions announced after as_of are dropped; actions applied after as_of go back to 'announced'.
    Used by `replay` so the agent's alerts can be demonstrated on real, already-recorded history.
    """
    cut = ts(as_of)
    past = deepcopy(curr)
    rows = []
    for r in past["rows"]:
        if (ts(r["announced_at"]) or 0) > cut:
            continue
        if r["state"] == "applied" and (ts(r.get("applied_at")) or 0) > cut:
            r.update(state="announced", issuer_status="ANNOUNCED")
            for k in ("applied_at", "lag_hours", "multiplier_before", "multiplier_after", "share_change_pct"):
                r.pop(k, None)
        r["age_days"] = round((cut - (ts(r["announced_at"]) or cut)) / 86400, 1)
        rows.append(r)
    past.update(rows=rows, read_at=iso(cut), summary=summarize(rows), replay=True)
    return past
