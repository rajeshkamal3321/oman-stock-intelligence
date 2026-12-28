// Every overview card must resolve to the right statement figure and period, and to Reported or Calculated.
import assert from "node:assert/strict";
import fs from "node:fs";
import test from "node:test";
import vm from "node:vm";

const root = new URL("../", import.meta.url);
const html = fs.readFileSync(new URL("index.html", root), "utf-8");
const block = html.match(/\/\/ card-basis:start[^\n]*\n([\s\S]*?)\/\/ card-basis:end/)[1];
const resolveCardBasis = vm.runInNewContext(`${block}; resolveCardBasis`);
const read = (f) => JSON.parse(fs.readFileSync(new URL(f, root), "utf-8"));
const companies = read("data/index.json").companies.map((c) => read(c.dataFile));
const card = (tk, prefix) => {
  const d = companies.find((c) => c.ticker === tk);
  return resolveCardBasis(d, d.valuation.find((m) => m.label.startsWith(prefix)));
};
const STATEMENT_CARD = /^(revenue|ebitda \(|net profit|operating|capex|free cash|net int|net loans|customer dep|total assets)/i;

test("statement cards show the figure and period they link to", () => {
  let checked = 0;
  for (const d of companies) {
    for (const m of d.valuation) {
      if (!STATEMENT_CARD.test(m.label) || m.value === "N/A") continue;
      const b = resolveCardBasis(d, m);
      const mt = m.value.match(/^(-?)OMR ([\d.,]+)([BMK]?)$/);
      assert.ok(mt, `${d.ticker} ${m.label}: ${m.value}`);
      const unit = { B: 1e9, M: 1e6, K: 1e3, "": 1 }[mt[3]];
      const shown = Number(mt[2].replace(/,/g, "")) * unit;
      const decimals = (mt[2].split(".")[1] || "").length;
      assert.ok(b.key && Math.abs(Math.abs(b.value) - shown) <= unit * 10 ** -decimals, `${d.ticker} ${m.label} ${m.value} vs ${b.key} ${b.period?.key} ${b.value}`);
      assert.ok(b.basis === "Reported" || b.basis === "Calculated", `${d.ticker} ${m.label} has no basis`);
      checked += 1;
    }
  }
  assert.ok(checked > 500, `only ${checked} cards checked`);
});

test("latest balance sheet cards use the interim filing, annual cards the annual filing", () => {
  for (const p of ["Net Loans", "Customer Deposits", "Total Assets"]) assert.equal(card("BKMB", p).period.key, "Q26_CUR", p);
  for (const p of ["Net Interest", "Operating Income", "Net Profit"]) assert.equal(card("BKMB", p).period.key, "FY2025", p);
});

test("reported and calculated figures are told apart", () => {
  assert.equal(card("BKMB", "Total Assets").basis, "Reported");
  assert.equal(card("BKMB", "Net Profit").basis, "Reported");
  assert.equal(card("BKMB", "Net Loans").basis, "Calculated"); // conventional + Islamic
  assert.equal(card("PHPC", "EBITDA").basis, "Calculated");
  assert.equal(card("PHPC", "Free Cash Flow").basis, "Calculated");
  assert.equal(card("BKMB", "P/E").basis, "Calculated");
});

test("calculated cards add up from the parts shown in the popup", () => {
  for (const d of companies) {
    for (const m of d.valuation) {
      const b = resolveCardBasis(d, m);
      if (b.basis !== "Calculated" || !b.parts || b.parts.some((v) => v == null)) continue;
      const total = b.sign === "−" ? b.parts[0] - b.parts[1] : b.parts[0] + b.parts[1];
      assert.ok(Math.abs(total - b.value) <= Math.max(2, 1e-6 * Math.abs(b.value)), `${d.ticker} ${m.label}: ${b.parts} -> ${total}, shown ${b.value}`);
    }
  }
});

test("OQGN CapEx shows the two filing lines it adds up", () => {
  const b = card("OQGN", "CapEx");
  assert.equal(b.basis, "Calculated");
  assert.deepEqual([...b.parts], [215322, 109205911]);
});

test("the MSX 30 line uses the official closes only", () => {
  // The old line was home-made. The chart may only read indices.json, and only rebasedIndex may turn it into a line
  assert.ok(!/benchmarkIndexed|toggle-benchmark/.test(html));
  assert.equal(html.match(/indices\.json/g).length, 1);
  assert.match(html, /fetch\("\.\/data\/indices\.json"\)[\s\S]{0,160}d\.MSX30/);
  assert.match(html, /w\.index = indexHistory \? rebasedIndex\(w\.dates, w\.prices, indexHistory\)/);
  assert.equal(html.match(/data: inCurrency\(index\.values\)/g).length, 2); // the page and the PDF
  const indices = JSON.parse(fs.readFileSync(new URL("../data/indices.json", import.meta.url), "utf-8"));
  const market = read("data/market.json").index;
  assert.deepEqual([market.basis, market.source], ["Reported", "https://www.msx.om/"]);
  assert.match(indices.source, /^https:\/\/www\.msx\.om\/performance-chart-data\.aspx/);
  for (const d of companies) assert.ok(!("benchmarkIndexed" in d.series), d.ticker);
});

test("a chosen company opens on its Overview, and the comparison stays open", () => {
  const select = html.match(/window\.selectCompany = function\(ticker\) \{([\s\S]*?)\n    \};/)[1];
  assert.ok(select.indexOf('switchTab("overview")') >= 0 && select.indexOf('switchTab("overview")') < select.indexOf("loadCompany(ticker)"));
  assert.match(html, /dataset\.cmpOpen\) \{[\s\S]{0,300}loadCompany\(t\)/);
});
