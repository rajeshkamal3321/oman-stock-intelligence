// Starts the "Daily MSX Price Refresh & Deploy" job on GitHub at 15:45 Oman time, because GitHub's own schedule can be hours late.
// GITHUB_TOKEN is a Cloudflare secret (fine-grained, this repository only, Actions: read and write). Never put it in a file.
const WORKFLOW = "https://api.github.com/repos/rajeshkamal3321/oman-stock-intelligence/actions/workflows/daily-price-refresh.yml";
const MARKET_CLOSED_MS = 15 * 60 * 1000; // a run from up to 15 minutes before the first start counts as today's

async function github(url, token, init = {}) {
  const r = await fetch(url, {
    ...init,
    headers: { Accept: "application/vnd.github+json", Authorization: `Bearer ${token}`, "User-Agent": "start-refresh", "X-GitHub-Api-Version": "2022-11-28" },
  });
  // The status is enough to find the cause: 401 = token expired or wrong, 403 or 404 = missing permission or repository
  if (!r.ok) throw new Error(`GitHub answered ${r.status}`);
  return r;
}

export async function startRefresh(now, token) {
  if (!token) throw new Error("The secret GITHUB_TOKEN is missing");
  const day = new Date(now);
  const since = new Date(Date.UTC(day.getUTCFullYear(), day.getUTCMonth(), day.getUTCDate(), 11, 45) - MARKET_CLOSED_MS);
  const { workflow_runs: runs } = await (await github(`${WORKFLOW}/runs?per_page=10`, token)).json();
  const today = runs.find((r) => new Date(r.created_at) >= since && (r.status !== "completed" || r.conclusion === "success"));
  if (today) return `Already started at ${today.created_at}`;
  await github(`${WORKFLOW}/dispatches`, token, { method: "POST", body: JSON.stringify({ ref: "main" }) });
  return "Refresh started";
}

export default {
  async scheduled(event, env) {
    console.log(await startRefresh(event.scheduledTime, env.GITHUB_TOKEN)); // an error marks the event as failed, and the second start tries again
  },
};
