#!/usr/bin/env python3
"""Standalone quarterly results: the only place quarterly figures are calculated.

Run by hand after each results season, on a Mac (it reads the filings with PDFKit):
    python3 scripts/quarterly.py BKMB OTEL
Filings are cached in .msx_cache/quarterly. Each company gets data/quarterly/<TICKER>.json with the figures as filed
(`filed`) and the quarters built from them (`rows`). `check` rebuilds the quarters from the filed figures, without PDFs.

Rules
- Q1, Q2 and Q3 income figures are reported by the filings. Q4 = full year - nine months.
- Cash flow statements only give year-to-date totals, so Q2, Q3 and Q4 are subtracted.
- A subtraction or a growth rate never mixes figures from before and after an accounting change
  (`changes` in data/quarterly_notes.json). If the same basis is not available, the result is None with a reason.
- EPS = profit of ordinary shareholders / weighted average shares given by the filings, never a difference of two EPS.
"""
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
ORDER = ("Q1", "Q2", "Q3", "FY")

# ---------------------------------------------------------------- reading the filings

JXA = r"""
ObjC.import('PDFKit');
function run(argv){let out=[];const d=$.PDFDocument.alloc.initWithURL($.NSURL.fileURLWithPath(argv[0]));if(d.isNil())return '';
for(let p=0;p<Math.min(d.pageCount,4);p++){const pg=d.pageAtIndex(p);out.push('#### PAGE '+(p+1));const sel=pg.selectionForRect(pg.boundsForBox(0));if(sel.isNil())continue;
const L=sel.selectionsByLine,r=[];for(let i=0;i<L.count;i++){const s=L.objectAtIndex(i),t=s.string.js;if(!t||!t.trim())continue;const q=s.boundsForPage(pg);r.push([q.origin.y+q.size.height/2,q.origin.x,t.trim()])}
r.sort((a,b)=>b[0]-a[0]);let cur=[],y=null;const fl=()=>{if(cur.length)out.push(cur.sort((a,b)=>a[1]-b[1]).map(z=>z[2]).join(' | '));cur=[]};
for(const z of r){if(y===null||Math.abs(z[0]-y)>4){fl();y=z[0]}cur.push(z)}fl()}return out.join('\n')}
"""

LINES = {
    "revenue": (r"Total operating income", r"Revenue"),
    "opProfit": (r"Profit \(loss\) from operating activities",),
    "netProfit": (r"Net Profit / \(Loss\) for the [Pp]eriod", r"Profit \(loss\) for (?:the )?period", r"Profit \(loss\)"),
    "attributable": (r"Profit \(loss\), attributable to owners of (?:parent|Bank)",),
    "da": (r"Depreciation(?:, depletion)? and amorti[sz]ation(?: expense)?",),
    "cfo": (r"Net cash flows from \(used in\) operating activities",),
}
VALUE = r"\(?\d[\d,]*(?:\.\d+)?\)?"


def amounts(text):
    """The figures printed after a label, or None when something other than figures is there."""
    tokens = text.replace("|", " ").split()
    if not tokens or any(not re.fullmatch(VALUE, t) for t in tokens):
        return None
    return [(-1 if t[0] == "(" else 1) * float(t.strip("()").replace(",", "")) for t in tokens]


def date_ranges(text):
    """Column periods as (start, end), from headers printed on one line or split over two."""
    d = r"(\d\d)/(\d\d)/(\d{4})"
    iso = lambda m: f"{m[2]}-{m[1]}-{m[0]}"
    found = [(iso(m[:3]), iso(m[3:])) for m in re.findall(f"(?<!\\d){d}-{d}", text)]
    if not found:
        starts = [iso(m) for m in re.findall(f"-{d}", text)]
        rest = re.split(r"-\d\d/\d\d/\d{4}(?: \||$|\n)", text)[-1] if starts else ""
        found = list(zip(starts, [iso(m) for m in re.findall(f"(?<!-){d}", rest)]))
    return found


def columns(ranges):
    """Statements print the current period before the year-earlier one, and the quarter before the year to date."""
    length = lambda r: (int(r[1][:4]) - int(r[0][:4])) * 12 + int(r[1][5:7]) - int(r[0][5:7]) + 1
    return sorted(set(ranges), key=lambda r: (length(r), -int(r[1][:4])))


def period_of(rng):
    """'2025-Q2' for three months, '2025-H1' / '2025-9M' / '2025-FY' for the year to date."""
    (y1, m1), (y2, m2) = ((int(d[:4]), int(d[5:7])) for d in rng)
    if y1 != y2:
        raise ValueError(f"financial year does not follow the calendar: {rng}")
    keys = {(1, 3): "Q1", (4, 6): "Q2", (7, 9): "Q3", (1, 6): "H1", (1, 9): "9M", (1, 12): "FY"}
    return f"{y1}-{keys[(m1, m2)]}"


def pick(text, metric, cols, mixed):
    """{period: value} and the printed label for one line. Group figures only: parent company columns are skipped."""
    width = len(cols) * (2 if mixed else 1)
    for pattern in LINES[metric]:
        page = 1
        for line in text.split("\n"):
            if line.startswith("#### PAGE"):
                page = int(line.split()[-1])
            m = re.match(pattern + r"(?=\s*[|(\d])\s*", line)
            vals = amounts(line[m.end():]) if m else None
            if vals is None:
                continue
            if mixed and len(vals) == width:
                vals = vals[::2]
            if len(vals) == len(cols):
                return {c: v for c, v in zip(cols, vals)}, m.group(0).strip(" |"), page
    return None


def depreciation(text, cols, mixed):
    """Income statements by function split depreciation between cost of sales, selling and administration."""
    head, _, analysis = text.partition("Analysis of")
    one = pick(head, "da", cols, mixed)
    if one:
        return one
    cols = columns(date_ranges("\n".join(analysis.split("\n")[:4]))) or cols  # this part can have more columns than the first
    total, seen, first_page = {}, set(), None
    page = int((re.findall(r"#### PAGE (\d+)", head) or [1])[-1])
    section = ""
    for line in analysis.split("\n"):
        if line.startswith("#### PAGE"):
            page = int(line.split()[-1])
        if re.fullmatch(r"[A-Z][A-Z, &]*(EXPENSES?|SALES|INCOME|REVENUE)", line):
            section = line
        found = pick(line, "da", cols, mixed)
        if found and section not in seen:  # one line per section; a repeated print is not counted twice
            seen.add(section)
            first_page = first_page or page
            for c, v in found[0].items():
                total[c] = total.get(c, 0) + v
    return (total, "Depreciation and amortisation (sum of the expense sections)", first_page) if total else None


def statement_text(blob):
    with tempfile.TemporaryDirectory() as tmp:
        pdf, js = Path(tmp, "statement.pdf"), Path(tmp, "rows.js")
        pdf.write_bytes(blob)
        js.write_text(JXA)
        return subprocess.run(["osascript", "-l", "JavaScript", str(js), str(pdf)], capture_output=True, text=True, timeout=60).stdout


def read_filing(path):
    """Every figure of one filing: {metric: {period: {v, line, page, pdf}}} and its unit."""
    out, unit = {}, None
    with zipfile.ZipFile(path) as z:
        names = {Path(n).name[:2]: n for n in z.namelist() if n.lower().endswith(".pdf") and not n.startswith("__MACOSX")}
        for prefix, metrics in (("3_", FILED_METRICS[:-1]), ("4_", ("cfo",))):
            text = statement_text(z.read(names[prefix]))
            unit = unit or (1000 if "Thousands/Omani Rial" in text else 1 if "Actuals/Omani Rial" in text else None)
            if not unit:
                raise ValueError(f"unit not found in {names[prefix]}")
            top = "\n".join(text.split("\n")[:12])  # the header of the first statement only
            cols, mixed = columns(date_ranges(top)), "Standalone" in top
            for metric in metrics:
                got = depreciation(text, cols, mixed) if metric == "da" else pick(text, metric, cols, mixed)
                if got:
                    out[metric] = {period_of(c): {"v": round(v * unit, 2), "line": got[1], "page": got[2], "pdf": Path(names[prefix]).name}
                                   for c, v in got[0].items()}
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
            time.sleep(0.6)
        for r in json.loads(listing.read_text()):
            name, label = r.get("FileNameEn") or "", r.get("NameEn") or ""
            if not name.endswith(".zip") or label.startswith("Yearly (Un"):
                continue
            path = CACHE / name
            if not path.exists():
                path.write_bytes(s.http_get(FILE_URL + urllib.parse.quote(name), headers={"Referer": ref}, timeout=40, retries=1))
                time.sleep(0.7)
            key = f"{year}-{'FY' if label.startswith('Yearly') else label[:2]}"
            found.setdefault(key, (path, label))
    return dict(sorted(found.items(), key=lambda kv: filing_rank(kv[0])))


def filing_rank(key):
    return int(key[:4]) * 4 + ORDER.index(key[5:])


def collect(ticker):
    """Figures as filed: filed[metric][period] = {"first": {...}, "later": {...}}, later being the next year's comparative."""
    filed, files = {}, {}
    for key, (path, label) in filings(ticker).items():
        figures, unit = read_filing(path)
        files[key] = {"name": label, "url": FILE_URL + urllib.parse.quote(path.name), "unit": unit}
        for metric, periods in figures.items():
            for period, x in periods.items():
                slot = "first" if period[:4] == key[:4] else "later"
                filed.setdefault(metric, {}).setdefault(period, {})[slot] = {**x, "filing": key}
    return {"files": files, "filed": filed}


# ---------------------------------------------------------------- building the quarters

def before(quarter, steps):
    n = int(quarter[:4]) * 4 + int(quarter[-1]) - 1 - steps
    return f"{n // 4}-Q{n % 4 + 1}"


class Builder:
    def __init__(self, store, notes):
        self.filed, self.notes = store["filed"], notes
        self.unit = max(f["unit"] for f in store["files"].values())
        self.tol = 2 * self.unit  # rounding of two printed figures

    def era(self, metric, filing):
        """How many accounting changes affecting this line a filing already reflects. None: the line never changed."""
        changes = [c for c in self.notes.get("changes", []) if metric in c["metrics"]]
        return sum(filing_rank(filing) >= filing_rank(c["from"]) for c in changes) if changes else None

    def views(self, metric, period):
        """The filed versions of a figure, newest first."""
        slots = self.filed.get(metric, {}).get(period, {})
        return [{**slots[s], "slot": s, "period": period, "era": self.era(metric, slots[s]["filing"])} for s in ("later", "first") if s in slots]

    def changed(self, metric, period):
        v = self.views(metric, period)
        return len(v) == 2 and abs(v[0]["v"] - v[1]["v"]) > self.tol

    def unexplained(self, metric, period):
        v = self.views(metric, period)
        return self.changed(metric, period) and v[0]["era"] == v[1]["era"]

    def options(self, metric, quarter):
        """Every way to state one quarter, best first: [{v, basis, era, parts, restated}]."""
        year, q = quarter.split("-")
        out = []
        for x in self.views(metric, quarter):
            out.append({"v": x["v"], "basis": "Reported", "era": x["era"], "parts": [x], "restated": x["slot"] == "later" and self.changed(metric, quarter)})
        if out or q == "Q1":
            return out
        total, less = {"Q2": ("H1", "Q1"), "Q3": ("9M", "H1"), "Q4": ("FY", "9M")}[q]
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
        out.sort(key=lambda o: (-(o["era"] or 0), -sum(p["slot"] == "later" for p in o["parts"])))
        return out

    def missing(self, metric, quarter):
        year, q = quarter.split("-")
        if q == "Q4" and self.views(metric, f"{year}-FY") and self.views(metric, f"{year}-9M"):
            return "The nine months were restated later without a full year on the same basis"
        return "Not in the filings"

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
    last = max((p for p in b.filed["revenue"] if re.search(r"Q\d$", p)))
    if f"{last[:4]}-FY" in b.filed["revenue"] and "first" in b.filed["revenue"][f"{last[:4]}-FY"]:
        last = f"{last[:4]}-Q4"
    quarters = [before(last, n) for n in range(SHOWN - 1, -1, -1)]
    rows = {}
    for metric in ["revenue"] + ([] if bank else ["ebitda"]) + ["netProfit", "attributable", "cfo"]:
        row = rows[metric] = {}
        for q in quarters:
            opts = b.choices(metric, q)
            if not opts:
                row[q] = {"v": None, "reason": b.missing(metric, q)}
                continue
            x = opts[0]
            cell = {"v": x["v"], "basis": x["basis"], "restated": x["restated"], "beforeRestatement": b.before_restatement(metric, q, x)}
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
            a, r = b.choices(top, q), b.choices("revenue", q)
            ok = a and r and same_era(a[0], r[0]) and r[0]["v"] > 0
            rows[name][q] = ({"v": round(a[0]["v"] / r[0]["v"] * 100, 1), "basis": "Calculated", "top": a[0]["v"], "revenue": r[0]["v"]} if ok
                             else {"v": None, "reason": "Profit and revenue are not available on the same basis"})
    rows["eps"] = {}
    for q in quarters:
        p = b.options("attributable", q)
        rows["eps"][q] = eps(b, q, p[0]) if p else {"v": None, "reason": "Profit of shareholders is not available"}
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


# ---------------------------------------------------------------- publish checks

PAGE_ROWS = {"revenue": ("revenue", "opInc"), "opProfit": ("opProfit",), "da": ("da",), "netProfit": ("netProfit",), "cfo": ("cfo",)}


def check(store, notes, company):
    """Rebuild the quarters from the filed figures and compare them with each other and with the company page."""
    fails = []
    t = store["ticker"]
    bad = lambda where, why: fails.append((t, where, why))
    now = build(store, notes, store["bank"])
    for k, v in now.items():
        if store.get(k) != v:
            bad(k, "does not follow from the figures as filed")
    b = Builder(store, notes)
    for c in notes.get("changes", []):
        if not (c.get("reason") and c.get("page") and c["evidence"] in store["files"]):
            bad("changes", "an accounting change has no reason, filing or page")
    # A mismatch inside the filings is accepted only with a written reason and exactly this amount
    gaps = {(g["metric"], g["period"]): g["diff"] for g in notes.get("gaps", []) if g.get("reason")}
    explained = lambda metric, period, diff: min(abs(diff), abs(gaps.get((metric, period), 0) - diff)) <= b.tol
    for metric, periods in b.filed.items():
        for x in (y for slots in periods.values() for y in slots.values()):
            if x["filing"] not in store["files"] or not store["files"][x["filing"]]["url"].startswith(FILE_URL):
                bad(metric, f"{x['filing']} has no msx.om filing")
        # Reported quarters must add up to the year to date of the same filing
        for period in periods:
            year, part = period.split("-")
            if part not in ("H1", "9M"):
                continue
            for total in b.views(metric, period):
                prev, last = {"H1": ("Q1", "Q2"), "9M": ("H1", "Q3")}[part]
                pick_one = lambda p: next((v for v in b.views(metric, f"{year}-{p}") if v["era"] == total["era"] and v["slot"] == total["slot"]), None)
                a, z = pick_one(prev), pick_one(last)
                if a and z and not explained(metric, period, a["v"] + z["v"] - total["v"]):
                    bad(metric, f"{prev} + {last} differs from {period} by {a['v'] + z['v'] - total['v']:,.0f} without a stated reason")
    for y in now["years"]:
        if not explained(y["metric"], f"{y['year']}-{y['period']}", y["diff"]):
            bad(y["metric"], f"quarters differ from {y['year']}-{y['period']} by {y['diff']:,.0f} without a stated reason")
    for metric, row in now["rows"].items():
        for q, x in row.items():
            if x["v"] is None and not x.get("reason"):
                bad(metric, f"{q} is N/A without a reason")
            if metric not in ("cfo", "eps", "netMargin", "ebitdaMargin") and x["v"] is not None and any(x[g]["pct"] is None and not x[g].get("reason") for g in ("qoq", "yoy")):
                bad(metric, f"{q} growth is N/A without a reason")
    held = next((notes["shares"][q]["value"] for q in reversed(now["quarters"]) if notes["shares"].get(q, {}).get("value")), None)
    if held and abs(held / company["sharesOutRaw"] - 1) > 0.02:
        bad("eps", f"uses {held:,} shares, the company page {company['sharesOutRaw']:,}: update data/quarterly_notes.json")
    # The company page shows the same full years and the same latest year to date
    st = company["statements"]
    page = {r["key"]: r.get("values", {}) for r in st["incomeStatement"] + st["cashFlow"]}
    labels = {p["key"]: ("FY" if p["label"].startswith("FY") else p["label"].split()[0]) for p in st["periods"]}
    for metric, keys in PAGE_ROWS.items():
        values = next((page[k] for k in keys if k in page), {})
        for key, label in labels.items():
            year = key[2:] if label == "FY" else next(p["label"] for p in st["periods"] if p["key"] == key).split()[-1]
            if year < now["quarters"][0][:4]:
                continue
            views, shown = b.views(metric, f"{year}-{label}"), values.get(key)
            if views and shown is not None and all(abs(v["v"] - shown) > b.tol for v in views):
                bad(metric, f"{year}-{label} is {views[0]['v']:,.0f} here and {shown:,.0f} on the company page")
    return fails


def load_notes():
    return json.loads(NOTES_PATH.read_text(encoding="utf-8"))


def check_all(details):
    notes, fails = load_notes(), []
    for path in sorted(OUT.glob("*.json")):
        store = json.loads(path.read_text(encoding="utf-8"))
        fails += check(store, notes[store["ticker"]], details[store["ticker"]])
    return fails


def main(tickers):
    notes = load_notes()
    OUT.mkdir(exist_ok=True)
    problems = 0
    for t in tickers:
        company = json.loads((ROOT / "data" / f"{t}.json").read_text(encoding="utf-8"))
        store = {"ticker": t, "bank": company["statements"]["template"] == "banking", **collect(t)}
        store.update(build(store, notes[t], store["bank"]))
        store["changes"], store["gaps"] = notes[t].get("changes", []), notes[t].get("gaps", [])
        fails = check(store, notes[t], company)
        for f in fails:
            print("FAIL", *f)
        problems += len(fails)
        (OUT / f"{t}.json").write_text(json.dumps(store, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
        print(f"{t}: {len(store['files'])} filings, {store['quarters'][0]} to {store['quarters'][-1]}, {len(fails)} check failures")
    (ROOT / "data" / "quarterly_list.json").write_text(json.dumps(sorted(p.stem for p in OUT.glob("*.json"))) + "\n", encoding="utf-8")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main([a.upper() for a in sys.argv[1:]]))
