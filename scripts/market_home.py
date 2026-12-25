#!/usr/bin/env python3
"""Market home page: index level, movers, most traded, 52-week highs and lows, sectors and latest disclosures.

Built during the daily refresh into data/market.json from the company pages' own figures. The page only displays it.
If anything here fails, the last good version stays, marked delayed, and the price refresh continues.
"""

import datetime
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MARKET_PATH = os.path.join(ROOT, "data", "market.json")
MSX = "https://www.msx.om/"
MIN_TURNOVER = 1000
TOP = 5
DISCLOSURES = 10
MIN_NEWS_FEEDS = 0.8  # share of company feeds that must answer before the disclosure list is replaced


def load(path=MARKET_PATH):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save(market, path=MARKET_PATH):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(market, f, ensure_ascii=False, indent=1)


def num(text):
    return float(str(text).replace(",", ""))


def fetch_summary(post):
    """MSX's own market summary, with the date it belongs to."""
    s = post(MSX + "api.aspx/MarketToday", {}, MSX)["d"][0]
    time.sleep(1)
    t = post(MSX + "api.aspx/MarketTodayDateTime", {}, MSX)["d"][0]
    day = datetime.datetime.strptime(t["AsOnDateEn"], "%b %d, %Y").date().isoformat()
    return {"date": day, "time": t["AsOnTimeEn"], "open": (s.get("StatusEn") or "").strip().lower() == "open",
            "level": num(s["MSX30"]), "change": num(s["ChangeValue"]), "changePct": num(s["Change"]), "turnoverOmr": num(s["Turnover"]), "volume": int(num(s["Volume"])), "trades": int(num(s["Trades"])),
            "basis": "Reported", "source": MSX}


def fetch_news(post, companies):
    """The latest notices of every company, or None when too few feeds answered."""
    def one(c):
        time.sleep(0.3)
        try:
            rows = post(MSX + "snapshot.aspx/SnapNews", {"Symbol": c["ticker"]}, f"{MSX}snapshot.aspx?s={c['ticker']}", timeout=12, retries=1)["d"]
            return [{**x, "symbol": c["ticker"], "name": c["name"]} for x in rows or []]
        except Exception:
            return None
    with ThreadPoolExecutor(max_workers=3) as ex:
        got = [r for r in ex.map(one, companies) if r is not None]
    print(f"Fetched disclosure feeds for {len(got)}/{len(companies)} companies.")
    return [x for r in got for x in r] if len(got) >= MIN_NEWS_FEEDS * len(companies) else None


def latest_disclosures(rows):
    out = {}
    for x in rows:
        title = " ".join((x.get("TitleEn") or "").split())
        try:
            when = datetime.datetime.strptime(x["DateTime"], "%b %d, %Y %I:%M %p")
        except (KeyError, TypeError, ValueError):
            continue
        if title and str(x.get("NewsID") or "").isdigit():
            out[x["NewsID"]] = {"id": x["NewsID"], "ticker": x["symbol"], "name": x["name"], "title": title, "time": when.strftime("%Y-%m-%d %H:%M"),
                                "url": f"{MSX}details.aspx?b1=News&t=News&i={x['NewsID']}"}
    return sorted(out.values(), key=lambda d: (d["time"], int(d["id"])), reverse=True)[:DISCLOSURES]


def compute(companies, details):
    """Everything taken from the company pages: movers, most traded, highs, lows and sectors."""
    active = [c for c in companies if c["securityType"] == "ordinary" and not details[c["ticker"]].get("dormant") and (c.get("price") or 0) > 0]
    date_of = lambda c: (details[c["ticker"]].get("priceDate") or "")[:10]
    day = max(date_of(c) for c in active)
    value = lambda c: details[c["ticker"]].get("turnoverOmr") or 0
    traded = [c for c in active if date_of(c) == day and (details[c["ticker"]].get("volumeRaw") or 0) > 0]
    row = lambda c: {"ticker": c["ticker"], "name": c["name"], "price": c["price"], "changePct": c["dayChangePct"], "turnoverOmr": value(c)}
    moved = [c for c in traded if value(c) >= MIN_TURNOVER]
    top = lambda rows, key: [row(c) for c in sorted(rows, key=key)[:TOP]]
    ranged = [c for c in traded if details[c["ticker"]]["high52w"] > details[c["ticker"]]["low52w"]]
    by_name = lambda rows: [row(c) for c in sorted(rows, key=lambda c: -value(c))]
    sectors = []
    for name in sorted({c["sectorGroup"] for c in active}):
        group = [c for c in active if c["sectorGroup"] == name and c.get("marketCapOmr")]
        now = sum(c["marketCapOmr"] for c in group)
        # A share that did not trade that day counts as unchanged
        moves = {c["ticker"]: details[c["ticker"]] for c in group if c in traded and details[c["ticker"]].get("prevClose")}
        before = sum(c["marketCapOmr"] * (moves[c["ticker"]]["prevClose"] / c["price"] if c["ticker"] in moves else 1) for c in group)
        if before:
            sectors.append({"name": name, "changePct": round((now / before - 1) * 100, 2), "marketCapOmr": round(now), "previousCapOmr": round(before), "companies": len(group), "traded": len(moves)})
    return {
        "date": day, "listed": len(active), "traded": len(traded), "eligible": len(moved), "turnoverOmr": round(sum(value(c) for c in traded)),
        "gainers": top([c for c in moved if c["dayChangePct"] > 0], lambda c: (-c["dayChangePct"], -value(c))),
        "losers": top([c for c in moved if c["dayChangePct"] < 0], lambda c: (c["dayChangePct"], -value(c))),
        "mostTraded": top([c for c in traded if value(c) > 0], lambda c: -value(c)),
        "highs": by_name([c for c in ranged if c["price"] >= details[c["ticker"]]["high52w"]]),
        "lows": by_name([c for c in ranged if c["price"] <= details[c["ticker"]]["low52w"]]),
        "sectors": sorted(sectors, key=lambda x: -x["changePct"]),
    }


def check(market, companies, details):
    """Publish check. A delayed version belongs to an older session, so it only has to say so."""
    fails = []
    bad = lambda why: fails.append(("market", "home page", why))
    if market.get("delayed"):
        if not market.get("delayedReason"):
            bad("delayed without a reason")
        return fails
    now = compute(companies, details)
    for k, v in now.items():
        if market.get(k) != v:
            bad(f"{k} differs from the company pages")
    ix = market["index"]
    if ix["date"] != market["date"]:
        bad(f"MSX 30 is for {ix['date']}, prices are for {market['date']}")
    if abs(ix["change"] / (ix["level"] - ix["change"]) * 100 - ix["changePct"]) > 0.011:
        bad("MSX 30 level, change and percentage do not agree")
    news = market["disclosures"]
    if len(news) != DISCLOSURES or [n["time"] for n in news] != sorted((n["time"] for n in news), reverse=True):
        bad("disclosures are missing or out of order")
    if any(n["ticker"] not in details or not n["url"].startswith(MSX) for n in news):
        bad("a disclosure has no company or msx.om link")
    return fails


def refresh(companies, details, post, now_gst):
    """Build data/market.json. Never raises: on any problem the last good version stays, marked delayed."""
    try:
        old = load()
    except (OSError, ValueError):
        old = {}
    try:
        market = {"updated": now_gst, **compute(companies, details), "minTurnoverOmr": MIN_TURNOVER, "index": fetch_summary(post)}
        rows = fetch_news(post, companies)
        if rows is None:
            market["disclosures"], market["disclosuresAsOf"] = old["disclosures"], old["disclosuresAsOf"]
        else:
            market["disclosures"], market["disclosuresAsOf"] = latest_disclosures(rows), now_gst
        fails = check(market, companies, details)
        if fails:
            raise ValueError("; ".join(f[2] for f in fails[:3]))
        share = market["turnoverOmr"] / market["index"]["turnoverOmr"] if market["index"]["turnoverOmr"] else 0
        print(f"Market home page: {market['date']}, turnover is {share:.1%} of the MSX total.")
    except Exception as e:
        print(f"Note: market home page not updated ({type(e).__name__}: {e}); keeping the last good version.")
        if not old:
            return
        if not old.get("delayed") and not check(old, companies, details):
            return  # prices have not changed since, so the stored version is still current
        market = {**old, "delayed": True, "delayedReason": f"The update of {now_gst} did not complete"}
    save(market)
