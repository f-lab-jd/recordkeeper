"""Recordkeeper CLI. Every command is read-only: no keys, no signing, no transactions."""
import argparse
import json
import sys
import time
from pathlib import Path

from . import agent, guard, ledger


def load(path):
    return json.loads(Path(path).read_text()) if path else None


def main(argv=None):
    p = argparse.ArgumentParser(prog="recordkeeper", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("ledger", help="Build the corporate-action ledger from Coinbase + Base")
    s.add_argument("--out", help="Write JSON here (default: stdout summary)")

    s = sub.add_parser("guard", help="May an agent <intent> <token> right now?")
    s.add_argument("token", help="Symbol (e.g. AAPLc) or contract address")
    s.add_argument("intent", choices=sorted(guard.INTENTS))
    s.add_argument("--raw", help="Raw token amount to convert to share equivalents")

    s = sub.add_parser("watch", help="Run the agent loop")
    s.add_argument("--portfolio", help="JSON: {holdings: {SYMBOL: raw amount}, policy: {keeper: true}}")
    s.add_argument("--state", default="data/state.json")
    s.add_argument("--out", default="out")
    s.add_argument("--interval", type=int, default=900, help="Seconds between ticks")
    s.add_argument("--once", action="store_true")
    s.add_argument("--snapshot", help="Also write the latest ledger JSON here (e.g. site/data/ledger.json)")

    s = sub.add_parser("replay", help="Replay recorded history through the agent (no live writes)")
    s.add_argument("--ledger", help="Ledger JSON to replay (default: build live)")
    s.add_argument("--start", required=True, help="ISO time of the baseline, e.g. 2026-12-01T00:00:00Z")
    s.add_argument("--end", help="ISO time to replay up to (default: ledger read time)")
    s.add_argument("--portfolio")
    s.add_argument("--out", default="out/replay")

    sub.add_parser("mcp", help="Serve the tools over MCP (stdio)")

    a = p.parse_args(argv)
    if a.cmd == "ledger":
        L = ledger.build()
        if a.out:
            Path(a.out).parent.mkdir(parents=True, exist_ok=True)
            Path(a.out).write_text(json.dumps(L, indent=1))
        print(json.dumps(L["summary"], indent=1))
    elif a.cmd == "guard":
        facts = guard.gather(a.token)
        out = {"token": facts["token"], "block": facts["block"], "decision": guard.decide(a.intent, facts, facts["now"])}
        if a.raw and "error" not in facts["chain"]:
            out["position"] = guard.position(facts, a.raw)
        print(json.dumps(out, indent=1))
    elif a.cmd == "watch":
        portfolio = load(a.portfolio)
        while True:
            L = ledger.build()
            if a.snapshot:
                Path(a.snapshot).parent.mkdir(parents=True, exist_ok=True)
                Path(a.snapshot).write_text(json.dumps(L))
            alerts = agent.run_once(L, a.state, portfolio, a.out)
            print(f"{L['read_at']} block {L['block']}: {len(alerts)} alerts -> {a.out}/digest.md", flush=True)
            if a.once:
                break
            time.sleep(a.interval)
    elif a.cmd == "replay":
        L = load(a.ledger) or ledger.build()
        end = agent.rewind(L, a.end) if a.end else L
        out = Path(a.out)
        state = out / "state.json"
        if state.exists():
            state.unlink()
        (out / "alerts.jsonl").unlink(missing_ok=True)
        agent.run_once(agent.rewind(L, a.start), state, load(a.portfolio), out)
        alerts = agent.run_once(end, state, load(a.portfolio), out)
        print((out / "digest.md").read_text())
        print(f"{len(alerts)} alerts between {a.start} and {end['read_at']}", file=sys.stderr)
    elif a.cmd == "mcp":
        from . import mcp
        mcp.serve()


if __name__ == "__main__":
    main()
