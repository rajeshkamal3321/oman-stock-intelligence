"""Corrections to statement figures, and the only place totals and ratios built from them are recalculated.

Some figures were read from the wrong place in a filing: last year's column when this year's cell is blank, a note
number, or the policyholders' column of a takaful company. data/statement_corrections.json holds the figure that the
filing prints. Each period is tied to the filing it was read from, so a new filing stops the publish until the entry
is checked again or removed.

After the corrections, debt, net debt, free cash flow and the ratios are recalculated from the rows on the page.
"""

import json
import math
import re
from pathlib import Path

import annual_years
from shared_calc import NETTED, net_debt_and_minority

ROOT = Path(__file__).resolve().parent.parent
STORE_PATH = ROOT / "data" / "statement_corrections.json"
SECTIONS = ("incomeStatement", "balanceSheet", "cashFlow")
DEBT_PARTS = ("borrowingsC", "borrowingsNC", "leaseC", "leaseNC")
DEBT_FORMULA = "Short-Term Borrowings + Long-Term Borrowings + Lease Liabilities"
# Some balance sheets take a bank overdraft off cash and leave it out of borrowings. It is debt, so it is added back
# to both: net debt does not change. The cash and borrowings rows stay as filed.
NETTED_LABEL = "Bank Borrowing Taken Off Cash"
NET_FORMULA = "Total Debt − Cash & Bank Balances"


def load_store(path=STORE_PATH):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def rows(d):
    """{key: row} of the filed statements. A key used in two sections keeps the first."""
    out = {}
    for s in SECTIONS:
        for r in (d.get("statements") or {}).get(s) or []:
            if "values" in r:
                out.setdefault(r["key"], r)
    return out


def _clean(v, digits, limit):
    if v is None or math.isnan(v) or math.isinf(v) or abs(v) > limit:
        return None
    return round(v, digits)


def growth(cur, prior):
    return None if cur is None or not prior else _clean((cur - prior) / abs(prior) * 100, 1, 999)


def pct(num, den):
    return None if num is None or den is None or den <= 0 else _clean(num / den * 100, 1, 999)


def mult(num, den):
    return None if num is None or den is None or den <= 0 else _clean(num / den, 2, 200)


def _times(v, af):
    return None if v is None else v * af


def _abs(v):
    return None if v is None else abs(v)


GROWTH = {"revGrowth": "revenue", "gpGrowth": "grossProfit", "ebitdaGrowth": "ebitda", "ebitGrowth": "opProfit", "npGrowth": "netProfit", "opincGrowth": "opInc", "niiGrowth": "nii"}
# g(key) reads the period's figure from the page and af annualises a part-year flow. Return on equity: return_on_equity.py
RATIOS = {
    "grossMargin": lambda g, af: pct(g("grossProfit"), g("revenue")),
    "ebitdaMargin": lambda g, af: pct(g("ebitda"), g("revenue")),
    "ebitMargin": lambda g, af: pct(g("opProfit"), g("revenue")),
    "insMargin": lambda g, af: pct(g("insuranceServiceResult"), g("revenue")),
    "invIncShare": lambda g, af: pct(g("investmentIncome"), g("revenue")),
    "roa": lambda g, af: pct(_times(g("netProfit"), af), g("assets")),
    "eqToAssets": lambda g, af: pct(g("totalEquity") or g("equity"), g("assets")),
    "debtToEquity": lambda g, af: mult(g("debt"), g("totalEquity") or g("equity")),
    "debtToCap": lambda g, af: None if g("debt") is None or (g("totalEquity") or g("equity")) is None else pct(g("debt"), g("debt") + (g("totalEquity") or g("equity"))),
    "debtToEbitda": lambda g, af: mult(g("debt"), _times(g("ebitda"), af)),
    "netDebtToEbitda": lambda g, af: mult(g("netDebt"), _times(g("ebitda"), af)),
    "currentRatio": lambda g, af: mult(g("totalCurrentAssets"), g("totalCurrentLiabilities")),
    "assetTurnover": lambda g, af: mult(_times(g("revenue"), af), g("assets")),
    "intCov": lambda g, af: mult(g("opProfit"), _abs(g("financeCosts"))),
    "ocfToEbitda": lambda g, af: pct(g("ocf"), g("ebitda")),
    "fcfToEbitda": lambda g, af: pct(g("fcf"), g("ebitda")),
    "fcfMargin": lambda g, af: pct(g("fcf"), g("revenue")),
    "capexToRev": lambda g, af: pct(_abs(g("capex")), g("revenue")),
}


# Ratios that explode when the figure they are divided by is close to zero: {ratio: that figure}
SMALL_BASE = {"debtToEbitda": "ebitda", "netDebtToEbitda": "ebitda", "ocfToEbitda": "ebitda", "fcfToEbitda": "ebitda", "intCov": "financeCosts"}
TOO_SMALL = {"ebitda": "Not meaningful: EBITDA is very small", "financeCosts": "Not meaningful: finance costs are very small"}


def base_note(key, value, base):
    """Why a ratio is left out although its base is above zero, or None. A ratio is never cut down to a limit."""
    return TOO_SMALL[SMALL_BASE[key]] if value is None and base else None


def ratio(d, key, period, prior=None):
    """One ratio recalculated from the page's rows, or None. `prior` holds last year's figures for a part-year period."""
    held = rows(d)
    g = lambda k: ((held.get(k) or {}).get("values") or {}).get(period["key"])
    if key in GROWTH:
        if prior is None and not period.get("isYtd"):
            keys = [p["key"] for p in d["statements"]["periods"]]
            i = keys.index(period["key"])
            if not i:
                return None
            prior = {k: r["values"].get(keys[i - 1]) for k, r in held.items()}
        return growth(g(GROWTH[key]), (prior or {}).get(GROWTH[key]))
    if key == "netMargin":
        base = g("opInc") if d["statements"].get("template") == "banking" else g("revenue") or g("financeIncome") or g("investmentIncome")
        return pct(g("netProfit"), base)
    return RATIOS[key](g, float(period.get("annualizeFactor") or 1.0) if period.get("isYtd") else 1.0)


def template(d):
    return (d.get("statements") or {}).get("template")


def _entry(d, store, period):
    """The corrections for one period, only while the page still uses the filing they were read from."""
    e = ((store or {}).get("companies", {}).get(d["ticker"]) or {}).get(period)
    url = (((d.get("statements") or {}).get("periodSources") or {}).get(period) or {}).get("url")
    return e if e and e["url"] == url else None


def _source(fig):
    if fig["value"] is None:
        return {"t": "none", "f": fig["why"], "corrected": True}
    src = {"t": "calc" if fig.get("calculated") else "pdf", "pdf": fig["pdf"]}
    if fig.get("why"):
        src.update(f=fig["why"], corrected=True)
    else:
        m = fig.get("mult", 1)
        src.update(line=fig["line"], raw=round(abs(fig["value"]) / m, 4) * (-1 if fig["value"] < 0 else 1), mult=m)
    src["page"] = fig["page"]
    return src


def _row(d, section, key):
    return next((r for r in d["statements"].get(section) or [] if r.get("key") == key and "values" in r), None)


def _sum(*vals):
    present = [v for v in vals if v is not None]
    return sum(present) if present else None


def apply(d, store):
    """Put the filed figures on the page, then recalculate the totals and ratios built from them."""
    st = d.get("statements") or {}
    if not st.get("periods"):
        return d
    touched = {}
    for p in [x["key"] for x in st["periods"]]:
        e = _entry(d, store, p)
        for name, fig in (e or {}).get("figures", {}).items():
            section, key = name.split(".")
            r = _row(d, section, key)
            r["values"][p] = fig["value"]
            r.setdefault("sources", {})[p] = _source(fig)
            touched.setdefault(p, set()).add(key)
    recalculate(d, store, touched)
    note = next((e["noGrowth"] for e in (_entry(d, store, p["key"]) for p in st["periods"]) if e and e.get("noGrowth")), None)
    if note:
        st["periodNote"] = note
    update_table(d)
    return drop_owned_bonds(d, store)


def drop_owned_bonds(d, store):
    """Bonds that a company owns are investments, not its debt."""
    owned = (store.get("notOwnDebt") or {}).get(d["ticker"])
    if owned and d.get("debtProfile"):
        d["debtProfile"]["bonds"] = [b for b in d["debtProfile"].get("bonds") or [] if b.get("name") not in owned]
    return d


def put_netted(d, store):
    """The row with the bank borrowing that a filing takes off cash, only for companies in `nettedBorrowing`."""
    st, entry = d["statements"], (store.get("nettedBorrowing") or {}).get(d["ticker"])
    sheet = [r for r in st.get("balanceSheet") or [] if r.get("key") != NETTED]
    if entry:
        row = {"key": NETTED, "label": NETTED_LABEL, "fmt": "currency", "style": "normal", "values": {}, "sources": {}}
        for p in [x["key"] for x in st["periods"]]:
            e = entry.get(p) or {}
            if e.get("url") != ((st.get("periodSources") or {}).get(p) or {}).get("url"):
                e = {}  # check() stops the publish
            row["values"][p] = e.get("value")
            row["sources"][p] = {"t": "none", "f": e.get("why") or "Not checked yet"} if e.get("value") is None else {
                "t": "pdf", "pdf": e["pdf"], "page": e["page"], "line": e["line"], "raw": e["value"], "mult": 1, **({"f": e["note"]} if e.get("note") else {})}
        at = next(i for i, r in enumerate(sheet) if r.get("key") == "debt")
        sheet.insert(at, row)
    if len(sheet) != len(st.get("balanceSheet") or []) or entry:
        st["balanceSheet"] = sheet


def netted_problems(d, entry):
    out, held, st = [], rows(d), d["statements"]
    g = lambda k, p: ((held.get(k) or {}).get("values") or {}).get(p)
    for p in [x["key"] for x in st["periods"]]:
        e = entry.get(p)
        if not e or e["url"] != ((st.get("periodSources") or {}).get(p) or {}).get("url"):
            out.append(f"{p}: check whether the filing takes a bank overdraft off cash, then update nettedBorrowing in data/statement_corrections.json")
        elif e["value"] is None:
            if not e.get("why") or g(NETTED, p) is not None:
                out.append(f"{p} has no bank borrowing taken off cash, but no reason or a figure on the page")
        elif g(NETTED, p) != e["value"] or not (e.get("line") and e.get("pdf") and e.get("page")):
            out.append(f"{p} bank borrowing taken off cash is {g(NETTED, p)}, not {e['value']}, or has no filing line and page")
        elif abs(g("cash", p) + e["value"] - e["cash"]) > 2:
            out.append(f"{p} cash {g('cash', p):,.0f} plus the bank borrowing taken off it is not the {e['cash']:,.0f} in the filing")
    return out


def recalculate(d, store, touched):
    put_netted(d, store)
    st, held = d["statements"], rows(d)
    g = lambda k, p: ((held.get(k) or {}).get("values") or {}).get(p)

    def put(key, p, v, formula):
        if key in held and v != g(key, p):
            held[key]["values"][p] = v
            held[key].setdefault("sources", {})[p] = {"t": "calc", "f": formula}

    for period in st["periods"]:
        p, new = period["key"], touched.get(period["key"], set())
        if new & {"opProfit", "da"} and "ebitda" not in new and g("opProfit", p) is not None:
            put("ebitda", p, g("opProfit", p) + abs(g("da", p) or 0), "Operating Profit (EBIT) + Depreciation & Amortisation")
        if template(d) == "corporate":
            parts = _sum(*(g(k, p) for k in DEBT_PARTS), g(NETTED, p))
            if parts is not None or new & set(DEBT_PARTS):
                put("debt", p, parts or 0.0, DEBT_FORMULA + (f" + {NETTED_LABEL}" if g(NETTED, p) else ""))
        if g("debt", p) is not None and g("cash", p) is not None:
            off = g(NETTED, p) or 0.0
            put("netDebt", p, g("debt", p) - (g("cash", p) + off), f"Total Debt − (Cash & Bank Balances + {NETTED_LABEL})" if off else NET_FORMULA)
            if off:
                held["netDebt"].setdefault("sources", {})[p] = {"t": "calc", "f": f"Total Debt − (Cash & Bank Balances + {NETTED_LABEL})"}
        put("fcf", p, None if g("ocf", p) is None or g("capex", p) is None else g("ocf", p) - abs(g("capex", p)), "Operating Cash Flow − Capital Expenditure")
        e = _entry(d, store, p) or {}
        for r in st.get("keyStats") or []:
            key = r.get("key")
            if key not in RATIOS and key not in GROWTH and key != "netMargin":
                continue
            if key in GROWTH and e.get("noGrowth"):
                r["values"][p] = None
                r.setdefault("sources", {})[p] = {"t": "none", "f": e["noGrowth"]}
            elif key in GROWTH and period.get("isYtd"):
                if GROWTH[key] in (e.get("prior") or {}):
                    r["values"][p] = ratio(d, key, period, e["prior"])
            elif key not in GROWTH or period is not st["periods"][0]:  # the year before the first one is not on the page
                r["values"][p] = ratio(d, key, period)
            if key in SMALL_BASE:
                base, sources = g(SMALL_BASE[key], p), r.setdefault("sources", {})
                top = g({"debtToEbitda": "debt", "netDebtToEbitda": "netDebt", "ocfToEbitda": "ocf", "fcfToEbitda": "fcf", "intCov": "opProfit"}[key], p)
                why = base_note(key, r["values"][p], top is not None and base and (base > 0 or key == "intCov"))
                if why:
                    sources[p] = {"t": "none", "f": why}
                elif (sources.get(p) or {}).get("f") in TOO_SMALL.values():
                    del sources[p]
                if not sources:
                    del r["sources"]
    debt_profile(d, store)


def debt_profile(d, store):
    """Copy debt, cash and leases from the balance sheet into the Debt & Borrowings tab, and recalculate its key figures."""
    dp, held = d.get("debtProfile"), rows(d)
    if not dp or template(d) == "banking":
        return
    g = lambda k, p: ((held.get(k) or {}).get("values") or {}).get(p)
    old = {x["period"]: dict(x) for x in dp.get("periodHistory") or []}
    out = []
    for period in d["statements"]["periods"]:
        p = period["key"]
        x = old.get(p) or {"period": p, "label": period.get("label") or p, "isYtd": bool(period.get("isYtd")), "annualizeFactor": float(period.get("annualizeFactor") or 1.0),
                           "shortTerm": None, "longTerm": None, "leases": None, "bondsAndTier1": None}
        if template(d) == "insurance":
            fig = ((_entry(d, store, p) or {}).get("figures") or {}).get("balanceSheet.debt") or {}
            x.update(fig.get("split") or {})
        else:
            for col, v in (("shortTerm", _sum(g("borrowingsC", p), g(NETTED, p))), ("longTerm", g("borrowingsNC", p)), ("leases", _sum(g("leaseC", p), g("leaseNC", p)))):
                if (x[col] or 0) != (v or 0):
                    x[col] = v
        x["bondsAndTier1"] = _sum(g("debtSecurities", p), g("tier1Securities", p))
        if g("debt", p) is None and x["bondsAndTier1"] is None and g("cash", p) is None:
            continue
        x["totalDebt"] = _sum(g("debt", p), x["bondsAndTier1"])
        x["cash"] = _sum(g("cash", p), g(NETTED, p)) if g("cash", p) is not None else None  # before any overdraft
        x["netDebt"] = None if x["totalDebt"] is None or x["cash"] is None else round(x["totalDebt"] - x["cash"], 2)
        out.append(x)
    if not out:
        return
    latest = next(p.get("label") or p["key"] for p in d["statements"]["periods"] if p["key"] == _debt_latest(out)["period"])
    if out == dp.get("periodHistory") and latest == dp.get("latestPeriod"):
        put_kpis(dp, {k: v for k, v in _debt_kpis(d, out).items() if k in DEBT_RATIOS})
        return
    was = _debt_kpis(d, dp.get("periodHistory") or [])
    dp["periodHistory"] = out
    now, k = _debt_kpis(d, out), dp.setdefault("kpis", {})
    rate = k.get("effectiveInterestRatePct")
    keep = rate is not None and was and rate != was["effectiveInterestRatePct"]  # read from a note, not implied
    put_kpis(dp, now)
    if keep and now["totalDebtOmr"]:
        k["effectiveInterestRatePct"] = rate
    dp["latestPeriod"] = latest
    dp["hasDebtData"] = any(x["totalDebt"] for x in out) or bool(dp.get("bonds"))


DEBT_RATIOS = ("debtToEbitda", "interestCoverage", "debtToEbitdaNote", "interestCoverageNote")


def put_kpis(dp, new):
    """Store the key figures. A note is only stored when a figure is missing for that reason."""
    k = dp.setdefault("kpis", {})
    k.update(new)
    for note in ("debtToEbitdaNote", "interestCoverageNote"):
        if k.get(note) is None:
            k.pop(note, None)


def _debt_latest(history):
    """The newest period with a debt figure. Zero counts: a company that repaid its loans has no debt."""
    return next((x for x in reversed(history) if x.get("totalDebt") is not None), history[-1])


def _debt_kpis(d, history):
    if not history:
        return None
    held, x = rows(d), _debt_latest(history)
    g = lambda k: ((held.get(k) or {}).get("values") or {}).get(x["period"])
    period = next((p for p in d["statements"]["periods"] if p["key"] == x["period"]), {})
    af = float(period.get("annualizeFactor") or 1.0) if period.get("isYtd") else 1.0
    total, short, cash, ebit, cost = x["totalDebt"], x["shortTerm"], x["cash"], g("opProfit"), g("financeCosts")
    earn = g("ebitda")
    leverage = mult(total, earn * af) if total and earn else None
    cover = mult(ebit, abs(cost)) if cost else None
    rate = round(abs(cost) * af / total * 100, 2) if cost and total else None
    return {"totalDebtOmr": total, "shortTermOmr": short, "longTermOmr": x["longTerm"], "leasesOmr": x["leases"], "bondsAndTier1Omr": x["bondsAndTier1"],
            "cashOmr": cash, "netDebtOmr": x["netDebt"],
            "cashToStDebtPct": round(cash / short * 100, 1) if cash is not None and short else None,
            "debtToEbitda": leverage,
            "debtToEbitdaNote": base_note("debtToEbitda", leverage, total and earn and earn > 0),
            "interestCoverage": cover,
            "interestCoverageNote": base_note("intCov", cover, ebit is not None and cost),
            "effectiveInterestRatePct": rate if rate and 0.1 <= rate <= 25 else None}


def omr(v):
    a, sign = abs(v), "-" if v < 0 else ""
    for unit, size in (("B", 1e9), ("M", 1e6)):
        if a >= size:
            return f"{sign}OMR {a / size:.2f}{unit}"
    return f"{sign}OMR {a / 1e3:.1f}K" if a >= 1e3 else f"{sign}OMR {a:.0f}"


CARDS = (("Revenue", "revenue", "revGrowth", "YoY Growth: {}"), ("EBITDA", "ebitda", "ebitdaMargin", None), ("Net Profit", "netProfit", "netMargin", "Net Margin: {}"),
         ("Operating Cash Flow", "ocf", "ocfToEbitda", "OCF / EBITDA: {}"), ("CapEx", "capex", "capexToRev", "% of Revenue: {}"), ("Free Cash Flow", "fcf", "fcfToEbitda", "FCF / EBITDA: {}"))


def card_text(d, label):
    """(value, sub) that an overview card should show, or None for a card that this module does not write."""
    m = re.match(r"(.+) \((FY\d{4})\)$", label)
    spec = m and next((c for c in CARDS if c[0] == m.group(1)), None)
    if not spec:
        return None
    held, stats = rows(d), {r["key"]: r["values"] for r in d["statements"].get("keyStats") or [] if "values" in r}
    v, q = (held.get(spec[1]) or {"values": {}})["values"].get(m.group(2)), (stats.get(spec[2]) or {}).get(m.group(2))
    period = next((p for p in d["statements"]["periods"] if p["key"] == m.group(2)), None)
    if q is None and period and spec[2] == "capexToRev":  # insurers have no such row in the ratio table
        q = ratio(d, spec[2], period)
    last = d["statements"]["periods"][-1]
    if q is None and spec[2] == "revGrowth" and last.get("isYtd") and (stats.get("revGrowth") or {}).get(last["key"]) is not None:
        return ("N/A" if v is None else omr(v)), f"{last['label'].split()[0]} YoY Growth: {stats['revGrowth'][last['key']]:+.1f}%"
    value = "N/A" if v is None else omr(abs(v) if spec[1] == "capex" else v)
    if not spec[3]:
        return value, f"Margin: {q:.1f}%" if q is not None else "Operating Proxy"
    return value, spec[3].format("N/A" if q is None else f"{q:+.1f}%" if spec[2] == "revGrowth" else f"{q:.1f}%")


def book_value(d):
    """Book value per share of the latest balance sheet."""
    nav = (rows(d).get("nav") or {"values": {}})["values"]
    return next((nav[p["key"]] for p in reversed(d["statements"]["periods"]) if nav.get(p["key"]) is not None), None)


def update_cards(d, store):
    """Rewrite the overview cards of a corrected company, and the book value on every company's cards. Run it last."""
    if not (d.get("statements") or {}).get("periods"):
        return
    corrected = any(_entry(d, store, p["key"]) for p in d["statements"]["periods"]) or d["ticker"] in annual_years.load_store()["companies"]
    for c in d.get("valuation") or []:
        text = card_text(d, c["label"]) if corrected else None
        if text:
            c["value"] = text[0]
            if not (c.get("sub") or "").startswith("ROE:"):
                c["sub"] = text[1]
        nav = book_value(d)
        if nav is not None and "Book Value/Sh:" in (c.get("sub") or ""):
            c["sub"] = re.sub(r"(Book Value/Sh: OMR) -?[\d.]+", rf"\g<1> {nav:.3f}", c["sub"])
            c["sub"] = re.sub(r" \(FY\d{4}\)", "", c["sub"])


TABLE = {"primaryMetric": "revenue", "secondaryMetric": "ebitda", "netProfit": "netProfit", "ocf": "ocf", "capex": "capex", "assets": "assets", "debt": "debt", "equity": "equity"}


def update_table(d):
    """The five-year table in the PDF export."""
    held, names = rows(d), {n: p["key"] for p in d["statements"]["periods"] for n in (p["key"], p.get("label"))}
    for t in (d.get("financials") or {}).get("tableRows") or []:
        for col, key in TABLE.items():
            if col in t and key in held and t["period"] in names:
                v = held[key]["values"].get(names[t["period"]])
                t[col] = abs(v) if col == "capex" and v is not None else v


def update_screener(sc, d):
    """Copy the page's statement figures into the screener."""
    if not (d.get("statements") or {}).get("periods"):
        return
    held, stats = rows(d), {r["key"]: r["values"] for r in d["statements"].get("keyStats") or [] if "values" in r}
    pick = lambda vals, order: next((vals[p] for p in order if vals.get(p) is not None), None)
    val = lambda k: (held.get(k) or {"values": {}})["values"]
    years = lambda *wanted: annual_years.order(d, wanted)
    annual, grown, mixed = years("FY2025", "FY2024", "FY2023"), years("FY2025", "Q26_CUR", "FY2024"), years("FY2025", "FY2024", "Q26_CUR")
    k = (d.get("debtProfile") or {}).get("kpis") or {}
    sc.update(revenueOmr=pick(val("revenue") or val("opInc"), annual), netProfitOmr=pick(val("netProfit"), annual),
              netMarginPct=pick(stats.get("netMargin") or {}, mixed), roaPct=pick(stats.get("roa") or {}, mixed),
              revGrowthPct=pick(stats.get("revGrowth") or {}, grown), npGrowthPct=pick(stats.get("npGrowth") or {}, grown),
              debtToEquity=pick(stats.get("debtToEquity") or {}, years("Q26_CUR", "FY2025", "FY2024")),
              totalDebtOmr=k.get("totalDebtOmr"), netDebtOmr=k.get("netDebtOmr"), debtToEbitda=k.get("debtToEbitda"), interestCoverage=k.get("interestCoverage"),
              hasBonds=bool((d.get("debtProfile") or {}).get("bonds")))


PARTS = (("cash", "assets"), ("ppe", "assets"), ("receivables", "assets"), ("inventories", "assets"), ("investmentSecurities", "assets"), ("reinsuranceAssets", "assets"),
         ("totalCurrentAssets", "assets"), ("totalNonCurrentAssets", "assets"), ("payables", "liabilities"), ("insuranceLiabilities", "liabilities"), ("debt", "liabilities"),
         ("totalCurrentLiabilities", "liabilities"), ("totalNonCurrentLiabilities", "liabilities"), ("borrowingsC", "totalCurrentLiabilities"), ("borrowingsNC", "totalNonCurrentLiabilities"))


def check(store, details, screener):
    """Problems with the corrections, and every total, ratio, card and screener figure recalculated from the statements."""
    out = []
    for tk, periods in store["companies"].items():
        d = details.get(tk)
        if not d:
            out.append((tk, "is in statement_corrections.json but not on the site"))
            continue
        for p, e in periods.items():
            if not _entry(d, store, p):
                out.append((tk, f"{p} was corrected for a filing that is no longer used: check the new filing and update or remove the entry in data/statement_corrections.json"))
                continue
            if not e["url"].startswith("https://www.msx.om/"):
                out.append((tk, f"{p} correction has no msx.om filing"))
            for name, fig in e["figures"].items():
                r = _row(d, *name.split("."))
                src = ((r or {}).get("sources") or {}).get(p) or {}
                shown = (src.get("adj") or {}).get("filed", r["values"].get(p)) if r else None
                if not r or shown != fig["value"] or src.get("t") != _source(fig)["t"]:
                    out.append((tk, f"{name} {p} is {shown}, not the corrected {fig['value']}"))
                if not fig.get("pdf") or (fig["value"] is None and not fig.get("why")) or (fig["value"] is not None and not (fig.get("page") and (fig.get("line") or fig.get("why")))):
                    out.append((tk, f"{name} {p} correction has no filing line, page or reason"))
    for tk, entry in (store.get("nettedBorrowing") or {}).items():
        out += [(tk, x) for x in netted_problems(details[tk], entry)] if tk in details else [(tk, "is in nettedBorrowing but not on the site")]
    for tk, d in details.items():
        if (d.get("statements") or {}).get("periods"):
            out += [(tk, x) for x in statement_problems(d, store) + shown_problems(d, screener.get(tk) or {})]
    return out


def statement_problems(d, store):
    out, st, held = [], d["statements"], rows(d)
    g = lambda k, p: ((held.get(k) or {}).get("values") or {}).get(p)
    near = lambda a, b, tol: a is None and b is None or a is not None and b is not None and abs(a - b) <= tol
    known = (store.get("differences") or {}).get(d["ticker"]) or {}
    bank = template(d) == "banking"
    for i, period in enumerate(st["periods"]):
        p = period["key"]
        found = []
        a, l, e = g("assets", p), g("liabilities", p), g("totalEquity", p)
        if None in (a, l, e):
            found.append(("balance", f"{p} has no total assets, liabilities or equity"))
        elif abs(a - l - e) > max(3000, 1e-5 * a):
            found.append(("balance", f"{p} assets are not liabilities plus equity (difference {a - l - e:,.0f})"))
        for part, whole in PARTS:
            x, y = g(part, p), g(whole, p)
            if part == "debt" and x is not None:
                x -= g(NETTED, p) or 0  # the filed liabilities leave it out too
            if x is not None and y is not None and x > y + max(3000, 1e-5 * abs(y)):
                found.append((part, f"{part} {p} is larger than {whole}"))
        if not near(g("profitBeforeTax", p), g("pbtCf", p), max(3000, 0.001 * abs(g("pbtCf", p) or 0))) and g("pbtCf", p) is not None:
            found.append(("pbtCf", f"profit before tax {p} differs between the income statement and the cash flow statement"))
        for r in held.values():
            v = r["values"].get(p)
            if r.get("fmt") == "currency" and r["key"] != "netDebt" and v and abs(v) < 100 and a and a > 1e6:
                found.append((r["key"], f"{r['key']} {p} is {v}: probably a note number"))
        if template(d) == "corporate":
            parts = _sum(*(g(k, p) for k in DEBT_PARTS), g(NETTED, p))
            if parts is not None and not near(g("debt", p), parts, 2):
                found.append(("debt", f"debt {p} is not borrowings plus leases"))
        if "netDebt" in held and g("debt", p) is not None and g("cash", p) is not None and not near(g("netDebt", p), g("debt", p) - g("cash", p) - (g(NETTED, p) or 0), 2):
            found.append(("netDebt", f"net debt {p} is not debt less cash"))
        if g("cash", p) is not None and g("cash", p) + (g(NETTED, p) or 0) < 0:
            found.append(("cash", f"cash {p} is below zero: the filing takes a bank overdraft off it, so add it to nettedBorrowing in data/statement_corrections.json"))
        result, revenue, cost = g("insuranceServiceResult", p), g("revenue", p), g("insuranceServiceExp", p)
        if result is not None and revenue is not None and cost and abs(result - revenue + abs(cost)) <= 2:
            found.append(("insuranceServiceResult", f"the insurance service result {p} is before reinsurance: use the line after reinsurance"))
        if i:
            q = st["periods"][i - 1]["key"]
            big = [r for r in held.values() if r.get("fmt") == "currency" and r["key"] not in ("shareCapital", "sharePremium")]
            same = [r["key"] for r in big if r["values"].get(p) and r["values"].get(p) == r["values"].get(q)]
            if len(same) >= 5:
                found.append(("column", f"{p} repeats {len(same)} figures of {q}: one of them was read from the wrong column"))
        out += [text for key, text in found if not known.get(f"{key}.{p}") and not known.get(key)]
        e = _entry(d, store, p) or {}
        for r in st.get("keyStats") or []:
            key = r.get("key")
            if key not in RATIOS and key not in GROWTH and key != "netMargin" or key in GROWTH and (i == 0 or e.get("noGrowth") or period.get("isYtd") and GROWTH[key] not in (e.get("prior") or {})):
                continue
            if not near(r["values"].get(p), ratio(d, key, period, e.get("prior")), 0.1001):
                out.append(f"{key} {p} is {r['values'].get(p)} but the statements give {ratio(d, key, period, e.get('prior'))}")
    if not bank and d.get("debtProfile"):
        history, k = d["debtProfile"].get("periodHistory") or [], d["debtProfile"].get("kpis") or {}
        for key, v in (_debt_kpis(d, history) or {}).items():
            if key in DEBT_RATIOS and k.get(key) != v:
                out.append(f"the Debt & Borrowings tab shows {key} {k.get(key)} but the statements give {v}")
        for x in d["debtProfile"].get("periodHistory") or []:
            want = _sum(g("debt", x["period"]), x.get("bondsAndTier1"))
            if not near(x.get("totalDebt"), want, 2) or not near(x.get("cash"), None if g("cash", x["period"]) is None else g("cash", x["period"]) + (g(NETTED, x["period"]) or 0), 2):
                out.append(f"the Debt & Borrowings tab differs from the balance sheet for {x['period']}")
            if (x.get("totalDebt") or 0) and not near(_sum(x.get("shortTerm"), x.get("longTerm"), x.get("leases"), x.get("bondsAndTier1")), x["totalDebt"], 2):
                out.append(f"the parts of the debt for {x['period']} do not add up to its total")
    return out


def _amount(text):
    m = re.fullmatch(r"(-?)OMR (-?[\d.,]+)([BMK]?)", text or "")
    return m and float(m[2].replace(",", "")) * {"B": 1e9, "M": 1e6, "K": 1e3, "": 1}[m[3]] * (-1 if m[1] else 1)


def shown_problems(d, screener):
    out, held = [], rows(d)
    for c in d.get("valuation") or []:
        text = card_text(d, c["label"])
        a, b = _amount(c["value"]), text and _amount(text[0])
        if text and ((a is None) != (b is None) or a is not None and abs(a - b) > max(1, 0.0051 * abs(b))):
            out.append(f"the {c['label']} card shows {c['value']} but the statements give {text[0]}")
        m = re.search(r"Book Value/Sh: OMR (-?[\d.]+)", c.get("sub") or "")
        if m and abs(float(m[1]) - book_value(d)) > 0.00051:
            out.append(f"the {c['label']} card shows a book value of {m[1]} but the latest balance sheet gives {book_value(d)}")
    want = dict(screener)
    update_screener(want, d)
    out += [f"screener {k} is {screener.get(k)} but the page gives {v}" for k, v in want.items() if k in screener and v != screener[k] and not (isinstance(v, (int, float)) and isinstance(screener[k], (int, float)) and abs(v - screener[k]) < 0.02)]
    if d.get("evNumeric") is not None and not d.get("dormant"):
        net, minority = net_debt_and_minority(d, d["marketCapOmr"])
        if abs(net - d["netDebtNumeric"]) > 2 or abs(minority - (d.get("minorityInterestNumeric") or 0)) > 2:
            out.append(f"Enterprise Value uses net debt {d['netDebtNumeric']:,.0f} and minorities {d.get('minorityInterestNumeric') or 0:,.0f}, but the balance sheet gives {net:,.0f} and {minority:,.0f}")
    return out
