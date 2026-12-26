#!/usr/bin/env python3
"""
Copy new transcripts and AI enrichment into data/<TICKER>.json WITHOUT a full sync.

sync_all_msx.py rebuilds every company file and drops the manual corrections listed in
CLAUDE.md section 6. This script makes no network requests and only edits:
  - earningsDiscussions[] transcript/summary fields   <- data/earnings_transcripts.json
  - overview text, segments and AI highlights         <- data/ai_profiles.json (not flagship companies)
  - governance board/management (and matching `ceo`)  <- data/corporate_governance_overrides.json
  - debtProfile loans, currencies, note bonds, etc.   <- data/debt_profiles.json
plus `screener.boardOnWeb` / `screener.hasBonds` in data/index.json.

Safety rules:
  - Prices, ratios, valuation cards, statements and correction flags are never touched; the run
    aborts before writing if any field outside the allowed list would change.
  - Existing content is never replaced with empty content.
  - A blank `ceo` was cleared on purpose and stays blank.
  - A media link shared by several discussions is ambiguous, so its transcript is not attached.
  - Publish checks run after writing; if they fail, every file is restored.

Usage: python3 scripts/apply_enrichment.py [--dry-run] [--tickers OTEL,OQBI]
"""

import argparse
import copy
import datetime
import json
import os
import re
import sys
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(ROOT, "data")
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import bond_updates  # noqa: E402
import statement_corrections  # noqa: E402
import daily_price_refresh as daily  # noqa: E402
import sync_all_msx as s  # noqa: E402

OVERVIEW_KEYS = {
    "description": "description",
    "segments": "segments",
    "segmentNote": "segmentNote",
    "segmentMode": "segmentMode",
    "overviewSources": "overviewSources",
    "overviewGeneratedAt": "generatedAt",
}
GOV_SOURCE_KEYS = ("SourceLabel", "SourceUrl", "DisclosedOnWebsite")
TRANSCRIPT_KEYS = ("transcript", "transcriptSource", "transcriptLang", "summary", "summarySource")
DEBT_KEYS = ("byCurrency", "loans", "bonds", "covenantsSummary", "extractionSource", "hasDebtData")
ALLOWED_TOP = set(OVERVIEW_KEYS) | {"highlights", "ceo"}
CEO_TITLE = re.compile(r"chief executive|\bCEO\b|managing director|^(?:acting )?general manager$", re.I)
NOT_CEO_TITLE = re.compile(r"deputy|assistant|secretary|committee|vice", re.I)


def load(name):
    with open(os.path.join(DATA_DIR, name), encoding="utf-8") as f:
        return json.load(f)


def media_key(url):
    m = re.search(r"(?:youtu\.be/|youtube\.com/(?:watch\?v=|embed/|shorts/|live/))([A-Za-z0-9_-]{11})", url)
    return f"yt:{m.group(1)}" if m else url.split("#")[0]


def discussion_keys(disc):
    return list(dict.fromkeys(media_key(l["url"]) for l in disc.get("links") or [] if l.get("url")))


def apply_transcripts(d, transcripts, key_uses, notes):
    for disc in d.get("earningsDiscussions") or []:
        cached = [k for k in discussion_keys(disc) if (transcripts.get(k) or {}).get("transcript")]
        usable = [k for k in cached if key_uses[k] == 1]
        if not disc.get("transcript"):
            if usable:
                tr = transcripts[usable[0]]
                disc["transcript"] = tr["transcript"]
                disc["transcriptSource"] = tr.get("source") or "transcript"
                disc["transcriptLang"] = tr.get("language") or "en"
                if tr.get("summary"):
                    disc["summary"] = tr["summary"]
                    disc["summarySource"] = tr.get("summarySource") or "gemma"
            elif cached:
                notes.append(f"{disc.get('period')}: transcript not attached, its link is shared by several discussions")
            continue
        # Same transcript already on the page: only add a missing summary or upgrade an extractive one
        tr = next((transcripts[k] for k in cached if transcripts[k]["transcript"] == disc["transcript"]), None)
        if tr and tr.get("summary"):
            better = disc.get("summarySource") == "extractive" and tr.get("summarySource") != "extractive"
            if not disc.get("summary") or better:
                disc["summary"] = tr["summary"]
                disc["summarySource"] = tr.get("summarySource") or "gemma"


def apply_overview(d, prof, notes):
    if not prof.get("description"):
        return
    for dst, src in OVERVIEW_KEYS.items():
        if prof.get(src):
            d[dst] = copy.deepcopy(prof[src])
    ai_hl = (prof.get("businessHighlights") or [])[:2]
    hl = d.get("highlights") or []
    snap = next((i for i, h in enumerate(hl) if "Financial Snapshot:" in h), None)
    if ai_hl and snap is not None:
        d["highlights"] = ai_hl + hl[snap:]
    elif ai_hl and hl[: len(ai_hl)] != ai_hl:
        notes.append("AI highlights not applied: no 'Financial Snapshot' line to anchor on")


def apply_governance(d, ov, notes):
    gov = d.setdefault("governance", {})
    old_mgmt = gov.get("management")
    for part in ("board", "management"):
        if not ov.get(part):
            continue
        gov[part] = copy.deepcopy(ov[part])
        for suffix in GOV_SOURCE_KEYS:
            if part + suffix in ov:
                v = ov[part + suffix]
                gov[part + suffix] = v.replace("Official Website", "Corporate Website") if isinstance(v, str) else v
    mgmt = gov.get("management") or []
    if mgmt == old_mgmt or not mgmt:
        return
    first, title = mgmt[0].get("name"), mgmt[0].get("title") or ""
    if not d.get("ceo"):
        notes.append(f"CEO left blank (cleared manually); management now starts with {first} ({title})")
    elif first and CEO_TITLE.search(title) and not NOT_CEO_TITLE.search(title):
        if d["ceo"] != first:
            notes.append(f"CEO changed: {d['ceo']} -> {first}")
            d["ceo"] = first
    elif d["ceo"] not in [m.get("name") for m in mgmt]:
        notes.append(f"CHECK CEO: {d['ceo']} is no longer in the management list")


def same_bond(a, b):
    for k in ("isin", "symbol"):
        if a.get(k) and a.get(k) == b.get(k):
            return True
    ca, cb = a.get("couponRatePct"), b.get("couponRatePct")
    if ca is None or cb is None or abs(ca - cb) > 0.35:
        return False
    ma, mb = str(a.get("maturityDate") or ""), str(b.get("maturityDate") or "")
    if "perp" in ma.lower() and "perp" in mb.lower():
        return True
    ya, yb = re.search(r"20\d{2}", ma), re.search(r"20\d{2}", mb)
    return bool(ya and yb and ya.group(0) == yb.group(0))


def apply_debt(d, sym, note):
    dp = d.get("debtProfile")
    if not dp:
        return
    # Reuse the full sync's normalisation, with no balance-sheet periods or live bonds
    new = s.build_debt_profile(sym, {"periods": []}, {}, [], False, [])
    for k in ("byCurrency", "loans", "covenantsSummary"):
        if new.get(k):
            dp[k] = new[k]
    old_bonds = dp.get("bonds") or []
    if new["bonds"]:
        msx = [b for b in old_bonds if b.get("symbol") and str(b.get("source") or "").startswith("msx.om/bonds")]
        bonds = msx + [b for b in new["bonds"] if not any(same_bond(b, m) for m in msx)]
        if len(bonds) != len(old_bonds) or any(b not in old_bonds for b in bonds):  # ignore pure reordering
            dp["bonds"] = bonds
    rate = new["kpis"].get("effectiveInterestRatePct")
    if rate is not None and dp.get("kpis"):
        dp["kpis"]["effectiveInterestRatePct"] = rate
    src = ["msx.om XBRL", note.get("sourceNoteRef") or "FY2025 Audited Debt Notes"]
    if "msx.om/bonds" in str(dp.get("extractionSource") or ""):
        src.append("msx.om/bonds")
    dp["extractionSource"] = " + ".join(src)
    dp["hasDebtData"] = bool(dp.get("hasDebtData") or dp.get("loans") or dp.get("bonds") or dp.get("byCurrency"))


def protected_view(d):
    """Everything this script must not change."""
    v = {k: copy.deepcopy(x) for k, x in d.items() if k not in ALLOWED_TOP}
    for disc in v.get("earningsDiscussions") or []:
        for k in TRANSCRIPT_KEYS:
            disc.pop(k, None)
    gov = v.get("governance") or {}
    for part in ("board", "management"):
        gov.pop(part, None)
        for suffix in GOV_SOURCE_KEYS:
            gov.pop(part + suffix, None)
    dp = v.get("debtProfile") or {}
    for k in DEBT_KEYS:
        dp.pop(k, None)
    (dp.get("kpis") or {}).pop("effectiveInterestRatePct", None)
    return v


def main():
    ap = argparse.ArgumentParser(description="Apply transcripts and AI enrichment without a full sync")
    ap.add_argument("--dry-run", action="store_true", help="Report changes without writing any file")
    ap.add_argument("--tickers", default="", help="Optional comma-separated tickers")
    args = ap.parse_args()
    only = {t.strip().upper() for t in args.tickers.split(",") if t.strip()}

    idx = load("index.json")
    daily.run_publish_checks(idx)  # never build on data that is already broken
    transcripts, profiles = load("earnings_transcripts.json"), load("ai_profiles.json")
    gov_ov, debt = load("corporate_governance_overrides.json"), load("debt_profiles.json")
    unknown = only - {c["ticker"] for c in idx["companies"]}
    if unknown:
        raise SystemExit(f"Unknown tickers: {', '.join(sorted(unknown))}")

    companies = {}
    for c in idx["companies"]:
        with open(os.path.join(ROOT, c["dataFile"]), encoding="utf-8") as f:
            companies[c["ticker"]] = json.load(f)
    key_uses = Counter(k for d in companies.values() for disc in d.get("earningsDiscussions") or [] for k in discussion_keys(disc))

    pending = {}
    for c in idx["companies"]:
        tk = c["ticker"]
        if only and tk not in only:
            continue
        old, d, notes = companies[tk], copy.deepcopy(companies[tk]), []
        apply_transcripts(d, transcripts, key_uses, notes)
        if tk in profiles and not c.get("isFlagship"):
            apply_overview(d, profiles[tk], notes)
        if tk in gov_ov:
            apply_governance(d, gov_ov[tk], notes)
        if tk in debt:
            apply_debt(d, tk, debt[tk])
            statement_corrections.drop_owned_bonds(d, statement_corrections.load_store())
            bond_updates.apply(d, bond_updates.load_store(), datetime.date.fromisoformat(idx["generatedAt"][:10]))
        if protected_view(d) != protected_view(old):
            raise SystemExit(f"ABORT: {tk} would change a protected field; nothing was written.")
        for n in notes:
            print(f"NOTE {tk}: {n}")
        if d == old:
            continue
        print(f"UPDATE {tk}: {', '.join(k for k in d if d[k] != old.get(k))}")
        pending[os.path.join(ROOT, c["dataFile"])] = json.dumps(d, ensure_ascii=False, separators=(",", ":"))
        sc = c.setdefault("screener", {})
        if (d.get("governance") or {}) != (old.get("governance") or {}):
            sc["boardOnWeb"] = bool(d["governance"].get("boardDisclosedOnWebsite"))
        if (d.get("debtProfile") or {}) != (old.get("debtProfile") or {}):
            sc["hasBonds"] = bool(d["debtProfile"].get("bonds"))

    idx_path = os.path.join(DATA_DIR, "index.json")
    idx_text = json.dumps(idx, indent=2, ensure_ascii=False)
    with open(idx_path, encoding="utf-8") as f:
        if f.read() != idx_text:
            pending[idx_path] = idx_text

    if args.dry_run or not pending:
        print(f"{'DRY RUN: ' if args.dry_run else ''}{len(pending)} file(s) to update; nothing written.")
        return

    originals = {}
    try:
        for path, text in pending.items():
            with open(path, encoding="utf-8") as f:
                originals[path] = f.read()
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
        daily.run_publish_checks(idx)
    except BaseException:
        for path, text in originals.items():
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
        print("Restored all files.")
        raise
    print(f"OK! Updated {len(pending)} file(s) (0 publish check failures).")


if __name__ == "__main__":
    main()
