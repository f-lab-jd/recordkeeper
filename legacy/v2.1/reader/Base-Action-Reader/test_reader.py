import copy
import json
import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import evidence as ev

ROOT = Path(__file__).resolve().parent
EXAMPLES = json.loads((ROOT/"examples.json").read_text())


def saved(index):
    key = EXAMPLES[index]["id"]
    return key, json.loads((ROOT/"snapshots"/(key+".json")).read_text())


class ReaderTests(unittest.TestCase):
    def test_two_applied_and_real_pending(self):
        for i,symbol,count,after in ((0,"GOOGLc",2,"100.037712"),(1,"AAPLc",2,"100.050039"),(2,"NVDAc",1,None)):
            result = ev.inspect(*saved(i))
            self.assertEqual((result["symbol"],len(result["events"])),(symbol,count))
            if after:
                self.assertEqual(result["state"],"applied")
                self.assertEqual(f"{100*Decimal(result['after']):.6f}",after)
            else:
                self.assertEqual(result["state"],"pending")
                self.assertIsNone(result["second"])
                self.assertNotIn("after",result)

    def test_order_and_duplicate_rows_do_not_choose_roles(self):
        k,e = saved(1)
        expected=ev.inspect(k,e)
        rows=e["action"]["announcements"]
        rows.reverse()
        rows.append(copy.deepcopy(rows[0]))
        self.assertEqual(ev.inspect(k,e),expected)

    def test_missing_ratio_retains_receipts_and_notice(self):
        k,e=saved(1)
        del e["action"]["multiplier_after"]
        r=ev.inspect(k,e)
        self.assertEqual((r["state"],len(r["events"])),("missing",2))
        self.assertIsNotNone(r["first"])
        self.assertNotIn("after",r)

    def test_bad_block_or_unrelated_receipt_cannot_set_a_ratio(self):
        for issue in ("block","logs","scope"):
            k,e=saved(1)
            first,last=e["action"]["announcements"]
            p=e["proofs"][last["tx_hash"]]
            if issue=="block":
                p["block"]["timestamp"]="0x1"
            elif issue=="logs":
                p["receipt"]["logs"]=e["proofs"][first["tx_hash"]]["receipt"]["logs"]
            else:
                logs=p["receipt"]["logs"]
                logs.append(logs.pop(next(i for i,l in enumerate(logs) if l["topics"][0]==ev.END)))
                next(l for l in logs if l["topics"][0]==ev.END)["logIndex"]="0x0"
            r=ev.inspect(k,e)
            self.assertEqual(r["state"],"partial")
            self.assertEqual(r["first"]["tx"],first["tx_hash"])
            self.assertNotIn("after",r)

    def test_multiple_transactions_with_change_preserve_notice_only(self):
        k,e=saved(1)
        rows=e["action"]["announcements"]
        p1,p2=(e["proofs"][r["tx_hash"]]["receipt"] for r in rows)
        extra=copy.deepcopy(next(l for l in p2["logs"] if l["topics"][0]==ev.LEGACY))
        for name in ("transactionHash","blockHash","blockNumber"):
            extra[name]=p1[name]
        closing=next(l for l in p1["logs"] if l["topics"][0]==ev.END)
        extra["logIndex"]=closing["logIndex"]
        closing["logIndex"]=hex(int(closing["logIndex"],16)+1)
        p1["logs"].append(extra)
        r=ev.inspect(k,e)
        self.assertEqual(r["state"],"ambiguous")
        self.assertEqual(len(r["events"]),2)
        self.assertIsNotNone(r["first"])
        self.assertIsNone(r["second"])
        self.assertNotIn("after",r)

    def test_collect_uses_only_hashes_returned_by_issuer(self):
        k,e=saved(1)
        rows=e["action"]["announcements"]
        calls=[]
        def read_rpc(method,*args):
            if method=="eth_chainId":
                return e["chain"]
            if method=="eth_call":
                self.assertEqual(list(args),e["symbol_call"]["params"])
                return e["symbol_call"]["result"]
            calls.append(args[0])
            return e["proofs"][args[0]]["receipt"]
        by_number={p["block"]["number"]:p["block"] for p in e["proofs"].values()}
        with patch.object(ev,"request",return_value=e["action"]), patch.object(ev,"rpc",side_effect=read_rpc), patch.object(ev,"header",side_effect=by_number.__getitem__):
            result=ev.collect(k)
        self.assertEqual(calls,[row["tx_hash"] for row in rows])
        self.assertEqual(ev.inspect(k,result)["state"],"applied")

    def test_scheduled_update_requires_historical_activation(self):
        k,e=saved(1)
        last=e["action"]["announcements"][-1]
        proof=e["proofs"][last["tx_hash"]]
        logs=proof["receipt"]["logs"]
        logs[:]=[l for l in logs if l["topics"][0]!=ev.LEGACY]
        entry=next(l for l in logs if l["topics"][0]==ev.UPDATE)
        old,new,immediate=ev.words(entry["data"],3)
        effective=immediate+600
        entry["data"]="0x"+"".join(f"{v:064x}" for v in (old,new,effective))
        e["action"]["applied_at"]=ev.datetime.fromtimestamp(effective,ev.timezone.utc).isoformat()
        self.assertEqual(ev.inspect(k,e)["state"],"partial")
        number=int(last["block_number"])+299
        proof["boundary"]={"old":old,"scheduled":new,"effective":effective,"active":new,
                           "before":{"number":hex(number),"timestamp":hex(effective-1),"hash":"test-parent"},
                           "after":{"number":hex(number+1),"timestamp":hex(effective),"parentHash":"test-parent",
                                    "hash":"0x"+"1"*64}}
        # A read from the scheduling block does not identify the token at the activation block.
        self.assertEqual(ev.inspect(k,e)["identity"]["status"],"wrong_call")
        e["symbol_call"]["block_number"]=number+1
        e["symbol_call"]["params"][1]["blockHash"]=proof["boundary"]["after"]["hash"]
        r=ev.inspect(k,e)
        self.assertTrue(r["second"]["scheduled"])
        self.assertEqual(r["second"]["effective"],effective)
        proof["boundary"]["active"]=old
        self.assertEqual(ev.inspect(k,e)["state"],"partial")

    def test_symbol_match_at_specific_block_for_all_four(self):
        snapshots = sorted((ROOT/"snapshots").glob("*.json"))
        expected={"GOOGLc":("applied",51310619),"AAPLc":("applied",58271537),
                  "ORCLc":("applied",52991540),"NVDAc":("pending",59309136)}
        self.assertEqual(len(snapshots),len(expected))
        for path in snapshots:
            raw=json.loads(path.read_text())
            result=ev.inspect(path.stem,raw)
            ident=result["identity"]
            self.assertEqual((result["state"],ident["block_number"]),expected[result["symbol"]])
            self.assertEqual((ident["status"],ident["issuer_symbol"],ident["contract_symbol"]),
                             ("verified",result["symbol"],result["symbol"]))
            event=result["second"] or result["first"]
            receipt=raw["proofs"][event["tx"]]["receipt"]
            self.assertEqual(ident["block_hash"],receipt["blockHash"])
            self.assertIn(ident["address"],[log["address"].lower() for log in receipt["logs"]])
            if result["symbol"]=="AAPLc":
                self.assertEqual(f"{Decimal('12.5')*Decimal(result['after']):.6f}","12.506255")

    def assert_symbol_held(self,k,e,status):
        r=ev.inspect(k,e)
        self.assertEqual((r["state"],r["identity"]["status"]),("identity_unverified",status))
        self.assertTrue(r["message"])
        self.assertIsNone(r["symbol"])
        self.assertIsNone(r["second"])
        self.assertFalse({"before","after","before_origin","active_block"} & r.keys())
        self.assertIsNotNone(r["first"])
        expected={row["tx_hash"] for row in e["action"]["announcements"]}
        self.assertEqual({event["tx"] for event in r["events"]},expected)
        return r["identity"]

    def test_changed_or_missing_coinbase_symbol_with_receipts(self):
        for value,status in [("NVDAc","mismatch"),("aaplc","mismatch"),(None,"issuer_missing"),(" ","issuer_missing")]:
            with self.subTest(value=value):
                k,e=saved(1)
                if value is None:
                    del e["action"]["symbol"]
                else:
                    e["action"]["symbol"]=value
                self.assertEqual(self.assert_symbol_held(k,e,status)["contract_symbol"],"AAPLc")

    def test_unavailable_legacy_or_unrelated_symbol_proof(self):
        k,e=saved(1)
        for case,status in [("absent","missing_proof"),("failed","call_failed"),("wrong_address","wrong_call"),
                            ("wrong_block","wrong_call"),("latest","wrong_call"),("malformed","invalid_return"),
                            ("wrong_selector","wrong_call"),("invalid_utf8","invalid_return")]:
            with self.subTest(case=case):
                raw=copy.deepcopy(e)
                call=raw["symbol_call"]
                if case=="absent": del raw["symbol_call"]
                elif case=="failed": call.update(error="archive unavailable")
                elif case=="wrong_address": call["params"][0]["to"]="0x"+"0"*40
                elif case=="wrong_block": call["params"][1]["blockHash"]=raw["proofs"][raw["action"]["announcements"][0]["tx_hash"]]["block"]["hash"]
                elif case=="wrong_selector": call["params"][0]["data"]="0x00000000"
                elif case=="latest": call["params"][1]="latest"
                elif case=="malformed": call["result"]="0x"
                elif case=="invalid_utf8": call["result"]=call["result"][:130]+"ff"+call["result"][132:]
                self.assert_symbol_held(k,raw,status)
        k,p=saved(2)
        del p["symbol_call"]
        self.assert_symbol_held(k,p,"missing_proof")

    def test_rpc_failure_during_collection_preserves_evidence(self):
        k,e=saved(1)
        by_number={p["block"]["number"]:p["block"] for p in e["proofs"].values()}
        def read_rpc(method,*args):
            if method=="eth_chainId": return e["chain"]
            if method=="eth_getTransactionReceipt": return e["proofs"][args[0]]["receipt"]
            self.assertEqual((method,list(args)),("eth_call",e["symbol_call"]["params"]))
            raise ev.Issue("unavailable","archive read failed")
        with patch.object(ev,"request",return_value=e["action"]),patch.object(ev,"rpc",side_effect=read_rpc),patch.object(ev,"header",side_effect=by_number.__getitem__):
            result=ev.collect(k)
        self.assert_symbol_held(k,result,"call_failed")


if __name__=="__main__":
    unittest.main()
