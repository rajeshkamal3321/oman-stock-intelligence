# CLAUDE.md — Oman Stock Intelligence

Guidance for coding agents working in this repository.

**Read `docs/ROADMAP.md` first.** It holds the owner's full brief, the phase plan and the current status. Update both files after every phase.

## 1. What This Project Does
**Oman Stock Intelligence** (`https://oman-stock-intelligence.pages.dev`) is a personal, non-commercial, static equity intelligence dashboard covering **113 Muscat Stock Exchange (MSX) listed SAOG companies** in OMR (with an OMR | USD toggle).

Features:
- Landing page with company search and the **market home page** (MSX 30, movers, most traded, 52-week highs and lows, sectors, latest disclosures), and full-page **Screener**
- **Comparison** tab inside Financials (`?compare=BKMB,BKSB` opens it on the first company's page, 2 to 5 companies)
- **IPO Tracker** (`?view=ipos`): offer terms and returns against the offer price for MSX offers listed since January 2022, next to the MSX 30
- Per-company tabs: **Overview** (price, 52W range, returns, KPI cards, chart, disclosures), **Financials** (P&L, Quarterly for the companies in `data/quarterly_list.json`, Balance Sheet, Cash Flow, Debt & Borrowings, Key Stats & Ratios, Comparison), **Dividends & Actions** (dividend chart by financial year, corporate actions list), **Governance & Ownership**, and **Filings & Audit Trail** (includes **Earnings Discussion & Call Recordings** capped at 4 most recent sessions with machine-generated transcripts & Gemma 4 summaries)
- Source inspection modal for financial cells & Overview KPI cards (links to period-specific `msx.om` filings; raw XBRL vs. calculated formula breakdowns)
- Light & Dark mode, 1-page PDF export, CSV/JSON exports (all carrying the short disclaimer), About & Full Disclaimer modal, and `Report an error` mailto link

---

## 2. Folder Structure
```text
.
├── index.html                        # Complete single-file frontend SPA (no third-party CDNs)
├── package.json                      # Build & preview scripts (Tailwind, Chart.js, Lucide, jsPDF, fonts)
├── requirements.txt                  # Python deps for CI (requests, pypdf, etc.)
├── scripts/
│   ├── build.mjs                     # Static bundle builder -> dist/ + strict publish checks
│   ├── shared_calc.py                # Shared formulas: calendar returns, bank cost-to-income, and their checks
│   ├── corporate_actions.py          # Splits, bonus shares and dividends: the only place figures are adjusted
│   ├── quarterly.py                  # Standalone quarters from the filings: the only place they are calculated (run by hand, Mac only)
│   ├── market_home.py                # Builds data/market.json for the home page during the daily refresh
│   ├── return_on_equity.py           # Return on Equity: the only place it is calculated; also reads shareholders' profit from filings (Mac only)
│   ├── statement_corrections.py      # Statement figures read wrongly from a filing, and the totals and ratios built from them
│   ├── annual_years.py               # Audited years the full sync misses (year-ends other than December): the only place they are added
│   ├── bond_updates.py               # Closes repaid, converted and matured bonds and adds new issues
│   ├── payout_ratio.py               # Dividend payout ratio: the only place it is calculated
│   ├── ipo_tracker.py                # IPO returns and their checks: the only place they are calculated
│   ├── daily_price_refresh.py        # Lightweight daily live quote, chart history & ratio refresh
│   ├── run_daily_refresh.sh          # Local Mac wrapper for daily_price_refresh.py
│   ├── apply_enrichment.py           # Copies transcripts & AI enrichment into company JSONs (no full sync)
│   ├── manual_corrections.json       # Section 6 corrections the publish checks require
│   ├── sync_all_msx.py               # Full MSX/MCD/PDF scraper (manual / heavy sync)
│   ├── transcribe_earnings_calls.py  # Zero-credit YouTube captions / faster-whisper transcriber
│   └── summarize_transcripts.py      # Local LM Studio (Gemma 4) + CI extractive summarizer
├── data/
│   ├── index.json                    # Master 113-company index + `screener` block
│   ├── <TICKER>.json                 # Per-company JSON (113 active SAOGs + legacy files)
│   ├── shareholder_profit.json       # Shareholders' profit, perpetual bond interest and ordinary equity behind ROE, by filing
│   ├── senior_claims.json            # Perpetual bonds and preference shares in Enterprise Value that the balance sheet rows do not give
│   ├── statement_corrections.json    # The filed figure for each corrected statement cell, by filing
│   ├── annual_years.json             # Audited years added from the MSX filing (built by annual_years.py)
│   ├── bond_updates.json             # Bonds repaid, converted or issued since the last full sync, by filing
│   ├── sector_figures.json           # Bank capital/bad-loan ratios, finance companies' loan stages and power contract expiries, entered from filings
│   ├── earnings_transcripts.json     # Cached transcripts & summaries keyed by `yt:<id>` or URL
│   └── skipped_transcripts.json      # Log of skipped/unavailable/403/timeout recordings
│   ├── quarterly/<TICKER>.json       # Quarterly results and the filed figures behind them (built, never edited by hand)
│   ├── quarterly_notes.json          # Accounting changes, share counts and mismatches in the filings (entered by hand)
│   ├── market.json                   # Home page figures of the last session (built, never edited by hand)
│   ├── ipos.json                     # IPO offer terms (entered by hand), closes used and results
│   ├── indices.json                  # Official MSX 30 and total return closes since December 2021
│   ├── corporate_actions.json        # Every dividend, bonus, split, rights issue, reduction and merger since 2021
├── .github/workflows/
│   ├── daily-price-refresh.yml       # Scheduled Mon-Thu+Sun 11:45 UTC (15:45 GST) price refresh
│   ├── sync-msx.yml                  # Push/manual deploy (NO schedule; shares concurrency group)
│   ├── transcribe-earnings.yml       # Weekly zero-credit transcription runner
│   └── enrich-ai-profiles.yml        # Optional AI profile enrichment
├── workers/start-refresh/            # Cloudflare Worker that starts the daily refresh on time (deployed by the owner, not by CI)
├── reports/                          # The owner's own PDF reports, linked from the landing page; the build copies only linked ones
├── tests/                            # `npm test`: calculations, publish checks, overview card sources
├── docs/ROADMAP.md                   # Owner's brief, phase status and Step 0 findings
├── src/                              # Tailwind CSS source
├── wrangler.toml                     # Cloudflare Pages config
└── CLAUDE.md                         # This file
```

### How the page works
- `index.html` reads `?ticker=<SYM>` and `?view=screener`; otherwise it shows the home page. Theme and currency are saved in `localStorage` (`cv-theme`, `cv-currency`).
- `selectCompany` (search, lists, home page, screener) always opens the Overview tab. Only the comparison and the reload button use `loadCompany` directly and keep the tab.
- The landing page links the owner's yearly review (`home-review-link`) with a fixed "New" label. Remove the label when the owner asks. Never change the PDF's content.
- Data is stored in OMR. USD is converted in the browser at the fixed peg, 1 OMR = 2.6008 USD.
- Overview ratios are stored as text cards in `valuation[]`. The daily refresh recalculates price-based cards and copies them to `screener`.
- `openFinSourceModal` shows the source of a statement figure; `openKpiSourceModal` shows an overview card's source; `resolveCardBasis` decides whether it is Reported or Calculated and which period's filing to link; `openReturnSourceModal` shows a return's dates and prices.
- **Price box:** `lastSession` (between `// last-session:start` and `// last-session:end`) gives the change and volume of the day the share last traded. MSX's quote resets both to zero on a day without trades, so they then come from `series`, with "No trades since" and the latest session's date. The PDF uses the same function. `dayChange` in the data, the screener and the home page still describe the latest session.
- **Price chart:** `chartWindow` gives the page, the PDF and the popup the same period. `windowStart` starts 1M to 1Y on the return's `baseDate` (calendar dates). `rebasedIndex` moves the official MSX 30 closes from `data/indices.json` to the share price on the first day shown. Both are between `// price-window:start` and `// price-window:end`. The line has a point only on days on which the share traded.
- Comparison: the code between `// compare:start` and `// compare:end` reads the company page's own cards and rows and never recalculates. `withSectorFigures` adds `data/sector_figures.json` to a company when it loads. Peers are active ordinary shares in the same sub-sector, closest in market cap; `PEER_GROUPS` puts `PHPC` with the power companies and `LIVA` with the insurers. The first company is always the one whose page is open. `addFinanceFigures` is the only place where the leverage and loan stage shares of finance companies are calculated.
- Light mode is a list of overrides (`html.light .<class>`) in `index.html`. A new dark shade or pale text colour needs its own line there, or it stays dark in light mode.
- `./assets/` (CSS, Chart.js, Lucide, jsPDF, fonts) exists only after `npm run build`, so previews need Node.

---

## 3. Data Fields

### `data/index.json`
- Top-level: `exchange`, `currency`, `generatedAt` (`"YYYY-MM-DD HH:MM GST"`), `totalCompanies` (`113`), `sources`, `companies[]`
- Each item in `companies[]`:
  - Identity: `ticker`, `name`, `exchange`, `market`, `isin`, `sectorGroup`, `sector`, `dataFile` (`"data/<TICKER>.json"`), `securityType` (`"ordinary"` | `"preference"` | `"liquidation"`), `isFlagship` *(internal sorting only; UI labels removed)*
  - Market: `price`, `dayChange`, `dayChangePct`, `marketCapOmr`, `marketCapFmt`, `lastTradeDate` (`YYYY-MM-DD` from `series.fullDates[-1]`), `oldFinancials` (`bool`)
  - `screener` *(single source of truth synced strictly from `data/<TICKER>.json` `valuation` cards)*:
    - `pe`, `pb`, `evToEbitda`, `divYieldPct`, `perf1yPct` (with `perf1yReason` when `null`), `roePct`, `roaPct`, `netMarginPct`, `revGrowthPct`, `npGrowthPct`, `revenueOmr`, `netProfitOmr`, `totalDebtOmr`, `netDebtOmr`, `debtToEbitda`, `debtToEquity`, `interestCoverage`, `hasBonds`, `omaniPct`, `foreignPct`, `majorTotalPct`, `shareholderCount`, `topHolders`, `topHolderLabel`, `boardOnWeb`, `paidAboveEarnings`, `pbUnverified`

### `data/sector_figures.json`
A full sync does not touch it. **Update it when new filings are published.**
- `banks.<TICKER>.car|npl.<period>`: `value`, `unit`, `basis`, `line`, `pdf`, `page`, `url` (group-level total capital ratio and gross non-performing loan ratio)
- `finance.<TICKER>.stages.<period>`: gross loans in OMR by IFRS 9 stage (`stage1` to `stage3`, `total`) and `provision`, from the table "provision held as per IFRS 9 and required as per CBO norms" (`TFCI` interim filings: the table "Portfolio under stages"). Total − provision must equal the loans on the balance sheet. `reserveInterest`: `UFCI` also takes this off. `otherProvision` with a `note`: `AOFS` takes off a provision for other items that the balance sheet does not. Leave out `TFCI`'s "Other items not covered under CBO circular". **A new filing stops the publish until its stages are entered.**
- **Leverage of finance companies = total liabilities ÷ (shareholders' equity + perpetual bonds)**. Total equity already includes the bonds: never add them twice.
- `contracts.<TICKER>`: `until`, `value` (shown), `basis`, `formula` (if Calculated), `period`, `asOf`, `note`, `pdf`, `page`, `url`; or `until: null` with a `reason`

### `data/shareholder_profit.json`
A full sync does not touch it. Only for companies with minority interests, perpetual bonds or preference shares.
- `companies.<TICKER>.<period>`: `profit` (attributable to the parent's shareholders), `deduct` (interest on perpetual bonds, from the EPS note), `equity` with `equityWhy` (only when the page's equity line is not ordinary equity), `line`, `pdf`, `page`, `url`, `note`; or a `reason` for `N/A`.
- **ROE = (shareholders' profit − perpetual bond interest) × annualisation ÷ shareholders' equity at period end.** All other companies use net profit and equity from the statements.
- `avgShares` is the average share count in the EPS note. It is only needed where today's count is so different that a correct EPS looks as if it still holds the bond interest (`ABOB`, `BKSB`, 2022 and 2023).
- Each entry is tied to its filing. **After new filings, run `python3 scripts/return_on_equity.py <TICKER> ...` and enter perpetual bond interest by hand**; until then the check stops the publish.

### `data/senior_claims.json`
A full sync does not touch it. **Enterprise Value = market cap + net debt + minority interest + perpetual bonds + preference shares** (`senior_claims` in `shared_calc.py`; the parts are in `seniorClaims` on each page). Perpetual bonds are the latest `tier1Securities` on the balance sheet.
- `perpetual.<TICKER>`: bonds that the page's balance sheet does not list separately (`TAOI`), tied to their filing. **A new filing stops the publish until the new balance is entered.**
- `preference.<TICKER>`: the preference share of a company (`AJSS`, `GECS`, `OOMS`, `SOMS`), valued at its own last MSX price × its shares. The refresh handles preference shares first, so the price is the new one. They trade rarely, and the popup shows the date.
- Banks show no Enterprise Value.

### `data/bond_updates.json`
A full sync does not touch it. Applied by `scripts/bond_updates.py` on every refresh, full sync and enrichment run.
- `companies.<TICKER>`: `closed.<bond name>` (`status` Repaid | Redeemed | Converted | Matured, `date`, `note`, `pdf`, `page`, `url`), `issued[]` (new bonds) and `changed.<bond name>` (newer figures). Names must match `debtProfile.bonds`.
- `debtProfile.bonds` holds only outstanding bonds, and the screener's "Has bonds" note follows it. Closed ones are in `debtProfile.pastBonds`, shown below the table.
- A bond whose maturity date passes moves there by itself as `Matured`, with "no filing confirms the repayment", and the refresh prints a reminder. **Then read the next filing and enter what happened.** `Repaid` and `Redeemed` need a filing that shows it.

### `data/annual_years.json`
A full sync does not touch it. It holds audited years that the full sync misses, because it only takes FY2025 and the newest filing of 2026. Applied before the statement corrections, on every refresh and full sync.
- **FY means the year in which it ends**: `AAIC` FY2026 is April 2025 to March 2026, and April to September 2026 is `H1 FY2027`.
- `companies.<TICKER>.years.<FY>`: `url`, `filingType`, `rows.<section>.<key>` (`value`, `source`). `interim` names the part-year after it (`label`, `fiscalYear`), so its dividends belong to the right year.
- Add a year with `python3 scripts/annual_years.py TICKER:FY2027` (Mac only, filing in `.msx_cache/quarterly`). It drops figures that do not stand under the right date. Add `:restated` when the new filing presents last year differently (`AAIC`, `AMII`, `OEIO`). Then enter the year-end in `periodEnds` in `corporate_actions.json`, run `return_on_equity.py` if there are minority shareholders, and run the refresh with `--local`.
- Other years on a page keep the presentation of their own filing, so growth across `OEIO` FY2022 and FY2023 mixes two presentations.
- The refresh prints a reminder for companies whose newest audited year ended over 16 months ago.

### `data/statement_corrections.json`
Statement figures that the full sync reads from the wrong column, line or note number (42 companies). Applied first, on every refresh and full sync, by `scripts/statement_corrections.py`, which then recalculates debt, net debt, free cash flow, EBITDA, the ratio table, the Debt & Borrowings tab, the cards, the PDF table and the screener.
- `companies.<TICKER>.<period>`: `url` (the filing) and `figures.<section>.<key>` with `value` (or `null` with a `why`), `was`, `why` (the lines added together, or the reason), `calculated`, `pdf`, `page`, `line`, `mult`, and `split` (short-term, long-term, leases) for insurers' debt. `prior` holds last year's figures for part-year growth; `noGrowth` explains a year that cannot be compared.
- `nettedBorrowing.<TICKER>.<period>`: bank borrowing that a filing takes off cash and leaves out of borrowings (`AACT`, `DBIH`, `GFIC`, `MGMC`, `NMWI`, `SPFI`). `value`, `cash` (the balance before it was taken off, as printed), `line`, `pdf`, `page`, `note`; or `value: null` with a `why`. The cash and borrowings rows stay as filed. The row `bankNetted` ("Bank Borrowing Taken Off Cash") adds it to Total Debt, and the Debt & Borrowings tab shows cash before it, so net debt and Enterprise Value do not change. **Every period of these companies needs an entry for its filing, so each new filing stops the publish until its notes are read.** Never count an overdraft that is already in borrowings (`GFIC` and `MGMC` 2022 and 2023, `DBIH` 9M 2026).
- `differences`: figures that look wrong but are what the filing prints (tiny amounts, `BKNZ`'s investment account holders). `notOwnDebt`: bonds a company owns, which are not its debt.
- **Each entry is tied to its filing. When a new filing replaces it, the check stops the publish: read the new filing, then update or remove the entry.**
- After editing this or another store, run `python3 scripts/daily_price_refresh.py --local`: it recalculates every page and runs the checks without downloading anything.

### `data/corporate_actions.json`
The source of truth for corporate actions; a full sync does not touch it. The daily refresh adds new dividends and bonus shares from the MSX dividends registry (best effort). **Add rights issues, reductions, mergers, splits, notice links and payment confirmations by hand from msx.om disclosures.**
- `companies.<TICKER>[]`: `id`, `type` (`cash` | `bonus` | `split` | `rights` | `conversion` | `reduction` | `merger` | `issue`), `status` (`Proposed` | `Upcoming` | `Approved` | `Paid` | `Completed` | `Cancelled`), `cash` or `ratio`/`factor` or `amountText`, `kind` (Final / Interim / Special, only when the filing says so), `fy`, `announced`, `approved`, `recordDate`, `effectiveDate`, `exDate` (calculated: first trading day after the record date), `payDate`, `payNote`, `note`, `links[]`
- `factor` = new shares per old share. It is set only for bonus shares, splits and reductions that cancel shares without paying cash, and it is what adjusts older figures. Rights issues and reductions that pay cash have no factor.
- `epsCorrections.<TICKER>.<period>`: EPS that the filing's summary table gets wrong, with the figure from the EPS note (`value`, `basis`, `was`, `why`, `pdf`, `page`, `url`). Applied on every refresh and full sync, but only while the page uses the same filing. **When a new filing replaces it, the check stops the publish: read the new EPS note and update or remove the entry.**
- `cashFlowDividends`: the only years for which a dividend per share is calculated from cash paid (`OQEP`, `OMIF`, `ASCO`, `DGEN`). Elsewhere cash paid can be a subsidiary's dividend to its minority shareholders (`NGCI`, `AFAI`); `dividendNotes` gives the reason shown.
- `noteShares.<TICKER>.<period>`: the share count from the EPS note, where the filing rounds its EPS wrongly (`AMAN` 2025: 0.00126 printed as 0.002). Used for the payout ratio only, and tied to its filing: a new filing stops the publish.
- `basis`: figures whose filing used a different share count than its date suggests, each with the reason. `unverified`: filed figures hidden as "Unverified". `periodEnds`: financial years that do not end in December.

### `data/ipos.json` and `data/indices.json`
A full sync does not touch them. **Add a new offer by hand from its prospectus and MSX listing notice**, then run the daily refresh, which fills `closes` and `results`.
- `ipos[]`: `ticker`, `name`, `sector`, `listingDate`, `docs` (dated msx.om files), `facts.<field>` (`value`, `basis`, `doc` and `page`, or `formula`; or `value: null` with a `reason`), `tranches[]` (only when investor groups paid different prices), `note`, `closes.<first|1m|6m|1y|latest>`, `results`. `actions` exists only when the site has no company page (`JREF`).
- Returns start from the price individual investors paid (`retailPrice`). Offer price, closes and dividends are adjusted for later splits and bonus shares. Dividends are added, not reinvested.
- `undatedDividends`: dividends without an ex-date, and between which dates a return including dividends is N/A.
- `indices.json`: `MSX30` and `MSXTR` (`dates`, `values`) from `msx.om/performance-chart-data.aspx?i=`. The index starts from its last close before the listing day.

### `data/quarterly/<TICKER>.json` and `data/quarterly_notes.json`
Built by `python3 scripts/quarterly.py <TICKER> ...` from the MSX filings. **Run it by hand after each results season**: delete the current year's `.msx_cache/quarterly/<TICKER>_<YEAR>.json` first. The daily refresh only checks the files.
- Figures are matched to the date printed above them **by position on the page**: filings print their columns in different orders.
- `files` (filing name, link, unit), `filed.<metric>.<period>` with `first` (as first filed) and `later` (the comparative a year later), `quarters` (last eight), `rows`, `years`, `changes`, `gaps`, `capital`, `shares`, `epsFiled` (only for review). Periods are `2025-Q2` (three months), `2025-H1`, `2025-9M`, `2025-FY`.
- **Year-ends other than December** (`YEAR_END` in `quarterly.py`): keys are financial years named after the year in which they end, so `2027-Q2` of `AAIC` is July to September 2026. `names` holds the real months and the short name that the page shows. The MSX lists these filings under other years, so the script uses the dates printed inside each filing. `OEIO` moved from December to March (`MOVED`): it keeps calendar keys, and April to September 2026 is `2026-6M`.
- Q1 to Q3 income figures are Reported; Q4 = full year − nine months; Q2 to Q4 cash flow is subtracted. The restated figure is shown when there is one.
- **Depreciation in EBITDA comes from the cash flow statement**, as on the company page. The income statement's expense tables are often incomplete.
- Net profit includes discontinued operations. Without minority shareholders, profit of shareholders is net profit, and the popup says so.
- **Never mix accounting bases.** `changes` lists the first filing on a new basis, the lines it affects and the note that says so. A subtraction or growth rate across it is `N/A`. A nine-month figure restated without a listed change makes Q4 `N/A`.
- **Contradictions inside the filings:** quarters more than 5% (`MAX_GAP`) away from the filed half-year or nine-month total are `N/A`. Smaller differences are shown with a note (the page lists those of at least 0.1%). `gaps` holds each one with its exact amount and a reason; any other difference fails the check. When a comparative printed a year later misses its own unchanged total and the first figure fits it, the first figure is shown (`setAside`, e.g. `OFMI` 2025).
- **Share counts** (`shares`) come from the share capital on the balance sheet: today's count applies while the capital is unchanged or changed only by bonus shares and splits. After rights issues, conversions or reductions, enter the average from the EPS note in `quarterly_notes.json`, or the quarter is `N/A`. New shares issued after the latest balance sheet need `issued`, as for `RCCI` and `UBAR` (November 2026).
- `quarterly_notes.json`, by company: `shares.<quarter>` (overrides the count), `bonds.<quarter>` (interest on perpetual bonds, or a `reason`), `issued` (a count that differs from the company page, with `why`, and `asOf`, the balance sheet it belongs to: a newer one fails the check), `epsDiffers` (why the EPS printed in the filings is on another scale), `missing` (why early quarters are not on the MSX), `units.<filing>` (a filing whose heading names the wrong unit, with the reason), `changes`, `gaps`, `unusable` (a filed figure that is provably wrong: `period`, `metrics`, `reason`, and `slot` when only one version is wrong; it stays in `filed` but is never shown or subtracted, and the page says so). `entered.<filing>` (figures read by eye from scans and older formats, with line, page and file), `capital.<date>` (a share capital that the filing prints wrongly, with `why`).
- **Main line by type of company** (`LAYOUTS` in `quarterly.py`, stored as `layout`): net finance income, insurance or reinsurance revenue, total income for shareholders (takaful), total revenue (property funds, `FSCI`), income from investments (`SIHC`, `FINC`, `OEIO`, `AAIC`, `AMII`). Lenders, insurers, takaful companies, funds, `FSCI`, `OMVS`, `AAIC` and `AMII` show no EBITDA. `OMVS`, `SIHC`, `FINC`, `OEIO`, `AAIC` and `AMII` show no net margin, because much of their profit comes from outside the main line.

### `data/market.json`
Built by `market_home.refresh` at the end of the daily refresh. The page only displays it.
- `date` (trading day), `updated`, `listed`/`traded`/`eligible` counts, `gainers[]`, `losers[]`, `mostTraded[]`, `highs[]`, `lows[]` (`ticker`, `name`, `price`, `changePct`, `turnoverOmr`, all copied from the company pages), `sectors[]`, `index` (MSX 30 and market totals as published by MSX), `disclosures[]` (10 newest), `disclosuresAsOf`.
- Only ordinary shares that traded that day count. Gainers and losers also need turnover of OMR 1,000 (`MIN_TURNOVER`). Sector change = market cap ÷ the same shares at their previous close; untraded shares count as unchanged.
- If the build fails, the last good version stays with `delayed: true` and `delayedReason`, and the price refresh continues.
- The page shows "Previous session" when `date` is not today in Oman.
- Side by side, the bottom boxes share one height and only the disclosures that fit are shown (`fitMarketNews`). On a phone all 10 are.

### `data/<TICKER>.json`
- Core: `ticker`, `name`, `isin`, `sector`, `sectorGroup`, `market`, `securityType`, `ceo`, `website`, `msxUrl`, `auditor`, `faceValue`, `highlights[]`
- Quotes & dates: `price`, `prevClose`, `dayChange`, `dayChangePct`, `volume`, `volumeRaw`, `turnover`, `turnoverOmr`, `volatility` (annualized 1Y from `series.prices`), `marketCapOmr`, `marketCapFmt`, `low52w`, `high52w`, `dpsOmr`, `dividendYieldPct`, `priceDate` (MSX trading date from `series.fullDates[-1]`), `lastUpdated` (download time in `GST`), `dormant` (`bool`), `staleQuote` (`bool`, last trade > 30 days ago), `oldFinancials` (`bool`), `paidAboveEarnings` (`bool`), `pbUnverified` (`bool`)
- Raw EV fields: `netDebtNumeric`, `minorityInterestNumeric`, `evNumeric`
- `series`: `dates`, `fullDates` (**not** `rawDates`), `prices`, `volumes`, `sma50`, `sma200`
- `returns`: `asOf` plus `1m`/`3m`/`6m`/`1y`, each `{pct, targetDate, baseDate, basePrice}` or `{pct: null, reason}`. Price only, split-adjusted. The start is the last close on or before the calendar date, at most 30 days older. Page, screener, PDF and CSV only display these values.
- `shareCountFlag` (only when MCD's issued shares differ from `sharesOutRaw`): `stored`, `mcd`, `checked`, `sourceUrl`
- `valuation[]`: overview KPI cards (`label`, `value`, `sub`, `status`, and `reason` when there is no current price)
- `statements`: `periods[]`, `periodSources` (exact MSX filing URLs per period), `incomeStatement[]`, `balanceSheet[]`, `cashFlow[]`, `keyStats[]`
- `corporateActions[]` (a copy of the store), `dividendHistory[]` (per financial year: `filed`, `adjusted`, `payout`, `parts[]`), `shareChanges[]` (share capital changes and the actions that explain them; the page warns when `actions` is empty). Adjusted EPS, BVPS and DPS keep the filed figure in `sources[period].adj` (`filed`, `factor`, `for[]`)
- `governance`: `board[]`, `management[]`, `ownership`
- `disclosures[]`, `filings[]`, `debtProfile`, `earningsDiscussions[]` (capped at 4 newest-first; includes `links[]`, `transcript`, `transcriptSource`, `transcriptLang`, `summary`, `summarySource`)

---

## 4. Daily Refresh & Deployment

1. **Scheduled daily refresh (`.github/workflows/daily-price-refresh.yml`):**
   - Runs **Sunday–Thursday at 11:45 UTC (15:45 Oman GST)** after MSX market close (also supports manual `workflow_dispatch`).
   - The Cloudflare Worker `start-msx-refresh` starts this job at 15:45 Oman time and checks again at 16:00, because GitHub's schedule can be hours late. GitHub's schedule stays as a backup. Setup and token renewal: `docs/ON_TIME_REFRESH.md`. The token is a Cloudflare secret that only the owner handles.
   - Runs `python3 scripts/daily_price_refresh.py` (`max_workers=4`, retries with backoff) against:
     - `https://www.msx.om/snapshot.aspx/company` (live quotes, volume, turnover)
     - `https://www.msx.om/company-chart-data.aspx?s=<SYM>` (rolling 1Y chart history; no invented days)
     - `https://www.msx.om/performance-chart-data.aspx?i=MSX30` and `MSXTR`, plus the `JREF` chart, for the IPO tracker (best effort)
     - `https://www.msx.om/api.aspx/MarketToday` and `MarketTodayDateTime` (MSX 30, market totals and their date), and `snapshot.aspx/SnapNews` for each company (4 latest notices), for the home page (best effort)
     - Best-effort `mcd.om` `ListedInstrumentsInfo` share-count check: a difference is only flagged on the company page. Market cap keeps the stored count until the owner reviews it.
   - `--local` recalculates all pages from the stored data without any download.
   - The newest volume bar is the day's total from the quote: MSX's chart gives only the last trade's size.
   - Runs `npm test` (every deploying workflow does) and **all publish checks** in both `daily_price_refresh.py` and `scripts/build.mjs`.
   - Commits updated `data/` back to `main` (`permissions: contents: write`) and deploys `dist/` to Cloudflare Pages.
   - Shares `concurrency: { group: msx-deploy, cancel-in-progress: false, queue: max }` with all other workflows (`queue: max` keeps every waiting run).

2. **Push / manual deploy (`.github/workflows/sync-msx.yml`):**
   - `schedule:` has been **removed** so it cannot race with `daily-price-refresh.yml`.
   - On `push` to `main`, skips `sync_all_msx.py`, runs `npm run build` (including all publish checks), and deploys `dist/` to Cloudflare Pages.
   - Only run `sync-msx.yml` via `workflow_dispatch` when doing a full filing/governance/statement resync. Run `daily_price_refresh.py` straight afterwards, so cards and the screener use the adjusted figures. The full sync does not reproduce the section 6 corrections, so check 10 blocks its deploy until they are re-applied.

3. **Transcripts & AI enrichment (`transcribe-earnings.yml` weekly, `enrich-ai-profiles.yml` quarterly):**
   - Never run `sync_all_msx.py`: it drops the manual corrections in section 6. They run `python3 scripts/apply_enrichment.py`, which edits only transcripts/summaries, overview text, governance and debt-note fields, then runs the publish checks (`--dry-run` previews).
   - A blank `ceo` stays blank, and transcripts whose link is shared by several discussions are not attached.
   - Both share the `msx-deploy` concurrency group.

---

## 5. Publish Checks (Hard Fail — Blocks Deploy)
Both `scripts/build.mjs` and `scripts/daily_price_refresh.py` enforce:
1. **Company count:** `data/index.json.companies.length >= 113` (blocks partial MSX drops like the Dec 22 15-company overwrite).
2. **Plausible P/B:** `screener.pb <= 50` (catches 1,000x BVPS unit errors), and no P/B when the latest book value is zero or negative.
3. **Page ↔ Screener parity:** `pe` (tol `0.05`), `roePct` (tol `0.2`), `pb` (tol `0.05`, skipped when `pbUnverified`).
4. **Price / BVPS consistency:** `|price / displayedBVPS - displayedPB| <= max(0.05, 0.04 * displayedPB)` (skipped when `pbUnverified`).
5. **52-week range:** For active (`!dormant`) stocks with `price > 0`, `low52w <= price <= high52w`.
6. **Enterprise Value formula:** For active stocks with raw EV fields, `EV == marketCap + netDebtNumeric + minorityInterestNumeric + perpetual bonds + preference shares` (within OMR 2), with the latest bonds and preference price.
7. **Returns:** 1M/3M/6M/1Y start from the last close on or before the calendar date (at most 30 days older), match their prices within `0.15`, and equal the screener. Every N/A has a reason, and N/A is rejected when a usable price exists.
8. **Daily change parity:** For active stocks with `volume > 0`, `price > 0`, `prevClose > 0`, `|round(price - prevClose, 3) - dayChange| <= 0.002`.
9. **No third-party CDNs** in `index.html` (all vendor JS/fonts self-hosted).
10. **Manual corrections present:** every correction listed in `scripts/manual_corrections.json` must be in the data (blocks a full sync that dropped them). Edit that file when retiring a correction.
11. **Bank ratios:** cost-to-income = (total operating expenses − impairment) ÷ operating income for all seven banks and every period; operating income − total operating expenses = profit before tax.
12. **Dormant shares:** Market Cap and Enterprise Value cards say when the share last traded.
13. **Sector figures:** all seven banks have both ratios for FY2025 and the latest interim period, and every power and water company has a contract expiry or a reason. Each figure has a unit, basis, PDF page and that period's MSX link. The five finance companies have loan stages for the newest audited year and the latest part-year; stages add up to the filed total, and the total less provisions equals the loans on the balance sheet.
14. **Corporate actions:** yearly dividends equal the DPS shown or the gap has a reason; proposed and cancelled actions are never counted; every adjusted figure equals the filed figure ÷ factor once; prices do not jump at an adjusted date; `Paid` needs a filing; every action other than a registry dividend or bonus has a dated msx.om link. **EPS:** every entry in `epsCorrections` is in the data, P/E = price ÷ EPS shown, and EPS far from profit ÷ shares (below 0.2x or above 3x) is rejected until its note is checked.
15. **Comparison:** every compared figure equals the company page and the screener and has a period; every gap has a reason.
16. **IPO tracker:** every term has a dated msx.om document and page (the subscription level and a stated amount raised may use an FSA or company document), a formula or a reason; offer price × shares equals the amount raised (by investor group when prices differ); sellers and groups add up to the shares offered; returns follow from the stored closes; the latest close equals the company page; index closes are in order.
17. **Market home page:** every mover, high, low and sector equals the company pages, no larger mover is missing, the MSX 30 is for the same date and its level, change and percentage agree, and there are 10 dated disclosures. A delayed version is only checked for its reason.
18. **Quarterly results:** every quarter is rebuilt from the filed figures and share capital; a figure 100 times larger or smaller than its later comparative is rejected (wrong unit); EPS must be within 0.8 to 1.25 times the EPS printed in the filings, or the reason is stated; no subtraction crosses an accounting change; four quarters equal the audited year on the company page, or a gap with its exact amount and reason; every `N/A` has a reason; the share count is within 2% of the company page.
19. **Return on Equity:** EPS leaves out the perpetual bond interest that ROE deducts; every figure is recalculated from the profit, interest and equity in its popup, which must equal the filed figures; card, ratio table and screener are identical; group profit is never used when there are minority interests or perpetual bonds; every `N/A` has a reason.
    **Payout ratio** = dividend per share ÷ basic EPS, so minority profit and bond interest are left out and each year uses its own share count. When profit for ordinary shareholders ÷ today's shares rounds to the printed EPS, the unrounded figure is used. The check recalculates every ratio, compares it with the dividend chart, and wants a reason for every `N/A`.
20. **Statements:** every correction is on the page and belongs to the filing in use; assets = liabilities + equity; no part is larger than its total; debt = borrowings + leases (+ bank borrowing taken off cash) and net debt = debt − cash before that borrowing; cash is never below zero without an entry in `nettedBorrowing`; no note numbers in money rows; an insurance service result is never the one before reinsurance; no year repeats another; every ratio, card and screener figure is recalculated from the statements; Enterprise Value uses the latest debt, cash and minority interests.
    **Debt / EBITDA and interest coverage** use one calculation (`_debt_kpis`) for the card, the screener and the ratio table (the card also counts perpetual bonds as debt). Above 200x they are `Not meaningful` with a reason, never cut down to a limit (`MGMC` showed 200.00x until December 2026).
21. **Audited years:** every year in `annual_years.json` is on its page with its own filing; cards use the newest audited year; no annual report is labelled as a part-year; no page is older than an audited filing in the quarterly files.
22. **Bonds:** no matured or fully repaid bond, and no bond that the company owns as an investment, is listed as outstanding; every closed bond has a status, date and reason, and every entry in `bond_updates.json` is on its page; the screener's bond note matches the page.
23. **Price box:** every share with a price has a last trading day whose change follows from its closing prices, or a reason; the volume is that day's; "No trades since" appears only when the share did not trade in the latest session; price history dates, prices and volumes have the same length.
24. **Price chart:** every period starts on its return's first day and gives the same change; the MSX 30 line starts at the share price, has no gaps, and its change equals the official closes, or there is a reason.

`daily_price_refresh.py` restores all data files if the refresh or any check fails.

---

## 6. Manual Corrections & Special Cases
- **EPS comes from the EPS note, not the summary table (53 figures, 23 companies):** MSX summary tables often divide the whole group's profit (`VOES`, `GFIC`, `OCHL`, `OFMI`, `LIVA`), leave out perpetual bond interest (`ABOB`, `OAB`, and nine-month figures of `BKMB`, `NBOB`, `BKSB`), print diluted EPS (`BKNZ`) or are misprinted (`OTEL`, `GFIC`, `DBIH`, `NGCI`). The table also leaves out `NFCI`'s bond interest. EPS must be basic, on shareholders' profit after bond interest. See `epsCorrections`. `FINC` 9M 2026 is `Unverified`: its filing gives three different figures. `LIVA`'s share count (414,041,009) includes the shares due from its mandatory convertible bonds, as its note does.
- **`VOES` (Voltamp):** 10-for-1 split (last day on the old basis 7 June 2026) and bonus shares of 15% (2025) and 6.82% (2026). FY2025 EPS is `0.130` in the audited note and shown as `0.0122` (÷ 10 ÷ 1.0682). Statement values are stored as filed ÷ factor by `corporate_actions.py`; never divide them by hand.
- **`AMII` capital reduction:** capital was cut from OMR 8.50M to 4.31M on 30 July 2026 to cancel losses, with no cash paid. It works like a reverse split, so older prices and per-share figures are divided by `0.507059`. Reductions that pay cash back (`AJSS`, `AACT`) are listed only.
- **`BACS` EPS FY2026:** the summary table prints `0.108`; the EPS note says `0.0108` (99,000,000 shares).
- **Year-ends:** `AAIC`, `AMII`, `NBII` March; `AFAI` June; `BACS`, `OETI` August; `SAHS` November. `OEIO` moved from December to March, and its accounts for January 2025 to March 2026 are not on the MSX.
- **Unverified EPS:** `SHPS` FY2022/FY2023 (the EPS line holds net assets per share). Listed under `unverified` in `corporate_actions.json`.
- **Registry errors:** `SMNP` lists its FY2025 dividend twice (see `ignored`); `AMAN` December 2024 is `0.00367`, not `0.00387`; the second `OQEP` row dated 28 August 2025 is the Q3 2025 dividend; `PHPC`'s "January 2027" dividend was cancelled by the meeting of 7 October 2026.
- **IPO list:** a company belongs to it when its public offer was listed on the MSX from 1 January 2022. `ORIC` listed on 2 November 2021, so it is not on it. `JREF` is on the IPO page only. `ASCO`'s October 2026 follow-on offer is a note.
- **IPO subscription levels:** `BRDE` comes from the FSA annual report 2022 (page 24). The 2023 to 2025 reports give none. `OQEP` (2.4x) comes from the FSA news page of 17 October 2024, and its parent's 2024 annual report agrees; its own pricing announcement says about 2.7x, which the popup mentions. When sources differ, use the regulator's figure. The page shows every level with one decimal; the popup gives the exact figure when it differs (`BRDE`, 2.72). `also` on a figure names further documents that the popup links. `OQBI` (2.1x) comes from that annual report, whose date is the file's. `OMIF` (18x, 1 July 2026) and `ASCO` (1.4x, 5 March 2025) come from FSA news pages, marked `web` because they have no PDF pages. FSA and company documents may support the subscription level and a stated amount raised only, and links to company websites name the site. A search of the FSA news pages on 25 December 2026 found nothing for `PRFD` and `JREF` (English and Arabic) or `BRDE` (English only).
- **`OQEP` IPO:** the amount raised (OMR 750 million, rounded) is the total stated in its own announcement, after the discount for Omani individuals. The FSA gives the shares per investor group, but not how many of the individuals were Omani and paid 0.351 instead of 0.390, so `gross` holds the 780 million before the discount for the check. Its Q3 2025 dividend has no clear ex-date, so the 1-year return with dividends is `N/A`.
- **`OQGN` listing decision** wrongly says all 4,330,623,920 shares were offered; the prospectus and price notice say 2,122,005,720. `ABRJ`'s listing circular now opens another company's file, so its price notice is the source.
- **`BRDE` November 2026 dividend:** the registry says "up to 12 baisas"; the board set 6 baisas with a record date of 5 November 2026 (see `ignored`).
- **Dividend years:** a record date in January to April belongs to the previous financial year. `AMAN` (2023, 2026) and `GICI` (2024) held late annual meetings, so their `fy` is set by hand.
- **Bank cost-to-income:** filings include impairment in "Total operating expenses". Store the filed total in `opEx`, the impairment in `impairment`, and let `shared_calc.py` subtract it. Never store a cost total that already leaves it out (`BKMB` FY2025 used to).
- **`OTEL` (Omantel) minority interest:** Consolidated FY2025 net profit (`OMR 371M`) includes ~`OMR 282.6M` belonging to minorities. **P/E** uses `price / Basic EPS` (`0.118`), **ROE** uses shareholders' profit ÷ attributable equity, **EV** includes Minority Interest (~`OMR 2.27B`), and the Net Profit card is labeled **`Net Profit — Group (FY2025)`**.
- **Net profit includes discontinued operations:** use the line "Net Profit / (Loss) for the period", never "from continuing operations". `OFMI`, `DFIN` and `GECS` were shown without them until December 2026 (see `statement_corrections.json`).
- **Preference shares (`securityType: "preference"`):** `GECP`, `AJSP`, `OOMP`, `SOMP`. **Liquidation (`securityType: "liquidation"`):** `ABHS`, `ABMI`, `HECI`, `KPCS`, `OMCI`, `OSCI`.
- **`AJSS`, `GECS`, `OMVS` book value:** `totalEquity` includes preference shares (`AJSS`/`GECS`) or perpetual Tier-1 securities (`OMVS`, `OMR 110.72M`). Displayed BVPS uses ordinary-shareholder equity (`0.196`, `0.095`, `0.225`).
- **`OQGN` CapEx:** property purchases plus "Purchase of other long-term assets" (`FY2025` `OMR 109.42M`), never net investing cash flow. The filed lines are in `capexParts` in `generate_data.py`.
- **Return on Equity:** `AJSS` and `GECS` include preference shareholders in both profit and equity, as their EPS notes do. `DIDI` issued perpetual bonds in May 2026 and discloses no coupon. `OQEP` FY2022 is `N/A` because the minority share is not in the filings held.
- **Quarterly restatements:** from their FY2025 results `OTEL` applies hyperinflation accounting to Sudan and `OQEP` counts income tax paid by the government in revenue. Their first-filed nine months of 2025 must never be subtracted from FY2025 (it would double `OQEP`'s Q4 revenue). `OTEL` Q4 2024 uses the original pair, labelled "Before restatement".
- **Wrong units in quarterly filings:** `GICI` June 2026 says thousands but prints full Rials; `OAB` June 2025 says Rials but prints thousands. See `units`.
- **`AJSS`, `GECS` and `OOMS` quarterly EPS** counts preference shares (78,202,018, 290,650,000 and 64,500,000), as their EPS notes do. **`OAB`** counts the shares due from its convertible bonds, except in Q1 2026.
- **`RNSS`** holds about 23 million of its own shares, which its EPS notes leave out. So do the quarterly figures.
- **`BKNZ`** states the profit on its convertible sukuk only from its 9M 2026 filing, so EPS is `N/A` for Q1 and Q2.
- **`OETI`** Q2 FY2025: the printed quarter is the half year less the first quarter of the *previous* year, and a year later the same wrong figures were printed again. The half year is right (its notes confirm it), so Q2 = half year − Q1. Its half-year operating profit of FY2023 to FY2025 includes grants that other filings leave out.
- **`AAIC`** Q2 FY2025 and FY2026: the three-month column leaves out the share of associates' profit, so Q2 = half year − Q1. Its share capital mixes shares issued at 100 and 65 baisas, so share counts come from the EPS notes. **`OEIO`** Q1 2025 was changed by later totals without a final figure and is `N/A`.
- **`DFIN`** sold its poultry business in November 2025, and its quarters of 2025 and 2026 contradict the filed totals, so many are `N/A`.
- **`BKMB` quarterly EPS** deducts perpetual bond interest when it is paid (Q2 and Q4). Its Q3 filings repeat the half-year interest in the three-month column.
- **`ORIC`** files scans that give only year-to-date totals, except the 2024 annual filing. Its figures are entered by hand and Q2 to Q4 are subtracted. The September 2024 filings of `LIVA`, `DICS` and `MCTI` are scans too.
- **`OMVS` and `LIVA` quarterly EPS** count the shares due from their mandatory convertible bonds, and **`SOMS`** its preference shares, as their EPS notes do. `LIVA`'s annual balance sheet prints share capital together with the share premium.
- **`TFCI` and `TAOI`:** interest on perpetual bonds or sukuk is deducted from every EPS when paid, so EPS is `Calculated`. `TFCI`'s own EPS leaves it in, against its own accounting policy; `TAOI`'s does so since 2024 (its notes for 2022 and 2023 deduct it). `TAOI`'s P/E is very high because almost all its 2025 profit went to the sukuk holders.
- **`DIDI` quarterly EPS** is `N/A` from Q3 2025: its filings count the merger shares and its own shares differently, and the bond interest is not disclosed. **`DICS`** converted bonds into shares in 2024 and 2025 and gives only yearly averages. **`OMRF`** is `N/A` in quarters with new units.
- **`SMNP` and `GFIC`** print wrong EPS in their summary tables. Their EPS notes match the quarterly figures.
- **`TAOI`, `AMAT` and `OQIC`** restated 2025 heavily. Q4 2025 is `N/A` where only the nine months were restated.
- **Contract expiries:** `SUWP`, `BATP` (31 Mar 2043) and `PHPC` (31 Mar 2044) use the contracts signed in April 2026, not the older dates in their FY2025 reports. `BWPC` is `N/A`: its filings give the term but no start or end date.
- **`OQIC`:** its September 2026 filing prints net assets per share of `0.787`, which does not match its own equity. The page shows equity ÷ shares (`0.259`).
- **Insurance service result is after reinsurance.** Filings since FY2024 print two lines: "from insurance contracts issued" (before reinsurance) and "Insurance service result" (after). Use the second. Six insurers showed the first until December 2026 (see `statement_corrections.json`).
- **Takaful companies (`TAOI`, `AMAT`):** only the shareholders' columns count. The policyholders' fund is not the shareholders' money, so its lines are left out or `N/A`. `TAOI`'s ROE leaves out its perpetual sukuk (OMR 6M, and 12M at the end of 2025) and the profit paid on it.
- **Minority interest in EV** = total equity − shareholders' equity − perpetual bonds, unless the bonds are already inside shareholders' equity (`OMVS`, `DIDI`). See `net_debt_and_minority` in `shared_calc.py`.
- **`NBII` FY2023** covers nine months (July 2022 to March 2023). Growth for FY2023 and FY2024 is `N/A` and the page says why.
- **`FINC` / `SHPS`:** `Q26_CUR.nav` corrected from attributable equity / shares (`0.084` / `0.298`). Never hardcode `SHPS` `0.298` — read from `statements.balanceSheet` `nav`.
- **`SHPS` & `OFCI` outliers:** `SHPS` (`P/E 0.31x`, `ROE 520%`, extraordinary profit) and `OFCI` (`ROE -400.1%`, near-zero/eroded equity) display **`Not meaningful`** and are `null` in `screener`.
- **`HMCI`:** its EV/EBITDA was `Not meaningful` (negative EV). While it is dormant, price-based cards show `N/A` with `No current price: last traded 2011-07-11` (all dormant shares work this way).
- **`UBAR` unverified P/B:** `pbUnverified: true`; reported BVPS (`0.051`) implies ~54.5M shares vs. MSX's `80.02M`. Marked **`Unverified: share count differs from filing`** and `screener.pb = null` until Q3 2026 filing is verified.
- **`OEIO` & `HECI` old financials:** Latest audited year on the MSX is `FY2024` (`OEIO`) and `FY2023` (`HECI`); flagged `oldFinancials: true`, shown with `OLD` badge in Screener, and **excluded from the High Dividend preset**.
- **`BKMB` (Bank Muscat) ROE:** Displays **`11.1% (Calc)`** (`Closing eq.`) alongside **`Bank reported: 13.57% (AR 2025)`** (average equity basis).
- **Bank borrowing taken off cash:** `AACT` 9M 2026 and `MGMC` 9M 2026 print it without calling it an overdraft, so the popup uses the filing's words. `NMWI` 2022 is its bills discounting, which the balance sheet leaves out of borrowings. `OCOI` and `SMNP` take only credit loss allowances off cash, which is not debt.
- **Net-cash Enterprise Value (24 companies, e.g. `OMIF`, `OCAI`, `SPSI`, `AJSS`, `HMCI`):** Always compute EV from raw numeric `netDebtNumeric` (never regex-parsing `"-OMR ..."` text). Negative EV displays **`EV/EBITDA: Not meaningful`**.
- **Dormant & stale shares:** Detection uses `series.fullDates[-1]` (NOT `rawDates`). `ABHS` (`2007-10-02`), `OMCI` (`2017-11-19`), `GSCI` (`2020-09-09`), `HMCI` (`2011-07-11`), `UBAR` (`2022-03-30`), `ORIC` (`2024-05-09`), `CGPI` (`2010-08-15`), `OFII` (`2014-06-12`) show **`Last traded: <date>`** / **`No recent trade`**, `price = 0.0`, `marketCap = —`, and price-based cards (EV, P/E, P/B, EV/EBITDA, yield) show `N/A`. A share that trades again stops being dormant automatically. Zero-volume sessions show `dayChange = 0.0`.
- **CEO corrections (10 tickers):** Cleared `ceo` to `""` (`"Not disclosed"`) for `DBCI`, `GHOS`, `GICI`, `HECI`, `NRED`, `OEFI`, `OFCI`, `OMRF`, `PRFD`, `SAHS` where the person listed was Board Secretary, CFO, or Interim Management Committee.
- **Disclosures & labels:** No `"Bullish"` tags (all neutral), `"Public Float"` renamed **`"Holders Under 5%"`**, no `"Flagship"` / `"Flagship 8"` UI labels, **`Paid above earnings`** flag only when `DPS > EPS * 1.05` (excludes rounding cases like `ASCO`).
- **Pre-open `dayChange`:** When `volume > 0` and MSX returns `PrevClose == LTP`, compute `prevClose`, `dayChange`, and `dayChangePct` from `series.prices[-2]` → `new_p`.
- **`NBOB` Tier 1 bonds:** the FY2025 note lists four issues. April 2021 (`OMR 115.5M`) is listed as redeemed because the Q3 2026 filing shows it was repaid; the other three match the `OMR 282.8M` Tier 1 balance.
- **Bank Muscat & BKSB & OQEP discussion links:** `BKMB` links live on `bankmuscat.om/.../presentation.aspx`; `BKSB` uses `me-qr.com` shortlinks resolved in `sync_all_msx.py`; `OQEP` PDFs embed YouTube URLs inside QR codes.

---

## 7. Known Problems
- **Bonds:** `OFMI`'s Islamic commercial paper matured on 9 March 2026, but no 2026 filing mentions it, so it is `Matured`, not `Repaid`. `TFCI`'s bonds fall due by the end of 2026. `BKMB` has OMR 505.3M of perpetual bonds on its balance sheet, but only OMR 375.3M is listed by issue. `BKDB`'s December 2026 issue has no coupon in its notice. "Debt by Currency" still uses the FY2025 notes.
- **Unexplained capital changes:** `DIDI` (2026), `OMRF` (2023, 2024), `AOFS` (2023, 2024), `DICS` (2023 to 2025) and `AMII` (2023) have no matching msx.om notice. `DICS`'s filings explain its change: convertible bonds became shares. The company page says so.
- **Corporate action dates:** MSX does not publish payment dates, so `Paid` means the year's cash flow statement shows the same total. Not every dividend has a matching notice (coverage is weakest for 2021 to 2023).
- **`UBAR` share count:** the 25,000,000-share rights issue of November 2026 explains why MSX shows 80.02M shares against about 55M in the 9M 2026 filing. P/B stays `Unverified` until a filing uses the new count.
- **Signs of costs and tax** follow each filing, so the same row can show a cost as positive in one year and negative in another (e.g. `NBII`, `MCTI`).
- **`LIVA` FY2024 dividend:** the cash flow statement shows OMR 145,434 paid, listed under other changes in equity. The registry has no dividend, so it is `N/A`.
- **Dividend payout when the share count changes within the year:** EPS uses the year's average shares, while the dividend goes to the shares at the record date. The ratio then differs from cash paid ÷ profit (`OQIC` 2022, `OQBI` 2024, `AJSS` 2024 and 2025, `BKSB` 2022).
- **`DIDI`** does not disclose the interest on the bonds it issued in May 2026, so its 2026 EPS is as filed.
- **Quarterly results cover 99 companies** (`data/quarterly_list.json`); the roadmap lists the rest. Many small companies' filings contradict themselves (three-month figures against half-year totals), so those quarters are `N/A`. `OMIF` listed in 2026 and has only its last two filings on the MSX. Q4 EPS is `N/A` for `OTEL` and for `OQEP` 2025 because only yearly average share counts are filed. A new bonus issue or split needs new share counts in `quarterly_notes.json`.
- **MSX 30 closes can come a day late:** the line on the price chart and an index return may then end a day before the share price. The chart names the date.
- **Other companies' CapEx** uses the property purchase line only. Spending filed as "other long-term assets" is counted only for `OQGN`; the others have not been reviewed.
- **`OFCI`, `RCCI`, `NMWI`, `NAPI`:** P/B is `Not meaningful` while their latest equity is negative.
- **Capital adequacy and bad-loan ratios** start at FY2024. Ahli Bank's notes are page images, so read them by eye.
- **Home page disclosures are newer than the company pages:** a company's own disclosure list is only collected by the full sync.
- **GitHub can start the scheduled refresh hours late** (24 December 2026: 21:55 instead of 15:45 Oman time; 27 December: 21:29). The Worker in `workers/start-refresh/` solves this while its GitHub token is valid.
- **1Y chart of rarely traded shares:** the return can start from a trade before the stored year (`GHOS`, `NDTI`), so the chart's change differs from it. The popup says so.
- **Prior-year impairment notes:** `BKDB` and `BKSB` FY2024 impairment differs slightly between the income statement (used) and its note.
- **Missing chart histories:** `DVOD` has no chart data; `OOMP` and `SOMP` have a single stored price.
- **`mcd.om` HTTPS:** the server omits its intermediate certificate, so it is the only host in `sync_all_msx.py` whose certificate is not verified (`UNVERIFIED_TLS_HOSTS`).
- **YouTube transcripts (`data/skipped_transcripts.json`):** holds only the recordings skipped in the most recent run, usually due to YouTube `HTTP 403` / SABR-only streaming, unavailable videos, truncated IDs in MSX PDFs, or unsupported webcast portals (`brrmedia`, `zoom`, `vimeo`).
- **Auto-captions / Whisper transcripts** may contain garbled Arabic/English text; keep the machine-generated disclaimer prominent.
- **`sync_all_msx.py` (full sync)** can receive partial responses from GitHub Actions datacenter IPs; keep it manual-only. It writes nothing if fewer than 113 companies sync.
- **Do not run `git pull --rebase -X ours`** when resolving conflicts with bot commits — in `git rebase`, `ours` is `origin/main` and will silently revert local `data/` changes.

---

## 8. Mandatory Rules
1. **Never guess figures.** Verify against the official MSX/MCD filing or show `N/A` / `Not meaningful` / `Unverified`.
2. **Official sources only.** Primary data must come from `msx.om`, `mcd.om`, or official company websites/filings. The owner also allows `fsa.gov.om` (the regulator) for IPO subscription levels. Do not use proxies or disguised requests to bypass restrictions.
3. **Never push between `15:40` and `16:15` Oman time (`GST`, `UTC+4`)** on Sun–Thu, so the scheduled `15:45 GST` `daily-price-refresh.yml` run executes cleanly without git race conditions.
4. **Always run publish checks** before deploying. Do not deploy or push if any check fails.
5. **Never commit passwords, tokens, API keys, or secrets.**
6. **Keep disclaimers & contact links intact:** Short disclaimer visible in footer & all PDF/CSV/JSON exports; full disclaimer in About modal; contact `omanstockintelligence@gmail.com`.
7. **One phase at a time.** Show a plan and wait for the owner's approval before coding. Use one branch per phase, never commit directly to `main`, and never merge without explicit approval.
8. **Never run `sync_all_msx.py` against the real `data/` folder.** Test on a copy.
9. **Label every new figure:** value, unit, period or date, source URL, and "Reported" or "Calculated" (with a formula popup). Show `N/A` with the reason when a figure is missing.
10. **Tests must not contain prices, or ratios and dates that depend on them.** The daily refresh runs `npm test` on new prices, so such a test blocks the update (it did on 24 December 2026). Compare with the data instead.
11. **One shared calculation** for page, screener and comparison. Add tests and publish checks for each feature, and never weaken a check to make a build pass.
12. **Request MSX and MCD pages slowly** and cache downloads. If access is limited, stop and tell the owner.
13. **No ratings, price targets, forecasts or sentiment.**
14. **Ask before changing** GitHub permissions, secrets, schedules or Cloudflare settings.
