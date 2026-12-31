# Smart Trading Platform

A multipage [Streamlit](https://streamlit.io/) app for tracking Indian (NSE) stocks: a personal portfolio/order ledger, fundamentals scraped from [Screener.in](https://www.screener.in/), prices from Yahoo Finance, and a few scanner-style screens (52-week highs, ATH breakouts, quarterly results, IPOs).

This document covers the active app only. The `archived_pages/` and `New_folder_streamlit_deoply/` folders hold retired/experimental pages and are intentionally left out.

## Running it

```bash
pip install -r requirments.txt   # filename is spelled this way in the repo
streamlit run Main.py
```

This opens the app at `http://localhost:8501`. Streamlit builds the sidebar navigation automatically from the numbered files in `pages/` — `Main.py` is just the "Home" landing page.

Two things to know before running:
- `requirments.txt` lists `playwright`, which is only needed by a script that now lives under the excluded `archived_pages/Backup folder/` — you can skip `playwright install` unless you run that script directly.
- `psutil` and `requests` are imported directly (by page 17 and the NSE-scraping pages respectively) but aren't pinned in `requirments.txt` — they come in transitively with other packages, but install them explicitly (`pip install psutil requests`) if you hit an `ImportError`.

No `.env` file or API keys are required today — every external source (Screener.in, Yahoo Finance via `yfinance`, the NSE website) is scraped/called without auth. `.gitignore` already excludes `.env` in case one is added later.

## Project layout

```
Main.py                  Streamlit entry point / Home page
config.py                Single source of truth for every file & folder path
requirments.txt          Python dependencies (pip)
pages/                   One file per sidebar page (Streamlit convention: "N_Name.py")
pages/utils/             Shared backend modules used by the pages
Database/                Excel ledgers + the Screener fundamentals cache (SQLite)
Data/                    JSON fundamentals summaries + quarterly-results exports
Tickers/                 Input symbol lists (Excel) that drive which stocks get processed
charts/                  Generated candlestick chart images, one subfolder per feature
logs/                    Daily rotating app logs + swing-pipeline run log (gitignored)
last_week_data.py        Standalone script, run manually (not a Streamlit page)
LAst_week_stocks_hist/   Output of last_week_data.py
Top_movers_output/       Output of the archived "Top Movers" page
ATH_Breakout_Strategy_README.md   Deep dive on the ATH-breakout strategy used by page 14
```

### Pages

| Page | Purpose |
|---|---|
| `1_Dashboard.py` | Portfolio dashboard — reads `Database/Order_traction.xlsx` and `Dashboard.xlsx`, fetches live prices, shows holdings and investment totals. |
| `2_Trading.py` | Place and track buy/sell orders against `Database/Order_traction.xlsx`. |
| `3_Fund_Statment.py` | Charts the cash balance over time from `Database/Financial_statment.xlsx`. |
| `4_Top_5_Stocks.py` | Top-stocks screen with a chart gallery, volume indication, and the Screener fundamentals score. |
| `5_IPO_Stocks_charts.py` | Chart gallery for IPOs: select one or more years and/or months of the issue end date, then generate and browse the charts of that selection. |
| `5_Upcoming_IPOs.py` | Lists upcoming IPOs by calling the NSE API directly (note: both page 5s exist and show side by side in the sidebar — an existing quirk, not a bug). |
| `7_Stock_Analysics.py` | Single-stock deep dive: Screener financials, growth/margin metrics, and the 7-point scorecard for one ticker. |
| `14_52W_High_ATH_Breakout.py` | NSE 52-week-high screen plus the week-4/week-8 ATH breakout analysis (see `ATH_Breakout_Strategy_README.md`). |
| `15_Quarterly_Results_Hub.py` | Pick a date/date-range, pull every company that declared NSE results, compare each against its baseline quarter, export to Excel, show chart gallery. |
| `16_Screener_Database.py` | Admin UI for the Screener fundamentals database — bulk fetch/refresh financials, scores and prices; browse, filter and chart everything stored. |
| `17_Swing_Data_Pipeline.py` | Start, monitor and stop the sibling swing-trading project's data pipeline as a background process. |
| `18_Result_Predictions.py` | Locked M1 predictions of next quarter's sales and net profit with 1, 2 and 3 SD ranges, compared with each result by date. Starts the sibling `forecasting` project's daily check and predictions in the background. |

### `pages/utils/` (shared backend)

| Module | Responsibility |
|---|---|
| `stock_utils.py` | Screener.in scraping, scorecard calculation, symbol cleaning — used by most pages. |
| `screener_db.py` | SQLite cache (`Database/screener_fundamentals.db`) in front of Screener.in + Yahoo Finance; see below. |
| `Stock_price.py` | Live price lookups for the dashboard/trading pages. |
| `Financial_statment.py` | Helpers for the fund-statement page. |
| `nse_52w_high.py` | Fetches and stores the NSE 52-week-high universe. |
| `ath_breakout.py` | Shared ATH-breakout week-4 analytics and charts (pages 14, and the archived page 13). |
| `quarterly_results.py`, `quarterly_views.py` | Backend and UI/Excel-export logic for the Quarterly Results Hub. |
| `stock_chart_gallery.py`, `stock_chart_generator.py`, `price_charts.py` | Candlestick chart generation for the various galleries. |
| `page_ui.py` | Small shared UI widgets (step cards, flash messages) used by the step-by-step pages (14, 16, 17). |
| `swing_pipeline.py`, `swing_pipeline_runner.py` | Launch/monitor/stop the sibling swing project's pipeline as a subprocess. |
| `result_predictions.py`, `result_prediction_charts.py` | Read-only access to the forecasting project's database, and the charts of page 18. |
| `forecast_runner.py` | Start the forecasting project's commands as a subprocess and follow their log (page 18). |
| `logging_config.py` | Sets up the daily rotating logger used across the app (`logs/stock_dashboard_YYYYMMDD.log`). |

## `config.py`

Every path in the app is built from `PROJECT_ROOT` (the folder holding `config.py`), so the app works regardless of the current working directory or machine. **To move a folder, change its path in `config.py` only** — nothing else should hardcode a path.

It also points at a **sibling project**, `swing_trading_stragey_no11` (`config.WORKSPACE_ROOT.parent`'s neighbor), for:
- `SWING_PYTHON` — that project's own virtualenv, used to run its pipeline in isolation from this app's dependencies.
- `DB_25Y_PATH` / `DB_52W_PATH` — two SQLite price databases that live in that project, read by page 14 (and the archived page 13).

Page 18 uses a second sibling, `forecasting` (`FORECASTING_DIR`): it reads `database/all_stocks.db` there and runs its commands with `venv_for_agent`. Without that database the page opens empty and asks you to add stocks.

Page 17 (and the ATH-breakout pages) will fail if that sibling project isn't present on disk at the expected location.

## The Screener fundamentals database

`Database/screener_fundamentals.db` (SQLite) is a cache in front of Screener.in financials/scorecards and Yahoo Finance prices, implemented entirely in `pages/utils/screener_db.py`. It's written in three ways:

1. **Explicit UI** — page 16 has dedicated "Fetch from Screener" and "Update prices" buttons.
2. **Automatic, on page view** — page 7 refreshes a symbol if its stored data is more than a day old; page 4 refreshes any symbol stale by more than a week — both as an incidental side effect of loading the page.
3. **CLI**, run from `Trading_platform/`:
   ```bash
   python -m pages.utils.screener_db Tickers/Tickers_nifty_500.xlsx --max-age-days 7
   python -m pages.utils.screener_db Tickers/Tickers_nifty_500.xlsx --prices
   ```

## Known gaps

- No automated test suite exists yet.
- No CI/lint config exists; there's no enforced formatter or linter currently wired up.
- Scraping Screener.in and the NSE website has no retry/backoff beyond what's described above — both sources can change markup or rate-limit without notice, which is the most likely source of breakage.
