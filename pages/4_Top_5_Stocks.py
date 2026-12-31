import requests
import pandas as pd
import time
import yfinance as yf
import matplotlib.pyplot as plt
import mplfinance as mpf
import datetime as dt
import os
import streamlit as st

import pages.utils.stock_utils as stock_utils
import pages.utils.screener_db as screener_db
import config
from pages.utils.price_charts import PLOTLY_CONFIG, candlestick_chart


time_now = dt.datetime.now().date().strftime("%d-%B-%Y")
#folder_path = f'C:\\Users\\aysharma\\Desktop\\Self_v1\\Trading_platform\\Charts_Top5Stocks'
folder_path = str(config.TOP5_CHARTS_DIR)

YEAR_HIGH_RATIO = 0.90

# UI data sources
SOURCE_52_WEEK_HIGH = "52 Week High (EQ)"
SOURCE_INDEX = "Index (NIFTY 500)"


# NSE "New 52 Week High/Low" page (Equity market watch)
NSE_BASE_URL = "https://www.nseindia.com"
NSE_52W_HIGH_PAGE = f"{NSE_BASE_URL}/market-data/52-week-high-equity-market"
NSE_52W_HIGH_API = f"{NSE_BASE_URL}/api/live-analysis-data-52weekhighstock"

NSE_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
    "Accept": "application/json, text/plain, */*",
    "Referer": NSE_52W_HIGH_PAGE,
}

# Column labels for the on-screen table
DISPLAY_COLUMNS = {
    "symbol": "Symbol",
    "Company": "Company",
    "series": "Series",
    "ltp": "LTP",
    "lastPrice": "Last Price",
    "prevClose": "Prev Close",
    "previousClose": "Prev Close",
    "pChange": "% Change",
    "change": "Change",
    "new52WHL": "New 52W High",
    "prev52WHL": "Prev High",
    "prevHLDate": "Prev High Date",
    "yearHigh": "52W High",
    "yearLow": "52W Low",
    "Volume_Indication": "Volume Indication",
    "Score": "Score",
}

# Preferred column order for the on-screen table (only present ones are kept)
DISPLAY_COLUMN_ORDER = [
    "symbol", "Company", "series", "ltp", "lastPrice", "previousClose",
    "prevClose", "pChange", "change", "new52WHL", "prev52WHL", "yearHigh",
    "yearLow", "prevHLDate", "Volume_Indication", "Score",
]


def _nse_session():
    """Create a requests session primed with the cookies NSE requires."""
    session = requests.Session()
    session.headers.update(NSE_HEADERS)

    # NSE answers 403 to the API unless the page cookies are present first
    session.get(NSE_52W_HIGH_PAGE, timeout=30)
    time.sleep(1)

    return session


def fetch_52_week_high_stocks(series="EQ"):
    """Fetch the NSE 52-week high list and keep only the requested series.

    The NSE page (market-data/52-week-high-equity-market) is driven by the
    live-analysis-data-52weekhighstock API. Each record carries a 'series'
    field (EQ, SM, ST, BZ, ...) which is used to keep the main board only.
    """
    session = _nse_session()

    response = session.get(NSE_52W_HIGH_API, timeout=30)
    response.raise_for_status()

    payload = response.json()
    df = pd.DataFrame(payload.get("data", []))

    if df.empty:
        print("No 52 week high data returned from NSE")
        return df

    if "series" in df.columns and series:
        df = df[df["series"] == series]

    df = df.sort_values(by="pChange", ascending=False).reset_index(drop=True)

    print(f"NSE 52 week high stocks (series={series}): {len(df)}")

    return df


def indices_data(index_name="NIFTY 500"):
    """Fetch the NSE index constituents that trade near their 52 week high.

    Uses the equity-stock-indices API and keeps only constituents whose
    previous close is within YEAR_HIGH_RATIO of the 52 week high, sorted by
    the day's percentage change.
    """
    base_url = "https://www.nseindia.com"
    api_url = f"https://www.nseindia.com/api/equity-stock-indices?index={index_name}"

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
        "Accept-Language": "en-US,en;q=0.9",
        "Accept": "application/json",
        "Referer": "https://www.nseindia.com/market-data/live-equity-market"
    }

    session = requests.Session()

    # Get cookies
    session.get(base_url, headers=headers)
    time.sleep(2)

    # API call
    response = session.get(api_url, headers=headers)
    response.raise_for_status()

    data = response.json()
    df = pd.DataFrame(data["data"])

    if df.empty:
        print(f"No data returned for index {index_name}")
        return df

    # the first row is the index summary itself, drop it and any blanks
    df = df[df["symbol"].notna()]
    df = df[~df["symbol"].str.contains(" ", na=False)]
    df = df.dropna(subset=["previousClose", "yearHigh"])

    # Sorting the symbols those are near one year high
    df['near_year_high'] = df['previousClose'] >= (df['yearHigh'] * YEAR_HIGH_RATIO)
    df = df[df['near_year_high'] == True]

    # Sort by percentage change
    df = df.sort_values(by="pChange", ascending=False).reset_index(drop=True)

    print(f"Index {index_name} near 52 week high stocks: {len(df)}")

    return df


def _add_company_column(stocks):
    """Add a normalized 'Company' column when a real name is available.

    The 52 week high API ships a company name while the index API only
    returns symbols, so the column is skipped rather than duplicating the
    symbol in the on-screen table.
    """
    if stocks is None or stocks.empty:
        return stocks

    if "Company" in stocks.columns:
        return stocks

    if "comapnyName" in stocks.columns:
        stocks["Company"] = stocks["comapnyName"]
    elif "meta" in stocks.columns:
        names = stocks["meta"].apply(
            lambda m: m.get("companyName") if isinstance(m, dict) else None
        )
        if names.notna().any():
            stocks["Company"] = names

    return stocks


def get_stocks(source, index_name="NIFTY 500"):
    """Return the stock list for the selected UI source."""
    if source == SOURCE_52_WEEK_HIGH:
        stocks = fetch_52_week_high_stocks(series="EQ")
    else:
        stocks = indices_data(index_name=index_name)

    return _add_company_column(stocks)


def stock_data(stock_ticker, p='3y'):
    meta = yf.Ticker(stock_ticker)
    data = meta.history(period=p)

    # adding SMA of volumne
    data['Volume_sma'] = data['Volume'].rolling(window=20).mean()

    return data


def chart_creation(stock_ticker, data, folder_path, mva_period, time_now):
    file_path = os.path.join(folder_path, f'{stock_ticker}_{time_now}.png')
    try:
        # Example EMA period
        ema_period = 200

        # Calculate EMA
        data['EMA'] = data['Close'].ewm(span=ema_period, adjust=False).mean()

        # take last 185 data points for better visualization
        data = data[-185:]

        # Create EMA plot
        ema_plot = mpf.make_addplot(data['EMA'], color='blue', width=1)

        mpf.plot(
            data,
            type='candle',
            volume=False,
            addplot=ema_plot,  # EMA added
            title=f'Chart {stock_ticker}',
            figsize=(20, 8),
            savefig=file_path
        )
        print(f'Chart save at :{file_path}')
    except Exception as e:
        print(f" error : {e}")


def main(source, index_name, folder_path, time_now, per_change_day, top_stocks=5, histories=None):
    """Return the top stocks; when given, `histories` is filled with symbol.NS -> price history."""

    try:
        if not os.path.exists(folder_path):

            os.makedirs(folder_path)
        elif os.path.exists(folder_path):
            # List all files in the directory
            for filename in os.listdir(folder_path):
                file_path = os.path.join(folder_path, filename)

                # Check if it is a file (not a subdirectory)
                if os.path.isfile(file_path):
                    os.remove(file_path)  # Remove the file
                    print(f"Deleted file: {filename}")
    except Exception as e:
        print(f'error :  {e}')

    try:
        # Stock list for the selected source (52 week high EQ or an index)
        stocks = get_stocks(source, index_name=index_name)

        if stocks is None or stocks.empty:
            return stocks

        # Only keep stocks whose day change clears the selected threshold
        stocks = stocks[stocks['pChange'] >= float(per_change_day)].reset_index(drop=True)

        # Cap to the requested number of stocks
        if top_stocks > len(stocks):
            top_stocks = len(stocks)
        stocks = stocks.head(top_stocks).reset_index(drop=True)

        volumne_indication = []
        print(stocks)

        for i in range(len(stocks)):

            stock_symbol = stocks['symbol'].iloc[i] + '.NS'
            print(stock_symbol)

            try:
                if os.path.exists(folder_path):
                    # stocks history data download
                    data_download = stock_data(stock_symbol)
                    print(f"Data for {stock_symbol} downloaded successfully & len : {len(data_download)}.")

                    if data_download.empty:
                        volumne_indication.append(" No Data")
                        continue

                    if histories is not None:
                        histories[stock_symbol] = data_download.copy()

                    #chart creation
                    chart_creation(stock_ticker=stock_symbol, data=data_download, folder_path=folder_path, mva_period=9, time_now=time_now)

                    # Volumne data returning for top 5 stocks
                    volumn_indicater = data_download[['Volume', 'Volume_sma']].iloc[-1]

                    current_volumne = float(volumn_indicater['Volume'])

                    current_volumne_sma = float(volumn_indicater['Volume_sma'])

                    print(f"Current Volumne : {current_volumne} & Current Volumne SMA : {current_volumne_sma}")

                    if current_volumne > current_volumne_sma:
                        volumne_indication.append(" Above Average Volumne")
                    elif current_volumne < current_volumne_sma:
                        volumne_indication.append(" Below Average Volumne")
                    else:
                        volumne_indication.append(" Average Volumne")

                    print(f"Volumne Indication : {volumne_indication[-1]}")

            except Exception as e:
                print(f'errror : {e}')
                volumne_indication.append(" N/A")

        # Adding volumne indication to dataframe
        if len(volumne_indication) == len(stocks):
            stocks['Volume_Indication'] = volumne_indication

        # Fundamentals scorecard (out of 7): read from the Screener DB, only
        # missing or week-old symbols are fetched from Screener
        scores = screener_db.get_scores(stocks['symbol'].tolist())
        stocks['Score'] = stocks['symbol'].map(scores)

        # Top stocks to show on screen
        return stocks

    except Exception as e:
        print(f"error : {e}")
        return pd.DataFrame()


def _stock_detail_text(row):
    """Build the one-line price/change detail shown under each chart."""
    parts = []

    if pd.notna(row.get("pChange")):
        parts.append(f"{row['pChange']:.2f}%")

    price = row.get("ltp", row.get("lastPrice"))
    if pd.notna(price):
        parts.append(f"Price: {price}")

    if pd.notna(row.get("new52WHL")):
        parts.append(f"52W High: {row['new52WHL']}")
    if pd.notna(row.get("prev52WHL")):
        parts.append(f"Prev High: {row['prev52WHL']}")
    if pd.notna(row.get("yearHigh")):
        parts.append(f"52W High: {row['yearHigh']}")

    return " | ".join(parts)




# =========================================================
# Page
# =========================================================

SOURCE_LABELS = {
    SOURCE_52_WEEK_HIGH: "🆕 New 52-week highs (NSE)",
    SOURCE_INDEX: "📊 Index stocks near their high",
}
INDEX_OPTIONS = ["NIFTY 500", "NIFTY PHARMA", "NIFTY METAL"]
MIN_CHANGE_OPTIONS = [0, 1, 2, 3]
TOP_N_OPTIONS = [5, 10, 15, 25]

# Chart range -> trading days shown (prices are downloaded for 3 years).
CHART_RANGES = {"3M": 63, "6M": 126, "1Y": 252, "2Y": 504}
CHART_EMA_SPAN = 200

# The last run, kept so changing a widget does not wipe the results.
RESULT_KEY = "top_stocks_result"


def _volume_badge(indication) -> str:
    text = str(indication or "").strip()
    if text.startswith("Above"):
        return ":green-badge[🔊 Volume above average]"
    if text.startswith("Below"):
        return ":gray-badge[🔈 Volume below average]"
    return f":gray-badge[Volume: {text or 'N/A'}]"


def _score_badge(score) -> str:
    try:
        got, total = (int(x) for x in str(score).split("/"))
    except ValueError:
        return ":gray-badge[Score N/A]"
    color = "green" if got >= total * 0.7 else "orange" if got >= total * 0.4 else "red"
    return f":{color}-badge[⭐ Score {got}/{total}]"


def _change_badge(p_change) -> str:
    if pd.isna(p_change):
        return ""
    color = "green" if p_change >= 0 else "red"
    return f":{color}-badge[{p_change:+.2f}% today]"


def stock_card(row: dict, history: pd.DataFrame, bars: int) -> None:
    symbol = row["symbol"]
    with st.container(border=True):
        h1, h2 = st.columns([3, 1], vertical_alignment="center")
        with h1:
            st.markdown(f"#### {symbol}")
            if row.get("Company"):
                st.caption(row["Company"])
        with h2:
            st.link_button("Screener ↗", stock_utils.screener_company_url(symbol), width="stretch")

        st.markdown(" ".join(filter(None, [
            _change_badge(row.get("pChange")),
            _volume_badge(row.get("Volume_Indication")),
            _score_badge(row.get("Score")),
        ])))
        st.caption(_stock_detail_text(row))

        high_52w = row.get("new52WHL", row.get("yearHigh"))
        st.plotly_chart(
            candlestick_chart(
                history, bars=bars, ema_span=CHART_EMA_SPAN,
                ref_lines={"52W high": high_52w} if pd.notna(high_52w) else None,
            ),
            width="stretch",
            config=PLOTLY_CONFIG,
            key=f"top_chart_{symbol}",
        )


if __name__ == '__main__':
    st.set_page_config(
        page_title="Top Stocks",
        page_icon="🏆",
        layout="wide",
    )

    st.title("🏆 Top Stocks Near Their 52-Week High")
    st.caption(
        "Finds the day's strongest stocks at or near a 52-week high, then adds a candlestick "
        "chart (with 200-day EMA), a volume check and a fundamentals score from Screener."
    )

    # ---------- Settings ----------
    with st.container(border=True):
        st.markdown("#### 🎯 What are you looking for?")
        left, right = st.columns(2)
        with left:
            source = st.segmented_control(
                "Stock list",
                list(SOURCE_LABELS),
                default=SOURCE_52_WEEK_HIGH,
                format_func=SOURCE_LABELS.get,
                key="data_source",
                help="New 52-week highs: NSE's live list (EQ series only).  \n"
                     "Index: index stocks whose previous close is within 10% of the 52-week high.",
            ) or SOURCE_52_WEEK_HIGH

            index_name = "NIFTY 500"
            if source == SOURCE_INDEX:
                index_name = st.pills(
                    "Index", INDEX_OPTIONS, default="NIFTY 500", key="index_selection",
                ) or "NIFTY 500"

        with right:
            per_change_day = st.pills(
                "Up at least this much today",
                MIN_CHANGE_OPTIONS,
                default=0,
                format_func=lambda p: "Any" if p == 0 else f"≥ {p}%",
                key="per_change_day",
            ) or 0
            top_stocks = st.pills(
                "How many stocks",
                TOP_N_OPTIONS,
                default=5,
                format_func=lambda n: f"Top {n}",
                key="top_stocks",
                help="More stocks take longer: each one needs a price download and a "
                     "Screener lookup.",
            ) or 5

        run_clicked = st.button("▶️ Find top stocks", type="primary", width="stretch")

    settings = {
        "source": source, "index": index_name,
        "min_change": per_change_day, "top_n": top_stocks,
    }

    if run_clicked:
        with st.spinner(
            f"Fetching the list from NSE, downloading prices and scoring up to "
            f"{top_stocks} stocks..."
        ):
            try:
                histories = {}
                result = main(
                    source, index_name, folder_path, time_now, per_change_day, top_stocks,
                    histories=histories,
                )
                st.session_state[RESULT_KEY] = {
                    "df": result, "settings": settings, "chart_date": time_now,
                    "histories": histories,
                    "at": dt.datetime.now(),
                }
            except Exception as e:
                print(f"error : {e}")
                st.error(f"Could not load the stocks: {e}")

    last = st.session_state.get(RESULT_KEY)

    if last is None:
        st.info("Choose what you are looking for above, then click **▶️ Find top stocks**.")
        st.stop()

    top_df = last["df"]
    run_settings = last["settings"]

    st.caption(
        f"🕒 Results from **{last['at']:%d %b %Y, %H:%M}** · "
        f"{SOURCE_LABELS[run_settings['source']]}"
        + (f" ({run_settings['index']})" if run_settings["source"] == SOURCE_INDEX else "")
    )
    if run_settings != settings:
        st.warning("You changed the settings — click **▶️ Find top stocks** to update the results.")

    if top_df is None or top_df.empty:
        st.warning("No stocks matched the selected filter.")
        st.info("Tip: set 'Up at least this much today' to **Any** to include more stocks.")
        st.stop()

    # ---------- Summary ----------
    changes = pd.to_numeric(top_df.get("pChange"), errors="coerce")
    volume_up = top_df.get("Volume_Indication", pd.Series(dtype=str)).astype(str).str.strip()

    m = st.columns(4)
    m[0].metric("Stocks found", len(top_df), border=True)
    m[1].metric("Best day change", f"{changes.max():+.2f}%" if changes.notna().any() else "—", border=True)
    m[2].metric("Average day change", f"{changes.mean():+.2f}%" if changes.notna().any() else "—", border=True)
    m[3].metric(
        "🔊 Volume above average",
        f"{int(volume_up.str.startswith('Above').sum())} / {len(top_df)}",
        border=True,
    )

    histories = last.get("histories", {})

    def has_chart(symbol) -> bool:
        history = histories.get(f"{symbol}.NS")
        return history is not None and not history.empty

    tab_charts, tab_table = st.tabs(["🕯️ Charts", "📋 Table"])

    with tab_charts:
        r1, r2 = st.columns([1, 3], vertical_alignment="bottom")
        with r1:
            chart_range = st.segmented_control(
                "Chart range", list(CHART_RANGES), default="6M",
            ) or "6M"
        with r2:
            st.caption(
                f"Sorted by today's % change. Blue line = {CHART_EMA_SPAN}-day EMA, dashed "
                "line = 52-week high. Hover for prices, drag to zoom, double-click to reset."
            )

        # Stocks without Yahoo history get no card; the table marks them instead.
        charted_rows = [row for row in top_df.to_dict("records") if has_chart(row["symbol"])]
        if len(charted_rows) < len(top_df):
            st.caption(
                f"{len(top_df) - len(charted_rows)} stock(s) have no price history on Yahoo "
                "Finance — see the Table tab."
            )

        # One st.columns row per pair keeps the two cards of a row aligned.
        for start in range(0, len(charted_rows), 2):
            for col, row in zip(st.columns(2), charted_rows[start:start + 2]):
                with col:
                    stock_card(row, histories[f"{row['symbol']}.NS"], CHART_RANGES[chart_range])

    with tab_table:
        display_cols = [c for c in DISPLAY_COLUMN_ORDER if c in top_df.columns]
        display_df = top_df[display_cols].rename(columns=DISPLAY_COLUMNS)
        if "Volume Indication" in display_df:
            display_df["Volume Indication"] = display_df["Volume Indication"].astype(str).str.strip()
        display_df["Chart"] = top_df["symbol"].map(
            lambda s: "✅ Available" if has_chart(s) else "❌ Not available"
        )
        display_df["Screener"] = top_df["symbol"].map(stock_utils.screener_company_url)
        st.dataframe(
            display_df,
            width="stretch",
            hide_index=True,
            column_config={
                "% Change": st.column_config.NumberColumn(format="%.2f%%"),
                "Score": st.column_config.TextColumn(
                    help="Fundamentals scorecard from Screener (points passed / total).",
                ),
                "Chart": st.column_config.TextColumn(
                    help="'Not available' = Yahoo Finance has no price history yet "
                         "(often a stock listed in the last few days).",
                ),
                "Screener": st.column_config.LinkColumn(display_text="Open ↗"),
            },
        )
        st.download_button(
            "⬇️ Download CSV",
            display_df.to_csv(index=False).encode("utf-8"),
            file_name=f"top_stocks_{last['chart_date']}.csv",
            mime="text/csv",
        )
