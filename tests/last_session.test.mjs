// The price box must show the change and volume of the day the share last traded, never the zeros of a day without trades.
import assert from "node:assert/strict";
import fs from "node:fs";
import test from "node:test";
import vm from "node:vm";

const root = new URL("../", import.meta.url);
const read = (f) => fs.readFileSync(new URL(f, root), "utf-8");
const block = read("index.html").match(/\/\/ last-session:start[^\n]*\n([\s\S]*?)\/\/ last-session:end/)[1];
const lastSession = vm.runInNewContext(`${block}; lastSession`);
const series = { fullDates: ["2020-01-01", "2020-01-02"], prices: [0.2, 0.19], volumes: [500, 700] };
const quiet = { price: 0.19, prevClose: 0.19, dayChange: 0, dayChangePct: 0, volumeRaw: 0, series };

test("a share without trades today shows its last trading day", () => {
  const s = lastSession(quiet, "2020-01-05");
  assert.deepEqual([s.date, s.volume, s.change, s.pct, s.prevDate, s.noTradesSince], ["2020-01-02", 700, -0.01, -5, "2020-01-01", true]);
});

test("a share that traded in the latest session uses the quote", () => {
  const s = lastSession({ ...quiet, price: 0.21, prevClose: 0.19, dayChange: 0.02, dayChangePct: 10.53, volumeRaw: 900 }, "2020-01-05");
  assert.deepEqual([s.date, s.volume, s.change, s.pct, s.noTradesSince], ["2020-01-05", 900, 0.02, 10.53, false]);
});

test("a quote reset before the market opens is not called a day without trades", () => {
  const s = lastSession(quiet, "2020-01-02");
  assert.equal(s.noTradesSince, false);
  assert.equal(s.volume, 700);
});

test("missing figures stay N/A with a reason", () => {
  const single = lastSession({ ...quiet, series: { fullDates: ["2020-01-02"], prices: [0.19], volumes: [0] } }, "2020-01-05");
  assert.deepEqual([single.change, single.volume], [null, null]);
  assert.ok(single.reason);
  const behind = lastSession({ ...quiet, price: 0.3 }, "2020-01-05");
  assert.deepEqual([behind.change, behind.volume], [null, null]);
  assert.ok(behind.reason);
  assert.equal(lastSession({ ...quiet, price: 0, dormant: true }, "2020-01-05"), null);
});

test("every share with a price has a last trading day or a reason", () => {
  const companies = JSON.parse(read("data/index.json")).companies;
  const day = companies.map((c) => c.lastTradeDate || "").sort().at(-1);
  for (const c of companies) {
    const d = JSON.parse(read(c.dataFile));
    if (d.dormant || !(d.price > 0)) continue;
    const s = lastSession(d, day);
    assert.ok(s && s.date <= day && (s.change != null || s.reason), c.ticker);
    if (!d.volumeRaw) assert.equal(s.date, d.priceDate, c.ticker);
  }
});
