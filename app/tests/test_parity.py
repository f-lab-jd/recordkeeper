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
