"""Resolve a Coinbase corporate-action UUID to the corresponding public Base receipts."""
import json
import re
from datetime import datetime, timezone
from decimal import Decimal
from urllib.error import HTTPError
from urllib.request import Request, urlopen

API = "https://api.coinbase.com/v1/tokenized-stocks/corporate-actions/"
RPC = "https://mainnet.base.org"
UUID = re.compile(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}")
HASH = re.compile(r"0x[0-9a-f]{64}")
ADDRESS = re.compile(r"0x[0-9a-fA-F]{40}")
START = "0xccebf8218a62875909564adef86a6f4df81503cb617221e793357d62f8e813f7"
END = "0x96d64dafe2c790596430196b982ad1da3221cb3b0f4e6e2df77f2e4f71a90037"
LEGACY = "0x4dbe4840d7465bd162f67814cea0b519567a2e0e578bcde61e7f4ced361e5a3d"
UPDATE = "0x2205df4534432b2f60654a3fdb48737ffdaf3e9edb1a498bd985bc026b15b055"
CANCEL = "0x883856335ba5f60c18b9817c4505d3c7d3f6223dcf39516b30c508c46a5e1cad"
ANNOUNCED = "CORPORATE_ACTION_STATUS_ANNOUNCED"
APPLIED = "CORPORATE_ACTION_STATUS_APPLIED"
SYMBOL = "0x95d89b41"


class Issue(Exception):
    def __init__(self, state, detail):
        super().__init__(detail)
        self.state = state


def require(ok, reason):
    if not ok:
        raise Issue("unverified", reason)


def action_id(text):
    value = text.strip().removeprefix(API).lower()
    if not UUID.fullmatch(value):
        raise Issue("invalid", "Enter a corporate-action UUID or its official Coinbase URL.")
    return value


def seconds(text):
    stamp = datetime.fromisoformat(text.replace("Z", "+00:00"))
    require(stamp.tzinfo is not None, "Source timestamp has no time zone.")
    return int(stamp.timestamp())


def request(url, payload=None):
    data = json.dumps(payload).encode() if payload else None
    req = Request(url, data, {"Content-Type": "application/json", "User-Agent": "Base-Action-Reader/2.1"})
    try:
        with urlopen(req, timeout=7) as response:
            return json.load(response, parse_float=str)
    except HTTPError as e:
        if e.code == 404 and url.startswith(API):
            raise Issue("notfound", "Coinbase has no published record for this ID.") from e
        raise Issue("unavailable", f"Public source returned HTTP {e.code}.") from e
    except (OSError, ValueError) as e:
        raise Issue("unavailable", "The public source did not return readable data.") from e


def rpc(method, *params):
    result = request(RPC, {"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
    if not isinstance(result, dict) or result.get("result") is None:
        raise Issue("unavailable", f"Base RPC could not return {method}.")
    return result["result"]


def header(number):
    block = rpc("eth_getBlockByNumber", number, False)
    return {key: block[key] for key in ("hash", "number", "timestamp", "parentHash")}


def strings(data, count):
    """Decode the non-indexed ABI string fields of Announcement / EndAnnouncement."""
    raw = bytes.fromhex(data.removeprefix("0x"))
    require(len(raw) >= 32*count, "Incomplete announcement log.")
    values = []
    for i in range(count):
        pos = int.from_bytes(raw[i*32:i*32+32], "big")
        require(pos >= 32*count and pos % 32 == 0 and pos+32 <= len(raw), "Invalid ABI offset.")
        size = int.from_bytes(raw[pos:pos+32], "big")
        require(pos+32+size <= len(raw), "Truncated announcement field.")
        values.append(raw[pos+32:pos+32+size].decode("utf-8"))
    return values


def words(data, count):
    raw = bytes.fromhex(data.removeprefix("0x"))
    require(len(raw) == 32*count, "Invalid multiplier log size.")
    return [int.from_bytes(raw[i:i+32], "big") for i in range(0,len(raw),32)]


def verify_receipt(action, row, proof):
    tx = row["tx_hash"]
    receipt, block = proof["receipt"], proof["block"]
    t, n = int(block["timestamp"],16), int(block["number"],16)
    require(receipt["transactionHash"] == tx and receipt["status"] == "0x1"
            and receipt["blockNumber"] == block["number"] and receipt["blockHash"] == block["hash"]
            and n == int(row["block_number"]) and t == seconds(row["block_time"]),
            "Receipt, canonical block and Coinbase row disagree.")
    logs = sorted((log for log in receipt["logs"] if not log.get("removed")
                   and log["address"].lower() == action["contract_address"].lower()),
                  key=lambda log: int(log["logIndex"],16))
    require(all(log["transactionHash"] == tx and log["blockHash"] == block["hash"]
                and log["blockNumber"] == block["number"] for log in logs),
            "Token logs do not belong to the confirmed receipt and block.")
    matches = [i for i,log in enumerate(logs) if log["topics"][0] == START
               and strings(log["data"],3) == [row["announcement_id"],row["description"],API+action["id"]]]
    if len(matches)>1:
        raise Issue("ambiguous","Multiple onchain notices match the same issuer row.")
    require(matches,"No matching announcement ID, description and URI in this receipt.")
    scoped = []
    for log in logs[matches[0]+1:]:
        topic = log["topics"][0]
        if topic == START:
            raise Issue("ambiguous","Overlapping notice boundaries prevent a unique event match.")
        if topic == END:
            require(strings(log["data"],1) == [row["announcement_id"]], "EndAnnouncement has a different ID.")
            break
        if topic in (LEGACY, UPDATE, CANCEL):
            scoped.append((topic, log["data"]))
    else:
        raise Issue("unverified", "Announcement is missing its matching end marker.")
    event = {"tx":tx, "block":n, "time":t, "notice":row["announcement_id"],
             "token":logs[matches[0]]["address"].lower()}
    return event, scoped


def change(event, scoped):
    legacy = [words(data,1)[0] for kind,data in scoped if kind == LEGACY]
    modern = [words(data,3) for kind,data in scoped if kind == UPDATE]
    if any(kind == CANCEL for kind,_ in scoped) or len(legacy)>1 or len(modern)>1:
        raise Issue("ambiguous", "Cancelled or multiple multiplier logs require manual reconciliation.")
    if modern:
        old, new, effective = modern[0]
        if legacy and (legacy[0]!=new or effective!=event["time"]):
            raise Issue("ambiguous", "Legacy and ERC-8056 events describe different changes.")
        require(effective>=event["time"], "Effective time predates the recorded change.")
        return {"old":old, "new":new, "effective":effective}
    if legacy:
        return {"old":None, "new":legacy[0], "effective":event["time"]}
    return None


def archive_boundary(token, event, update):
    """Read historic state immediately before and after a scheduled activation."""
    effective = update["effective"]
    high_header = header("latest")
    require(int(high_header["timestamp"],16) >= effective, "Effective time has not been reached.")
    lo, hi = event["block"], int(high_header["number"],16)
    while hi-lo > 1:
        mid = (lo+hi)//2
        if int(header(hex(mid))["timestamp"],16) < effective:
            lo = mid
        else:
            hi = mid
    before, after = header(hex(lo)), header(hex(hi))
    require(after["parentHash"] == before["hash"], "Activation boundary was reorganized.")
    def read(selector, block):
        return int(rpc("eth_call", {"to":token,"data":selector}, {"blockHash":block["hash"],"requireCanonical":True}),16)
    return {"before":before,"after":after,"old":read("0xa60bf13d",before),
            "scheduled":read("0xdc767007",before),"effective":read("0x97a4064f",before),
            "active":read("0xa60bf13d",after)}


def collect(key):
    action = request(API+key)
    require(action.get("id") == key and action.get("uri") == API+key and
            ADDRESS.fullmatch(action.get("contract_address","")), "Unrecognized Coinbase action identity.")
    evidence = {"action":action, "read_at":datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "chain":rpc("eth_chainId"),"proofs":{}}
    require(int(evidence["chain"],16)==8453,"Unexpected chain ID.")
    for row in action.get("announcements") or []:
        tx = row.get("tx_hash","")
        if not HASH.fullmatch(tx) or tx in evidence["proofs"]:
            continue
        try:
            receipt = rpc("eth_getTransactionReceipt",tx)
            evidence["proofs"][tx] = {"receipt":receipt,"block":header(receipt["blockNumber"])}
        except (Issue,ValueError,KeyError,TypeError) as e:
            evidence["proofs"][tx] = {"error":str(e)}
    if action.get("status")==APPLIED:
        for row in action.get("announcements") or []:
            try:
                proof = evidence["proofs"][row["tx_hash"]]
                event, scoped = verify_receipt(action,row,proof)
                update = change(event,scoped)
                if update and update["effective"] > event["time"] and "boundary" not in proof:
                    proof["boundary"] = archive_boundary(action["contract_address"],event,update)
            except (Issue, ValueError, TypeError, KeyError, IndexError):
                continue  # inspect() reports the missing proof while retaining verified notices.
    target = symbol_target(_inspect_events(key, evidence), evidence)
    if target:
        proof = dict(target)
        try:
            proof["result"] = rpc(target["method"], *target["params"])
        except Issue as e:
            proof["error"] = str(e)
        evidence["symbol_call"] = proof
    return evidence


def agrees(raw, chain):
    # API fields are JSON doubles. Monetary arithmetic uses the exact 18-decimal chain integer.
    number = Decimal(str(raw))
    return number.is_finite() and number>0 and number == Decimal(str(float(chain)))


def _inspect_events(key, evidence):
    action = evidence["action"]
    require(action["id"]==key and action["uri"]==API+key and int(evidence["chain"],16)==8453
            and ADDRESS.fullmatch(action["contract_address"]), "Source identity cannot be verified.")
    out = {"id":key,"description":action.get("description"),
           "token":action["contract_address"],"source":API+key,"read_at":evidence["read_at"],"events":[],
           "first":None,"second":None,"reported":{k:action.get(k) for k in ("status","announced_at","applied_at")}}
    changes, issues, seen = [], [], set()
    ambiguous = False
    for row in action.get("announcements") or []:
        try:
            identity = (row["tx_hash"],row["announcement_id"],row["block_number"],row["block_time"],row["description"])
            if identity in seen:
                continue
            seen.add(identity)
            proof = evidence["proofs"].get(row["tx_hash"],{})
            require("receipt" in proof,proof.get("error","Missing transaction receipt."))
            event, scoped = verify_receipt(action,row,proof)
            out["events"].append(event)
            update = change(event,scoped)
            if update:
                changes.append((event,update,proof))
        except (Issue,KeyError,ValueError,TypeError,IndexError) as e:
            issues.append(str(e))
            ambiguous |= isinstance(e,Issue) and e.state=="ambiguous"
    out["events"].sort(key=lambda e:(e["time"],e["tx"],e["notice"]))
    def finish(state, message):
        return dict(out,state=state,message=message,issues=issues)
    try:
        announced = seconds(action["announced_at"])
        earliest = [e for e in out["events"] if e["time"]==announced]
        if len(earliest)==1:
            out["first"] = earliest[0]
        elif len(earliest)>1:
            ambiguous = True
    except (KeyError, ValueError, AttributeError, TypeError):
        pass
    if ambiguous or len(changes)>1:
        return finish("ambiguous","Multiple or conflicting matches. Individual verified receipts are listed below.")
    if issues or not out["first"]:
        return finish("partial","Some evidence is missing or inconsistent. Only verified notices are shown.")
    if action.get("status")==ANNOUNCED:
        return finish("pending","Coinbase reports an announcement. Application has not been confirmed.")
    if action.get("status")!=APPLIED or any(action.get(k) in (None,"") for k in ("applied_at","multiplier_before","multiplier_after")):
        return finish("missing","Application time, status or a conversion ratio is missing.")
    if len(changes)!=1:
        return finish("partial","Coinbase reports application, but a matching multiplier event has not been verified.")
    event, update, proof = changes[0]
    try:
        effective = update["effective"]
        require(effective==seconds(action["applied_at"]) and effective>=out["first"]["time"],
                "Issuer and onchain effective times disagree.")
        scheduled = effective>event["time"]
        if scheduled:
            b = proof.get("boundary",{})
            require(b and b["old"]==update["old"] and b["scheduled"]==update["new"]
                    and b["effective"]==effective and b["active"]==update["new"]
                    and int(b["before"]["timestamp"],16)<effective<=int(b["after"]["timestamp"],16)
                    and b["after"]["parentHash"]==b["before"]["hash"]
                    and int(b["before"]["number"],16)>=event["block"]
                    and int(b["after"]["number"],16)==1+int(b["before"]["number"],16),
                    "Scheduled update found; historical activation is not independently confirmed.")
        after = Decimal(update["new"]).scaleb(-18)
        before = Decimal(str(action["multiplier_before"])) if update["old"] is None else Decimal(update["old"]).scaleb(-18)
        require(before.is_finite() and before>0 and agrees(action["multiplier_after"],after)
                and (update["old"] is None or agrees(action["multiplier_before"],before)),
                "Issuer ratios and onchain evidence disagree.")
        out.update(second=dict(event,effective=effective,scheduled=scheduled),
                   before=format(before,"f"),after=format(after,"f"),
                   before_origin="issuer" if update["old"] is None else "onchain",
                   active_block=int(proof["boundary"]["after"]["number"],16) if scheduled else event["block"])
        return finish("applied","Issuer status, onchain notice and multiplier change verified.")
    except (Issue,ValueError,TypeError,KeyError,ArithmeticError,AttributeError) as e:
        issues.append(str(e))
        return finish("partial","The observed change cannot yet be confirmed as the effective ratio.")


def symbol_target(events, evidence):
    """Derive the call exclusively from verified receipt evidence, including scheduled activation."""
    if events["state"] == "applied":
        event = events["second"]
        proof = evidence["proofs"][event["tx"]]
        block = proof["boundary"]["after"] if event["scheduled"] else proof["block"]
    elif events["state"] == "pending":
        event = events["first"]
        block = evidence["proofs"][event["tx"]]["block"]
    else:
        return None
    if not HASH.fullmatch(block.get("hash") or ""):
        return None
    return {"method":"eth_call", "block_number":int(block["number"], 16),
            "params":[{"to":event["token"], "data":SYMBOL},
                      {"blockHash":block["hash"], "requireCanonical":True}]}


def decode_symbol(data):
    """Read one canonical ABI string from the raw symbol() return bytes."""
    if not isinstance(data, str) or not data.startswith("0x"):
        raise ValueError("Missing ABI data")
    raw = bytes.fromhex(data[2:])
    if len(raw) < 64 or int.from_bytes(raw[:32], "big") != 32:
        raise ValueError("Invalid string offset")
    size = int.from_bytes(raw[32:64], "big")
    if not size or len(raw) != 64 + ((size+31)//32)*32 or any(raw[64+size:]):
        raise ValueError("Invalid string length or padding")
    value = raw[64:64+size].decode("utf-8")
    if not value.isprintable() or value.strip() != value:
        raise ValueError("Invalid symbol")
    return value


def match_symbol(issuer, target, proof):
    present = isinstance(issuer, str) and bool(issuer.strip())
    result = {"issuer_symbol":issuer if present else None, "contract_symbol":None,
              "block_number":None, "block_hash":None, "address":None}
    if target:
        result.update(block_number=target["block_number"], block_hash=target["params"][1]["blockHash"],
                      address=target["params"][0]["to"])
    if not target:
        code, reason = "no_block", "No verified application or pending notice block is available for symbol()."
    elif not isinstance(proof, dict):
        code, reason = "missing_proof", "No historical symbol() response is saved. Choose Live lookup to collect it."
    elif any(proof.get(k) != v for k,v in target.items()):
        code, reason = "wrong_call", "The saved symbol() request does not match the verified contract and block."
    elif "error" in proof:
        code, reason = "call_failed", "Base RPC could not read symbol() at the verified block."
    else:
        try:
            result["contract_symbol"] = decode_symbol(proof.get("result"))
        except ValueError:
            code, reason = "invalid_return", "The contract returned an empty or invalid ABI symbol()."
        else:
            if result["contract_symbol"] == issuer:
                code, reason = "verified", "Coinbase and the receipt contract symbols match."
            else:
                code, reason = "mismatch", "The Coinbase symbol differs from the receipt contract symbol."
    if not present:
        missing = "The Coinbase record has no symbol."
        reason = missing if result["contract_symbol"] else missing + " " + reason
        code = "issuer_missing"
    return dict(result, status=code, reason=reason)


def inspect(key, evidence):
    result = _inspect_events(key, evidence)
    identity = match_symbol(evidence["action"].get("symbol"), symbol_target(result, evidence),
                            evidence.get("symbol_call"))
    result["identity"] = identity
    result["symbol"] = None
    if identity["status"] == "verified":
        result["symbol"] = identity["contract_symbol"]
    elif result["state"] in ("applied","pending"):
        result.update(state="identity_unverified", message=identity["reason"], second=None)
        for field in ("before", "after", "before_origin", "active_block"):
            result.pop(field, None)
    return result
