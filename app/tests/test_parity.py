"""The browser guard (site/app.js) must reach the same verdicts as recordkeeper.guard. Needs node."""
import json
import shutil
import subprocess
import unittest
from pathlib import Path

from recordkeeper import guard
from tests.test_recordkeeper import CLOSED, OPEN, chain, facts

APP = Path(__file__).resolve().parents[1] / "site" / "app.js"
CASES = [
    ("clean", facts(), OPEN),
    ("offhours", facts(feed={"answer": 1.0, "updated_at": CLOSED - 3600}), CLOSED),
    ("stale", facts(feed={"answer": 1.0, "updated_at": OPEN - 30 * 3600}), OPEN),
    ("scheduled", facts(chain=chain(1.0, 0.1, OPEN + 7200)), OPEN),
    ("nofeed", facts(feed=None), OPEN),
    ("paused", facts(paused_features=[0]), OPEN),
    ("matured", facts(open_actions=[{"id": "x", "state": "matured_unconfirmed", "effective_at": "t"}]), OPEN),
    ("notice", facts(open_actions=[{"id": "x", "state": "announced", "announced_at": "t"}]), OPEN),
    ("quiet", facts(feed={"answer": 1.0, "updated_at": OPEN - 19 * 3600}), OPEN),
    ("flagged", facts(last_applied={"id": "p", "description": "Cash Dividend", "applied_at": "t",
                                    "check": {"status": "unusual", "note": "x"}}), OPEN),
    ("split", facts(open_actions=[{"id": "s", "state": "announced", "announced_at": "t",
                                   "description": "Reverse Stock Split"}]), OPEN),
    ("feed_invalid", facts(feed={"answer": 0.0, "updated_at": OPEN - 60}), OPEN),
    ("feed_neg", facts(feed={"answer": -1.5, "updated_at": OPEN - 60}), OPEN),
    ("mismatch", facts(last_applied={"id": "m", "description": "Cash Dividend", "applied_at": "t",
                                     "onchain": {"status": "mismatch", "ui_multiplier": "1.0"}}), OPEN),
]
NODE = r"""
const {decide} = require(process.argv[1]);
const cases = JSON.parse(require("fs").readFileSync(0, "utf8"));
const out = {};
for (const c of cases) {
  const f = c.facts;
  const ch = f.chain && {cur: BigInt(f.chain.multiplier_wad), next: BigInt(f.chain.scheduled_wad), eff: BigInt(f.chain.effective_at)};
  out[c.name] = {};
  for (const i of ["liquidate", "settle", "rebalance", "value", "display"]) {
    const d = decide(i, {...f, chain: ch}, c.now);
    out[c.name][i] = [d.verdict, d.reasons.map((r) => r.code).sort()];
  }
}
console.log(JSON.stringify(out));
"""


@unittest.skipUnless(shutil.which("node"), "node not installed")
class Parity(unittest.TestCase):
    def test_same_verdicts_and_reasons(self):
        payload = json.dumps([{"name": n, "facts": f, "now": t} for n, f, t in CASES])
        js = json.loads(subprocess.run(["node", "-e", NODE, str(APP)], input=payload, capture_output=True,
                                       text=True, check=True).stdout)
        for name, f, now in CASES:
            for intent in guard.INTENTS:
                d = guard.decide(intent, f, now)
                with self.subTest(case=name, intent=intent):
                    self.assertEqual(js[name][intent], [d["verdict"], sorted(r["code"] for r in d["reasons"])])


RUNS_NODE = r"""
const {nextTick, summarizeRuns} = require(process.argv[1]);
const t = (iso) => nextTick(Date.parse(iso)).toISOString();
const r = (event, conclusion, status = "completed", created_at = "2026-12-10T00:17:00Z") => ({event, conclusion, status, created_at});
console.log(JSON.stringify({
  ticks: [t("2026-12-09T15:57:00Z"), t("2026-12-09T15:17:00Z"), t("2026-12-09T23:30:00Z"), t("2026-12-10T00:00:00Z")],
  runs: summarizeRuns([r("schedule", null, "in_progress"), r("schedule", "success"), r("workflow_dispatch", "success"),
    r("schedule", "success"), r("schedule", "failure"), r("schedule", "success", "completed", "2026-12-09T18:17:00Z")]),
}));
"""


@unittest.skipUnless(shutil.which("node"), "node not installed")
class RunRecord(unittest.TestCase):
    def test_next_tick_and_run_summary(self):
        out = json.loads(subprocess.run(["node", "-e", RUNS_NODE, str(APP)], capture_output=True, text=True, check=True).stdout)
        self.assertEqual(out["ticks"], ["2026-12-09T18:17:00.000Z", "2026-12-09T18:17:00.000Z",
                                        "2026-12-10T00:17:00.000Z", "2026-12-10T00:17:00.000Z"])
        # in-progress run ignored; streak stops at the failure; manual runs counted apart
        self.assertEqual(out["runs"], {"scheduled": 4, "manual": 1, "failed": 1, "streak": 2,
                                       "firstScheduled": "2026-12-09T18:17:00Z"})


LINE_NODE = r"""
const {runsLine, ago} = require(process.argv[1]);
const next = Date.parse("2026-12-10T06:17:00Z");
console.log(JSON.stringify({
  none: runsLine({scheduled: 0, manual: 2, failed: 0, streak: 0, firstScheduled: null}, next),
  some: runsLine({scheduled: 3, manual: 2, failed: 0, streak: 3, firstScheduled: "2026-12-10T06:17:40Z"}, next),
  ago: [ago("2026-12-09T12:01:39Z", Date.parse("2026-12-10T03:30:00Z")), ago("2026-12-10T03:20:00Z", Date.parse("2026-12-10T03:30:00Z"))],
}));
"""


@unittest.skipUnless(shutil.which("node"), "node not installed")
class RunLine(unittest.TestCase):
    def test_no_scheduled_runs_says_manual_and_makes_no_schedule_claim(self):
        out = json.loads(subprocess.run(["node", "-e", LINE_NODE, str(APP)], capture_output=True, text=True, check=True).stdout)
        self.assertEqual(out["none"], "Agent runs so far: 2 manual runs (started by hand), 0 failed. A 3-hour schedule is configured, "
                                       "but GitHub has not fired a scheduled run for this repository yet.")
        self.assertIn("<b>3</b> scheduled since 12/10 06:17 UTC", out["some"])
        self.assertIn("latest <b>3</b> scheduled ticks in a row succeeded", out["some"])
        self.assertEqual(out["ago"], ["15 h ago", "10 min ago"])

    def test_js_word_decoding_handles_short_and_signed(self):
        code = r"""
const {word, signedWord} = require(process.argv[1]);
const negOne = "0x" + "f".repeat(64);
console.log(JSON.stringify({
  empty: word("0x"),
  blank: word(""),
  missing: word(null),
  zero: word("0x" + "0".repeat(64)) === 0n,
  neg: signedWord(negOne).toString(),
}));
"""
        out = json.loads(subprocess.run(["node", "-e", code, str(APP)], capture_output=True, text=True, check=True).stdout)
        self.assertEqual(out, {"empty": None, "blank": None, "missing": None, "zero": True, "neg": "-1"})
