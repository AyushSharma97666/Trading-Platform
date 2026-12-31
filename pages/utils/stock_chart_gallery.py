"""Candlestick chart generation and gallery cards.

Charts are kept in the folder the former Nifty 500 Stock Charts page used,
so charts already built there are reused.
"""

import json
import time
from datetime import datetime
from pathlib import Path

import mplfinance as mpf
import pandas as pd
import streamlit as st
import yfinance as yf

import config
import pages.utils.stock_utils as stock_utils


CHART_FOLDER = config.STOCK_GALLERY_CHARTS_DIR

RANKS_FILE = CHART_FOLDER / "ranks.json"

PERIOD_OPTIONS = ["3mo", "6mo", "1y", "2y", "5y"]
DEFAULT_PERIOD = "1y"

# label -> (rank key, ascending)
SORT_OPTIONS = {
    "Best 1-week return": ("week_return", False),
    "Closest to period high": ("distance", True),
    "Best period return": ("change", False),
    "Alphabetical": ("alpha", True),
}

# The 1-week return compares the last close with the last close on or
# before this many calendar days earlier.
WEEK_DAYS = 7

PAGE_SIZE_OPTIONS = [10, 20, 40, 60]

EXCHANGE_SUFFIX = ".NS"

REQUEST_DELAY_SECONDS = 0.15

CARD_CSS = """
<style>
    .chart-card {
        background: linear-gradient(135deg, #0d2137 0%, #1a3a5f 100%);
        border: 1px solid #2a4a6f;
        border-radius: 12px;
        padding: 1rem;
        margin-bottom: 1rem;
    }
    .stock-symbol { font-size: 1.3rem; font-weight: 800; color: #FFFFFF; }
    .stock-name { font-size: 0.85rem; color: #90CAF9; }
    .stock-price { font-size: 1.1rem; font-weight: 700; }
    .screener-btn {
        display: inline-block;
        background: linear-gradient(135deg, #42A5F5 0%, #1E88E5 100%);
        color: white;
        padding: 0.3rem 1rem;
        border-radius: 6px;
        text-decoration: none;
        font-size: 0.8rem;
        font-weight: 600;
    }
    .stock-meta { font-size: 0.8rem; color: #B0BEC5; margin-top: 0.3rem; }
    .stat-chip {
        display: inline-block;
        background: #1a3a5f;
        border: 1px solid #2a4a6f;
        border-radius: 20px;
        padding: 0.2rem 0.8rem;
        font-size: 0.75rem;
        color: #B0BEC5;
        margin: 0.2rem;
    }
</style>
"""


# =========================================================
# Ranks
# =========================================================

def load_ranks() -> dict:
    """Read the stored ranking of the charts from disk."""
    try:
        with RANKS_FILE.open(encoding="utf-8") as file:
            payload = json.load(file)
    except Exception:
        return {}

    if not isinstance(payload, dict):
        return {}

    ranks = payload.get("ranks", payload)

    return ranks if isinstance(ranks, dict) else {}


def save_ranks(ranks: dict, period: str) -> None:
    """Persist the ranking of the charts so the gallery order survives."""
    payload = {
        "period": period,
        "generated_at": datetime.now().astimezone().isoformat(),
        "ranks": ranks,
    }

    try:
        RANKS_FILE.parent.mkdir(parents=True, exist_ok=True)
        with RANKS_FILE.open("w", encoding="utf-8") as file:
            json.dump(payload, file, indent=2)
    except Exception as exc:
        print(f"Failed to save ranks: {exc}")


def chart_built_at(ranks: dict, ticker: str) -> datetime | None:
    stamp = ranks.get(ticker, {}).get("updated_at")
    try:
        return datetime.fromisoformat(stamp) if stamp else None
    except ValueError:
        return None


def existing_charts() -> set[str]:
    if not CHART_FOLDER.exists():
        return set()
    return {path.stem for path in CHART_FOLDER.glob("*.png")}


def sort_stock_list(
    stock_list: pd.DataFrame, ranks: dict, sort_key: str, ascending: bool = True,
) -> pd.DataFrame:
    """Order by a stored rank; stocks without that value yet go to the end."""
    if sort_key == "alpha":
        return stock_list.sort_values(by="Ticker").reset_index(drop=True)

    return (
        stock_list.assign(
            _sort=pd.to_numeric(
                stock_list["Ticker"].map(lambda ticker: ranks.get(ticker, {}).get(sort_key)),
                errors="coerce",
            )
        )
        .sort_values(by="_sort", ascending=ascending, na_position="last")
        .drop(columns="_sort")
        .reset_index(drop=True)
    )


def week_return(closes: pd.Series) -> dict:
    """Return over the last week of the chart data, with its start and end dates."""
    end_ts = closes.index[-1]
    earlier = closes[closes.index <= end_ts - pd.Timedelta(days=WEEK_DAYS)]

    if earlier.empty or not earlier.iloc[-1]:
        return {"week_return": None, "week_start": None}

    return {
        "week_return": round((closes.iloc[-1] / earlier.iloc[-1] - 1) * 100, 2),
        "week_start": str(earlier.index[-1].date()),
    }


# =========================================================
# Chart generation
# =========================================================

def generate_charts(stock_list: pd.DataFrame, period: str, ranks: dict) -> int:
    """Download the history and build a candlestick chart for every symbol.

    The distance from the period high, the period return and the 1-week
    return are stored so the gallery can be ordered without downloading the
    history again.
    """
    CHART_FOLDER.mkdir(parents=True, exist_ok=True)

    total = len(stock_list)
    progress = st.progress(0.0, text="Starting chart generation...")

    created = 0

    for position, row in enumerate(stock_list.itertuples(index=False), start=1):
        ticker = row.Ticker

        progress.progress(
            (position - 1) / total,
            text=f"[{position}/{total}] {ticker}",
        )

        try:
            data = yf.Ticker(ticker).history(period=period)

            if data is None or data.empty:
                print(f"No history for {ticker}")
                continue

            mpf.plot(
                data,
                type="candle",
                volume=False,
                title=f"{ticker}",
                figsize=(16, 7),
                savefig=CHART_FOLDER / f"{ticker}.png",
            )

            closes = pd.to_numeric(data["Close"], errors="coerce").dropna()

            if not closes.empty:
                high_close = float(closes.max())
                latest_close = float(closes.iloc[-1])
                first_close = float(closes.iloc[0])

                ranks[ticker] = {
                    "symbol": row.Symbol,
                    "distance": round((high_close - latest_close) / high_close, 4) if high_close else 0.0,
                    "change": round((latest_close - first_close) / first_close * 100, 2) if first_close else 0.0,
                    "updated_at": datetime.now().astimezone().isoformat(),
                    "last_bar": str(data.index[-1].date()),
                    **week_return(closes),
                }

            created += 1
            time.sleep(REQUEST_DELAY_SECONDS)

        except Exception as exc:
            print(f"Failed to generate chart for {ticker}: {exc}")

    progress.progress(1.0, text="All charts generated!")
    progress.empty()

    return created


# =========================================================
# Gallery card
# =========================================================

@st.cache_data(ttl=3600, show_spinner=False)
def load_stock_info(ticker: str) -> dict:
    """Return the company details of a ticker from Yahoo Finance."""
    info = {
        "name": ticker,
        "price": None,
        "change": 0.0,
        "change_pct": 0.0,
        "sector": "N/A",
        "industry": "",
        "market_cap": 0,
        "pe": None,
    }

    try:
        meta = yf.Ticker(ticker).info or {}
    except Exception:
        return info

    price = meta.get("currentPrice", meta.get("regularMarketPrice"))
    prev_close = meta.get("previousClose", meta.get("regularMarketPreviousClose", price))

    if isinstance(price, (int, float)) and isinstance(prev_close, (int, float)):
        info["change"] = price - prev_close
        info["change_pct"] = (info["change"] / prev_close * 100) if prev_close else 0.0

    info["name"] = meta.get("longName", ticker)
    info["price"] = price if isinstance(price, (int, float)) else None
    info["sector"] = meta.get("sector", "N/A")
    info["industry"] = meta.get("industry", "") or ""
    info["market_cap"] = meta.get("marketCap", 0) or 0
    info["pe"] = meta.get("trailingPE")

    return info


def render_card(
    symbol: str,
    ticker: str,
    ranks: dict,
    period: str,
    fresh_after: datetime | None = None,
    note: str = "",
) -> None:
    """One gallery card: header, price details, links and the chart image."""
    chart_path = CHART_FOLDER / f"{ticker}.png"
    screener_url = stock_utils.screener_company_url(symbol)
    yahoo_url = f"https://finance.yahoo.com/quote/{ticker}/"

    st.markdown('<div class="chart-card">', unsafe_allow_html=True)

    header_col1, header_col2 = st.columns([3, 1])
    with header_col1:
        st.markdown(
            f'<div class="stock-symbol">{symbol}</div>'
            + (f'<div class="stock-meta">{note}</div>' if note else ""),
            unsafe_allow_html=True,
        )
    with header_col2:
        st.markdown(
            f'<a href="{screener_url}" target="_blank" class="screener-btn">🔗 Screener</a>',
            unsafe_allow_html=True,
        )

    info = load_stock_info(ticker)
    change = info["change"]
    change_pct = info["change_pct"]
    price = info["price"]

    change_color = "#4CAF50" if change >= 0 else "#f44336"
    change_icon = "📈" if change >= 0 else "📉"
    price_str = f"₹{price:.2f}" if isinstance(price, (int, float)) else "N/A"

    pe = info["pe"]
    market_cap = info["market_cap"]
    pe_str = f"P/E: {pe:.2f}" if pe else ""
    mc_str = (
        f"₹{market_cap / 1e7:.1f}Cr"
        if isinstance(market_cap, (int, float)) and market_cap >= 1e7
        else (f"₹{market_cap / 1e5:.1f}L" if isinstance(market_cap, (int, float)) and market_cap else "")
    )

    st.markdown(f'<div class="stock-name">{info["name"]}</div>', unsafe_allow_html=True)
    st.markdown(
        f'<div class="stock-price" style="color:{change_color}">{price_str} '
        f'<span style="font-size:0.85rem;color:{change_color}">'
        f'{change_icon} {change:+.2f} ({change_pct:+.2f}%)</span></div>',
        unsafe_allow_html=True,
    )
    st.markdown(
        f'<div class="stock-meta">{info["sector"]}'
        f'{(" | " + info["industry"]) if info["industry"] else ""}'
        f'{(" | " + pe_str) if pe_str else ""}'
        f'{(" | " + mc_str) if mc_str else ""}</div>',
        unsafe_allow_html=True,
    )

    rank = ranks.get(ticker, {})

    if rank.get("week_return") is not None:
        week_color = "#4CAF50" if rank["week_return"] >= 0 else "#f44336"
        start = pd.Timestamp(rank["week_start"])
        end = pd.Timestamp(rank["last_bar"])
        st.markdown(
            f'<div class="stock-meta">1-week return: '
            f'<b style="color:{week_color}">{rank["week_return"]:+.2f}%</b> '
            f'({start:%d %b} → {end:%d %b %Y})</div>',
            unsafe_allow_html=True,
        )
    elif chart_path.exists():
        st.markdown(
            '<div class="stock-meta">1-week return: not stored yet — regenerate this chart</div>',
            unsafe_allow_html=True,
        )

    if rank.get("last_bar"):
        st.markdown(
            f'<div class="stock-meta">📅 Chart data as of '
            f'<b>{pd.Timestamp(rank["last_bar"]):%d %b %Y}</b></div>',
            unsafe_allow_html=True,
        )

    if rank.get("distance") is not None and rank.get("change") is not None:
        st.markdown(
            f'<div class="stock-meta">From {period} high: {rank["distance"] * 100:.1f}% | '
            f'Period return: {rank["change"]:+.2f}%</div>',
            unsafe_allow_html=True,
        )

    st.markdown(
        f'<a href="{yahoo_url}" target="_blank" style="color:#1E88E5;font-size:0.75rem;">'
        "📈 Yahoo Finance →</a>",
        unsafe_allow_html=True,
    )

    if chart_path.exists():
        built = chart_built_at(ranks, ticker)
        if built is not None:
            stale = fresh_after is not None and built < fresh_after
            last_bar = rank.get("last_bar")
            st.caption(
                f"Chart built {built:%d %b %Y %H:%M}"
                f"{f' · data to {last_bar}' if last_bar else ''}"
                f"{' · ⚠ older than these results' if stale else ''}"
            )
        else:
            st.caption("⚠ Chart build time unknown, regenerate for latest data")
        st.image(str(chart_path), width="stretch")
    else:
        st.warning("⚠ Chart not generated yet. Use **Generate charts** above.")

    st.markdown("</div>", unsafe_allow_html=True)
