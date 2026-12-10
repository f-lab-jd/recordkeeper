"""Read-only access to the public Coinbase Tokenized Stocks API and a Base JSON-RPC endpoint.

Nothing here signs, sends or stores a transaction. No API key is required.
"""
import json
import os
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

API = "https://api.coinbase.com/v1/tokenized-stocks"
RPC = os.environ.get("RECORDKEEPER_RPC", "https://mainnet.base.org")
UA = {"Content-Type": "application/json", "User-Agent": "Recordkeeper/1.0 (read-only)"}

# Function selectors (keccak-256 of the signature, first 4 bytes).
UI_MULTIPLIER = "0xa60bf13d"      # uiMultiplier()
NEW_UI_MULTIPLIER = "0xdc767007"  # newUIMultiplier()
EFFECTIVE_AT = "0x97a4064f"       # effectiveAt()
BALANCE_OF = "0x70a08231"         # balanceOf(address)
BALANCE_OF_UI = "0x437a9958"      # balanceOfUI(address)
LATEST_ROUND = "0xfeaf968c"       # latestRoundData()
DECIMALS = "0x313ce567"           # decimals()


class SourceError(Exception):
    pass


def _get(url, payload=None, timeout=15, tries=5):
    data = json.dumps(payload).encode() if payload is not None else None
    for attempt in range(tries):
        try:
            return _once(url, data, timeout)
        except SourceError as e:
            if "HTTP 429" not in str(e) or attempt == tries - 1:
                raise
            time.sleep(2 ** attempt)


def _once(url, data, timeout):
    try:
        with urlopen(Request(url, data, UA), timeout=timeout) as r:
            return json.load(r)
    except HTTPError as e:
        raise SourceError(f"{url.split('?')[0]} returned HTTP {e.code}") from e
    except (OSError, ValueError) as e:
        raise SourceError(f"{url.split('?')[0]} did not return readable JSON") from e


def paged(path, key, page_size=200):
    """Follow next_page_token until the API stops returning one."""
    out, token = [], None
    for _ in range(50):
        q = f"?page_size={page_size}" + (f"&page_token={token}" if token else "")
        page = _get(API + path + q)
        out.extend(page.get(key) or [])
        token = page.get("next_page_token")
        if not token:
            return out
    raise SourceError("pagination did not terminate")


def corporate_actions():
    return paged("/corporate-actions", "corporate_actions")


def corporate_action(action_id):
    return _get(f"{API}/corporate-actions/{action_id}")


def tokens():
    return paged("", "tokens", 500)


def nav_feeds():
    return {f["contract_address"].lower(): f["nav_feed_address"]
            for f in _get(API + "/nav-feeds").get("nav_feeds") or []}


BATCH = 9


def _rpc_post(body):
    """Public endpoints throttle bursts; retry 429s with exponential backoff."""
    delay = 1.0
    for attempt in range(6):
        try:
            return _get(RPC, body, timeout=30, tries=1)
        except SourceError as e:
            if "HTTP 429" not in str(e) or attempt == 5:
                raise
            time.sleep(delay)
            delay *= 2


def rpc_batch(calls, retry=True):
    """calls: list of (method, params). Returns results in order; failed items become SourceError.
    Items that fail are retried once (public endpoints occasionally drop single calls)."""
    results = _rpc_batch(calls)
    failed = [i for i, r in enumerate(results) if isinstance(r, Exception)]
    if retry and failed:
        time.sleep(1)
        for i, r in zip(failed, _rpc_batch([calls[i] for i in failed])):
            results[i] = r
    return results


def _rpc_batch(calls):
    results = []
    for start in range(0, len(calls), BATCH):
        chunk = calls[start:start + BATCH]
        body = [{"jsonrpc": "2.0", "id": i, "method": m, "params": p} for i, (m, p) in enumerate(chunk)]
        reply = _rpc_post(body)
        if isinstance(reply, dict):  # some endpoints answer a batch with a single error object
            raise SourceError(f"Base RPC rejected batch: {reply.get('error')}")
        by_id = {r.get("id"): r for r in reply}
        for i in range(len(chunk)):
            r = by_id.get(i, {})
            results.append(r["result"] if "result" in r else SourceError(str(r.get("error", "missing result"))))
    return results


def eth_call(to, data, block="latest"):
    return ("eth_call", [{"to": to, "data": data}, block])


def latest_block(lag=3):
    """A block a few behind the head, so every load-balanced RPC node can serve calls pinned to it."""
    (n,) = rpc_batch([("eth_blockNumber", [])])
    if isinstance(n, Exception):
        raise n
    (b,) = rpc_batch([("eth_getBlockByNumber", [hex(int(n, 16) - lag), False])])
    if isinstance(b, Exception):
        raise b
    return {"number": int(b["number"], 16), "timestamp": int(b["timestamp"], 16), "hash": b["hash"]}


def word(hexdata, index=0):
    if not isinstance(hexdata, str):
        raise SourceError("missing ABI word")
    raw = hexdata[2:] if hexdata.startswith("0x") else hexdata
    chunk = raw[index * 64:(index + 1) * 64]
    if len(chunk) != 64:
        raise SourceError("short ABI word")
    return int(chunk, 16)


def signed_word(hexdata, index=0):
    val = word(hexdata, index)
    return val - (1 << 256) if val >= (1 << 255) else val


def address_arg(address):
    a = address.lower().removeprefix("0x")
    if len(a) != 40 or any(c not in "0123456789abcdef" for c in a):
        raise SourceError("invalid address")
    return a.rjust(64, "0")
