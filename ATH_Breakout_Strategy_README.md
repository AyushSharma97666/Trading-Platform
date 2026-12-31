# ATH Breakout — Week-4 Strategy

A swing-trading screen for NSE stocks. It finds stocks whose **weekly close broke their all-time high (ATH)** a few weeks ago, then uses how they behaved since the breakout to decide whether to hold or exit.

Two Streamlit pages implement it:

| Page | Stock universe | Price data |
|---|---|---|
| **13 · ATH Breakout Week4** | The 544 stocks in the 25-year database | `stock_market_25_Years.db` |
| **14 · 52W High ATH Breakout** | NSE stocks that made a 52-week high recently | `stock_market_52w_high.db`, downloaded by the page |

Both pages run the same screen, from the same code.

---

## 1. The strategy

All prices are **weekly closes** (daily data grouped into weeks ending Friday).

1. **Breakout.** A stock's weekly close goes above every earlier weekly close. That close is the **breakout price**. A stock can break out many times.
2. **Week-4 check.** Four weeks after the breakout:
   - close **at or above** the breakout price → **hold** (passed);
   - close **below** the breakout price → **exit**, likely a failed breakout.
3. **Week-8 check.** A close **at least 2% above** the breakout price at week 8 strengthens the case.
4. **Strong Hold** (the outcome being predicted): the stock closed above the breakout price in **at least 20 of the next 24 weeks**.

### Why week 4

About half of all breakouts fail at once: 48% close below the breakout price the very next week. By week 4, most of those failures have shown themselves, while the strong runs are still early.

---

## 2. Historical performance

The research behind the strategy is in `swing_trading_stragey_no11/analysis_folder/week4_analysis/`.

### All breakouts, 2001–2026

38,353 breakouts across 544 NSE stocks.

| | Passed week 4 (57%) | Failed week 4 (43%) |
|---|---|---|
| Became a Strong Hold | **64.2%** | 14.3% |
| Median best gain within 24 weeks | 29.5% | 11.0% |
| Mean best gain within 24 weeks | 47.4% | 22.2% |
| Median worst drop within 24 weeks | −2.5% | −13.3% |

The bigger the gain at week 4, the more likely a Strong Hold:

| Gain at week 4 | Strong Hold rate |
|---|---|
| Below −10% | ~2% |
| −5% to 0% | ~22% |
| 0% to 2% | ~45% |
| 2% to 5% | ~55% |
| 5% to 8% | ~64% |
| 8% to 12% | ~71% |
| 12% to 20% | ~77% |
| Above 20% | ~86% |

### A trade you could actually take

The figures above measure gains from the breakout price, but you only buy at week 4. From the 7,769 events in 2020–2026 that passed week 4, **buying at the week-4 close and selling at the week-8 close** made:

- a **median of +2.1%** (mean +3.5%) per trade;
- a **58.6%** win rate.

| Breakout year | Median week 4→8 return | Win rate |
|---|---|---|
| 2020 | +1.5% | 55% |
| 2021 | +3.1% | 62% |
| 2022 | +0.3% | 51% |
| 2023 | +4.2% | 69% |
| 2024 | +0.9% | 53% |
| 2025 | +1.0% | 58% |
| 2026 | +1.0% | 39% |

Returns depend heavily on the market: good in bull years, close to flat in weak ones.

### Read these numbers with care

- **"Best gain" is the top price reached** within 24 weeks, measured from the breakout price. It is not a return you could lock in.
- **The Strong Hold rate partly measures itself.** Being above the breakout at week 4 already counts toward the 20 weeks.
- **Some large winners are data errors,** probably unadjusted stock splits (for example KPIL rising 40× in one week). They inflate the mean gains.
- **Events overlap.** Each week of a run of new highs counts as a separate breakout.
- **Survivorship bias.** The stock list is today's, so companies that collapsed or were delisted are missing.

Use the historical figures as **rough odds for comparing stocks**, not as expected returns.

---

## 3. Page 13 · ATH Breakout Week4

Runs the screen on the 25-year database. File: `pages/13_ATH_Breakout_Week4.py`.

### Settings

| Setting | Default | What it does |
|---|---|---|
| ATH break made N weeks back | 2, 3, 4 | Which breakouts to show, by weeks since the breakout (1–8). |
| Min. weeks of history before a break counts | 52 | Stops newly listed stocks counting as breakouts in their first weeks. |
| Status | all | Filter by status (see below). |
| Use completed weeks only | on | Ignores the current, unfinished week so only final weekly closes are used. |
| Hide stocks that made a newer ATH since | off | Keeps only stocks whose latest breakout is the one shown. |
| Sort by, Candle interval, Chart lookback, Charts per page | — | Chart display options. |

### Status

| Status | Meaning |
|---|---|
| Hold — passed W4 | 4+ weeks since breakout, and at or above the breakout price at week 4. |
| Exit — failed W4 | 4+ weeks since breakout, and below the breakout price at week 4. |
| Watching — above | Week 4 not reached yet; currently above the breakout price. |
| Watching — below | Week 4 not reached yet; currently below the breakout price. |

Each stock appears once, using its **earliest** breakout inside the chosen window.

### Output

- **Data freshness:** latest daily bar, the week the screen uses, and tickers skipped because their data is out of date (no bar in the last 4 days).
- **Summary:** stocks found, how many broke out 2, 3 and 4 weeks back, and how many are still above their breakout.
- **Table**, with these columns:
  - breakout week and price, latest weekly close
  - gain, best gain and worst drop since the breakout
  - weeks closed above the breakout
  - week-4 check, and week-8 check (at least +2%)
  - **Hist Strong Hold %**: the share of past breakouts with the same weeks since breakout and a similar gain that became Strong Holds, with the sample size
  - weeks since the stock's latest new high, and a Screener.in link
  - a CSV download
- **Charts:**
  - gain since breakout, per stock;
  - each stock's price path since its breakout, against the historical median paths for Strong Holds and for the rest;
  - Strong Hold rate by gain at week *k*;
  - a candlestick chart per stock (weekly or daily), with volume, the breakout price, the previous high, a marker on the breakout week, and the period since shaded.

---

## 4. Page 14 · 52W High ATH Breakout

Builds its own stock universe from NSE's 52-week-high lists, downloads the prices, then runs the same screen. File: `pages/14_52W_High_ATH_Breakout.py`.

Any stock that breaks its all-time high also makes a 52-week high, so the 52-week-high list is a natural place to look for breakouts. It also covers stocks the 25-year database does not hold.

### Step 1 — Fetch NSE list

| Setting | Default | What it does |
|---|---|---|
| 52-week high made within last N weeks | 6 | Keep this above the largest "weeks back" you screen for (4 by default). |
| Series | EQ | Main board; BE (trade-for-trade) is optional. |
| Add today's live list | on | Adds stocks making a 52-week high today. |
| Equities only | on | Drops ETFs and funds. Liquid ETFs, for example, make a new high almost every week. |

Sources:

| Source | URL | Used for |
|---|---|---|
| Daily 52-week high/low file | `https://nsearchives.nseindia.com/content/CM_52_wk_High_low_DDMMYYYY.csv` | Every security's 52-week high **and its date**, so recent highs from past weeks are found, not just today's. The page walks back up to 10 days to find the latest published file. |
| Live 52-week-high list | `https://www.nseindia.com/api/live-analysis-data-52weekhighstock` | Today's new highs. |
| Equity master list | `https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv` | Company names, and the ETF filter (it lists company shares only). |

Each fetched list is saved in the database, so reopening the page uses the last list without fetching again.

### Step 2 — Download / update price data

- Stocks with no stored prices get their **full history** from Yahoo Finance (`SYMBOL.NS`, adjusted prices).
- Stocks already stored are **topped up** from 7 days before their last bar.
- **Full refresh** re-downloads full history for every stock.

The first download of about 400 stocks takes roughly 3 minutes; later top-ups take about 30 seconds. Stocks Yahoo does not carry, such as some very recent listings, are listed as failed and left out.

### Step 3 — ATH breakout screen

The same screen as page 13, limited to the stocks in the current list.

**Historical base rates from** chooses where the Strong Hold odds come from:
- **25-year DB (544 stocks)**, the default: a larger, steadier sample.
- **This 52-week-high universe:** odds from the downloaded stocks' own history.

---

## 5. Data

| Database | Location | Filled by |
|---|---|---|
| `stock_market_25_Years.db` | `swing_trading_stragey_no11/data/` | The swing-trading project's update job |
| `stock_market_52w_high.db` | `swing_trading_stragey_no11/data/` | Page 14 |

Both databases use the same tables:

- `stocks` — ticker, company name.
- `historical_prices` — daily open, high, low, close and volume per ticker.

`stock_market_52w_high.db` also has `nse_52w_high_list`, one row per stock per fetched list.

Page 14 never writes to the 25-year database.

---

## 6. Weekly routine

1. **After the Friday close**, update the price data:
   - page 13: run the swing-trading project's update job;
   - page 14: click **Fetch NSE list**, then **Download / update price data**.
2. Open the page with **Use completed weeks only** on.
3. Act on the **Status** column:
   - **Hold — passed W4:** candidate to hold or enter. Higher **Hist Strong Hold %** is better.
   - **Exit — failed W4:** likely failed breakout.
   - **Watching:** recheck when the stock reaches week 4.
4. At week 8, check **W8 Check (≥2%)**.

---

## 7. Running the app

```bash
cd Trading_platform
streamlit run Main.py
```

The pages appear in the sidebar as **ATH Breakout Week4** and **52W High ATH Breakout**.

Required packages: `streamlit`, `pandas`, `numpy`, `plotly`, `requests`, `yfinance`.

---

## 8. Code

| File | Contents |
|---|---|
| `pages/13_ATH_Breakout_Week4.py` | Page 13 (a short wrapper). |
| `pages/14_52W_High_ATH_Breakout.py` | Page 14: NSE list, price download, then the screen. |
| `pages/utils/ath_breakout.py` | Shared screen: weekly bars, breakout detection, historical odds, status checks, table and charts (`render_screen`). |
| `pages/utils/nse_52w_high.py` | NSE list fetching, database setup and the Yahoo Finance download. |

Strategy constants are at the top of `pages/utils/ath_breakout.py`:

| Constant | Value | Meaning |
|---|---|---|
| `WEEK4_CHECK` | 4 | Week of the main check. |
| `WEEK8_CHECK`, `WEEK8_MIN_GAIN` | 8, 2.0 | Week-8 check and its minimum gain (%). |
| `LOOKAHEAD_WEEKS` | 24 | Weeks used to judge a Strong Hold. |
| `STRONG_HOLD_MIN_WEEKS` | 20 | Weeks above the breakout needed for a Strong Hold. |
| `STALE_AFTER_DAYS` | 4 | Tickers with no newer bar are skipped as out of date. |

---

## 9. Limitations and next steps

- **No full backtest yet.** A realistic one would buy at the week-4 close, use a stop-loss and a fixed exit (for example week 12 or 24), allow one open trade per stock, clean split errors, and compare against the Nifty 500.
- **Price adjustments.** Yahoo prices are adjusted for dividends and splits, and a top-up does not rewrite older rows. Use **Full refresh** now and then on page 14.
- **NSE access.** NSE can block or rate-limit automated requests. If a fetch fails, wait a minute and try again.
- **Market regime matters.** In a falling market most breakouts fail the week-4 check. The rule keeps you out, but there will be few trades.
