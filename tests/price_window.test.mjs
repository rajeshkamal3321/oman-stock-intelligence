// The price chart must start each period on the return's own starting day, and the MSX 30 line at the share price of that day.
import assert from "node:assert/strict";
import fs from "node:fs";
import test from "node:test";
import vm from "node:vm";

const html = fs.readFileSync(new URL("../index.html", import.meta.url), "utf-8");
const block = html.match(/\/\/ price-window:start[^\n]*\n([\s\S]*?)\/\/ price-window:end/)[1];
const { windowStart, rebasedIndex } = vm.runInNewContext(`${block}; ({ windowStart, rebasedIndex })`);
const fullDates = ["2020-01-10", "2020-02-20", "2020-03-02", "2020-03-31"];
const company = (returns = {}) => ({ series: { fullDates }, returns });
const index = { dates: ["2020-01-10", "2020-02-20", "2020-03-02"], values: [1000, 1100, 900] };

test("a period starts on the day its return is measured from", () => {
  assert.equal(windowStart(company({ "1m": { baseDate: "2020-02-20" } }), "1m"), 1);
  assert.equal(windowStart(company({ "1y": { baseDate: "2019-03-31" } }), "1y"), 0);
});

test("without a return the period uses calendar dates, not a number of trades", () => {
  assert.equal(windowStart(company(), "1m"), 2); // 31 March less one month is 29 February
  assert.equal(windowStart(company(), "3m"), 0);
  assert.equal(windowStart(company(), "1y"), 0);
});

test("the index starts at the share price and keeps its own change", () => {
  const x = rebasedIndex(fullDates.slice(0, 3), [0.5, 0.6, 0.7], index);
  assert.deepEqual([...x.values].map((v) => Number(v.toFixed(6))), [0.5, 0.55, 0.45]);
  assert.equal(Number(x.pct.toFixed(6)), -10);
});

test("an index that is a day behind stops there and says so", () => {
  const x = rebasedIndex(fullDates, [0.5, 0.6, 0.7, 0.8], index);
  assert.equal(x.values[3], null);
  assert.equal(x.endDate, "2020-03-02");
});

test("without index closes there is a reason and no line", () => {
  for (const x of [rebasedIndex(["2010-01-01", "2010-01-02"], [1, 1], index), rebasedIndex(["2020-01-10"], [1], index)]) {
    assert.ok(x.reason);
    assert.equal(x.values, undefined);
  }
});
