"""Run with: npm test (or python3 -m unittest discover -s tests)."""

import copy
import datetime
import json
import re
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import annual_years as years  # noqa: E402
import bond_updates as bonds  # noqa: E402
import corporate_actions as ca  # noqa: E402
import daily_price_refresh as daily  # noqa: E402
import ipo_tracker as ipo  # noqa: E402
import market_home as market  # noqa: E402
import quarterly  # noqa: E402
import payout_ratio  # noqa: E402
import return_on_equity as roe  # noqa: E402
import shared_calc as calc  # noqa: E402
import statement_corrections as fixes  # noqa: E402
import sync_all_msx as sync  # noqa: E402


def load(name):
    with open(os.path.join(ROOT, "data", f"{name}.json"), encoding="utf-8") as f:
        return json.load(f)


class Returns(unittest.TestCase):
    def test_same_calendar_day(self):
        r = calc.calendar_returns(["2025-12-24", "2026-06-24", "2026-09-24", "2026-11-24", "2026-12-24"], [1.0, 2.0, 2.5, 4.0, 5.0])
        self.assertEqual([r[k]["pct"] for k in ("1m", "3m", "6m", "1y")], [25.0, 100.0, 150.0, 400.0])
        self.assertEqual(r["1y"]["baseDate"], "2025-12-24")

    def test_uses_last_close_before_a_weekend(self):
        r = calc.calendar_returns(["2026-11-19", "2026-11-25", "2026-12-21"], [2.0, 9.0, 3.0])
        self.assertEqual((r["1m"]["targetDate"], r["1m"]["baseDate"], r["1m"]["pct"]), ("2026-11-21", "2026-11-19", 50.0))

    def test_month_end_and_leap_year(self):
        self.assertEqual(calc.months_before(datetime.date(2026, 3, 31), 1), datetime.date(2026, 2, 28))
        self.assertEqual(calc.months_before(datetime.date(2028, 2, 29), 12), datetime.date(2027, 2, 28))
        self.assertEqual(calc.months_before(datetime.date(2026, 1, 15), 1), datetime.date(2025, 12, 15))
        self.assertEqual(calc.months_before(datetime.date(2026, 12, 24), 12), datetime.date(2025, 12, 24))

    def test_new_listing_has_no_one_year_return(self):
        r = calc.calendar_returns(["2026-07-08", "2026-12-24"], [0.192, 0.203])
        self.assertIsNone(r["1y"]["pct"])
        self.assertIn("history starts 2026-07-08", r["1y"]["reason"])

    def test_stale_starting_price_is_not_used(self):
        r = calc.calendar_returns(["2024-01-10", "2026-12-24"], [1.0, 2.0])
        self.assertIsNone(r["1y"]["pct"])
        self.assertIn("2024-01-10", r["1y"]["reason"])

    def test_thirty_day_limit(self):
        self.assertEqual(calc.calendar_returns(["2025-11-24", "2026-12-24"], [1.0, 2.0])["1y"]["pct"], 100.0)
        self.assertIsNone(calc.calendar_returns(["2025-11-23", "2026-12-24"], [1.0, 2.0])["1y"]["pct"])

    def test_dormant_and_empty(self):
        r = calc.calendar_returns(["2010-07-11", "2011-07-11"], [1.0, 1.25], dormant=True)
        self.assertEqual(r["1y"], {"pct": None, "reason": "No current price: last traded 2011-07-11"})
        self.assertEqual(calc.calendar_returns([], [])["1m"], {"pct": None, "reason": "No price history on msx.om"})

    def test_check_catches_errors(self):
        good = {"series": {"fullDates": ["2025-12-24", "2026-12-24"], "prices": [1.0, 2.0]}}
        good["returns"] = calc.calendar_returns(good["series"]["fullDates"], good["series"]["prices"])
        sc = {}
        daily.set_screener_1y(sc, good["returns"])
        self.assertEqual(calc.check_returns(good, sc), [])
        self.assertTrue(calc.check_returns(good, {"perf1yPct": 99.0}))
        for change in ({"pct": 90.0}, {"baseDate": "2025-12-20"}, {"basePrice": 1.5}, {"pct": None}, {"pct": None, "reason": "x"}):
            bad = copy.deepcopy(good)
            bad["returns"]["1y"].update(change)
            bad_sc = {}
            daily.set_screener_1y(bad_sc, bad["returns"])
            self.assertTrue(calc.check_returns(bad, bad_sc), change)


class BankRatios(unittest.TestCase):
    # Filed figures (OMR): operating income, total operating expenses, impairment -> cost-to-income
    FILED_FY2025 = {
        "BKMB": (588284000, 284220000, 60969000, 37.9),
        "BKSB": (252477000, 137764000, 26232000, 44.2),
        "NBOB": (163494000, 80931000, 14515000, 40.6),
        "BKDB": (169784000, 111364000, 30204000, 47.8),
        "ABOB": (117754000, 64434000, 15465000, 41.6),
        "OAB": (138984000, 98149000, 22905000, 54.1),
        "BKNZ": (62654000, 39403000, 8530000, 49.3),
    }

    def test_formula_against_filings(self):
        for tk, (inc, ex, imp, want) in self.FILED_FY2025.items():
            self.assertEqual(calc.bank_cost_to_income(inc, ex, imp), want, tk)
            self.assertAlmostEqual(calc.bank_pre_provision_margin(inc, ex, imp), 100 - want, places=1)

    def test_impairment_reversal_and_missing(self):
        self.assertEqual(calc.bank_cost_to_income(100, 40, -5), 45.0)
        self.assertIsNone(calc.bank_cost_to_income(100, 40, None))
        self.assertIsNone(calc.bank_cost_to_income(0, 40, 5))

    def test_stored_banks_match_filings(self):
        for tk, (inc, ex, imp, want) in self.FILED_FY2025.items():
            d = load(tk)
            rows = {r["key"]: r.get("values") for s in ("incomeStatement", "keyStats") for r in d["statements"][s]}
            self.assertEqual([rows[k]["FY2025"] for k in ("opInc", "opEx", "impairment", "cir")], [inc, ex, imp, want], tk)
            self.assertEqual(calc.check_bank_ratios(d), [], tk)

    def test_check_catches_costs_already_without_impairment(self):
        d = load("BKMB")
        next(r for r in d["statements"]["incomeStatement"] if r["key"] == "opEx")["values"]["FY2025"] = 223251000
        self.assertTrue(calc.check_bank_ratios(d))

    def test_sync_reads_the_impairment_line(self):
        text = "Total operating income   200,000   100,000\nImpairment loss (reversal of impairment loss) recognised in profit or loss   20,000   (5,000)\nTotal operating expenses   90,000   60,000\n"
        self.assertEqual(sync.parse_xbrl_statement_text(text, sync.IS_PATTERNS)["impairment"], (20000.0, -5000.0))


class OqgnCapex(unittest.TestCase):
    # Filed cash flow lines (OMR): property purchases + purchases of other long-term assets
    FILED = {
        "FY2022": (0, 49880881), "FY2023": (0, 72465988), "FY2024": (940337, 33634716),
        "FY2025": (215322, 109205911), "Q26_CUR": (12365057, 59834995),
    }

    def test_counts_both_purchase_lines_and_not_net_investing_cash(self):
        rows = {r["key"]: r for r in load("OQGN")["statements"]["cashFlow"]}
        verified = sync.FLAGSHIP_VERIFIED["OQGN"]
        entered = {**{a["year"]: a for a in verified["annuals"]}, "Q26_CUR": verified["q3_2026"]}
        for period, lines in self.FILED.items():
            self.assertEqual(rows["capex"]["values"][period], -sum(lines), period)
            self.assertEqual(rows["fcf"]["values"][period], rows["ocf"]["values"][period] - sum(lines), period)
            self.assertEqual(entered[period]["capex"], sum(lines), period)  # so a full sync keeps the correction


class SectorFigures(unittest.TestCase):
    def setUp(self):
        self.figures = load("sector_figures")
        self.details = {c["ticker"]: load(c["ticker"]) for c in load("index")["companies"]}

    def test_stored_figures_pass(self):
        self.assertEqual(calc.check_sector_figures(self.figures, self.details), [])

    def test_rejects_missing_or_unsourced_figures(self):
        def drop_period(f): del f["banks"]["BKMB"]["car"]["Q26_CUR"]
        def wrong_link(f): f["banks"]["NBOB"]["npl"]["FY2025"]["url"] = f["banks"]["NBOB"]["npl"]["Q26_CUR"]["url"]
        def no_page(f): f["contracts"]["PHPC"]["page"] = None
        def no_reason(f): f["contracts"]["BWPC"]["reason"] = ""
        def no_formula(f): f["contracts"]["MCDE"]["formula"] = ""
        def silly_value(f): f["banks"]["OAB"]["car"]["FY2025"]["value"] = 1802
        def no_stages(f): del f["finance"]["MFCI"]["stages"]["FY2025"]
        def stage_typo(f): f["finance"]["NFCI"]["stages"]["FY2025"]["stage3"] += 1000
        def wrong_provision(f): f["finance"]["UFCI"]["stages"]["FY2024"]["provision"] += 5000
        def hidden_provision(f): f["finance"]["AOFS"]["stages"]["FY2025"]["note"] = ""
        def old_filing(f): f["finance"]["TFCI"]["stages"]["FY2025"]["url"] = f["finance"]["TFCI"]["stages"]["Q26_CUR"]["url"]
        for breaks in (drop_period, wrong_link, no_page, no_reason, no_formula, silly_value,
                       no_stages, stage_typo, wrong_provision, hidden_provision, old_filing):
            f = copy.deepcopy(self.figures)
            breaks(f)
            self.assertEqual(len(calc.check_sector_figures(f, self.details)), 1, breaks.__name__)

    def test_rejects_a_card_that_differs_from_the_screener(self):
        d, sc = self.details["VOES"], next(c for c in load("index")["companies"] if c["ticker"] == "VOES")["screener"]
        self.assertEqual(calc.check_compared_cards(d, sc), [])
        self.assertEqual(len(calc.check_compared_cards(d, {**sc, "evToEbitda": 5.0})), 1)
        self.assertEqual(len(calc.check_compared_cards(d, {**sc, "pe": None})), 1)


class ShareCounts(unittest.TestCase):
    PAGE = '<script>var x = [{"ISINCode":"OM1","SecuritySymbol":"BKMB","TotalNoOfShares":1000},{"ISINCode":"OM2","SecuritySymbol":"ABC ","TotalNoOfShares":"2,500"}];</script>'

    def test_parses_the_mcd_page(self):
        self.assertEqual(daily.parse_mcd_shares(self.PAGE), {"BKMB": ("OM1", 1000), "ABC": ("OM2", 2500)})

    def test_flags_without_changing_anything(self):
        d = {"sharesOutRaw": 900, "isin": "OM1", "marketCapOmr": 90.0}
        before = copy.deepcopy(d)
        self.assertEqual(daily.share_count_flag(d, ("OM1", 1000), "2026-12-24")["mcd"], 1000)
        self.assertEqual(d, before)
        self.assertIsNone(daily.share_count_flag(d, ("OM1", 900), "2026-12-24"))
        self.assertIsNone(daily.share_count_flag(d, ("OTHER", 1000), "2026-12-24"))


class DormantCards(unittest.TestCase):
    def test_says_when_it_last_traded(self):
        d = {"priceDate": "2011-07-11", "valuation": [{"label": "Market Cap", "value": "OMR 1M"}, {"label": "EV / EBITDA (FY2025)", "value": "Not meaningful", "sub": "P/B: 0.56x"}, {"label": "Revenue (FY2025)", "value": "OMR 9.51M"}]}
        daily.blank_price_cards(d)
        self.assertEqual([c.get("reason") for c in d["valuation"]], ["No current price: last traded 2011-07-11"] * 2 + [None])
        self.assertEqual(d["valuation"][1]["value"], "N/A")


class PublishedData(unittest.TestCase):
    def test_every_company_passes_the_publish_checks(self):
        daily.run_publish_checks(load("index"))


class CorporateActions(unittest.TestCase):
    ACTS = [
        {"id": "s", "type": "split", "status": "Approved", "ratio": "10-for-1", "factor": 10, "recordDate": "2026-06-07"},
        {"id": "b", "type": "bonus", "status": "Approved", "ratio": "6.82%", "factor": 1.0682, "recordDate": "2026-03-30"},
        {"id": "c", "type": "cash", "status": "Paid", "cash": 0.07, "fy": "FY2025", "recordDate": "2026-03-30"},
        {"id": "p", "type": "cash", "status": "Proposed", "cash": 0.5, "fy": "FY2025", "recordDate": "2026-12-01"},
        {"id": "x", "type": "bonus", "status": "Cancelled", "ratio": "50%", "factor": 1.5, "recordDate": "2026-12-01"},
    ]

    @classmethod
    def setUpClass(cls):
        cls.store = ca.load_store()

    def test_voltamp_is_adjusted_once_for_the_split_and_the_bonus(self):
        d = load("VOES")
        eps = ca.row(d, "incomeStatement", "eps")
        self.assertEqual(eps["sources"]["FY2025"]["adj"]["filed"], 0.130)  # the audited note, on shareholders' profit
        self.assertEqual(eps["values"]["FY2025"], round(0.130 / 10 / 1.0682, 4))
        self.assertEqual(eps["values"]["FY2024"], round(0.056 / 10 / 1.0682, 4))  # the note already restates it for the 2025 bonus
        self.assertEqual(eps["values"]["Q26_CUR"], 0.0085)  # after the split
        self.assertAlmostEqual(d["dpsOmr"], 0.07 / 10.682, places=4)
        before = copy.deepcopy(d)
        again = payout_ratio.apply(ca.apply(ca.apply(d, self.store), self.store), roe.load_store(), self.store["noteShares"])
        self.assertEqual(again, before)  # running it again changes nothing

    def test_same_day_bonus_applies_to_the_dividend(self):
        self.assertEqual(ca.dividends_by_year(self.ACTS), {"FY2025": {"filed": 0.07, "adjusted": 0.0066, "count": 1}})

    def test_proposed_and_cancelled_actions_change_nothing(self):
        self.assertEqual([s[1] for s in ca.share_steps(self.ACTS)], [1.0682, 10.0])

    def test_price_moves_the_day_after_the_cut_off(self):
        p, v = ca.adjust_prices(["2026-03-30", "2026-03-31", "2026-06-08"], [2.0, 1.9, 0.194], [10, 10, 10], ca.share_steps(self.ACTS))
        self.assertEqual((p, v), ([0.1872, 0.19, 0.194], [107, 100, 10]))

    def test_book_value_times_shares_is_equity(self):
        for tk in ("VOES", "GMPI", "MTMI", "OCCI", "BACS", "TFCI"):  # no rights issues or perpetual bonds in these years
            d = load(tk)
            nav, eq = ca.row(d, "balanceSheet", "nav"), ca.row(d, "balanceSheet", "equity")["values"]
            for p, v in nav["values"].items():
                if (nav["sources"].get(p) or {}).get("adj"):
                    self.assertAlmostEqual(eq[p] / v / d["sharesOutRaw"], 1, delta=0.02, msg=f"{tk} {p}")

    def test_never_borrows_another_years_dividend(self):
        d = load("SUWP")
        v, src = ca.dividend_for_period(d, "FY2023", self.store["companies"]["SUWP"], 0.0)
        self.assertEqual((v, src), (None, None))

    def test_share_cancelling_reduction_works_like_a_reverse_split(self):
        d = load("AMII")  # 8.50M to 4.31M capital in July 2026, no cash paid; the price rose from 0.033 to 0.063
        eps, profit = ca.row(d, "incomeStatement", "eps")["values"]["FY2025"], ca.row(d, "incomeStatement", "netProfit")["values"]["FY2025"]
        self.assertAlmostEqual(eps, profit / d["sharesOutRaw"], delta=0.001)
        days = [x[:10] for x in d["series"]["fullDates"]]
        i = next(i for i, x in enumerate(days) if x > "2026-07-30")
        self.assertAlmostEqual(d["series"]["prices"][i] / d["series"]["prices"][i - 1], 1, delta=0.05)

    def test_cash_paying_reduction_is_listed_but_not_adjusted(self):
        self.assertTrue(any(a["type"] == "reduction" for a in self.store["companies"]["AJSS"]))
        self.assertEqual(ca.share_steps(self.store["companies"]["AJSS"]), [])

    def test_duplicate_registry_row_stays_out(self):
        r = [{"Symbol": "SMNP", "CutoffDate1": "2025 **", "CashRO1": " 0.025"}]
        self.assertEqual(ca.merge_registry(copy.deepcopy(self.store), r, {"SMNP"}), [])
        self.assertEqual(ca.dividends_by_year(self.store["companies"]["SMNP"])["FY2025"]["filed"], 0.025)

    def test_unexplained_capital_change_is_reported(self):
        d = load("RCCI")
        cap = ca.row(d, "balanceSheet", "shareCapital")["values"]
        cap["Q26_CUR"] = cap["FY2025"] * 2
        self.assertEqual([c["actions"] for c in ca.share_changes(d, [])][-1], [])

    def test_registry_rows_are_added_once(self):
        store = {"companies": {}}
        r = [{"Symbol": "AAA", "CutoffDate1": "Mar 30, 2026", "CashRO1": " 0.07", "BonusShare1": "5%"}]
        self.assertEqual(len(ca.merge_registry(store, r, {"AAA"})), 2)
        self.assertEqual(ca.merge_registry(store, r, {"AAA"}), [])

    def test_published_data_passes_every_corporate_action_check(self):
        details = {c["ticker"]: load(c["ticker"]) for c in load("index")["companies"]}
        self.assertEqual(ca.check(self.store, details), [])

    def test_eps_corrections_survive_a_full_sync_but_not_a_new_filing(self):
        d, fixes = load("GFIC"), self.store["epsCorrections"]["GFIC"]
        eps = ca.row(d, "incomeStatement", "eps")
        eps["values"]["Q26_CUR"], eps["sources"]["Q26_CUR"] = 0.761, {"t": "pdf"}  # what a full sync would bring back
        self.assertTrue(any("is not the corrected figure" in m for m in ca.eps_problems(d, fixes)))
        ca.apply(d, self.store)
        self.assertEqual(ca.eps_problems(d, fixes), [])
        self.assertEqual(eps["values"]["Q26_CUR"], fixes["Q26_CUR"]["value"])
        d["statements"]["periodSources"]["Q26_CUR"]["url"] = "https://www.msx.om/new.zip"
        eps["values"]["Q26_CUR"] = 0.05
        ca.apply(d, self.store)
        self.assertEqual(eps["values"]["Q26_CUR"], 0.05)
        self.assertTrue(any("no longer used" in m for m in ca.eps_problems(d, fixes)))

    def test_new_eps_misprints_are_found(self):
        for tk, p, wrong in (("OTEL", "Q26_CUR", 0.001), ("GFIC", "Q26_CUR", 0.761), ("DBIH", "FY2024", -0.042)):
            d = load(tk)
            ca.row(d, "incomeStatement", "eps")["values"][p] = wrong
            self.assertTrue(any("check the filing" in m for m in ca.eps_problems(d, {})), tk)

    def test_check_finds_double_adjustment(self):
        d = load("OMVS")
        ca.row(d, "incomeStatement", "eps")["values"]["FY2025"] /= 1.2
        self.assertTrue(any("adjusted once" in f[2] for f in ca.check({**self.store, "companies": {"OMVS": self.store["companies"]["OMVS"]}}, {"OMVS": d})))


class IpoTracker(unittest.TestCase):
    INDEX = {"MSX30": {"dates": ["2025-01-01", "2025-01-02", "2025-02-02"], "values": [100.0, 101.0, 110.0]},
             "MSXTR": {"dates": ["2025-01-01", "2025-01-02", "2025-02-02"], "values": [100.0, 101.0, 112.0]}}

    def listing(self, closes, as_of, **extra):
        o = {"ticker": "T", "listingDate": "2025-01-02", "facts": {"retailPrice": {"value": 0.1}}, "actions": [], **extra}
        o["closes"] = ipo.pick_closes(o["listingDate"], closes, as_of)
        return o

    def real(self):
        return load("ipos"), load("indices"), ca.load_store()

    def fails(self, store):
        details = {o["ticker"]: load(o["ticker"]) for o in store["ipos"] if "actions" not in o}
        return ipo.check(store, load("indices"), ca.load_store(), details)

    def test_returns_and_index_start_before_listing(self):
        r = ipo.results(self.listing({"2025-01-02": 0.12, "2025-02-02": 0.15}, "2025-02-10"), [], self.INDEX)
        self.assertEqual((r["first"]["price"]["pct"], r["1m"]["price"]["pct"]), (20.0, 50.0))
        self.assertEqual((r["1m"]["msx30"]["pct"], r["1m"]["msx30"]["startDate"]), (10.0, "2025-01-01"))
        self.assertEqual(r["1m"]["msxtr"]["pct"], 12.0)

    def test_company_documents_support_only_the_subscription_level(self):
        store = load("ipos")
        self.assertEqual(self.fails(store), [])
        o = next(o for o in store["ipos"] if o["ticker"] == "OQEP")
        o["facts"]["offerPrice"]["doc"] = "results"
        self.assertTrue(any("only be the source" in why for *_, why in self.fails(store)))
        o["facts"]["offerPrice"]["doc"] = "listing"
        o["facts"]["subscription"]["also"] = ["missing"]
        self.assertTrue(any("second source" in why for *_, why in self.fails(store)))
        o["docs"]["results"]["url"] = "https://example.com/a.pdf"
        self.assertTrue(any("approved source" in why for *_, why in self.fails(store)))

    def test_stated_amount_raised_must_fit_the_offer_prices(self):
        for change in ({"value": 781e6}, {"value": 700e6}, {"gross": 790e6}, {"basis": "Calculated", "formula": "x"}):
            store = load("ipos")
            next(o for o in store["ipos"] if o["ticker"] == "OQEP")["facts"]["amountRaised"].update(change)
            self.assertTrue(any("amount" in why for *_, why in self.fails(store)), change)

    def test_period_that_has_not_passed_is_not_due(self):
        c = self.listing({"2025-01-02": 0.12, "2025-06-30": 0.2}, "2025-06-30")["closes"]
        self.assertEqual(c["6m"]["reason"], "Not due until 2025-07-02")
        self.assertNotIn("close", c["6m"])

    def test_old_close_and_missing_first_day(self):
        c = self.listing({"2025-01-05": 0.12, "2025-08-01": 0.2}, "2025-08-01")["closes"]
        self.assertIn("No trade on the listing day", c["first"]["reason"])
        self.assertIn("No trade in the 30 days", c["6m"]["reason"])

    def test_bonus_adjusts_offer_price_closes_and_dividends_once(self):
        acts = [{"id": "c", "type": "cash", "status": "Paid", "cash": 0.01, "recordDate": "2025-01-10", "exDate": "2025-01-12"},
                {"id": "b", "type": "bonus", "status": "Approved", "ratio": "100%", "factor": 2.0, "recordDate": "2025-01-20"}]
        r = ipo.results(self.listing({"2025-01-02": 0.12, "2025-02-02": 0.06}, "2025-02-10"), acts, self.INDEX)
        self.assertEqual((r["first"]["price"]["pct"], r["1m"]["price"]["pct"]), (20.0, 20.0))
        self.assertEqual((r["1m"]["total"]["dividends"], r["1m"]["total"]["pct"]), (0.005, 30.0))

    def test_unclear_dividend_blocks_only_the_return_with_dividends(self):
        acts = [{"id": "x", "type": "cash", "status": "Approved", "cash": 0.01, "recordDate": None}]
        r = ipo.results(self.listing({"2025-01-02": 0.12, "2025-02-02": 0.15}, "2025-02-10"), acts, self.INDEX)
        self.assertEqual(r["1m"]["price"]["pct"], 50.0)
        self.assertIsNone(r["1m"]["total"]["pct"])

    def test_dividends_before_listing_or_cancelled_are_not_counted(self):
        acts = [{"id": "a", "type": "cash", "status": "Paid", "cash": 0.01, "recordDate": "2024-12-30", "exDate": "2025-01-02"},
                {"id": "b", "type": "cash", "status": "Cancelled", "cash": 0.02, "recordDate": None}]
        r = ipo.results(self.listing({"2025-01-02": 0.12, "2025-02-02": 0.15}, "2025-02-10"), acts, self.INDEX)
        self.assertEqual(r["1m"]["total"], {"pct": 50.0, "dividends": 0.0, "count": 0})

    def test_published_list_passes_and_matches_sources(self):
        store, _, _ = self.real()
        self.assertEqual(self.fails(store), [])
        f = {o["ticker"]: o["facts"] for o in store["ipos"]}
        self.assertEqual((f["ABRJ"]["offerPrice"]["value"], f["ABRJ"]["retailPrice"]["value"], f["ABRJ"]["amountRaised"]["value"]), (0.249, 0.224, 90669869.5))
        self.assertEqual((f["OQEP"]["retailPrice"]["value"], f["OQEP"]["amountRaised"]["value"]), (0.351, 750000000))
        self.assertNotIn("ORIC", f)

    def test_check_finds_wrong_terms_and_returns(self):
        for change in (lambda o: o["facts"]["amountRaised"].update(value=1.0), lambda o: o["facts"]["pctSold"].update(value=30),
                       lambda o: o["facts"]["offerPrice"].pop("page"), lambda o: o["results"]["first"]["price"].update(pct=99.0),
                       lambda o: o["docs"]["prospectus"].update(url="https://example.com/a.pdf"), lambda o: o["closes"]["latest"].update(close=9.0)):
            store, _, _ = self.real()
            change(next(o for o in store["ipos"] if o["ticker"] == "OMIF"))
            self.assertTrue(self.fails(store))


class ReturnOnEquity(unittest.TestCase):
    @staticmethod
    def company(net=100, equity=1000, total=1000, ytd=False):
        rows = lambda **k: [{"key": key, "values": {"FY2025": v}} for key, v in k.items()]
        period = {"key": "FY2025", "isYtd": ytd, "annualizeFactor": 1.3333}
        return {"ticker": "TEST", "valuation": [{"label": "Return on Equity (FY2025)", "value": "99.0%"}, {"label": "Net Profit (FY2025)", "value": "x", "sub": "ROE: 99.0%"}],
                "statements": {"periods": [period], "periodSources": {"FY2025": {"url": "https://www.msx.om/a.zip"}}, "incomeStatement": rows(netProfit=net),
                               "balanceSheet": rows(equity=equity, totalEquity=total), "keyStats": rows(roe=99.0)}}

    @staticmethod
    def store(**entry):
        base = {"profit": 60000, "line": "x", "pdf": "a.pdf", "page": 1, "url": "https://www.msx.om/a.zip"}
        return {"companies": {"TEST": {"FY2025": {**base, **entry}}}}

    def test_formula(self):
        self.assertEqual(roe.return_on_equity(100, 1000), 10.0)
        self.assertEqual(roe.return_on_equity(100, 1000, deduct=40), 6.0)
        self.assertEqual(roe.return_on_equity(-50, 1000), -5.0)
        self.assertEqual(roe.return_on_equity(50, 1000, annualise=2), 10.0)
        self.assertIsNone(roe.return_on_equity(100, 0))
        self.assertIsNone(roe.return_on_equity(100, -5))

    def test_minorities_and_bondholders_are_left_out(self):
        d = self.company(net=100000, equity=1000000, total=1500000)
        roe.apply(d, self.store(deduct={"value": 10000, "line": "i", "pdf": "n.pdf", "page": 2}))
        self.assertEqual(d["statements"]["keyStats"][0]["values"]["FY2025"], 5.0)
        self.assertEqual([c["value"] if "Equity" in c["label"] else c["sub"] for c in d["valuation"]], ["5.0%", "ROE: 5.0%"])
        roe.apply(d, self.store(equity=800000, equityWhy="bonds"))
        self.assertEqual(d["statements"]["keyStats"][0]["values"]["FY2025"], 7.5)

    def test_group_profit_is_never_used_when_minorities_exist(self):
        d = self.company(net=100000, equity=1000000, total=1500000)
        roe.apply(d, {"companies": {}})
        self.assertIsNone(d["statements"]["keyStats"][0]["values"]["FY2025"])
        self.assertEqual(d["valuation"][0]["value"], "N/A")
        self.assertTrue(roe.check({"companies": {}}, {"TEST": d}))

    def test_a_new_filing_stops_the_publish(self):
        d, store = self.company(net=60500), self.store()
        roe.apply(d, store)
        self.assertEqual(roe.check(store, {"TEST": d}), [])
        d["statements"]["periodSources"]["FY2025"]["url"] = "https://www.msx.om/new.zip"
        self.assertTrue(roe.check(store, {"TEST": d}))

    def test_wrong_card_and_wrong_unit_are_found(self):
        d, store = self.company(net=60500), self.store()
        roe.apply(d, store)
        d["valuation"][0]["value"] = "7.0%"
        self.assertTrue(any("card" in str(x) for x in roe.check(store, {"TEST": d})))
        d = self.company(net=60)
        roe.apply(d, store)
        self.assertTrue(any("unit" in str(x) for x in roe.check(store, {"TEST": d})))

    def test_not_meaningful_stays(self):
        d = self.company()
        d["valuation"][0].update(value="Not meaningful", sub="Raw 99.0% • why")
        roe.apply(d, {"companies": {}})
        self.assertEqual((d["valuation"][0]["value"], d["valuation"][0]["sub"]), ("Not meaningful", "Raw 10.0% • why"))


class Quarterly(unittest.TestCase):
    """A made-up company: 2025 was restated a year later, from its full-year filing on."""

    def setUp(self):
        ref = lambda v, filing: {"v": v, "filing": filing, "line": "Revenue", "page": 1, "pdf": "x.pdf"}
        self.metric = {
            "2025-Q1": {"first": ref(100, "2025-Q1"), "later": ref(110, "2026-Q1")},
            "2025-Q2": {"first": ref(100, "2025-Q2"), "later": ref(110, "2026-Q2")},
            "2025-H1": {"first": ref(200, "2025-Q2"), "later": ref(220, "2026-Q2")},
            "2025-Q3": {"first": ref(100, "2025-Q3"), "later": ref(110, "2026-Q3")},
            "2025-9M": {"first": ref(300, "2025-Q3"), "later": ref(330, "2026-Q3")},
            "2025-FY": {"first": ref(450, "2025-FY")},
            "2024-9M": {"first": ref(270, "2024-Q3"), "later": ref(270, "2025-Q3")},
            "2024-FY": {"first": ref(360, "2024-FY"), "later": ref(400, "2025-FY")},
        }
        self.notes = {"changes": [{"from": "2025-FY", "metrics": ["revenue"]}], "shares": {}}

    def builder(self, notes=None):
        return quarterly.Builder({"filed": {"revenue": self.metric}, "files": {"2025-FY": {"unit": 1}}}, notes or self.notes)

    def test_fourth_quarter_uses_restated_nine_months(self):
        x = self.builder().options("revenue", "2025-Q4")[0]
        self.assertEqual((x["v"], x["basis"], x["restated"]), (120, "Calculated", True))

    def test_unexplained_restatement_is_not_subtracted(self):
        b = self.builder({"changes": [], "shares": {}})
        self.assertEqual(b.options("revenue", "2025-Q4"), [])
        self.assertIn("restated", b.missing("revenue", "2025-Q4"))

    def test_year_restated_without_its_quarters_keeps_the_original_pair(self):
        b = self.builder()
        x = b.options("revenue", "2024-Q4")[0]
        self.assertEqual(x["v"], 90)
        self.assertTrue(b.before_restatement("revenue", "2024-Q4", x))

    def test_growth_never_crosses_an_accounting_change(self):
        b = self.builder()
        now = b.options("revenue", "2025-Q1")[0]
        self.assertEqual((now["v"], now["basis"], now["restated"]), (110, "Reported", True))
        g = quarterly.growth(now, b.options("revenue", "2024-Q4"), "The previous quarter")
        self.assertEqual((g["pct"], g["reason"]), (None, "The previous quarter is on a different accounting basis"))
        self.assertEqual(quarterly.growth(b.options("revenue", "2025-Q4")[0], b.options("revenue", "2025-Q3"), "x")["pct"], 9.1)

    def test_growth_with_a_loss_is_not_meaningful(self):
        x = lambda v: {"v": v, "era": None}
        for now, prior in ((5, -5), (-5, 5)):
            self.assertIsNone(quarterly.growth(x(now), [x(prior)], "x")["pct"])

    def test_quarter_order_and_periods(self):
        self.assertEqual([quarterly.before("2026-Q1", n) for n in (0, 1, 4, 5)], ["2026-Q1", "2025-Q4", "2025-Q1", "2024-Q4"])
        self.assertEqual(quarterly.period_of(("2026-07-01", "2026-09-30")), "2026-Q3")
        self.assertEqual(quarterly.period_of(("2025-01-01", "2025-09-30")), "2025-9M")
        with self.assertRaises(ValueError):
            quarterly.period_of(("2025-04-01", "2026-03-31"))

    def test_financial_years_that_do_not_end_in_december(self):
        for end, quarter, months, name, last in ((3, "2027-Q2", "Jul–Sep 2026", "Q2 FY2027", "2026-09-30"), (6, "2026-Q3", "Jan–Mar 2026", "Q3 FY2026", "2026-03-31"),
                                                 (8, "2026-Q2", "Dec 2025–Feb 2026", "Q2 FY2026", "2026-02-28"), (11, "2024-Q1", "Dec 2023–Feb 2024", "Q1 FY2024", "2024-02-29"),
                                                 (12, "2026-Q3", "Jul–Sep 2026", "Q3 FY2026", "2026-09-30")):
            self.assertEqual(quarterly.period_names(quarter, end), [months, name])
            self.assertEqual(quarterly.quarter_end(quarter, end), last)
        self.assertEqual(quarterly.period_of(("2025-04-01", "2026-03-31"), 3), "2026-FY")
        self.assertEqual(quarterly.period_of(("2025-07-01", "2025-12-31"), 6), "2026-H1")
        self.assertEqual(quarterly.period_of(("2025-09-01", "2025-11-30"), 8), "2026-Q1")
        self.assertEqual(quarterly.period_of(("2024-12-01", "2025-08-31"), 11), "2025-9M")
        with self.assertRaises(ValueError):
            quarterly.period_of(("2022-07-01", "2023-03-31"), 3)  # nine months that end a financial year

    def test_company_that_moved_its_year_end(self):
        moved = ("2026-04-01", 3)
        self.assertEqual(quarterly.period_of(("2026-04-01", "2026-09-30"), 12, moved), "2026-6M")
        self.assertEqual(quarterly.period_names("2026-6M", 12, moved), ["Apr–Sep 2026", "H1 FY2027"])
        self.assertEqual(quarterly.period_names("2026-Q3", 12, moved), ["Jul–Sep 2026", "Q2 FY2027"])
        self.assertEqual(quarterly.period_names("2025-Q3", 12, moved), ["Jul–Sep 2025", "Q3 FY2025"])
        self.assertEqual(quarterly.period_names("2026-Q1", 12, moved)[1], "Change of year-end")
        ref = lambda v: {"first": {"v": v, "filing": "2026-Q3", "line": "x", "page": 1, "pdf": "x.pdf"}}
        b = quarterly.Builder({"filed": {"cfo": {"2026-6M": ref(90), "2026-Q2": ref(40)}}, "files": {"2026-Q3": {"unit": 1}}}, {})
        self.assertEqual([p["period"] for p in b.options("cfo", "2026-Q3")[0]["parts"]], ["2026-6M", "2026-Q2"])
        self.assertEqual(b.options("cfo", "2026-Q3")[0]["v"], 50)

    def test_wrong_filed_quarter_is_calculated_from_the_half_year(self):
        notes = {**self.notes, "unusable": [{"period": "2025-Q2", "metrics": ["revenue"], "reason": "printed wrongly"}]}
        b = self.builder(notes)
        x = b.options("revenue", "2025-Q2")[0]
        self.assertEqual((x["v"], x["basis"], [p["period"] for p in x["parts"]]), (110, "Calculated", ["2025-H1", "2025-Q1"]))
        self.assertEqual(b.not_used("revenue", "2025-Q2"), "printed wrongly")
        self.assertIn("2025-Q2", self.metric)  # the filed figure stays in the file

    def test_bonus_after_the_last_balance_sheet_does_not_hide_an_earlier_one(self):
        cap = lambda v: {"v": v, "filing": "2026-FY", "page": 1}
        store = {"yearEnd": 8, "filed": {"revenue": {}, "netProfit": {"2026-Q3": {}}}, "capital": {"2026-02-28": cap(100), "2026-05-31": cap(110), "2026-08-31": cap(110)}}
        bonus = lambda day, f: {"type": "bonus", "factor": f, "status": "Approved", "exDate": day}
        got = quarterly.share_counts(store, {}, {"sharesOutRaw": 1155}, [bonus("2026-04-01", 1.1), bonus("2026-12-01", 1.05)])
        self.assertEqual([got[q]["value"] for q in ("2026-Q3", "2026-Q4")], [1155, 1155])

    @staticmethod
    def page(*lines):
        """Words with positions, as read from a statement: [(y, [(text, right edge), ...]), ...]."""
        return [[[text, right - 5, right, y] for y, words in lines for text, right in words]]

    def test_figures_belong_to_the_date_above_them(self):
        head = (90, [("01/07/2025-30/09/2025", 300), ("01/07/2026-30/09/2026", 200)])
        tabs = quarterly.tables(self.page(head, (80, [("Revenue", 50), ("20", 300), ("10", 200)])))
        self.assertEqual(quarterly.line_of(tabs, "revenue")[0], {"2026-Q3": 10, "2025-Q3": 20})
        # one figure missing: the other still belongs to its own date
        tabs = quarterly.tables(self.page(head, (80, [("Revenue", 50), ("(20)", 300)])))
        self.assertEqual(quarterly.line_of(tabs, "revenue")[0], {"2025-Q3": -20})

    def test_header_on_two_lines_and_table_over_two_pages(self):
        one = self.page((90, [("-01/07/2026", 200), ("-01/01/2026", 300)]), (85, [("30/09/2026", 200), ("30/09/2026", 300)]))
        two = self.page((90, [("Revenue", 50), ("10", 200), ("30", 300)]))
        self.assertEqual(quarterly.line_of(quarterly.tables(one + two), "revenue")[0], {"2026-Q3": 10, "2026-9M": 30})

    def test_parent_company_columns_are_skipped(self):
        d = "01/07/2026-30/09/2026"
        lines = [(95, [("Consolidated", 200), ("Standalone", 300)]), (90, [(d, 200), (d, 300)]), (80, [("Revenue", 50), ("10", 200), ("1", 300)])]
        self.assertEqual(quarterly.line_of(quarterly.tables(self.page(*lines)), "revenue")[0], {"2026-Q3": 10})
        lines[2] = (80, [("Revenue", 50), ("1", 300)])
        self.assertIsNone(quarterly.line_of(quarterly.tables(self.page(*lines)), "revenue"))  # a missing group figure is never guessed

    def test_header_dates_with_a_title_between_them(self):
        lines = [(90, [("-01/07/2026", 200), ("-01/01/2026", 300)]), (86, [("Statement of comprehensive income", 100)]), (82, [("30/09/2026", 200), ("30/09/2026", 300)]), (70, [("Insurance revenue", 60), ("10", 200), ("30", 300)])]
        own = quarterly.LAYOUTS["insurance"]["lines"]["revenue"]
        self.assertEqual(quarterly.line_of(quarterly.tables(self.page(*lines)), "revenue", own)[0], {"2026-Q3": 10, "2026-9M": 30})

    def test_policyholders_money_is_left_out(self):
        lines = [(90, [("01/01/2026-30/09/2026", 80)]), (80, [("Takaful", 330), ("Institution", 361), ("Family", 390), ("General", 431), ("Total", 494)]),
                 (70, [("Net cash flows from (used in) operating activities", 200), ("5", 365), ("70", 400), ("75", 512)]),
                 (60, [("Issued capital", 60), ("9", 400), ("9", 512)])]
        tabs = quarterly.takaful_tables(self.page(*lines))
        self.assertEqual(quarterly.line_of(tabs, "cfo")[0], {"2026-9M": 5})
        self.assertIsNone(quarterly.line_of(tabs, "capital"))  # only the policyholders have a figure

    def test_layout_decides_the_rows(self):
        filed = {m: {p: {"first": {"v": v * k, "filing": p, "line": m, "page": 1, "pdf": "x.pdf"}} for p, v in {"2025-Q1": 1, "2025-H1": 3, "2025-9M": 6, "2025-FY": 10}.items()}
                 for m, k in (("revenue", 100), ("netProfit", 10), ("attributable", 10), ("cfo", 1))}
        store = lambda layout: {"filed": filed, "files": {"2025-FY": {"unit": 1}}, "layout": layout}
        rows = quarterly.build(store({"noEbitda": "No line"}), {}, False)["rows"]
        self.assertNotIn("ebitda", rows)
        # filings with year-to-date totals only: Q2 to Q4 are subtracted
        self.assertEqual([rows["revenue"][f"2025-Q{n}"]["v"] for n in (1, 2, 3, 4)], [100, 200, 300, 400])
        self.assertEqual(rows["netMargin"]["2025-Q4"]["v"], 10)
        self.assertEqual(quarterly.build(store({"noEbitda": "x", "noMargin": "Mixed"}), {}, False)["rows"]["netMargin"]["2025-Q4"], {"v": None, "reason": "Mixed"})
        tickers = [t for x in quarterly.LAYOUTS.values() for t in x["tickers"]]
        self.assertEqual(len(tickers), len(set(tickers)))
        self.assertIsNone(quarterly.layout_of("BKMB"))

    def test_quarters_that_contradict_the_filed_total_are_not_shown(self):
        x = lambda v: {"first": {"v": v, "line": "Revenue", "page": 1, "pdf": "x", "filing": "2025-Q2"}}
        make = lambda q1: quarterly.Builder({"files": {"2025-Q2": {"unit": 1}}, "filed": {"revenue": {"2025-Q1": x(q1), "2025-Q2": x(100), "2025-H1": x(200)}}}, {})
        self.assertEqual(make(103).options("revenue", "2025-Q1")[0]["v"], 103)  # within 5%: shown, with a note
        self.assertEqual(make(150).options("revenue", "2025-Q1"), [])
        self.assertIn("OMR 50", make(150).missing("revenue", "2025-Q2"))
        self.assertEqual([m[:3] for m in quarterly.mismatches(make(103), [])], [("revenue", "2025-H1", 3)])

    def test_share_counts_follow_the_share_capital(self):
        day = lambda v: {"v": v, "filing": "2026-Q3", "page": 1}
        store = {"filed": {"revenue": {f"2026-Q{n}": {} for n in (1, 2, 3)}}, "capital": {"2025-12-31": day(100), "2026-03-31": day(110), "2026-06-30": day(110), "2026-09-30": day(110)}}
        bonus = [{"type": "bonus", "status": "Paid", "factor": 1.1, "exDate": "2026-03-10"}]
        count = lambda notes, actions: {q: s["value"] for q, s in quarterly.share_counts(store, notes, {"sharesOutRaw": 1100}, actions).items() if q > "2026"}
        self.assertEqual(count({}, bonus), {"2026-Q1": 1100, "2026-Q2": 1100, "2026-Q3": 1100})
        self.assertEqual(count({}, []), {"2026-Q1": None, "2026-Q2": 1100, "2026-Q3": 1100})  # new shares for cash: no average is guessed
        # Shares issued after the latest balance sheet belong to no quarter yet
        rights = [{"type": "rights", "status": "Completed", "effectiveDate": "2026-11-30"}]
        self.assertEqual(set(count({}, bonus + rights).values()), {None})
        self.assertEqual(count({"issued": {"value": 900, "why": "x"}}, bonus + rights)["2026-Q3"], 900)
        bonds = {"bonds": {"2026-Q2": {"interest": 7, "basis": "x", "filing": "2026-Q2", "page": 2}}}
        got = quarterly.share_counts(store, bonds, {"sharesOutRaw": 1100}, bonus)
        self.assertEqual((got["2026-Q2"]["bondInterest"], got["2026-Q3"]["value"]), (7, None))

    def test_unavailable_quarter_has_a_reason_for_every_cell(self):
        filed = {m: {p: {"first": {"v": v * k, "filing": p, "line": m, "page": 1, "pdf": "x.pdf"}} for p, v in
                     {"2025-Q1": 100, "2025-Q2": 100, "2025-H1": 300, "2025-Q3": 100, "2025-9M": 400, "2025-FY": 500}.items()}
                 for m, k in (("revenue", 10), ("opProfit", 1), ("da", 1), ("netProfit", 1), ("attributable", 1), ("cfo", 1))}
        store = {"filed": filed, "files": {"2025-FY": {"unit": 1}}}
        rows = quarterly.build(store, {}, False)["rows"]
        self.assertIsNone(rows["netProfit"]["2025-Q2"]["v"])  # 100 + 100 is far from the filed 300
        self.assertEqual(rows["netProfit"]["2025-Q4"]["v"], 100)
        for metric in ("revenue", "ebitda", "netProfit", "attributable"):
            for q, cell in rows[metric].items():
                for change in ("qoq", "yoy"):
                    self.assertTrue(cell[change]["pct"] is not None or cell[change]["reason"], f"{metric} {q} {change}")
        self.assertIn("differ from the filed", rows["netMargin"]["2025-Q2"]["reason"])

    def test_later_comparative_that_misses_its_own_total_is_set_aside(self):
        for period, first, later in (("2025-Q1", 100, 100), ("2025-Q2", 100, 140), ("2025-H1", 200, 200)):
            for slot, v in (("first", first), ("later", later)):
                self.metric[period][slot]["v"] = v
        b = self.builder({"changes": [], "shares": {}})
        self.assertEqual(b.options("revenue", "2025-Q2")[0]["v"], 100)
        self.assertNotIn(("revenue", "2025-Q2"), b.contradicted)
        self.metric["2025-H1"]["later"]["v"] = 240  # a real restatement: the new total fits the new quarter
        self.assertEqual(self.builder({"changes": [], "shares": {}}).options("revenue", "2025-Q2")[0]["v"], 140)

    def test_first_quarter_without_its_own_filing(self):
        del self.metric["2025-Q1"]
        x = self.builder().options("revenue", "2025-Q1")[0]
        self.assertEqual((x["v"], x["basis"], [p["period"] for p in x["parts"]]), (110, "Calculated", ["2025-H1", "2025-Q2"]))

    def test_eps_deducts_bond_interest(self):
        b = self.builder({"shares": {"2025-Q4": {"value": 100, "bondInterest": 20, "basis": "x", "filing": "2025-FY", "page": 1}}})
        self.assertEqual(quarterly.eps(b, "2025-Q4", {"v": 120, "restated": False})["v"], 1.0)
        self.assertIsNone(quarterly.eps(b, "2025-Q3", {"v": 120, "restated": False})["v"])

    def test_published_quarters_pass_and_errors_are_caught(self):
        notes, actions = quarterly.load_notes(), quarterly.load_actions()
        with open(os.path.join(ROOT, "data", "quarterly_list.json"), encoding="utf-8") as f:
            tickers = json.load(f)
        self.assertGreaterEqual(len(tickers), 60)
        for t in tickers:
            store, company = load(f"quarterly/{t}"), load(t)
            check = lambda s: quarterly.check(s, notes.get(t, {}), company, actions.get(t, []))
            self.assertEqual(check(store), [])
            broken = copy.deepcopy(store)
            cell = broken["rows"]["netProfit"][store["quarters"][0]]
            cell["v"] = (cell["v"] or 0) + 5000
            self.assertTrue(check(broken))
            if "2025-FY" not in store["filed"]["netProfit"]:
                continue  # OMIF listed in 2026
            broken = copy.deepcopy(store)
            for version in broken["filed"]["netProfit"]["2025-FY"].values():
                version["v"] += 5e6
            self.assertTrue(any("company page" in f[2] for f in check(broken)))

    def test_share_count_that_disagrees_with_the_printed_eps_is_caught(self):
        t = "RCCI"
        store, company, actions = load(f"quarterly/{t}"), load(t), quarterly.load_actions()[t]
        notes = copy.deepcopy(quarterly.load_notes()[t])
        notes["issued"]["value"] *= 2
        store["shares"] = quarterly.share_counts(store, notes, company, actions)
        store.update(quarterly.build(store, notes, store["bank"]))
        self.assertTrue(any("printed in the filings" in f[2] for f in quarterly.check(store, notes, company, actions)))


class MarketHome(unittest.TestCase):
    def setUp(self):
        self.companies, self.details = [], {}
        self.add("UP", 1.10, 1.00, 5000)
        self.add("DOWN", 0.90, 1.00, 4000, sector="B")
        self.add("SMALL", 2.00, 1.00, 999)
        self.add("PREF", 2.00, 1.00, 9000, kind="preference")
        self.add("DORM", 2.00, 1.00, 9000, dormant=True)
        self.add("OLD", 2.00, 1.00, 9000, day="2026-12-23", sector="B")
        self.add("ZERO", 2.00, 1.00, 0, volume=0)

    def add(self, tk, price, prev, turnover, kind="ordinary", dormant=False, day="2026-12-24", sector="A", volume=10):
        pct = round((price / prev - 1) * 100, 2)
        self.companies.append({"ticker": tk, "name": tk, "securityType": kind, "price": price, "dayChangePct": pct, "marketCapOmr": price * 1000, "sectorGroup": sector})
        self.details[tk] = {"dormant": dormant, "priceDate": day, "turnoverOmr": turnover, "volumeRaw": volume, "prevClose": prev, "high52w": 1.10, "low52w": 0.90}

    def post(self, url, payload, *a, **k):
        if url.endswith("MarketToday"):
            return {"d": [{"StatusEn": "Closed", "MSX30": "1,010.000", "ChangeValue": "10.000", "Change": "1.000", "Turnover": "10,000.0", "Volume": "20", "Trades": "3"}]}
        if url.endswith("MarketTodayDateTime"):
            return {"d": [{"AsOnDateEn": "Dec 24, 2026", "AsOnTimeEn": "03:00 PM"}]}
        n = [c["ticker"] for c in self.companies].index(payload["Symbol"]) * 10
        return {"d": [{"NewsID": str(n + i), "TitleEn": "Notice", "DateTime": f"Dec {20 + i}, 2026 08:00 AM"} for i in range(4)]}

    def run_refresh(self, post, stored=None):
        """Returns what refresh() would write, using a temporary file."""
        import tempfile
        from unittest import mock
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "market.json")
            if stored:
                market.save(stored, path)
            real_load, real_save = market.load, market.save
            with mock.patch.object(market, "load", lambda p=path: real_load(p)), mock.patch.object(market, "save", lambda m, p=path: real_save(m, p)), \
                    mock.patch.object(market.time, "sleep"), mock.patch("builtins.print"):
                market.refresh(self.companies, self.details, post, "now")
            return real_load(path) if os.path.exists(path) else None

    def test_excludes_dormant_preference_untraded_and_small(self):
        m = market.compute(self.companies, self.details)
        self.assertEqual([[r["ticker"] for r in m[k]] for k in ("gainers", "losers", "mostTraded", "highs", "lows")],
                         [["UP"], ["DOWN"], ["UP", "DOWN", "SMALL"], ["UP", "SMALL"], ["DOWN"]])
        self.assertEqual((m["date"], m["traded"], m["eligible"]), ("2026-12-24", 3, 2))

    def test_sectors_are_weighted_and_untraded_shares_are_unchanged(self):
        b = next(x for x in market.compute(self.companies, self.details)["sectors"] if x["name"] == "B")
        self.assertEqual((b["changePct"], b["companies"], b["traded"]), (round((2900 / 3000 - 1) * 100, 2), 2, 1))

    def test_full_refresh_passes_its_own_check(self):
        m = self.run_refresh(self.post)
        self.assertEqual((m["index"]["level"], len(m["disclosures"]), m["disclosures"][0]["time"]), (1010.0, 10, "2026-12-23 08:00"))
        self.assertEqual(market.check(m, self.companies, self.details), [])

    def test_failure_keeps_the_last_good_version_marked_delayed(self):
        def down(*a, **k):
            raise OSError("down")
        good = self.run_refresh(self.post)
        self.assertEqual(self.run_refresh(down, good), good)  # same prices: still current
        self.add("NEW", 1.0, 0.5, 8000)
        m = self.run_refresh(down, good)
        self.assertTrue(m["delayed"] and m["delayedReason"])
        self.assertEqual(m["gainers"], good["gainers"])
        self.assertEqual(market.check(m, self.companies, self.details), [])
        self.assertNotIn("delayed", self.run_refresh(self.post, m))

    def test_check_finds_wrong_figures(self):
        good = self.run_refresh(self.post)
        for change in (lambda m: m["gainers"][0].update(changePct=99), lambda m: m["index"].update(changePct=5.0), lambda m: m["index"].update(date="2026-12-23"),
                       lambda m: m["disclosures"].pop(), lambda m: m["sectors"][0].update(changePct=7), lambda m: m.update(delayed=True)):
            m = copy.deepcopy(good)
            change(m)
            self.assertTrue(market.check(m, self.companies, self.details))


class StatementCorrections(unittest.TestCase):
    URL = "https://www.msx.om/a.zip"

    def setUp(self):
        cur = lambda key, *v: {"key": key, "fmt": "currency", "values": dict(zip(("FY2024", "FY2025"), v)), "sources": {}}
        self.d = {"ticker": "AAA", "marketCapOmr": 5000000, "valuation": [{"label": "Revenue (FY2025)", "value": "OMR 9", "sub": "YoY Growth: +9.0%"}, {"label": "Return on Equity (FY2025)", "value": "5.0%", "sub": "Book Value/Sh: OMR 0.900"}],
                  "debtProfile": {"kpis": {}, "bonds": [], "periodHistory": []},
                  "statements": {"template": "corporate", "periods": [{"key": "FY2024", "label": "FY2024"}, {"key": "FY2025", "label": "FY2025"}], "periodSources": {p: {"url": self.URL} for p in ("FY2024", "FY2025")},
                                 "incomeStatement": [cur("revenue", 1000000, 9), cur("opProfit", 200000, 300000), cur("netProfit", 100000, 150000)],
                                 "balanceSheet": [cur("cash", 50000, 60000), cur("borrowingsC", 100000, 200000), cur("borrowingsNC", 300000, 400000), cur("leaseC", None, 10000), cur("leaseNC", None, 20000), cur("debt", 400000, 600000), cur("netDebt", 350000, 540000),
                                                  cur("assets", 2000000, 2100000), cur("liabilities", 900000, 900000), cur("equity", 1100000, 1200000), cur("totalEquity", 1100000, 1200000), {"key": "nav", "fmt": "num3", "values": {"FY2024": 1.1, "FY2025": 1.2}, "sources": {}}],
                                 "cashFlow": [], "keyStats": [{"key": "revGrowth", "values": {}}, {"key": "netMargin", "values": {}}]}}
        self.store = {"companies": {"AAA": {"FY2025": {"url": self.URL, "figures": {"incomeStatement.revenue": {"value": 1500000, "was": 9, "pdf": "3.pdf", "page": 1, "line": "Revenue"}}}}}}

    def values(self, section, key):
        return next(r for r in self.d["statements"][section] if r["key"] == key)["values"]

    def apply(self):
        fixes.apply(self.d, self.store)
        fixes.update_cards(self.d, self.store)
        self.d["evNumeric"], (self.d["netDebtNumeric"], self.d["minorityInterestNumeric"]) = 1, calc.net_debt_and_minority(self.d, 5000000)
        self.sc = {}
        fixes.update_screener(self.sc, self.d)
        return fixes.check(self.store, {"AAA": self.d}, {"AAA": self.sc})

    def test_corrected_figure_reaches_ratios_cards_and_screener(self):
        self.assertEqual(self.apply(), [])
        self.assertEqual(self.values("incomeStatement", "revenue")["FY2025"], 1500000)
        self.assertEqual((self.values("keyStats", "revGrowth")["FY2025"], self.values("keyStats", "netMargin")["FY2025"]), (50.0, 10.0))
        self.assertEqual((self.d["valuation"][0]["value"], self.d["valuation"][0]["sub"]), ("OMR 1.50M", "YoY Growth: +50.0%"))
        self.assertIn("OMR 1.200", self.d["valuation"][1]["sub"])
        self.assertEqual((self.sc["revenueOmr"], self.sc["revGrowthPct"]), (1500000, 50.0))

    def test_debt_includes_leases(self):
        self.apply()
        self.assertEqual((self.values("balanceSheet", "debt")["FY2025"], self.values("balanceSheet", "netDebt")["FY2025"]), (630000, 570000))
        last = self.d["debtProfile"]["periodHistory"][-1]
        self.assertEqual((last["shortTerm"], last["longTerm"], last["leases"], last["totalDebt"]), (200000, 400000, 30000, 630000))
        self.assertEqual(calc.net_debt_and_minority(self.d, 5000000), (570000, 0.0))

    def test_applying_twice_changes_nothing(self):
        self.apply()
        once = copy.deepcopy(self.d)
        self.apply()
        self.assertEqual(self.d, once)

    def test_missing_figure_has_a_reason(self):
        self.store["companies"]["AAA"]["FY2025"]["figures"]["balanceSheet.cash"] = {"value": None, "was": 60000, "why": "Not filed", "pdf": "2.pdf"}
        self.assertEqual(self.apply(), [])
        row = next(r for r in self.d["statements"]["balanceSheet"] if r["key"] == "cash")
        self.assertEqual((row["values"]["FY2025"], row["sources"]["FY2025"]["f"]), (None, "Not filed"))

    def test_new_filing_must_be_checked(self):
        self.apply()
        self.d["statements"]["periodSources"]["FY2025"]["url"] = "https://www.msx.om/new.zip"
        self.assertTrue(any("no longer used" in x[1] for x in fixes.check(self.store, {"AAA": self.d}, {"AAA": self.sc})))

    def test_check_finds_wrong_figures(self):
        self.apply()
        good = copy.deepcopy(self.d)
        for section, key, wrong in (("incomeStatement", "revenue", 9), ("incomeStatement", "opProfit", 5), ("balanceSheet", "assets", 3000000), ("balanceSheet", "debt", 600000), ("balanceSheet", "netDebt", 1), ("balanceSheet", "cash", 9000000), ("balanceSheet", "nav", 0.5), ("keyStats", "netMargin", 44)):
            self.d = copy.deepcopy(good)
            self.values(section, key)["FY2025"] = wrong
            self.assertTrue(fixes.check(self.store, {"AAA": self.d}, {"AAA": self.sc}), key)
        self.assertTrue(fixes.check(self.store, {"AAA": good}, {"AAA": {**self.sc, "revenueOmr": 1}}))

    def test_insurance_service_result_is_after_reinsurance(self):
        lines = ["Insurance service result from insurance contracts issued 900 800", "Insurance service result before reinsurance contracts held 900 800", "Insurance service result 100 90"]
        self.assertEqual([x for x in lines if any(re.search(rx, x, re.I) for rx in sync.IS_PATTERNS["insuranceServiceResult"])], lines[2:])
        self.apply()
        rows = self.d["statements"]["incomeStatement"]
        rows += [{"key": k, "fmt": "currency", "values": {"FY2025": v}, "sources": {}} for k, v in (("insuranceServiceExp", 600000), ("insuranceServiceResult", 900000))]
        problem = lambda: [x for x in fixes.statement_problems(self.d, self.store) if "before reinsurance" in x]
        self.assertTrue(problem())
        rows[-1]["values"]["FY2025"] = 100000
        self.assertEqual(problem(), [])

    def test_minority_interest_leaves_out_perpetual_bonds(self):
        sheet = lambda **v: {"statements": {"periods": [{"key": "FY2025"}], "balanceSheet": [{"key": k, "values": {"FY2025": x}} for k, x in v.items()]}}
        self.assertEqual(calc.net_debt_and_minority(sheet(debt=None, cash=5, totalEquity=300, equity=200, tier1Securities=100), 100), (-5.0, 0.0))  # bonds only
        self.assertEqual(calc.net_debt_and_minority(sheet(debt=9, cash=5, totalEquity=300, equity=200, tier1Securities=40), 100), (4, 60))
        self.assertEqual(calc.net_debt_and_minority(sheet(debt=9, cash=5, totalEquity=300, equity=270, tier1Securities=100), 100), (4, 30))  # bonds inside shareholders' equity


class AuditedYears(unittest.TestCase):
    URL = "https://www.msx.om/MSMDOCS/FinancialReports/AAA_2026_Yearly%20%28Audited%29_e.zip"

    def page(self, last_url="https://www.msx.om/AAA_2026_Q2.zip"):
        row = lambda key, *v: {"key": key, "label": key, "fmt": "currency", "style": "normal", "values": dict(zip(("FY2024", "FY2025", "Q26_CUR"), v)), "sources": {}}
        return {"ticker": "AAA", "valuation": [{"label": "P/E Ratio (FY2025)", "value": "1.00x", "sub": "EPS: OMR 0.010"}, {"label": "Net Profit (FY2025)", "value": "OMR 1", "sub": ""}],
                "statements": {"periods": [{"key": "FY2024", "label": "FY2024"}, {"key": "FY2025", "label": "FY2025"}, {"key": "Q26_CUR", "label": "H1 2026", "isYtd": True}],
                               "periodSources": {"FY2025": {"url": "https://www.msx.om/AAA_2025_Yearly.zip"}, "Q26_CUR": {"url": last_url}},
                               "incomeStatement": [row("netProfit", 1, 2, 3), row("eps", 0.01, 0.02, 0.03)], "balanceSheet": [], "cashFlow": [], "keyStats": []}}

    def store(self, **more):
        rows = {"incomeStatement": {"netProfit": {"value": 9, "source": {"t": "pdf"}}, "eps": {"value": 0.09, "source": {"t": "pdf"}}}}
        return {"companies": {"AAA": {"years": {"FY2026": {"url": self.URL, "filingType": "FY2026-Annual", "rows": rows}}, **more}}}

    def test_newest_year_goes_before_the_part_year(self):
        d, store = self.page(), self.store(interim={"label": "H1 FY2027", "fiscalYear": "FY2027"})
        years.apply(d, store)
        self.assertEqual([p["label"] for p in d["statements"]["periods"]], ["FY2024", "FY2025", "FY2026", "H1 FY2027"])
        self.assertEqual([c["label"] for c in d["valuation"]], ["P/E Ratio (FY2026)", "Net Profit (FY2026)"])
        self.assertEqual(d["valuation"][0]["sub"], "EPS: OMR 0.090")
        self.assertEqual(years.fiscal_year(d, "Q26_CUR"), "FY2027")  # a dividend for FY2026 is not one for the half year after it
        once = copy.deepcopy(d)
        years.apply(d, store)
        self.assertEqual(d, once)

    def test_annual_report_is_not_a_part_year(self):
        d = self.page(self.URL)
        self.assertTrue(any("comes from an annual report" in x[1] for x in years.check({"companies": {}}, {"AAA": d})))
        years.apply(d, self.store())
        self.assertEqual([p["key"] for p in d["statements"]["periods"]], ["FY2024", "FY2025", "FY2026"])
        self.assertNotIn("Q26_CUR", d["statements"]["incomeStatement"][0]["values"])
        self.assertEqual(years.check(self.store(), {"AAA": d}), [])

    def test_page_older_than_a_known_audited_filing_is_stopped(self):
        d = self.page()
        self.assertTrue(years.check({"companies": {}}, {"AAA": d}, {"AAA": {"files": {"2026-FY": {}}}}))
        self.assertEqual(years.check({"companies": {}}, {"AAA": d}, {"AAA": {"files": {"2025-FY": {}, "2026-Q2": {}}}}), [])

    def test_order_follows_the_newest_audited_year(self):
        d = self.page()
        self.assertEqual(years.order(d, ("FY2025", "Q26_CUR", "FY2024")), ("FY2025", "Q26_CUR", "FY2024"))
        years.apply(d, self.store())
        self.assertEqual(years.order(d, ("FY2025", "Q26_CUR", "FY2024")), ("FY2026", "Q26_CUR", "FY2025"))

    def test_figures_must_stand_under_the_right_date(self):
        rows = [("incometaxespaidrefundclassifiedasoperating", {"2025-03-31": -5.0}, 1)]
        line = "Income taxes paid (refund), classified as operating activities"
        self.assertEqual(years.under_date(rows, line, "2026-03-31"), [])
        self.assertEqual(years.under_date(rows, line, "2025-03-31"), [-5.0])


class OrdinaryShareholderFigures(unittest.TestCase):
    """EPS after interest on perpetual bonds, price to book with negative equity, and the parts of Enterprise Value."""
    STORE = {"perpetual": {}, "preference": {"TEST": "PREF"}}
    PREF = {"ticker": "PREF", "price": 0.5, "sharesOutRaw": 100, "msxUrl": "u", "series": {"prices": [0.4, 0.5], "fullDates": ["2026-01-01", "2026-02-01"]}}

    def company(self):
        return {"ticker": "TEST", "marketCapOmr": 1000.0, "netDebtNumeric": 200.0, "minorityInterestNumeric": 30.0, "evNumeric": 1330.0,
                "statements": {"periods": [{"key": "FY2025"}, {"key": "Q26_CUR", "isYtd": True}], "periodSources": {"Q26_CUR": {"url": "new"}},
                               "balanceSheet": [{"key": "tier1Securities", "values": {"FY2025": 70.0, "Q26_CUR": 50.0}}]}}

    def test_enterprise_value_holds_bonds_and_preference_shares(self):
        d = self.company()
        bonds, preferred, parts = calc.senior_claims(d, self.STORE, self.PREF)
        self.assertEqual((bonds, preferred, parts["perpetual"]["period"], parts["preference"]["date"]), (50.0, 50.0, "Q26_CUR", "2026-02-01"))
        d["seniorClaims"] = parts
        self.assertEqual(calc.check_senior_claims(d, self.STORE, self.PREF), [])
        d["evNumeric"] = 1230.0  # the old Enterprise Value, without them
        self.assertTrue(any("add up" in x for x in calc.check_senior_claims(d, self.STORE, self.PREF)))

    def test_a_new_preference_price_must_reach_enterprise_value(self):
        d = self.company()
        d["seniorClaims"] = calc.senior_claims(d, self.STORE, self.PREF)[2]
        self.assertTrue(calc.check_senior_claims(d, self.STORE, {**self.PREF, "price": 0.6}))

    def test_bonds_entered_by_hand_belong_to_their_filing(self):
        entry = {"value": 60, "period": "Q26_CUR", "line": "x", "pdf": "a.pdf", "page": 1, "url": "old"}
        d, store = self.company(), {"perpetual": {"TEST": entry}, "preference": {}}
        d["evNumeric"], d["seniorClaims"] = 1290.0, calc.senior_claims(d, store)[2]
        self.assertTrue(any("new filing" in x for x in calc.check_senior_claims(d, store)))
        entry["url"] = "new"
        d["seniorClaims"] = calc.senior_claims(d, store)[2]
        self.assertEqual(calc.check_senior_claims(d, store), [])

    def test_no_price_to_book_with_negative_equity(self):
        d = {"statements": {"periods": [{"key": "FY2025"}, {"key": "Q26_CUR"}], "balanceSheet": [{"key": "nav", "values": {"FY2025": 0.003, "Q26_CUR": -0.005}}]},
             "valuation": [{"label": "EV / EBITDA (FY2025)", "value": "N/A", "sub": "P/B: 7.00x"}]}
        self.assertTrue(calc.check_negative_book(d, {"pb": 7.0}))
        d["valuation"][0]["sub"] = "P/B: Not meaningful"
        self.assertEqual(calc.check_negative_book(d, {"pb": None}), [])

    def test_eps_that_keeps_bond_interest_is_found(self):
        entry = {"profit": 1000, "deduct": {"value": 400}}
        d = {"sharesOutRaw": 1000, "statements": {"incomeStatement": [{"key": "eps", "values": {"FY2025": 1.0}, "sources": {}}]}}
        self.assertTrue(roe.interest_left_in(d, entry, "FY2025"))
        d["statements"]["incomeStatement"][0]["values"]["FY2025"] = 0.6
        self.assertFalse(roe.interest_left_in(d, entry, "FY2025"))
        # fewer shares at the time make a correct EPS look too high until the note's average is used
        d["statements"]["incomeStatement"][0]["values"]["FY2025"] = 1.2
        self.assertTrue(roe.interest_left_in(d, entry, "FY2025"))
        self.assertFalse(roe.interest_left_in(d, {**entry, "avgShares": 500}, "FY2025"))

    def test_calculated_eps_is_adjusted_for_later_bonus_shares(self):
        src = {"t": "calc", "corrected": True, "pdf": "6_TEST_Notes_14032026_50.pdf"}
        self.assertEqual(ca.basis_day({}, "eps", "FY2025", src, None), "2026-03-14")
        self.assertIsNone(ca.basis_day({}, "eps", "FY2025", {"t": "calc"}, None))

    def test_page_data_after_the_correction(self):
        store = ca.load_store()["epsCorrections"]
        for tk in ("NFCI", "TFCI", "TAOI"):
            held = load("shareholder_profit")["companies"][tk]
            for p, c in store[tk].items():
                entry = held[p]
                self.assertAlmostEqual(c["value"] / ((entry["profit"] - entry["deduct"]["value"]) / load(tk)["sharesOutRaw"]), 1, delta=0.1, msg=f"{tk} {p}")


class PayoutRatio(unittest.TestCase):
    """Dividend per share over basic EPS, both for ordinary shareholders."""

    def company(self, eps, dps, profit=1000.0, shares=1000, src=None):
        inc = [{"key": "eps", "values": {"FY2025": eps}, "sources": {"FY2025": src or {}}}, {"key": "dps", "values": {"FY2025": dps}}, {"key": "netProfit", "values": {"FY2025": profit}}]
        return {"ticker": "TEST", "sharesOutRaw": shares, "statements": {"periods": [{"key": "FY2025"}], "periodSources": {"FY2025": {"url": "u"}}, "incomeStatement": inc,
                "balanceSheet": [], "keyStats": [{"key": "payout", "values": {}}]}}

    def payout(self, d, entry=None, noted=None):
        return payout_ratio.payout_for(d, {"key": "FY2025"}, entry, noted)

    def test_rounded_eps_is_replaced_by_the_exact_figure(self):
        value, src = self.payout(self.company(0.003, 0.0016, profit=2.7))  # 0.0027 is printed as 0.003
        self.assertEqual((value, src["payout"]["exact"]), (59.3, True))

    def test_other_share_count_uses_the_filed_eps(self):
        value, src = self.payout(self.company(0.034, 0.02, profit=26.9))  # 0.0269 on today's higher share count
        self.assertEqual((value, src["payout"]["exact"]), (58.8, False))

    def test_minorities_and_bond_interest_are_left_out(self):
        entry = {"profit": 600.0, "deduct": {"value": 100.0}}
        self.assertEqual(self.payout(self.company(0.5, 0.25), entry)[0], 50.0)
        self.assertEqual(payout_ratio.ordinary_profit(self.company(0.5, 0.25), {"reason": "x"}, "FY2025"), None)

    def test_adjusted_eps_is_compared_with_its_filed_figure(self):
        d = self.company(0.0122, 0.0066, profit=12.2, src={"adj": {"filed": 0.13, "factor": 10.682}})
        self.assertTrue(self.payout(d)[1]["payout"]["exact"])

    def test_share_count_from_the_note(self):
        noted = {"shares": 1000, "url": "u", "line": "l", "pdf": "p", "page": 1, "why": "rounded up"}
        d = self.company(0.002, 0.00416, profit=1.26)
        self.assertEqual(self.payout(d, None, noted)[0], 330.2)
        self.assertEqual(self.payout(d, None, {**noted, "url": "older filing"})[0], 208.0)

    def test_missing_ratios_have_a_reason(self):
        for eps, dps, word in ((0.01, None, "No dividend"), (-0.01, 0.01, "Loss"), (None, 0.01, "not available")):
            value, src = self.payout(self.company(eps, dps))
            self.assertIsNone(value)
            self.assertIn(word, src["f"])

    def test_check_finds_an_old_ratio(self):
        d, store = self.company(0.5, 0.25), {"companies": {}}
        payout_ratio.apply(d, store)
        self.assertEqual(payout_ratio.check(store, {"TEST": d}), [])
        d["statements"]["keyStats"][0]["values"]["FY2025"] = 25.0
        self.assertTrue(payout_ratio.check(store, {"TEST": d}))

    def test_companies_paying_out_their_preference_dividends_match_the_cash_paid(self):
        """The dividend for a year, as a share of profit, is what the next year's cash flow statement shows."""
        for tk in ("OOMS", "SOMS"):
            d, get = load(tk), lambda s, k, p: ca.row(d, s, k)["values"][p]
            for y in (2022, 2023, 2024):
                paid = abs(get("cashFlow", "divPaid", f"FY{y + 1}")) / get("incomeStatement", "netProfit", f"FY{y}") * 100
                self.assertAlmostEqual(get("keyStats", "payout", f"FY{y}"), paid, delta=1.5, msg=f"{tk} FY{y}")


class SmallFixes(unittest.TestCase):
    def test_net_profit_includes_discontinued_operations(self):
        import re
        lines = ["Profit (loss) from continuing operations  8,662,811  7,398,983", "Net Profit / (Loss) for the period  7,606,803  6,614,983"]
        first = next(line for rx in sync.IS_PATTERNS["netProfit"] for line in lines if re.search(rx, line, re.I))
        self.assertEqual(first, lines[1])

    def test_cash_paid_is_a_dividend_only_for_confirmed_years(self):
        d = {"ticker": "AAA", "sharesOutRaw": 1000}
        self.assertIsNone(ca.dividend_for_period(d, "FY2024", [], -50)[0])
        self.assertEqual(ca.dividend_for_period(d, "FY2024", [], -50, ["FY2024"])[0], 0.05)

    def test_last_volume_bar_is_the_whole_day(self):
        d = {"volumeRaw": 900, "price": 0.5, "series": {"volumes": [10, 5], "prices": [0.4, 0.5]}}
        daily.fix_last_volume(d)
        self.assertEqual(d["series"]["volumes"], [10, 900])
        old = {"volumeRaw": 900, "price": 0.7, "series": {"volumes": [10, 5], "prices": [0.4, 0.5]}}  # the chart has not reached today
        daily.fix_last_volume(old)
        self.assertEqual(old["series"]["volumes"], [10, 5])

    def test_holders_are_valued_at_the_current_price(self):
        d = {"ownership": {"majorInvestors": [{"shares": 1000000, "valueOmr": 1}]}}
        daily.value_holders(d, 0.5)
        self.assertEqual(d["ownership"]["majorInvestors"][0]["valueOmr"], 500000)
        daily.value_holders(d, 0.0)
        self.assertEqual(d["ownership"]["majorInvestors"][0], {"shares": 1000000, "valueOmr": None, "value": "N/A"})


class DebtRatios(unittest.TestCase):
    def page(self, ebitda, cost):
        row = lambda key, v: {"key": key, "fmt": "currency", "values": {"FY2025": v}}
        return {"ticker": "X", "debtProfile": {"bonds": []}, "statements": {"template": "corporate", "periods": [{"key": "FY2025"}],
                "incomeStatement": [row("ebitda", ebitda), row("opProfit", 1000000.0), row("financeCosts", cost)],
                "balanceSheet": [row("borrowingsC", 335481.0), row("debt", 335481.0), row("cash", 1.0)],
                "keyStats": [{"key": "debtToEbitda", "values": {}}, {"key": "intCov", "values": {}}]}}

    def kpis(self, ebitda, cost):
        d = self.page(ebitda, cost)
        fixes.recalculate(d, {}, {})
        once = json.dumps(d)
        fixes.recalculate(d, {}, {})
        self.assertEqual(json.dumps(d), once)
        k, table = d["debtProfile"]["kpis"], {r["key"]: r for r in d["statements"]["keyStats"]}
        self.assertEqual((k["debtToEbitda"], k["interestCoverage"]), (table["debtToEbitda"]["values"]["FY2025"], table["intCov"]["values"]["FY2025"]))
        return k, table

    def test_a_tiny_base_is_not_meaningful_and_never_cut_to_a_limit(self):
        k, table = self.kpis(1187.0, 100.0)
        self.assertEqual((k["debtToEbitda"], k["interestCoverage"]), (None, None))
        self.assertEqual(k["debtToEbitdaNote"], table["debtToEbitda"]["sources"]["FY2025"]["f"])
        self.assertTrue(k["interestCoverageNote"].startswith("Not meaningful"))

    def test_normal_and_negative_figures(self):
        k, _ = self.kpis(335481.0, 100000.0)
        self.assertEqual((k["debtToEbitda"], k["interestCoverage"]), (1.0, 10.0))
        self.assertNotIn("debtToEbitdaNote", k)
        k, table = self.kpis(-5.0, 100000.0)
        self.assertIsNone(k["debtToEbitda"])
        self.assertNotIn("debtToEbitdaNote", k)
        self.assertNotIn("sources", table["debtToEbitda"])


class BankBorrowingTakenOffCash(unittest.TestCase):
    """A filing takes a 300 overdraft off 200 of cash, so it prints cash of -100 and borrowings of 500."""
    URL = "https://www.msx.om/a.zip"

    def store(self, **change):
        e = {"url": self.URL, "value": 300.0, "cash": 200.0, "line": "Bank overdraft", "pdf": "6.pdf", "page": 9, **change}
        return {"companies": {}, "nettedBorrowing": {"X": {"FY2025": e}}}

    def page(self):
        row = lambda key, v: {"key": key, "fmt": "currency", "values": {"FY2025": v}}
        return {"ticker": "X", "debtProfile": {"bonds": []}, "statements": {"template": "corporate", "periods": [{"key": "FY2025"}], "periodSources": {"FY2025": {"url": self.URL}},
                "incomeStatement": [row("ebitda", 400.0)], "keyStats": [{"key": "debtToEbitda", "values": {}}, {"key": "netDebtToEbitda", "values": {}}],
                "balanceSheet": [row("cash", -100.0), row("borrowingsC", 500.0), row("debt", 500.0), row("netDebt", 600.0)]}}

    def test_it_counts_as_debt_and_net_debt_does_not_change(self):
        d, store = self.page(), self.store()
        fixes.recalculate(d, store, {})
        once = json.dumps(d)
        fixes.recalculate(d, store, {})
        self.assertEqual(json.dumps(d), once)
        v = {k: r["values"]["FY2025"] for k, r in fixes.rows(d).items()}
        self.assertEqual((v["cash"], v["borrowingsC"], v["bankNetted"], v["debt"], v["netDebt"]), (-100.0, 500.0, 300.0, 800.0, 600.0))
        k = d["debtProfile"]["kpis"]
        self.assertEqual((k["totalDebtOmr"], k["shortTermOmr"], k["cashOmr"], k["netDebtOmr"], k["debtToEbitda"]), (800.0, 800.0, 200.0, 600.0, 2.0))
        self.assertEqual(fixes.net_debt_and_minority(d, 1000.0)[0], 600.0)
        self.assertEqual(fixes.netted_problems(d, store["nettedBorrowing"]["X"]), [])

    def test_removing_the_entry_restores_the_filed_figures(self):
        d = self.page()
        fixes.recalculate(d, self.store(), {})
        fixes.recalculate(d, {"companies": {}}, {})
        v = {k: r["values"]["FY2025"] for k, r in fixes.rows(d).items()}
        self.assertNotIn("bankNetted", v)
        self.assertEqual((v["debt"], v["netDebt"]), (500.0, 600.0))

    def test_a_new_filing_or_a_wrong_amount_stops_the_publish(self):
        for change in ({"url": "https://www.msx.om/b.zip"}, {"cash": 250.0}, {"page": None}):
            d, store = self.page(), self.store(**change)
            fixes.recalculate(d, store, {})
            self.assertTrue(fixes.netted_problems(d, store["nettedBorrowing"]["X"]), change)

    def test_cash_below_zero_is_rejected_until_it_is_explained(self):
        d = self.page()
        fixes.recalculate(d, {"companies": {}}, {})
        self.assertTrue(any("cash FY2025 is below zero" in x for x in fixes.statement_problems(d, {"companies": {}})))
        fixes.recalculate(d, self.store(), {})
        self.assertFalse(any("below zero" in x for x in fixes.statement_problems(d, self.store())))


class Bonds(unittest.TestCase):
    STORE = {"companies": {"X": {"closed": {"Old": {"status": "Repaid", "date": "March 2026", "note": "n", "url": "https://www.msx.om/a"}},
                                 "changed": {"Kept": {"outstandingOmr": 7}}, "issued": [{"name": "New", "maturityDate": "Perpetual"}]}}}

    def page(self):
        return {"ticker": "X", "debtProfile": {"bonds": [{"name": "Old", "maturityDate": "March 2026", "outstandingOmr": 5},
                                                         {"name": "Kept", "maturityDate": "2026", "outstandingOmr": 6}]}}

    def test_maturity_is_the_last_possible_day(self):
        for text, day in (("Apr 01, 2027", (2027, 4, 1)), ("March 2026", (2026, 3, 31)), ("2026", (2026, 12, 31)), ("2026-10-09", (2026, 10, 9))):
            self.assertEqual(bonds.last_day(text), datetime.date(*day))
        self.assertIsNone(bonds.last_day("Perpetual"))
        self.assertIsNone(bonds.last_day(None))

    def test_closed_bonds_leave_the_list(self):
        d = self.page()
        bonds.apply(d, self.STORE, datetime.date(2026, 12, 31))
        once = json.dumps(d)
        self.assertEqual([(b["name"], b.get("outstandingOmr")) for b in d["debtProfile"]["bonds"]], [("Kept", 7), ("New", None)])
        self.assertEqual([b["closed"]["status"] for b in d["debtProfile"]["pastBonds"]], ["Repaid"])
        bonds.apply(d, self.STORE, datetime.date(2026, 12, 31))
        self.assertEqual(json.dumps(d), once)

    def test_a_bond_that_matures_moves_without_claiming_repayment(self):
        d = self.page()
        bonds.apply(d, self.STORE, datetime.date(2027, 1, 1))
        kept = next(b for b in d["debtProfile"]["pastBonds"] if b["name"] == "Kept")
        self.assertEqual((kept["closed"]["status"], kept["closed"]["note"]), ("Matured", bonds.UNCONFIRMED))

    def test_bonds_a_company_owns_are_not_its_debt(self):
        d = {"ticker": "X", "debtProfile": {"bonds": [{"name": "Owned"}, {"name": "Issued"}]}}
        self.assertTrue(bonds.check({"companies": {}}, {"X": d}, {"X": {"hasBonds": True}}, datetime.date(2026, 1, 1), {"X": ["Owned"]}))
        fixes.drop_owned_bonds(d, {"notOwnDebt": {"X": ["Owned"]}})
        self.assertEqual(d["debtProfile"]["bonds"], [{"name": "Issued"}])

    def test_check_finds_a_matured_bond_in_the_list(self):
        d = {"X": {"debtProfile": {"bonds": [{"name": "B", "maturityDate": "2026-03-09", "outstandingOmr": 1}]}}}
        self.assertTrue(bonds.check({"companies": {}}, d, {"X": {"hasBonds": True}}, datetime.date(2026, 3, 10)))
        self.assertFalse(bonds.check({"companies": {}}, d, {"X": {"hasBonds": True}}, datetime.date(2026, 3, 9)))


if __name__ == "__main__":
    unittest.main()
