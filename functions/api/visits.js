/**
 * Cloudflare Pages Function — First-Party Visitor Counter
 * Endpoint: GET /api/visits?hit=1|0
 *
 * Uses env.VISITS_KV if bound in Cloudflare Pages, otherwise falls back
 * to abacus.jasoncameron.dev server-side (no CORS / third-party browser calls).
 */

const COUNTER_NS = "oman-stock-intelligence";
const COUNTER_KEY = "visits";

export async function onRequestGet({ request, env }) {
  const url = new URL(request.url);
  const hit = url.searchParams.get("hit") !== "0";

  const headers = {
    "Content-Type": "application/json; charset=utf-8",
    "Cache-Control": "no-store, no-cache, must-revalidate",
  };

  try {
    if (env && env.VISITS_KV) {
      const raw = await env.VISITS_KV.get(COUNTER_KEY);
      let count = Number.parseInt(raw || "0", 10);
      if (!Number.isFinite(count) || count < 0) count = 0;
      if (hit) {
        count += 1;
        await env.VISITS_KV.put(COUNTER_KEY, String(count));
      }
      return new Response(JSON.stringify({ count, source: "kv" }), { status: 200, headers });
    }

    const op = hit ? "hit" : "get";
    const upstream = await fetch(`https://abacus.jasoncameron.dev/${op}/${COUNTER_NS}/${COUNTER_KEY}`, {
      headers: { "Accept": "application/json" },
    });
    if (!upstream.ok) {
      return new Response(JSON.stringify({ count: null, error: `upstream_${upstream.status}` }), { status: 200, headers });
    }
    const data = await upstream.json();
    const count = typeof data.value === "number" && data.value >= 0 ? data.value : 0;
    return new Response(JSON.stringify({ count, source: "abacus" }), { status: 200, headers });
  } catch (err) {
    return new Response(JSON.stringify({ count: null, error: String(err) }), { status: 200, headers });
  }
}
