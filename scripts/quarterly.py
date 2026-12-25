#!/usr/bin/env python3
"""Standalone quarterly results: the only place quarterly figures are calculated.

Run by hand after each results season, on a Mac (it reads the filings with PDFKit):
    python3 scripts/quarterly.py BKMB OTEL
Filings are cached in .msx_cache/quarterly. Each company gets data/quarterly/<TICKER>.json with the figures as filed
(`filed`) and the quarters built from them (`rows`). `check` rebuilds the quarters from the filed figures, without PDFs.

Rules
- Q1, Q2 and Q3 income figures are reported by the filings. Q4 = full year - nine months.
- A first quarter without a filing of its own (OMIF before its listing) = half year - second quarter, both from one filing.
- When last year's comparative misses its own total and the figure as first filed fits it, the first figure is used.
- Cash flow statements only give year-to-date totals, so Q2, Q3 and Q4 are subtracted.
- A subtraction or a growth rate never mixes figures from before and after an accounting change
  (`changes` in data/quarterly_notes.json). If the same basis is not available, the result is None with a reason.
- EPS = profit of ordinary shareholders / weighted average shares given by the filings, never a difference of two EPS.
"""
import calendar
import json
import re
import subprocess
import sys
import tempfile
import time
import urllib.parse
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "quarterly"
NOTES_PATH = ROOT / "data" / "quarterly_notes.json"
CACHE = ROOT / ".msx_cache" / "quarterly"
FILE_URL = "https://www.msx.om/MSMDOCS/FinancialReports/"
FILED_METRICS = ("revenue", "opProfit", "da", "netProfit", "attributable", "cfo")
SHOWN = 8  # quarters on the page
MAX_GAP = 0.05  # quarters further than this from the filing's own total are not shown
MATERIAL = 0.001  # a reprinted total that moved less than this does not stop a subtraction
SPAN = {"H1": "first half", "9M": "nine months", "6M": "six months"}
PARTS = {"H1": ("Q1", "Q2"), "9M": ("H1", "Q3"), "6M": ("Q2", "Q3")}  # what each year-to-date total is made of
# Month in which the financial year ends, when it is not December. A year has the name of the year in which it ends.
# OEIO moved from December to March in 2026: its quarters keep calendar names, and April to September 2026 is "2026-6M".
YEAR_END = {"AAIC": 3, "AMII": 3, "NBII": 3, "AFAI": 6, "BACS": 8, "OETI": 8, "SAHS": 11}
MOVED = {"OEIO": ("2026-04-01", 3)}  # first day on the new financial year, and its last month
ORDER = ("Q1", "Q2", "Q3", "FY")

# ---------------------------------------------------------------- reading the filings

JXA = r"""
ObjC.import('PDFKit');
function run(argv){const d=$.PDFDocument.alloc.initWithURL($.NSURL.fileURLWithPath(argv[0]));if(d.isNil())return '[]';const P=[];
for(let p=0;p<Math.min(d.pageCount,4);p++){const g=d.pageAtIndex(p),s=g.string.isNil()?'':g.string.js,W=[],re=/\S+/g;let m;
while((m=re.exec(s))){if(!/[0-9A-Za-z]/.test(m[0])&&m[0]!=='/')continue;const b=g.selectionForRange($.NSMakeRange(m.index,m[0].length)).boundsForPage(g);
W.push([m[0],b.origin.x,b.origin.x+b.size.width,b.origin.y+b.size.height/2])}P.push(W)}return JSON.stringify(P)}
"""

LINES = {
    "revenue": (r"Total operating income", r"Revenue"),
    "opProfit": (r"Profit \(loss\) from operating activities",),
    "netProfit": (r"Net Profit / \(Loss\) for the [Pp]eriod", r"Profit \(loss\) for (?:the )?period", r"Profit \(loss\)"),
    "attributable": (r"Profit \(loss\), attributable to owners of (?:parent|Bank)",),
    "minority": (r"Profit \(loss\), attributable to non-controlling interests",),
    "da": (r"Adjustments for depreciation and amorti[sz]ation expense",),  # cash flow statement, as on the company page: the income statement's expense tables are often incomplete
    "eps": (r"Total basic earnings \(loss\) per share", r"Basic earnings \(loss\) per share from continuing operations"),
    "cfo": (r"Net cash flows from \(used in\) operating activities",),
    "capital": (r"(?:Share|Issued) [Cc]apital",),
}
# Companies whose statements have no plain "Revenue" line. `lines` are tried before the general ones, `page` names the
# matching rows of the company page, `noEbitda` and `noMargin` say why a row is left out or empty.
NO_PROFIT_LINE = "The filings of this company give no operating profit before finance costs, so EBITDA is not shown."
MIXED = "Not meaningful: much of the profit comes from outside this line"
LAYOUTS = {
    "finance": {"tickers": ("NFCI", "AOFS", "UFCI", "TFCI", "MFCI"), "label": "Net Finance Income", "page": ("netFinanceIncome",),
                "noEbitda": "EBITDA is not shown for finance companies: interest is their main cost of doing business.",
                "lines": {"revenue": (r"Net finance income",), "netProfit": (r"Net profit \(loss\)",), "eps": (r"Basic earnings \(loss\) per share",)}},
    "insurance": {"tickers": ("LIVA", "DICS", "OUIC", "OQIC", "AFIC", "MCTI"), "label": "Insurance Revenue", "page": ("revenue",), "noEbitda": "EBITDA is not shown for insurers.",
                  "lines": {"revenue": (r"Insurance revenue",), "netProfit": (r"Profit for the (?:period|year)",), "eps": (r"Earnings per share basic and diluted",)}},
    "reinsurance": {"tickers": ("ORIC",), "label": "Reinsurance Revenue", "page": ("revenue",), "noEbitda": "EBITDA is not shown for insurers.", "lines": {}},
    "takaful": {"tickers": ("AMAT", "TAOI"), "label": "Total Income for Shareholders", "page": ("revenue",),
                "noEbitda": "Only the shareholders' part is shown: the policyholders' fund does not belong to them. EBITDA is not shown for insurers.",
                "lines": {"revenue": (r"Total income for shareholders",), "netProfit": (r"Net Profit / \(Loss\)",), "eps": (r"Basic earnings \(loss\) per share",)}},
    "fund": {"tickers": ("PRFD", "OMRF", "AMAN"), "label": "Total Revenue", "page": ("revenue",), "noEbitda": NO_PROFIT_LINE,
             "lines": {"revenue": (r"Total revenue",), "netProfit": (r"Net profit \(loss\)",), "eps": (r"Profit / \(loss\) per unit",), "capital": (r"Unit capital",)}},
    "broker": {"tickers": ("FSCI",), "label": "Total Revenue", "page": ("revenue",), "noEbitda": NO_PROFIT_LINE, "lines": {"revenue": (r"Total revenue",)}},
    "investment": {"tickers": ("SIHC", "FINC", "OEIO"), "label": "Income from Investments", "page": ("investmentIncome",), "noMargin": MIXED, "lines": {"revenue": (r"Income from investments in securities",)}},
    "holding": {"tickers": ("AAIC", "AMII"), "label": "Income from Investments", "page": ("investmentIncome",), "noMargin": MIXED, "lines": {"revenue": (r"Income from investments in securities",)},
                "noEbitda": "EBITDA is not shown: this company's cash flow statement gives no depreciation."},
    "mixed": {"tickers": ("OMVS",), "label": "Insurance Revenue", "page": ("revenue",), "noMargin": MIXED, "lines": {"revenue": (r"Insurance revenue",)},
              "noEbitda": "EBITDA is not shown: most of this group's revenue comes from insurance."},
}
FACE = {"3_": ("revenue", "opProfit", "netProfit", "attributable", "minority", "eps"), "4_": ("da", "cfo"), "2_": ("capital",)}
VALUE = re.compile(r"\(?-?\d[\d,]*(?:\.\d+)?\)?")
DATE = re.compile(r"-?(\d\d/\d\d/\d{4})(?:-(\d\d/\d\d/\d{4}))?-?")
KIND = ("Consolidated", "Standalone")


def layout_of(ticker):
    """What the page needs to know about a company with its own layout, or None."""
    for name, x in LAYOUTS.items():
        if ticker in x["tickers"]:
            return {"name": name, **{k: list(x[k]) if k == "page" else x[k] for k in ("label", "page", "noEbitda", "noMargin") if k in x}}
    return None


def amount(token):
    return (-1 if token[0] in "(-" else 1) * float(token.strip("()-").replace(",", ""))


def fiscal(day, end=12):
    """(year, month of the year) of a date, in a financial year that ends with month `end`."""
    y, m = int(day[:4]), int(day[5:7])
    return y + (m > end), (m - end - 1) % 12 + 1


def period_of(rng, end=12, moved=None):
    """'2025-Q2' for three months, '2025-H1' / '2025-9M' / '2025-FY' for the year to date."""
    (y1, m1), (y2, m2) = (fiscal(d, end) for d in rng)
    keys = {(1, 3): "Q1", (4, 6): "Q2", (7, 9): "Q3", (1, 6): "H1", (1, 9): "9M", (1, 12): "FY"}
    if moved and y1 == y2 and (m1, m2) == (4, 9):
        return f"{y1}-6M"
    if y1 != y2 or (m1, m2) not in keys:
        raise ValueError(f"not a period of a financial year that ends with month {end}: {rng}")
    return f"{y1}-{keys[(m1, m2)]}"


def period_names(period, end=12, moved=None):
    """What the page shows for a period: its real months, and its name in the company's financial year."""
    year, part = int(period[:4]), period[5:]
    first, last = {"Q1": (1, 3), "Q2": (4, 6), "Q3": (7, 9), "Q4": (10, 12), "H1": (1, 6), "9M": (1, 9), "FY": (1, 12), "6M": (4, 9)}[part]
    day = lambda n: ((year - (end < 12)) * 12 + end % 12 + n - 1)
    (y1, m1), (y2, m2) = divmod(day(first), 12), divmod(day(last), 12)
    month = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
    months = f"{month[m1]}{f' {y1}' if y1 != y2 else ''}–{month[m2]} {y2}"
    if moved and f"{y1}-{m1 + 1:02d}-01" >= moved[0]:
        (fy, a), (_, b) = fiscal(f"{y1}-{m1 + 1:02d}", moved[1]), fiscal(f"{y2}-{m2 + 1:02d}", moved[1])
        return [months, f"{ {(1, 3): 'Q1', (4, 6): 'Q2', (7, 9): 'Q3', (10, 12): 'Q4', (1, 6): 'H1', (1, 9): '9M', (1, 12): 'Full year'}[(a, b)]} FY{fy}"]
    if moved and part == "Q1" and str(year) == moved[0][:4]:
        return [months, "Change of year-end"]
    return [months, f"{'Full year' if part == 'FY' else part} FY{year}"]


def statement_words(blob):
    """Every word of the first four pages with its position: [[[text, left, right, middle], ...] per page]."""
    with tempfile.TemporaryDirectory() as tmp:
        pdf, js = Path(tmp, "statement.pdf"), Path(tmp, "words.js")
        pdf.write_bytes(blob)
        js.write_text(JXA)
        return json.loads(subprocess.run(["osascript", "-l", "JavaScript", str(js), str(pdf)], capture_output=True, text=True, timeout=60).stdout or "[]")


def tables(pages):
    """The statement's tables: [{cols: [{x, d, kind}], rows: [(label, {column: value}, page)]}].

    Filings print their columns in different orders, and not every line has a figure in every column, so each figure
    belongs to the header date it stands under."""
    iso = lambda s: "-".join(reversed(s.split("/")))
    out, kinds, cur = [], [], None  # a table can continue on the next page
    for number, page in enumerate(pages, 1):
        lines, pend = {}, []
        for w in page:
            lines.setdefault(next((y for y in lines if abs(y - w[3]) < 2.2), w[3]), []).append(w)
        for y in sorted(lines, reverse=True):
            words = sorted(lines[y], key=lambda w: w[1])
            named = [(w[2], w[0]) for w in words if w[0] in KIND]
            dates = [w for w in words if DATE.fullmatch(w[0])]
            if len(named) >= 2:
                kinds, pend = named, []
            if len(dates) >= 2 and not any(VALUE.fullmatch(w[0]) for w in words):
                pend += dates  # start and end dates can be on two lines
                cols = []
                for w in sorted(pend, key=lambda w: w[2]):
                    c = next((c for c in cols if abs(c["x"] - w[2]) < 9), None)
                    if not c:
                        c = {"x": w[2], "d": []}
                        cols.append(c)
                    c["d"] += [iso(x) for x in re.findall(r"\d\d/\d\d/\d{4}", w[0])]
                for c in cols:
                    c["kind"] = min(kinds, key=lambda k: abs(k[0] - c["x"]))[1] if kinds else KIND[0]
                if cur and not any(r[1] for r in cur["rows"]):
                    out.pop()
                cur = {"cols": cols, "rows": []}
                out.append(cur)
                continue
            if cur is None or len(named) >= 2:
                continue
            left = min(c["x"] for c in cur["cols"]) - 28
            figures = [w for w in words if VALUE.fullmatch(w[0]) and w[2] > left]
            values = {}
            if figures:  # a title can stand between the start and end dates of the header
                pend = []
            for w in figures:
                i = min(range(len(cur["cols"])), key=lambda i: abs(cur["cols"][i]["x"] - w[2]))
                values[i] = None if i in values else amount(w[0])  # two figures under one date: unreadable
            cur["rows"].append((" ".join(w[0] for w in words if w not in figures), values, number))
    return out


def by_period(table, values, dated=period_of):
    """{period: value} of one line. Group figures only: parent company columns are skipped."""
    cols = table["cols"]
    use = KIND[0] if any(c["kind"] == KIND[0] for c in cols) else KIND[1]
    out = {}
    for i, c in enumerate(cols):
        if c["kind"] == use and values.get(i) is not None:
            period = dated((min(c["d"]), max(c["d"])))
            if period:
                out.setdefault(period, values[i])
    return out


def takaful_tables(pages):
    """Year-to-date tables of a takaful company: only the first column, headed Takaful Institution, is the shareholders'."""
    iso = lambda s: "-".join(reversed(s.split("/")))
    out, cur = [], None
    for number, page in enumerate(pages, 1):
        lines = {}
        for w in page:
            lines.setdefault(next((y for y in lines if abs(y - w[3]) < 2.2), w[3]), []).append(w)
        for y in sorted(lines, reverse=True):
            words = sorted(lines[y], key=lambda w: w[1])
            dates = re.fullmatch(r"(\d\d/\d\d/\d{4})-(\d\d/\d\d/\d{4})", words[0][0])
            if dates:
                cur = {"cols": [{"x": None, "d": [iso(d) for d in dates.groups()], "kind": KIND[0]}], "rows": []}
                out.append(cur)
                continue
            if cur is None:
                continue
            head = next((w for w in words if re.fullmatch(r"Institu\w+", w[0])), None)
            if head and cur["cols"][0]["x"] is None:
                cur["cols"][0]["x"] = head[2]
            x = cur["cols"][0]["x"]
            if x is None:
                continue
            figures = [w for w in words if VALUE.fullmatch(w[0]) and w[2] > x - 28]
            own = [w for w in figures if abs(w[2] - x) < 30]  # policyholders' columns start further right
            cur["rows"].append((" ".join(w[0] for w in words if w not in figures), {0: amount(own[0][0])} if len(own) == 1 else {}, number))
    return out


def line_of(tabs, metric, own=(), dated=period_of):
    """The first printed line of a metric that has figures: ({period: value}, label, page). `own`: the layout's lines, tried first."""
    dated = (lambda r: r[1]) if metric == "capital" else dated
    for pattern in (*own, *LINES[metric]):
        for table in tabs:
            for label, values, page in table["rows"]:
                if values and re.fullmatch(pattern, label.strip()):
                    got = by_period(table, values, dated)
                    if got:
                        return got, label.strip(), page
    return None


def read_filing(path, layout=None, end=12, moved=None):
    """Every figure of one filing: {metric: {period: {v, line, page, pdf}}} and its unit."""
    def dated(rng):
        try:
            return period_of(rng, end, moved)
        except ValueError:
            if end == 12 and not moved:
                raise
            return None  # a year of another length, before the company moved its year-end (NBII FY2023 has nine months)
    out, unit, own = {}, None, LAYOUTS[layout]["lines"] if layout else {}
    with zipfile.ZipFile(path) as z:
        names = {Path(n).name[:2]: n for n in z.namelist() if n.lower().endswith(".pdf") and not n.startswith("__MACOSX")}
        for prefix, metrics in FACE.items():
            pages = statement_words(z.read(names[prefix]))
            printed = {w[0].split("/")[0] for page in pages for w in page if w[0].endswith("/Omani")}
            unit = unit or (1000 if "Thousands" in printed else 1 if "Actuals" in printed else None)
            if not unit:
                raise ValueError(f"unit not found in {names[prefix]}")
            split = layout == "takaful" and prefix != "3_"  # one table for each year
            tabs = takaful_tables(pages) if split else tables(pages)
            for metric in metrics:
                for group in ([t] for t in tabs) if split else (tabs[:1] if prefix == "3_" else tabs,):
                    got = line_of(group, metric, own.get(metric, ()), dated)
                    for p, v in (got[0] if got else {}).items():
                        out.setdefault(metric, {}).setdefault(p, {"v": v if metric == "eps" else round(v * unit, 2), "line": got[1], "page": got[2], "pdf": Path(names[prefix]).name})
    return out, unit


def filings(ticker, first_year=2024):
    """Interim and audited filings since first_year, downloaded slowly and kept in the cache. The latest version of each counts."""
    sys.path.insert(0, str(Path(__file__).parent))
    import sync_all_msx as s
    CACHE.mkdir(parents=True, exist_ok=True)
    ref, found = f"https://www.msx.om/snapshot.aspx?s={ticker}", {}
    for year in range(first_year, time.localtime().tm_year + 1):
        listing = CACHE / f"{ticker}_{year}.json"
        if not listing.exists():
            rows = s.http_post_json("https://www.msx.om/snapshot.aspx/FinancialsReports", {"Symbol": ticker, "Year": str(year)}, ref)["d"]
            listing.write_text(json.dumps(rows, ensure_ascii=False))
            time.sleep(1)
        for r in json.loads(listing.read_text()):
            name, label = r.get("FileNameEn") or "", r.get("NameEn") or ""
            if not name.endswith(".zip") or label.startswith("Yearly (Un"):
                continue
            path = CACHE / name
            if year == first_year and label[:2] in ("Q1", "Q2") and not path.exists() and YEAR_END.get(ticker) != 8:
                continue  # the next year's filings repeat these quarters, except those of BACS and OETI, which leave last year's columns empty
            if not path.exists():
                path.write_bytes(s.http_get(FILE_URL + urllib.parse.quote(name), headers={"Referer": ref}, timeout=40, retries=1))
                time.sleep(1)
            key = f"{year}-{'FY' if label.startswith('Yearly') else label[:2]}"
            found.setdefault(key, (path, label))
    return dict(sorted(found.items(), key=lambda kv: filing_rank(kv[0])))


def filing_rank(key):
    return int(key[:4]) * 4 + ORDER.index(key[5:])


def collect(ticker, bank=False, units=(), entered=None, fixed=None):
    """Figures as filed: filed[metric][period] = {"first": {...}, "later": {...}}, later being the next year's comparative."""
    filed, files, capital, eps_filed = {}, {}, {}, {}
    layout, end, moved = layout_of(ticker) or {}, YEAR_END.get(ticker, 12), MOVED.get(ticker)
    listed = filings(ticker)
    if end != 12 or moved:  # MSX files these under the calendar year in which the financial year began or ended: use the dates printed inside
        found = {}
        for key, (path, label) in listed.items():
            read = (entered or {}).get(key) or read_filing(path, layout.get("name"), end, moved)[0]
            last = max((p for m in ("netProfit", "cfo") for p in read.get(m, {})), key=lambda p: (quarter_of(p), p[5:] == "FY"))
            real = f"{last[:4]}-FY" if last.endswith("FY") else quarter_of(last)
            if real in found:
                raise ValueError(f"{ticker}: {path.name} and {found[real][0].name} are for the same period {real}")
            found[real] = (path, label, key[:4])
        listed = dict(sorted(found.items(), key=lambda kv: filing_rank(kv[0])))
    for key, (path, label, *msx_year) in listed.items():
        if key in (entered or {}):  # scans and older formats: read by eye and entered in quarterly_notes.json
            figures, unit = {m: {p: dict(x) for p, x in ps.items()} for m, ps in entered[key].items()}, 1
        else:
            figures, unit = read_filing(path, layout.get("name"), end, moved)
        if key in units:  # the filing's heading names the wrong unit
            figures = {m: {p: {**x, "v": x["v"] if m == "eps" else round(x["v"] / unit * units[key]["unit"], 2)} for p, x in ps.items()} for m, ps in figures.items()}
            unit = units[key]["unit"]
        if bank or layout.get("noEbitda"):
            for m in ("da",) if bank else ("da", "opProfit"):
                figures.pop(m, None)
        for p in [p for p, x in figures.get("netProfit", {}).items() if not x["v"] and p not in figures.get("revenue", {})]:
            for m in ("netProfit", "attributable", "eps"):
                figures.get(m, {}).pop(p, None)  # a column left empty prints its totals as 0
        minority = figures.pop("minority", {})
        for period, x in figures.pop("eps", {}).items():
            if period[:4] == key[:4]:
                eps_filed[period] = {"v": x["v"], "filing": key, "page": x["page"], "pdf": x["pdf"]}
        for day, x in figures.pop("capital", {}).items():
            if fiscal(day, end)[0] == int(key[:4]) or day not in capital:
                capital[day] = {**x, "filing": key, **(fixed or {}).get(day, {})}
        # Without minority shareholders, all of net profit belongs to the shareholders and many filings leave the line blank
        if "attributable" not in figures and not any(x["v"] for x in minority.values()):
            figures["attributable"] = dict(figures.get("netProfit", {}))
        files[key] = {"name": label, "url": FILE_URL + urllib.parse.quote(path.name), "unit": unit, **({"year": msx_year[0]} if msx_year else {})}
        for metric, periods in figures.items():
            for period, x in periods.items():
                slot = "first" if period[:4] == key[:4] else "later"
                filed.setdefault(metric, {}).setdefault(period, {})[slot] = {**x, "filing": key}
    return {"files": files, "filed": filed, "capital": dict(sorted(capital.items())), "epsFiled": eps_filed}


# ---------------------------------------------------------------- share counts

def quarter_of(period):
    """The last quarter of a period: 2025-9M ends with 2025-Q3."""
    return period.replace("H1", "Q2").replace("9M", "Q3").replace("6M", "Q3").replace("FY", "Q4")


def quarter_end(quarter, end=12):
    """The last day of a quarter."""
    y, m = divmod((int(quarter[:4]) - (end < 12)) * 12 + end % 12 + int(quarter[-1]) * 3 - 1, 12)
    return f"{y}-{m + 1:02d}-{calendar.monthrange(y, m + 1)[1]}"


NEW_SHARES = ("rights", "conversion", "issue", "reduction", "merger")  # these change the share count without a factor


def share_counts(store, notes, company, actions):
    """Shares behind each quarter's EPS, from the share capital at its start and end.

    When the capital did not change, or changed only by bonus shares or splits, every quarter has today's share count.
    Other changes (rights issues, conversions) need the weighted average from the EPS note, entered in quarterly_notes.json.
    Shares issued after the latest balance sheet are not in any quarter yet: notes["issued"] then gives the count before them."""
    if notes.get("noAutoShares"):
        return {}
    capital, year_end = store.get("capital", {}), store.get("yearEnd", 12)
    if not capital:
        return {}
    issued = notes.get("issued") or {"value": company["sharesOutRaw"]}
    last_day = max(capital)
    later = [a for a in actions if a["type"] in NEW_SHARES and not a.get("factor") and a["status"] == "Completed" and (a.get("effectiveDate") or "") > last_day]
    steps, product = [1.0], 1.0
    for a in sorted((a for a in actions if a.get("factor") and a["status"] not in ("Proposed", "Cancelled") and (a.get("exDate") or a.get("effectiveDate") or "") <= last_day), key=lambda a: a.get("exDate") or a.get("effectiveDate") or "", reverse=True):
        product *= a["factor"]
        steps.append(product)
    same = lambda day: any(abs(capital[last_day]["v"] / capital[day]["v"] / s - 1) < 0.0005 for s in steps)
    out = {}
    for quarter in {quarter_of(p) for m in ("revenue", "netProfit") for p in store["filed"].get(m, {}) if not p.endswith("FY")} | {f"{fiscal(d, year_end)[0]}-Q4" for d in capital if fiscal(d, year_end)[1] == 12}:
        start, end = quarter_end(before(quarter, 1), year_end), quarter_end(quarter, year_end)
        if later and not notes.get("issued"):
            out[quarter] = {"value": None, "reason": f"The share count changed on {later[0]['effectiveDate']}, after the latest filing, and the count before it is not confirmed"}
        elif start not in capital or end not in capital:
            out[quarter] = {"value": None, "reason": "The share capital at the start or end of this quarter is not in the filings"}
        elif not (same(start) and same(end)):
            out[quarter] = {"value": None, "reason": "The share capital changed in or after this quarter, and the average share count of the quarter is not confirmed"}
        else:
            bonus = capital[start]["v"] != capital[last_day]["v"] or capital[end]["v"] != capital[last_day]["v"]
            basis = "Issued shares, adjusted for later bonus shares or splits (share capital from the balance sheet)" if bonus else "Issued shares. The share capital on the balance sheet did not change in this quarter"
            out[quarter] = {"value": issued["value"], "basis": basis + (f". {issued['why']}" if issued.get("why") else ""), "filing": capital[end]["filing"], "page": capital[end]["page"]}
    if notes.get("bonds"):  # interest on perpetual bonds comes before ordinary shareholders and differs by quarter
        for quarter, s in out.items():
            x = notes["bonds"].get(quarter)
            if s["value"] is None:
                continue
            if x is None or x.get("interest") is None:
                out[quarter] = {"value": None, "reason": (x or {}).get("reason", "The interest on perpetual bonds in this quarter is not confirmed")}
            else:
                s.update(bondInterest=x["interest"], filing=x["filing"], page=x["page"], basis=f"{s['basis']}. {x['basis']}")
    return dict(sorted(out.items()))


# ---------------------------------------------------------------- building the quarters

def before(quarter, steps):
    n = int(quarter[:4]) * 4 + int(quarter[-1]) - 1 - steps
    return f"{n // 4}-Q{n % 4 + 1}"


class Builder:
    def __init__(self, store, notes):
        self.filed, self.notes = dict(store["filed"]), {**notes, "shares": {**store.get("shares", {}), **notes.get("shares", {})}}
        self.unit = max(f["unit"] for f in store["files"].values())
        self.tol = 2 * self.unit  # rounding of two printed figures
        self.names = store.get("names", {})
        for u in notes.get("unusable", []):  # a filed figure that is provably wrong is never shown or subtracted
            for m in u["metrics"]:
                self.filed[m] = {p: {k: v for k, v in x.items() if p != u["period"] or u.get("slot", k) != k} for p, x in self.filed[m].items()}
                self.filed[m] = {p: x for p, x in self.filed[m].items() if x}
        self.set_aside = {}
        for metric, periods in self.filed.items():
            for period in periods:
                self.compare_versions(metric, period)
        self.contradicted = {}
        for metric, periods in self.filed.items():
            for period in periods:
                self.compare_with_total(metric, period)

    def compare_versions(self, metric, period):
        """A comparative printed a year later is set aside when it misses its own total, the total did not change, and the figure as first filed fits it."""
        year, part = period.split("-")
        slots = self.filed[metric].get(period, {})
        if part not in SPAN or set(slots) != {"first", "later"} or abs(slots["first"]["v"] - slots["later"]["v"]) > max(self.tol, MATERIAL * abs(slots["first"]["v"])):
            return
        prev, last = PARTS[part]
        a, z = (self.filed[metric].get(f"{year}-{p}", {}) for p in (prev, last))
        if set(a) != {"first", "later"} or set(z) != {"first", "later"}:
            return
        misses = {s: abs(a[s]["v"] + z[s]["v"] - slots[s]["v"]) for s in ("first", "later")}
        same_basis = self.era(metric, z["first"]["filing"]) == self.era(metric, z["later"]["filing"])
        if same_basis and misses["first"] <= self.tol and misses["later"] > max(self.tol, 0.01 * abs(slots["later"]["v"])):
            for p, x in ((prev, a), (last, z)):
                if p.startswith("Q") and abs(x["first"]["v"] - x["later"]["v"]) > self.tol:
                    self.set_aside[(metric, f"{year}-{p}")] = {**x["later"], "period": f"{year}-{p}"}

    def compare_with_total(self, metric, period):
        """Quarters that miss the filed total by more than MAX_GAP are not shown: the filings do not say which figure is right."""
        year, part = period.split("-")
        if part not in SPAN:
            return
        prev, last = PARTS[part]
        for total in self.views(metric, period):
            a, z = (next((v for v in self.views(metric, f"{year}-{p}") if v["era"] == total["era"] and v["slot"] == total["slot"]), None) for p in (prev, last))
            if a and z:
                diff = a["v"] + z["v"] - total["v"]
                if abs(diff) > max(self.tol, MAX_GAP * max(abs(total["v"]), abs(a["v"]) + abs(z["v"]))):
                    for q in ("Q3",) if part == "9M" else PARTS[part]:
                        span = " to ".join(self.names[period][0].split("–")) if period in self.names else f"{SPAN[part]} of {year}"
                        self.contradicted[(metric, f"{year}-{q}")] = f"The filed quarters differ from the filed {'total for ' if period in self.names else ''}{span} by OMR {abs(diff):,.0f}, and the statements do not say which is right"
                return  # the newest pair decides, as on the page

    def era(self, metric, filing):
        """How many accounting changes affecting this line a filing already reflects. None: the line never changed."""
        changes = [c for c in self.notes.get("changes", []) if metric in c["metrics"]]
        return sum(filing_rank(filing) >= filing_rank(c["from"]) for c in changes) if changes else None

    def views(self, metric, period):
        """The filed versions of a figure, newest first."""
        slots = self.filed.get(metric, {}).get(period, {})
        return [{**slots[s], "slot": s, "period": period, "era": self.era(metric, slots[s]["filing"])} for s in ("later", "first") if s in slots and not (s == "later" and (metric, period) in self.set_aside)]

    def changed(self, metric, period):
        v = self.views(metric, period)
        return len(v) == 2 and abs(v[0]["v"] - v[1]["v"]) > self.tol

    def unexplained(self, metric, period):
        v = self.views(metric, period)
        return self.changed(metric, period) and v[0]["era"] == v[1]["era"] and abs(v[0]["v"] - v[1]["v"]) > MATERIAL * abs(v[1]["v"])

    def options(self, metric, quarter):
        """Every way to state one quarter, best first: [{v, basis, era, parts, restated}]."""
        if (metric, quarter) in self.contradicted:
            return []
        year, q = quarter.split("-")
        out = []
        for x in self.views(metric, quarter):
            out.append({"v": x["v"], "basis": "Reported", "era": x["era"], "parts": [x], "restated": x["slot"] == "later" and self.changed(metric, quarter)})
        if out:
            return out
        total, less = {"Q1": ("H1", "Q2"), "Q2": ("H1", "Q1"), "Q3": ("9M", "H1"), "Q4": ("FY", "9M")}[q]
        if q == "Q3" and self.views(metric, f"{year}-6M"):  # the first half of a financial year that began in April
            total, less = "6M", "Q2"
        total, less = f"{year}-{total}", f"{year}-{less}"
        for a in self.views(metric, total):
            for b in self.views(metric, less):
                if a["era"] != b["era"]:
                    continue
                if a["slot"] != b["slot"] and (self.unexplained(metric, total) or self.unexplained(metric, less)):
                    continue
                if q == "Q4" and a["slot"] == "first" and self.unexplained(metric, less):
                    continue
                restated = any(x["slot"] == "later" and self.changed(metric, x["period"]) for x in (a, b))
                out.append({"v": round(a["v"] - b["v"], 2), "basis": "Calculated", "era": a["era"], "parts": [a, b], "restated": restated})
        if less.endswith("Q2") and q == "Q3":  # restated when the totals from January give another result
            whole, half = self.views(metric, f"{year}-9M"), self.views(metric, f"{year}-H1")
            for o in out:
                o["restated"] = o["restated"] or bool(whole and half and abs(whole[0]["v"] - half[0]["v"] - o["v"]) > self.tol)
        out.sort(key=lambda o: (-(o["era"] or 0), -sum(p["slot"] == "later" for p in o["parts"])))
        return out

    def not_used(self, metric, quarter):
        """Why a printed figure of this quarter is not used."""
        lines = ("opProfit", "da") if metric == "ebitda" else (metric,)
        return next((u["reason"] for u in self.notes.get("unusable", []) if u["period"] == quarter and any(m in u["metrics"] for m in lines)), None)

    def missing(self, metric, quarter):
        if metric == "ebitda":
            part = next(m for m in ("opProfit", "da") if not self.options(m, quarter))
            return f"{'Operating profit' if part == 'opProfit' else 'Depreciation'}: {self.missing(part, quarter)[:1].lower()}{self.missing(part, quarter)[1:]}"
        if (metric, quarter) in self.contradicted:
            return self.contradicted[(metric, quarter)]
        year, q = quarter.split("-")
        wrong = self.not_used(metric, quarter)
        if wrong:
            return wrong
        if q == "Q4" and self.views(metric, f"{year}-FY") and self.views(metric, f"{year}-9M"):
            return "The nine months were restated later without a full year on the same basis"
        return self.notes.get("missing") or "Not in the filings"

    def ebitda(self, quarter):
        out = []
        for a in self.options("opProfit", quarter):
            b = next((o for o in self.options("da", quarter) if same_era(o, a)), None)
            if b:
                era = a["era"] if a["era"] is not None else b["era"]
                out.append({"v": round(a["v"] + b["v"], 2), "basis": "Calculated", "era": era, "sum": True,
                            "parts": [{**a, "name": "Operating profit"}, {**b, "name": "Depreciation and amortisation"}], "restated": a["restated"] or b["restated"]})
        return out

    def choices(self, metric, quarter):
        return self.ebitda(quarter) if metric == "ebitda" else self.options(metric, quarter)

    def before_restatement(self, metric, quarter, chosen):
        """True when the year of this quarter was restated, but not this quarter."""
        lines = ("opProfit", "da") if metric == "ebitda" else (metric,)
        return any(self.changed(m, f"{quarter[:4]}-FY") and self.views(m, f"{quarter[:4]}-FY")[0]["era"] != chosen["era"] for m in lines) and chosen["era"] is not None


def same_era(a, b):
    return a["era"] is None or b["era"] is None or a["era"] == b["era"]


def growth(now, options, label):
    if not options:
        return {"pct": None, "reason": f"{label} is not available"}
    prior = next((o for o in options if same_era(o, now)), None)
    if not prior:
        return {"pct": None, "reason": f"{label} is on a different accounting basis"}
    if prior["v"] <= 0 or now["v"] < 0:
        return {"pct": None, "reason": "Not meaningful with a loss" if min(prior["v"], now["v"]) < 0 else f"{label} was zero"}
    return {"pct": round((now["v"] / prior["v"] - 1) * 100, 1) + 0.0, "base": prior["v"]}


def source(part):
    """What the page needs to show where one filed figure comes from."""
    return {"period": part["period"], "v": part["v"], "filing": part["filing"], "line": part["line"], "pdf": part["pdf"], "page": part["page"]}


def eps(b, quarter, profit):
    """Profit of ordinary shareholders divided by the weighted average shares stated in the filings."""
    s = b.notes["shares"].get(quarter, {"value": None, "reason": "The filings do not give the average share count of this quarter"})
    if s["value"] is None:
        return {"v": None, "reason": s["reason"]}
    less = s.get("bondInterest", 0)
    return {"v": round((profit["v"] - less) / s["value"], 5), "basis": "Calculated", "profit": profit["v"], "bondInterest": less, "shares": s["value"],
            "sharesBasis": s["basis"], "filing": s["filing"], "page": s["page"], "restated": profit["restated"]}


def build(store, notes, bank):
    """The last eight quarters, from the figures as filed."""
    b = Builder(store, notes)
    layout = store.get("layout") or {}
    last = max(quarter_of(p) for p in b.filed["revenue"] if not p.endswith("FY"))
    if f"{last[:4]}-FY" in b.filed["revenue"] and "first" in b.filed["revenue"][f"{last[:4]}-FY"]:
        last = f"{last[:4]}-Q4"
    quarters = [before(last, n) for n in range(SHOWN - 1, -1, -1)]
    rows = {}
    for metric in ["revenue"] + ([] if bank or layout.get("noEbitda") else ["ebitda"]) + ["netProfit", "attributable", "cfo"]:
        row = rows[metric] = {}
        for q in quarters:
            opts = b.choices(metric, q)
            if not opts:
                row[q] = {"v": None, "reason": b.missing(metric, q)}
                if metric != "cfo":
                    row[q]["qoq"] = row[q]["yoy"] = {"pct": None, "reason": "This quarter is not available"}
                continue
            x = opts[0]
            cell = {"v": x["v"], "basis": x["basis"], "restated": x["restated"], "beforeRestatement": b.before_restatement(metric, q, x)}
            if (metric, q) in b.set_aside:
                cell["setAside"] = source(b.set_aside[(metric, q)])
            if b.not_used(metric, q):
                cell["notUsed"] = b.not_used(metric, q)
            if x.get("sum"):
                cell["parts"] = [{"name": p["name"], "v": p["v"], "basis": p["basis"], "parts": [source(s) for s in p["parts"]]} for p in x["parts"]]
            else:
                cell["parts"] = [source(s) for s in x["parts"]]
            if metric != "cfo":  # working capital swings make cash flow growth misleading
                cell["qoq"] = growth(x, b.choices(metric, before(q, 1)), "The previous quarter")
                cell["yoy"] = growth(x, b.choices(metric, before(q, 4)), "The same quarter last year")
            row[q] = cell
    for name, top in (("ebitdaMargin", "ebitda"), ("netMargin", "netProfit")):
        if top not in rows:
            continue
        rows[name] = {}
        for q in quarters:
            if layout.get("noMargin"):
                rows[name][q] = {"v": None, "reason": layout["noMargin"]}
                continue
            a, r = b.choices(top, q), b.choices("revenue", q)
            ok = a and r and same_era(a[0], r[0]) and r[0]["v"] > 0
            why = b.missing(top, q) if not a else b.missing("revenue", q) if not r else "Profit and revenue are not available on the same basis" if not same_era(a[0], r[0]) else "Not meaningful without revenue"
            rows[name][q] = ({"v": round(a[0]["v"] / r[0]["v"] * 100, 1), "basis": "Calculated", "top": a[0]["v"], "revenue": r[0]["v"]} if ok
                             else {"v": None, "reason": why})
    rows["eps"] = {}
    for q in quarters:
        p = b.options("attributable", q)
        rows["eps"][q] = eps(b, q, p[0]) if p else {"v": None, "reason": b.missing("attributable", q)}
    return {"quarters": quarters, "rows": rows, "years": year_totals(b, quarters, rows)}


def year_totals(b, quarters, rows):
    """Quarters shown against the filed total of each year: the full year, or the year to date of the latest one."""
    out = []
    for year in sorted({q[:4] for q in quarters}):
        qs = [q for q in quarters if q[:4] == year]
        if qs[0][-1] != "1":
            continue  # the year is only partly on the page
        end = {4: "FY", 3: "9M", 2: "H1", 1: "Q1"}[len(qs)]
        for metric in rows:
            if metric in ("ebitda", "eps", "ebitdaMargin", "netMargin"):
                continue
            opts = [b.options(metric, q) for q in qs]
            total = next((t for t in b.views(metric, f"{year}-{end}") if all(o and same_era(o[0], t) for o in opts)), None)
            if total:
                diff = round(sum(o[0]["v"] for o in opts) - total["v"], 2)
                out.append({"year": year, "period": end, "metric": metric, "sum": round(diff + total["v"], 2), "filed": total["v"], "diff": diff, "filing": total["filing"]})
    return out


def mismatches(b, years):
    """Filed quarters that do not add up to the filed total: [(metric, period, difference, total)]."""
    out = []
    for metric, periods in b.filed.items():
        for period in periods:
            year, part = period.split("-")
            if part not in PARTS:
                continue
            for total in b.views(metric, period):
                prev, last = PARTS[part]
                pick_one = lambda p: next((v for v in b.views(metric, f"{year}-{p}") if v["era"] == total["era"] and v["slot"] == total["slot"]), None)
                a, z = pick_one(prev), pick_one(last)
                if a and z and abs(a["v"] + z["v"] - total["v"]) > b.tol:
                    out.append((metric, period, round(a["v"] + z["v"] - total["v"], 2), total["v"]))
    out += [(y["metric"], f"{y['year']}-{y['period']}", y["diff"], y["filed"]) for y in years if abs(y["diff"]) > b.tol]
    return list(dict.fromkeys(out))


# ---------------------------------------------------------------- publish checks

PAGE_ROWS = {"revenue": ("revenue", "opInc"), "opProfit": ("opProfit",), "da": ("da",), "netProfit": ("netProfit",), "cfo": ("cfo",)}


def check(store, notes, company, actions=()):
    """Rebuild the quarters from the filed figures and compare them with each other and with the company page."""
    fails = []
    t = store["ticker"]
    bad = lambda where, why: fails.append((t, where, why))
    if store.get("capital") and store.get("shares") != share_counts(store, notes, company, actions):
        bad("shares", "do not follow from the share capital as filed")
    if store.get("yearEnd", 12) != YEAR_END.get(t, 12) or store.get("names") != names_of(t, store["filed"], store.get("quarters", ())):
        bad("names", "do not follow from the financial year in scripts/quarterly.py")
    if (company.get("statements", {}).get("periodSources") or {}) and [d for p, d in year_ends(t).items() if p.startswith("FY") and p >= "FY2024" and int(d[5:7]) != YEAR_END.get(t, 12)]:
        bad("names", "the financial year differs from periodEnds in data/corporate_actions.json")
    layout = layout_of(t)
    if store.get("layout") != layout:
        bad("layout", "is not the one in scripts/quarterly.py")
    if layout and layout["name"] == "takaful" and any("shareholders" not in x["line"] for slots in store["filed"]["revenue"].values() for x in slots.values()):
        bad("revenue", "includes money of the policyholders")
    now = build(store, notes, store["bank"])
    for k, v in now.items():
        if store.get(k) != v:
            bad(k, "does not follow from the figures as filed")
    b = Builder(store, notes)
    if any(not (u.get("reason") and u.get("metrics") and u["period"] in {p for m in u["metrics"] for p in store["filed"][m]}) for u in notes.get("unusable", [])):
        bad("unusable", "a figure that is not used has no reason or is not in the filings")
    for c in notes.get("changes", []):
        if not (c.get("reason") and c.get("page") and c["evidence"] in store["files"]):
            bad("changes", "an accounting change has no reason, filing or page")
    # A mismatch inside the filings is accepted only with a written reason and exactly this amount
    gaps = {}
    for g in notes.get("gaps", []):
        if g.get("reason"):
            gaps.setdefault((g["metric"], g["period"]), [0]).append(g["diff"])
    explained = lambda metric, period, diff: min(abs(g - diff) for g in gaps.get((metric, period), [0])) <= b.tol
    for metric, periods in b.filed.items():
        for x in (y for slots in periods.values() for y in slots.values()):
            if x["filing"] not in store["files"] or not store["files"][x["filing"]]["url"].startswith(FILE_URL):
                bad(metric, f"{x['filing']} has no msx.om filing")
            if x["v"] and any(y["v"] and not 0.01 < abs(x["v"] / y["v"]) < 100 for y in slots_of(b, metric, x)):
                bad(metric, f"{x['filing']} may name the wrong unit: {x['v']:,.0f}")
    # Reported quarters must add up to the year to date, and the quarters shown to the filed year
    for metric, period, diff, total in mismatches(b, now["years"]):
        if not explained(metric, period, diff):
            bad(metric, f"the quarters differ from {period} by {diff:,.0f} ({abs(diff) / max(1, abs(total)):.1%}) without a stated reason")
    for metric, row in now["rows"].items():
        for q, x in row.items():
            if x["v"] is None and not x.get("reason"):
                bad(metric, f"{q} is N/A without a reason")
            if metric not in ("cfo", "eps", "netMargin", "ebitdaMargin") and any(x[g]["pct"] is None and not x[g].get("reason") for g in ("qoq", "yoy")):
                bad(metric, f"{q} growth is N/A without a reason")
    counts = b.notes["shares"]
    held, new = next(((counts[q]["value"], counts[q].get("newShares")) for q in reversed(now["quarters"]) if counts.get(q, {}).get("value")), (None, None))
    if held and not new and not notes.get("issued", {}).get("why") and abs(held / company["sharesOutRaw"] - 1) > 0.02:
        bad("eps", f"uses {held:,} shares, the company page {company['sharesOutRaw']:,}: update data/quarterly_notes.json")
    if notes.get("issued", {}).get("asOf") and store.get("capital") and max(store["capital"]) != notes["issued"]["asOf"]:
        bad("eps", "a newer balance sheet is available: update or remove the share count under issued in data/quarterly_notes.json")
    # A wrong share count moves every quarter by the same factor, so compare with the EPS the filings print
    ratios = sorted(x["v"] / f["v"] for q, x in now["rows"]["eps"].items() if x["v"] and (f := store.get("epsFiled", {}).get(q)) and abs(f["v"]) >= 0.004)
    if len(ratios) >= 3 and not 0.8 <= ratios[len(ratios) // 2] <= 1.25 and not notes.get("epsDiffers"):
        bad("eps", f"is {ratios[len(ratios) // 2]:.2f} times the EPS printed in the filings: check the share count")
    # The company page shows the same full years and the same latest year to date
    st = company["statements"]
    page = {r["key"]: r.get("values", {}) for r in st["incomeStatement"] + st["cashFlow"]}
    labels = {p["key"]: ("FY" if p["label"].startswith("FY") else p["label"].split()[0]) for p in st["periods"]}
    rows = {**PAGE_ROWS, **({"revenue": LAYOUTS[layout["name"]]["page"]} if layout else {})}
    for metric, keys in rows.items():
        values = next((page[k] for k in keys if k in page), {})
        for key, label in labels.items():
            year = key[2:] if label == "FY" else next(p["label"] for p in st["periods"] if p["key"] == key).split()[-1].replace("FY", "")
            if year < now["quarters"][0][:4]:
                continue
            period = "2026-6M" if t in MOVED and (label, year) == ("H1", "2027") else f"{year}-{label}"
            views, shown = b.views(metric, period), values.get(key)
            if views and shown is not None and all(abs(v["v"] - shown) > b.tol for v in views):
                bad(metric, f"{period} is {views[0]['v']:,.0f} here and {shown:,.0f} on the company page")
    return fails


def slots_of(b, metric, x):
    """The other filed versions of the same figure."""
    return next(([y for y in slots.values() if y is not x] for slots in b.filed[metric].values() if any(y is x for y in slots.values())), [])


def names_of(ticker, filed, quarters):
    """Names of every period that the page can show, for companies whose year does not end in December. Others need none."""
    end, moved = YEAR_END.get(ticker, 12), MOVED.get(ticker)
    if end == 12 and not moved:
        return None
    return {p: period_names(p, end, moved) for p in sorted({*quarters, *(p for periods in filed.values() for p in periods)})}


def year_ends(ticker):
    return json.loads((ROOT / "data" / "corporate_actions.json").read_text(encoding="utf-8"))["periodEnds"].get(ticker, {})


def load_notes():
    return json.loads(NOTES_PATH.read_text(encoding="utf-8"))


def load_actions():
    return json.loads((ROOT / "data" / "corporate_actions.json").read_text(encoding="utf-8"))["companies"]


def check_all(details):
    notes, actions, fails = load_notes(), load_actions(), []
    for path in sorted(OUT.glob("*.json")):
        store = json.loads(path.read_text(encoding="utf-8"))
        fails += check(store, notes.get(store["ticker"], {}), details[store["ticker"]], actions.get(store["ticker"], []))
    return fails


def make(t, notes, actions):
    company = json.loads((ROOT / "data" / f"{t}.json").read_text(encoding="utf-8"))
    bank = company["statements"]["template"] == "banking"
    store = {"ticker": t, "bank": bank, **({"layout": layout_of(t)} if layout_of(t) else {}), **collect(t, bank, notes.get("units", {}), notes.get("entered"), notes.get("capital"))}
    if t in YEAR_END:
        store["yearEnd"] = YEAR_END[t]
    if names_of(t, store["filed"], ()):
        last = max(quarter_of(p) for p in store["filed"]["revenue"])
        store["names"] = names_of(t, store["filed"], [before(last, n) for n in range(SHOWN)])
    store["shares"] = share_counts(store, notes, company, actions)
    store.update(build(store, notes, store["bank"]))
    store["changes"], store["gaps"] = notes.get("changes", []), notes.get("gaps", [])
    if notes.get("unusable"):
        store["unusable"] = notes["unusable"]
    return store, check(store, notes, company, actions)


def main(tickers):
    """Reads several companies at once. Run it only after their filings are in the cache, so MSX is asked for one file at a time."""
    from concurrent.futures import ThreadPoolExecutor
    notes, actions, problems = load_notes(), load_actions(), 0
    OUT.mkdir(exist_ok=True)
    for t in tickers:
        filings(t)
    with ThreadPoolExecutor(5) as pool:
        results = pool.map(lambda t: make(t, notes.get(t, {}), actions.get(t, [])), tickers)
        for t, (store, fails) in zip(tickers, results):
            for f in fails:
                print("FAIL", *f)
            problems += len(fails)
            (OUT / f"{t}.json").write_text(json.dumps(store, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
            print(f"{t}: {len(store['files'])} filings, {store['quarters'][0]} to {store['quarters'][-1]}, {len(fails)} check failures")
    (ROOT / "data" / "quarterly_list.json").write_text(json.dumps(sorted(p.stem for p in OUT.glob("*.json"))) + "\n", encoding="utf-8")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main([a.upper() for a in sys.argv[1:]]))
