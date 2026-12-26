#!/usr/bin/env python3
"""
Daily MSX Live Price, History & Ratio Refresh (runs on GitHub Actions or Mac after MSX close).

Fixes:
- Uses `series.fullDates` (NOT `rawDates`) for trading dates and dormant detection.
- Refreshes MSX chart history (`company-chart-data.aspx?s=<SYM>`) without inventing missing days,
  keeping a rolling 1-year window and recalculating `low52w`, `high52w`, `sma50`, `sma200`, `perf1yPct`.
- Sets `priceDate` from actual MSX trading data (`fullDates[-1]`), never from today's run date.
- Marks shares with last trade > 30 days ago as `staleQuote: true` (`Last traded: <date>`).
- Reads `nav` directly from `balanceSheet` (no hardcoded ticker BVPS values).
- Compares issued share counts with `mcd.om` `ListedInstrumentsInfo` and flags differences on the
  company page. It never changes the share count or market cap: the owner reviews each flag.
- Logs missing quote/history tickers and leaves their `lastUpdated` unchanged so they show delayed.
- Runs ALL publish checks before returning 0.

`--local` recalculates every page from the stored data without downloading anything (after a correction).
"""

import datetime
import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(ROOT, "data")
SCRIPTS_DIR = os.path.join(ROOT, "scripts")
sys.path.insert(0, SCRIPTS_DIR)
import annual_years  # noqa: E402
import corporate_actions  # noqa: E402
import ipo_tracker  # noqa: E402
import market_home  # noqa: E402
import quarterly  # noqa: E402
import payout_ratio
import return_on_equity  # noqa: E402
import bond_updates  # noqa: E402
import statement_corrections  # noqa: E402
import sync_all_msx as s  # noqa: E402
from shared_calc import (  # noqa: E402
    calendar_returns, check_bank_ratios, check_compared_cards, check_negative_book, check_returns, check_sector_figures, check_senior_claims, net_debt_and_minority, senior_claims,
)

EXPECTED_MIN_COMPANIES = 113
DORMANT_KNOWN = {"ABHS", "OMCI", "GSCI"}
FORBIDDEN_CDNS = (
    "cdn.tailwindcss.com",
    "cdn.jsdelivr.net",
    "cdnjs.cloudflare.com",
    "unpkg.com",
    "fonts.googleapis.com",
    "fonts.gstatic.com",
)


def fmt_omr_large(v):
    if v is None:
        return "N/A"
    a = abs(v)
    sign = "-" if v < 0 else ""
    if a >= 1e9:
        return f"{sign}OMR {a/1e9:.2f}B"
    if a >= 1e6:
        return f"{sign}OMR {a/1e6:.2f}M"
    if a >= 1e3:
        return f"{sign}OMR {a/1e3:.1f}K"
    return f"{sign}OMR {a:,.0f}"


def pf(v):
    try:
        return float(str(v).replace(",", "").strip())
    except Exception:
        return None


def pn(ss):
    if ss is None:
        return None
    t = str(ss).strip()
    if not t or t in ("N/A", "Not meaningful"):
        return None
    m = re.search(r"-?\d+(?:\.\d+)?", t.replace(",", ""))
    return float(m.group(0)) if m else None


def get_row_val(rows, key, pkey):
    r = next((x for x in (rows or []) if x.get("key") == key), None)
    return (r.get("values") or {}).get(pkey) if r else None


def parse_vol(v):
    if v is None:
        return 0.0
    t = re.sub(r"[^\d.]", "", str(v))
    try:
        return float(t)
    except Exception:
        return 0.0


def fetch_quote_and_hist(tk):
    snap_url = f"https://www.msx.om/snapshot.aspx?s={tk}"
    quote = None
    for attempt in range(3):
        try:
            r = s.http_post_json("https://www.msx.om/snapshot.aspx/company", {"Symbol": tk}, snap_url, timeout=15)
            arr = r.get("d") if isinstance(r, dict) else r
            if isinstance(arr, list) and arr:
                quote = arr[0]
                break
        except Exception:
            pass
        if attempt < 2:
            time.sleep(1.5 * (attempt + 1))

    hist = None
    for attempt in range(2):
        try:
            raw_h = s.http_get(f"https://www.msx.om/company-chart-data.aspx?s={tk}", headers={"Referer": snap_url}, timeout=18, retries=1)
            parsed = json.loads(raw_h.decode("utf-8-sig", errors="ignore")) or []
            if isinstance(parsed, list) and parsed:
                hist = parsed
                break
        except Exception:
            pass
        if attempt < 1:
            time.sleep(1.0)
    return tk, quote, hist


def parse_mcd_shares(html):
    """Issued shares by ticker, as {ticker: (isin, shares)}, from the array embedded in MCD's ListedInstrumentsInfo page."""
    out = {}
    for row in s.extract_json_array(html, '"SecuritySymbol":"BKMB"') or []:
        tk = str(row.get("SecuritySymbol") or "").strip().upper()
        sh = pf(row.get("TotalNoOfShares"))
        if tk and sh and sh > 0:
            out[tk] = (str(row.get("ISINCode") or "").strip().upper(), int(round(sh)))
    return out


def fetch_mcd_shares():
    """Best-effort: an unavailable MCD page must not stop the price refresh."""
    try:
        return parse_mcd_shares(s.http_get(s.MCD_URLS["listed"], timeout=30, retries=1).decode("utf-8", errors="ignore"))
    except Exception as e:
        print(f"MCD share-count page could not be read: {type(e).__name__}")
        return {}


def update_action_store(tickers, today, ipo_store):
    """Add new dividends and bonus issues from the MSX registry (best effort), and use them for every price."""
    store = corporate_actions.load_store()
    rows = []
    for year in (today.year, today.year + 1):
        try:
            r = s.http_post_json(corporate_actions.REGISTRY_URL + "/MasterList", {"Year": str(year)}, corporate_actions.REGISTRY_URL, timeout=25, retries=1)
            rows += r.get("d") or []
        except Exception as e:
            print(f"Note: MSX dividends registry for {year} unavailable ({type(e).__name__}); using stored corporate actions.")
        time.sleep(1)
    before = json.dumps(store)
    for a in corporate_actions.merge_registry(store, rows, set(tickers)):
        print(f"NEW CORPORATE ACTION from the MSX registry: {a}")
    if json.dumps(store) != before:
        corporate_actions.save_store(store)
    for ipo in ipo_store["ipos"]:  # listings without a company page keep their own dividends
        if "actions" in ipo:
            corporate_actions.merge_registry({"companies": {ipo["ticker"]: ipo["actions"]}}, rows, {ipo["ticker"]})
    s._ACTION_STORE = store
    return store


def update_ipos(ipo_store, action_store, hists, last_days, market_days, today, hour):
    """IPO returns and the official MSX 30 history (best effort: a failed download keeps the stored values)."""
    raw, own = {}, {}
    for name in ipo_tracker.INDICES:
        try:
            r = s.http_get(ipo_tracker.INDEX_URL + name, headers={"Referer": "https://www.msx.om/"}, timeout=25, retries=1)
            raw[name] = json.loads(r.decode("utf-8-sig", errors="ignore"))
        except Exception as e:
            print(f"Note: {name} history unavailable ({type(e).__name__}); using stored values.")
        time.sleep(1)
    for ipo in ipo_store["ipos"]:
        if "actions" in ipo:
            own[ipo["ticker"]] = fetch_quote_and_hist(ipo["ticker"])[2]
            corporate_actions.fill_ex_dates({"companies": {ipo["ticker"]: ipo["actions"]}}, market_days)
    # Before the market closes, today's values are not closes yet
    as_of = max([d for d in last_days.values() if d] or [""])
    closed = today if hour >= 15 else today - datetime.timedelta(days=1)
    for ipo in ipo_store["ipos"]:
        if "actions" in ipo:
            last_days[ipo["ticker"]] = min(as_of, closed.isoformat())
    indices = ipo_tracker.load(ipo_tracker.INDEX_PATH)
    ipo_tracker.update(ipo_store, indices, action_store, {**hists, **own}, last_days, raw, as_of)
    ipo_tracker.save(ipo_store, ipo_tracker.IPO_PATH)
    ipo_tracker.save(indices, ipo_tracker.INDEX_PATH)


def share_count_flag(d, mcd_row, checked):
    """Describe a difference between MCD's share count and the stored one, or None when they agree."""
    stored = int(d.get("sharesOutRaw") or 0)
    isin, shares = mcd_row
    if not stored or shares == stored or (isin and d.get("isin") and isin != d["isin"].strip().upper()):
        return None
    return {"stored": stored, "mcd": shares, "checked": checked, "sourceUrl": s.MCD_URLS["listed"]}


def load_claims():
    with open(os.path.join(DATA_DIR, "senior_claims.json"), encoding="utf-8") as f:
        return json.load(f)


def blank_price_cards(d):
    """A dormant share has no current price, so price-based cards must not show old values."""
    d["evNumeric"] = None
    d.pop("seniorClaims", None)
    reason = f"No current price: last traded {d.get('priceDate')}" if d.get("priceDate") else "No current price"
    for c in d.get("valuation", []):
        lbl = c.get("label") or ""
        if lbl in ("Market Cap", "Enterprise Value") or lbl.startswith(("P/E Ratio", "Price / Book", "EV / EBITDA")) or "dividend yield" in lbl.lower():
            c["value"] = "N/A"
            c["reason"] = reason
        if lbl.startswith("EV / EBITDA"):
            c["sub"] = re.sub(r"P/B:\s*(?:[\d.]+x|Not meaningful)", "P/B: N/A", c.get("sub") or "")


def value_holders(d, price):
    """Value the major shareholders' stakes at the current price (nothing for a share without one)."""
    for h in (d.get("ownership") or {}).get("majorInvestors") or []:
        v = round(h["shares"] * price, 2) if price > 0 and h.get("shares") else None
        h["valueOmr"], h["value"] = v, fmt_omr_large(v) if v else "N/A"


def fix_last_volume(d):
    """MSX's chart shows only the last trade's size for the newest day; use the day's total from the quote."""
    volumes, prices = (d.get("series") or {}).get("volumes"), (d.get("series") or {}).get("prices")
    if volumes and prices and (d.get("volumeRaw") or 0) > (volumes[-1] or 0) and abs(prices[-1] - (d.get("price") or 0)) < 0.0005:
        volumes[-1] = d["volumeRaw"]


def set_screener_1y(sc, returns):
    """Copy the page's 1Y return (or the reason it is missing) into the screener."""
    sc["perf1yPct"] = returns["1y"]["pct"]
    sc.pop("perf1yReason", None)
    if returns["1y"].get("reason"):
        sc["perf1yReason"] = returns["1y"]["reason"]


def check_manual_corrections(companies, details):
    """Return failures for CLAUDE.md section 6 corrections that a rebuild (e.g. sync_all_msx.py) has dropped."""
    with open(os.path.join(SCRIPTS_DIR, "manual_corrections.json"), encoding="utf-8") as f:
        mc = json.load(f)
    entries = {c["ticker"]: c for c in companies}
    fails = []

    def need(tk, ok, what):
        if not ok:
            fails.append((tk, "manual correction missing", what))

    for kind, tks in mc["securityType"].items():
        for tk in tks:
            need(tk, tk in entries and entries[tk].get("securityType") == kind and details[tk].get("securityType") == kind, f"securityType={kind}")
    for tk in mc["flags"]["oldFinancials"]:
        need(tk, tk in entries and entries[tk].get("oldFinancials") is True and details[tk].get("oldFinancials") is True, "oldFinancials")
    for tk in mc["flags"]["pbUnverified"]:
        need(tk, tk in entries and (entries[tk].get("screener") or {}).get("pbUnverified") is True and details[tk].get("pbUnverified") is True, "pbUnverified")
    for tk in mc["blankCeo"]:
        need(tk, tk in entries and details[tk].get("ceo") == "", "blank ceo")
    for tk, keys in mc["nullScreener"].items():
        for k in keys:
            need(tk, tk in entries and (entries[tk].get("screener") or {}).get(k) is None, f"screener.{k}=null")
    for tk, text in mc["cardText"].items():
        need(tk, tk in entries and any(text in f"{c.get('label')} {c.get('sub')}" for c in details[tk].get("valuation", [])), f"card text '{text}'")
    return fails


def run_publish_checks(idx):
    if len(idx.get("companies") or []) < EXPECTED_MIN_COMPANIES:
        raise SystemExit(
            f"ABORT: index.json has {len(idx.get('companies') or [])} companies (expected >= {EXPECTED_MIN_COMPANIES})."
        )
    fails = []
    with open(os.path.join(ROOT, "index.html"), encoding="utf-8") as f:
        html = f.read()
    fails += [("index.html", "third-party CDN", cdn) for cdn in FORBIDDEN_CDNS if cdn in html]
    details = {}
    for c in idx["companies"]:
        with open(os.path.join(ROOT, c["dataFile"]), encoding="utf-8") as f:
            d = json.load(f)
        details[c["ticker"]] = d
        sc = c.get("screener") or {}
        if sc.get("pb") is not None and sc["pb"] > 50:
            fails.append((c["ticker"], "PB>50", sc["pb"]))
        pe = roe = pb = bvps = None
        for card in d.get("valuation", []):
            l = card["label"].lower()
            if l.startswith("p/e ratio"):
                pe = pn(card["value"])
            elif l.startswith("return on equity"):
                roe = pn(card["value"])
                mb = re.search(r"Book Value/Sh:\s*OMR\s*([-\d.]+)", card.get("sub", ""))
                if mb and bvps is None:
                    bvps = float(mb.group(1))
            elif l.startswith("price / book"):
                pb = pn(card["value"])
                mb = re.search(r"Book Value/Sh:\s*OMR\s*([-\d.]+)", card.get("sub", ""))
                if mb:
                    bvps = float(mb.group(1))
            elif l.startswith("ev / ebitda"):
                m = re.search(r"P/B:\s*([\d.]+)x", card.get("sub", ""))
                if m:
                    pb = float(m.group(1))
        if pe is not None and sc.get("pe") is not None and abs(pe - sc["pe"]) > 0.05:
            fails.append((c["ticker"], "PE mismatch", pe, sc["pe"]))
        if roe is not None and sc.get("roePct") is not None and abs(roe - sc["roePct"]) > 0.2:
            fails.append((c["ticker"], "ROE mismatch", roe, sc["roePct"]))
        if not sc.get("pbUnverified") and pb is not None and sc.get("pb") is not None and abs(pb - sc["pb"]) > 0.05:
            fails.append((c["ticker"], "PB mismatch", pb, sc["pb"]))
        if not sc.get("pbUnverified") and d.get("price", 0) > 0 and bvps is not None and bvps > 0 and pb is not None:
            impl = d["price"] / bvps
            if abs(impl - pb) > max(0.05, 0.04 * pb):
                fails.append((c["ticker"], "price/BVPS != PB", round(impl, 2), pb))
        if not d.get("dormant") and d.get("price", 0) > 0 and d.get("low52w", 0) > 0 and d.get("high52w", 0) > 0:
            if d["price"] < d["low52w"] - 0.001 or d["price"] > d["high52w"] + 0.001:
                fails.append((c["ticker"], "outside 52W", d["price"], d["low52w"], d["high52w"]))
        if (
            not d.get("dormant")
            and d.get("evNumeric") is not None
            and d.get("marketCapOmr", 0) > 0
            and d.get("netDebtNumeric") is not None
        ):
            claims = sum(x["value"] for x in (d.get("seniorClaims") or {}).values())
            exp_ev = d["marketCapOmr"] + d["netDebtNumeric"] + (d.get("minorityInterestNumeric") or 0) + claims
            if abs(exp_ev - d["evNumeric"]) > max(1000, 0.01 * abs(exp_ev)):
                fails.append((c["ticker"], "EV mismatch", d["evNumeric"], exp_ev))
        if len({len((d.get("series") or {}).get(k) or []) for k in ("fullDates", "prices", "volumes")}) > 1:
            fails.append((c["ticker"], "price history dates, prices and volumes differ in length"))
        bars = (d.get("series") or {}).get("volumes") or [0]
        if not d.get("dormant") and (d.get("volumeRaw") or 0) > bars[-1] and abs(d["series"]["prices"][-1] - d["price"]) < 0.0005:
            fails.append((c["ticker"], "last volume bar is not the day's volume", bars[-1], d["volumeRaw"]))
        fails += [(c["ticker"], "returns", x) for x in check_returns(d, sc)]
        fails += [(c["ticker"], "bank ratio", x) for x in check_bank_ratios(d)]
        fails += [(c["ticker"], "comparison", x) for x in check_compared_cards(d, sc)]
        for card in d.get("valuation", []):
            missing = d.get("dormant") and card["label"] in ("Market Cap", "Enterprise Value") and not card.get("reason")
            if missing or (card.get("reason") and not d.get("dormant")):
                fails.append((c["ticker"], "no-price reason", card["label"]))
        vol_chk = parse_vol(d.get("volume"))
        if not d.get("dormant") and vol_chk > 0 and d.get("price", 0) > 0 and d.get("prevClose", 0) > 0:
            exp_dc = round(d["price"] - d["prevClose"], 3)
            if abs(exp_dc - (d.get("dayChange") or 0.0)) > 0.002:
                fails.append((c["ticker"], "dayChange mismatch", d.get("dayChange"), exp_dc))
    fails += check_manual_corrections(idx["companies"], details)
    with open(os.path.join(ROOT, "data", "sector_figures.json"), encoding="utf-8") as f:
        fails += check_sector_figures(json.load(f), details)
    actions = corporate_actions.load_store()
    fails += corporate_actions.check(actions, details)
    held = {}
    for tk in details:
        path = os.path.join(DATA_DIR, "quarterly", f"{tk}.json")
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                held[tk] = json.load(f)
    fails += annual_years.check(annual_years.load_store(), details, held)
    old = annual_years.ageing(details, datetime.date.today().isoformat())
    if old:
        print("REMINDER: newest audited year ended over 16 months ago, look for a newer filing:", ", ".join(sorted(old)))
    fails += return_on_equity.check(return_on_equity.load_store(), details)
    fails += payout_ratio.check(return_on_equity.load_store(), details, actions.get("noteShares"))
    claims_store = load_claims()
    for tk, d in details.items():
        fails += [(tk, "enterprise value", x) for x in check_senior_claims(d, claims_store, details.get(claims_store["preference"].get(tk)))]
        fails += [(tk, "P/B", x) for x in check_negative_book(d, next(c["screener"] for c in idx["companies"] if c["ticker"] == tk))]
    fails += statement_corrections.check(statement_corrections.load_store(), details, {c["ticker"]: c.get("screener") or {} for c in idx["companies"]})
    fails += bond_updates.check(bond_updates.load_store(), details, {c["ticker"]: c.get("screener") or {} for c in idx["companies"]},
                                datetime.date.fromisoformat(idx["generatedAt"][:10]), statement_corrections.load_store().get("notOwnDebt"))
    due = bond_updates.unconfirmed(details)
    if due:
        print("REMINDER: matured bonds, look for a filing that shows the repayment:", ", ".join(due))
    fails += quarterly.check_all(details)
    fails += market_home.check(market_home.load(), idx["companies"], details)
    fails += ipo_tracker.check(ipo_tracker.load(ipo_tracker.IPO_PATH), ipo_tracker.load(ipo_tracker.INDEX_PATH), actions, details)
    if fails:
        for f in fails[:25]:
            print("PUBLISH CHECK FAIL:", f)
        raise SystemExit(f"ABORT: {len(fails)} publish check failure(s).")


def main(local=False):
    """Refresh in place, but restore every file if the refresh or a publish check fails."""
    idx_path = os.path.join(DATA_DIR, "index.json")
    with open(idx_path, encoding="utf-8") as f:
        originals = {idx_path: f.read()}
    for path in (corporate_actions.STORE_PATH, ipo_tracker.IPO_PATH, ipo_tracker.INDEX_PATH, market_home.MARKET_PATH):
        with open(path, encoding="utf-8") as f:
            originals[path] = f.read()
    for c in json.loads(originals[idx_path])["companies"]:
        path = os.path.join(ROOT, c["dataFile"])
        with open(path, encoding="utf-8") as f:
            originals[path] = f.read()
    try:
        refresh(local)
    except BaseException:
        for path, text in originals.items():
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
        print("Refresh failed: restored all data files.")
        raise


def refresh(local=False):
    idx_path = os.path.join(DATA_DIR, "index.json")
    idx = json.load(open(idx_path, encoding="utf-8"))
    tickers = [c["ticker"] for c in idx["companies"]]

    mcd_shares = {} if local else fetch_mcd_shares()
    if local:
        print("Local run: nothing is downloaded, prices stay as stored.")
    elif mcd_shares:
        print(f"Loaded {len(mcd_shares)} issued share counts from mcd.om.")
    else:
        print("Note: mcd.om share-count registry unavailable; using stored share counts (will alert if mismatch).")

    quotes = {}
    hists = {}
    with ThreadPoolExecutor(max_workers=4) as ex:
        for tk, q, h in [f.result() for f in as_completed([ex.submit(fetch_quote_and_hist, t) for t in ([] if local else tickers)])]:
            if q:
                quotes[tk] = q
            if h:
                hists[tk] = h

    missing_quotes = sorted(set(tickers) - set(quotes.keys()))
    missing_hists = sorted(set(tickers) - set(hists.keys()))
    print(f"Fetched live quotes for {len(quotes)}/{len(tickers)} companies.")
    print(f"Fetched chart histories for {len(hists)}/{len(tickers)} companies.")
    if missing_quotes and not local:
        print("MISSING QUOTES:", ", ".join(missing_quotes))
    if missing_hists and not local:
        print("MISSING HISTORIES:", ", ".join(missing_hists))
    if not local and len(quotes) < int(EXPECTED_MIN_COMPANIES * 0.9):
        raise SystemExit(f"ABORT: only {len(quotes)}/{len(tickers)} quotes returned from msx.om.")

    now_utc = datetime.datetime.now(datetime.timezone.utc)
    now_gst_dt = now_utc + datetime.timedelta(hours=4)
    now_gst = now_gst_dt.strftime("%Y-%m-%d %H:%M GST")
    today_date = now_gst_dt.date()
    ipo_store = ipo_tracker.load(ipo_tracker.IPO_PATH)
    store = corporate_actions.load_store() if local else update_action_store(tickers, today_date, ipo_store)
    fixes = statement_corrections.load_store()
    added = annual_years.load_store()
    bond_store = bond_updates.load_store()
    roe_store = return_on_equity.load_store()

    claims_store = load_claims()
    page = {c["ticker"]: os.path.join(ROOT, c["dataFile"]) for c in idx["companies"]}
    market_days = set()
    # Preference shares first: their price is part of the Enterprise Value of the company that issued them
    for entry in sorted(idx["companies"], key=lambda c: c.get("securityType") != "preference"):
        tk = entry["ticker"]
        q = quotes.get(tk)
        raw_h = hists.get(tk)
        path = os.path.join(ROOT, entry["dataFile"])
        d = json.load(open(path, encoding="utf-8"))
        annual_years.apply(d, added)
        statement_corrections.apply(d, fixes)
        corporate_actions.apply(d, store)
        return_on_equity.apply(d, roe_store)
        payout_ratio.apply(d, roe_store, store.get("noteShares"))
        statement_corrections.update_cards(d, fixes)
        sc = entry.setdefault("screener", {})
        bond_updates.apply(d, bond_store, today_date)
        statement_corrections.update_screener(sc, d)
        sc["hasBonds"] = bool((d.get("debtProfile") or {}).get("bonds"))
        st = d.get("statements") or {}
        ps = st.get("periods") or []
        lat = ps[-1]["key"] if ps else "FY2025"
        ann = [p["key"] for p in ps if not p.get("isYtd")]
        fy = ann[-1] if ann else "FY2025"
        inc = st.get("incomeStatement") or []
        bs = st.get("balanceSheet") or []

        # Refresh rolling 1-year price history from MSX chart data (never invent missing days)
        ser = d.get("series") or {}
        if raw_h:
            disp_d, full_d, pr_list, vol_list, s50, s200 = s.parse_hist_series(raw_h, sym=tk)
            if full_d and pr_list:
                ser["dates"] = disp_d
                ser["fullDates"] = full_d
                ser["prices"] = pr_list
                ser["volumes"] = vol_list
                ser["sma50"] = s50
                ser["sma200"] = s200
                d["series"] = ser
        hist_days, hist_prices, _ = s.parse_full_history(raw_h, sym=tk)

        market_days.update(hist_days)
        full_dates = ser.get("fullDates") or []
        ser_prices = [float(x) for x in (ser.get("prices") or []) if isinstance(x, (int, float)) and x > 0]
        last_trade_str = full_dates[-1] if full_dates else ""
        d["priceDate"] = last_trade_str
        entry["lastTradeDate"] = last_trade_str

        # Days since last trade using actual MSX fullDates[-1]
        days_since_trade = None
        if last_trade_str:
            try:
                days_since_trade = (today_date - datetime.date.fromisoformat(last_trade_str[:10])).days
            except Exception:
                days_since_trade = None

        # Only update lastUpdated when we actually got a fresh quote for this ticker
        if q:
            d["lastUpdated"] = now_gst

        # Share count check against mcd.om
        old_p = d.get("price") or 0.0
        old_mcap = d.get("marketCapOmr") or 0.0
        shares = (old_mcap / old_p) if (old_p > 0 and old_mcap > 0) else 0.0
        if shares == 0:
            shares = float(d.get("sharesOutRaw") or 0)  # exact count; needed when a dormant share trades again
        if shares == 0:
            for c in d.get("valuation", []):
                if c.get("label") == "Market Cap" and c.get("sub"):
                    m = re.search(r"([\d.]+)\s*([BMK])", c["sub"])
                    if m:
                        shares = float(m.group(1)) * {"B": 1e9, "M": 1e6, "K": 1e3}[m.group(2)]
                        break
        if tk in mcd_shares:
            flag = share_count_flag(d, mcd_shares[tk], today_date.isoformat())
            d.pop("shareCountFlag", None)
            if flag:
                d["shareCountFlag"] = flag
                print(f"SHARE COUNT ALERT: {tk} stored={flag['stored']:,} vs mcd.om={flag['mcd']:,} (flagged only; market cap unchanged)")

        vol_num = parse_vol(q.get("Volume")) if q else 0.0
        is_dormant = vol_num == 0 and (tk in DORMANT_KNOWN or (days_since_trade is not None and days_since_trade > 365))
        is_stale_quote = bool(days_since_trade is not None and days_since_trade > 30)
        d["staleQuote"] = is_stale_quote

        # Calendar-date returns: page, screener, PDF and CSV all read these values
        if raw_h or d.get("returns") is None or is_dormant or d.get("dormant"):
            d["returns"] = calendar_returns(hist_days or full_dates, hist_prices or ser_prices, dormant=is_dormant)
        set_screener_1y(sc, d["returns"])

        if is_dormant:
            d["dormant"] = True
            d["price"] = 0.0
            d["dayChange"] = 0.0
            d["dayChangePct"] = 0.0
            d["marketCapOmr"] = 0.0
            d["marketCapFmt"] = "—"
            entry["price"] = 0.0
            entry["dayChange"] = 0.0
            entry["dayChangePct"] = 0.0
            entry["marketCapOmr"] = 0.0
            entry["marketCapFmt"] = "—"
            sc["pe"] = sc["pb"] = sc["evToEbitda"] = None
            entry["pe"] = None
            blank_price_cards(d)
            value_holders(d, 0.0)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(d, f, ensure_ascii=False, separators=(",", ":"))
            continue
        if d.get("dormant"):
            print(f"NOTE: {tk} traded again; no longer dormant.")
            d["dormant"] = False
            for c in d.get("valuation", []):
                c.pop("reason", None)

        if q:
            new_p = pf(q.get("LTP"))
            if new_p is None or new_p == 0:
                new_p = pf(q.get("ClosePrice")) or 0.0
            new_pc = pf(q.get("PrevClose")) or 0.0
            # Before market open, MSX sets PrevClose == LTP; use last two closes from history when traded
            if new_p > 0 and vol_num > 0 and len(ser_prices) >= 2 and (new_pc == 0 or abs(new_p - new_pc) < 1e-6):
                hist_prev = ser_prices[-2]
                if hist_prev > 0 and abs(ser_prices[-1] - new_p) <= 0.002:
                    new_pc = hist_prev
            if new_p > 0 and new_pc > 0 and vol_num > 0:
                dc = round(new_p - new_pc, 3)
                dcp = round((dc / new_pc) * 100, 2)
            else:
                dc = 0.0
                dcp = 0.0
            d["price"] = new_p
            d["prevClose"] = new_pc
            d["dayChange"] = dc
            d["dayChangePct"] = dcp
            d["volume"] = str(q.get("Volume") or "0")
            d["volumeRaw"] = int(vol_num)
            to_raw = pf(q.get("Turnover"))
            if to_raw is not None and to_raw > 0:
                d["turnoverOmr"] = round(to_raw, 2)
                d["turnover"] = fmt_omr_large(to_raw)
            else:
                d["turnoverOmr"] = None
                d["turnover"] = "N/A"
        else:
            new_p = d.get("price") or 0.0
            dc = d.get("dayChange") or 0.0
            dcp = d.get("dayChangePct") or 0.0

        # Ensure single source of truth for 52W, 1Y return & annualized 1Y volatility from series.prices
        if ser_prices:
            d["low52w"] = round(min(ser_prices), 3)
            d["high52w"] = round(max(ser_prices), 3)
            if new_p > 0:
                d["low52w"] = round(min(d["low52w"], new_p), 3)
                d["high52w"] = round(max(d["high52w"], new_p), 3)
            if len(ser_prices) >= 20:
                import math
                rets = [(ser_prices[i] - ser_prices[i - 1]) / ser_prices[i - 1] for i in range(1, len(ser_prices)) if ser_prices[i - 1] > 0]
                if len(rets) >= 15:
                    mean_r = sum(rets) / len(rets)
                    var_r = sum((r - mean_r) ** 2 for r in rets) / (len(rets) - 1)
                    d["volatility"] = f"{math.sqrt(var_r * 252) * 100:.1f}%"

        new_mcap = (new_p * shares) if (new_p > 0 and shares > 0) else 0.0
        d["marketCapOmr"] = new_mcap
        d["marketCapFmt"] = fmt_omr_large(new_mcap) if new_mcap > 0 else "—"
        value_holders(d, new_p)

        nd_v, nci_v = net_debt_and_minority(d, new_mcap)

        eps_fy = get_row_val(inc, "eps", fy)
        eb_fy = get_row_val(inc, "ebitda", fy)
        if eb_fy is None:
            eb_fy = get_row_val(inc, "opProfit", fy)

        # Read BVPS directly from displayed card or latest statement nav row (NO hardcoded tickers!)
        disp_bvps = None
        for c in d.get("valuation", []):
            mb = re.search(r"Book Value/Sh:\s*OMR\s*([-\d.]+)", c.get("sub") or "")
            if mb and (c["label"].startswith("Price / Book") or disp_bvps is None):
                disp_bvps = float(mb.group(1))
        if disp_bvps is None:
            disp_bvps = statement_corrections.book_value(d) if ps else None

        new_pb = (new_p / disp_bvps) if (new_p > 0 and disp_bvps and disp_bvps > 0 and not d.get("pbUnverified")) else None
        no_book = bool(new_p > 0 and disp_bvps is not None and disp_bvps <= 0)  # losses have used up the shareholders' money
        new_pe = (new_p / eps_fy) if (new_p > 0 and isinstance(eps_fy, (int, float)) and eps_fy > 0) else None
        dps = d.get("dpsOmr") or 0.0
        new_dy = (dps / new_p * 100) if (new_p > 0 and dps > 0) else 0.0
        d["dividendYieldPct"] = round(new_dy, 2)

        preference = claims_store["preference"].get(tk)
        if preference:
            with open(page[preference], encoding="utf-8") as f:
                preference = json.load(f)
        bonds_v, pref_v, claim_parts = senior_claims(d, claims_store, preference)
        ev_v = (new_mcap + nd_v + nci_v + bonds_v + pref_v) if new_mcap > 0 else None
        d.pop("seniorClaims", None)
        if any(c["label"] == "Enterprise Value" for c in d.get("valuation", [])) and ev_v is not None:
            d["netDebtNumeric"] = round(nd_v, 2)
            d["minorityInterestNumeric"] = round(nci_v, 2)
            d["evNumeric"] = round(ev_v, 2)
            if claim_parts:
                d["seniorClaims"] = claim_parts

        for c in d.get("valuation", []):
            lbl = c.get("label") or ""
            if lbl == "Market Cap":
                c["value"] = fmt_omr_large(new_mcap) if new_mcap > 0 else "N/A"
            elif lbl == "Enterprise Value" and ev_v is not None:
                c["value"] = fmt_omr_large(ev_v)
                c["sub"] = f"Net Debt: {fmt_omr_large(nd_v)}" + "".join(
                    f" • {name}: {fmt_omr_large(v)}" for name, v in (("NCI", nci_v), ("Perpetual bonds", bonds_v), ("Preference shares", pref_v)) if v > 0)
            elif lbl.startswith("P/E Ratio") and c.get("value") != "Not meaningful":
                c["value"] = f"{new_pe:.2f}x" if new_pe is not None else "N/A"
            elif lbl.startswith("Price / Book") and not d.get("pbUnverified"):
                c["value"] = f"{new_pb:.2f}x" if new_pb is not None else "Not meaningful" if no_book else "N/A"
            elif lbl.startswith("EV / EBITDA"):
                if ev_v is not None and ev_v <= 0:
                    c["value"] = "Not meaningful"
                elif ev_v is not None and isinstance(eb_fy, (int, float)) and eb_fy > 0:
                    c["value"] = f"{ev_v / eb_fy:.2f}x"
                elif isinstance(eb_fy, (int, float)):
                    c["value"] = "N/A"  # a loss before interest, tax and depreciation gives no multiple
                if not d.get("pbUnverified"):
                    c["sub"] = f"P/B: {new_pb:.2f}x" if new_pb is not None else "P/B: Not meaningful" if no_book else "P/B: N/A"
            elif "dividend yield" in lbl.lower():
                c["value"] = f"{new_dy:.2f}%" if new_dy > 0 else "N/A"

        if new_p > 0 and isinstance(d.get("highlights"), list):
            d["highlights"] = [
                re.sub(
                    r"Market Capitalization of OMR\s+[\d.]+[BMK]",
                    f"Market Capitalization of {fmt_omr_large(new_mcap)}",
                    re.sub(r"OMR\s+\d+\.\d{3}/sh", f"OMR {new_p:.3f}/sh", h),
                )
                for h in d["highlights"]
            ]

        fix_last_volume(d)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, separators=(",", ":"))

        entry["price"] = new_p
        entry["dayChange"] = dc
        entry["dayChangePct"] = dcp
        entry["marketCapOmr"] = new_mcap
        entry["marketCapFmt"] = d["marketCapFmt"]
        pe_v = roe_v = pb_v = eveb_v = dy_v = None
        for c in d.get("valuation", []):
            l = c["label"].lower()
            v = c.get("value", "")
            sb = c.get("sub", "")
            if l.startswith("p/e ratio"):
                pe_v = pn(v)
            elif l.startswith("return on equity"):
                roe_v = pn(v)
            elif l.startswith("price / book"):
                pb_v = pn(v)
            elif l.startswith("ev / ebitda"):
                eveb_v = pn(v)
                m = re.search(r"P/B:\s*([\d.]+)x", sb)
                if m:
                    pb_v = float(m.group(1))
            elif "dividend yield" in l:
                dy_v = pn(v)
        sc["pe"] = round(pe_v, 2) if pe_v is not None else None
        sc["roePct"] = round(roe_v, 1) if roe_v is not None else None
        sc["pb"] = None if d.get("pbUnverified") else (round(pb_v, 2) if pb_v is not None else None)
        sc["evToEbitda"] = round(eveb_v, 2) if eveb_v is not None else None
        if dy_v is not None or sc.get("divYieldPct"):
            sc["divYieldPct"] = round(dy_v, 2) if dy_v is not None else None
        entry["pe"] = sc["pe"]

    # Ex-dates need the market's trading days, known once every chart history has been read
    before = json.dumps(store)
    corporate_actions.fill_ex_dates(store, market_days)
    if json.dumps(store) != before:
        corporate_actions.save_store(store)
        for entry in idx["companies"]:
            acts = store["companies"].get(entry["ticker"])
            path = os.path.join(ROOT, entry["dataFile"])
            d = json.load(open(path, encoding="utf-8"))
            if acts and d.get("corporateActions") != acts:
                d["corporateActions"] = acts
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(d, f, ensure_ascii=False, separators=(",", ":"))

    if local:
        with open(idx_path, "w", encoding="utf-8") as f:
            json.dump(idx, f, indent=2, ensure_ascii=False)
        run_publish_checks(idx)
        print(f"OK! Recalculated {len(idx['companies'])} companies (0 publish check failures).")
        return

    update_ipos(ipo_store, store, hists, {c["ticker"]: (c.get("lastTradeDate") or "")[:10] for c in idx["companies"]}, market_days, today_date, now_gst_dt.hour)

    idx["generatedAt"] = now_gst
    with open(idx_path, "w", encoding="utf-8") as f:
        json.dump(idx, f, indent=2, ensure_ascii=False)

    details = {}
    for c in idx["companies"]:
        with open(os.path.join(ROOT, c["dataFile"]), encoding="utf-8") as f:
            details[c["ticker"]] = json.load(f)
    market_home.refresh(idx["companies"], details, s.http_post_json, now_gst)

    run_publish_checks(idx)
    print(f"OK! Refreshed {len(idx['companies'])} companies to {now_gst} (0 publish check failures).")


if __name__ == "__main__":
    main(local="--local" in sys.argv[1:])
