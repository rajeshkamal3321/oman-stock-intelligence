"""Calculations shared by the full sync, the daily refresh, the publish checks and the tests.

Keep each formula here only, so the page, screener, PDF and CSV can never disagree.
"""

import calendar
import datetime
import re

RETURN_PERIODS = (("1m", 1), ("3m", 3), ("6m", 6), ("1y", 12))
MAX_BASE_AGE_DAYS = 30  # an older close is not a fair price for the target date (same limit as staleQuote)


def bank_cost_to_income(op_inc, op_ex, impairment):
    """(Total operating expenses - impairment) / operating income, in %.

    MSX bank filings include impairment in "Total operating expenses". Returns None when the
    filing's impairment is unknown, so the ratio is never shown on a different basis.
    """
    if op_inc is None or op_ex is None or impairment is None or op_inc <= 0:
        return None
    return round((abs(op_ex) - impairment) / op_inc * 100.0, 1)


def bank_pre_provision_margin(op_inc, op_ex, impairment):
    """(Operating income - operating expenses excluding impairment) / operating income, in %."""
    if op_inc is None or op_ex is None or impairment is None or op_inc <= 0:
        return None
    return round((op_inc - abs(op_ex) + impairment) / op_inc * 100.0, 1)


def months_before(day, months):
    """Same day of the month `months` earlier (or that month's last day)."""
    y, m = divmod(day.year * 12 + day.month - 1 - months, 12)
    m += 1
    return datetime.date(y, m, min(day.day, calendar.monthrange(y, m)[1]))


def calendar_returns(days, prices, dormant=False):
    """1M/3M/6M/1Y price returns on calendar dates, measured from the last trading day.

    The starting price is the last MSX close on or before the target date, and at most
    MAX_BASE_AGE_DAYS older than it (prices are adjusted for splits and bonus shares; dividends are not included). `days` are ascending ISO dates; pass the
    full MSX history, since the last close before the target can be older than one year.
    """
    if not days or not prices:
        why = "No price history on msx.om"
        return {"asOf": None, **{k: {"pct": None, "reason": why} for k, _ in RETURN_PERIODS}}
    as_of = days[-1][:10]
    out = {"asOf": as_of}
    end = datetime.date.fromisoformat(as_of)
    for key, months in RETURN_PERIODS:
        target = months_before(end, months).isoformat()
        if dormant:
            out[key] = {"pct": None, "reason": f"No current price: last traded {as_of}"}
            continue
        i = next((i for i in range(len(days) - 1, -1, -1) if days[i][:10] <= target), None)
        if i is None:
            out[key] = {"pct": None, "reason": f"No price on or before {target}: price history starts {days[0][:10]}"}
            continue
        if (datetime.date.fromisoformat(target) - datetime.date.fromisoformat(days[i][:10])).days > MAX_BASE_AGE_DAYS:
            out[key] = {"pct": None, "reason": f"No trade in the {MAX_BASE_AGE_DAYS} days up to {target}: last close before then was {days[i][:10]}"}
            continue
        out[key] = {
            "pct": round((prices[-1] / prices[i] - 1.0) * 100.0, 2),
            "targetDate": target,
            "baseDate": days[i][:10],
            "basePrice": prices[i],
        }
    return out


def check_returns(d, screener):
    """Return a list of problems with a company's stored returns (empty when correct)."""
    fails = []
    ser = d.get("series") or {}
    days = [x[:10] for x in ser.get("fullDates") or []]
    prices = ser.get("prices") or []
    ret = d.get("returns") or {}
    if ret.get("asOf") != (days[-1] if days else None):
        fails.append(f"returns asOf {ret.get('asOf')} is not the last trading day")
    for key, months in RETURN_PERIODS:
        r = ret.get(key) or {}
        if r.get("pct") is None:
            if not r.get("reason"):
                fails.append(f"{key} return is empty without a reason")
            elif days and not d.get("dormant"):
                target_day = months_before(datetime.date.fromisoformat(days[-1]), months)
                oldest_ok = (target_day - datetime.timedelta(days=MAX_BASE_AGE_DAYS)).isoformat()
                if any(oldest_ok <= x <= target_day.isoformat() for x in days):
                    fails.append(f"{key} return is N/A although a price exists")
            continue
        if d.get("dormant"):
            fails.append(f"{key} return shown for a dormant share")
            continue
        if not days or not prices:
            fails.append(f"{key} return without price history")
            continue
        target_day = months_before(datetime.date.fromisoformat(days[-1]), months)
        target, oldest_ok = target_day.isoformat(), (target_day - datetime.timedelta(days=MAX_BASE_AGE_DAYS)).isoformat()
        in_window = [i for i, x in enumerate(days) if x <= target]
        if r.get("targetDate") != target or not r.get("baseDate") or not oldest_ok <= r["baseDate"] <= target:
            fails.append(f"{key} return uses the wrong start date")
        elif in_window and (days[in_window[-1]] != r["baseDate"] or prices[in_window[-1]] != r["basePrice"]):
            fails.append(f"{key} return does not start from the last close on or before {target}")
        elif not in_window and r["baseDate"] >= days[0]:
            fails.append(f"{key} return start date is not in the price history")
        if not r.get("basePrice") or abs((prices[-1] / r["basePrice"] - 1.0) * 100.0 - r["pct"]) > 0.15:
            fails.append(f"{key} return does not match its prices")
    y = ret.get("1y") or {}
    if screener.get("perf1yPct") != y.get("pct") or screener.get("perf1yReason") != y.get("reason"):
        fails.append("screener 1Y return differs from the company page")
    return fails


def check_bank_ratios(d):
    """Return a list of problems with a bank's cost-to-income figures (empty when correct)."""
    st = d.get("statements") or {}
    if st.get("template") != "banking" and d.get("sectorGroup") != "Banking":
        return []

    def vals(section, key):
        return next((r.get("values") or {} for r in st.get(section) or [] if r.get("key") == key), {})

    inc, ex, imp = (vals("incomeStatement", k) for k in ("opInc", "opEx", "impairment"))
    pbt = vals("incomeStatement", "profitBeforeTax")
    cir, ppm = vals("keyStats", "cir"), vals("keyStats", "preProvMargin")
    fails = []
    for p in [x["key"] for x in st.get("periods") or []]:
        i, e, m, b = inc.get(p), ex.get(p), imp.get(p), pbt.get(p)
        if cir.get(p) != bank_cost_to_income(i, e, m):
            fails.append(f"{p} cost-to-income {cir.get(p)} != {bank_cost_to_income(i, e, m)}")
        if ppm.get(p) != bank_pre_provision_margin(i, e, m):
            fails.append(f"{p} pre-provision margin {ppm.get(p)} != {bank_pre_provision_margin(i, e, m)}")
        # The stored total must be the filed one (including impairment), or the ratio would deduct it twice
        if None not in (i, e, b) and abs(i - abs(e) - b) > max(2000.0, 0.001 * abs(i)):
            fails.append(f"{p} operating income - operating expenses != profit before tax")
    for c in d.get("valuation") or []:
        mt = re.search(r"Cost/Inc \(FY(\d\d)\): ([\d.]+)%", c.get("sub") or "")
        if mt and cir.get(f"FY20{mt.group(1)}") != float(mt.group(2)):
            fails.append(f"card cost-to-income {mt.group(2)}% differs from the statements")
    return fails


def check_sector_figures(figures, details):
    """Problems with data/sector_figures.json: every figure needs a unit, basis, filing link and page, or a reason."""
    out = []
    power = [t for t, d in details.items() if d.get("sector") in ("Services • Energy", "Energy & Utilities • Power Generation (IPP)")]
    banks = [t for t, d in details.items() if d.get("sectorGroup") == "Banking"]
    finance = [t for t, d in details.items() if d.get("sector") == "Financials • Finance"]

    def sourced(name, x, period):
        src = ((details[name].get("statements") or {}).get("periodSources") or {}).get(period) or {}
        if not str(x.get("url") or "").startswith("https://www.msx.om/") or x["url"] != src.get("url"):
            out.append((name, f"{period} link is not that period's MSX filing"))
        if not x.get("pdf") or not isinstance(x.get("page"), int):
            out.append((name, f"{period} has no PDF page"))

    for t in banks:
        for key, low, high in (("car", 8, 40), ("npl", 0, 30)):
            vals = ((figures.get("banks") or {}).get(t) or {}).get(key) or {}
            for p in ("FY2025", "Q26_CUR"):
                if p not in vals:
                    out.append((t, f"{key} {p} is missing"))
            for p, x in vals.items():
                if not isinstance(x.get("value"), (int, float)) or not low < x["value"] < high:
                    out.append((t, f"{key} {p} is implausible: {x.get('value')}"))
                if x.get("unit") != "%" or x.get("basis") != "Reported" or not x.get("line"):
                    out.append((t, f"{key} {p} has no unit, basis or filing line"))
                sourced(t, x, p)
    for t in finance:
        held = {r["key"]: r["values"] for r in details[t]["statements"]["balanceSheet"] if "values" in r}
        periods = details[t]["statements"]["periods"]
        stages = ((figures.get("finance") or {}).get(t) or {}).get("stages") or {}
        # The newest audited year and the latest part-year are the ones the page and the comparison show first
        needed = {next(p["key"] for p in reversed(periods) if not p.get("isYtd")), periods[-1]["key"]}
        for p in sorted(needed - set(stages)):
            out.append((t, f"loan stages {p} are missing"))
        for p, x in stages.items():
            parts = [x.get(k) for k in ("stage1", "stage2", "stage3", "total", "provision")]
            if not all(isinstance(v, (int, float)) and v >= 0 for v in parts) or not x.get("total"):
                out.append((t, f"loan stages {p} are incomplete"))
                continue
            if x.get("unit") != "OMR" or x.get("basis") != "Reported" or not x.get("line"):
                out.append((t, f"loan stages {p} have no unit, basis or filing line"))
            if sum(parts[:3]) != x["total"]:
                out.append((t, f"loan stages {p} do not add up to the total in the filing"))
            other = x.get("otherProvision") or 0
            if other and not x.get("note"):
                out.append((t, f"loan stages {p} have a provision for other items without a note"))
            # Filed in thousands, so the net amount may differ from the balance sheet by rounding only
            net = x["total"] - x["provision"] - (x.get("reserveInterest") or 0) + other
            if abs(net - (held.get("loans", {}).get(p) or 0)) > 1000:
                out.append((t, f"loan stages {p} less provisions do not match the loans on the balance sheet"))
            sourced(t, x, p)
        for p in periods:
            eq, perp, total = (held.get(k, {}).get(p["key"]) for k in ("equity", "tier1Securities", "totalEquity"))
            if None not in (eq, total) and abs(eq + (perp or 0) - total) > 2000:
                out.append((t, f"{p['key']} shareholders' equity and perpetual bonds do not add up to total equity"))
    for t in power:
        x = (figures.get("contracts") or {}).get(t)
        if not x:
            out.append((t, "contract expiry is missing"))
        elif not x.get("until"):
            if not x.get("reason") or x.get("value") != "N/A":
                out.append((t, "contract expiry is empty without a reason"))
        else:
            if x.get("basis") not in ("Reported", "Calculated") or (x["basis"] == "Calculated" and not x.get("formula")):
                out.append((t, "contract expiry has no basis or formula"))
            sourced(t, x, x.get("period"))
    return out


def check_compared_cards(d, screener):
    """The comparison reads the overview cards, so the cards must equal the screener, including which ones are empty."""
    out = []
    for prefix, key in (("P/E Ratio", "pe"), ("Return on Equity", "roePct"), ("EV / EBITDA", "evToEbitda"), ("Cash Dividend Yield", "divYieldPct")):
        card = next((m for m in d.get("valuation", []) if m["label"].startswith(prefix)), None)
        if card is None:
            continue
        num = None
        try:
            num = float(card["value"].replace(",", "").rstrip("x%"))
        except ValueError:
            pass
        shown = screener.get(key)
        if key == "divYieldPct":
            num, shown = num or 0, shown or 0
        if (num is None) != (shown is None) or (num is not None and abs(num - shown) > 0.0501):
            out.append(f"{prefix} is {card['value']} on the page but {shown} in the screener")
    return out


NETTED = "bankNetted"  # row with bank borrowing that a filing takes off cash; Total Debt includes it


def net_debt_and_minority(d, market_cap):
    """Net debt and minority interests behind Enterprise Value: (net debt, minority interest).

    Net debt is the latest balance sheet's debt and leases less cash; a period without a cash figure is skipped.
    Cash is before any overdraft that the filing takes off it, because debt includes that overdraft.
    Minority interest is total equity less shareholders' equity and any perpetual bonds filed outside it, at the
    year end. It is left out up to 5% of market cap.
    """
    st = d.get("statements") or {}
    periods = st.get("periods") or []
    held = {r["key"]: r["values"] for r in st.get("balanceSheet") or [] if "values" in r}
    get = lambda key, p: held.get(key, {}).get(p)
    net = next(((get("debt", p["key"]) or 0.0) - get("cash", p["key"]) - (get(NETTED, p["key"]) or 0) for p in reversed(periods) if get("cash", p["key"]) is not None), 0.0)
    year = next((p["key"] for p in reversed(periods) if not p.get("isYtd")), None)
    total, own, bonds = get("totalEquity", year), get("equity", year), get("tier1Securities", year) or 0.0
    if total is None or own is None or market_cap <= 0:
        return net, 0.0
    gap = total - own
    minority = gap - bonds if gap >= bonds * 0.98 else gap  # a smaller gap means the bonds are inside shareholders' equity
    return net, minority if minority > 0.05 * market_cap else 0.0


def senior_claims(d, store, preference=None):
    """What ranks before ordinary shareholders in Enterprise Value, besides debt and minority interests.

    Returns (perpetual bonds, preference shares, the figures behind them for the popup). Perpetual bonds are the
    latest balance sheet's; preference shares are valued at their own last MSX price. `preference` is the page data
    of the company's preference share.
    """
    tk, st, parts = d["ticker"], d.get("statements") or {}, {}
    entry = (store.get("perpetual") or {}).get(tk)
    held = next((r["values"] for r in st.get("balanceSheet") or [] if r.get("key") == "tier1Securities"), {})
    if entry:
        parts["perpetual"] = {"value": float(entry["value"]), **{k: entry[k] for k in ("period", "line", "pdf", "page", "url")}}
    else:
        p = next((x["key"] for x in reversed(st.get("periods") or []) if held.get(x["key"]) is not None), None)
        if p and held[p] > 0:
            parts["perpetual"] = {"value": float(held[p]), "period": p}
    if preference:
        prices, days = preference["series"]["prices"], preference["series"]["fullDates"]
        price = preference.get("price") or prices[-1]
        parts["preference"] = {"value": round(price * preference["sharesOutRaw"], 2), "ticker": preference["ticker"], "price": price,
                               "shares": preference["sharesOutRaw"], "date": days[-1], "url": preference["msxUrl"]}
    amount = lambda k: parts.get(k, {}).get("value", 0.0)
    return amount("perpetual"), amount("preference"), parts


def check_senior_claims(d, store, preference=None):
    """Enterprise Value must hold every claim before ordinary shareholders, from the filing and price in use."""
    if d.get("evNumeric") is None or d.get("dormant"):
        return []
    out, (bonds, preferred, parts) = [], senior_claims(d, store, preference)
    if (d.get("seniorClaims") or {}) != parts:
        out.append("the perpetual bonds or preference shares in Enterprise Value are not the latest ones")
    entry = (store.get("perpetual") or {}).get(d["ticker"])
    if entry:
        last = d["statements"]["periods"][-1]["key"]
        if entry["period"] != last or (d["statements"]["periodSources"].get(last) or {}).get("url") != entry["url"]:
            out.append("a new filing replaced the one behind the perpetual bonds in senior_claims.json: read the new balance")
    if (store.get("preference") or {}).get(d["ticker"]) and not preferred:
        out.append("the preference shares have no value")
    want = d["marketCapOmr"] + d["netDebtNumeric"] + (d.get("minorityInterestNumeric") or 0) + bonds + preferred
    if abs(want - d["evNumeric"]) > 2:
        out.append(f"Enterprise Value is {d['evNumeric']:,.0f} but its parts add up to {want:,.0f}")
    return out


def check_negative_book(d, screener):
    """Price to book has no meaning when the latest book value is zero or negative."""
    periods = (d.get("statements") or {}).get("periods") or []
    nav = next((r["values"] for r in (d.get("statements") or {}).get("balanceSheet") or [] if r.get("key") == "nav"), {})
    book = next((nav[p["key"]] for p in reversed(periods) if nav.get(p["key"]) is not None), None)
    if book is None or book > 0:
        return []
    shown = [c for c in d.get("valuation") or [] if re.search(r"P/B: [\d.]+x", c.get("sub") or "") or c["label"].startswith("Price / Book") and re.match(r"[\d.]+x", c["value"])]
    return ["is shown although the latest book value is not above zero"] if shown or screener.get("pb") is not None else []
