"""Dividend payout ratio: the only place it is calculated.

Payout = cash dividends per share for the financial year / basic EPS of that year x 100.

Both are per ordinary share on today's share basis, so profit of minority shareholders and interest on perpetual
bonds are left out, and years with fewer shares than today are measured on their own shares.

Filings print EPS with two to four decimals. When profit for ordinary shareholders / today's shares rounds to the
printed EPS, that unrounded figure is used (`exact`); otherwise the printed EPS is (share count changed since).
Where a filing rounds its EPS wrongly, the share count in its EPS note is held under `noteShares` in
data/corporate_actions.json, tied to that filing.
"""

from corporate_actions import dividends_by_year, factor_since, fiscal_year, row, share_steps, DONE

FORMULA = "Dividend per Share ÷ Basic Earnings per Share × 100"


def ordinary_profit(d, entry, p):
    """Profit for ordinary shareholders after interest on perpetual bonds, or None when it was not read."""
    if entry:
        return None if entry.get("reason") else entry["profit"] - (entry.get("deduct") or {}).get("value", 0.0)
    get = lambda s, k: ((row(d, s, k) or {}).get("values") or {}).get(p)
    equity, total = get("balanceSheet", "equity"), get("balanceSheet", "totalEquity")
    if equity is not None and total is not None and abs(total - equity) > max(2000, 0.002 * abs(total)):
        return None
    return get("incomeStatement", "netProfit")


def unrounded_eps(eps, src, profit, shares):
    """Profit / today's shares, when the filing's EPS is that figure rounded. None when it is not."""
    if profit is None or not shares:
        return None
    adj = (src or {}).get("adj") or {}
    filed, factor = adj.get("filed", eps), adj.get("factor", 1.0)
    decimals = min(6, max(2, len(f"{abs(filed):.6f}".rstrip("0").split(".")[1])))
    exact = profit / shares
    return exact if abs(exact * factor - filed) <= 0.5 * 10 ** -decimals + 1e-9 else None


def full_dividend(d, p, actions, shown):
    """The year's dividend per share on today's shares, before it is rounded to four decimals for display."""
    steps, fy = share_steps(actions), fiscal_year(d, p)
    parts = [a["cash"] / (factor_since(steps, a["recordDate"], include_day=True)[0] if a.get("recordDate") else 1.0)
             for a in actions or [] if a["type"] == "cash" and a.get("status") in DONE and a.get("fy") == fy]
    return sum(parts) if parts else shown


def payout_for(d, period, entry, noted=None):
    """(ratio, source) for one period of a company page."""
    p = period["key"]
    if period.get("isYtd"):
        return None, {"t": "none", "f": "Shown for full financial years only"}
    get = lambda k: (row(d, "incomeStatement", k) or {"values": {}})
    dps, eps_row = get("dps")["values"].get(p), get("eps")
    eps, src = eps_row["values"].get(p), (eps_row.get("sources") or {}).get(p) or {}
    if not dps:
        return None, {"t": "none", "f": "No dividend for this year"}
    if eps is None:
        return None, {"t": "none", "f": "Earnings per share are not available for this year"}
    if eps <= 0:
        return None, {"t": "none", "f": "Loss per share: a payout ratio has no meaning"}
    profit = ordinary_profit(d, entry, p)
    exact = unrounded_eps(eps, src, profit, float(d.get("sharesOutRaw") or 0))
    if noted and noted["url"] == ((d["statements"].get("periodSources") or {}).get(p) or {}).get("url") and profit:
        exact = profit / noted["shares"]
    parts = {"dps": round(full_dividend(d, p, d.get("corporateActions"), dps), 7), "eps": round(exact or eps, 7), "exact": bool(exact)}
    out = {"t": "calc", "f": FORMULA, "payout": parts}
    if noted and exact:
        out["from"] = [{k: noted[k] for k in ("line", "pdf", "page")}]
        out["note"] = noted["why"]
    return round(parts["dps"] / parts["eps"] * 100, 1), out


def apply(d, store, noted=None):
    """Recalculate the payout row and the dividend chart's payout. Runs after EPS and dividends are final."""
    r = row(d, "keyStats", "payout")
    if not r:
        return d
    entries, notes = store["companies"].get(d["ticker"]) or {}, (noted or {}).get(d["ticker"]) or {}
    r["sources"] = {}
    for period in d["statements"]["periods"]:
        r["values"][period["key"]], r["sources"][period["key"]] = payout_for(d, period, entries.get(period["key"]), notes.get(period["key"]))
    for y in d.get("dividendHistory") or []:
        y["payout"] = r["values"].get(y["fy"])
    return d


def check(store, details, noted=None):
    """Every payout ratio is recalculated, has a reason when missing, and equals the dividend chart."""
    out = []
    for tk, d in details.items():
        r = row(d, "keyStats", "payout")
        if not r:
            if any(y.get("payout") is not None for y in d.get("dividendHistory") or []):
                out.append((tk, "the dividend chart shows a payout ratio but the ratio table has none"))
            continue
        entries, notes = store["companies"].get(tk) or {}, (noted or {}).get(tk) or {}
        for p, x in notes.items():
            if x["url"] != ((d["statements"].get("periodSources") or {}).get(p) or {}).get("url"):
                out.append((tk, f"noteShares {p} was read from a filing that is no longer the source: read the new EPS note"))
        for period in d["statements"]["periods"]:
            p = period["key"]
            want, src = payout_for(d, period, entries.get(p), notes.get(p))
            if r["values"].get(p) != want or (r.get("sources") or {}).get(p) != src:
                out.append((tk, f"payout ratio {p} is {r['values'].get(p)} but dividends and EPS give {want}"))
        for y in d.get("dividendHistory") or []:
            if y.get("payout") != r["values"].get(y["fy"]):
                out.append((tk, f"dividend chart shows a payout of {y.get('payout')} for {y['fy']} but the ratio table shows {r['values'].get(y['fy'])}"))
    return out
