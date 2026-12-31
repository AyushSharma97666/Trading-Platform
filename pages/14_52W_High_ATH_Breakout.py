import sys
from pathlib import Path

import pandas as pd
import streamlit as st

PROJECT_ROOT = Path(__file__).resolve().parent.parent

if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pages.utils.ath_breakout as ath_breakout
import pages.utils.nse_52w_high as nse_52w_high
from pages.utils.page_ui import (
    DONE_BADGE, READY_BADGE, TODO_BADGE, WAITING_BADGE, flash, show_flash, step_card,
)


st.set_page_config(
    page_title="52W High ATH Breakout",
    page_icon="📈",
    layout="wide",
)


SERIES_OPTIONS = ["EQ", "BE"]

# A stock that broke its ATH N weeks ago hit its 52-week high no earlier
# than that, so the window must reach past the largest 'weeks back' value.
DEFAULT_WITHIN_WEEKS = 6

# A saved NSE list older than this is flagged for a refresh.
LIST_MAX_AGE_DAYS = 2

DB_PATH = nse_52w_high.DB_52W_PATH


# =========================================================
# Current state
# =========================================================

universe, fetch_id = nse_52w_high.load_latest_list(DB_PATH)
has_list = not universe.empty

if has_list:
    fetched_at = pd.Timestamp(fetch_id)
    list_age_days = (pd.Timestamp.now(tz=fetched_at.tz) - fetched_at).days
    tickers = universe["ticker"].tolist()
    status = nse_52w_high.price_status(tickers, DB_PATH)
    latest_bar = status["last_date"].max()
    missing = int((status["rows"] == 0).sum())
    behind = int((status["last_date"] < latest_bar).sum()) if pd.notna(latest_bar) else 0
    has_prices = DB_PATH.exists() and status["rows"].sum() > 0
else:
    list_age_days, tickers, missing, behind, latest_bar, has_prices = 0, [], 0, 0, pd.NaT, False

list_ok = has_list and list_age_days <= LIST_MAX_AGE_DAYS
prices_ok = has_prices and missing == 0 and behind == 0
screen_ran = bool(st.session_state.get(ath_breakout.run_state_key(DB_PATH)))


# =========================================================
# Header and progress
# =========================================================

st.title("📈 52-Week High → ATH Breakout")
st.caption(
    "Finds NSE stocks that recently made a **52-week high** and **broke their all-time high "
    "2–4 weeks ago**, then checks whether each breakout is holding."
)

show_flash()

s1, s2, s3 = st.columns(3)
step_card(
    s1, "①", "Stock list", DONE_BADGE if list_ok else TODO_BADGE,
    (f"{len(universe)} stocks · fetched {fetched_at:%d %b %Y, %H:%M}" if list_ok
     else f"Last fetched {list_age_days} days ago — refresh it" if has_list
     else "Fetch the 52-week-high list from NSE"),
)
step_card(
    s2, "②", "Price data", DONE_BADGE if prices_ok else TODO_BADGE,
    (f"All {len(tickers)} stocks up to {latest_bar:%d %b %Y}" if prices_ok
     else f"{missing} without data, {behind} behind {latest_bar:%d %b %Y}" if has_prices
     else "Download price history for the list"),
)
step_card(
    s3, "③", "Breakout screen",
    DONE_BADGE if screen_ran else READY_BADGE if has_prices else WAITING_BADGE,
    "Results are shown below" if screen_ran
    else "Choose your filters and click Run screen" if has_prices
    else "Finish steps ① and ② first",
)


# =========================================================
# Step 1: universe from NSE
# =========================================================

list_title = (
    f"① Stock list — {len(universe)} stocks, fetched {fetched_at:%d %b %Y %H:%M}"
    if has_list else "① Stock list — not fetched yet"
)

with st.expander(list_title, expanded=not list_ok):
    u1, u2, u3 = st.columns(3)
    with u1:
        within_weeks = st.number_input(
            "Made a 52-week high in the last N weeks", min_value=1, max_value=26,
            value=DEFAULT_WITHIN_WEEKS, step=1,
            help="Keep this above the largest 'weeks ago' you screen for (4 by default).",
        )
    with u2:
        series = st.pills(
            "NSE series", SERIES_OPTIONS, default=["EQ"], selection_mode="multi",
            help="EQ = normal equity. BE = trade-for-trade segment.",
        )
    with u3:
        include_live = st.toggle(
            "Include today's new highs", value=True,
            help="NSE live 52-week high list — today's names before the archive file "
                 "is published.",
        )
        equities_only = st.toggle(
            "Skip ETFs and funds", value=True,
            help="Liquid ETFs make a new high almost every week and would flood the list.",
        )

    if st.button(
        "🔄 Fetch latest list from NSE",
        type="secondary" if list_ok else "primary",
        width="stretch",
    ):
        if not series:
            st.error("Pick at least one series.")
        else:
            with st.spinner("Fetching the NSE 52-week high lists..."):
                try:
                    fetched, archive_date, warnings = nse_52w_high.build_universe(
                        int(within_weeks), series, include_live, equities_only,
                    )
                except Exception as exc:  # noqa: BLE001 - show NSE errors on the page
                    fetched, archive_date, warnings = pd.DataFrame(), None, [str(exc)]

            for warning in warnings:
                flash("warning", warning)

            if fetched.empty:
                st.error("NSE returned no stocks — try again in a minute.")
            else:
                nse_52w_high.save_list(fetched, DB_PATH)
                flash(
                    "success",
                    f"✅ Saved {len(fetched)} stocks "
                    + (f"(archive file of {archive_date:%d %b %Y})." if archive_date
                       else "from the live list."),
                )
                st.rerun()

    if has_list:
        st.caption(
            f"{(universe['source'] == 'live').sum()} from today's live list, "
            f"{(universe['source'] == 'archive').sum()} from the archive"
            + (f" of {universe['archive_date'].iloc[0]}"
               if universe["archive_date"].notna().any() else "")
            + "."
        )
        if st.toggle(f"Show the {len(universe)} stocks"):
            st.dataframe(
                universe[["symbol", "company_name", "series", "high_52w", "high_date", "source"]]
                .assign(high_date=universe["high_date"].dt.date)
                .rename(columns={
                    "symbol": "Symbol", "company_name": "Company", "series": "Series",
                    "high_52w": "52W High", "high_date": "52W High Date", "source": "Source",
                }),
                width="stretch", hide_index=True, height=320,
            )

if not has_list:
    st.info("👆 Start by fetching the stock list in step ①.")
    st.stop()


# =========================================================
# Step 2: price data
# =========================================================

prices_title = (
    f"② Price data — all up to date ({latest_bar:%d %b %Y})" if prices_ok
    else f"② Price data — {missing} missing, {behind} behind" if has_prices
    else "② Price data — not downloaded yet"
)

with st.expander(prices_title, expanded=not prices_ok):
    p1, p2, p3, p4 = st.columns(4)
    p1.metric("Stocks in list", len(tickers), border=True)
    p2.metric("No data yet", missing, border=True)
    p3.metric("Behind latest bar", behind, border=True)
    p4.metric(
        "Latest bar", f"{latest_bar:%d %b %Y}" if pd.notna(latest_bar) else "—", border=True,
    )

    if missing:
        st.info(
            f"{missing} stocks have no price history yet. The first download fetches the full "
            "history from Yahoo Finance and can take a few minutes."
        )

    d1, d2 = st.columns([1, 3], vertical_alignment="center")
    with d1:
        full_refresh = st.toggle(
            "Full refresh", value=False,
            help="Re-download the full history for every stock instead of only the new days.",
        )
    with d2:
        download_clicked = st.button(
            "⬇️ Download / update price data",
            type="secondary" if prices_ok else "primary",
            width="stretch",
        )

    if download_clicked:
        bar = st.progress(0.0, text="Starting download...")

        def report(done, total, message):
            bar.progress(done / total if total else 1.0, text=message)

        summary = nse_52w_high.download_prices(
            tickers, full_refresh=full_refresh, db_path=DB_PATH, progress=report,
        )
        bar.empty()
        flash(
            "success",
            f"✅ Stored {summary['rows']:,} daily bars for {summary['updated']} of "
            f"{summary['tickers']} stocks.",
        )
        if summary["failed"]:
            flash(
                "warning",
                f"No Yahoo data for {len(summary['failed'])} stocks: "
                + ", ".join(t.removesuffix(nse_52w_high.EXCHANGE_SUFFIX) for t in summary["failed"]),
            )
        st.rerun()

if not has_prices:
    st.info("👆 Download the price data in step ② to run the screen.")
    st.stop()


# =========================================================
# Step 3: ATH breakout screen
# =========================================================

st.subheader("③ Find breakouts")

ath_breakout.render_screen(
    DB_PATH,
    universe=set(tickers),
    require_run_button=True,
    rates_choices={
        "25-year history (larger sample, recommended)": ath_breakout.DB_25Y_PATH,
        "Only this 52-week-high list": DB_PATH,
    },
)
