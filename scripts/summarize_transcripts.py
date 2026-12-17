#!/usr/bin/env python3
"""
Zero-AI-Credit Earnings Call Transcript Summarizer.

Generates concise structured summaries for transcripts in data/earnings_transcripts.json:
  1. Primary: Local LM Studio OpenAI-compatible API (http://localhost:1234/v1) using Gemma 4
     (0 cloud AI credits).
  2. Fallback (--extractive-fallback): Pure-Python deterministic financial sentence extractor
     for headless CI runners when LM Studio is unavailable.
"""

import argparse
import json
import os
import re
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(ROOT, "data")
TRANSCRIPTS_PATH = os.path.join(DATA_DIR, "earnings_transcripts.json")
LMSTUDIO_BASE = os.environ.get("LMSTUDIO_BASE_URL", "http://localhost:1234/v1")

FINANCIAL_KEYWORDS = re.compile(
    r"\b(revenue|ebitda|profit|margin|income|eps|dividend|capex|debt|cash|growth|"
    r"guidance|outlook|utilization|backlog|volume|production|billion|million|omr|usd|%|percent)\b",
    re.I,
)


def detect_lmstudio_model(preferred="google/gemma-4-e4b"):
    """Return an available chat model ID from LM Studio, or None if unreachable."""
    try:
        req = urllib.request.Request(f"{LMSTUDIO_BASE}/models", method="GET")
        with urllib.request.urlopen(req, timeout=3) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        models = [m.get("id", "") for m in data.get("data", []) if m.get("id")]
        chat_models = [m for m in models if "embed" not in m.lower()]
        if not chat_models:
            return None
        if preferred in chat_models:
            return preferred
        for m in chat_models:
            if "gemma" in m.lower():
                return m
        return chat_models[0]
    except Exception:
        return None


def _truncate_for_prompt(text, max_chars=24000):
    text = str(text or "").strip()
    if len(text) <= max_chars:
        return text
    head = text[:17500]
    tail = text[-6000:]
    return f"{head}\n\n[... middle section omitted for length ...]\n\n{tail}"


def _extract_json_block(raw):
    raw = str(raw or "").strip()
    m = re.search(r"\{.*\}", raw, re.S)
    if not m:
        return None
    try:
        obj = json.loads(m.group(0))
        if isinstance(obj, dict):
            return obj
    except Exception:
        return None
    return None


def _clean_bullets(items, limit=5):
    if not isinstance(items, list):
        return []
    out = []
    seen = set()
    for it in items:
        s = re.sub(r"\s+", " ", str(it or "")).strip(" -•*\t\n")
        if len(s) < 12:
            continue
        k = s.lower()
        if k in seen:
            continue
        seen.add(k)
        out.append(s)
        if len(out) >= limit:
            break
    return out


def summarize_with_lmstudio(transcript_text, ticker, model_id):
    """Call local LM Studio chat completions endpoint (0 cloud AI credits)."""
    excerpt = _truncate_for_prompt(transcript_text)
    system_msg = (
        "You are an equity research analyst summarizing a Muscat Stock Exchange (MSX) "
        "earnings call transcript. Be strictly factual: ONLY include facts, metrics, and "
        "statements explicitly present in the transcript. Never invent or extrapolate numbers. "
        "Return valid JSON only with keys: highlights (array of 3-5 concise bullets), "
        "guidance (array of 1-3 outlook/capex/dividend bullets, or [] if none), "
        "qa (array of 1-3 analyst Q&A takeaways, or [] if no Q&A)."
    )
    user_msg = f"Ticker: {ticker}\n\nTranscript:\n{excerpt}"
    payload = {
        "model": model_id,
        "temperature": 0.15,
        "max_tokens": 1800,
        "reasoning_effort": "low",
        "messages": [
            {"role": "system", "content": system_msg},
            {"role": "user", "content": user_msg},
        ],
    }
    req = urllib.request.Request(
        f"{LMSTUDIO_BASE}/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=180) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    content = data["choices"][0]["message"]["content"]
    parsed = _extract_json_block(content)
    if not parsed:
        return None
    highlights = _clean_bullets(parsed.get("highlights"), limit=5)
    guidance = _clean_bullets(parsed.get("guidance"), limit=3)
    qa = _clean_bullets(parsed.get("qa"), limit=3)
    if not highlights:
        return None
    return {"highlights": highlights, "guidance": guidance, "qa": qa}


def summarize_extractive(transcript_text):
    """Deterministic pure-Python fallback summarizer for headless CI."""
    cleaned = re.sub(r"\s+", " ", str(transcript_text or "")).strip()
    sentences = re.split(r"(?<=[.!?؟])\s+", cleaned)
    scored = []
    for idx, s in enumerate(sentences):
        s = s.strip()
        if len(s) < 45 or len(s) > 320:
            continue
        if re.search(r"(good afternoon|welcome to|thank you for joining|disclaimer|operator)", s, re.I):
            continue
        kw_hits = len(FINANCIAL_KEYWORDS.findall(s))
        num_hits = len(re.findall(r"\d+(?:\.\d+)?%?", s))
        score = kw_hits * 2 + min(num_hits, 4)
        if idx < 15:
            score += 1
        if score >= 3:
            scored.append((score, idx, s))
    scored.sort(key=lambda x: (-x[0], x[1]))
    top = sorted(scored[:5], key=lambda x: x[1])
    highlights = [x[2] for x in top]
    if not highlights:
        highlights = [s for s in sentences[:3] if len(s) >= 35][:3]
    return {"highlights": highlights, "guidance": [], "qa": []}


def main():
    ap = argparse.ArgumentParser(description="Zero-AI-credit earnings transcript summarizer")
    ap.add_argument("--tickers", default="", help="Optional comma-separated tickers")
    ap.add_argument("--only-missing", action="store_true", help="Skip entries that already have a summary")
    ap.add_argument("--force", action="store_true", help="Re-summarize all matching entries")
    ap.add_argument("--max", type=int, default=0, help="Max entries to summarize (0 = all)")
    ap.add_argument("--model", default="google/gemma-4-e4b", help="Preferred LM Studio model")
    ap.add_argument("--extractive-fallback", action="store_true", help="Fall back to extractive summary if LM Studio is offline")
    args = ap.parse_args()

    if not os.path.exists(TRANSCRIPTS_PATH):
        print("No data/earnings_transcripts.json found.")
        return

    data = json.load(open(TRANSCRIPTS_PATH, encoding="utf-8"))
    tfilter = {x.strip().upper() for x in args.tickers.split(",") if x.strip()}

    model_id = detect_lmstudio_model(args.model)
    if model_id:
        print(f"Using local LM Studio model: {model_id} (0 cloud credits)")
    elif args.extractive_fallback:
        print("LM Studio unreachable; using deterministic extractive fallback.")
    else:
        raise SystemExit("LM Studio is not reachable at http://localhost:1234/v1 (pass --extractive-fallback to use Python extractive mode).")

    targets = []
    for k, v in data.items():
        if not isinstance(v, dict) or not v.get("transcript"):
            continue
        tk = str(v.get("ticker") or "").upper()
        if tfilter and tk not in tfilter:
            continue
        has_sum = isinstance(v.get("summary"), dict) and bool(v["summary"].get("highlights"))
        if args.only_missing and has_sum and not args.force:
            continue
        targets.append((k, v))

    if args.max and args.max > 0:
        targets = targets[: args.max]

    print(f"Summarizing {len(targets)} transcripts...")
    t0 = time.time()
    updated = 0

    for i, (k, v) in enumerate(targets, 1):
        tk = v.get("ticker", "?")
        summary = None
        src = None
        if model_id:
            try:
                summary = summarize_with_lmstudio(v["transcript"], tk, model_id)
                if summary:
                    src = model_id.split("/")[-1]
            except Exception as e:
                print(f"  [{i}/{len(targets)}] {tk:5s} LM Studio error: {e}")

        if not summary and args.extractive_fallback:
            summary = summarize_extractive(v["transcript"])
            src = "extractive"

        if summary:
            v["summary"] = summary
            v["summarySource"] = src
            v["summaryUpdatedAt"] = time.strftime("%Y-%m-%d")
            updated += 1
            print(f"  [{i}/{len(targets)}] {tk:5s} ({time.time()-t0:5.1f}s) OK [{src}, {len(summary['highlights'])} highlights]")
        else:
            print(f"  [{i}/{len(targets)}] {tk:5s} ({time.time()-t0:5.1f}s) SKIP")

        if i % 5 == 0 or i == len(targets):
            with open(TRANSCRIPTS_PATH, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)

    print(f"Done! Summarized {updated}/{len(targets)} transcripts -> {TRANSCRIPTS_PATH}")


if __name__ == "__main__":
    main()
