// Recordkeeper web app. Read-only: renders the agent's ledger snapshot and reads Base directly.
// decide() mirrors recordkeeper/guard.py; keep the two in sync (tests cover the Python side).
"use strict";
const RPC = "https://mainnet.base.org";
const SEL = {ui: "0xa60bf13d", next: "0xdc767007", eff: "0x97a4064f", bal: "0x70a08231", balUI: "0x437a9958", round: "0xfeaf968c", dec: "0x313ce567"};
const DOCS = "https://docs.base.org/build-on-base/integrate-defi/list-tokenized-stocks";
const SEV = {ALLOW: 0, HOLD: 1, BLOCK: 2};
const WAD = 10n ** 18n;
let L = null, filter = "open", showAll = false, guardSeq = 0;
const PAGE = 10;

const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const day = (iso) => iso ? iso.slice(0, 10) : "—";
const fmtWad = (w, dp = 6) => {
  const neg = w < 0n; if (neg) w = -w;
  const s = (w * 10n ** BigInt(dp) / WAD).toString().padStart(dp + 1, "0");
  return (neg ? "-" : "") + s.slice(0, -dp) + "." + s.slice(-dp);
};
const word = (hex, i = 0) => {
  if (typeof hex !== "string") return null;
  const raw = hex.startsWith("0x") ? hex.slice(2) : hex;
  const chunk = raw.slice(i * 64, (i + 1) * 64);
  return chunk.length === 64 && /^[0-9a-fA-F]{64}$/.test(chunk) ? BigInt("0x" + chunk) : null;
};
const signedWord = (hex, i = 0) => {
  const v = word(hex, i);
  return v === null ? null : v >= (1n << 255n) ? v - (1n << 256n) : v;
};

async function rpc(calls) {
  const out = [];
  for (let i = 0; i < calls.length; i += 9) {
    const chunk = calls.slice(i, i + 9);
    const body = chunk.map(([method, params], id) => ({jsonrpc: "2.0", id, method, params}));
    let res;
    for (let t = 0; t < 4; t++) {
      res = await fetch(RPC, {method: "POST", headers: {"content-type": "application/json"}, body: JSON.stringify(body)});
      if (res.status !== 429) break;
      await new Promise((r) => setTimeout(r, 800 * 2 ** t));
    }
    if (!res.ok) throw new Error(`Base RPC returned HTTP ${res.status}`);
    const payload = await res.json();
    if (!Array.isArray(payload)) throw new Error(`Base RPC rejected batch: ${payload?.error?.message || "unexpected response"}`);
    const byId = Object.fromEntries(payload.map((r) => [r.id, r]));
    chunk.forEach((_, id) => out.push(byId[id]?.result ?? null));
    if (i + 9 < calls.length) await new Promise((r) => setTimeout(r, 250)); // stay under public RPC limits
  }
  return out;
}
const call = (to, data, tag) => ["eth_call", [{to, data}, tag]];

async function pinnedBlock() {
  const [n] = await rpc([["eth_blockNumber", []]]);
  if (!n) throw new Error("Base RPC did not return block number");
  const [b] = await rpc([["eth_getBlockByNumber", ["0x" + (BigInt(n) - 3n).toString(16), false]]]);
  if (!b?.number || !b?.timestamp) throw new Error("Base RPC did not return pinned block");
  return {tag: b.number, number: Number(BigInt(b.number)), now: Number(BigInt(b.timestamp))};
}

function marketOpen(now) {
  const parts = Object.fromEntries(new Intl.DateTimeFormat("en-US", {timeZone: "America/New_York", weekday: "short",
    hour: "2-digit", minute: "2-digit", hourCycle: "h23"}).formatToParts(new Date(now * 1000)).map((p) => [p.type, p.value]));
  const m = Number(parts.hour) * 60 + Number(parts.minute);
  return !["Sat", "Sun"].includes(parts.weekday) && m >= 570 && m < 960;
}

function sessionOpen(now) {
  const p = Object.fromEntries(new Intl.DateTimeFormat("en-US", {timeZone: "America/New_York", hour: "2-digit", minute: "2-digit",
    second: "2-digit", hourCycle: "h23"}).formatToParts(new Date(now * 1000)).map((x) => [x.type, x.value]));
  return now - (Number(p.hour) * 3600 + Number(p.minute) * 60 + Number(p.second)) + 570 * 60;
}

function decide(intent, f, now) {
  const reasons = [];
  const add = (verdict, code, reason, intents) => { if (intents.includes(intent)) reasons.push({verdict, code, reason}); };
  const ALL = ["liquidate", "settle", "rebalance", "value", "display"];
  const PRICE = ["liquidate", "settle"];
  if ((f.paused_features || []).includes(0)) add("BLOCK", "transfer_paused", "TRANSFER is paused on the token contract.", ["liquidate", "settle", "rebalance"]);
  const c = f.chain;
  if (!c) add("HOLD", "onchain_unreadable", "Could not read the token's multiplier state from Base.", ALL);
  else if (c.eff > BigInt(now) && c.next !== c.cur) {
    const mins = Number(c.eff - BigInt(now)) / 60 | 0;
    const t = `Multiplier changes ${fmtWad(c.cur)} → ${fmtWad(c.next)} at ${new Date(Number(c.eff) * 1000).toISOString()} (in ${mins / 60 | 0}h ${mins % 60}m). Share-based targets and the NAV feed are in a corporate-action window.`;
    add("HOLD", "scheduled_update", t, ["liquidate", "settle", "rebalance"]);
    add("ALLOW", "scheduled_update", t + " Show both the current and scheduled share equivalents.", ["display", "value"]);
  }
  const feed = f.feed;
  if (feed === null) {
    add("BLOCK", "no_nav_feed", "No Chainlink NAV feed is configured for this token, so there is no onchain reference price to settle against.", PRICE);
    add("HOLD", "no_nav_feed", "No onchain NAV feed; value only from a disclosed offchain source.", ["value"]);
  } else if (feed.error) add("BLOCK", "feed_unreadable", "The NAV feed could not be read.", [...PRICE, "value"]);
  else if (feed.answer === null || feed.answer === undefined || feed.answer <= 0 || !feed.updated_at || feed.updated_at <= 0 || feed.round_id === 0) {
    add("BLOCK", "feed_invalid", "The NAV feed returned an invalid price or zero timestamp; treat it as unusable.", [...PRICE, "value"]);
  } else {
    const age = now - feed.updated_at, h = (age / 3600).toFixed(1);
    if (marketOpen(now) && age > 25 * 3600) {
      add("BLOCK", "feed_stale", `Market is open but the NAV feed last updated ${h}h ago (heartbeat is 24h): treat it as frozen.`, PRICE);
      add("HOLD", "feed_stale", `NAV feed is ${h}h old during market hours.`, ["value", "rebalance"]);
    } else if (marketOpen(now) && feed.updated_at < sessionOpen(now)) {
      add("HOLD", "feed_quiet_session", `Market is open but the NAV feed has not published since today's 09:30 ET open (last update ${h}h ago). It may be paused for a corporate action or the price may not have moved 0.5%; wait for a fresh round before settling.`, PRICE);
    } else if (!marketOpen(now)) {
      add("BLOCK", "feed_offhours", `US market is closed; the NAV feed holds its last value (${feed.answer} from ${h}h ago). Base docs: never settle or liquidate against a frozen feed.`, PRICE);
      add("ALLOW", "feed_offhours", `Off-hours value ${feed.answer} is ${h}h old; label it as such.`, ["value"]);
    }
  }
  const last = f.last_applied;
  if (last && last.onchain?.status === "mismatch") {
    const t = `The latest applied ratio for this token (${last.description}, ${last.applied_at}, ${last.id}) does not match onchain uiMultiplier (${last.onchain.ui_multiplier}).`;
    add("BLOCK", "onchain_mismatch", t + " Do not settle, liquidate, rebalance or mark value until reconciled.", ["liquidate", "settle", "rebalance", "value"]);
    add("HOLD", "onchain_mismatch", t + " Warn holders before displaying share equivalents.", ["display"]);
  }
  if (last && last.check?.status === "unusual") {
    const t = `The latest applied ratio for this token (${last.description}, ${last.applied_at}, ${last.id}) is flagged: ${last.check.note}`;
    add("HOLD", "ratio_flagged", t + " Hold valuation-dependent actions until it is confirmed.", ["liquidate", "settle", "value"]);
    add("ALLOW", "ratio_flagged", t + " Show the share count with this warning.", ["display", "rebalance"]);
  }
  for (const a of f.open_actions || []) {
    if (a.state === "matured_unconfirmed") add("HOLD", "matured_unconfirmed", `An onchain schedule matured at ${a.effective_at} but Coinbase still lists ${a.id} as ANNOUNCED; the feed may stay paused until confirmed.`, ["liquidate", "settle", "rebalance"]);
    else {
      const med = f.applied_lag_median_h;
      const wait = med ? ` Applied actions so far took a median ${(med / 24).toFixed(1)} days from notice to ratio change.` : "";
      if (/split/i.test(a.description || "")) add("HOLD", "open_split", `${a.description} announced ${a.announced_at} (${a.id}) is not applied: share counts will change by a large factor at a time not yet scheduled onchain. Do not rebalance toward share-count targets until it applies.`, ["rebalance"]);
      add("ALLOW", "open_notice", `${a.description || "Corporate action"} announced ${a.announced_at} (${a.id}) is not applied yet. Keep accounting in raw units; share equivalents will change when it applies.${wait}`, ALL);
    }
  }
  const verdict = reasons.reduce((v, r) => SEV[r.verdict] > SEV[v] ? r.verdict : v, "ALLOW");
  return {intent, verdict, reasons};
}

function renderStats() {
  const s = L.summary, feeds = Object.values(L.tokens).filter((t) => t.nav_feed).length;
  const splits = L.rows.filter((r) => /split/i.test(r.description) && r.state !== "applied").length;
  const cards = [
    [s.open, `open actions on ${s.tokens_with_open_actions} tokens`],
    [s.lag_hours ? `${(s.lag_hours.median / 24).toFixed(1)} d` : "—",
      s.lag_hours ? `median notice → ratio change (max ${(s.lag_hours.max / 24).toFixed(1)} d, n=${s.applied})` : "notice → ratio change"],
    [splits, "splits announced, not applied"],
    [s.unusual_ratios, "applied ratio flagged for review"],
    [`${feeds}/${Object.keys(L.tokens).length}`, "tokens here with an onchain NAV feed"],
  ];
  $("#stats").innerHTML = cards.map(([b, t]) => `<div class="stat"><b>${esc(b)}</b><span>${esc(t)}</span></div>`).join("");
  $("#meta").innerHTML = `Ledger from Base block ${L.block.toLocaleString("en-US")}, ${utc(new Date(L.read_at))} ` +
    `(updated ${ago(L.read_at, Date.now())}). <a href="data/ledger.json">Raw JSON</a>. Guard and wallet checks below read Base live.`;
}

function renderLedger() {
  const rows = L.rows.filter((r) => filter === "all" || (filter === "open" && r.state !== "applied") ||
    (filter === "applied" && r.state === "applied") || (filter === "splits" && /split/i.test(r.description)) ||
    (filter === "flags" && (r.stale || r.check?.status === "unusual" || r.onchain?.status === "mismatch")));
  const shown = showAll ? rows : rows.slice(0, PAGE);
  $("#ledger tbody").innerHTML = shown.map((r) => {
    const os = r.onchain?.status;
    const oc = os === "match" ? ` <span class="hint">✓ onchain</span>` : os === "mismatch" ? ` <span class="flag">⚑ onchain mismatch</span>` :
      os === "unreadable" ? ` <span class="hint">onchain unreadable</span>` : "";
    const change = r.state === "applied" ? `×${Number(r.multiplier_after / r.multiplier_before).toFixed(6)}${oc}` :
      r.state === "scheduled" ? `→ ${r.scheduled_multiplier} at ${esc(r.effective_at)}` : `waiting ${r.age_days} d`;
    const flags = [r.stale ? `stale: ${r.age_days} days without a ratio change` : "",
      r.check?.status === "unusual" ? r.check.note : ""].filter(Boolean).map((t) => `<span class="flag">⚑ ${esc(t)}</span>`).join("");
    const ev = [`<a href="${esc(r.source)}">record</a>`, ...r.receipts.map((u, i) => `<a href="${esc(u)}">tx${i + 1}</a>`)].join(" · ");
    return `<tr><td><b>${esc(r.symbol)}</b></td><td>${esc(r.description)}${flags}</td><td><span class="pill ${esc(r.state)}">${esc(r.state.replace("_", " "))}</span></td>` +
      `<td class="num">${day(r.announced_at)}</td><td class="num">${change}</td><td>${ev}</td></tr>`;
  }).join("") || `<tr><td colspan="6">Nothing in this view.</td></tr>`;
  $("#ledger-more").hidden = rows.length <= PAGE;
  $("#ledger-more").textContent = showAll ? `Show first ${PAGE}` : `Show all ${rows.length}`;
}

async function runGuard(e) {
  if (e) e.preventDefault();
  const seq = ++guardSeq;
  const addr = $("#g-token").value, intent = $("#g-intent").value, out = $("#g-out");
  out.innerHTML = "<p class='hint'>Reading Base…</p>";
  try {
    const info = L.tokens[addr], b = await pinnedBlock();
    const calls = [call(addr, SEL.ui, b.tag), call(addr, SEL.next, b.tag), call(addr, SEL.eff, b.tag)];
    if (info.nav_feed) calls.push(call(info.nav_feed, SEL.round, b.tag), call(info.nav_feed, SEL.dec, b.tag));
    const r = await rpc(calls);
    if (seq !== guardSeq) return;
    const cur = word(r[0]), next = word(r[1]), eff = word(r[2]);
    const chain = (cur === null || next === null || eff === null) ? null : {cur, next, eff};
    let feed = null;
    if (info.nav_feed) {
      const rid = word(r[3], 0), ans = signedWord(r[3], 1), upd = word(r[3], 3), dec = word(r[4], 0);
      feed = (rid === null || ans === null || upd === null || dec === null) ? {error: true} :
        {round_id: Number(rid), answer: Number(ans) / 10 ** Number(dec), updated_at: Number(upd)};
    }
    const open = L.rows.filter((x) => x.token === addr && x.state !== "applied").map((x) => {
      if (!chain || x.state !== "announced" || !x.announced_at) return x;
      const ann = Math.floor(Date.parse(x.announced_at) / 1000);
      if (chain.eff > BigInt(ann) && chain.eff <= BigInt(b.now)) {
        return {...x, state: "matured_unconfirmed", effective_at: new Date(Number(chain.eff) * 1000).toISOString()};
      }
      return x;
    });
    const lastRow = L.rows.filter((x) => x.token === addr && x.state === "applied").sort((x, y) => (x.applied_at || "").localeCompare(y.applied_at || "")).pop() || null;
    let lastApplied = lastRow;
    if (lastRow && chain && lastRow.multiplier_after) {
      const onchainVal = Number(chain.cur) / 1e18, issuerVal = Number(lastRow.multiplier_after);
      const ok = Math.abs(onchainVal - issuerVal) <= onchainVal * 1e-12;
      lastApplied = {...lastRow, onchain: {status: ok ? "match" : "mismatch", ui_multiplier: fmtWad(chain.cur)}};
    }
    const d = decide(intent, {chain, feed, open_actions: open, last_applied: lastApplied, paused_features: info.paused_features, applied_lag_median_h: L.summary.lag_hours?.median}, b.now);
    let pos = "";
    const raw = $("#g-raw").value.trim();
    if (raw && !/^\d+(\.\d+)?$/.test(raw)) {
      pos = `<p class="err">Raw tokens must be a non-negative number.</p>`;
    } else if (chain && raw) {
      const [i, f = ""] = raw.split("."), rawW = BigInt(i + f.padEnd(18, "0").slice(0, 18));
      pos = `<p>${esc(raw)} ${esc(info.symbol)} = <b>${fmtWad(rawW * chain.cur / WAD)}</b> share equivalents now` +
        (chain.eff > BigInt(b.now) && chain.next !== chain.cur ? `, <b>${fmtWad(rawW * chain.next / WAD)}</b> after the scheduled change` : "") + ".</p>";
    }
    out.innerHTML = `<div class="verdict ${d.verdict}">${d.verdict}: ${esc(intent)} ${esc(info.symbol)}</div>${pos}` +
      `<ul class="reasons">${d.reasons.map((x) => `<li><span class="${x.verdict}">${x.verdict}</span> ${esc(x.reason)}</li>`).join("") || "<li>No corporate-action, feed or pause condition applies right now.</li>"}</ul>` +
      `<p class="hint">Base block ${b.number.toLocaleString("en-US")} · rules: <a href="${DOCS}">Base tokenized-stock integration guide</a></p>`;
  } catch (err) {
    if (seq !== guardSeq) return;
    out.innerHTML = `<p class="err">${esc(err.message)}</p>`;
  }
}

async function runWallet(e) {
  e.preventDefault();
  const a = $("#w-addr").value.trim().toLowerCase(), out = $("#w-out");
  if (!/^0x[0-9a-f]{40}$/.test(a)) { out.innerHTML = "<p class='err'>Enter a 0x… Base address.</p>"; return; }
  out.innerHTML = "<p class='hint'>Reading balances…</p>";
  try {
    const arg = a.slice(2).padStart(64, "0"), addrs = Object.keys(L.tokens), b = await pinnedBlock();
    const r = await rpc(addrs.flatMap((t) => [call(t, SEL.bal + arg, b.tag), call(t, SEL.balUI + arg, b.tag)]));
    const rows = addrs.map((t, i) => ({t, raw: word(r[2 * i]), ui: word(r[2 * i + 1])}));
    const unread = rows.filter((x) => x.raw === null || x.ui === null).map((x) => L.tokens[x.t].symbol);
    const held = rows.filter((x) => x.raw && x.ui !== null);
    const note = unread.length ? `<p class="err">${unread.length} token(s) could not be read (${esc(unread.join(", "))}); their balances are unknown, not zero. Try again in a minute.</p>` : "";
    if (!held.length) { out.innerHTML = note + `<p>No balance found in the ${addrs.length - unread.length} readable tokens with corporate actions (block ${b.number.toLocaleString("en-US")}).</p>`; return; }
    out.innerHTML = `<div class="table"><table><thead><tr><th>Token</th><th>Raw tokens</th><th>Share equivalents</th><th>Open actions</th></tr></thead><tbody>` +
      held.map(({t, raw, ui}) => {
        const dec = BigInt(L.tokens[t].decimals ?? 18), sc = 10n ** dec;
        const toW = (v) => v * WAD / sc;
        const open = L.rows.filter((x) => x.token === t && x.state !== "applied").map((x) => x.description).join(", ") || "—";
        return `<tr><td><b>${esc(L.tokens[t].symbol)}</b></td><td class="num">${fmtWad(toW(raw))}</td><td class="num">${fmtWad(toW(ui))}</td><td>${esc(open)}</td></tr>`;
      }).join("") + `</tbody></table></div>` + note;
  } catch (err) { out.innerHTML = `<p class="err">${esc(err.message)}</p>`; }
}

// Agent run record. Workflow is configured with cron "17 */3 * * *" UTC and workflow_dispatch;
// GitHub's public run list is the record of each run, including failed ones, which leave no commit behind.
// The agent workflow was renamed on Dec 10 (refresh-ledger.yml -> ledger-refresh-schedule.yml) so GitHub would register
// its schedule; the repo-wide run list keeps runs under both names.
const RUNS_API = "https://api.github.com/repos/f-lab-jd/recordkeeper/actions/runs?per_page=100";
const AGENT_PATHS = [".github/workflows/ledger-refresh-schedule.yml", ".github/workflows/refresh-ledger.yml"];
const RUNS_URL = "https://github.com/f-lab-jd/recordkeeper/actions/workflows/ledger-refresh-schedule.yml";

function nextTick(nowMs) {
  const d = new Date(nowMs);
  d.setUTCMinutes(17, 0, 0);
  d.setUTCHours(d.getUTCHours() - (d.getUTCHours() % 3));
  while (d.getTime() <= nowMs) d.setUTCHours(d.getUTCHours() + 3);
  return d;
}

// runs: GitHub API workflow_runs, newest first. Counts only finished runs.
function summarizeRuns(runs) {
  const done = runs.filter((r) => r.status === "completed");
  const sched = done.filter((r) => r.event === "schedule");
  let streak = 0;
  for (const r of sched) { if (r.conclusion !== "success") break; streak++; }
  return {scheduled: sched.length, manual: done.length - sched.length, failed: done.filter((r) => r.conclusion === "failure").length,
    streak, firstScheduled: sched.length ? sched[sched.length - 1].created_at : null};
}

function ago(iso, nowMs) {
  const h = (nowMs - Date.parse(iso)) / 3.6e6;
  return h < 1 ? `${Math.max(1, Math.round(h * 60))} min ago` : h < 48 ? `${Math.round(h)} h ago` : `${Math.round(h / 24)} d ago`;
}
const utc = (d) => `${d.toISOString().slice(5, 10).replace("-", "/")} ${d.toISOString().slice(11, 16)} UTC`;

// Plain-words run line. Until GitHub fires a scheduled run, it says the runs were manual and makes no schedule claim.
function runsLine(s, nextMs) {
  const next = `next scheduled tick ${utc(new Date(nextMs))}`;
  const manual = `${s.manual} manual run${s.manual === 1 ? "" : "s"}`;
  const failed = `${s.failed} failed`;
  if (!s.scheduled) return `Agent runs so far: ${manual} (started by hand), ${failed}. A 3-hour schedule is configured, ` +
    `but GitHub has not fired a scheduled run for this repository yet.`;
  return `Agent runs: <b>${s.scheduled}</b> scheduled since ${utc(new Date(s.firstScheduled))}, ${manual}, <b>${failed}</b>; ` +
    `latest <b>${s.streak}</b> scheduled tick${s.streak === 1 ? "" : "s"} in a row succeeded; ${next}.`;
}

async function renderRuns() {
  const now = Date.now(), link = `<a href="${RUNS_URL}">Run history</a>.`;
  $("#runs").innerHTML = `Agent: runs on GitHub Actions. ${link}`;
  try {
    const res = await fetch(RUNS_API, {cache: "no-store"});
    if (!res.ok) return;
    const runs = ((await res.json()).workflow_runs || []).filter((r) => AGENT_PATHS.includes(r.path));
    $("#runs").innerHTML = `${runsLine(summarizeRuns(runs), nextTick(now).getTime())} ${link}`;
  } catch { /* keep the offline line */ }
}

async function main() {
  try {
    L = await (await fetch("data/ledger.json", {cache: "no-store"})).json();
  } catch { $("#meta").textContent = "Could not load data/ledger.json. Run: python3 -m recordkeeper watch --once --snapshot site/data/ledger.json"; return; }
  renderStats(); renderLedger(); renderRuns();
  const opts = Object.entries(L.tokens).sort((x, y) => (x[1].symbol || "").localeCompare(y[1].symbol || ""));
  $("#g-token").innerHTML = opts.map(([a, t]) => `<option value="${a}">${esc(t.symbol)}${t.nav_feed ? "" : " (no feed)"}</option>`).join("");
  const aapl = opts.find(([, t]) => t.symbol === "AAPLc"); if (aapl) $("#g-token").value = aapl[0];
  document.querySelectorAll(".filters button").forEach((b) => b.addEventListener("click", () => {
    filter = b.dataset.f; showAll = false; document.querySelectorAll(".filters button").forEach((x) => x.classList.toggle("on", x === b)); renderLedger();
  }));
  $("#ledger-more").addEventListener("click", () => { showAll = !showAll; renderLedger(); });
  $("#guard").addEventListener("submit", runGuard);
  $("#wallet").addEventListener("submit", runWallet);
  document.querySelectorAll(".presets button").forEach((btn) => btn.addEventListener("click", () => {
    const match = opts.find(([, t]) => t.symbol === btn.dataset.sym);
    if (match) $("#g-token").value = match[0];
    $("#g-intent").value = btn.dataset.intent;
    $("#g-raw").value = btn.dataset.raw;
    runGuard();
  }));
  runGuard();
}
if (typeof document !== "undefined") main();
if (typeof module !== "undefined") module.exports = {decide, marketOpen, nextTick, summarizeRuns, runsLine, ago, word, signedWord};
