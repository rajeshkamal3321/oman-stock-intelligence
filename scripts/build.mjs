import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const rootDir = path.resolve(__dirname, "..");
const distDir = path.join(rootDir, "dist");
const assetsDir = path.join(distDir, "assets");
const vendorDir = path.join(assetsDir, "vendor");
const fontsDir = path.join(assetsDir, "fonts");

function copyRecursive(src, dest) {
  const stat = fs.statSync(src);
  if (stat.isDirectory()) {
    fs.mkdirSync(dest, { recursive: true });
    for (const entry of fs.readdirSync(src)) {
      if (
        entry.startsWith(".") ||
        entry === "ai_profiles.json" ||
        entry === "ipo_prospectus_financials.json" ||
        entry === "corporate_governance_overrides.json" ||
        entry === "shareholder_translations.json" ||
        entry === "historical_ocr_backfill.json" ||
        entry === "debt_profiles.json" ||
        entry === "earnings_transcripts.json" ||
        entry === "annual_years.json" ||
        entry === "bond_updates.json" ||
        entry === "quarterly_notes.json"
      ) continue;
      copyRecursive(path.join(src, entry), path.join(dest, entry));
    }
  } else {
    fs.mkdirSync(path.dirname(dest), { recursive: true });
    fs.copyFileSync(src, dest);
  }
}

function copyRequiredFile(src, dest, label) {
  if (!fs.existsSync(src)) {
    throw new Error(`Missing ${label}: ${src}. Run "npm install" before "npm run build".`);
  }
  fs.mkdirSync(path.dirname(dest), { recursive: true });
  fs.copyFileSync(src, dest);
  const size = fs.statSync(dest).size;
  if (size <= 0) {
    throw new Error(`Copied ${label} is empty: ${dest}`);
  }
  return size;
}

// Clean & rebuild dist/
fs.rmSync(distDir, { recursive: true, force: true });
fs.mkdirSync(assetsDir, { recursive: true });
fs.mkdirSync(vendorDir, { recursive: true });
fs.mkdirSync(fontsDir, { recursive: true });

// Validate required static inputs
const indexHtml = path.join(rootDir, "index.html");
const dataDir = path.join(rootDir, "data");
const tailwindConfig = path.join(rootDir, "tailwind.config.js");
const stylesInput = path.join(rootDir, "src", "styles.css");
const tailwindCli = path.join(rootDir, "node_modules", "tailwindcss", "lib", "cli.js");

if (!fs.existsSync(indexHtml)) throw new Error("Missing index.html");
if (!fs.existsSync(path.join(dataDir, "index.json"))) throw new Error("Missing data/index.json");
if (!fs.existsSync(tailwindConfig)) throw new Error("Missing tailwind.config.js");
if (!fs.existsSync(stylesInput)) throw new Error("Missing src/styles.css");

// Guard against regressions back to third-party CSS/JS CDNs
const htmlSource = fs.readFileSync(indexHtml, "utf-8");
const forbiddenCdns = [
  "cdn.tailwindcss.com",
  "cdn.jsdelivr.net",
  "cdnjs.cloudflare.com",
  "unpkg.com",
  "fonts.googleapis.com",
  "fonts.gstatic.com",
];
for (const cdn of forbiddenCdns) {
  if (htmlSource.includes(cdn)) {
    throw new Error(`Forbidden third-party CDN reference "${cdn}" found in index.html; self-host under ./assets/ instead.`);
  }
}

// Validate JSON integrity before emitting static bundle
const indexJson = JSON.parse(fs.readFileSync(path.join(dataDir, "index.json"), "utf-8"));
const EXPECTED_MIN_COMPANIES = 113;
if (!Array.isArray(indexJson.companies) || indexJson.companies.length < EXPECTED_MIN_COMPANIES) {
  throw new Error(
    `Refusing to build: data/index.json has only ${indexJson.companies?.length ?? 0} companies (expected >= ${EXPECTED_MIN_COMPANIES}).`
  );
}
const parseCardNum = (s) => {
  if (s == null) return null;
  const ss = String(s).trim();
  if (!ss || ss === "N/A" || ss === "Not meaningful") return null;
  const m = ss.replace(/,/g, "").match(/-?\d+(?:\.\d+)?/);
  return m ? Number(m[0]) : null;
};

// Independent re-check of scripts/shared_calc.py: returns run on calendar dates, and every N/A gives a reason
const isoMonthsBefore = (iso, months) => {
  const [y, m, day] = iso.split("-").map(Number);
  const lastDay = new Date(Date.UTC(y, m - months, 0)).getUTCDate();
  return new Date(Date.UTC(y, m - 1 - months, Math.min(day, lastDay))).toISOString().slice(0, 10);
};
const MAX_BASE_AGE_DAYS = 30;
function returnProblems(d, sc) {
  const days = (d.series?.fullDates || []).map((x) => x.slice(0, 10));
  const prices = d.series?.prices || [];
  const last = days[days.length - 1] ?? null;
  const ret = d.returns || {};
  const out = [];
  if ((ret.asOf ?? null) !== last) out.push("returns are not measured from the last trading day");
  for (const [key, months] of [["1m", 1], ["3m", 3], ["6m", 6], ["1y", 12]]) {
    const r = ret[key] || {};
    const target = last && isoMonthsBefore(last, months);
    const oldest = target && new Date(Date.parse(target) - MAX_BASE_AGE_DAYS * 86400000).toISOString().slice(0, 10);
    const i = target ? days.findLastIndex((x) => x <= target && x >= oldest) : -1;
    if (r.pct == null) {
      if (!r.reason) out.push(`${key} return is empty without a reason`);
      else if (!d.dormant && i >= 0) out.push(`${key} return is N/A although a price exists`);
    } else if (d.dormant || !target) out.push(`${key} return shown without a current price`);
    else {
      if (r.targetDate !== target || !(r.baseDate <= target && r.baseDate >= oldest)) out.push(`${key} return uses the wrong start date`);
      if (i >= 0 ? days[i] !== r.baseDate || prices[i] !== r.basePrice : r.baseDate >= days[0]) out.push(`${key} return does not start from the last close on or before ${target}`);
      if (!(r.basePrice > 0) || Math.abs((prices[prices.length - 1] / r.basePrice - 1) * 100 - r.pct) > 0.15) out.push(`${key} return does not match its prices`);
    }
  }
  if ((sc.perf1yPct ?? null) !== (ret["1y"]?.pct ?? null) || (sc.perf1yReason ?? null) !== (ret["1y"]?.reason ?? null)) out.push("1Y return differs between page and screener");
  return out;
}
// Bank cost-to-income excludes impairment, and the stored cost total must be the filed one that includes it
function bankRatioProblems(d) {
  if (d.sectorGroup !== "Banking") return [];
  const st = d.statements || {};
  const vals = (sec, key) => (st[sec] || []).find((r) => r.key === key)?.values || {};
  const [inc, ex, imp, pbt] = ["opInc", "opEx", "impairment", "profitBeforeTax"].map((k) => vals("incomeStatement", k));
  const [cir, ppm] = [vals("keyStats", "cir"), vals("keyStats", "preProvMargin")];
  const out = [];
  const differs = (shown, exact) => (exact == null ? shown != null : shown == null || Math.abs(shown - exact) > 0.0501);
  for (const { key: p } of st.periods || []) {
    const known = inc[p] > 0 && ex[p] != null && imp[p] != null;
    const cost = known ? Math.abs(ex[p]) - imp[p] : null;
    if (differs(cir[p], known ? (cost / inc[p]) * 100 : null)) out.push(`${p} cost-to-income ${cir[p]} is not (costs - impairment) / income`);
    if (differs(ppm[p], known ? ((inc[p] - cost) / inc[p]) * 100 : null)) out.push(`${p} pre-provision margin ${ppm[p]} is wrong`);
    if (inc[p] != null && ex[p] != null && pbt[p] != null && Math.abs(inc[p] - Math.abs(ex[p]) - pbt[p]) > Math.max(2000, 0.001 * Math.abs(inc[p]))) {
      out.push(`${p} income - costs does not equal profit before tax`);
    }
  }
  for (const m of d.valuation || []) {
    const mt = String(m.sub || "").match(/Cost\/Inc \(FY(\d\d)\): ([\d.]+)%/);
    if (mt && cir[`FY20${mt[1]}`] !== Number(mt[2])) out.push(`card cost-to-income ${mt[2]}% differs from the statements`);
  }
  return out;
}

const claimStore = JSON.parse(fs.readFileSync(path.join(dataDir, "senior_claims.json"), "utf-8"));
const details = {};
for (const c of indexJson.companies) {
  const cPath = path.join(rootDir, c.dataFile);
  if (!fs.existsSync(cPath)) throw new Error(`Missing company JSON: ${c.dataFile}`);
  const d = JSON.parse(fs.readFileSync(cPath, "utf-8"));
  details[c.ticker] = d;
  const sc = c.screener || {};
  if (sc.pb != null && sc.pb > 50) {
    throw new Error(`Publish check failed: ${c.ticker} has implausible P/B ${sc.pb}x (> 50x).`);
  }
  let pagePe = null, pageRoe = null, pagePb = null, pageBvps = null;
  for (const card of (d.valuation || [])) {
    const lbl = (card.label || "").toLowerCase();
    if (lbl.startsWith("p/e ratio")) pagePe = parseCardNum(card.value);
    else if (lbl.startsWith("return on equity")) {
      pageRoe = parseCardNum(card.value);
      const mb = String(card.sub || "").match(/Book Value\/Sh:\s*OMR\s*([-\d.]+)/);
      if (mb && pageBvps == null) pageBvps = Number(mb[1]);
    } else if (lbl.startsWith("price / book")) {
      pagePb = parseCardNum(card.value);
      const mb = String(card.sub || "").match(/Book Value\/Sh:\s*OMR\s*([-\d.]+)/);
      if (mb) pageBvps = Number(mb[1]);
    } else if (lbl.startsWith("ev / ebitda")) {
      const m = String(card.sub || "").match(/P\/B:\s*([\d.]+)x/);
      if (m) pagePb = Number(m[1]);
    }
  }
  if (pagePe != null && sc.pe != null && Math.abs(pagePe - sc.pe) > 0.05) {
    throw new Error(`Publish check failed: ${c.ticker} P/E mismatch (page=${pagePe}, screener=${sc.pe}).`);
  }
  if (pageRoe != null && sc.roePct != null && Math.abs(pageRoe - sc.roePct) > 0.2) {
    throw new Error(`Publish check failed: ${c.ticker} ROE mismatch (page=${pageRoe}, screener=${sc.roePct}).`);
  }
  if (!sc.pbUnverified && pagePb != null && sc.pb != null && Math.abs(pagePb - sc.pb) > 0.05) {
    throw new Error(`Publish check failed: ${c.ticker} P/B mismatch (page=${pagePb}, screener=${sc.pb}).`);
  }
  if (!sc.pbUnverified && d.price > 0 && pageBvps != null && pageBvps > 0 && pagePb != null) {
    const implPb = d.price / pageBvps;
    if (Math.abs(implPb - pagePb) > Math.max(0.05, 0.04 * pagePb)) {
      throw new Error(`Publish check failed: ${c.ticker} price/BVPS=${implPb.toFixed(2)}x disagrees with displayed P/B=${pagePb.toFixed(2)}x (price=${d.price}, BVPS=${pageBvps}).`);
    }
  }
  if (!d.dormant && d.price > 0 && d.low52w > 0 && d.high52w > 0) {
    if (d.price < d.low52w - 0.001 || d.price > d.high52w + 0.001) {
      throw new Error(`Publish check failed: ${c.ticker} price=${d.price} outside 52W range [${d.low52w}, ${d.high52w}].`);
    }
  }
  if (!d.dormant && d.evNumeric != null && d.marketCapOmr > 0 && d.netDebtNumeric != null) {
    // Perpetual bonds and preference shares also come before ordinary shareholders
    const claims = d.seniorClaims || {}, listed = claimStore.perpetual[c.ticker], prefTicker = claimStore.preference[c.ticker];
    const tier1 = d.statements?.balanceSheet?.find((r) => r.key === "tier1Securities")?.values || {};
    const lastTier1 = [...(d.statements?.periods || [])].reverse().map((p) => tier1[p.key]).find((v) => v != null) || 0;
    const pref = prefTicker && JSON.parse(fs.readFileSync(path.join(dataDir, `${prefTicker}.json`), "utf-8"));
    const bonds = listed ? listed.value : lastTier1, preferred = pref ? (pref.price || pref.series.prices.at(-1)) * pref.sharesOutRaw : 0;
    if (Math.abs((claims.perpetual?.value || 0) - bonds) > 1 || Math.abs((claims.preference?.value || 0) - preferred) > 1) {
      throw new Error(`Publish check failed: ${c.ticker} Enterprise Value does not use the latest perpetual bonds or preference shares.`);
    }
    const expEv = d.marketCapOmr + d.netDebtNumeric + (d.minorityInterestNumeric || 0) + bonds + preferred;
    if (Math.abs(expEv - d.evNumeric) > 2) {
      throw new Error(`Publish check failed: ${c.ticker} EV=${d.evNumeric} is not the sum of its parts (${expEv}).`);
    }
  }
  const navRow = d.statements?.balanceSheet?.find((r) => r.key === "nav")?.values || {};
  const lastNav = [...(d.statements?.periods || [])].reverse().map((p) => navRow[p.key]).find((v) => v != null);
  if (lastNav != null && lastNav <= 0 && (sc.pb != null || (d.valuation || []).some((m) => /P\/B: [\d.]+x/.test(m.sub || "")))) {
    throw new Error(`Publish check failed: ${c.ticker} shows a P/B although its latest book value is not above zero.`);
  }
  for (const problem of [...returnProblems(d, sc), ...bankRatioProblems(d)]) {
    throw new Error(`Publish check failed: ${c.ticker} ${problem}.`);
  }
  if (d.dormant && (d.valuation || []).some((m) => /^(Market Cap|Enterprise Value)$/.test(m.label) && !m.reason)) {
    throw new Error(`Publish check failed: ${c.ticker} has no current price but its cards do not say why.`);
  }
  const volNum = Number(String(d.volume || "0").replace(/[^\d.]/g, "")) || 0;
  if (!d.dormant && volNum > 0 && d.price > 0 && d.prevClose > 0) {
    const expDc = Math.round((d.price - d.prevClose) * 1000) / 1000;
    if (Math.abs(expDc - (d.dayChange || 0)) > 0.002) {
      throw new Error(`Publish check failed: ${c.ticker} dayChange mismatch (actual=${d.dayChange}, expected=${expDc}).`);
    }
  }
}

// Manual corrections (CLAUDE.md section 6) must survive any rebuild, e.g. by sync_all_msx.py
const mc = JSON.parse(fs.readFileSync(path.join(rootDir, "scripts", "manual_corrections.json"), "utf-8"));
const entries = Object.fromEntries(indexJson.companies.map((c) => [c.ticker, c]));
const missing = [];
const need = (tk, test, what) => {
  if (!entries[tk] || !test(entries[tk], details[tk])) missing.push(`${tk} (${what})`);
};
for (const [kind, tks] of Object.entries(mc.securityType)) {
  for (const tk of tks) need(tk, (e, d) => e.securityType === kind && d.securityType === kind, `securityType=${kind}`);
}
for (const tk of mc.flags.oldFinancials) need(tk, (e, d) => e.oldFinancials === true && d.oldFinancials === true, "oldFinancials");
for (const tk of mc.flags.pbUnverified) need(tk, (e, d) => e.screener?.pbUnverified === true && d.pbUnverified === true, "pbUnverified");
for (const tk of mc.blankCeo) need(tk, (e, d) => d.ceo === "", "blank ceo");
for (const [tk, keys] of Object.entries(mc.nullScreener)) {
  for (const k of keys) need(tk, (e) => e.screener?.[k] == null, `screener.${k}=null`);
}
for (const [tk, text] of Object.entries(mc.cardText)) {
  need(tk, (e, d) => (d.valuation || []).some((c) => `${c.label} ${c.sub}`.includes(text)), `card text "${text}"`);
}
if (missing.length) {
  throw new Error(`Publish check failed: manual corrections missing for ${missing.join(", ")}.`);
}

// Peer comparison: every compared figure must equal the company page and carry a period, and every gap a reason
const sectorFigures = JSON.parse(fs.readFileSync(path.join(dataDir, "sector_figures.json"), "utf-8"));
const compareBlock = htmlSource.match(/\/\/ compare:start[^\n]*\n([\s\S]*?)\/\/ compare:end/)?.[1];
if (!compareBlock) throw new Error("Publish check failed: the comparison code block is missing from index.html.");
// The price box: the page's own code must give a dated change and volume, or a reason, for every share with a price
const lastSession = vm.runInNewContext(`${htmlSource.match(/\/\/ last-session:start[^\n]*\n([\s\S]*?)\/\/ last-session:end/)[1]}; lastSession`);
const marketDay = indexJson.companies.map((c) => c.lastTradeDate || "").sort().at(-1);
for (const c of indexJson.companies) {
  const d = details[c.ticker];
  const { fullDates = [], prices = [], volumes = [] } = d.series || {};
  const bad = (what) => { throw new Error(`Publish check failed: ${c.ticker} ${what}.`); };
  if (fullDates.length !== prices.length || fullDates.length !== volumes.length) bad("has price history dates, prices and volumes of different lengths");
  if (d.dormant || !(d.price > 0)) continue;
  const s = lastSession(d, marketDay);
  if (!s || !/^\d{4}-\d{2}-\d{2}$/.test(s.date) || s.date > marketDay) bad("has a price but no last trading day");
  if (s.change == null ? !s.reason : Math.abs(s.close - s.prevClose - s.change) > 0.0015) bad("last trading day's change does not follow from its closing prices");
  if (!(d.volumeRaw > 0) && s.volume != null && s.volume !== volumes.at(-1)) bad("last trading day's volume is not the one in its price history");
  if (s.noTradesSince !== (!(d.volumeRaw > 0) && d.priceDate < marketDay)) bad("does not say correctly whether it traded in the latest session");
}

// The price chart: each period starts where its return does, and the MSX 30 line starts at the share price or says why it is missing
const { windowStart, rebasedIndex } = vm.runInNewContext(`${htmlSource.match(/\/\/ price-window:start[^\n]*\n([\s\S]*?)\/\/ price-window:end/)[1]}; ({ windowStart, rebasedIndex })`);
const msx30 = JSON.parse(fs.readFileSync(path.join(dataDir, "indices.json"), "utf-8")).MSX30;
for (const c of indexJson.companies) {
  const d = details[c.ticker];
  const { fullDates = [], prices = [] } = d.series || {};
  if (!fullDates.length) continue;
  for (const range of ["1m", "3m", "6m", "1y"]) {
    const bad = (what) => { throw new Error(`Publish check failed: ${c.ticker} ${range} chart ${what}.`); };
    const from = windowStart(d, range);
    if (!(from >= 0 && from < fullDates.length)) bad("shows no trading day");
    const r = d.returns[range];
    if (r.baseDate && r.baseDate >= fullDates[0] && (fullDates[from] !== r.baseDate || Math.abs((prices.at(-1) / prices[from] - 1) * 100 - r.pct) > 0.15)) bad("does not match the return shown below it");
    const days = fullDates.slice(from);
    const x = rebasedIndex(days, prices.slice(from), msx30);
    if (x.reason) {
      if (days.length > 1 && days[0] >= msx30.dates[0] && days[0] < msx30.dates.at(-1)) bad("has no MSX 30 line although closes exist");
      continue;
    }
    if (Math.abs(x.values[0] - prices[from]) > 1e-9) bad("starts the MSX 30 away from the share price");
    if (days.some((day, i) => x.levels[i] == null && day <= msx30.dates.at(-1))) bad("has a gap in the MSX 30 line");
    const at = days.indexOf(x.endDate), change = msx30.values[msx30.dates.indexOf(x.endDate)] / msx30.values[msx30.dates.indexOf(days[0])];
    if (Math.abs(x.values[at] / prices[from] - change) > 1e-9 || Math.abs(x.pct - (change - 1) * 100) > 1e-6) bad("shows an MSX 30 change that differs from the official closes");
  }
}

const cmp = vm.runInNewContext(`${compareBlock}; ({ COMPARE_ROWS, compareFigure, withSectorFigures, yearOrder })`);
let comparedCount = 0;
for (const c of indexJson.companies) {
  const raw = details[c.ticker];
  const sc = c.screener || {};
  const cardVal = (prefix) => parseCardNum((raw.valuation || []).find((m) => m.label.startsWith(prefix))?.value);
  const stat = (key, ...order) => {
    const v = (raw.statements?.keyStats || []).find((r) => r.key === key)?.values || {};
    return cmp.yearOrder(order, raw.statements?.periods || []).map((p) => v[p]).find((x) => x != null) ?? null;
  };
  const annualFirst = ["FY2025", "Q26_CUR", "FY2024", "FY2023"];
  const filed = (key) => sectorFigures.banks[c.ticker]?.[key]?.Q26_CUR?.value ?? sectorFigures.banks[c.ticker]?.[key]?.FY2025?.value ?? null;
  const live = !raw.dormant && raw.price > 0;
  // Finance companies: leverage and loan stages worked out again from the balance sheet and the filed stage amounts
  const lastKey = raw.statements?.periods?.at(-1)?.key;
  const held = (key) => (raw.statements?.balanceSheet || []).find((r) => r.key === key)?.values?.[lastKey] ?? null;
  const isFinance = raw.sector === "Financials • Finance";
  const stage = isFinance ? sectorFigures.finance?.[c.ticker]?.stages?.[lastKey] : null;
  const stageShare = (n) => (stage ? (stage[`stage${n}`] / stage.total) * 100 : null);
  if (isFinance && (!stage || !(held("totalEquity") > 0))) throw new Error(`Publish check failed: ${c.ticker} has no loan stages or equity for ${lastKey}.`);
  const pageValue = {
    leverage: isFinance ? held("liabilities") / held("totalEquity") : null, stage1: stageShare(1), stage2: stageShare(2), stage3: stageShare(3),
    price: live ? raw.price : null, mcap: live ? raw.marketCapOmr : null, pe: cardVal("P/E Ratio"), roe: cardVal("Return on Equity"),
    divYield: cardVal("Cash Dividend Yield"), evEbitda: cardVal("EV / EBITDA"), pb: sc.pb ?? null,
    revGrowth: sc.revGrowthPct ?? stat("opincGrowth", "FY2025") ?? stat("finIncGrowth", "FY2025"), npGrowth: sc.npGrowthPct ?? null,
    return1y: raw.returns?.["1y"]?.pct ?? null, loansGrowth: stat("loansGrowth", "FY2025"), depGrowth: stat("depGrowth", "FY2025"),
    ldr: cardVal("Loan-to-Deposit"), cir: stat("cir", "FY2025"), car: filed("car"), npl: filed("npl"),
    ebitdaMargin: stat("ebitdaMargin", ...annualFirst), netDebtToEbitda: stat("netDebtToEbitda", ...annualFirst), intCov: stat("intCov", ...annualFirst),
  };
  const screenerValue = { pe: sc.pe, roe: sc.roePct, evEbitda: sc.evToEbitda, divYield: sc.divYieldPct || null };
  const merged = cmp.withSectorFigures(structuredClone(raw), sectorFigures);
  for (const { key } of cmp.COMPARE_ROWS) {
    const f = cmp.compareFigure(merged, key);
    const bad = (why) => { throw new Error(`Publish check failed: comparison ${c.ticker} ${key}: ${why}.`); };
    if (key === "contract") {
      if (f.period ? f.text !== sectorFigures.contracts[c.ticker].value : !f.reason) bad("differs from the sourced contract date");
      continue;
    }
    if (key in screenerValue && f.text !== "—") {
      const s = screenerValue[key] ?? null;
      if ((s == null) !== (f.value == null) || (s != null && Math.abs(s - f.value) > 0.0501)) bad(`shows ${f.text} but the screener has ${s}`);
    }
    if (f.value == null) {
      if (!f.reason) bad("empty without a reason");
      if (f.text !== "—" && pageValue[key] != null) bad(`N/A although the company page shows ${pageValue[key]}`);
      continue;
    }
    if (!f.period) bad("has no period");
    if (pageValue[key] == null || Math.abs(f.value - pageValue[key]) > (key === "pb" ? 0.0501 : 1e-9)) bad(`shows ${f.value} but the company page has ${pageValue[key]}`);
    comparedCount += 1;
  }
}
if (comparedCount < 700) throw new Error(`Publish check failed: only ${comparedCount} comparison figures could be checked.`);

// Audited years: every added year is on its page with its own filing, and no page is older than a filing known to the site
const yearStore = JSON.parse(fs.readFileSync(path.join(dataDir, "annual_years.json"), "utf-8"));
for (const c of indexJson.companies) {
  const st = details[c.ticker].statements || {};
  const bad = (why) => { throw new Error(`Publish check failed: ${c.ticker} audited years: ${why}.`); };
  const newest = [...(st.periods || [])].reverse().find((p) => !p.isYtd)?.key;
  for (const [period, e] of Object.entries(yearStore.companies[c.ticker]?.years || {})) {
    if (st.periodSources?.[period]?.url !== e.url) bad(`${period} does not use the filing in data/annual_years.json`);
    if (period > newest) bad(`the cards use ${newest}, but ${period} is audited`);
  }
  for (const p of st.periods || []) {
    if (p.isYtd && /_Yearly/.test(st.periodSources?.[p.key]?.url || "")) bad(`${p.label} comes from an annual report`);
  }
  for (const m of details[c.ticker].valuation || []) {
    const year = m.label.match(/\((FY\d{4})\)$/)?.[1];
    if (year && newest && year !== newest) bad(`the ${m.label} card is not for ${newest}`);
  }
}

// Bonds: closed ones are never listed as outstanding, and each says why it is closed
const bondStore = JSON.parse(fs.readFileSync(path.join(dataDir, "bond_updates.json"), "utf-8"));
const ownedBonds = JSON.parse(fs.readFileSync(path.join(dataDir, "statement_corrections.json"), "utf-8")).notOwnDebt || {};
for (const c of indexJson.companies) {
  const dp = details[c.ticker].debtProfile || {};
  const e = bondStore.companies[c.ticker] || {};
  const live = dp.bonds || [], past = dp.pastBonds || [];
  const bad = (why) => { throw new Error(`Publish check failed: bonds ${c.ticker}: ${why}.`); };
  for (const b of live) {
    if (b.outstandingOmr === 0 || e.closed?.[b.name]) bad(`${b.name} is closed but listed as outstanding`);
    const due = /20\d\d/.test(b.maturityDate || "") ? new Date(/^20\d\d$/.test(b.maturityDate) ? `${b.maturityDate}-12-31` : b.maturityDate) : null;
    const monthOnly = /^[A-Za-z]+ 20\d\d$/.test(b.maturityDate || "");
    if (due && !monthOnly && due < new Date(indexJson.generatedAt.slice(0, 10))) bad(`${b.name} matured on ${b.maturityDate} but is listed as outstanding`);
  }
  for (const b of [...live, ...past]) if (ownedBonds[c.ticker]?.includes(b.name)) bad(`${b.name} is an investment, not the company's debt`);
  for (const b of past) if (!b.closed?.status || !b.closed.date || !b.closed.note) bad(`${b.name} has no reason for being closed`);
  for (const name of Object.keys(e.closed || {})) if (!past.some((b) => b.name === name)) bad(`${name} is missing from the closed bonds`);
  for (const b of e.issued || []) if (![...live, ...past].some((x) => x.name === b.name)) bad(`${b.name} is missing`);
  // A ratio is left out with a reason when its base is very small, never cut down to a limit
  const k = dp.kpis || {};
  for (const [key, note] of [["debtToEbitda", "debtToEbitdaNote"], ["interestCoverage", "interestCoverageNote"]]) {
    if (k[key] != null && (Math.abs(k[key]) >= 200 || k[note])) bad(`${key} is ${k[key]}, which is a limit and not a result`);
    if ((c.screener?.[key] ?? null) !== (k[key] ?? null)) bad(`${key} differs between the page and the screener`);
  }
  if (Boolean(c.screener?.hasBonds) !== live.length > 0) bad("the screener's bond note does not match the page");
}

// Statement corrections: every corrected figure is shown, and the balance sheets add up
const fixStore = JSON.parse(fs.readFileSync(path.join(dataDir, "statement_corrections.json"), "utf-8"));
let correctedCount = 0;
for (const c of indexJson.companies) {
  const d = details[c.ticker];
  const st = d.statements || {};
  const bad = (why) => { throw new Error(`Publish check failed: statements ${c.ticker}: ${why}.`); };
  for (const [p, e] of Object.entries(fixStore.companies[c.ticker] || {})) {
    if (st.periodSources?.[p]?.url !== e.url) bad(`${p} was corrected for a filing that is no longer used`);
    for (const [name, fig] of Object.entries(e.figures)) {
      const [section, key] = name.split(".");
      const row = (st[section] || []).find((r) => r.key === key && r.values);
      const shown = row?.sources?.[p]?.adj ? row.sources[p].adj.filed : row?.values?.[p];
      if (shown !== fig.value) bad(`${name} ${p} is ${shown}, not the corrected ${fig.value}`);
      correctedCount += 1;
    }
  }
  const sheet = Object.fromEntries((st.balanceSheet || []).filter((r) => r.values).map((r) => [r.key, r.values]));
  const known = fixStore.differences[c.ticker] || {};
  for (const { key: p } of st.periods || []) {
    const g = (k) => sheet[k]?.[p] ?? null;
    const gap = g("assets") - g("liabilities") - g("totalEquity");
    if (!known.balance && Math.abs(gap) > Math.max(3000, 1e-5 * g("assets"))) bad(`${p} assets are not liabilities plus equity`);
    const income = (k) => (st.incomeStatement || []).find((r) => r.key === k && r.values)?.values[p] ?? null;
    const [result, revenue, cost] = ["insuranceServiceResult", "revenue", "insuranceServiceExp"].map(income);
    if (result != null && revenue != null && cost && Math.abs(result - revenue + Math.abs(cost)) <= 2) bad(`${p} insurance service result is before reinsurance`);
    if (sheet.netDebt && g("debt") != null && g("cash") != null && Math.abs(g("netDebt") - g("debt") + g("cash") + (g("bankNetted") ?? 0)) > 2) bad(`${p} net debt is not debt less cash`);
    // A filing may take a bank overdraft off cash: it is counted as debt, and cash before it is never below zero
    if (g("cash") != null && g("cash") + (g("bankNetted") ?? 0) < 0) bad(`${p} cash is below zero`);
    const off = fixStore.nettedBorrowing[c.ticker];
    if (off && (off[p]?.url !== st.periodSources?.[p]?.url || (off[p].value ?? null) !== g("bankNetted"))) bad(`${p} has no checked figure for bank borrowing taken off cash`);
    if (g("bankNetted") && Math.abs(g("cash") + g("bankNetted") - off[p].cash) > 2) bad(`${p} cash before bank borrowing is not the figure in the filing`);
  }
}

// Corporate actions: yearly dividends equal the DPS shown, nothing proposed is counted, and nothing is adjusted twice
const actionStore = JSON.parse(fs.readFileSync(path.join(dataDir, "corporate_actions.json"), "utf-8"));
let adjustedCount = 0;
for (const c of indexJson.companies) {
  const d = details[c.ticker];
  const bad = (why) => { throw new Error(`Publish check failed: corporate actions ${c.ticker}: ${why}.`); };
  const acts = actionStore.companies[c.ticker] || [];
  const done = acts.filter((a) => ["Approved", "Paid", "Completed"].includes(a.status));
  const steps = done.filter((a) => a.factor).map((a) => ({ ...a, recordDate: a.recordDate || a.effectiveDate })).filter((a) => a.recordDate);
  if (JSON.stringify(d.corporateActions || []) !== JSON.stringify(acts)) bad("the company page differs from data/corporate_actions.json");
  const byYear = {};
  for (const a of done.filter((x) => x.type === "cash")) {
    const f = steps.filter((s) => a.recordDate && s.recordDate >= a.recordDate).reduce((m, s) => m * s.factor, 1);
    byYear[a.fy] = (byYear[a.fy] || 0) + a.cash / f;
  }
  for (const y of d.dividendHistory || []) {
    if (Math.abs((byYear[y.fy] || 0) - y.adjusted) > 6e-5) bad(`${y.fy} dividends add up to ${byYear[y.fy]} but the chart shows ${y.adjusted}`);
  }
  const rows = ["incomeStatement", "balanceSheet"].flatMap((s) => d.statements?.[s] || []);
  for (const [p, v] of Object.entries(rows.find((r) => r.key === "dps")?.values || {})) {
    const y = byYear[d.statements.periods.find((x) => x.key === p)?.fiscalYear || (p === "Q26_CUR" ? "FY2026" : p)];
    if (y != null && Math.abs(y - (v ?? 0)) > 6e-5) bad(`${p} dividends add up to ${y} but DPS shows ${v}`);
  }
  for (const r of rows.filter((x) => ["eps", "epsCont", "epsDiluted", "nav"].includes(x.key))) {
    for (const [p, src] of Object.entries(r.sources || {})) {
      if (!src?.adj) continue;
      const products = steps.slice().sort((a, b) => (a.recordDate < b.recordDate ? 1 : -1)).reduce((m, s) => [...m, m[m.length - 1] * s.factor], [1]);
      if (!products.some((f) => Math.abs(f - src.adj.factor) < 1e-4)) bad(`${r.key} ${p} uses a factor that its bonus issues and splits do not give`);
      if (Math.abs(src.adj.filed / src.adj.factor - r.values[p]) > 6e-5) bad(`${r.key} ${p} is not the filed figure adjusted once`);
      adjustedCount += 1;
    }
  }
}
for (const [tk, periods] of Object.entries(actionStore.epsCorrections)) {
  const eps = details[tk].statements.incomeStatement.find((r) => r.key === "eps");
  for (const [p, c] of Object.entries(periods)) {
    const src = eps.sources[p] || {};
    if (src.url !== c.url || src.f !== c.why || Math.abs((src.adj?.filed ?? eps.values[p]) - c.value) > 1e-9) throw new Error(`Publish check failed: ${tk} EPS ${p} is not the corrected figure ${c.value}.`);
  }
}
for (const c of indexJson.companies) {
  if ("pe" in c && c.pe !== (c.screener?.pe ?? null)) throw new Error(`Publish check failed: ${c.ticker} P/E is ${c.pe} in index.json but ${c.screener?.pe} in its screener block.`);
  const card = (details[c.ticker].valuation || []).find((x) => x.label.startsWith("P/E Ratio"));
  const shown = card?.sub?.match(/^EPS: OMR (-?[\d.]+)/), pe = parseFloat(card?.value);
  if (!shown || !Number.isFinite(pe)) continue;
  const fy = [...details[c.ticker].statements.periods].reverse().find((p) => !p.isYtd).key;
  const eps = details[c.ticker].statements.incomeStatement.find((r) => r.key === "eps").values[fy];
  if (Math.abs(Number(shown[1]) - eps) > 6e-4) throw new Error(`Publish check failed: ${c.ticker} P/E card shows EPS ${shown[1]} but the income statement shows ${eps}.`);
  if (Math.abs(c.price / eps - pe) > 0.006) throw new Error(`Publish check failed: ${c.ticker} P/E ${pe} is not price ÷ EPS ${eps}.`);
}
// Return on Equity: recalculated from the parts shown in the popup, and those parts traced to the filed figures
const profitStore = JSON.parse(fs.readFileSync(path.join(dataDir, "shareholder_profit.json"), "utf-8"));
let roeCount = 0;
for (const c of indexJson.companies) {
  const st = details[c.ticker].statements, row = (st?.keyStats || []).find((r) => r.key === "roe");
  if (!row) continue;
  const bad = (why) => { throw new Error(`Publish check failed: ${c.ticker} Return on Equity ${why}.`); };
  const val = (section, key, p) => st[section].find((r) => r.key === key && r.values)?.values[p];
  for (const { key: p, isYtd, annualizeFactor } of st.periods) {
    const v = row.values[p], src = row.sources?.[p] || {}, e = profitStore.companies[c.ticker]?.[p];
    if (v == null) { if (!src.f) bad(`${p} is N/A without a reason`); continue; }
    const x = src.roe;
    if (!x) bad(`${p} has no figures behind it`);
    if (x.af !== (isYtd ? Number(annualizeFactor || 1) : 1)) bad(`${p} is annualised with the wrong factor`);
    if (Math.abs(((x.profit - x.deduct) * x.af / x.equity) * 100 - v) > 0.0501) bad(`${p} is ${v} but its figures do not give that`);
    if (e && e.url !== st.periodSources[p]?.url) bad(`${p} uses a filing that is no longer the source`);
    if (x.profit !== (e ? e.profit : val("incomeStatement", "netProfit", p)) || x.deduct !== (e?.deduct?.value ?? 0) || x.equity !== (e?.equity ?? val("balanceSheet", "equity", p))) bad(`${p} does not use the filed figures`);
    const eq = val("balanceSheet", "equity", p), total = val("balanceSheet", "totalEquity", p);
    if (!e && total != null && Math.abs(total - eq) > Math.max(2000, 0.002 * Math.abs(total))) bad(`${p} may include minority interests or perpetual bonds`);
    // EPS must leave out the interest on perpetual bonds that ROE deducts, unless its note was read (epsCorrections)
    const epsRow = st.incomeStatement.find((r) => r.key === "eps"), es = epsRow?.sources?.[p] || {}, interest = e?.deduct?.value;
    if (interest > 0.01 * Math.abs(e?.profit) && epsRow?.values[p] != null && !es.corrected) {
      const shares = e.avgShares || details[c.ticker].sharesOutRaw, v = e.avgShares ? es.adj?.filed ?? epsRow.values[p] : epsRow.values[p];
      if (Math.abs(v - e.profit / shares) < Math.abs(v - (e.profit - interest) / shares)) bad(`${p}: EPS still holds the interest on perpetual bonds that ROE deducts`);
    }
    roeCount += 1;
  }
  const annual = [...st.periods].reverse().find((p) => !p.isYtd)?.key;
  const card = details[c.ticker].valuation.find((x) => x.label.startsWith("Return on Equity"));
  if (!card || card.value === "Not meaningful") continue;
  const shown = card.value === "N/A" ? null : parseFloat(card.value);
  if (shown !== (row.values[annual] ?? null) || shown !== (c.screener.roePct ?? null)) bad(`differs between the card (${card.value}), the ratio table (${row.values[annual]}) and the screener (${c.screener.roePct})`);
}
// Dividend payout ratio: dividend per share over EPS, both as shown on the page, and the same in the dividend chart
let payoutCount = 0;
for (const c of indexJson.companies) {
  const d = details[c.ticker], row = (d.statements?.keyStats || []).find((r) => r.key === "payout");
  if (!row) continue;
  const bad = (why) => { throw new Error(`Publish check failed: ${c.ticker} payout ratio ${why}.`); };
  const line = (key, p) => (d.statements.incomeStatement.find((r) => r.key === key)?.values || {})[p];
  for (const { key: p } of d.statements.periods) {
    const v = row.values[p], src = row.sources?.[p] || {}, x = src.payout;
    if (v == null) { if (!src.f) bad(`${p} is N/A without a reason`); continue; }
    if (!x || Math.abs((x.dps / x.eps) * 100 - v) > 0.0501) bad(`${p} is ${v} but its figures do not give that`);
    if (Math.abs(x.dps - line("dps", p)) > 6e-5) bad(`${p} uses a dividend that the page does not show`);
    // The unrounded EPS may differ from the printed one by rounding only
    if (Math.abs(x.eps - line("eps", p)) > (x.exact ? (src.note ? 0.001 : 0.005) : 1e-6)) bad(`${p} uses an EPS that the page does not show`);
    payoutCount += 1;
  }
  for (const y of d.dividendHistory || []) if ((y.payout ?? null) !== (row.values[y.fy] ?? null)) bad(`${y.fy} differs between the dividend chart and the ratio table`);
}
if (payoutCount < 200) throw new Error(`Publish check failed: only ${payoutCount} payout ratios were found.`);

if (roeCount < 440) throw new Error(`Publish check failed: only ${roeCount} Return on Equity figures were found.`);

if (adjustedCount < 80) throw new Error(`Publish check failed: only ${adjustedCount} adjusted figures were found.`);

// Quarterly results: rebuilt here from the figures shown as sources, and tied to the company page's full years
const quarterlyDir = path.join(dataDir, "quarterly");
const quarterlyList = JSON.parse(fs.readFileSync(path.join(dataDir, "quarterly_list.json"), "utf-8"));
if (JSON.stringify(fs.readdirSync(quarterlyDir).filter((f) => f.endsWith(".json")).map((f) => f.slice(0, -5)).sort()) !== JSON.stringify(quarterlyList)) throw new Error("Publish check failed: quarterly_list.json does not match data/quarterly.");
for (const tk of quarterlyList) {
  const s = JSON.parse(fs.readFileSync(path.join(quarterlyDir, `${tk}.json`), "utf-8"));
  const bad = (why) => { throw new Error(`Publish check failed: ${tk} quarterly results: ${why}.`); };
  const tol = 2 * Math.max(...Object.values(s.files).map((f) => f.unit));
  const near = (a, b, t = tol) => Math.abs(a - b) <= t;
  if (s.quarters.length !== 8) bad("eight quarters are expected");
  if (Boolean(s.rows.ebitda) === Boolean(s.bank || s.layout?.noEbitda)) bad("EBITDA is shown without an operating profit line, or missing without a reason");
  if (s.layout?.name === "takaful" && Object.values(s.filed.revenue).some((x) => Object.values(x).some((y) => !y.line.includes("shareholders")))) bad("revenue includes money of the policyholders");
  const changed = (metric, filing) => s.changes.filter((c) => c.metrics.includes(metric)).map((c) => { const n = (k) => Number(k.slice(0, 4)) * 4 + ["Q1", "Q2", "Q3", "FY"].indexOf(k.slice(5)); return n(filing) >= n(c.from); }).join();
  const filedPart = (metric, p) => {
    if (!s.files[p.filing]?.url.startsWith("https://www.msx.om/MSMDOCS/FinancialReports/") || !p.line || !p.page) bad(`${metric} ${p.period} has no filing, line or page`);
    if (!Object.values(s.filed[metric][p.period]).some((x) => x.filing === p.filing && x.v === p.v)) bad(`${metric} ${p.period} differs from the filed figure`);
  };
  const dropped = (metric, p) => (s.unusable || []).some((u) => u.period === p.period && u.metrics.includes(metric) && (!u.slot || s.filed[metric][p.period][u.slot]?.filing === p.filing));
  const value = (metric, q, x) => {
    x.parts.forEach((p) => filedPart(metric, p));
    if (x.parts.some((p) => dropped(metric, p))) bad(`${metric} ${q} uses a filed figure that is known to be wrong`);
    if (x.parts.length === 1) { if (x.basis !== "Reported" || x.parts[0].period !== q || x.v !== x.parts[0].v) bad(`${metric} ${q} is not the reported quarter`); return; }
    const half = q.endsWith("Q3") && x.parts[0].period.endsWith("6M"); // a company that moved its year-end: April to September less April to June
    const want = (half ? ["6M", "Q2"] : { Q1: ["H1", "Q2"], Q2: ["H1", "Q1"], Q3: ["9M", "H1"], Q4: ["FY", "9M"] }[q.slice(5)]).map((e) => `${q.slice(0, 4)}-${e}`);
    if (x.basis !== "Calculated" || x.parts.map((p) => p.period).join() !== want.join() || !near(x.v, x.parts[0].v - x.parts[1].v, 0.01)) bad(`${metric} ${q} is not ${want.join(" - ")}`);
    if (changed(metric, x.parts[0].filing) !== changed(metric, x.parts[1].filing)) bad(`${metric} ${q} subtracts figures from before and after an accounting change`);
  };
  for (const [metric, row] of Object.entries(s.rows)) {
    for (const q of s.quarters) {
      const x = row[q];
      // The page draws a change for every one of these cells, so an N/A quarter needs one too
      if (["revenue", "ebitda", "netProfit", "attributable"].includes(metric) && !(x.qoq && x.yoy)) bad(`${metric} ${q} has no change on the previous quarter or year`);
      if (x.v == null) {
        if (!x.reason || ["qoq", "yoy"].some((g) => x[g] && !x[g].reason)) bad(`${metric} ${q} is N/A without a reason`);
        continue;
      }
      if (metric === "eps") { if (!near(x.v, (s.rows.attributable[q].v - x.bondInterest) / x.shares, 6e-6)) bad(`EPS ${q} is wrong`); continue; }
      if (metric.endsWith("Margin")) { if (!near(x.v, (s.rows[metric === "netMargin" ? "netProfit" : "ebitda"][q].v / s.rows.revenue[q].v) * 100, 0.051)) bad(`${metric} ${q} is wrong`); continue; }
      if (metric === "ebitda") { value("opProfit", q, x.parts[0]); value("da", q, x.parts[1]); if (!near(x.v, x.parts[0].v + x.parts[1].v, 0.01)) bad(`EBITDA ${q} is wrong`); }
      else value(metric, q, x);
      for (const g of ["qoq", "yoy"]) {
        if (!x[g]) continue;
        if (x[g].pct == null ? !x[g].reason : !near(x[g].pct, (x.v / x[g].base - 1) * 100, 0.051)) bad(`${metric} ${q} change is wrong or has no reason`);
      }
    }
  }
  // Real months and financial-year names, for companies whose year does not end in December
  const ends = Object.entries(actionStore.periodEnds[tk] || {}).filter(([p]) => /^FY202[4-9]$/.test(p));
  if ((ends.length > 0 || tk === "OEIO") !== Boolean(s.names)) bad("names of the quarters are missing or not needed");
  for (const q of s.names ? s.quarters : []) {
    if (!/^[A-Z][a-z]{2}( \d{4})?–[A-Z][a-z]{2} \d{4}$/.test(s.names[q]?.[0]) || !/^(Q[1-4] FY\d{4}|Change of year-end)$/.test(s.names[q][1])) bad(`${q} has no readable name`);
  }
  for (const [p, day] of ends) {
    const last = s.names[`${p.slice(2)}-Q4`]?.[0];
    const month = new Date(`${day}T00:00:00Z`).toLocaleDateString("en-US", { month: "short", year: "numeric", timeZone: "UTC" });
    if (last && !last.endsWith(`–${month}`)) bad(`${p} ends in ${month}, but its fourth quarter is ${last}`);
  }
  // Each complete year equals the full year on the company page, or the stated gap
  const st = details[tk].statements;
  for (const [metric, keys] of [["revenue", s.layout?.page || ["revenue", "opInc"]], ["netProfit", ["netProfit"]]]) {
    const line = st.incomeStatement.find((r) => keys.includes(r.key));
    if (!line) bad(`${metric} has no matching row on the company page`);
    for (const p of st.periods.filter((x) => x.label.startsWith("FY"))) {
      const qs = [1, 2, 3, 4].map((n) => s.rows[metric][`${p.label.slice(2)}-Q${n}`]);
      if (qs.some((x) => !x || x.v == null)) continue;
      const diff = qs.reduce((t, x) => t + x.v, 0) - line.values[p.key];
      const gap = s.gaps.find((g) => g.metric === metric && g.period === `${p.label.slice(2)}-FY`);
      if (!near(diff, 0) && !(gap?.reason && near(diff, gap.diff))) bad(`${metric}: four quarters differ from ${p.label} on the company page by ${Math.round(diff)}`);
    }
  }
}

// Market home page: every figure is recalculated here from the company pages. A delayed version only has to say so
const market = JSON.parse(fs.readFileSync(path.join(dataDir, "market.json"), "utf-8"));
if (market.delayed) {
  if (!market.delayedReason) throw new Error("Publish check failed: market home page is delayed without a reason.");
  console.warn(`Note: market home page is delayed: ${market.delayedReason}.`);
} else {
  const bad = (why) => { throw new Error(`Publish check failed: market home page: ${why}.`); };
  const active = indexJson.companies.filter((c) => c.securityType === "ordinary" && !details[c.ticker].dormant && c.price > 0);
  const day = active.map((c) => details[c.ticker].priceDate.slice(0, 10)).sort().at(-1);
  if (market.date !== day || market.index.date !== day) bad(`dates differ (prices ${day}, page ${market.date}, MSX 30 ${market.index.date})`);
  const traded = active.filter((c) => details[c.ticker].priceDate.slice(0, 10) === day && details[c.ticker].volumeRaw > 0);
  const inPlay = new Set(traded.map((c) => c.ticker));
  for (const list of ["gainers", "losers", "mostTraded", "highs", "lows"]) {
    for (const r of market[list]) {
      const d = details[r.ticker];
      if (!inPlay.has(r.ticker)) bad(`${r.ticker} in ${list} is dormant, not an ordinary share or did not trade`);
      if (r.price !== d.price || r.changePct !== d.dayChangePct || r.turnoverOmr !== d.turnoverOmr) bad(`${r.ticker} in ${list} differs from its company page`);
      if (["gainers", "losers"].includes(list) && r.turnoverOmr < market.minTurnoverOmr) bad(`${r.ticker} is below the minimum turnover`);
      if (list === "highs" && r.price < d.high52w) bad(`${r.ticker} is not at its 52-week high`);
      if (list === "lows" && r.price > d.low52w) bad(`${r.ticker} is not at its 52-week low`);
    }
  }
  const moved = traded.filter((c) => details[c.ticker].turnoverOmr >= market.minTurnoverOmr).map((c) => c.dayChangePct).sort((a, b) => b - a);
  const same = (rows, want) => JSON.stringify(rows.map((r) => r.changePct)) === JSON.stringify(want);
  if (!same(market.gainers, moved.filter((x) => x > 0).slice(0, 5)) || !same(market.losers, moved.filter((x) => x < 0).reverse().slice(0, 5))) bad("a larger mover is missing");
  for (const s of market.sectors) {
    let now = 0, before = 0;
    for (const c of active.filter((x) => x.sectorGroup === s.name && x.marketCapOmr)) {
      const prev = details[c.ticker].prevClose;
      now += c.marketCapOmr;
      before += inPlay.has(c.ticker) && prev ? (c.marketCapOmr * prev) / c.price : c.marketCapOmr;
    }
    if (Math.abs((now / before - 1) * 100 - s.changePct) > 0.011) bad(`${s.name} sector change is wrong`);
  }
  const ix = market.index;
  if (Math.abs((ix.change / (ix.level - ix.change)) * 100 - ix.changePct) > 0.011) bad("MSX 30 level, change and percentage do not agree");
  if (market.disclosures.length !== 10 || market.disclosures.some((n) => !details[n.ticker] || !n.url.startsWith("https://www.msx.om/"))) bad("disclosures are incomplete");
}

// IPO tracker: sourced terms, amounts that add up, and returns recalculated here from the stored closes
const ipoStore = JSON.parse(fs.readFileSync(path.join(dataDir, "ipos.json"), "utf-8"));
const indexHistory = JSON.parse(fs.readFileSync(path.join(dataDir, "indices.json"), "utf-8"));
if (ipoStore.ipos.length < 9) throw new Error(`Publish check failed: only ${ipoStore.ipos.length} IPOs (expected at least 9).`);
for (const o of ipoStore.ipos) {
  const bad = (why) => { throw new Error(`Publish check failed: IPO ${o.ticker}: ${why}.`); };
  const f = o.facts;
  for (const [name, doc] of Object.entries(o.docs)) {
    if (/^https:\/\/www\.msx\.om\/MSM/i.test(doc.url)) continue;
    if (!/^https:\/\/(fsa\.gov\.om\/|oqep\.om\/files\/|assets\.oq\.com\/-\/media\/oq\/files\/)/.test(doc.url)) bad(`${doc.label} is not from an approved source`);
    if (Object.entries(f).some(([k, x]) => !["subscription", "amountRaised"].includes(k) && x.doc === name)) bad(`${doc.label} may only be the source of the subscription level or amount raised`);
  }
  for (const [k, x] of Object.entries(f)) {
    if (x.value == null ? !x.reason : x.basis === "Reported" ? !(o.docs[x.doc] && x.page) : !x.formula) bad(`${k} has no source, formula or reason`);
    if ((x.also || []).some((n) => !o.docs[n])) bad(`${k} names a second source that is not listed`);
  }
  if (f.amountRaised.gross != null) {
    const full = f.offerPrice.value * f.sharesOffered.value, least = f.retailPrice.value * f.sharesOffered.value, raised = f.amountRaised.value;
    if (f.amountRaised.basis !== "Reported" || o.tranches || Math.abs(f.amountRaised.gross - full) > 1 || !(raised > least && raised < full)) bad("stated amount raised does not fit the offer prices");
  } else if (f.amountRaised.value != null) {
    const sum = o.tranches ? o.tranches.reduce((m, g) => m + g.shares * g.price, 0) : f.offerPrice.value * f.sharesOffered.value;
    if (Math.abs(sum - f.amountRaised.value) > 1) bad("offer price x shares offered does not equal the amount raised");
  }
  const acts = o.actions || actionStore.companies[o.ticker] || [];
  const steps = acts.filter((a) => a.factor && ["Approved", "Paid", "Completed"].includes(a.status)).map((a) => ({ day: a.recordDate || a.effectiveDate, factor: a.factor })).filter((a) => a.day >= o.listingDate);
  const since = (day) => steps.filter((s) => s.day >= day).reduce((m, s) => m * s.factor, 1);
  for (const [k, r] of Object.entries(o.results)) {
    const c = o.closes[k];
    if (c.close == null) {
      if (r.price.pct != null || !r.price.reason) bad(`${k} shows a return without a close`);
      continue;
    }
    if (c.date > c.target || c.target > ipoStore.asOf) bad(`${k} uses a close from after its date`);
    const now = c.close / since(c.date), paid = f.retailPrice.value / since("");
    if (Math.abs((now / paid - 1) * 100 - r.price.pct) > 0.011) bad(`${k} price return is wrong`);
    if (r.total.pct == null ? !r.total.reason : Math.abs(((now + r.total.dividends) / paid - 1) * 100 - r.total.pct) > 0.011) bad(`${k} return including dividends is wrong`);
    for (const [name, key] of [["MSX30", "msx30"], ["MSXTR", "msxtr"]]) {
      const x = r[key], h = indexHistory[name], at = (d) => h.values[h.dates.indexOf(d)];
      if (x.pct == null) { if (!x.reason) bad(`${k} ${name} has no reason`); continue; }
      if (x.startDate >= o.listingDate || x.endDate > r.date || Math.abs((at(x.endDate) / at(x.startDate) - 1) * 100 - x.pct) > 0.011) bad(`${k} ${name} return is wrong`);
    }
  }
  const page = details[o.ticker], last = o.results.latest;
  if (page && last.close && (page.series.fullDates.at(-1).slice(0, 10) !== last.date || Math.abs(page.series.prices.at(-1) - last.close) > 0.0006)) bad("latest close differs from the company page");
}

// Self-hosted vendor JS libraries and WOFF2 fonts
const vendorFiles = [
  {
    src: path.join(rootDir, "node_modules", "chart.js", "dist", "chart.umd.js"),
    dest: path.join(vendorDir, "chart.umd.js"),
    label: "Chart.js UMD bundle",
  },
  {
    src: path.join(rootDir, "node_modules", "lucide", "dist", "umd", "lucide.min.js"),
    dest: path.join(vendorDir, "lucide.min.js"),
    label: "Lucide Icons UMD bundle",
  },
  {
    src: path.join(rootDir, "node_modules", "jspdf", "dist", "jspdf.umd.min.js"),
    dest: path.join(vendorDir, "jspdf.umd.min.js"),
    label: "jsPDF UMD bundle",
  },
];

const fontFiles = [
  ["@fontsource/inter", "inter-latin-300-normal.woff2"],
  ["@fontsource/inter", "inter-latin-400-normal.woff2"],
  ["@fontsource/inter", "inter-latin-500-normal.woff2"],
  ["@fontsource/inter", "inter-latin-600-normal.woff2"],
  ["@fontsource/inter", "inter-latin-700-normal.woff2"],
  ["@fontsource/jetbrains-mono", "jetbrains-mono-latin-400-normal.woff2"],
  ["@fontsource/jetbrains-mono", "jetbrains-mono-latin-500-normal.woff2"],
  ["@fontsource/jetbrains-mono", "jetbrains-mono-latin-600-normal.woff2"],
];

// Ensure pinned build dependencies are installed (supports CI pipelines that invoke `npm run build` directly)
const requiredNodeModuleFiles = [
  tailwindCli,
  ...vendorFiles.map((v) => v.src),
  ...fontFiles.map(([pkg, file]) => path.join(rootDir, "node_modules", ...pkg.split("/"), "files", file)),
];
if (requiredNodeModuleFiles.some((p) => !fs.existsSync(p))) {
  console.log("Installing self-hosted frontend build dependencies via npm install...");
  const npmCmd = process.platform === "win32" ? "npm.cmd" : "npm";
  execFileSync(npmCmd, ["install", "--no-audit", "--no-fund"], {
    cwd: rootDir,
    stdio: "inherit",
    shell: process.platform === "win32",
  });
}

if (!fs.existsSync(tailwindCli)) {
  throw new Error('Missing tailwindcss CLI in node_modules after npm install.');
}

// Compile self-hosted minified Tailwind CSS
const tailwindOutput = path.join(assetsDir, "tailwind.css");
execFileSync(
  process.execPath,
  [tailwindCli, "-c", tailwindConfig, "-i", stylesInput, "-o", tailwindOutput, "--minify"],
  { cwd: rootDir, stdio: "inherit" }
);
const cssBytes = fs.statSync(tailwindOutput).size;
if (cssBytes <= 0) throw new Error("Compiled dist/assets/tailwind.css is empty");

let vendorBytes = 0;
for (const v of vendorFiles) {
  vendorBytes += copyRequiredFile(v.src, v.dest, v.label);
}

let fontBytes = 0;
for (const [pkg, file] of fontFiles) {
  const src = path.join(rootDir, "node_modules", ...pkg.split("/"), "files", file);
  const dest = path.join(fontsDir, file);
  fontBytes += copyRequiredFile(src, dest, `font ${file}`);
}

// Copy pure static assets (filings link directly to msx.om; only the site's own reports are bundled)
fs.copyFileSync(indexHtml, path.join(distDir, "index.html"));
copyRecursive(dataDir, path.join(distDir, "data"));
for (const [, file] of fs.readFileSync(indexHtml, "utf-8").matchAll(/href="\.\/reports\/([^"]+)"/g)) {
  const src = path.join(rootDir, "reports", file);
  if (!fs.existsSync(src) || fs.readFileSync(src).subarray(0, 5).toString() !== "%PDF-") {
    throw new Error(`Publish check failed: the page links to reports/${file}, which is missing or not a PDF`);
  }
  fs.mkdirSync(path.join(distDir, "reports"), { recursive: true });
  copyRequiredFile(src, path.join(distDir, "reports", file), `report ${file}`);
}

// Cloudflare Pages static headers
const headersContent = `/*
  X-Content-Type-Options: nosniff
  Referrer-Policy: strict-origin-when-cross-origin

/assets/*
  Cache-Control: public, max-age=3600

/assets/fonts/*
  Cache-Control: public, max-age=31536000, immutable

/data/*
  Cache-Control: public, max-age=300
  Content-Type: application/json; charset=utf-8
`;
fs.writeFileSync(path.join(distDir, "_headers"), headersContent, "utf-8");

console.log(
  `Built static Cloudflare Pages bundle -> dist/ (` +
  `${indexJson.companies.length} MSX companies verified, ` +
  `CSS ${(cssBytes / 1024).toFixed(1)} KB, ` +
  `JS ${(vendorBytes / 1024).toFixed(1)} KB, ` +
  `fonts ${(fontBytes / 1024).toFixed(1)} KB, ` +
  `0 third-party CSS/JS CDN dependencies).`
);
