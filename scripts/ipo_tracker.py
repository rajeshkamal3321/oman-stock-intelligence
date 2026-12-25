#!/usr/bin/env python3
"""IPO tracker: returns against the offer price for MSX listings since January 2022.

data/ipos.json holds the offer terms (entered by hand from the prospectus and MSX notices), the MSX closes
each return uses, and the results. data/indices.json holds official MSX 30 closes. This is the only place
IPO returns are calculated: the page, the CSV export and the checks read the stored results.
"""

import calendar
import datetime
import json
import os

from corporate_actions import DONE, factor_since, share_steps

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
IPO_PATH = os.path.join(ROOT, "data", "ipos.json")
INDEX_PATH = os.path.join(ROOT, "data", "indices.json")
MSX_DOCS = "https://www.msx.om/MSM"
# The regulator and the companies' own sites, for the subscription level and a stated amount raised only.
RESULT_DOCS = ("https://fsa.gov.om/", "https://oqep.om/files/", "https://assets.oq.com/-/media/oq/files/")
INDEX_URL = "https://www.msx.om/performance-chart-data.aspx?i="
INDICES = ("MSX30", "MSXTR")  # price index, total return index
HORIZONS = (("first", 0), ("1m", 1), ("6m", 6), ("1y", 12), ("latest", None))
MAX_CLOSE_AGE_DAYS = 30
MAX_INDEX_AGE_DAYS = 7
FACTS = ("listingDate", "offerPrice", "retailPrice", "sharesOffered", "totalShares", "pctSold", "offerType",
         "sellers", "amountRaised", "subscription")


def load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save(obj, path):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1 if path == IPO_PATH else None,
                  separators=None if path == IPO_PATH else (",", ":"))


def add_months(day, months):
    y, m = divmod(day.year * 12 + day.month - 1 + months, 12)
    return datetime.date(y, m + 1, min(day.day, calendar.monthrange(y, m + 1)[1]))


def age(earlier, later):
    return (datetime.date.fromisoformat(later) - datetime.date.fromisoformat(earlier)).days


def daily_closes(raw, until):
    """{day: close} from an MSX chart response, up to and including `until`. The last value of a day is its close."""
    out = {}
    for r in raw or []:
        try:
            v = float(r.get("Value"))
        except (TypeError, ValueError):
            continue
        if v > 0 and r["Date"][:10] <= until:
            out[r["Date"][:10]] = v
    return out


def pick_closes(listing, closes, as_of):
    """The MSX close used for each period: the last one on or before the calendar date, at most 30 days older."""
    days = sorted(d for d in closes if d >= listing)
    out = {}
    for key, months in HORIZONS:
        target = as_of if months is None else add_months(datetime.date.fromisoformat(listing), months).isoformat()
        row = {"target": target}
        if target > as_of:
            row["reason"] = f"Not due until {target}"
        elif key == "first":
            if listing in closes:
                row.update(date=listing, close=closes[listing])
            else:
                row["reason"] = f"No trade on the listing day ({listing})"
        else:
            day = next((d for d in reversed(days) if d <= target), None)
            if day is None:
                row["reason"] = f"No trade between {listing} and {target}"
            elif age(day, target) > MAX_CLOSE_AGE_DAYS:
                row["reason"] = f"No trade in the {MAX_CLOSE_AGE_DAYS} days up to {target}: last close was {day}"
            else:
                row.update(date=day, close=closes[day])
        out[key] = row
    return out


def dividends_until(ipo, actions, steps, end):
    """(dividends per share of today's share count, count, reason they cannot be totalled)."""
    total, n = 0.0, 0
    undated = {u["id"]: u for u in ipo.get("undatedDividends") or []}
    for a in actions or []:
        if a.get("type") != "cash" or a.get("status") in ("Cancelled", "Proposed"):
            continue
        if not a.get("exDate"):
            u = undated.get(a["id"])
            if a.get("recordDate") and a["recordDate"] >= end:
                continue  # not yet ex-dividend
            if u is None:
                return None, 0, "MSX lists a dividend without a date"
            if end < u["from"]:
                continue
            if not u.get("until") or end < u["until"]:
                return None, 0, u["reason"]
        elif not ipo["listingDate"] < a["exDate"] <= end:
            continue
        if a["status"] not in DONE:
            return None, 0, "A dividend in this period is not confirmed"
        f, _ = factor_since(steps, a.get("recordDate") or end, include_day=True)
        total += a["cash"] / f
        n += 1
    return round(total, 6), n, None


def index_return(series, listing, end):
    """Index change from the last close before the listing day to the close on (or just before) `end`."""
    rows = list(zip((series or {}).get("dates") or [], (series or {}).get("values") or []))
    start = next(((d, v) for d, v in reversed(rows) if d < listing), None)
    stop = next(((d, v) for d, v in reversed(rows) if d <= end), None)
    if not start or not stop or age(start[0], listing) > 2 * MAX_INDEX_AGE_DAYS or age(stop[0], end) > MAX_INDEX_AGE_DAYS:
        return {"pct": None, "reason": f"No official index close for {listing} to {end}"}
    return {"pct": round((stop[1] / start[1] - 1) * 100, 2), "startDate": start[0], "start": start[1], "endDate": stop[0], "end": stop[1]}


def results(ipo, actions, indices):
    """Returns for every period, per share of today's share count, from the price retail investors paid."""
    steps = [s for s in share_steps(actions) if s[0] >= ipo["listingDate"]]
    paid = ipo["facts"]["retailPrice"]["value"]
    base_factor, _ = factor_since(steps, "")
    base = paid / base_factor
    out = {}
    for key, _ in HORIZONS:
        c = ipo["closes"][key]
        if c.get("close") is None:
            out[key] = {"price": {"pct": None, "reason": c["reason"]}}
            continue
        f, _ = factor_since(steps, c["date"], include_day=True)
        close = c["close"] / f
        row = {"date": c["date"], "base": round(base, 6), "close": round(close, 6),
               "price": {"pct": round((close / base - 1) * 100, 2)}, "msx30": index_return(indices.get("MSX30"), ipo["listingDate"], c["date"])}
        div, n, why = dividends_until(ipo, actions, steps, c["date"])
        row["total"] = {"pct": None, "reason": why} if why else {"pct": round(((close + div) / base - 1) * 100, 2), "dividends": div, "count": n}
        row["msxtr"] = index_return(indices.get("MSXTR"), ipo["listingDate"], c["date"])
        out[key] = row
    return out


def actions_for(ipo, action_store):
    """The company's stored corporate actions, or the IPO's own list when it has no company page."""
    return ipo["actions"] if "actions" in ipo else action_store["companies"].get(ipo["ticker"]) or []


def update(store, indices, action_store, hists, last_days, index_raw, as_of):
    """Refresh closes, index history and results in place. Missing downloads keep the stored values."""
    for name in INDICES:
        got = daily_closes(index_raw.get(name), as_of)
        old = indices.get(name) or {"dates": [], "values": []}
        merged = {**dict(zip(old["dates"], old["values"])), **{d: v for d, v in got.items() if d >= indices["from"]}}
        days = sorted(merged)
        indices[name] = {"dates": days, "values": [merged[d] for d in days]}
    for ipo in store["ipos"]:
        raw = hists.get(ipo["ticker"])
        until = last_days.get(ipo["ticker"]) or as_of
        closes = daily_closes(raw, until)
        if closes:
            ipo["closes"] = pick_closes(ipo["listingDate"], closes, as_of)
        ipo["results"] = results(ipo, actions_for(ipo, action_store), indices)
    store["asOf"] = as_of


def check(store, indices, action_store, details):
    """Publish check: sourced offer terms, amounts that add up, and results that follow from the stored closes."""
    fails = []
    for ipo in store["ipos"]:
        bad = lambda why: fails.append((ipo["ticker"], "ipo", why))
        facts, docs = ipo["facts"], ipo["docs"]
        for name, d in docs.items():
            if not d["url"].startswith((MSX_DOCS, *RESULT_DOCS)) or not d.get("date"):
                bad(f"{d['label']} is not a dated document from an approved source")
            elif not d["url"].startswith(MSX_DOCS) and any(f.get("doc") == name for k, f in facts.items() if k not in ("subscription", "amountRaised")):
                bad(f"{d['label']} may only be the source of the subscription level or amount raised")
        for k in FACTS:
            f = facts.get(k)
            if not f or (f.get("value") is None and not f.get("reason")):
                bad(f"{k} has neither a value nor a reason")
            elif f.get("value") is not None:
                if f.get("basis") not in ("Reported", "Calculated"):
                    bad(f"{k} is not labelled Reported or Calculated")
                if f.get("basis") == "Reported" and (f.get("doc") not in docs or not f.get("page")):
                    bad(f"{k} has no source page")
                if f.get("basis") == "Calculated" and not f.get("formula"):
                    bad(f"{k} has no formula")
                if any(n not in docs for n in f.get("also", [])):
                    bad(f"{k} names a second source that is not listed")
        v = lambda k: (facts.get(k) or {}).get("value")
        if v("listingDate") != ipo["listingDate"] or ipo["listingDate"] < store["from"]:
            bad("listing date is inconsistent or before the tracker starts")
        if abs(v("sharesOffered") / v("totalShares") * 100 - v("pctSold")) > 0.06:
            bad("percentage sold does not match the share counts")
        if v("sellers") and abs(sum(x["shares"] for x in v("sellers")) - v("sharesOffered")) > 1:
            bad("sellers' shares do not add up to the shares offered")
        groups = ipo.get("tranches") or []
        if groups and sum(g["shares"] for g in groups) != v("sharesOffered"):
            bad("investor groups do not add up to the shares offered")
        gross = facts["amountRaised"].get("gross")
        if gross is not None:
            # The seller states the total after a discount, but not the split between investor groups.
            if facts["amountRaised"].get("basis") != "Reported" or groups or abs(gross - v("offerPrice") * v("sharesOffered")) > 1:
                bad("amount before the discount is not offer price x shares offered")
            if not v("retailPrice") * v("sharesOffered") < v("amountRaised") < gross:
                bad("amount raised is outside what the two prices allow")
        elif v("retailPrice") != v("offerPrice") and not groups and v("amountRaised") is not None:
            bad("amount raised needs the split between investor groups")
        elif v("amountRaised") is not None:
            want = sum(g["shares"] * g["price"] for g in groups) if groups else v("offerPrice") * v("sharesOffered")
            if abs(want - v("amountRaised")) > 1:
                bad(f"offer price x shares gives {want:.0f}, not {v('amountRaised'):.0f}")
        for key, _ in HORIZONS:
            c = ipo["closes"].get(key) or {}
            if c.get("close") is None and not c.get("reason"):
                bad(f"{key} has no close and no reason")
            elif c.get("close") is not None and not (ipo["listingDate"] <= c["date"] <= c["target"] <= store["asOf"] and age(c["date"], c["target"]) <= MAX_CLOSE_AGE_DAYS):
                bad(f"{key} uses a close outside its period")
        if ipo["results"] != results(ipo, actions_for(ipo, action_store), indices):
            bad("stored returns do not follow from the stored closes")
        d, last = details.get(ipo["ticker"]), ipo["results"]["latest"]
        if ("actions" in ipo) == bool(d):
            bad("company page flag is wrong")
        if d and last.get("close"):
            ser = d["series"]
            if ser["fullDates"][-1][:10] != last["date"] or abs(ser["prices"][-1] - last["close"]) > 0.0006:
                bad(f"latest close {last['close']} on {last['date']} differs from the company page")
    for name in INDICES:
        s = indices[name]
        if len(s["dates"]) != len(s["values"]) or s["dates"] != sorted(set(s["dates"])) or min(s["values"]) <= 0:
            fails.append((name, "index", "history is not in order"))
        jumps = [d for d, a, b in zip(s["dates"][1:], s["values"], s["values"][1:]) if abs(b / a - 1) > 0.1]
        if jumps:
            fails.append((name, "index", f"moves more than 10% on {jumps[0]}"))
    return fails
