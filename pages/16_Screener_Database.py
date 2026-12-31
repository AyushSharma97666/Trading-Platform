import sys
from pathlib import Path

import pandas as pd
import streamlit as st

PROJECT_ROOT = Path(__file__).resolve().parent.parent

if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import config
import pages.utils.nse_52w_high as nse_52w_high
import pages.utils.screener_db as screener_db
import pages.utils.stock_utils as stock_utils
from pages.utils.page_ui import (
    DONE_BADGE, READY_BADGE, TODO_BADGE, WAITING_BADGE, flash, show_flash, step_card,
)
from pages.utils.price_charts import PLOTLY_CONFIG, candlestick_chart


st.set_page_config(page_title="Screener Database", page_icon="🗄️", layout="wide")


DB_PATH = screener_db.DB_PATH
LIST_52W = "52-week-high list (page 14)"
MAX_AGE_OPTIONS = [1, 7, 30]
MIN_SCORE_OPTIONS = [0, 4, 5, 6, 7]

# Max distance below the 1Y high, in % (None = no filter, 0 = at or above it).
NEAR_1Y_HIGH_OPTIONS = [None, 0, 5, 10, 20]

SORT_OPTIONS = {
    "Score (high to low)": (["score", "pct_from_1y_high"], [False, False]),
    "Closest to 1-year high": (["pct_from_1y_high", "score"], [False, False]),
    "Closest to lifetime high": (["pct_from_lifetime_high", "score"], [False, False]),
    "Symbol": (["symbol"], [True]),
}

TOP_N_OPTIONS = [6, 10, 20]

# Chart range -> trading days shown (the DB keeps 2 years of bars).
CHART_RANGES = {"6M": 126, "1Y": 252, "2Y": 504}
CHART_EMA_SPAN = 200

# The lifetime-high line is drawn only when it is this close, so a far-away
# old high does not squash the candles.
LIFETIME_LINE_MAX_PCT = 25

# Rough Screener time per stock, for the estimate shown before a bulk run.
SECONDS_PER_STOCK = 2

CHECK_ICONS = {"Yes": "✅", "No": "❌", "N/A": "—"}


@st.cache_data(show_spinner=False)
def excel_symbols(path: str, mtime: float) -> list[str]:
    return screener_db.symbols_from_excel(Path(path))


def ticker_lists() -> dict[str, list[str]]:
    """List name -> symbols, from every Excel in Tickers plus the 52W list."""
    lists = {}
    for path in sorted(config.TICKERS_DIR.glob("*.xlsx")):
        if path.name.startswith("~$"):
            continue
        try:
            lists[path.stem] = excel_symbols(str(path), path.stat().st_mtime)
        except (KeyError, ValueError):
            continue  # no 'Symbol' column
    universe, _ = nse_52w_high.load_latest_list()
    if not universe.empty:
        lists[LIST_52W] = universe["symbol"].map(stock_utils.clean_symbol).tolist()
    return lists


def run_with_progress(job, *args) -> dict:
    bar = st.progress(0.0, text="Starting...")

    def report(done, total, message):
        bar.progress(min(done / total, 1.0) if total else 1.0, text=message)

    result = job(*args, progress=report)
    bar.empty()
    return result


def pct_badge(value, label: str) -> str:
    if pd.isna(value):
        return ""
    color = "green" if value >= 0 else "blue" if value >= -5 else "orange" if value >= -20 else "red"
    text = f"above {label}" if value > 0 else "at " + label if value == 0 else f"below {label}"
    return f":{color}-badge[{abs(value):.1f}% {text}]" if value else f":{color}-badge[{text}]"


def score_badge(score) -> str:
    if pd.isna(score):
        return ":gray-badge[Score N/A]"
    color = "green" if score >= 5 else "orange" if score >= 3 else "red"
    return f":{color}-badge[⭐ Score {int(score)}/7]"


def stock_card(row: pd.Series, bars: int) -> None:
    symbol = row["symbol"]
    with st.container(border=True):
        h1, h2 = st.columns([3, 1], vertical_alignment="center")
        with h1:
            st.markdown(f"#### {symbol}")
        with h2:
            st.link_button("Screener ↗", stock_utils.screener_company_url(symbol), width="stretch")

        st.markdown(" ".join(filter(None, [
            score_badge(row["score"]),
            pct_badge(row["pct_from_1y_high"], "1Y high"),
            pct_badge(row["pct_from_lifetime_high"], "lifetime high"),
        ])))
        st.caption(
            f"Last close ₹{row['last_close']:,.2f} ({row['last_date']}) · "
            f"1Y high ₹{row['high_1y']:,.2f} on {row['high_1y_date']} · "
            f"lifetime high ₹{row['lifetime_high']:,.2f} on {row['lifetime_high_date']}"
        )

        ref_lines = {"1Y high": row["high_1y"]}
        if row["pct_from_lifetime_high"] >= -LIFETIME_LINE_MAX_PCT:
            ref_lines["Lifetime high"] = row["lifetime_high"]

        st.plotly_chart(
            candlestick_chart(
                screener_db.load_price_history(symbol),
                bars=bars, ema_span=CHART_EMA_SPAN, ref_lines=ref_lines,
            ),
            width="stretch",
            config=PLOTLY_CONFIG,
            key=f"db_chart_{symbol}",
        )


# =========================================================
# Header
# =========================================================

st.title("🗄️ Screener Fundamentals Database")
st.caption(
    "Stores Screener.in yearly and quarterly results for your stock lists, with the 7-point "
    "fundamentals score already worked out, plus Yahoo prices for the distance from the "
    f"lifetime and 1-year high. File: `{DB_PATH.relative_to(config.PROJECT_ROOT)}`."
)

show_flash()

lists = ticker_lists()
default_lists = [
    name for name in (config.NIFTY_500_TICKERS_EXCEL.stem, config.IPO_SYMBOLS_EXCEL.stem)
    if name in lists
]


# =========================================================
# Step 1: which stocks
# =========================================================

with st.container(border=True):
    st.markdown("#### 🎯 Which stocks should the database cover?")
    c1, c2 = st.columns([3, 1])
    with c1:
        chosen = st.pills(
            "Stock lists",
            list(lists),
            default=default_lists,
            selection_mode="multi",
            format_func=lambda name: f"{name} ({len(lists[name])})",
            help="Excel files in the Tickers folder (their 'Symbol' column), plus the "
                 "latest NSE 52-week-high list fetched on page 14.",
        )
    with c2:
        max_age = st.pills(
            "Refresh Screener data older than",
            MAX_AGE_OPTIONS,
            default=screener_db.DEFAULT_MAX_AGE_DAYS,
            format_func=lambda d: f"{d} day" if d == 1 else f"{d} days",
            help="Results change once a quarter, so a week is usually fine.",
        ) or screener_db.DEFAULT_MAX_AGE_DAYS

symbols = list(dict.fromkeys(s for name in chosen or [] for s in lists[name]))
status = screener_db.company_status(symbols)
stale = screener_db.stale_symbols(symbols, max_age) if symbols else []
stored = int(status["status"].isin(["ok", "no_data"]).sum())
failed = int((status["status"] == "error").sum())
missing = len(set(symbols) - set(status["symbol"]))

price_stats = screener_db.load_price_stats(symbols)
price_stale = screener_db.stale_price_symbols(symbols) if symbols else []
all_scores = screener_db.load_scores()


# =========================================================
# Progress cards
# =========================================================

s1, s2, s3, s4 = st.columns(4)
step_card(
    s1, "①", "Stocks", DONE_BADGE if symbols else TODO_BADGE,
    f"{len(symbols)} stocks from {len(chosen or [])} list(s)" if symbols else "Pick at least one list",
)
step_card(
    s2, "②", "Screener data",
    WAITING_BADGE if not symbols else DONE_BADGE if not stale else TODO_BADGE,
    f"All {len(symbols)} stored and up to date" if symbols and not stale
    else f"{len(stale)} to fetch ({missing} new, {len(stale) - missing} old or failed)" if symbols
    else "—",
)
step_card(
    s3, "③", "Prices",
    WAITING_BADGE if not symbols else DONE_BADGE if not price_stale else TODO_BADGE,
    f"Updated today for {len(price_stats)} stocks" if symbols and not price_stale
    else f"{len(price_stale)} not updated today" if symbols
    else "—",
)
step_card(
    s4, "④", "Scores & charts", READY_BADGE if len(all_scores) else WAITING_BADGE,
    f"{len(all_scores):,} stocks scored in the database" if len(all_scores)
    else "Fetch some stocks in step ② first",
)

if not symbols:
    st.info("👆 Pick at least one stock list.")
    st.stop()


# =========================================================
# Step 2: Screener fetch / refresh
# =========================================================

with st.expander(
    f"② Screener data — {len(stale)} of {len(symbols)} need fetching" if stale
    else f"② Screener data — all {len(symbols)} up to date",
    expanded=bool(stale),
):
    m = st.columns(4)
    m[0].metric("Stocks selected", len(symbols), border=True)
    m[1].metric("Stored", stored, border=True)
    m[2].metric("Not fetched yet", missing, border=True)
    m[3].metric("Last fetch failed", failed, border=True)

    d1, d2 = st.columns([1, 3], vertical_alignment="center")
    with d1:
        refetch_all = st.toggle(
            "Refetch everything", value=False,
            help="Ignore the age setting and download every selected stock again.",
        )
    to_fetch = symbols if refetch_all else stale
    with d2:
        fetch_clicked = st.button(
            f"⬇️ Fetch {len(to_fetch)} stock(s) from Screener",
            type="primary" if to_fetch else "secondary",
            disabled=not to_fetch,
            width="stretch",
        )
    if to_fetch:
        minutes = len(to_fetch) * SECONDS_PER_STOCK / 60
        st.caption(
            f"About {max(1, round(minutes))} minute(s). Keep this tab open while it runs. "
            "For very long runs you can use the command line instead:  \n"
            f"`python -m pages.utils.screener_db Tickers/{config.NIFTY_500_TICKERS_EXCEL.name}`"
        )

    if fetch_clicked:
        counts = run_with_progress(
            lambda syms, progress: screener_db.refresh_symbols(syms, None, progress), to_fetch,
        )
        flash(
            "success",
            f"✅ Stored {counts['ok']} stocks"
            + (f", {counts['no_data']} had no financials on Screener" if counts["no_data"] else "")
            + ".",
        )
        if counts["error"]:
            flash("warning", f"{counts['error']} stocks failed — they are retried on the next run.")
        st.rerun()


# =========================================================
# Step 3: Yahoo prices
# =========================================================

with st.expander(
    f"③ Prices — {len(price_stale)} of {len(symbols)} not updated today" if price_stale
    else f"③ Prices — all {len(symbols)} updated today",
    expanded=bool(price_stale),
):
    st.caption(
        "Full daily history from Yahoo Finance gives the **lifetime high**; the **1-year high** "
        "uses the last 12 months **without today's bar**, so a stock breaking out today shows "
        "a positive % above it. The last 2 years of bars are kept for the charts."
    )
    p1, p2 = st.columns([1, 3], vertical_alignment="center")
    with p1:
        reload_all_prices = st.toggle("Update all selected", value=False)
    price_todo = symbols if reload_all_prices else price_stale
    with p2:
        prices_clicked = st.button(
            f"📈 Update prices for {len(price_todo)} stock(s)",
            type="primary" if price_todo else "secondary",
            disabled=not price_todo,
            width="stretch",
        )
    if price_todo:
        st.caption("Downloads in batches of 50 — about a minute for 500 stocks.")

    if prices_clicked:
        counts = run_with_progress(screener_db.refresh_prices, price_todo)
        flash("success", f"✅ Prices updated for {counts['updated']} stocks.")
        if counts["no_data"]:
            flash("warning", f"No Yahoo prices for {counts['no_data']} stocks (not listed on Yahoo yet).")
        st.rerun()


# =========================================================
# Step 4: browse scores and charts
# =========================================================

st.subheader("④ Scores & charts")

with st.container(border=True):
    f1, f2, f3 = st.columns([2, 2, 2])
    with f1:
        search = st.text_input("Search", placeholder="Symbol")
        selected_only = st.toggle("Only the selected lists", value=True)
    with f2:
        min_score = st.pills(
            "Minimum score", MIN_SCORE_OPTIONS, default=0,
            format_func=lambda s: "Any" if s == 0 else f"≥ {s}",
        ) or 0
        near_1y_high = st.pills(
            "Distance from 1-year high", NEAR_1Y_HIGH_OPTIONS, default=None,
            format_func=lambda p: "Any" if p is None else "At / above it" if p == 0 else f"Within {p}%",
            help="Last close vs the highest high of the last 12 months (today excluded).",
        )
    with f3:
        sort_label = st.selectbox("Sort by", list(SORT_OPTIONS))

stats_cols = [
    "symbol", "last_close", "last_date", "lifetime_high", "lifetime_high_date", "high_1y",
    "high_1y_date", "pct_from_lifetime_high", "pct_from_1y_high",
]
all_stats = screener_db.load_price_stats()
scores = all_scores.merge(
    all_stats[stats_cols] if not all_stats.empty else pd.DataFrame(columns=stats_cols),
    on="symbol", how="left",
)
if selected_only:
    scores = scores[scores["symbol"].isin(symbols)]
if search:
    scores = scores[scores["symbol"].str.contains(search.strip().upper(), regex=False)]
if min_score:
    scores = scores[scores["score"] >= min_score]
if near_1y_high is not None:
    scores = scores[scores["pct_from_1y_high"] >= -near_1y_high]

sort_cols, ascending = SORT_OPTIONS[sort_label]
scores = scores.sort_values(sort_cols, ascending=ascending, na_position="last").reset_index(drop=True)

if scores.empty:
    st.info("No stocks match — fetch them in steps ② and ③ or loosen the filters.")
    st.stop()

scored = scores["score"].notna()
k = st.columns(4)
k[0].metric("Stocks shown", len(scores), border=True)
k[1].metric("Average score", f"{scores['score'].mean():.1f} / 7" if scored.any() else "—", border=True)
k[2].metric("Score 5 or more", int((scores["score"] >= 5).sum()), border=True)
k[3].metric(
    "At / above 1Y high", int((scores["pct_from_1y_high"] >= 0).sum()), border=True,
    help="Last close at or above the 1-year high (today's bar excluded from the high).",
)

tab_table, tab_charts = st.tabs(["📋 Table", "🕯️ Top charts"])

with tab_table:
    table = scores.assign(
        **{name: scores[name].map(lambda r: CHECK_ICONS.get(r, "—")) for name in screener_db.CHECK_SHORT_NAMES},
        Fetched=scores["fetched_at"].dt.strftime("%d %b %Y"),
        Screener=scores["symbol"].map(stock_utils.screener_company_url),
    )[[
        "symbol", "score", "last_close", "pct_from_lifetime_high", "pct_from_1y_high",
        *screener_db.CHECK_SHORT_NAMES, "Fetched", "Screener",
    ]].rename(columns={
        "symbol": "Symbol", "score": "Score", "last_close": "Last Close",
        "pct_from_lifetime_high": "From Lifetime High %", "pct_from_1y_high": "From 1Y High %",
    })

    st.dataframe(
        table,
        width="stretch",
        hide_index=True,
        height=560,
        column_config={
            "Score": st.column_config.ProgressColumn(
                min_value=0, max_value=7, format="%d / 7",
                help="Points passed on the 7-point fundamentals scorecard.",
            ),
            "Last Close": st.column_config.NumberColumn(format="₹%.2f"),
            "From Lifetime High %": st.column_config.NumberColumn(
                format="%+.1f%%",
                help="Last close vs the highest daily high in the stock's full history.",
            ),
            "From 1Y High %": st.column_config.NumberColumn(
                format="%+.1f%%",
                help="Last close vs the highest daily high of the last 12 months, today's bar "
                     "excluded. Positive = trading above last year's high.",
            ),
            "Screener": st.column_config.LinkColumn(display_text="Open ↗"),
        },
    )
    st.download_button(
        "⬇️ Download CSV",
        table.to_csv(index=False).encode("utf-8"),
        file_name="screener_scores.csv",
        mime="text/csv",
    )

with tab_charts:
    with_prices = scores[scores["last_close"].notna()]
    r1, r2, r3 = st.columns([1, 1, 2], vertical_alignment="bottom")
    with r1:
        top_n = st.pills("Show top", TOP_N_OPTIONS, default=6) or 6
    with r2:
        chart_range = st.segmented_control("Chart range", list(CHART_RANGES), default="1Y") or "1Y"
    with r3:
        st.caption(
            f"The first {min(top_n, len(with_prices))} stocks of the filtered list, sorted by "
            f"**{sort_label.lower()}**. Blue = {CHART_EMA_SPAN}-day EMA, dashed = 1Y high "
            "(and lifetime high when close)."
            + (f" {len(scores) - len(with_prices)} without prices are skipped — update them in step ③."
               if len(with_prices) < len(scores) else "")
        )

    if with_prices.empty:
        st.info("No prices stored for these stocks yet — update them in step ③.")
    else:
        top = with_prices.head(top_n)
        # One st.columns row per pair keeps the two cards of a row aligned.
        for start in range(0, len(top), 2):
            for col, (_, row) in zip(st.columns(2), top.iloc[start:start + 2].iterrows()):
                with col:
                    stock_card(row, CHART_RANGES[chart_range])
