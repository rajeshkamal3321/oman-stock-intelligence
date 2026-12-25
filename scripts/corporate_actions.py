"""Corporate actions: one place for bonus/split adjustment and yearly dividends.

data/corporate_actions.json holds the actions as filed. Everything adjusted is worked out here from
the filed figure, so running it twice can never adjust twice. "Adjusted" means restated to today's
share count for splits, bonus shares and capital reductions that cancel shares without paying cash.
Rights issues and reductions that pay cash back are listed but not adjusted for (they have no factor).
"""

import datetime
import json
import os
import re

from annual_years import fiscal_year

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STORE_PATH = os.path.join(ROOT, "data", "corporate_actions.json")
REGISTRY_URL = "https://www.msx.om/dividends.aspx"
DONE = ("Approved", "Paid", "Completed")  # a proposal never changes a figure
PER_SHARE = (("incomeStatement", ("eps", "epsCont", "epsDiluted")), ("balanceSheet", ("nav",)))
STEP_NAMES = {"bonus": "bonus", "split": "split", "reduction": "capital reduction"}
PERIOD_END = {"Q26_CUR": "2026-09-30"}


def load_store(path=STORE_PATH):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save_store(store, path=STORE_PATH):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(store, f, ensure_ascii=False, indent=1)


def share_steps(actions):
    """[(last day on the old basis, factor, label)] for approved actions with a factor, oldest first."""
    day = lambda a: a.get("recordDate") or a.get("effectiveDate")
    out = []
    for a in actions or []:
        if a.get("factor") and a.get("status") in DONE and day(a):
            label = f"{a['ratio']} {STEP_NAMES[a['type']]} ({day(a)})"
            out.append((day(a), float(a["factor"]), label))
    return sorted(out)


def factor_since(steps, day, include_day=False):
    """New shares per old share for every step after `day` (or on it, when include_day)."""
    f, labels = 1.0, []
    for cut, fac, label in steps:
        if cut > day or (include_day and cut == day):
            f *= fac
            labels.append(label)
    return f, labels


def adjust_prices(days, prices, vols, steps):
    """Restate closes up to and including each cut-off date. The price moves on the next trading day."""
    out_p, out_v = [], []
    for d, p, v in zip(days, prices, vols):
        f, _ = factor_since(steps, d[:10], include_day=True)
        out_p.append(round(p / f, 4) if f != 1.0 else p)
        out_v.append(int(round(v * f)) if f != 1.0 else v)
    return out_p, out_v


def filing_date(src):
    m = re.search(r"_(\d{2})(\d{2})(20\d{2})_", (src or {}).get("pdf") or "")
    return f"{m[3]}-{m[2]}-{m[1]}" if m else None


def period_end(d, period):
    if period in PERIOD_END:
        return (d.get("periodEnds") or {}).get(period) or PERIOD_END[period]
    return (d.get("periodEnds") or {}).get(period) or f"{period[2:]}-12-31"


def basis_day(d, key, period, src, overrides):
    """The day whose share count a filed per-share figure uses, or None when it is already on today's shares.

    EPS is restated by the filing for bonus issues up to its own date (IAS 33). Book value per share uses
    the shares at the period end. Exceptions, checked against profit and share capital, are in `overrides`.
    """
    o = (overrides or {}).get(f"{key}.{period}")
    if o:
        return o["day"]
    if (src or {}).get("t") != "pdf" and not (src or {}).get("corrected"):
        return None  # worked out from today's share count; a corrected EPS uses the average shares in its filing
    return period_end(d, period) if key == "nav" else filing_date(src)


def dividends_by_year(actions):
    """{FY: {filed, adjusted, count}} from approved or paid cash dividends."""
    steps, out = share_steps(actions), {}
    for a in actions or []:
        if a["type"] != "cash" or a.get("status") not in DONE or not a.get("fy"):
            continue
        # A bonus with the same cut-off date is issued on the same old shares, so it counts as later
        f, _ = factor_since(steps, a["recordDate"], include_day=True) if a.get("recordDate") else (1.0, [])
        y = out.setdefault(a["fy"], {"filed": 0.0, "adjusted": 0.0, "count": 0})
        y["filed"] += a["cash"]
        y["adjusted"] += a["cash"] / f
        y["count"] += 1
    return {k: {"filed": round(v["filed"], 6), "adjusted": round(v["adjusted"], 4), "count": v["count"]} for k, v in out.items()}


def dividend_history(d, actions):
    """Approved cash dividends by financial year, newest first, with each payment filed and adjusted."""
    steps, years = share_steps(actions), {}
    payout = ((row(d, "keyStats", "payout") or {}).get("values")) or {}
    for a in actions or []:
        if a["type"] != "cash" or a.get("status") not in DONE or not a.get("fy"):
            continue
        f, _ = factor_since(steps, a["recordDate"], include_day=True) if a.get("recordDate") else (1.0, [])
        years.setdefault(a["fy"], []).append({"id": a["id"], "kind": a.get("kind") or "Not stated", "filed": a["cash"], "adjusted": round(a["cash"] / f, 5)})
    totals = dividends_by_year(actions)
    return [{"fy": y, **totals[y], "payout": payout.get(y), "parts": years[y]} for y in sorted(years, reverse=True) if y >= "FY2021"]  # FY2020 payments before 2021 are not on record


SHARE_ACTIONS = ("bonus", "split", "rights", "conversion", "reduction", "merger", "issue")


def share_changes(d, actions, listed=None):
    """Changes in issued share capital between balance sheets, each with the action that explains it, or none.

    Left out: changes before the company was listed, and capital lines that changed while the share count did
    not (a filed book value per share already gave today's share count).
    """
    now, nav, equity = float(d.get("sharesOutRaw") or 0), row(d, "balanceSheet", "nav") or {}, row(d, "balanceSheet", "equity") or {}
    same_count = False
    r, out, prev = row(d, "balanceSheet", "shareCapital"), [], None
    for p in [x["key"] for x in (d.get("statements") or {}).get("periods") or []]:
        cap = ((r or {}).get("values") or {}).get(p)
        if not cap:
            continue
        end = period_end(d, p)
        if prev and abs(cap / prev[1] - 1) > 0.005 and not same_count and not (listed and prev[2] < listed):
            ids = [a["id"] for a in actions or [] if a["type"] in SHARE_ACTIONS and a.get("status") in DONE
                   and prev[2] < (a.get("effectiveDate") or a.get("recordDate") or a.get("approved") or "") <= end
                   or a.get("seenIn") == p and a.get("status") in DONE]
            out.append({"from": prev[0], "to": p, "oldCapital": prev[1], "newCapital": cap, "actions": ids})
        prev = (p, cap, end)
        src, v, eq = (nav.get("sources") or {}).get(p) or {}, (nav.get("values") or {}).get(p), (equity.get("values") or {}).get(p)
        filed = (src.get("adj") or {}).get("filed") or v
        if now and src.get("t") == "pdf" and filed and eq and abs(eq / filed / now - 1) < 0.01:
            same_count = not share_steps(actions)
    return out


def fill_ex_dates(store, market_days):
    """The ex-date is the first MSX trading day after the cut-off date (calculated; MSX does not publish it)."""
    days = sorted(market_days)
    for acts in store["companies"].values():
        for a in acts:
            if a.get("recordDate") and not a.get("exDate") and a["type"] in ("cash", "bonus"):
                nxt = next((x for x in days if x > a["recordDate"]), None)
                if nxt and days[0] <= a["recordDate"]:
                    a["exDate"] = nxt


def dividend_for_period(d, period, actions, paid, confirmed=()):
    """(value, source) for a period's dividend per share. Never borrows another period's payment.

    Cash paid counts only for the years in `confirmed` (cashFlowDividends in the store): elsewhere it can be a
    subsidiary's dividend to its minority shareholders.
    """
    fy = fiscal_year(d, period)
    y = dividends_by_year(actions).get(fy)
    if y:
        src = {"t": "div", "f": "Sum of the cash dividends for this year in the MSX dividends registry", "url": REGISTRY_URL, "raw": y["filed"], "mult": 1}
        if abs(y["adjusted"] - y["filed"]) > 5e-5:
            src["adj"] = {"filed": y["filed"], "factor": round(y["filed"] / y["adjusted"], 4), "for": [s[2] for s in share_steps(actions)]}
        return y["adjusted"], src
    year = fy[2:]
    shares = float(d.get("sharesOutRaw") or 0)
    in_year = any(a["type"] == "cash" and (a.get("recordDate") or "")[:4] == year for a in actions or [])
    if period in confirmed and paid and shares > 0 and not in_year:
        v = round(abs(paid) / shares, 4)
        if 0 < v < 5:
            return v, {"t": "calc", "f": "Cash dividends paid in the year ÷ current shares (not in the MSX dividends registry)"}
    return None, None


def row(d, section, key):
    return next((r for r in (d.get("statements") or {}).get(section) or [] if r.get("key") == key and "values" in r), None)


def correct_eps(d, corrections):
    """Replace EPS that a filing's summary table gets wrong with the figure in its note. Only for the filing it was checked in."""
    r, urls = row(d, "incomeStatement", "eps"), (d.get("statements") or {}).get("periodSources") or {}
    for p, c in (corrections or {}).items():
        if r and (urls.get(p) or {}).get("url") == c["url"]:
            r["values"][p] = c["value"]
            r.setdefault("sources", {})[p] = {"t": "calc" if c["basis"] == "Calculated" else "pdf", "pdf": c["pdf"], "page": c["page"], "url": c["url"],
                                              "line": "Basic earnings per share", "f": c["why"], "corrected": True}


def eps_problems(d, corrections):
    """A correction that is missing or out of date, and EPS far from profit divided by shares."""
    out = []
    r, urls = row(d, "incomeStatement", "eps"), (d.get("statements") or {}).get("periodSources") or {}
    for p, c in (corrections or {}).items():
        src = ((r or {}).get("sources") or {}).get(p) or {}
        if (urls.get(p) or {}).get("url") != c["url"]:
            out.append(f"EPS {p} was corrected for a filing that is no longer used: check the new filing's EPS note and update epsCorrections")
        elif not src.get("corrected") or abs((src.get("adj") or {}).get("filed", r["values"].get(p) or 0) - c["value"]) > 1e-9:
            out.append(f"EPS {p} is not the corrected figure {c['value']}")
        if not (c.get("why") and c.get("page") and c["url"].startswith("https://www.msx.om/")):
            out.append(f"EPS correction {p} has no reason, page or msx.om filing")
    profit, shares = row(d, "incomeStatement", "netProfit"), float(d.get("sharesOutRaw") or 0)
    for p, v in ((r or {}).get("values") or {}).items():
        whole = ((profit or {}).get("values") or {}).get(p)
        if v is None or whole is None or not shares or p in (corrections or {}):
            continue
        per = whole / shares
        if abs(v - per) > 0.0025 and (v * per < 0 or not 0.2 < v / per < 3):  # minorities, bond interest and average shares stay inside this
            out.append(f"EPS {p} is {v} but profit divided by the shares is {per:.4f}: check the filing's EPS note")
    return out


def apply(d, store):
    """Restate one company's EPS, book value and dividends per share, and the cards that show them."""
    tk = d["ticker"]
    actions = store["companies"].get(tk) or []
    overrides = (store.get("basis") or {}).get(tk)
    d["periodEnds"] = (store.get("periodEnds") or {}).get(tk) or {}
    if not d["periodEnds"]:
        d.pop("periodEnds")
    steps = share_steps(actions)
    correct_eps(d, (store.get("epsCorrections") or {}).get(tk))
    for section, keys in PER_SHARE:
        for key in keys:
            r = row(d, section, key)
            for p, v in (r or {}).get("values", {}).items():
                src = (r.get("sources") or {}).get(p) or {}
                if v is None:
                    continue
                filed = src["adj"]["filed"] if src.get("adj") else v
                day = basis_day(d, key, p, src, overrides)
                f, labels = factor_since(steps, day) if day else (1.0, [])
                src.pop("adj", None)
                if f != 1.0:
                    src["adj"] = {"filed": filed, "factor": round(f, 5), "for": labels}
                    r.setdefault("sources", {})[p] = src
                r["values"][p] = round(filed / f, 4) if f != 1.0 else filed

    dps, paid = row(d, "incomeStatement", "dps"), row(d, "cashFlow", "divPaid")
    st = d.get("statements") or {}
    np_row, payout = row(d, "incomeStatement", "netProfit"), row(d, "keyStats", "payout")
    shares = float(d.get("sharesOutRaw") or 0)
    table = {t.get("period"): t for t in (d.get("financials") or {}).get("tableRows") or []}
    for p in [x["key"] for x in st.get("periods") or []]:
        v, src = dividend_for_period(d, p, actions, ((paid or {}).get("values") or {}).get(p), (store.get("cashFlowDividends") or {}).get(tk) or ())
        if dps:
            dps["values"][p] = v
            dps.setdefault("sources", {}).pop(p, None)
            dps["sources"][p] = src or {"t": "none", "f": ((store.get("dividendNotes") or {}).get(tk) or {}).get(p) or "No dividend for this year in the MSX dividends registry"}
        if p in table:
            table[p]["dps"] = v
        if payout and p != "Q26_CUR":
            np_v = ((np_row or {}).get("values") or {}).get(p)
            payout["values"][p] = round(v * shares / np_v * 100, 1) if v and np_v and np_v > 0 and shares else None
    years = [x["key"] for x in st.get("periods") or [] if not x.get("isYtd")]
    fy = years[-1] if years else None
    for flag in ((store.get("unverified") or {}).get(tk) or []):
        r = row(d, flag["section"], flag["key"])
        if r and r["values"].get(flag["period"]) is not None:
            r["values"][flag["period"]] = None
            r["sources"][flag["period"]] = {"t": "unverified", "f": flag["why"]}
    for key, val in (("corporateActions", actions), ("dividendHistory", dividend_history(d, actions)), ("shareChanges", share_changes(d, actions, (store.get("listed") or {}).get(tk)))):
        d.pop(key, None)
        if val:
            d[key] = val
    d["dpsOmr"] = (((dps or {}).get("values") or {}).get(fy) or 0.0) if dps else (dividends_by_year(actions).get(fy) or {}).get("adjusted", 0.0)
    update_cards(d, fy)
    return d


def update_cards(d, fy):
    eps_r, nav_r = row(d, "incomeStatement", "eps"), row(d, "balanceSheet", "nav")
    eps = ((eps_r or {}).get("values") or {}).get(fy)
    eps_src = ((eps_r or {}).get("sources") or {}).get(fy) or {}
    d["paidAboveEarnings"] = bool(eps is not None and d["dpsOmr"] > 0 and d["dpsOmr"] > eps * 1.05)
    dps_src = ((row(d, "incomeStatement", "dps") or {}).get("sources") or {}).get(fy) or {}
    for c in d.get("valuation") or []:
        lbl, sub = c.get("label") or "", c.get("sub") or ""
        if lbl.startswith("P/E Ratio") and eps is not None and re.match(r"EPS: OMR", sub):
            if eps_src.get("adj"):
                c["sub"] = f"EPS: OMR {eps:.4f} (Adjusted)"
            elif "(Adjusted)" in sub or eps_src.get("corrected"):
                c["sub"] = f"EPS: OMR {eps:.6f}" if 0 < abs(eps) < 0.001 else f"EPS: OMR {eps:.4f}"
        elif "dividend yield" in lbl.lower():
            pre = f"{fy} " if fy and "(FY" in lbl else ""
            if d["dpsOmr"] > 0:
                c["sub"] = f"{pre}DPS: OMR {d['dpsOmr']:.4f}" + (" (Adjusted)" if dps_src.get("adj") else "") + (" • Paid above earnings" if d["paidAboveEarnings"] else "")
            else:
                c["sub"] = f"{pre}DPS: none in the MSX dividends registry"
        if "Book Value/Sh:" in sub and nav_r:
            for p in reversed([x["key"] for x in d["statements"]["periods"]]):
                a = ((nav_r.get("sources") or {}).get(p) or {}).get("adj")
                if nav_r["values"].get(p) is not None:
                    if a and re.search(rf"OMR {a['filed']:.3f}(?!\d)", sub):
                        c["sub"] = sub.replace(f"OMR {a['filed']:.3f}", f"OMR {nav_r['values'][p]:.3f} (Adjusted)", 1)
                    break


def merge_registry(store, rows, tickers):
    """Add cash and bonus rows from the MSX dividends registry that are not stored yet. Returns the new ones."""
    num = lambda v: float(re.sub(r"[^\d.]", "", v or "") or 0)
    today = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=4)).date().isoformat()
    new = []
    for x in rows or []:
        tk = (x.get("Symbol") or "").strip()
        if tk not in tickers:
            continue
        raw_day = (x.get("CutoffDate1") or "").strip()
        try:
            day = datetime.datetime.strptime(raw_day, "%b %d, %Y").date().isoformat()
        except ValueError:
            day = None
        cash, bonus = num(x.get("CashRO1")), num(x.get("BonusShare1"))
        acts = store["companies"].setdefault(tk, [])
        for typ, amount in (("cash", cash), ("bonus", bonus)):
            if not amount:
                continue
            a_id = f"{tk}-{day or raw_day.replace('*', '').strip().replace(' ', '')}-{typ}-{amount:g}"
            if a_id in (store.get("ignored") or {}):
                continue
            old = next((a for a in acts if a["id"] == a_id), None)
            if old:
                if old["status"] == "Upcoming" and day and day <= today:
                    old["status"] = "Approved"
                continue
            a = {"id": a_id, "type": typ, "status": "Approved" if day and day <= today else "Upcoming", "recordDate": day}
            if not day:
                a["recordNote"] = f"MSX shows \"{raw_day.replace('*', '').strip()}\" without a day"
            if "<=" in (x.get("CashRO1") or "") and typ == "cash":
                a["upTo"] = True
            if typ == "cash":
                a["cash"] = amount
                if day:
                    a["fy"] = f"FY{int(day[:4]) - 1 if int(day[5:7]) <= 4 else int(day[:4])}"
            else:
                a["ratio"], a["factor"] = f"{amount:g}%", round(1 + amount / 100, 6)
            if (x.get("Comment_en") or "").strip():
                a["comment"] = x["Comment_en"].strip().capitalize()
            acts.append(a)
            new.append(a_id)
        acts.sort(key=lambda a: a.get("recordDate") or a.get("announced") or "9999", reverse=True)
    return new


STATUSES = ("Proposed", "Upcoming", "Approved", "Paid", "Completed", "Cancelled")
TYPES = ("cash", "bonus", "split", "rights", "conversion", "reduction", "merger", "issue")


def check(store, details):
    """Problems with the corporate actions and every figure adjusted for them (empty when correct)."""
    out = []
    for tk, acts in store["companies"].items():
        bad = lambda msg: out.append((tk, "corporate action", msg))
        ids = [a["id"] for a in acts]
        if len(ids) != len(set(ids)):
            bad("the same action is listed twice")
        steps = [(a["type"], a.get("recordDate") or a.get("effectiveDate")) for a in acts if a.get("factor") and a["status"] in DONE]
        if len(steps) != len(set(steps)):
            bad("two share adjustments on the same date")
        for a in acts:
            if a["type"] not in TYPES or a["status"] not in STATUSES:
                bad(f"{a['id']} has an unknown type or status")
            if a["type"] not in ("cash", "bonus") and not a.get("links"):
                bad(f"{a['id']} has no MSX disclosure link")
            if a["status"] == "Paid" and not a.get("payNote"):
                bad(f"{a['id']} is Paid without the filing that confirms it")
            if a["type"] == "cash" and a["status"] in DONE and not (a.get("cash", 0) > 0 and a.get("fy")):
                bad(f"{a['id']} has no amount or financial year")
            if a.get("exDate") and a.get("recordDate") and a["exDate"] <= a["recordDate"]:
                bad(f"{a['id']} ex-date is not after the record date")
            for link in a.get("links") or []:
                if not link.get("url", "").startswith("https://www.msx.om/") or not link.get("date"):
                    bad(f"{a['id']} has a link that is not a dated msx.om disclosure")
    for tk, d in details.items():
        bad = lambda msg: out.append((tk, "corporate action", msg))
        acts = store["companies"].get(tk) or []
        if (d.get("corporateActions") or []) != acts:
            bad("the company page's actions differ from data/corporate_actions.json")
        if (d.get("dividendHistory") or []) != dividend_history(d, acts):
            bad("the dividend history differs from the approved dividends")
        for msg in eps_problems(d, (store.get("epsCorrections") or {}).get(tk)):
            bad(msg)
        overrides, steps = (store.get("basis") or {}).get(tk), share_steps(acts)
        for section, keys in PER_SHARE:
            for key in keys:
                r = row(d, section, key)
                for p, v in ((r or {}).get("values") or {}).items():
                    src = (r.get("sources") or {}).get(p) or {}
                    if v is None:
                        continue
                    day = basis_day(d, key, p, src, overrides)
                    f = factor_since(steps, day)[0] if day else 1.0
                    adj = src.get("adj")
                    if (f != 1.0) != bool(adj) or (adj and abs(adj["filed"] / f - v) > 6e-5):
                        bad(f"{key} {p} is not the filed figure adjusted once")
        dps, years = row(d, "incomeStatement", "dps"), dividends_by_year(acts)
        for p, v in ((dps or {}).get("values") or {}).items():
            y, src = years.get(fiscal_year(d, p)), (dps.get("sources") or {}).get(p) or {}
            if y and v != y["adjusted"]:
                bad(f"{p} dividends add up to {y['adjusted']} but DPS shows {v}")
            if not y and not src.get("f"):
                bad(f"{p} DPS has no dividend in the registry and no explanation")
        ser = d.get("series") or {}
        for cut, _, label in steps:
            i = next((i for i, x in enumerate(ser.get("fullDates") or []) if x[:10] > cut), 0)
            if i and not 0.7 < ser["prices"][i] / ser["prices"][i - 1] < 1.3:
                bad(f"prices still jump at the {label}")
    return out
