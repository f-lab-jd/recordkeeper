"""Minimal MCP server (stdio, JSON-RPC 2.0, newline-delimited) exposing Recordkeeper to any agent.

Tools are read-only. Add to an MCP client config as:
  {"command": "python3", "args": ["-m", "recordkeeper", "mcp"], "cwd": "<repo>/app"}
"""
import json
import sys

from . import guard, ledger

PROTOCOL = "2025-06-18"
TOOLS = [
    {"name": "check_intent",
     "description": "Before acting on a Coinbase tokenized stock on Base, ask whether it is safe now. "
                    "Returns ALLOW, HOLD or BLOCK with reasons (corporate-action windows, frozen NAV feed, "
                    "paused transfers) and evidence links.",
     "inputSchema": {"type": "object", "required": ["token", "intent"], "properties": {
         "token": {"type": "string", "description": "Symbol such as AAPLc, or the token contract address"},
         "intent": {"type": "string", "enum": sorted(guard.INTENTS)},
         "raw_amount": {"type": "string", "description": "Optional raw token amount to convert to share equivalents"}}}},
    {"name": "corporate_action_ledger",
     "description": "All Coinbase tokenized-stock corporate actions with their Base state "
                    "(applied / scheduled / matured_unconfirmed / announced), ratio checks and lag statistics.",
     "inputSchema": {"type": "object", "properties": {
         "symbol": {"type": "string", "description": "Optional filter, e.g. METAc"},
         "only_open": {"type": "boolean"}}}},
]


def call(name, args):
    if name == "check_intent":
        facts = guard.gather(args["token"])
        out = {"token": facts["token"], "block": facts["block"], "decision": guard.decide(args["intent"], facts, facts["now"])}
        if args.get("raw_amount") not in (None, "") and "error" not in facts["chain"]:
            out["position"] = guard.position(facts, args["raw_amount"])
        return out
    if name == "corporate_action_ledger":
        L = ledger.build()
        rows = L["rows"]
        if args.get("symbol"):
            rows = [r for r in rows if (r["symbol"] or "").lower() == args["symbol"].lower()]
        if args.get("only_open"):
            rows = [r for r in rows if r["state"] != "applied"]
        return {"read_at": L["read_at"], "block": L["block"], "summary": L["summary"], "rows": rows}
    raise ValueError(f"unknown tool {name}")


def handle(msg):
    method, mid = msg.get("method"), msg.get("id")
    if method == "initialize":
        result = {"protocolVersion": PROTOCOL, "capabilities": {"tools": {}},
                  "serverInfo": {"name": "recordkeeper", "version": "1.0.0"}}
    elif method == "tools/list":
        result = {"tools": TOOLS}
    elif method == "tools/call":
        p = msg.get("params") or {}
        try:
            data = call(p.get("name"), p.get("arguments") or {})
            result = {"content": [{"type": "text", "text": json.dumps(data)}], "isError": False}
        except Exception as e:  # report tool failures to the calling agent instead of crashing
            result = {"content": [{"type": "text", "text": f"{type(e).__name__}: {e}"}], "isError": True}
    elif method == "ping":
        result = {}
    elif mid is None:
        return None  # notification (e.g. notifications/initialized)
    else:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"Method not found: {method}"}}
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def serve(stdin=sys.stdin, stdout=sys.stdout):
    for line in stdin:
        if not line.strip():
            continue
        try:
            reply = handle(json.loads(line))
        except json.JSONDecodeError:
            reply = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        if reply is not None:
            stdout.write(json.dumps(reply) + "\n")
            stdout.flush()
