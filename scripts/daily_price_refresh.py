#!/usr/bin/env python3
"""
Daily MSX Live Price & Ratio Refresh (runs locally on Mac after MSX close).

- Fetches live quotes for all 113 companies from msx.om/snapshot.aspx/company.
- Recomputes price-dependent ratios (Market Cap, P/E, P/B, EV, EV/EBITDA, Div Yield, 52W, 1Y)
  using raw numeric netDebt / NCI fields while preserving all audited overrides
  (dormant, pbUnverified, oldFinancials, Not meaningful, CEO, transcripts, summaries).
- Runs ALL publish checks before returning 0; exits non-zero if any check fails
  so the wrapper script will NOT commit or push bad data.
"""

import datetime
import json
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(ROOT, "data")
SCRIPTS_DIR = os.path.join(ROOT, "scripts")
sys.path.insert(0, SCRIPTS_DIR)
import sync_all_msx as s  # noqa: E402

DORMANT_KNOWN = {"ABHS", "OMCI", "GSCI"}
EXPECTED_MIN_COMPANIES = 113


def fmt_omr_large(v):
    if v is None:
        return "N/A"
    a = abs(v)
    sign = "-" if v < 0 else ""
    if a >= 1e9:
        return f"{sign}OMR {a/1e9:.2f}B"
    if a >= 1e6:
        return f"{sign}OMR {a/1e6:.2f}M"
    if a >= 1e3:
        return f"{sign}OMR {a/1e3:.1f}K"
    return f"{sign}OMR {a:,.0f}"


def pf(v):
    try:
        return float(str(v).replace(",", "").strip())
    except Exception:
        return None


def pn(ss):
    if ss is None:
        return None
    t = str(ss).strip()
    if not t or t in ("N/A", "Not meaningful"):
        return None
    m = re.search(r"-?\d+(?:\.\d+)?", t.replace(",", ""))
    return float(m.group(0)) if m else None


def get_row_val(rows, key, pkey):
    r = next((x for x in (rows or []) if x.get("key") == key), None)
    return (r.get("values") or {}).get(pkey) if r else None


def parse_vol(v):
    if v is None:
        return 0.0
    t = re.sub(r"[^\d.]", "", str(v))
    try:
        return float(t)
    except Exception:
        return 0.0


def fetch_quote(tk):
    import time
    for attempt in range(3):
        try:
            r = s.http_post_json(
                "https://www.msx.om/snapshot.aspx/company",
                {"Symbol": tk},
                f"https://www.msx.om/snapshot.aspx?s={tk}",
                timeout=15,
            )
            arr = r.get("d") if isinstance(r, dict) else r
            if isinstance(arr, list) and arr:
                return tk, arr[0]
        except Exception:
            pass
        if attempt < 2:
            time.sleep(1.5 * (attempt + 1))
    return tk, None


def run_publish_checks(idx):
    if len(idx.get("companies") or []) < EXPECTED_MIN_COMPANIES:
        raise SystemExit(
            f"ABORT: index.json has {len(idx.get('companies') or [])} companies (expected >= {EXPECTED_MIN_COMPANIES})."
        )
    fails = []
    for c in idx["companies"]:
        d = json.load(open(os.path.join(ROOT, c["dataFile"]), encoding="utf-8"))
        sc = c.get("screener") or {}
        if sc.get("pb") is not None and sc["pb"] > 50:
            fails.append((c["ticker"], "PB>50", sc["pb"]))
        pe = roe = pb = bvps = None
        for card in d.get("valuation", []):
            l = card["label"].lower()
            if l.startswith("p/e ratio"):
                pe = pn(card["value"])
            elif l.startswith("return on equity"):
                roe = pn(card["value"])
                mb = re.search(r"Book Value/Sh:\s*OMR\s*([-\d.]+)", card.get("sub", ""))
                if mb and bvps is None:
                    bvps = float(mb.group(1))
            elif l.startswith("price / book"):
                pb = pn(card["value"])
                mb = re.search(r"Book Value/Sh:\s*OMR\s*([-\d.]+)", card.get("sub", ""))
                if mb:
                    bvps = float(mb.group(1))
            elif l.startswith("ev / ebitda"):
                m = re.search(r"P/B:\s*([\d.]+)x", card.get("sub", ""))
                if m:
                    pb = float(m.group(1))
        if pe is not None and sc.get("pe") is not None and abs(pe - sc["pe"]) > 0.05:
            fails.append((c["ticker"], "PE mismatch", pe, sc["pe"]))
        if roe is not None and sc.get("roePct") is not None and abs(roe - sc["roePct"]) > 0.2:
            fails.append((c["ticker"], "ROE mismatch", roe, sc["roePct"]))
        if not sc.get("pbUnverified") and pb is not None and sc.get("pb") is not None and abs(pb - sc["pb"]) > 0.05:
            fails.append((c["ticker"], "PB mismatch", pb, sc["pb"]))
        if not sc.get("pbUnverified") and d.get("price", 0) > 0 and bvps is not None and bvps > 0 and pb is not None:
            impl = d["price"] / bvps
            if abs(impl - pb) > max(0.05, 0.04 * pb):
                fails.append((c["ticker"], "price/BVPS != PB", round(impl, 2), pb))
        if not d.get("dormant") and d.get("price", 0) > 0 and d.get("low52w", 0) > 0 and d.get("high52w", 0) > 0:
            if d["price"] < d["low52w"] - 0.001 or d["price"] > d["high52w"] + 0.001:
                fails.append((c["ticker"], "outside 52W", d["price"], d["low52w"], d["high52w"]))
        if (
            not d.get("dormant")
            and d.get("evNumeric") is not None
            and d.get("marketCapOmr", 0) > 0
            and d.get("netDebtNumeric") is not None
        ):
            exp_ev = d["marketCapOmr"] + d["netDebtNumeric"] + (d.get("minorityInterestNumeric") or 0)
            if abs(exp_ev - d["evNumeric"]) > max(1000, 0.01 * abs(exp_ev)):
                fails.append((c["ticker"], "EV mismatch", d["evNumeric"], exp_ev))
    if fails:
        for f in fails[:20]:
            print("PUBLISH CHECK FAIL:", f)
        raise SystemExit(f"ABORT: {len(fails)} publish check failure(s).")


def main():
    idx_path = os.path.join(DATA_DIR, "index.json")
    idx = json.load(open(idx_path, encoding="utf-8"))
    tickers = [c["ticker"] for c in idx["companies"]]

    quotes = {}
    with ThreadPoolExecutor(max_workers=4) as ex:
        for tk, q in [f.result() for f in as_completed([ex.submit(fetch_quote, t) for t in tickers])]:
            if q:
                quotes[tk] = q

    print(f"Fetched live quotes for {len(quotes)}/{len(tickers)} companies.")
    if len(quotes) < int(EXPECTED_MIN_COMPANIES * 0.9):
        raise SystemExit(f"ABORT: only {len(quotes)}/{len(tickers)} quotes returned from msx.om.")

    now_gst = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=4)).strftime("%Y-%m-%d %H:%M GST")
    today_iso = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=4)).strftime("%Y-%m-%d")

    for entry in idx["companies"]:
        tk = entry["ticker"]
        q = quotes.get(tk)
        if not q:
            continue
        path = os.path.join(ROOT, entry["dataFile"])
        d = json.load(open(path, encoding="utf-8"))
        sc = entry.setdefault("screener", {})
        st = d.get("statements") or {}
        ps = st.get("periods") or []
        lat = ps[-1]["key"] if ps else "FY2025"
        ann = [p["key"] for p in ps if not p.get("isYtd")]
        fy = ann[-1] if ann else "FY2025"
        inc = st.get("incomeStatement") or []
        bs = st.get("balanceSheet") or []

        old_p = d.get("price") or 0.0
        old_mcap = d.get("marketCapOmr") or 0.0
        shares = (old_mcap / old_p) if (old_p > 0 and old_mcap > 0) else 0.0
        if shares == 0:
            for c in d.get("valuation", []):
                if c.get("label") == "Market Cap" and c.get("sub"):
                    m = re.search(r"([\d.]+)\s*([BMK])", c["sub"])
                    if m:
                        shares = float(m.group(1)) * {"B": 1e9, "M": 1e6, "K": 1e3}[m.group(2)]
                        break

        vol_num = parse_vol(q.get("Volume"))
        ser = d.get("series") or {}
        raw_dates = ser.get("rawDates") or []
        last_hist_date = raw_dates[-1] if raw_dates else ""
        is_dormant = bool(d.get("dormant")) or (tk in DORMANT_KNOWN) or (last_hist_date and last_hist_date < "2026-01-01" and vol_num == 0)

        d["lastUpdated"] = now_gst
        if is_dormant:
            d["dormant"] = True
            d["price"] = 0.0
            d["dayChange"] = 0.0
            d["dayChangePct"] = 0.0
            d["marketCapOmr"] = 0.0
            d["marketCapFmt"] = "—"
            entry["price"] = 0.0
            entry["dayChange"] = 0.0
            entry["dayChangePct"] = 0.0
            entry["marketCapOmr"] = 0.0
            entry["marketCapFmt"] = "—"
            with open(path, "w", encoding="utf-8") as f:
                json.dump(d, f, ensure_ascii=False, separators=(",", ":"))
            continue

        new_p = pf(q.get("LTP"))
        if new_p is None or new_p == 0:
            new_p = pf(q.get("ClosePrice")) or 0.0
        new_pc = pf(q.get("PrevClose")) or 0.0
        if new_p > 0 and new_pc > 0 and vol_num > 0:
            dc = round(new_p - new_pc, 3)
            dcp = round((dc / new_pc) * 100, 2)
        else:
            dc = 0.0
            dcp = 0.0

        new_mcap = (new_p * shares) if (new_p > 0 and shares > 0) else 0.0
        d["price"] = new_p
        d["prevClose"] = new_pc
        d["dayChange"] = dc
        d["dayChangePct"] = dcp
        if vol_num > 0:
            d["priceDate"] = today_iso
        d["volume"] = str(q.get("Volume") or "0")
        d["marketCapOmr"] = new_mcap
        d["marketCapFmt"] = fmt_omr_large(new_mcap) if new_mcap > 0 else "—"

        prices = [float(x) for x in (ser.get("prices") or []) if isinstance(x, (int, float)) and x > 0]
        if new_p > 0 and prices:
            d["low52w"] = round(min(min(prices), new_p), 3)
            d["high52w"] = round(max(max(prices), new_p), 3)
            if prices[0] > 0:
                sc["perf1yPct"] = round(((new_p - prices[0]) / prices[0]) * 100, 2)

        q_debt = get_row_val(bs, "totalDebt", lat)
        a_debt = get_row_val(bs, "totalDebt", fy)
        debt_v = q_debt if (isinstance(q_debt, (int, float)) and q_debt > 0) else (a_debt if isinstance(a_debt, (int, float)) else 0.0)
        q_cash = get_row_val(bs, "cash", lat)
        a_cash = get_row_val(bs, "cash", fy)
        cash_v = q_cash if (isinstance(q_cash, (int, float)) and q_cash > 0) else (a_cash if isinstance(a_cash, (int, float)) else 0.0)
        raw_nd_lat = get_row_val(bs, "netDebt", lat)
        raw_nd_fy = get_row_val(bs, "netDebt", fy)
        if isinstance(raw_nd_lat, (int, float)):
            nd_v = raw_nd_lat
        elif isinstance(raw_nd_fy, (int, float)):
            nd_v = raw_nd_fy
        else:
            nd_v = debt_v - cash_v

        teq_fy = get_row_val(bs, "totalEquity", fy)
        eq_fy = get_row_val(bs, "equity", fy)
        t1_fy = get_row_val(bs, "tier1Securities", fy) or 0.0
        nci_v = max(0.0, (teq_fy or 0.0) - (eq_fy or 0.0) - t1_fy) if (isinstance(teq_fy, (int, float)) and isinstance(eq_fy, (int, float)) and new_mcap > 0) else 0.0
        if nci_v <= 0.05 * new_mcap:
            nci_v = 0.0

        eps_fy = get_row_val(inc, "eps", fy)
        eb_fy = get_row_val(inc, "ebitda", fy)
        if eb_fy is None:
            eb_fy = get_row_val(inc, "opProfit", fy)

        disp_bvps = None
        for c in d.get("valuation", []):
            mb = re.search(r"Book Value/Sh:\s*OMR\s*([-\d.]+)", c.get("sub") or "")
            if mb and (c["label"].startswith("Price / Book") or disp_bvps is None):
                disp_bvps = float(mb.group(1))
        if tk == "SHPS":
            disp_bvps = 0.298

        new_pb = (new_p / disp_bvps) if (new_p > 0 and disp_bvps and disp_bvps > 0 and not d.get("pbUnverified")) else None
        new_pe = (new_p / eps_fy) if (new_p > 0 and isinstance(eps_fy, (int, float)) and eps_fy > 0) else None
        dps = d.get("dpsOmr") or 0.0
        new_dy = (dps / new_p * 100) if (new_p > 0 and dps > 0) else 0.0
        d["dividendYieldPct"] = round(new_dy, 2)

        ev_v = (new_mcap + nd_v + nci_v) if new_mcap > 0 else None
        if any(c["label"] == "Enterprise Value" for c in d.get("valuation", [])) and ev_v is not None:
            d["netDebtNumeric"] = round(nd_v, 2)
            d["minorityInterestNumeric"] = round(nci_v, 2)
            d["evNumeric"] = round(ev_v, 2)

        for c in d.get("valuation", []):
            lbl = c.get("label") or ""
            if lbl == "Market Cap":
                c["value"] = fmt_omr_large(new_mcap) if new_mcap > 0 else "N/A"
            elif lbl == "Enterprise Value" and ev_v is not None:
                c["value"] = fmt_omr_large(ev_v)
                c["sub"] = f"Net Debt: {fmt_omr_large(nd_v)}" + (f" • NCI: {fmt_omr_large(nci_v)}" if nci_v > 0 else "")
            elif lbl.startswith("P/E Ratio") and c.get("value") != "Not meaningful":
                c["value"] = f"{new_pe:.2f}x" if new_pe is not None else "N/A"
            elif lbl.startswith("Price / Book") and not d.get("pbUnverified"):
                c["value"] = f"{new_pb:.2f}x" if new_pb is not None else "N/A"
            elif lbl.startswith("EV / EBITDA"):
                if ev_v is not None and ev_v <= 0:
                    c["value"] = "Not meaningful"
                elif ev_v is not None and isinstance(eb_fy, (int, float)) and eb_fy > 0:
                    c["value"] = f"{ev_v / eb_fy:.2f}x"
                if not d.get("pbUnverified"):
                    c["sub"] = f"P/B: {new_pb:.2f}x" if new_pb is not None else "P/B: N/A"
            elif "dividend yield" in lbl.lower():
                c["value"] = f"{new_dy:.2f}%" if new_dy > 0 else "N/A"

        if new_p > 0 and isinstance(d.get("highlights"), list):
            d["highlights"] = [
                re.sub(
                    r"Market Capitalization of OMR\s+[\d.]+[BMK]",
                    f"Market Capitalization of {fmt_omr_large(new_mcap)}",
                    re.sub(r"OMR\s+\d+\.\d{3}/sh", f"OMR {new_p:.3f}/sh", h),
                )
                for h in d["highlights"]
            ]

        with open(path, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False, separators=(",", ":"))

        entry["price"] = new_p
        entry["dayChange"] = dc
        entry["dayChangePct"] = dcp
        entry["marketCapOmr"] = new_mcap
        entry["marketCapFmt"] = d["marketCapFmt"]
        entry["lastTradeDate"] = d.get("priceDate") or ""
        pe_v = roe_v = pb_v = eveb_v = dy_v = None
        for c in d.get("valuation", []):
            l = c["label"].lower()
            v = c.get("value", "")
            sb = c.get("sub", "")
            if l.startswith("p/e ratio"):
                pe_v = pn(v)
            elif l.startswith("return on equity"):
                roe_v = pn(v)
            elif l.startswith("price / book"):
                pb_v = pn(v)
            elif l.startswith("ev / ebitda"):
                eveb_v = pn(v)
                m = re.search(r"P/B:\s*([\d.]+)x", sb)
                if m:
                    pb_v = float(m.group(1))
            elif "dividend yield" in l:
                dy_v = pn(v)
        sc["pe"] = round(pe_v, 2) if pe_v is not None else None
        sc["roePct"] = round(roe_v, 1) if roe_v is not None else None
        sc["pb"] = None if d.get("pbUnverified") else (round(pb_v, 2) if pb_v is not None else None)
        sc["evToEbitda"] = round(eveb_v, 2) if eveb_v is not None else None
        if dy_v is not None:
            sc["divYieldPct"] = round(dy_v, 2)
        entry["pe"] = sc["pe"]

    idx["generatedAt"] = now_gst
    with open(idx_path, "w", encoding="utf-8") as f:
        json.dump(idx, f, indent=2, ensure_ascii=False)

    run_publish_checks(idx)
    print(f"OK! Refreshed {len(idx['companies'])} companies to {now_gst} (0 publish check failures).")


if __name__ == "__main__":
    main()
