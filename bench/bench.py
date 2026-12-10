"""Reproducible snapshot audit, guard coverage vs naive baseline, parity check, and latency benchmark.

Usage:
  python3 bench/bench.py          # offline verification + writes bench/results.json
  python3 bench/bench.py --live   # also times 3 live Base mainnet guard.gather('AAPLc') reads
"""
import argparse
import json
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

from recordkeeper import guard, ledger  # noqa: E402
from tests.test_parity import APP, CASES, NODE  # noqa: E402


def audit_snapshot(path):
    snap = json.loads(path.read_text())
    rows = snap["rows"]
    tokens = snap["tokens"]
    recomputed = ledger.summarize(rows)
    mismatches = [k for k in recomputed if snap["summary"].get(k) != recomputed[k]]

    feeds = sorted(t["symbol"] for t in tokens.values() if t.get("nav_feed"))
    open_splits = sorted(r["symbol"] for r in rows if "reverse" in (r.get("description") or "").lower() and r["state"] != "applied")
    stale_ages = sorted(r["age_days"] for r in rows if r.get("stale") and r.get("age_days") is not None)
    same_tx = sorted(r["symbol"] for r in rows if r["state"] == "applied" and r.get("lag_hours") == 0)
    unusual = [
        {
            "symbol": r["symbol"],
            "description": r.get("description"),
            "share_change_pct": round(r["share_change_pct"], 2) if r.get("share_change_pct") is not None else None,
            "onchain_status": (r.get("onchain") or {}).get("status"),
            "ui_multiplier": (r.get("onchain") or {}).get("ui_multiplier"),
        }
        for r in rows
        if (r.get("check") or {}).get("status") == "unusual"
    ]
    lag = recomputed["lag_hours"] or {}
    return {
        "block": snap["block"],
        "block_hash": snap["block_hash"],
        "read_at": snap["read_at"],
        "actions": recomputed["actions"],
        "tokens": len(tokens),
        "applied": recomputed["applied"],
        "open": recomputed["open"],
        "scheduled": recomputed["scheduled"],
        "matured_unconfirmed": recomputed["matured_unconfirmed"],
        "stale_open": recomputed["stale_open"],
        "stale_age_days_range": [stale_ages[0], stale_ages[-1]] if stale_ages else None,
        "stale_after_days": recomputed["stale_after_days"],
        "lag_days_median": round(lag["median"] / 24, 1) if "median" in lag else None,
        "lag_days_max": round(lag["max"] / 24, 1) if "max" in lag else None,
        "same_tx_applied": len(same_tx),
        "open_reverse_splits": open_splits,
        "nav_feed_tokens": len(feeds),
        "nav_feed_symbols": feeds,
        "onchain_match": recomputed["onchain_match"],
        "onchain_mismatch": recomputed["onchain_mismatch"],
        "unusual_ratios": unusual,
        "summary_mismatches": mismatches,
    }


def eval_guard_matrix():
    total = 0
    counts = {"ALLOW": 0, "HOLD": 0, "BLOCK": 0}
    py_out = {}
    for name, f, now in CASES:
        py_out[name] = {}
        for intent in sorted(guard.INTENTS):
            d = guard.decide(intent, f, now)
            total += 1
            counts[d["verdict"]] += 1
            py_out[name][intent] = [d["verdict"], sorted(r["code"] for r in d["reasons"])]

    parity_checked = False
    parity_failures = 0
    if shutil.which("node"):
        parity_checked = True
        payload = json.dumps([{"name": n, "facts": f, "now": t} for n, f, t in CASES])
        js = json.loads(
            subprocess.run(["node", "-e", NODE, str(APP)], input=payload, capture_output=True, text=True, check=True).stdout
        )
        for name in py_out:
            for intent in py_out[name]:
                if js[name][intent] != py_out[name][intent]:
                    parity_failures += 1

    return {
        "scenarios": len(CASES),
        "intents": len(guard.INTENTS),
        "n": total,
        "verdicts": counts,
        "recordkeeper_protected": counts["HOLD"] + counts["BLOCK"],
        "naive_baseline_protected": 0,
        "python_js_parity_checked": parity_checked,
        "python_js_parity_failures": parity_failures,
    }


def bench_latency(iterations=1000):
    samples = []
    failures = 0
    for i in range(iterations):
        _, f, now = CASES[i % len(CASES)]
        intent = sorted(guard.INTENTS)[i % len(guard.INTENTS)]
        t0 = time.perf_counter()
        try:
            guard.decide(intent, f, now)
        except Exception:
            failures += 1
        samples.append((time.perf_counter() - t0) * 1000.0)
    samples.sort()
    return {
        "n": iterations,
        "mean_ms": round(statistics.mean(samples), 4),
        "p50_ms": round(samples[len(samples) // 2], 4),
        "p95_ms": round(samples[int(len(samples) * 0.95) - 1], 4),
        "failures": failures,
    }


def bench_live(runs=3):
    samples = []
    failures = 0
    last_block = None
    for _ in range(runs):
        t0 = time.perf_counter()
        try:
            facts = guard.gather("AAPLc")
            guard.decide("liquidate", facts, facts["now"])
            last_block = facts["block"]
        except Exception:
            failures += 1
        samples.append((time.perf_counter() - t0) * 1000.0)
    samples.sort()
    return {
        "n": runs,
        "mean_ms": round(statistics.mean(samples), 1),
        "p50_ms": round(samples[len(samples) // 2], 1),
        "p95_ms": round(samples[-1], 1),
        "failures": failures,
        "last_block": last_block,
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--live", action="store_true", help="Also run 3 live Base mainnet guard reads")
    p.add_argument("--out", default=str(ROOT / "bench" / "results.json"))
    args = p.parse_args()

    snap_path = ROOT / "app" / "site" / "data" / "ledger.json"
    results = {
        "mode": "offline+live" if args.live else "offline",
        "snapshot": audit_snapshot(snap_path),
        "guard_matrix": eval_guard_matrix(),
        "guard_latency_ms": bench_latency(1000),
    }
    if args.live:
        results["live_guard_ms"] = bench_live(3)

    out_path = Path(args.out)
    out_path.write_text(json.dumps(results, indent=2) + "\n")

    s = results["snapshot"]
    g = results["guard_matrix"]
    lat = results["guard_latency_ms"]
    print(f"Snapshot block {s['block']:,} ({s['read_at']}): {s['actions']} actions / {s['tokens']} tokens "
          f"({s['applied']} applied, {s['open']} open, {s['stale_open']} stale, "
          f"{s['onchain_match']}/{s['applied']} onchain match, {s['nav_feed_tokens']}/{s['tokens']} NAV feeds)")
    print(f"Guard matrix (n={g['n']}): {g['verdicts']} | Recordkeeper protected {g['recordkeeper_protected']}/{g['n']} "
          f"vs naive baseline 0/{g['n']} | Py/JS parity failures: {g['python_js_parity_failures']}")
    print(f"Guard decide() latency (n={lat['n']}): mean {lat['mean_ms']} ms, p50 {lat['p50_ms']} ms, "
          f"p95 {lat['p95_ms']} ms, failures {lat['failures']}")
    if s["summary_mismatches"] or g["python_js_parity_failures"] or lat["failures"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
