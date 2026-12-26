#!/usr/bin/env python3
"""Bonds that were repaid, converted or issued after the last full sync: the only place where a bond is closed.

data/bond_updates.json holds what the filings say. `debtProfile.bonds` keeps the bonds still outstanding and
`debtProfile.pastBonds` the closed ones, each with a status, a reason and a filing. A bond whose maturity date
passes without an entry moves by itself, as "Matured", and the page says that no filing confirms the repayment yet.
"""
import calendar
import datetime
import json
import os
import re

STORE_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "bond_updates.json")
STATUSES = ("Repaid", "Redeemed", "Converted", "Matured")
UNCONFIRMED = "The maturity date has passed. No filing read so far confirms the repayment."
MONTHS = {m.lower(): i for i, m in enumerate(calendar.month_abbr) if m}


def load_store(path=STORE_PATH):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def last_day(text):
    """The last day a maturity text can mean ("March 2026" is 31 March 2026), or None for perpetual or no date."""
    text = str(text or "")
    iso = re.search(r"(20\d\d)-(\d\d)-(\d\d)", text)
    if iso:
        return datetime.date(*map(int, iso.groups()))
    years = re.findall(r"20\d\d", text)
    if not years:
        return None
    year = int(years[-1])
    month = next((MONTHS[w[:3].lower()] for w in reversed(re.findall(r"[A-Za-z]{3,}", text)) if w[:3].lower() in MONTHS), None)
    day = re.search(r"\b(\d{1,2})\b(?!\d)", re.sub(r"20\d\d", "", text))
    if month is None:
        return datetime.date(year, 12, 31)
    return datetime.date(year, month, int(day.group(1)) if day else calendar.monthrange(year, month)[1])


def apply(d, store, today):
    """Split the bonds of a page into outstanding and closed. Running it twice changes nothing."""
    dp = d.get("debtProfile")
    entry = store["companies"].get(d["ticker"], {})
    if not dp:
        return
    pool = {}
    for b in (dp.get("bonds") or []) + (dp.get("pastBonds") or []) + entry.get("issued", []):
        pool[b["name"]] = {k: v for k, v in b.items() if k != "closed"}
    for name, change in entry.get("changed", {}).items():
        if name in pool:
            pool[name].update(change)
    live, past = [], []
    for name, b in pool.items():
        closed, due = entry.get("closed", {}).get(name), last_day(b.get("maturityDate"))
        if not closed and due and due < today:
            closed = {"status": "Matured", "date": b["maturityDate"], "note": UNCONFIRMED}
        if closed:
            past.append({**b, "closed": closed})
        else:
            live.append(b)
    dp["bonds"] = live
    dp.pop("pastBonds", None)
    if past:
        dp["pastBonds"] = past


def check(store, details, screener, as_of, owned=None):
    out = []
    for tk, names in (owned or {}).items():
        dp = (details.get(tk) or {}).get("debtProfile") or {}
        out += [(tk, "bonds", f"{b['name']} is an investment, not the company's debt") for k in ("bonds", "pastBonds") for b in dp.get(k) or [] if b["name"] in names]
    for tk, entry in store["companies"].items():
        dp = (details.get(tk) or {}).get("debtProfile") or {}
        live, past = ({b["name"]: b for b in dp.get(k) or []} for k in ("bonds", "pastBonds"))
        for name, e in entry.get("closed", {}).items():
            if (past.get(name) or {}).get("closed") != e:
                out.append((tk, "bonds", f"{name} is not shown as {e['status']}"))
            if e["status"] not in STATUSES or not e.get("note") or not str(e.get("url") or "").startswith("https://www.msx.om/"):
                out.append((tk, "bonds", f"{name} needs a status, a reason and an msx.om filing"))
        for b in entry.get("issued", []):
            if live.get(b["name"], past.get(b["name"])) is None:
                out.append((tk, "bonds", f"{b['name']} is missing"))
        for name, change in entry.get("changed", {}).items():
            b = live.get(name) or past.get(name) or {}
            if any(b.get(k) != v for k, v in change.items()):
                out.append((tk, "bonds", f"{name} does not show the figures of its latest filing"))
    for tk, d in details.items():
        dp = d.get("debtProfile") or {}
        for b in dp.get("bonds") or []:
            due = last_day(b.get("maturityDate"))
            if (due and due < as_of) or b.get("outstandingOmr") == 0:
                out.append((tk, "bonds", f"{b['name']} is closed but listed as outstanding"))
        if bool(screener[tk].get("hasBonds")) != bool(dp.get("bonds")):
            out.append((tk, "bonds", "the screener's bond note does not match the page"))
    return out


def unconfirmed(details):
    """Matured bonds that still need a filing, for the refresh's reminder."""
    return [f"{tk} {b['name']}" for tk, d in details.items() for b in (d.get("debtProfile") or {}).get("pastBonds") or [] if not b["closed"].get("url")]
