"""Audited years that the full sync does not collect, and the names of the periods around them.

The full sync takes the newest filing of the calendar year and the FY2025 annual report. A company whose year ends in
March, June or August has already filed its next annual report by then, and a company that changed its year-end can
have a gap. data/annual_years.json holds those years as read from the MSX filing. They are added to the page before
the corrections and the corporate actions, so every ratio, card and the screener use the newest audited year.

    python3 scripts/annual_years.py TICKER:FY2026 ...   (Mac only; reads the filing from .msx_cache/quarterly)

FY2026 is the financial year that ends in 2026. Add :restated to also take last year's figures from the new filing,
when the company changed how it presents them.
"""

import json
import re
import sys
import urllib.parse
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STORE_PATH = ROOT / "data" / "annual_years.json"
SECTIONS = ("incomeStatement", "balanceSheet", "cashFlow")
FILES = "https://www.msx.om/MSMDOCS/FinancialReports/"


def load_store(path=STORE_PATH):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def annual_keys(d):
    """The audited years on the page, newest first."""
    return [p["key"] for p in reversed((d.get("statements") or {}).get("periods") or []) if not p.get("isYtd")]


def order(d, wanted):
    """`wanted` names years as if FY2025 were the newest audited year. Moves them on for a company with a newer one."""
    newest = max([2025] + [int(k[2:]) for k in annual_keys(d)])
    return tuple(f"FY{int(p[2:]) + newest - 2025}" if p.startswith("FY") else p for p in wanted)


def fiscal_year(d, period):
    """The financial year that a period belongs to, such as FY2027 for April to September 2026 of a March year."""
    p = next((x for x in (d.get("statements") or {}).get("periods") or [] if x["key"] == period), {})
    return p.get("fiscalYear") or ("FY2026" if period == "Q26_CUR" else period)


def _drop_period(d, key):
    st = d["statements"]
    st["periods"] = [p for p in st["periods"] if p["key"] != key]
    st["periodSources"].pop(key, None)
    for s in SECTIONS + ("keyStats",):
        for r in st.get(s) or []:
            for part in ("values", "sources"):
                (r.get(part) or {}).pop(key, None)
    dp = d.get("debtProfile") or {}
    if dp.get("periodHistory"):
        dp["periodHistory"] = [x for x in dp["periodHistory"] if x["period"] != key]


def _put(d, period, e):
    st = d["statements"]
    if period not in [p["key"] for p in st["periods"]]:
        st["periods"].append({"key": period, "label": period, "isYtd": False, "annualizeFactor": 1.0})
        st["periods"].sort(key=lambda p: (bool(p.get("isYtd")), p["key"]))
    st["periodSources"][period] = {"filingType": e["filingType"], "url": e["url"]}
    for section in SECTIONS:
        table, held = st[section], e["rows"].get(section) or {}
        for key, x in held.items():
            if not any(r["key"] == key and "values" in r for r in table):
                at = next((i for i, r in enumerate(table) if r["key"] == x.get("after")), len(table) - 1)
                table.insert(at + 1, {"key": key, "label": x["label"], "fmt": x["fmt"], "style": x["style"], "values": {p["key"]: None for p in st["periods"]}, "sources": {}})
        for r in table:
            if "values" in r and r["key"] != "dps":
                x = held.get(r["key"]) or {"value": None}
                r["values"][period] = x["value"]
                r.setdefault("sources", {}).pop(period, None)
                if x.get("source"):
                    r["sources"][period] = json.loads(json.dumps(x["source"]))


def apply(d, store):
    """Add the stored years to one company's page. Running it twice gives the same page."""
    c, st = store["companies"].get(d["ticker"]), d.get("statements") or {}
    if not c or not st.get("periods"):
        return d
    for period, e in c["years"].items():
        for key in [k for k, s in st["periodSources"].items() if s["url"] == e["url"] and k.startswith("Q")]:
            _drop_period(d, key)  # an annual report that the sync took for the latest interim filing
        _put(d, period, e)
    for p in st["periods"]:
        if p.get("isYtd") and c.get("interim"):
            p.update(c["interim"])
    _texts(d)
    return d


def _row(d, key):
    return next((r["values"] for s in SECTIONS for r in d["statements"].get(s) or [] if r["key"] == key and "values" in r), {})


def _texts(d):
    """Cards, chart, table and texts that name the newest audited year."""
    from statement_corrections import TABLE, omr
    st, years = d["statements"], annual_keys(d)
    fy, last = years[0], st["periods"][-1]
    for c in d.get("valuation") or []:
        if re.search(r"\(FY\d{4}\)$", c["label"]):
            c["label"] = re.sub(r"\(FY\d{4}\)$", f"({fy})", c["label"])
        eps = _row(d, "eps").get(fy)
        if c["label"].startswith("P/E Ratio"):
            c["sub"] = "EPS: N/A" if eps is None else f"EPS: OMR {eps:.3f}" if round(eps, 3) == eps else f"EPS: OMR {eps:.4f}"
    d["latestFiscalYear"] = f"{fy} Audited" + (f" + {last['label']}" if last.get("isYtd") else "")
    f, shown = d.get("financials"), list(reversed(years))
    if f:
        f["years"] = shown
        for col, key in (("primary", "revenue"), ("secondary", "ebitda"), ("netIncome", "netProfit")):
            f[col] = [round((_row(d, key).get(y) or 0) / 1e6, 2) for y in shown]
        f["tableRows"] = [{"period": p["label"], **{col: _row(d, key).get(p["key"]) for col, key in {**TABLE, "dps": "dps"}.items()}} for p in st["periods"]]
    money = lambda key: "N/A" if _row(d, key).get(fy) is None else omr(_row(d, key)[fy])
    text = f"{fy} Financial Snapshot: Revenue of {money('revenue')} and Net Profit of {money('netProfit')} (Total Assets: {money('assets')})."
    d["highlights"] = [text if "Financial Snapshot:" in h else h for h in d.get("highlights") or []]
    entry = next((x for x in d.get("filings") or [] if x["sourceUrl"] == st["periodSources"][fy]["url"]), None)
    if entry:
        entry["filingType"] = f"{fy}-Annual"
    elif d.get("filings"):
        d["filings"].insert(1, {"filingType": f"{fy}-Annual", "period": "Yearly (Audited)", "year": fy[2:], "uploadDate": filed_on(st, fy), "title": f"Audited annual report {fy[2:]}",
                                "sourceUrl": st["periodSources"][fy]["url"]})


def filed_on(st, period):
    """The filing date printed in the names of the PDFs, or an empty text."""
    for r in st["incomeStatement"]:
        m = re.search(r"_(\d{2})(\d{2})(20\d{2})_", ((r.get("sources") or {}).get(period) or {}).get("pdf") or "")
        if m:
            return f"{m[3]}-{m[2]}-{m[1]}"
    return ""


def check(store, details, quarterly=None):
    """Pages whose newest audited year is older than an audited filing known to the site."""
    out = []
    for tk, c in store["companies"].items():
        st = (details.get(tk) or {}).get("statements") or {}
        for period, e in c["years"].items():
            if (st.get("periodSources") or {}).get(period, {}).get("url") != e["url"]:
                out.append((tk, f"{period} is not the audited year in data/annual_years.json"))
                continue
            for s, rows in e["rows"].items():
                for key, x in rows.items():
                    r = next((r for r in st[s] if r["key"] == key and "values" in r), None)
                    if not r or not r.get("values") or period not in r["values"]:
                        out.append((tk, f"{key} {period} is missing from the page"))
        if not all(e["url"].startswith("https://www.msx.om/") for e in c["years"].values()):
            out.append((tk, "an added year has no msx.om filing"))
    for tk, d in details.items():
        st = d.get("statements") or {}
        if not st.get("periods"):
            continue
        newest = max(annual_keys(d), default="FY0000")
        for p in st["periods"]:
            url = urllib.parse.unquote(((st.get("periodSources") or {}).get(p["key"]) or {}).get("url") or "")
            if p.get("isYtd") and "_Yearly" in url:
                out.append((tk, f"{p['label']} comes from an annual report: add the year with scripts/annual_years.py"))
        known = [f"FY{k[:4]}" for k in ((quarterly or {}).get(tk) or {}).get("files") or {} if k.endswith("-FY")]
        if known and max(known) > newest:
            out.append((tk, f"the page's newest audited year is {newest} but {max(known)} is filed: add it with scripts/annual_years.py"))
    return out


def ageing(details, today):
    """Companies whose newest audited year ended over 16 months ago. Only a reminder: they may not have filed."""
    from corporate_actions import period_end
    month = lambda text: int(text[:4]) * 12 + int(text[5:7])
    return [tk for tk, d in details.items() if annual_keys(d) and month(today) - month(period_end(d, annual_keys(d)[0])) > 16]


def _plain(text):
    return re.sub(r"\W+", "", text or "").lower()


def printed(path):
    """{pdf: [(line, {(end date): figure}, page)]} for the group's columns, matched to the dates by position on the page."""
    import quarterly as q
    out = {}
    with zipfile.ZipFile(path) as z:
        for n in z.namelist():
            name = Path(n).name
            if name[:2] in ("2_", "3_", "4_") and name.lower().endswith(".pdf"):
                out[name] = [(_plain(line), q.by_period(t, values, dated=lambda r: r[1]), page) for t in q.tables(q.statement_words(z.read(n))) for line, values, page in t["rows"] if values]
    return out


def under_date(rows, line, end):
    """Figures printed on a line under one date. A long line can be cut on the page, so its beginning is enough."""
    want = _plain(line)
    return [got[end] for name, got, _ in rows if got.get(end) is not None and (name == want or len(name) >= 25 and (want.startswith(name) or name.startswith(want)))]


def read_year(tk, period, restated):
    """One audited year, read with the full sync's parser from the cached filing and checked by position on the page."""
    import corporate_actions
    import quarterly as q
    import sync_all_msx as s
    cached = lambda url: q.CACHE / urllib.parse.unquote(url.rsplit("/", 1)[-1])
    s.http_get = lambda url, **_: cached(url).read_bytes()
    with open(ROOT / "data" / f"{tk}.json", encoding="utf-8") as f:
        d = json.load(f)
    d["periodEnds"] = corporate_actions.load_store()["periodEnds"].get(tk) or {}
    url = FILES + urllib.parse.quote(f"{tk}_{period[2:]}_Yearly (Audited)_e.zip")
    found = s.parse_filing_zip_in_memory(url, "", None, False)
    if not found:
        raise SystemExit(f"{tk}: {url} could not be read")
    prior = f"FY{int(period[2:]) - 1}"
    flat, *_ = s.build_statements_payload(tk, d["sector"], False, None, {prior: found["prior"], period: found["current"]}, None, None, float(d["sharesOutRaw"]))
    shown = printed(cached(url))
    out = {}
    for p in [period] + ([prior] if restated else []):
        rows, end = {}, corporate_actions.period_end(d, p)
        for section in SECTIONS:
            before = None
            for r in flat[section]:
                if "values" not in r or r["key"] == "dps":
                    before = r["key"]
                    continue
                v, src = r["values"].get(p), (r.get("sources") or {}).get(p) or {}
                model = next((x for x in (r.get("sources") or {}).values() if x.get("t") == "pdf"), {})
                if v is None and model:  # a comparative that the parser missed
                    got = under_date(shown.get(model["pdf"], []), model["line"], end)
                    if got:
                        sign = -1 if r["key"] in ("capex", "divPaid", "interestPaid", "taxPaid", "debtRepaid") else 1
                        v, src = (sign * abs(got[0]) if sign < 0 else got[0]) * model["mult"], {**model, "raw": got[0]}
                elif src.get("t") == "pdf" and src.get("raw") is not None:
                    got = under_date(shown.get(src["pdf"], []), src["line"], end)
                    if not any(abs(abs(g) - abs(src["raw"])) < 0.006 for g in got):
                        print(f"   {tk} {r['key']} {p}: {src['raw']} is not printed under {end} on the line '{src['line']}' ({got or 'nothing there'}), left out")
                        v = None
                if v is not None:
                    if r["key"] == "nav" and src.get("raw") and any(x["key"] == "equity" and abs(x["values"][p] / float(d["sharesOutRaw"]) / src["raw"] - 1) < 0.2 for x in flat["balanceSheet"]):
                        v = src["raw"]  # printed in rials; the parser takes large figures for baisas
                    rows.setdefault(section, {})[r["key"]] = {"value": v, "source": src, "label": r["label"], "fmt": r["fmt"], "style": r["style"], "after": before}
                before = r["key"]
        inc = rows["incomeStatement"]
        if "da" in inc or "da" in rows["cashFlow"]:
            da = (inc.get("da") or rows["cashFlow"]["da"])["value"]
            inc["ebitda"]["value"] = inc["opProfit"]["value"] + abs(da)
        out[p] = {"url": url, "filingType": f"{period}-Annual", "rows": rows}
    return dict(sorted(out.items()))


def main(args):
    store = load_store() if STORE_PATH.exists() else {"companies": {}}
    for a in args:
        tk, period, *more = a.split(":")
        years = read_year(tk, period, "restated" in more)
        store["companies"].setdefault(tk, {"years": {}})["years"].update(years)
        print(tk, {p: {k: x["value"] for s in e["rows"].values() for k, x in s.items() if k in ("revenue", "opProfit", "netProfit", "eps", "assets", "ocf")} for p, e in years.items()})
    with open(STORE_PATH, "w", encoding="utf-8") as f:
        json.dump(store, f, ensure_ascii=False, indent=1)
        f.write("\n")


if __name__ == "__main__":
    main(sys.argv[1:])
