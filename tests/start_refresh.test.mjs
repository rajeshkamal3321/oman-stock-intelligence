// The Cloudflare Worker must start the refresh once per trading day and never hide a refusal from GitHub.
import assert from "node:assert/strict";
import fs from "node:fs";
import test from "node:test";

const read = (f) => fs.readFileSync(new URL(`../${f}`, import.meta.url), "utf-8");
const source = read("workers/start-refresh/index.js");
const { startRefresh } = await import(`data:text/javascript,${encodeURIComponent(source)}`);
const NOW = Date.UTC(2020, 0, 5, 11, 45); // a Sunday, 15:45 in Oman

async function run(runs, { status = 200, token = "test", now = NOW } = {}) {
  const calls = [];
  const real = globalThis.fetch;
  globalThis.fetch = async (url, init) => {
    calls.push({ url, method: init.method || "GET", body: init.body });
    return { ok: status < 300, status, json: async () => ({ workflow_runs: runs }) };
  };
  try {
    return { result: await startRefresh(now, token), calls };
  } finally {
    globalThis.fetch = real;
  }
}

test("starts the refresh on main when none has run since the close", async () => {
  const { result, calls } = await run([{ created_at: "2020-01-04T17:00:00Z", status: "completed", conclusion: "success" }]);
  assert.equal(result, "Refresh started");
  assert.equal(calls[1].method, "POST");
  assert.match(calls[1].url, /daily-price-refresh\.yml\/dispatches$/);
  assert.deepEqual(JSON.parse(calls[1].body), { ref: "main" });
});

test("does not start a second refresh", async () => {
  for (const r of [{ status: "queued", conclusion: null }, { status: "in_progress", conclusion: null }, { status: "completed", conclusion: "success" }]) {
    const { calls } = await run([{ created_at: "2020-01-05T11:45:03Z", ...r }], { now: NOW + 15 * 60 * 1000 });
    assert.equal(calls.length, 1);
  }
});

test("tries again after a failed refresh", async () => {
  const { result } = await run([{ created_at: "2020-01-05T11:45:03Z", status: "completed", conclusion: "failure" }], { now: NOW + 15 * 60 * 1000 });
  assert.equal(result, "Refresh started");
});

test("a refused or missing token is an error, without the token in it", async () => {
  await assert.rejects(run([], { status: 401, token: "do-not-show" }), (e) => /401/.test(e.message) && !e.message.includes("do-not-show"));
  await assert.rejects(run([], { token: "" }), /missing/);
});

test("runs at the same time as GitHub's own schedule, and only by schedule", () => {
  const config = read("workers/start-refresh/wrangler.toml");
  assert.match(config, /crons = \["45 11 \* \* sun-thu", "0 12 \* \* sun-thu"\]/);
  assert.match(config, /workers_dev = false/);
  assert.match(read(".github/workflows/daily-price-refresh.yml"), /cron: "45 11 \* \* 0-4"[\s\S]*workflow_dispatch:/);
  assert.ok(!/\bfetch\s*\(\s*request/.test(source));
});
