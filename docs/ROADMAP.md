# Roadmap — Oman Stock Intelligence

The owner's brief is saved in full below. Update the status table after every phase.

## Status

| Step | Branch | Status |
|---|---|---|
| Step 0: understand and document | `docs/roadmap` | Done 2026-12-24 |
| Data fixes found in Step 0 | `fix/data-basis` | Done 2026-12-24 |
| Phase 1: Peer comparison | `feature/peer-comparison` | Done 2026-12-24 |
| Phase 2: Corporate actions and dividend history | `feature/corporate-actions` | Built and approved |
| Phase 3: IPO tracker | `feature/ipo-tracker` | Done, 24 December 2026. Nine offers. Oman Re (`ORIC`) was dropped: it listed on 2 November 2021 |
| Phase 4: Market home page | `feature/market-home` | Done, 25 December 2026 |
| Phase 5: Standalone quarterly results | `feature/quarterly-results` | First five companies live, 25 December 2026 |
| Phase 5, batch A: 58 more companies | `feature/quarterly-batch-a` | Done, 25 December 2026 |
| Phase 5, batch B: 28 insurers, finance, investment and property companies, and new layouts | `feature/quarterly-batch-b` | Done, 25 December 2026 |
| Fix: seven pages used an outdated financial year (`AAIC`, `AFAI`, `AMII`, `BACS`, `NBII`, `OEIO`, `OETI`) | `fix/latest-audited-year` | Done, 25 December 2026 |
| Phase 5, batch C: 8 companies whose year does not end in December (`AAIC`, `AFAI`, `AMII`, `BACS`, `NBII`, `OEIO`, `OETI`, `SAHS`). The other 14 companies have no filings for these quarters | `feature/quarterly-batch-c` | Done, live |
| Wrong statement figures (found by the outside review) | `fix/wrong-figures` | Done, 25 December 2026: 39 companies corrected, publish check 20 added |
| Insurance service result before reinsurance (`LIVA`, `DICS`, `OUIC`, `OQIC`, `AFIC`, `MCTI`) | `fix/insurance-service-result` | Done, 25 December 2026 |
| Net profit without discontinued operations (`OFMI`, `DFIN`, `GECS`) | `fix/discontinued-operations` | Done, 25 December 2026 |
| Figures for ordinary shareholders: EPS after perpetual bond interest (`NFCI`, `TFCI`, `TAOI`), no P/B with negative equity (`OFCI`), and perpetual bonds and preference shares in Enterprise Value (nine companies). IPO subscription levels with one decimal | `fix/ordinary-shareholder-figures` | Done, 25 December 2026 |
| Dividend payout ratio per ordinary share: 143 ratios of 50 companies | `fix/payout-ratio` | Done, 26 December 2026 |
| Comparison as a tab in Financials, new tab order, and leverage and loan stages of the five finance companies | `feature/comparison-tab` | Done, 26 December 2026 |
| Readable transcript summaries in light mode, and home page boxes of equal height | `fix/light-mode-and-home-boxes` | Done, 26 December 2026 |
| Screener: "BOND" tag next to the company name replaced by "Has bonds" under Total Debt | `fix/screener-bond-tag` | Done, 26 December 2026 |
| Matured, repaid and converted bonds separated from outstanding ones; new issues of `OAB` and `BKDB` added | `fix/matured-bonds` | Done, 26 December 2026 |
| The transcript workflow no longer lists bonds a company owns (`MCTI`) as its debt | `fix/enrichment-keeps-corrections` | Done, 26 December 2026 |
| Debt / EBITDA and interest coverage no longer cut to 200x (`MGMC`, `OETI`, `SAHS`) | `fix/debt-ebitda-cap` | Done, 26 December 2026 |
| Bank overdrafts taken off cash count as debt (`AACT`, `DBIH`, `GFIC`, `MGMC`, `NMWI`, `SPFI`) | `fix/netted-overdrafts` | Done, 26 December 2026 |
| Price box: change and volume of the day the share last traded, with "No trades since" | `fix/last-session-label` | Done, 26 December 2026 |
| MSX 30 line on the price chart, and 1M, 3M and 6M by calendar dates | `feature/msx30-chart-line` | Done, 28 December 2026 |
| Cloudflare Worker that starts the daily refresh on time | `feature/on-time-refresh` | Done, 28 December 2026. Worker and token set up by the owner; first real start due 29 December 2026 |
| A company that is searched or clicked opens on its Overview tab | `fix/search-opens-overview` | Done, 28 December 2026 |
| The owner's PDF "Oman Equities: 2026 in Review" on the landing page, marked "New" | `feature/review-2026-pdf` | Built, waiting for approval to merge |

## Step 0 findings (2026-12-24)

Coverage: 98 of 113 companies have FY2025 statements, 99 have 9M 2026, 13 have none.

Fixed in `fix/data-basis` (see CLAUDE.md for the rules now in force):
1. The "MSX 30 Index" chart line is not the official index. `sync_all_msx.py` averages today's 30 largest companies, the daily refresh does not update it, and its length differs from the price history for 40 companies. Removed until official data is sourced.
2. Bank cost-to-income is not on one basis: BKMB FY2025 (37.9%) leaves out impairment; BKMB's other periods and the other six banks appear to include it.
3. "1Y" returns use the first stored price, which is less than 330 days old for 13 active companies.
4. The daily MCD share-count check parses an HTML page as JSON, so it probably never works.
5. Source popups label every overview card "Calculated Formula", including reported figures.

Gaps by phase:
- Phase 1: no stored fields for capital adequacy, non-performing loans or contract expiry; sub-sector names are inconsistent. (Resolved in Phase 1: `data/sector_figures.json` and `PEER_GROUPS`.)
- Phase 2: VOES prices and EPS were already split-adjusted. (Resolved in Phase 2: filed figures are kept, and `scripts/corporate_actions.py` adjusts them once.)
- Phase 3: solved. MSX publishes daily MSX 30 and total return closes; they are stored in `data/indices.json`.
- Phase 4: solved. MSX's market summary gives the MSX 30, its change, turnover and date. Its combined news list refuses automated requests, so each company's own feed is read.
- Phase 5: Q1 and H1 results are not stored. (Resolved for the companies in `data/quarterly_list.json`.)

Node is now installed on the owner's Mac, and `npm test` runs the automated tests.

OQGN CapEx corrected in `fix/oqgn-capex` at the owner's request (CLAUDE.md section 6).

---

## Owner's brief (full text)

You are taking over "Oman Stock Intelligence" (https://oman-stock-intelligence.pages.dev), a personal, non-commercial site covering 113 Muscat Stock Exchange (MSX) companies. Another agent built it. Its main value is that every figure can be traced to an official source.

### STEP 0: UNDERSTAND FIRST, CHANGE NOTHING
1. Read CLAUDE.md if it exists, index.html, scripts/build.mjs, scripts/daily_price_refresh.py, scripts/sync_all_msx.py, .github/workflows/, data/index.json and data/BKMB.json, OTEL.json, VOES.json.
2. Run the existing build and publish checks.
3. Tell me how the project works, the check results, and any risks. Then wait for my OK.
4. After my OK, create a branch, save this whole brief as docs/ROADMAP.md, and create or update CLAUDE.md with the architecture, rules and special cases. Keep both up to date after every phase.

### HOW IT WORKS (verify this yourself)
- Static site. Data is in data/index.json (list and screener) and data/<TICKER>.json.
- Any push to main deploys to the live site through GitHub Actions.
- daily-price-refresh.yml runs at 11:45 UTC (15:45 Oman), Sunday to Thursday, and commits data/ to main as github-actions[bot].

### SPECIAL CASES THAT MUST SURVIVE
- P/E uses reported EPS. ROE uses profit attributable to shareholders (OTEL has large minority interests).
- EV = market cap + net debt + minority interest. Net cash reduces EV.
- VOES per-share figures are split-adjusted.
- AJSS and GECS book value per share takes account of preference shares (AJSP, GECP). OMVS excludes perpetual securities.
- BKMB shows both calculated ROE and the bank's reported ROE.
- Flags: dormant, staleQuote, oldFinancials, pbUnverified (UBAR), "Not meaningful" (SHPS, OFCI, HMCI).
- Blank CEO names are deliberate. Do not fill them from board secretary or other titles.
- Disclaimer, contact link and "Report an error" link stay on every page.
- Do not run sync_all_msx.py against the real data folder: a full sync may overwrite manual corrections. Test on a copy.

### RULES
- Work on ONE phase at a time. Use plan mode: show me the plan (sources, fields, files, unknowns) and wait for approval before coding.
- One branch per phase, such as feature/peer-comparison. Never commit directly to main or merge without my explicit approval.
- Before merging, pull the latest main so the daily price commit is not lost. Do not merge or push to main between 15:40 and 16:15 Oman time, Sunday to Thursday.
- For previews, build and serve the site locally and give me the link. Test desktop and phone widths, light and dark, OMR and USD, and check for console errors.
- Use only msx.om, mcd.om, official prospectuses, and company filings or websites. No third-party aggregators.
- Never guess, estimate or fill gaps with AI. Show "N/A" with the reason.
- Store for every new figure: value, unit, period or date, source URL, and "Reported" or "Calculated". Calculated figures need a formula popup.
- Request MSX and MCD pages slowly and cache downloads. Do not get around any restriction. If access is limited, stop and tell me.
- Use one shared calculation for page, screener and comparison.
- Write automated tests for calculations and add publish checks for each feature. Never weaken or skip a check to make a build pass.
- Do not add ratings, price targets, forecasts or sentiment.
- Do not change GitHub permissions, secrets, schedules or Cloudflare settings without asking. Never print or commit secrets.

### PHASE 1: PEER COMPARISON
- View at ?compare=BKMB,BKSB,NBOB for 2 to 5 companies, plus a "Compare" button on company pages suggesting peers from the same sub-sector.
- All: price and date, market cap, P/E, P/B, ROE, dividend yield, revenue growth, profit growth, 1Y return.
- Banks: loan growth, deposit growth, loan-to-deposit, cost-to-income, capital adequacy, non-performing loan ratio.
- Power and water: EV/EBITDA, net debt/EBITDA, interest cover, contract expiry.
- Other non-financial: EV/EBITDA, EBITDA margin, net debt/EBITDA.
- Show each figure's period and warn when periods differ. Show the peer median, leaving out N/A and "Not meaningful". Do not suggest dormant or preference shares.
- Check: every figure equals the company page.

### PHASE 2: CORPORATE ACTIONS AND DIVIDEND HISTORY
- Company page section for cash dividends, bonus shares, splits, rights issues, capital reductions and mergers.
- Fields: type, amount or ratio, announcement, approval, ex-, record and payment dates, status (Proposed / Approved / Paid / Cancelled), MSX disclosure link.
- Never treat proposed as paid. Keep interim, final and special separate; use "special" only if the filing does.
- Dividend chart by financial year with payout ratio.
- Adjust old EPS, DPS and prices for splits and bonus shares, labelled "Adjusted". First check which figures are already adjusted, so nothing is adjusted twice. Test case: VOES.
- Alert if issued shares change without a matching action.
- Check: yearly dividends equal the DPS shown, or the difference is explained.

### PHASE 3: IPO TRACKER
- Page for MSX listings since January 2022. Show me the proposed list before collecting details.
- Fields: company, sector, listing date, offer price, shares offered, percentage sold, amount raised, primary or secondary, selling shareholder, first-day close, current price, subscription level only if officially announced.
- Returns against offer price: first day, 1 month, 6 months, 1 year, since listing. Show price return and return including dividends separately, adjusted for splits and bonus shares. Compare with the MSX 30 over the same dates.
- Check: offer price x shares offered = amount raised, within rounding.

### PHASE 4: MARKET HOME PAGE
- Keep search at the top. Add MSX 30 level and change, top 5 gainers and losers, most traded by value, 52-week highs and lows, latest 10 disclosures, and sector performance.
- Show the trading date. Before the open, label figures "previous session".
- Exclude dormant, zero-volume and preference shares from movers. Minimum turnover OMR 1,000, stated on the page.
- Weight sectors by market cap and say so.
- Build it during the daily refresh. If it fails, keep the last good version, marked delayed, and do not block the price update.
- Check: every mover matches its company page.

### PHASE 5: STANDALONE QUARTERLY RESULTS
- "Quarterly" view in the Financials tab for the last 8 quarters: revenue or operating income, EBITDA (not banks or insurers), net profit, attributable profit, margins, change on the previous quarter and on the same quarter last year.
- Q1 reported; Q2 = H1 - Q1; Q3 = 9M - H1; Q4 = full year - 9M. Label the last three "Calculated".
- Subtract only income statement and cash flow items, never balance sheet items or EPS.
- Calculate EPS from attributable profit and weighted average shares, or show N/A.
- Use restated figures where available, with a "Restated" flag. Do not fill missing quarters. Handle year-ends other than December.
- Check: four quarters equal the audited full year. Do BKMB, OTEL, OQEP, OCAI and VOES first and show me before continuing.

### AT THE END OF EACH PHASE
1. Show what changed, and the test and publish-check output.
2. Say how many of the 113 companies have complete, partial or no data.
3. Give five figures checked against the original source, with links.
4. List anything you could not confirm. Do not call something done or verified unless you have tested it and can show the evidence.
5. Stop and wait for me to say "merge" and then "next".

Begin with Step 0 only.
