"""Return on Equity: the only place it is calculated.

ROE = (profit for shareholders - interest on perpetual bonds) x annualisation / ordinary shareholders' equity at the period end.

Minority interests and perpetual (Tier 1) bondholders are left out of both sides. Most companies have neither,
so net profit and equity from the statements are used. For the others, data/shareholder_profit.json holds the
figures read from each filing. It is tied to the filing it was read from, so a new filing stops the publish until
its figures are added:

    python3 scripts/return_on_equity.py TICKER ...   (Mac only; reads profit for shareholders from .msx_cache/quarterly)

Interest on perpetual bonds comes from the EPS note and is entered by hand under "deduct".
"""

import json
import re
import sys
import urllib.parse
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STORE_PATH = ROOT / "data" / "shareholder_profit.json"
FORMULA = "Profit for Shareholders{deduct}{af} ÷ Shareholders' Equity × 100"


def load_store(path=STORE_PATH):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def return_on_equity(profit, equity, deduct=0.0, annualise=1.0):
    """In %, one decimal. None without a profit figure or with zero or negative equity."""
    if profit is None or equity is None or equity <= 0:
        return None
    return round((profit - deduct) * annualise / equity * 100.0, 1)


def _row(d, section, key):
    return next((r for r in (d.get("statements") or {}).get(section) or [] if r.get("key") == key and "values" in r), None)


def _value(d, section, key, period):
    return ((_row(d, section, key) or {}).get("values") or {}).get(period)


def inputs(d, entry, period):
    """The figures behind one period's ROE: (parts, None), or (None, reason)."""
    st = d["statements"]
    url = ((st.get("periodSources") or {}).get(period["key"]) or {}).get("url")
    p = period["key"]
    equity, total = _value(d, "balanceSheet", "equity", p), _value(d, "balanceSheet", "totalEquity", p)
    if entry and entry.get("url") == url:
        if entry.get("reason"):
            return None, entry["reason"]
        equity = entry.get("equity", equity)
        parts = {"profit": entry["profit"], "deduct": (entry.get("deduct") or {}).get("value", 0.0), "read": True}
    elif entry or (equity is not None and total is not None and abs(total - equity) > max(2000, 0.002 * abs(total))):
        return None, "Profit for shareholders has not been read from this filing yet"
    else:
        parts = {"profit": _value(d, "incomeStatement", "netProfit", p), "deduct": 0.0}
    if parts["profit"] is None:
        return None, "Net profit is not available in the filings held"
    if equity is None:
        return None, "Equity is not available in the filings held"
    if equity <= 0:
        return None, "Equity is negative"
    parts.update(equity=equity, af=float(period.get("annualizeFactor") or 1.0) if period.get("isYtd") else 1.0)
    return parts, None


def apply(d, store):
    """Recalculate one company's ROE row and the cards that show it."""
    r, st = _row(d, "keyStats", "roe"), d.get("statements") or {}
    if not r:
        return d
    entries = store["companies"].get(d["ticker"]) or {}
    for period in st["periods"]:
        p = period["key"]
        e = entries.get(p)
        parts, why = inputs(d, e, period)
        r.setdefault("sources", {})
        if why:
            r["values"][p] = None
            r["sources"][p] = {"t": "none", "f": why}
            continue
        r["values"][p] = return_on_equity(parts["profit"], parts["equity"], parts["deduct"], parts["af"])
        read = parts.pop("read", False)
        src = {"t": "calc", "f": FORMULA.format(deduct=" − Interest on Perpetual Bonds" if parts["deduct"] else "", af=" × Annualisation" if parts["af"] != 1.0 else ""), "roe": parts}
        if parts["deduct"]:
            src["f"] = src["f"].replace("Profit for Shareholders − Interest on Perpetual Bonds", "(Profit for Shareholders − Interest on Perpetual Bonds)")
        if read:
            src["from"] = [{"line": e["line"], "pdf": e["pdf"], "page": e["page"]}] + ([{k: e["deduct"][k] for k in ("line", "pdf", "page")}] if e.get("deduct") else [])
            if e.get("equityWhy") or e.get("note"):
                src["note"] = " ".join(x for x in (e.get("equityWhy"), e.get("note")) if x)
        r["sources"][p] = src
    update_cards(d, r)
    return d


def annual_key(d):
    return next((x["key"] for x in reversed(d["statements"]["periods"]) if not x.get("isYtd")), None)


def update_cards(d, r):
    v = r["values"].get(annual_key(d))
    for c in d.get("valuation") or []:
        if c["label"].startswith("Return on Equity"):
            if c["value"] == "Not meaningful":  # kept by hand (CLAUDE.md section 6)
                if v is not None:
                    c["sub"] = re.sub(r"Raw -?[\d.]+%", f"Raw {v:.1f}%", c.get("sub") or "")
            else:
                c["value"] = "N/A" if v is None else f"{v:.1f}%"
        elif re.match(r"ROE: ", c.get("sub") or "") and v is not None:
            c["sub"] = re.sub(r"^ROE: -?[\d.]+%", f"ROE: {v:.1f}%", c["sub"])


def interest_left_in(d, e, p):
    """True when EPS is closer to profit before the interest on perpetual bonds than after it, unless its note was read.

    `avgShares` is the average share count in the EPS note, needed where today's count is far from it.
    """
    interest = ((e or {}).get("deduct") or {}).get("value")
    eps = _row(d, "incomeStatement", "eps") or {"values": {}}
    v, src = eps["values"].get(p), (eps.get("sources") or {}).get(p) or {}
    shares = (e or {}).get("avgShares") or float(d.get("sharesOutRaw") or 0)
    if not interest or v is None or not shares or src.get("corrected"):
        return False
    if e.get("avgShares"):
        v = (src.get("adj") or {}).get("filed", v)
    before, after = e["profit"] / shares, (e["profit"] - interest) / shares
    return interest > 0.01 * abs(e["profit"]) and abs(v - before) < abs(v - after)


def check(store, details):
    """Problems with stored figures, missing filings, and every ROE recalculated from its parts."""
    out = []
    for tk, periods in store["companies"].items():
        if tk not in details:
            out.append((tk, "is in shareholder_profit.json but not on the site"))
        for p, e in periods.items():
            if e.get("reason"):
                continue
            for x in [e] + ([e["deduct"]] if e.get("deduct") else []):
                if not (x.get("line") and x.get("pdf") and x.get("page")):
                    out.append((tk, p, "shareholders' profit or bond interest has no filing line, PDF or page"))
            if not str(e.get("url")).startswith("https://www.msx.om/"):
                out.append((tk, p, "shareholders' profit has no msx.om filing"))
            if ("equity" in e) != bool(e.get("equityWhy")):
                out.append((tk, p, "a different equity figure needs a reason"))
    for tk, d in details.items():
        r = _row(d, "keyStats", "roe")
        if not r:
            continue
        for p, e in (store["companies"].get(tk) or {}).items():
            whole = _value(d, "incomeStatement", "netProfit", p)
            if e.get("profit") and whole and abs(e["profit"]) > 100 * abs(whole):
                out.append((tk, f"profit for shareholders {p} is over 100 times net profit: check the unit (some filings say thousands but print rials)"))
        for period in d["statements"]["periods"]:
            p = period["key"]
            parts, why = inputs(d, (store["companies"].get(tk) or {}).get(p), period)
            if why and "not been read" in why:
                out.append((tk, f"ROE {p}: {why}. Run scripts/return_on_equity.py {tk} and add any perpetual bond interest"))
                continue
            want = None if why else return_on_equity(parts["profit"], parts["equity"], parts["deduct"], parts["af"])
            if r["values"].get(p) != want:
                out.append((tk, f"ROE {p} is {r['values'].get(p)} but its figures give {want}"))
            if interest_left_in(d, (store["companies"].get(tk) or {}).get(p), p):
                out.append((tk, f"EPS {p} still holds the interest on perpetual bonds that ROE deducts: check the EPS note and add it to epsCorrections"))
        v = r["values"].get(annual_key(d))
        for c in d.get("valuation") or []:
            if c["label"].startswith("Return on Equity") and c["value"] != "Not meaningful" and c["value"] != ("N/A" if v is None else f"{v:.1f}%"):
                out.append((tk, f"ROE card shows {c['value']} but the ratio table shows {v}"))
            m = re.match(r"ROE: (-?[\d.]+)%", c.get("sub") or "")
            if m and float(m.group(1)) != v:
                out.append((tk, f"net profit card shows ROE {m.group(1)}% but the ratio table shows {v}"))
    return out


def read_filing(d, period):
    """Profit for the parent's shareholders in one period's MSX income statement, or None when it is not split out."""
    import quarterly as q
    from corporate_actions import period_end
    url = d["statements"]["periodSources"][period["key"]]["url"]
    path = q.CACHE / urllib.parse.unquote(url.rsplit("/", 1)[-1])
    if not path.exists():
        raise SystemExit(f"Download {url} to {path} first")
    with zipfile.ZipFile(path) as z:
        name = next(n for n in z.namelist() if Path(n).name.startswith("3_") and n.lower().endswith(".pdf"))
        pages = q.statement_words(z.read(name))
    unit = 1000 if any(w[0].startswith("Thousands/") for page in pages for w in page) else 1
    for table in q.tables(pages)[:1]:
        for label, values, page in table["rows"]:
            got = q.by_period(table, values, dated=tuple) if re.fullmatch(q.LINES["attributable"][0], label.strip()) else {}
            if not got:
                continue
            last = max(r[1] for r in got) if period.get("isYtd") else period_end(d, period["key"])
            fits = [r for r in got if r[1] == last]  # the longest range is the year to date
            if fits:
                return {"profit": round(got[min(fits)] * unit, 2), "line": label.strip(), "pdf": Path(name).name, "page": page, "url": url}
    return None


def main(tickers):
    store = load_store()
    for tk in tickers:
        with open(ROOT / "data" / f"{tk}.json", encoding="utf-8") as f:
            d = json.load(f)
        held = store["companies"].setdefault(tk, {})
        for period in d["statements"]["periods"]:
            p = period["key"]
            url = (d["statements"]["periodSources"].get(p) or {}).get("url")
            if not url or (held.get(p) or {}).get("url") == url:
                continue
            new = read_filing(d, period)
            print(tk, p, new or "not split out: use net profit, and enter any perpetual bond interest by hand")
            if new:
                held[p] = new
    with open(STORE_PATH, "w", encoding="utf-8") as f:
        json.dump(store, f, ensure_ascii=False, indent=1)
        f.write("\n")


if __name__ == "__main__":
    main(sys.argv[1:])
