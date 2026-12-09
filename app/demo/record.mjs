// Records the demo video with burned-in English captions and writes a matching SRT.
// Usage (from app/):  python3 -m http.server 8766 --bind 127.0.0.1 &
//                     PLAYWRIGHT_CORE=/path/to/playwright-core node demo/record.mjs
// Everything shown is live Base mainnet data read at recording time (read-only).
import {createRequire} from "node:module";
import {mkdirSync, writeFileSync, renameSync, readdirSync} from "node:fs";
const require = createRequire(import.meta.url);
const {chromium} = require(process.env.PLAYWRIGHT_CORE || "playwright-core");
const BASE = process.env.DEMO_URL || "http://127.0.0.1:8766";
const OUT = new URL("./out/", import.meta.url).pathname;
mkdirSync(OUT, {recursive: true});

const browser = await chromium.launch();
const ctx = await browser.newContext({viewport: {width: 1280, height: 720}, recordVideo: {dir: OUT, size: {width: 1280, height: 720}}, colorScheme: "light"});
const page = await ctx.newPage();
const t0 = Date.now();
const cues = [];
let open = null;

async function caption(text) {
  const now = (Date.now() - t0) / 1000;
  if (open) cues.push({...open, end: now});
  open = text ? {start: now, text} : null;
  await page.evaluate((t) => {
    let el = document.getElementById("__cap");
    if (!el) {
      el = document.createElement("div"); el.id = "__cap";
      el.style.cssText = "position:fixed;left:50%;bottom:28px;transform:translateX(-50%);max-width:1100px;background:rgba(10,12,18,.88);color:#fff;font:600 21px/1.35 system-ui,sans-serif;padding:10px 18px;border-radius:10px;z-index:99999;text-align:center";
      document.body.appendChild(el);
    }
    el.style.display = t ? "block" : "none"; el.textContent = t || "";
  }, text);
}
const wait = (s) => page.waitForTimeout(s * 1000);
const scrollTo = (sel) => page.evaluate((s) => document.querySelector(s).scrollIntoView({behavior: "smooth", block: "start"}), sel);

await page.goto(`${BASE}/site/`);
await page.waitForSelector(".stat");
await caption("Dividends and splits change how many shares a tokenized stock represents, without moving a single token.");
await wait(5.5);
await caption("Recordkeeper is a read-only agent that tracks every Coinbase stock-token corporate action on Base.");
await wait(5);
await caption("Right now 62 tokens have an announced action that has not applied. Applied ones took a median 14.5 days.");
await wait(6);

await scrollTo("#guard-h");
await wait(1);
await caption("Before an agent acts, it asks. Liquidate 12.5 AAPLc right now?");
await page.selectOption("#g-token", {label: "AAPLc"});
await page.selectOption("#g-intent", "liquidate");
await page.click("#guard button");
await page.waitForSelector("#g-out .verdict", {timeout: 30000});
await wait(2.5);
await caption("BLOCK: the US market is closed and the NAV feed is frozen. Base's own guide says never liquidate against a frozen feed.");
await wait(6.5);
await caption("In market hours it also holds if the feed has not published since the 09:30 ET open: a freeze can start mid-session.");
await wait(6);

await caption("Rebalance BLNKc? A reverse split is announced but not applied, so share-count targets must wait: HOLD.");
await page.selectOption("#g-token", {label: "BLNKc (no feed)"});
await page.selectOption("#g-intent", "rebalance");
await page.click("#guard button");
await page.waitForFunction(() => document.querySelector("#g-out .verdict")?.textContent.includes("BLNKc"), null, {timeout: 30000});
await wait(6);

await scrollTo("#ledger-h");
await page.click("[data-f=applied]");
await caption("Each token's latest applied ratio is matched to its onchain uiMultiplier (✓ onchain) and linked to its Base receipt. SNDKc 8-for-1: ×8.");
await wait(6.5);
await page.click("[data-f=flags]");
await caption("Anything odd is flagged, not hidden: a +55.88% 'cash dividend' on PMc, and notices waiting 46 to 67 days.");
await wait(6.5);

await scrollTo("#guard-h");
await caption("And the guard acts on those flags. Value a PMc position? HOLD until the flagged ratio is confirmed.");
await page.selectOption("#g-token", {label: "PMc (no feed)"});
await page.selectOption("#g-intent", "value");
await page.click("#guard button");
await page.waitForFunction(() => document.querySelector("#g-out .verdict")?.textContent.includes("PMc"), null, {timeout: 30000});
await wait(6.5);

await page.goto(`${BASE}/demo/terminal.html`);
await caption("The agent loop: it replays December against a watched treasury and writes action items with receipts.");
await wait(6.5);
await caption("10 JNJc are now 10.032393 shares. 40 PFEc are 40.384671. Raw token balances never changed.");
await wait(6);
await page.evaluate(() => document.getElementById("mcp").scrollIntoView({behavior: "smooth"}));
await caption("Other agents call it over MCP. Settle PFEc? BLOCK: no onchain NAV feed exists for that token.");
await wait(6.5);

await page.goto(`${BASE}/site/`);
await caption("Recordkeeper runs every 3 hours on GitHub Actions. No keys, no transactions, open source. f-lab-jd.github.io/recordkeeper");
await wait(5);
await caption(null);
await ctx.close();
await browser.close();

const webm = readdirSync(OUT).filter((f) => f.endsWith(".webm")).map((f) => OUT + f).pop();
renameSync(webm, OUT + "recordkeeper-demo.webm");
const ts = (s) => new Date(s * 1000).toISOString().slice(11, 23).replace(".", ",");
writeFileSync(OUT + "recordkeeper-demo.srt", cues.map((c, i) => `${i + 1}\n${ts(c.start)} --> ${ts(c.end)}\n${c.text}\n`).join("\n"));
console.log(`video ${((Date.now() - t0) / 1000).toFixed(1)}s, ${cues.length} captions -> ${OUT}`);
