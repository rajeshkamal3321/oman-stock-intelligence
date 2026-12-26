// Peer comparison: figures, medians, period warnings and peer suggestions.
import assert from "node:assert/strict";
import fs from "node:fs";
import test from "node:test";
import vm from "node:vm";

const root = new URL("../", import.meta.url);
const read = (f) => JSON.parse(fs.readFileSync(new URL(f, root), "utf-8"));
const html = fs.readFileSync(new URL("index.html", root), "utf-8");
const block = html.match(/\/\/ compare:start[^\n]*\n([\s\S]*?)\/\/ compare:end/)[1];
const m = vm.runInNewContext(`${block}; ({ COMPARE_ROWS, compareFigure, compareRow, suggestPeers, defaultPeers, parseCompareTickers, withSectorFigures, sectorKind })`);
const index = read("data/index.json").companies;
const figures = read("data/sector_figures.json");
const load = (t) => m.withSectorFigures(read(`data/${t}.json`), figures);
const fig = (t, key) => m.compareFigure(load(t), key);
const plain = (x) => JSON.parse(JSON.stringify(x));
const fake = (over) => ({ ticker: "TEST", sectorGroup: "Industrials", sector: "X", price: 1, priceDate: "2026-12-23", statements: { template: "corporate", periods: [{ key: "FY2025", label: "FY2025" }, { key: "Q26_CUR", label: "9M 2026", isYtd: true }], keyStats: [] }, valuation: [], ...over });
const withPe = (value) => fake({ valuation: [{ label: "P/E Ratio (FY2025)", value, sub: "EPS: OMR 0.1" }] });

test("every company gives a figure with a period, or a reason", () => {
  for (const c of index) {
    const d = load(c.ticker);
    for (const { key } of m.COMPARE_ROWS) {
      const f = m.compareFigure(d, key);
      assert.ok(f.value != null ? f.period : f.reason || f.period, `${c.ticker} ${key}`);
    }
  }
});

test("bank ratios come from the filings and link to them", () => {
  const f = fig("BKMB", "car");
  assert.deepEqual([f.text, f.period], ["18.27%", "9M 2026"]);
  const row = load("BKMB").statements.keyStats.find((r) => r.key === "car");
  assert.equal(row.values.FY2025, 19.66);
  assert.match(row.sources.Q26_CUR.url, /^https:\/\/www\.msx\.om\/.*2026_Q3/);
  assert.equal(fig("BKNZ", "npl").text, "5.6%");
  assert.equal(fig("BKMB", "revGrowth").note, "Operating income");
});

test("finance companies compare leverage and loan stages", () => {
  const all = index.filter((c) => c.sector === "Financials • Finance").map((c) => c.ticker);
  assert.deepEqual([...all].sort(), ["AOFS", "MFCI", "NFCI", "TFCI", "UFCI"]);
  for (const t of all) {
    const d = load(t), row = (k) => d.statements.keyStats.find((r) => r.key === k);
    assert.equal(m.sectorKind(d), "finance");
    const at = (key, p) => d.statements.balanceSheet.find((r) => r.key === key)?.values[p] ?? 0;
    for (const p of ["FY2024", "FY2025"]) {
      const sum = [1, 2, 3].reduce((x, n) => x + row(`stage${n}`).values[p], 0);
      assert.ok(Math.abs(sum - 100) < 1e-9, `${t} ${p}`);
      // Perpetual bonds count as equity, once
      const expected = at("liabilities", p) / (at("equity", p) + at("tier1Securities", p));
      assert.ok(Math.abs(row("leverage").values[p] - expected) < 1e-12, `${t} ${p}`);
    }
    assert.match(row("stage3").sources.FY2025.url, /^https:\/\/www\.msx\.om\/.*2025_Yearly/);
    // The company itself and all four others
    assert.deepEqual([t, ...m.defaultPeers(t, index)].sort(), [...all].sort());
  }
  const nfci = load("NFCI").statements.keyStats;
  assert.equal(nfci.find((r) => r.key === "leverage").values.FY2025.toFixed(2), "3.54");
  assert.equal(nfci.find((r) => r.key === "stage3").values.FY2025.toFixed(1), "12.1");
  assert.equal(fig("BKMB", "leverage").text, "—");
  assert.equal(m.defaultPeers("BKMB", index).length, 3);
});

test("a finance company without stages for a period says so", () => {
  const d = m.withSectorFigures(read("data/NFCI.json"), null);
  assert.ok(m.compareFigure(d, "leverage").value > 0);
  assert.equal(m.compareFigure(d, "stage1").value, null);
  assert.ok(m.compareFigure(d, "stage1").reason);
});

test("power contracts signed in 2026 are used, and a missing date says why", () => {
  assert.equal(fig("PHPC", "contract").text, "31 Mar 2044");
  assert.equal(fig("SUWP", "contract").text, "31 Mar 2043");
  assert.match(fig("BWPC", "contract").reason, /not the start or end date/);
});

test("median leaves out N/A and Not meaningful", () => {
  const row = m.compareRow([withPe("10.00x"), withPe("N/A"), withPe("Not meaningful"), withPe("30.00x"), withPe("14.00x")], "pe");
  assert.deepEqual([row.median, row.count], [14, 3]);
  assert.equal(m.compareRow([withPe("10.00x"), withPe("20.00x")], "pe").median, 15);
  assert.equal(m.compareRow([withPe("10.00x"), withPe("N/A")], "pe").median, null);
});

test("warns only when shown periods differ", () => {
  const stat = (values) => fake({ statements: { ...fake().statements, keyStats: [{ key: "ebitdaMargin", fmt: "pct", values }] } });
  const annual = stat({ FY2025: 10, Q26_CUR: 12 });
  const interim = stat({ FY2025: null, Q26_CUR: 20 });
  const none = stat({ FY2025: null, Q26_CUR: null });
  assert.equal(m.compareRow([annual, interim], "ebitdaMargin").periodsDiffer, true);
  assert.equal(m.compareRow([annual, annual, none], "ebitdaMargin").periodsDiffer, false);
});

test("suggested peers are active ordinary shares in the same sub-sector", () => {
  for (const c of index) {
    for (const p of m.suggestPeers(c.ticker, index)) {
      const d = read(p.dataFile);
      assert.ok(!d.dormant && d.price > 0 && p.securityType === "ordinary" && p.ticker !== c.ticker, `${c.ticker} -> ${p.ticker}`);
    }
  }
  const of = (t) => m.suggestPeers(t, index).map((c) => c.ticker);
  assert.equal(of("BKMB").length, 6);
  assert.ok(of("PHPC").includes("SUWP") && !of("PHPC").includes("KPCS"));
  assert.ok(of("LIVA").includes("DICS") && !of("LIVA").includes("ORIC"));
  assert.deepEqual(plain(of("OQGN")), []);
});

test("the address keeps two to five known, different companies", () => {
  const r = m.parseCompareTickers("bkmb, BKSB,BKMB,<b>,NBOB,BKDB,ABOB,OAB", index);
  assert.deepEqual(plain(r), { tickers: ["BKMB", "BKSB", "NBOB", "BKDB", "ABOB"], unknown: ["<B>"], dropped: ["OAB"] });
});

test("special cases stay out of the comparison figures", () => {
  assert.equal(fig("SHPS", "pe").text, "Not meaningful");
  // Read prices and trading dates from the data: they change with every refresh
  const dormant = index.map((c) => load(c.ticker)).filter((d) => d.dormant);
  assert.ok(dormant.length > 0);
  for (const d of dormant) assert.ok(m.compareFigure(d, "price").reason.includes(`last traded ${d.priceDate}`), d.ticker);
  const omif = index.find((c) => c.ticker === "OMIF").screener.evToEbitda;
  assert.ok(omif > 0);
  assert.equal(fig("OMIF", "evEbitda").value, omif);
  assert.equal(fig("BKMB", "evEbitda").text, "—");
  for (const tk of ["OFCI", "RCCI", "NMWI", "NAPI"]) { // their latest equity is negative
    const pb = fig(tk, "pb");
    assert.deepEqual([pb.text, pb.value], ["Not meaningful", null]);
    assert.match(pb.reason, /negative on the latest balance sheet/);
  }
});
