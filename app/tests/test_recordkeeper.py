"""Offline tests: no network. Run from app/:  python3 -m unittest -v"""
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from recordkeeper import agent, guard, ledger, mcp, sources

WAD = 10 ** 18
# Tue 2026-12-08 15:00 UTC = 10:00 New York (market open); Sat 2026-12-05 15:00 UTC (closed)
OPEN = 1796742000
CLOSED = 1796482800


def action(status="CORPORATE_ACTION_STATUS_ANNOUNCED", **kw):
    a = {"id": kw.pop("id", "00000000-0000-0000-0000-000000000001"), "symbol": "TSTc",
         "contract_address": "0xB200000000000000000000000000000000000001", "description": "Cash Dividend",
         "status": status, "announced_at": "2026-12-01T00:00:00Z",
         "announcements": [{"tx_hash": "0x" + "ab" * 32}]}
    a.update(kw)
    return a


def chain(cur=1.0, new=None, eff=0):
    return {"multiplier_wad": str(int(cur * WAD)), "scheduled_wad": str(int((new or cur) * WAD)), "effective_at": eff}


class Classify(unittest.TestCase):
    def test_applied_has_lag_and_ratio(self):
        r = ledger.classify(action("CORPORATE_ACTION_STATUS_APPLIED", applied_at="2026-12-02T12:00:00Z",
                                   multiplier_before=1, multiplier_after=1.0005), None, OPEN)
        self.assertEqual(r["state"], "applied")
        self.assertEqual(r["lag_hours"], 36.0)
        self.assertEqual(r["check"]["status"], "consistent")

    def test_scheduled_requires_effective_after_now(self):
        r = ledger.classify(action(), chain(1.0, 1.02, OPEN + 3600), OPEN)
        self.assertEqual(r["state"], "scheduled")
        self.assertEqual(r["seconds_to_effect"], 3600)

    def test_past_effective_at_is_not_pending(self):
        # Base docs: effectiveAt() keeps its old timestamp after maturation; never treat it as pending.
        r = ledger.classify(action(announced_at="2026-11-01T00:00:00Z"), chain(1.02, 1.02, OPEN - 10), OPEN)
        self.assertEqual(r["state"], "matured_unconfirmed")

    def test_schedule_older_than_notice_is_plain_announced(self):
        r = ledger.classify(action(), chain(1.02, 1.02, 1700000000), OPEN)
        self.assertEqual(r["state"], "announced")

    def test_unreadable_chain(self):
        self.assertEqual(ledger.classify(action(), {"error": "x"}, OPEN)["state"], "announced")


class OnchainMatch(unittest.TestCase):
    def test_latest_applied_compared_older_superseded(self):
        old = ledger.classify(action("CORPORATE_ACTION_STATUS_APPLIED", id="o", applied_at="2026-10-01T00:00:00Z",
                                     multiplier_before=1, multiplier_after=1.01), None, OPEN)
        new = ledger.classify(action("CORPORATE_ACTION_STATUS_APPLIED", id="n", applied_at="2026-11-01T00:00:00Z",
                                     multiplier_before=1.01, multiplier_after=1.0201), None, OPEN)
        tok = old["token"]
        ledger.match_onchain([old, new], {tok: {"multiplier_wad": str(1020100000000000000)}})
        self.assertEqual(old["onchain"]["status"], "superseded")
        self.assertEqual(new["onchain"]["status"], "match")
        ledger.match_onchain([new], {tok: {"multiplier_wad": str(10 ** 18)}})
        self.assertEqual(new["onchain"]["status"], "mismatch")


class RatioCheck(unittest.TestCase):
    def test_split(self):
        self.assertEqual(ledger.ratio_check("8-for-1 Stock Split", 1, 8)["status"], "consistent")
        self.assertEqual(ledger.ratio_check("8-for-1 Stock Split", 1, 4)["status"], "unusual")

    def test_dividend_outlier_flagged(self):
        self.assertEqual(ledger.ratio_check("Cash Dividend", 1, 1.5588)["status"], "unusual")
        self.assertEqual(ledger.ratio_check("Cash Dividend", 1, 0.99)["status"], "unusual")

    def test_reverse_split(self):
        self.assertEqual(ledger.ratio_check("Reverse Stock Split", 1, 0.1)["status"], "consistent")
        self.assertEqual(ledger.ratio_check("Reverse Stock Split", 1, 2)["status"], "unusual")


def facts(**kw):
    f = {"chain": chain(), "feed": {"answer": 100.0, "updated_at": OPEN - 600}, "open_actions": [],
         "paused_features": [], "applied_lag_median_h": 349.0}
    f.update(kw)
    return f


class Guard(unittest.TestCase):
    def test_clean_market_hours_allows(self):
        self.assertEqual(guard.decide("liquidate", facts(), OPEN)["verdict"], "ALLOW")

    def test_offhours_blocks_liquidation_but_allows_labelled_value(self):
        f = facts(feed={"answer": 100.0, "updated_at": CLOSED - 3600})
        self.assertEqual(guard.decide("liquidate", f, CLOSED)["verdict"], "BLOCK")
        self.assertEqual(guard.decide("value", f, CLOSED)["verdict"], "ALLOW")

    def test_stale_feed_in_market_hours(self):
        f = facts(feed={"answer": 100.0, "updated_at": OPEN - 30 * 3600})
        d = guard.decide("settle", f, OPEN)
        self.assertEqual(d["verdict"], "BLOCK")
        self.assertIn("feed_stale", [r["code"] for r in d["reasons"]])

    def test_scheduled_update_holds_rebalance(self):
        f = facts(chain=chain(1.0, 0.1, OPEN + 7200))
        self.assertEqual(guard.decide("rebalance", f, OPEN)["verdict"], "HOLD")
        self.assertEqual(guard.decide("display", f, OPEN)["verdict"], "ALLOW")

    def test_no_feed_blocks_settlement(self):
        self.assertEqual(guard.decide("settle", facts(feed=None), OPEN)["verdict"], "BLOCK")

    def test_transfer_pause(self):
        self.assertEqual(guard.decide("rebalance", facts(paused_features=[0]), OPEN)["verdict"], "BLOCK")

    def test_open_notice_is_informational(self):
        f = facts(open_actions=[{"id": "x", "state": "announced", "announced_at": "2026-12-01T00:00:00Z"}])
        d = guard.decide("rebalance", f, OPEN)
        self.assertEqual(d["verdict"], "ALLOW")
        self.assertIn("14.5 days", d["reasons"][0]["reason"])

    def test_open_split_holds_share_rebalance_only(self):
        f = facts(open_actions=[{"id": "s", "state": "announced", "announced_at": "t",
                                 "description": "Reverse Stock Split"}])
        self.assertEqual(guard.decide("rebalance", f, OPEN)["verdict"], "HOLD")
        self.assertEqual(guard.decide("liquidate", f, OPEN)["verdict"], "ALLOW")

    def test_quiet_feed_since_open_holds_settlement(self):
        # Tue 10:00 ET, feed last published Mon 15:00 ET (< 25h ago but before today's open)
        f = facts(feed={"answer": 1.0, "updated_at": OPEN - 19 * 3600})
        d = guard.decide("liquidate", f, OPEN)
        self.assertEqual(d["verdict"], "HOLD")
        self.assertIn("feed_quiet_session", [r["code"] for r in d["reasons"]])

    def test_flagged_ratio_holds_value_but_not_display(self):
        last = {"id": "p", "description": "Cash Dividend", "applied_at": "t",
                "check": {"status": "unusual", "note": "+55.88%"}}
        self.assertEqual(guard.decide("value", facts(last_applied=last), OPEN)["verdict"], "HOLD")
        self.assertEqual(guard.decide("display", facts(last_applied=last), OPEN)["verdict"], "ALLOW")

    def test_matured_unconfirmed_holds(self):
        f = facts(open_actions=[{"id": "x", "state": "matured_unconfirmed", "effective_at": "2026-12-08T00:00:00Z"}])
        self.assertEqual(guard.decide("liquidate", f, OPEN)["verdict"], "HOLD")

    def test_unknown_intent(self):
        with self.assertRaises(ValueError):
            guard.decide("yolo", facts(), OPEN)

    def test_position_projection(self):
        f = facts(chain=chain(1.0, 8.0, OPEN + 60), now=OPEN)
        p = guard.position(f, "3")
        self.assertEqual(p["share_equivalents"], "3.000000")
        self.assertEqual(p["after_scheduled"], "24.000000")

    def test_position_rejects_negative_or_non_finite_raw(self):
        f = facts(chain=chain(), now=OPEN)
        for bad in ("-1", "-0", "NaN", "Infinity", "abc"):
            with self.subTest(raw=bad), self.assertRaises(ValueError):
                guard.position(f, bad)

    def test_invalid_feed_blocks_settlement_and_value(self):
        for bad in ({"answer": 0.0, "updated_at": OPEN - 60},
                    {"answer": -5.0, "updated_at": OPEN - 60},
                    {"answer": 100.0, "updated_at": 0},
                    {"answer": 100.0, "updated_at": OPEN - 60, "round_id": 0}):
            with self.subTest(feed=bad):
                d = guard.decide("liquidate", facts(feed=bad), OPEN)
                self.assertEqual(d["verdict"], "BLOCK")
                self.assertIn("feed_invalid", [r["code"] for r in d["reasons"]])
                self.assertEqual(guard.decide("value", facts(feed=bad), OPEN)["verdict"], "BLOCK")

    def test_onchain_mismatch_blocks_actions_and_holds_display(self):
        last = {"id": "m", "description": "Cash Dividend", "applied_at": "2026-12-08T00:00:00Z",
                "onchain": {"status": "mismatch", "ui_multiplier": "1.0"}}
        for intent in ("liquidate", "settle", "rebalance", "value"):
            d = guard.decide(intent, facts(last_applied=last), OPEN)
            self.assertEqual(d["verdict"], "BLOCK")
            self.assertIn("onchain_mismatch", [r["code"] for r in d["reasons"]])
        d_disp = guard.decide("display", facts(last_applied=last), OPEN)
        self.assertEqual(d_disp["verdict"], "HOLD")
        self.assertIn("onchain_mismatch", [r["code"] for r in d_disp["reasons"]])

    def test_short_abi_words_degrade_to_errors_not_crashes(self):
        neg_one = "0x" + ("0" * 64) + ("f" * 64) + ("0" * 64) + ("0" * 63 + "1") + ("0" * 64)
        dec8 = "0x" + ("0" * 63 + "8")
        with mock.patch.object(sources, "rpc_batch", return_value=["0x", dec8]):
            self.assertIn("error", guard.read_feed("0x" + "1" * 40, "0x1"))
        with mock.patch.object(sources, "rpc_batch", return_value=[neg_one, dec8]):
            rf = guard.read_feed("0x" + "1" * 40, "0x1")
            self.assertLess(rf["answer"], 0)
        with mock.patch.object(sources, "rpc_batch", return_value=["0x", "0x"]):
            wp = guard.wallet_positions("0x" + "a" * 40, ["0x" + "b" * 40])
            self.assertEqual(wp["held"], [])
            self.assertEqual(wp["unreadable"], ["0x" + "b" * 40])


def snapshot(rows, read_at="2026-12-09T00:00:00Z"):
    return {"read_at": read_at, "block": 1, "summary": ledger.summarize(rows), "rows": rows}


class Agent(unittest.TestCase):
    def setUp(self):
        self.applied = ledger.classify(action("CORPORATE_ACTION_STATUS_APPLIED", id="a",
                                              applied_at="2026-12-05T00:00:00Z", multiplier_before=1,
                                              multiplier_after=1.01), None, OPEN)
        self.notice = ledger.classify(action(id="n", symbol="NEWc", announced_at="2026-12-06T00:00:00Z"), chain(), OPEN)

    def test_rewind_then_diff_reports_application_and_new_notice(self):
        now = snapshot([self.applied, self.notice])
        past = agent.rewind(now, "2026-12-03T00:00:00Z")
        self.assertEqual([r["state"] for r in past["rows"]], ["announced"])
        kinds = sorted(a["kind"] for a in agent.diff(past, now))
        self.assertEqual(kinds, ["applied", "new_notice"])

    def test_action_items_convert_holdings(self):
        a = {"kind": "applied", "symbol": "TSTc", "row": self.applied}
        items = agent.action_items(a, {"TSTc": 10}, {"keeper": True})
        self.assertIn("10.000000 -> 10.100000", items[0])
        self.assertEqual(len(items), 2)

    def test_run_once_writes_digest_and_state(self):
        with tempfile.TemporaryDirectory() as d:
            past = agent.rewind(snapshot([self.applied, self.notice]), "2026-12-03T00:00:00Z")
            agent.run_once(past, Path(d) / "s.json", {"holdings": {"TSTc": 10}}, d)
            alerts = agent.run_once(snapshot([self.applied, self.notice]), Path(d) / "s.json",
                                    {"holdings": {"TSTc": 10}}, d)
            self.assertEqual(len(alerts), 2)
            self.assertIn("TSTc", (Path(d) / "digest.md").read_text())
            self.assertEqual(len((Path(d) / "alerts.jsonl").read_text().splitlines()), 2)

    def test_run_once_is_idempotent_and_refuses_block_regression(self):
        with tempfile.TemporaryDirectory() as d:
            s1 = snapshot([self.applied])
            s1["block"] = 100
            agent.run_once(s1, Path(d) / "s.json", {"holdings": {"TSTc": 10}}, d)
            alerts = agent.run_once(s1, Path(d) / "s.json", {"holdings": {"TSTc": 10}}, d)
            self.assertEqual(alerts, [])
            self.assertEqual((Path(d) / "alerts.jsonl").read_text(), "")
            older = snapshot([self.applied])
            older["block"] = 99
            with self.assertRaises(ValueError):
                agent.run_once(older, Path(d) / "s.json", {"holdings": {"TSTc": 10}}, d)


class Mcp(unittest.TestCase):
    def test_initialize_and_list(self):
        out = io.StringIO()
        mcp.serve(io.StringIO('{"jsonrpc":"2.0","id":1,"method":"initialize"}\n'
                              '{"jsonrpc":"2.0","method":"notifications/initialized"}\n'
                              '{"jsonrpc":"2.0","id":2,"method":"tools/list"}\n'), out)
        replies = [json.loads(l) for l in out.getvalue().splitlines()]
        self.assertEqual(len(replies), 2)
        self.assertEqual({t["name"] for t in replies[1]["result"]["tools"]}, {"check_intent", "corporate_action_ledger"})

    def test_tool_error_is_reported_not_raised(self):
        r = mcp.handle({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "nope"}})
        self.assertTrue(r["result"]["isError"])


if __name__ == "__main__":
    unittest.main()
