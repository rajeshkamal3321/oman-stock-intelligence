#!/usr/bin/env python3
"""
Quarterly Corporate Governance Refresher (Board of Directors & Executive Management)

Uses Google GenAI SDK (`google-genai`) with `url_context` and strict JSON Schema
to refresh `data/corporate_governance_overrides.json` from official corporate
websites and MSX filings.

Usage:
  python3 scripts/refresh_governance_ai.py --only-corporate --model gemini-4-hydrogen
  python3 scripts/refresh_governance_ai.py --tickers ABRJ,OCAI --model gemini-4-hydrogen
"""

import argparse
import datetime
import json
import os
import re
import time
import urllib.parse

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(ROOT_DIR, "data")
GOV_PATH = os.path.join(DATA_DIR, "corporate_governance_overrides.json")

GOV_JSON_SCHEMA = {
    "type": "object",
    "properties": {
        "boardSourceLabel": {"type": "string"},
        "boardSourceUrl": {"type": "string"},
        "boardDisclosedOnWebsite": {"type": "boolean"},
        "managementSourceLabel": {"type": "string"},
        "managementSourceUrl": {"type": "string"},
        "managementDisclosedOnWebsite": {"type": "boolean"},
        "board": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "role": {"type": "string"},
                    "independence": {"type": "string"},
                },
                "required": ["name", "role", "independence"],
            },
        },
        "management": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "title": {"type": "string"},
                },
                "required": ["name", "title"],
            },
        },
    },
    "required": [
        "boardSourceLabel",
        "boardSourceUrl",
        "boardDisclosedOnWebsite",
        "managementSourceLabel",
        "managementSourceUrl",
        "managementDisclosedOnWebsite",
        "board",
        "management",
    ],
}


def fetch_governance_gemini(company, existing, model="gemini-4-hydrogen"):
    from google import genai

    client = genai.Client()
    sym = company["ticker"]
    name = company.get("name") or sym
    website = (company.get("website") or "").strip()
    board_url = (existing or {}).get("boardSourceUrl") or website
    mgmt_url = (existing or {}).get("managementSourceUrl") or website
    urls = [u for u in dict.fromkeys([website, board_url, mgmt_url]) if u and u.startswith("http")]

    prompt = f"""Verify and extract the current Board of Directors and Executive Management for {name} (MSX: {sym}).

Primary URLs to inspect via url_context:
{chr(10).join('- ' + u for u in urls) if urls else '- None provided'}

STRICT RULES:
1. Only use the official corporate website or msx.om filings. NEVER use third-party aggregators.
2. NEVER invent names, roles, or titles. If Board or Management is not disclosed on the corporate website, return an empty array for that section and set *DisclosedOnWebsite to false.
3. For each board member, provide `name`, `role` (e.g. Chairman, Deputy Chairman, Board Member), and `independence` (e.g. Independent Director, Non-Executive / Non-Independent).
4. For each executive management member, provide `name` and exact `title` (e.g. Chief Executive Officer, Chief Financial Officer).
5. Provide exact `boardSourceUrl` and `managementSourceUrl` you read.
"""

    kwargs = {
        "model": model,
        "input": prompt,
        "response_format": {
            "type": "text",
            "mime_type": "application/json",
            "schema": GOV_JSON_SCHEMA,
        },
        "store": False,
    }
    if urls:
        kwargs["tools"] = [{"type": "url_context"}]

    interaction = client.interactions.create(**kwargs)
    txt = (interaction.output_text or "").strip()
    txt = re.sub(r"^```(?:json)?\s*", "", txt)
    txt = re.sub(r"\s*```$", "", txt)
    return json.loads(txt)


def main():
    ap = argparse.ArgumentParser(description="Quarterly MSX corporate governance refresher")
    ap.add_argument("--tickers", default="", help="Comma-separated tickers")
    ap.add_argument("--only-corporate", action="store_true", help="Only refresh tickers with corporate website URLs")
    ap.add_argument("--max", type=int, default=0, help="Max companies to process")
    ap.add_argument("--model", default="gemini-4-hydrogen")
    args = ap.parse_args()

    idx = json.load(open(os.path.join(DATA_DIR, "index.json"), encoding="utf-8"))
    gov = json.load(open(GOV_PATH, encoding="utf-8")) if os.path.exists(GOV_PATH) else {}

    companies = idx.get("companies") or []
    if args.tickers:
        tset = {x.strip().upper() for x in args.tickers.split(",") if x.strip()}
        companies = [c for c in companies if c["ticker"] in tset]
    elif args.only_corporate:
        companies = [
            c for c in companies
            if (c.get("website") or "").startswith("http")
            or (gov.get(c["ticker"], {}).get("boardDisclosedOnWebsite"))
            or (gov.get(c["ticker"], {}).get("managementDisclosedOnWebsite"))
        ]

    if args.max and args.max > 0:
        companies = companies[: args.max]

    print(f"Refreshing governance via {args.model} for {len(companies)} companies...")
    updated = 0
    for i, c in enumerate(companies, 1):
        sym = c["ticker"]
        fpath = os.path.join(DATA_DIR, f"{sym}.json")
        comp_detail = json.load(open(fpath, encoding="utf-8")) if os.path.exists(fpath) else c
        existing = gov.get(sym) or {}
        try:
            res = fetch_governance_gemini(comp_detail, existing, model=args.model)
            merged = dict(existing)
            if res.get("board") and len(res["board"]) >= 2:
                merged["board"] = res["board"]
                merged["boardSourceLabel"] = res.get("boardSourceLabel") or merged.get("boardSourceLabel") or "Corporate Website"
                merged["boardSourceUrl"] = res.get("boardSourceUrl") or merged.get("boardSourceUrl") or ""
                merged["boardDisclosedOnWebsite"] = bool(res.get("boardDisclosedOnWebsite"))
            if res.get("management") and len(res["management"]) >= 1:
                merged["management"] = res["management"]
                merged["managementSourceLabel"] = res.get("managementSourceLabel") or merged.get("managementSourceLabel") or "Corporate Website"
                merged["managementSourceUrl"] = res.get("managementSourceUrl") or merged.get("managementSourceUrl") or ""
                merged["managementDisclosedOnWebsite"] = bool(res.get("managementDisclosedOnWebsite"))
            if merged != existing:
                merged["refreshedAt"] = datetime.date.today().isoformat()
                gov[sym] = merged
                updated += 1
            print(f"  [{i}/{len(companies)}] {sym:5s} OK (board={len(merged.get('board', []))}, mgmt={len(merged.get('management', []))})")
        except Exception as e:
            print(f"  [{i}/{len(companies)}] {sym:5s} ERR: {e}")

        if i % 10 == 0 or i == len(companies):
            with open(GOV_PATH, "w", encoding="utf-8") as f:
                json.dump(gov, f, indent=2, ensure_ascii=False)
        time.sleep(0.3)

    print(f"Governance refresh complete: {updated} updated -> {GOV_PATH}")


if __name__ == "__main__":
    main()
