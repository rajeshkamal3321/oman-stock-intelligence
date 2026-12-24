# CLAUDE.md — Oman Stock Intelligence

Guidance for coding agents working in this repository.

**Read `docs/ROADMAP.md` first.** It holds the owner's full brief, the phase plan and the current status. Update both files after every phase.

## 1. What This Project Does
**Oman Stock Intelligence** (`https://oman-stock-intelligence.pages.dev`) is a personal, non-commercial, static equity intelligence dashboard covering **113 Muscat Stock Exchange (MSX) listed SAOG companies** in OMR (with an OMR | USD toggle).

Features:
- Google-style landing page with company search and full-page **Screener**
- **Compare** page (`?compare=BKMB,BKSB`, 2 to 5 companies) and a Compare button on company pages
- Per-company tabs: **Overview** (price, 52W range, returns, KPI cards, chart, disclosures), **Financials** (P&L, Balance Sheet, Cash Flow, Key Stats & Ratios, Debt & Borrowings), **Governance & Ownership**, and **Filings & Audit Trail** (includes **Earnings Discussion & Call Recordings** capped at 4 most recent sessions with machine-generated transcripts & Gemma 4 summaries)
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
│   ├── sector_figures.json           # Bank capital/bad-loan ratios and power contract expiries, entered from filings
│   ├── earnings_transcripts.json     # Cached transcripts & summaries keyed by `yt:<id>` or URL
│   └── skipped_transcripts.json      # Log of skipped/unavailable/403/timeout recordings
├── .github/workflows/
│   ├── daily-price-refresh.yml       # Scheduled Mon-Thu+Sun 11:45 UTC (15:45 GST) price refresh
│   ├── sync-msx.yml                  # Push/manual deploy (NO schedule; shares concurrency group)
│   ├── transcribe-earnings.yml       # Weekly zero-credit transcription runner
│   └── enrich-ai-profiles.yml        # Optional AI profile enrichment
├── tests/                            # `npm test`: calculations, publish checks, overview card sources
├── docs/ROADMAP.md                   # Owner's brief, phase status and Step 0 findings
├── src/                              # Tailwind CSS source
├── wrangler.toml                     # Cloudflare Pages config
└── CLAUDE.md                         # This file
```

### How the page works
- `index.html` reads `?ticker=<SYM>` and `?view=screener`; otherwise it shows the home page. Theme and currency are saved in `localStorage` (`cv-theme`, `cv-currency`).
- Data is stored in OMR. USD is converted in the browser at the fixed peg, 1 OMR = 2.6008 USD.
- Overview ratios are stored as text cards in `valuation[]`. The daily refresh recalculates price-based cards and copies them to `screener`.
- `openFinSourceModal` shows the source of a statement figure; `openKpiSourceModal` shows an overview card's source; `resolveCardBasis` decides whether it is Reported or Calculated and which period's filing to link; `openReturnSourceModal` shows a return's dates and prices.
- Comparison: the code between `// compare:start` and `// compare:end` reads the company page's own cards and rows and never recalculates. `withSectorFigures` adds `data/sector_figures.json` to a company when it loads. Peers are active ordinary shares in the same sub-sector, closest in market cap; `PEER_GROUPS` puts `PHPC` with the power companies and `LIVA` with the insurers.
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
- `contracts.<TICKER>`: `until`, `value` (shown), `basis`, `formula` (if Calculated), `period`, `asOf`, `note`, `pdf`, `page`, `url`; or `until: null` with a `reason`

### `data/<TICKER>.json`
- Core: `ticker`, `name`, `isin`, `sector`, `sectorGroup`, `market`, `securityType`, `ceo`, `website`, `msxUrl`, `auditor`, `faceValue`, `highlights[]`
- Quotes & dates: `price`, `prevClose`, `dayChange`, `dayChangePct`, `volume`, `volumeRaw`, `turnover`, `turnoverOmr`, `volatility` (annualized 1Y from `series.prices`), `marketCapOmr`, `marketCapFmt`, `low52w`, `high52w`, `dpsOmr`, `dividendYieldPct`, `priceDate` (MSX trading date from `series.fullDates[-1]`), `lastUpdated` (download time in `GST`), `dormant` (`bool`), `staleQuote` (`bool`, last trade > 30 days ago), `oldFinancials` (`bool`), `paidAboveEarnings` (`bool`), `pbUnverified` (`bool`)
- Raw EV fields: `netDebtNumeric`, `minorityInterestNumeric`, `evNumeric`
- `series`: `dates`, `fullDates` (**not** `rawDates`), `prices`, `volumes`, `sma50`, `sma200`
- `returns`: `asOf` plus `1m`/`3m`/`6m`/`1y`, each `{pct, targetDate, baseDate, basePrice}` or `{pct: null, reason}`. Price only, split-adjusted. The start is the last close on or before the calendar date, at most 30 days older. Page, screener, PDF and CSV only display these values.
- `shareCountFlag` (only when MCD's issued shares differ from `sharesOutRaw`): `stored`, `mcd`, `checked`, `sourceUrl`
- `valuation[]`: overview KPI cards (`label`, `value`, `sub`, `status`, and `reason` when there is no current price)
- `statements`: `periods[]`, `periodSources` (exact MSX filing URLs per period), `incomeStatement[]`, `balanceSheet[]`, `cashFlow[]`, `keyStats[]`
- `governance`: `board[]`, `management[]`, `ownership`
- `disclosures[]`, `filings[]`, `debtProfile`, `earningsDiscussions[]` (capped at 4 newest-first; includes `links[]`, `transcript`, `transcriptSource`, `transcriptLang`, `summary`, `summarySource`)

---

## 4. Daily Refresh & Deployment

1. **Scheduled daily refresh (`.github/workflows/daily-price-refresh.yml`):**
   - Runs **Sunday–Thursday at 11:45 UTC (15:45 Oman GST)** after MSX market close (also supports manual `workflow_dispatch`).
   - Runs `python3 scripts/daily_price_refresh.py` (`max_workers=4`, retries with backoff) against:
     - `https://www.msx.om/snapshot.aspx/company` (live quotes, volume, turnover)
     - `https://www.msx.om/company-chart-data.aspx?s=<SYM>` (rolling 1Y chart history; no invented days)
     - Best-effort `mcd.om` `ListedInstrumentsInfo` share-count check: a difference is only flagged on the company page. Market cap keeps the stored count until the owner reviews it.
   - Runs `npm test` (every deploying workflow does) and **all publish checks** in both `daily_price_refresh.py` and `scripts/build.mjs`.
   - Commits updated `data/` back to `main` (`permissions: contents: write`) and deploys `dist/` to Cloudflare Pages.
   - Shares `concurrency: { group: msx-deploy, cancel-in-progress: false, queue: max }` with all other workflows (`queue: max` keeps every waiting run).

2. **Push / manual deploy (`.github/workflows/sync-msx.yml`):**
   - `schedule:` has been **removed** so it cannot race with `daily-price-refresh.yml`.
   - On `push` to `main`, skips `sync_all_msx.py`, runs `npm run build` (including all publish checks), and deploys `dist/` to Cloudflare Pages.
   - Only run `sync-msx.yml` via `workflow_dispatch` when doing a full filing/governance/statement resync. The full sync does not reproduce the section 6 corrections, so check 10 blocks its deploy until they are re-applied.

3. **Transcripts & AI enrichment (`transcribe-earnings.yml` weekly, `enrich-ai-profiles.yml` quarterly):**
   - Never run `sync_all_msx.py`: it drops the manual corrections in section 6. They run `python3 scripts/apply_enrichment.py`, which edits only transcripts/summaries, overview text, governance and debt-note fields, then runs the publish checks (`--dry-run` previews).
   - A blank `ceo` stays blank, and transcripts whose link is shared by several discussions are not attached.
   - Both share the `msx-deploy` concurrency group.

---

## 5. Publish Checks (Hard Fail — Blocks Deploy)
Both `scripts/build.mjs` and `scripts/daily_price_refresh.py` enforce:
1. **Company count:** `data/index.json.companies.length >= 113` (blocks partial MSX drops like the Dec 22 15-company overwrite).
2. **Plausible P/B:** `screener.pb <= 50` (catches 1,000x BVPS unit errors).
3. **Page ↔ Screener parity:** `pe` (tol `0.05`), `roePct` (tol `0.2`), `pb` (tol `0.05`, skipped when `pbUnverified`).
4. **Price / BVPS consistency:** `|price / displayedBVPS - displayedPB| <= max(0.05, 0.04 * displayedPB)` (skipped when `pbUnverified`).
5. **52-week range:** For active (`!dormant`) stocks with `price > 0`, `low52w <= price <= high52w`.
6. **Enterprise Value formula:** For active stocks with raw EV fields, `EV == marketCap + netDebtNumeric + minorityInterestNumeric` (within `max(1000, 1%)`).
7. **Returns:** 1M/3M/6M/1Y start from the last close on or before the calendar date (at most 30 days older), match their prices within `0.15`, and equal the screener. Every N/A has a reason, and N/A is rejected when a usable price exists.
8. **Daily change parity:** For active stocks with `volume > 0`, `price > 0`, `prevClose > 0`, `|round(price - prevClose, 3) - dayChange| <= 0.002`.
9. **No third-party CDNs** in `index.html` (all vendor JS/fonts self-hosted).
10. **Manual corrections present:** every correction listed in `scripts/manual_corrections.json` must be in the data (blocks a full sync that dropped them). Edit that file when retiring a correction.
11. **Bank ratios:** cost-to-income = (total operating expenses − impairment) ÷ operating income for all seven banks and every period; operating income − total operating expenses = profit before tax.
12. **Dormant shares:** Market Cap and Enterprise Value cards say when the share last traded.
13. **Sector figures:** all seven banks have both ratios for FY2025 and the latest interim period, and every power and water company has a contract expiry or a reason. Each figure has a unit, basis, PDF page and that period's MSX link.
14. **Comparison:** every compared figure equals the company page and the screener and has a period; every gap has a reason.

`daily_price_refresh.py` restores all data files if the refresh or any check fails.

---

## 6. Manual Corrections & Special Cases
- **`VOES` (Voltamp) share split:** 10:1 split (`faceValue OMR 0.010`). Overview EPS must match split-adjusted statement EPS (`OMR 0.0153`, never pre-split `0.153`).
- **Bank cost-to-income:** filings include impairment in "Total operating expenses". Store the filed total in `opEx`, the impairment in `impairment`, and let `shared_calc.py` subtract it. Never store a cost total that already leaves it out (`BKMB` FY2025 used to).
- **`OTEL` (Omantel) minority interest:** Consolidated FY2025 net profit (`OMR 371M`) includes ~`OMR 282.6M` belonging to minorities. **P/E** uses `price / Basic EPS` (`0.118`), **ROE** uses `EPS × shares / attributable equity`, **EV** includes Minority Interest (~`OMR 2.27B`), and the Net Profit card is labeled **`Net Profit — Group (FY2025)`**.
- **Preference shares (`securityType: "preference"`):** `GECP`, `AJSP`, `OOMP`, `SOMP`. **Liquidation (`securityType: "liquidation"`):** `ABHS`, `ABMI`, `HECI`, `KPCS`, `OMCI`, `OSCI`.
- **`AJSS`, `GECS`, `OMVS` book value:** `totalEquity` includes preference shares (`AJSS`/`GECS`) or perpetual Tier-1 securities (`OMVS`, `OMR 110.72M`). Displayed BVPS uses ordinary-shareholder equity (`0.196`, `0.095`, `0.225`).
- **`OQGN` CapEx:** property purchases plus "Purchase of other long-term assets" (`FY2025` `OMR 109.42M`), never net investing cash flow. The filed lines are in `capexParts` in `generate_data.py`.
- **Contract expiries:** `SUWP`, `BATP` (31 Mar 2043) and `PHPC` (31 Mar 2044) use the contracts signed in April 2026, not the older dates in their FY2025 reports. `BWPC` is `N/A`: its filings give the term but no start or end date.
- **`OQIC`:** Corrupt `Q26_CUR.nav` (held P/B `0.76`) cleared to `null`; uses FY2025 BVPS (`0.2525`).
- **`FINC` / `SHPS`:** `Q26_CUR.nav` corrected from attributable equity / shares (`0.084` / `0.298`). Never hardcode `SHPS` `0.298` — read from `statements.balanceSheet` `nav`.
- **`SHPS` & `OFCI` outliers:** `SHPS` (`P/E 0.31x`, `ROE 520%`, extraordinary profit) and `OFCI` (`ROE -400.1%`, near-zero/eroded equity) display **`Not meaningful`** and are `null` in `screener`.
- **`HMCI`:** its EV/EBITDA was `Not meaningful` (negative EV). While it is dormant, price-based cards show `N/A` with `No current price: last traded 2011-07-11` (all dormant shares work this way).
- **`UBAR` unverified P/B:** `pbUnverified: true`; reported BVPS (`0.051`) implies ~54.5M shares vs. MSX's `80.02M`. Marked **`Unverified: share count differs from filing`** and `screener.pb = null` until Q3 2026 filing is verified.
- **`OEIO` & `HECI` old financials:** Latest audited FY is `FY2023`; flagged `oldFinancials: true`, shown with `OLD` badge in Screener, and **excluded from the High Dividend preset**.
- **`BKMB` (Bank Muscat) ROE:** Displays **`11.2% (Calc)`** (`Closing eq.`) alongside **`Bank reported: 13.57% (AR 2025)`** (average equity basis).
- **Net-cash Enterprise Value (24 companies, e.g. `OMIF`, `OCAI`, `SPSI`, `AJSS`, `HMCI`):** Always compute EV from raw numeric `netDebtNumeric` (never regex-parsing `"-OMR ..."` text). Negative EV displays **`EV/EBITDA: Not meaningful`**.
- **Dormant & stale shares:** Detection uses `series.fullDates[-1]` (NOT `rawDates`). `ABHS` (`2007-10-02`), `OMCI` (`2017-11-19`), `GSCI` (`2020-09-09`), `HMCI` (`2011-07-11`), `UBAR` (`2022-03-30`), `ORIC` (`2024-05-09`), `CGPI` (`2010-08-15`), `OFII` (`2014-06-12`) show **`Last traded: <date>`** / **`No recent trade`**, `price = 0.0`, `marketCap = —`, and price-based cards (EV, P/E, P/B, EV/EBITDA, yield) show `N/A`. A share that trades again stops being dormant automatically. Zero-volume sessions show `dayChange = 0.0`.
- **CEO corrections (10 tickers):** Cleared `ceo` to `""` (`"Not disclosed"`) for `DBCI`, `GHOS`, `GICI`, `HECI`, `NRED`, `OEFI`, `OFCI`, `OMRF`, `PRFD`, `SAHS` where the person listed was Board Secretary, CFO, or Interim Management Committee.
- **Disclosures & labels:** No `"Bullish"` tags (all neutral), `"Public Float"` renamed **`"Holders Under 5%"`**, no `"Flagship"` / `"Flagship 8"` UI labels, **`Paid above earnings`** flag only when `DPS > EPS * 1.05` (excludes rounding cases like `ASCO`).
- **Pre-open `dayChange`:** When `volume > 0` and MSX returns `PrevClose == LTP`, compute `prevClose`, `dayChange`, and `dayChangePct` from `series.prices[-2]` → `new_p`.
- **`NBOB` Tier 1 bonds:** the FY2025 note lists four issues. April 2021 (`OMR 115.5M`) is shown with zero outstanding because the Q3 2026 filing shows it was repaid; the other three match the `OMR 282.8M` Tier 1 balance.
- **Bank Muscat & BKSB & OQEP discussion links:** `BKMB` links live on `bankmuscat.om/.../presentation.aspx`; `BKSB` uses `me-qr.com` shortlinks resolved in `sync_all_msx.py`; `OQEP` PDFs embed YouTube URLs inside QR codes.

---

## 7. Known Problems
- **No market index line:** the old "MSX 30" chart line was home-made and has been removed. Add one only from official index data.
- **Other companies' CapEx** uses the property purchase line only. Spending filed as "other long-term assets" is counted only for `OQGN`; the others have not been reviewed.
- **`OFCI` P/B** (7.00x) uses FY2025 book value (`0.003`); its 9M 2026 book value is negative (`-0.005`). Not changed; for the owner to decide.
- **Capital adequacy and bad-loan ratios** start at FY2024. Ahli Bank's notes are page images, so read them by eye.
- **Chart range buttons** (1M/3M/6M) show a number of trading days, while the returns use calendar dates.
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
2. **Official sources only.** Primary data must come from `msx.om`, `mcd.om`, or official company websites/filings. Do not use proxies or disguised requests to bypass restrictions.
3. **Never push between `15:40` and `16:15` Oman time (`GST`, `UTC+4`)** on Sun–Thu, so the scheduled `15:45 GST` `daily-price-refresh.yml` run executes cleanly without git race conditions.
4. **Always run publish checks** before deploying. Do not deploy or push if any check fails.
5. **Never commit passwords, tokens, API keys, or secrets.**
6. **Keep disclaimers & contact links intact:** Short disclaimer visible in footer & all PDF/CSV/JSON exports; full disclaimer in About modal; contact `omanstockintelligence@gmail.com`.
7. **One phase at a time.** Show a plan and wait for the owner's approval before coding. Use one branch per phase, never commit directly to `main`, and never merge without explicit approval.
8. **Never run `sync_all_msx.py` against the real `data/` folder.** Test on a copy.
9. **Label every new figure:** value, unit, period or date, source URL, and "Reported" or "Calculated" (with a formula popup). Show `N/A` with the reason when a figure is missing.
10. **One shared calculation** for page, screener and comparison. Add tests and publish checks for each feature, and never weaken a check to make a build pass.
11. **Request MSX and MCD pages slowly** and cache downloads. If access is limited, stop and tell the owner.
12. **No ratings, price targets, forecasts or sentiment.**
13. **Ask before changing** GitHub permissions, secrets, schedules or Cloudflare settings.
