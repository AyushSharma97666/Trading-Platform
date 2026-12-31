"""Shared ATH-breakout week-4 screen: analytics, charts and the page body.

Used by the 13_ATH_Breakout_Week4 page (25-year DB) and the
14_52W_High_ATH_Breakout page (NSE 52-week-high universe DB).
"""

import sqlite3
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

import config


# =========================================================
# Configuration
# =========================================================

DB_25Y_PATH = config.DB_25Y_PATH

# Strategy constants (see swing_trading_stragey_no11/analysis_folder/week4_analysis)
LOOKAHEAD_WEEKS = 24
STRONG_HOLD_MIN_WEEKS = 20
WEEK4_CHECK = 4
WEEK8_CHECK = 8
WEEK8_MIN_GAIN = 2.0
MAX_SIGNAL_WEEK = 8

GAIN_BINS = [-np.inf, -10, -5, 0, 2, 5, 8, 12, 20, np.inf]
GAIN_LABELS = ["<-10%", "-10–-5%", "-5–0%", "0–2%", "2–5%", "5–8%", "8–12%", "12–20%", ">20%"]

# A ticker whose last bar is older than this is treated as stale.
STALE_AFTER_DAYS = 4

CHART_LOOKBACK = {"6 months": 26, "1 year": 52, "2 years": 104, "5 years": 260}

SORT_OPTIONS = {
    "Gain since breakout": ("Gain Since Break %", False),
    "Historical Strong Hold %": ("Hist Strong Hold %", False),
    "Weeks since breakout": ("Weeks Since Break", False),
    "Max drawdown since breakout": ("Max DD Since Break %", True),
    "Ticker": ("Ticker", True),
}

COLOR_UP = "#2e9e5b"
COLOR_DOWN = "#d64545"
COLOR_ATH = "#1f6fd1"
COLOR_PREV_ATH = "#8a8a8a"


# =========================================================
# Data loading
# =========================================================

@st.cache_resource(show_spinner="Loading 25-year price history...")
def load_daily(db_path: str, db_mtime: float) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Read daily OHLCV and company names. db_mtime busts the cache on refresh."""
    conn = sqlite3.connect(db_path)
    try:
        daily = pd.read_sql_query(
            "SELECT ticker, datetime, open, high, low, close, volume "
            "FROM historical_prices",
            conn,
        )
        names = pd.read_sql_query("SELECT ticker, company_name FROM stocks", conn)
    finally:
        conn.close()

    # Stored as 'YYYY-MM-DD 00:00:00+05:30'; the date part is all we need.
    daily["date"] = pd.to_datetime(daily["datetime"].str[:10])
    daily = (
        daily.drop(columns="datetime")
        .dropna(subset=["close"])
        .sort_values(["ticker", "date"])
        .reset_index(drop=True)
    )
    return daily, names


def build_weekly(daily: pd.DataFrame, completed_only: bool) -> pd.DataFrame:
    """Resample to weeks ending Friday. Optionally drop the in-progress week."""
    week_end = daily["date"] + pd.to_timedelta((4 - daily["date"].dt.weekday) % 7, unit="D")

    weekly = (
        daily.assign(week=week_end)
        .groupby(["ticker", "week"], sort=True)
        .agg(
            open=("open", "first"),
            high=("high", "max"),
            low=("low", "min"),
            close=("close", "last"),
            volume=("volume", "sum"),
        )
        .reset_index()
    )

    if completed_only:
        weekly = weekly[weekly["week"] <= daily["date"].max()]

    return weekly.reset_index(drop=True)


def mark_ath_breaks(weekly: pd.DataFrame, min_history_weeks: int) -> pd.DataFrame:
    """Flag weeks whose close beats every earlier weekly close of that ticker."""
    weekly = weekly.copy()
    grouped = weekly.groupby("ticker")["close"]
    weekly["prev_ath"] = grouped.transform(lambda s: s.cummax().shift(1))
    weekly["bar_no"] = weekly.groupby("ticker").cumcount()
    weekly["is_break"] = (
        (weekly["close"] > weekly["prev_ath"])
        & (weekly["bar_no"] >= min_history_weeks)
    )
    return weekly


@st.cache_resource(show_spinner="Building weekly bars...")
def prepared_weekly(
    db_path: str, db_mtime: float, completed_only: bool, min_history_weeks: int,
) -> pd.DataFrame:
    """Weekly bars with ATH breaks marked, cached per DB version and settings."""
    daily, _ = load_daily(db_path, db_mtime)
    return mark_ath_breaks(build_weekly(daily, completed_only), min_history_weeks)


# =========================================================
# Historical base rates
# =========================================================

@st.cache_data(show_spinner="Computing historical base rates...")
def historical_events(_weekly: pd.DataFrame, cache_key: tuple) -> pd.DataFrame:
    """Every past ATH break with a full 24-week look-ahead.

    Gain Wk = close k weeks after the break vs the breakout close.
    Strong Hold = closed above the breakout in >= 20 of the next 24 weeks.
    """
    rows = []
    for ticker, grp in _weekly.groupby("ticker", sort=False):
        closes = grp["close"].to_numpy()
        breaks = np.flatnonzero(grp["is_break"].to_numpy())
        for i in breaks:
            if i + LOOKAHEAD_WEEKS >= len(closes):
                continue
            fwd = closes[i + 1: i + 1 + LOOKAHEAD_WEEKS] / closes[i]
            row = {
                "ticker": ticker,
                "strong_hold": int((fwd > 1).sum() >= STRONG_HOLD_MIN_WEEKS),
            }
            for k in range(1, MAX_SIGNAL_WEEK + 1):
                row[f"gain_w{k}"] = (fwd[k - 1] - 1) * 100
            rows.append(row)
    return pd.DataFrame(rows)


def base_rate_table(events: pd.DataFrame) -> pd.DataFrame:
    """Strong Hold rate per (weeks since break, gain bucket)."""
    tables = []
    for k in range(1, MAX_SIGNAL_WEEK + 1):
        bucket = pd.cut(events[f"gain_w{k}"], bins=GAIN_BINS, labels=GAIN_LABELS)
        t = (
            events.groupby(bucket, observed=False)["strong_hold"]
            .agg(["mean", "count"])
            .reset_index()
            .rename(columns={f"gain_w{k}": "bucket"})
        )
        t["week"] = k
        tables.append(t)
    out = pd.concat(tables, ignore_index=True)
    out["mean"] = out["mean"] * 100
    return out


def median_paths(events: pd.DataFrame) -> pd.DataFrame:
    """Median % of breakout price for Strong Hold vs other events, weeks 0..8."""
    cols = [f"gain_w{k}" for k in range(1, MAX_SIGNAL_WEEK + 1)]
    med = events.groupby("strong_hold")[cols].median()
    med.insert(0, "gain_w0", 0.0)
    return med + 100


# =========================================================
# Current screen
# =========================================================

def screen_current(
    weekly: pd.DataFrame,
    weeks_back: list[int],
    latest_week: pd.Timestamp,
    stale_tickers: set[str],
) -> tuple[pd.DataFrame, dict[str, dict]]:
    """Anchor each ticker on its earliest ATH break inside the selected window."""
    rows = []
    paths = {}

    for ticker, grp in weekly.groupby("ticker", sort=False):
        if ticker in stale_tickers:
            continue
        grp = grp.reset_index(drop=True)
        break_rows = grp.index[grp["is_break"]]
        if len(break_rows) == 0:
            continue

        weeks_since = ((latest_week - grp.loc[break_rows, "week"]).dt.days // 7).to_numpy()
        in_window = [i for i, w in zip(break_rows, weeks_since) if w in weeks_back]
        if not in_window:
            continue

        anchor = in_window[0]
        k = int((latest_week - grp.at[anchor, "week"]).days // 7)
        breakout = grp.at[anchor, "close"]
        after = grp["close"].iloc[anchor + 1:].to_numpy()
        current = grp["close"].iloc[-1]

        if len(after) == 0:
            continue

        rel = after / breakout * 100
        last_break_weeks = int(weeks_since.min())

        def check(week: int, min_gain: float) -> str:
            if k < week:
                return f"Pending ({week - k} wk)"
            gain = rel[week - 1] - 100
            return "PASS" if gain >= min_gain else "FAIL"

        rows.append({
            "Ticker": ticker,
            "Break Week": grp.at[anchor, "week"].date(),
            "Weeks Since Break": k,
            "Breakout Close": round(breakout, 2),
            "Prev ATH": round(grp.at[anchor, "prev_ath"], 2),
            "Weekly Close": round(current, 2),
            "Gain Since Break %": round(rel[-1] - 100, 2),
            "Max Gain Since Break %": round(rel.max() - 100, 2),
            "Max DD Since Break %": round(min(rel.min() - 100, 0.0), 2),
            "Weeks Above Breakout": f"{int((rel > 100).sum())}/{len(rel)}",
            "Above Breakout": bool(current >= breakout),
            "W4 Check": check(WEEK4_CHECK, 0.0),
            "W8 Check (≥2%)": check(WEEK8_CHECK, WEEK8_MIN_GAIN),
            "New ATH Since": last_break_weeks < k,
            "Last ATH (wks ago)": last_break_weeks,
        })
        paths[ticker] = {
            "weeks": list(range(0, len(rel) + 1)),
            "pct": [100.0] + rel.round(2).tolist(),
        }

    return pd.DataFrame(rows), paths


def attach_base_rates(screen: pd.DataFrame, rates: pd.DataFrame) -> pd.DataFrame:
    """Look up the historical Strong Hold rate for each stock's current setup."""
    week = screen["Weeks Since Break"].clip(upper=MAX_SIGNAL_WEEK)
    bucket = pd.cut(screen["Gain Since Break %"], bins=GAIN_BINS, labels=GAIN_LABELS).astype(str)
    lookup = rates.assign(bucket=rates["bucket"].astype(str)).set_index(["week", "bucket"])
    keys = list(zip(week, bucket))
    screen["Gain Bucket"] = bucket
    screen["Hist Strong Hold %"] = [
        round(lookup["mean"].get(key, np.nan), 1) for key in keys
    ]
    screen["Hist Sample"] = [int(lookup["count"].get(key, 0)) for key in keys]
    return screen


def status_label(row) -> str:
    if row["W4 Check"] == "FAIL":
        return "Exit — failed W4"
    if row["W4 Check"] == "PASS":
        return "Hold — passed W4"
    return "Watching — above" if row["Above Breakout"] else "Watching — below"


# =========================================================
# Charts
# =========================================================

def stock_chart(
    bars: pd.DataFrame,
    row: pd.Series,
    title: str,
    interval: str,
) -> go.Figure:
    fig = make_subplots(
        rows=2, cols=1, shared_xaxes=True,
        row_heights=[0.78, 0.22], vertical_spacing=0.03,
    )

    fig.add_trace(go.Candlestick(
        x=bars["x"], open=bars["open"], high=bars["high"],
        low=bars["low"], close=bars["close"], name="Price",
        increasing_line_color=COLOR_UP, decreasing_line_color=COLOR_DOWN,
        showlegend=False,
    ), row=1, col=1)

    vol_colors = np.where(bars["close"] >= bars["open"], COLOR_UP, COLOR_DOWN)
    fig.add_trace(go.Bar(
        x=bars["x"], y=bars["volume"], marker_color=vol_colors,
        opacity=0.5, name="Volume", showlegend=False,
    ), row=2, col=1)

    break_week = pd.Timestamp(row["Break Week"])
    fig.add_hline(
        y=row["Breakout Close"], line_dash="dash", line_color=COLOR_ATH, line_width=1.5,
        annotation_text=f"Breakout {row['Breakout Close']:,.2f}",
        annotation_position="top left", row=1, col=1,
    )
    fig.add_hline(
        y=row["Prev ATH"], line_dash="dot", line_color=COLOR_PREV_ATH, line_width=1,
        annotation_text=f"Prev ATH {row['Prev ATH']:,.2f}",
        annotation_position="bottom left", row=1, col=1,
    )
    # Shade from the start of the breakout week to the end of the chart.
    fig.add_vrect(
        x0=break_week - pd.Timedelta(days=4), x1=bars["x"].max() + pd.Timedelta(days=3),
        fillcolor=COLOR_ATH, opacity=0.07, line_width=0, row=1, col=1,
    )
    fig.add_trace(go.Scatter(
        x=[break_week if interval == "Weekly" else bars.loc[bars["x"] <= break_week, "x"].max()],
        y=[row["Breakout Close"]], mode="markers",
        marker=dict(symbol="star", size=14, color=COLOR_ATH, line=dict(color="white", width=1)),
        name="ATH break", showlegend=False,
    ), row=1, col=1)

    fig.update_layout(
        title=dict(text=title, font=dict(size=14)),
        height=430, margin=dict(l=10, r=10, t=50, b=10),
        xaxis_rangeslider_visible=False, hovermode="x unified",
    )
    if interval == "Daily":
        fig.update_xaxes(rangebreaks=[dict(bounds=["sat", "mon"])])
    return fig


def normalized_paths_chart(
    paths: dict[str, dict],
    reference: pd.DataFrame,
    tickers: list[str],
) -> go.Figure:
    fig = go.Figure()
    for ticker in tickers:
        p = paths[ticker]
        fig.add_trace(go.Scatter(
            x=p["weeks"], y=p["pct"], mode="lines+markers",
            name=ticker.replace(".NS", ""), line=dict(width=1.5), marker=dict(size=4),
            opacity=0.75,
        ))

    ref_weeks = list(range(0, MAX_SIGNAL_WEEK + 1))
    if 1 in reference.index:
        fig.add_trace(go.Scatter(
            x=ref_weeks, y=reference.loc[1].to_numpy(), mode="lines",
            name="Hist. median — Strong Hold",
            line=dict(color=COLOR_UP, width=4, dash="dash"),
        ))
    if 0 in reference.index:
        fig.add_trace(go.Scatter(
            x=ref_weeks, y=reference.loc[0].to_numpy(), mode="lines",
            name="Hist. median — Other",
            line=dict(color=COLOR_DOWN, width=4, dash="dash"),
        ))

    fig.add_hline(y=100, line_dash="dot", line_color="gray")
    fig.add_vline(x=WEEK4_CHECK, line_dash="dot", line_color="gray",
                  annotation_text="W4 check", annotation_position="top")
    fig.update_layout(
        title="Price path since breakout (% of breakout close) vs historical medians",
        xaxis_title="Weeks after ATH break",
        yaxis_title="% of breakout close",
        height=480, margin=dict(l=10, r=10, t=50, b=10),
        legend=dict(font=dict(size=10)),
    )
    return fig


def gain_bar_chart(screen: pd.DataFrame) -> go.Figure:
    df = screen.sort_values("Gain Since Break %")
    colors = np.where(df["Gain Since Break %"] >= 0, COLOR_UP, COLOR_DOWN)
    fig = go.Figure(go.Bar(
        x=df["Gain Since Break %"], y=df["Ticker"].str.replace(".NS", "", regex=False),
        orientation="h", marker_color=colors,
        customdata=np.stack([df["Weeks Since Break"], df["Hist Strong Hold %"]], axis=-1),
        hovertemplate="%{y}: %{x:.2f}%<br>Weeks since break: %{customdata[0]}"
                      "<br>Hist Strong Hold: %{customdata[1]}%<extra></extra>",
    ))
    fig.add_vline(x=0, line_color="gray")
    fig.update_layout(
        title="Gain since breakout",
        xaxis_title="% vs breakout close",
        height=max(320, 22 * len(df) + 80),
        margin=dict(l=10, r=10, t=50, b=10),
    )
    return fig


# =========================================================
# Page body
# =========================================================

# Status -> icon, in the order shown on the page.
STATUS_ICONS = {
    "Hold — passed W4": "🟢",
    "Watching — above": "🔵",
    "Watching — below": "🟠",
    "Exit — failed W4": "🔴",
}

STATUS_HELP = (
    "🟢 **Hold** – 4+ weeks since the break and the week-4 close was at or above the "
    "breakout close.  \n"
    "🔵 **Watching — above** – under 4 weeks old, currently above the breakout close.  \n"
    "🟠 **Watching — below** – under 4 weeks old, currently below the breakout close.  \n"
    "🔴 **Exit** – the week-4 close was below the breakout close (failed breakout)."
)


def run_state_key(db_path: Path) -> str:
    """Session key that remembers a 'Run screen' click for this DB."""
    return f"ath_screen_run_{db_path.stem}"


def render_screen(
    db_path: Path,
    rates_db_path: Path | None = None,
    universe: set[str] | None = None,
    require_run_button: bool = False,
    rates_choices: dict[str, Path] | None = None,
) -> None:
    """Render the screen for one price DB.

    rates_db_path: DB used for the historical base rates (defaults to db_path).
    universe: limit the screen to these tickers.
    require_run_button: show results only after a 'Run screen' click.
    rates_choices: label -> DB offered as the base-rate source under
        Advanced settings (overrides rates_db_path).
    """

    if not db_path.exists():
        st.error(f"Database not found: {db_path}")
        return

    # ---------- Settings ----------
    with st.container(border=True):
        st.markdown("#### 🎯 What are you looking for?")
        left, right = st.columns(2)
        with left:
            weeks_back = st.pills(
                "Broke its all-time high this many weeks ago",
                options=list(range(1, MAX_SIGNAL_WEEK + 1)),
                default=[2, 3, 4],
                selection_mode="multi",
                format_func=lambda w: f"{w} wk",
                help="The strategy uses breakouts 2–4 weeks old: old enough to judge, "
                     "early enough to act.",
            )
        with right:
            status_filter = st.pills(
                "Show stocks that are",
                options=list(STATUS_ICONS),
                default=list(STATUS_ICONS),
                selection_mode="multi",
                format_func=lambda s: f"{STATUS_ICONS[s]} {s}",
                help=STATUS_HELP,
            )

        with st.expander("⚙️ Advanced settings"):
            a1, a2 = st.columns(2)
            with a1:
                min_history = st.number_input(
                    "Ignore stocks listed for fewer than N weeks",
                    min_value=4, max_value=520, value=52, step=4,
                    help="Newly listed stocks 'break their ATH' almost every week; "
                         "this skips them until they have enough history.",
                )
                if rates_choices:
                    rates_label = st.radio(
                        "Historical probabilities based on",
                        list(rates_choices),
                        help="Where the 'Hist Strong Hold %' numbers come from. "
                             "A larger history gives steadier numbers.",
                    )
                    rates_db_path = rates_choices[rates_label]
            with a2:
                completed_only = st.toggle(
                    "Use completed weeks only", value=True,
                    help="Ignore the current, still-forming week so the screen uses final "
                         "weekly closes.",
                )
                hide_new_ath = st.toggle(
                    "Hide stocks that made a newer ATH since", value=False,
                    help="Keep only stocks whose latest ATH break is the one in the window.",
                )

        if require_run_button:
            run_key = run_state_key(db_path)
            if st.button("▶️ Run screen", type="primary", width="stretch"):
                if not st.session_state.get(run_key):
                    # Rerun so anything drawn above (e.g. a progress card) sees the click.
                    st.session_state[run_key] = True
                    st.rerun()

    rates_db_path = rates_db_path if rates_db_path and rates_db_path.exists() else db_path

    if require_run_button and not st.session_state.get(run_key):
        st.info("Choose what you are looking for above, then click **▶️ Run screen**.")
        return

    if not weeks_back:
        st.warning("Pick at least one 'weeks ago' value above.")
        return

    if not status_filter:
        st.warning("Pick at least one status above.")
        return

    # ---------- Data ----------
    db_mtime = db_path.stat().st_mtime
    daily, names = load_daily(str(db_path), db_mtime)
    weekly = prepared_weekly(str(db_path), db_mtime, completed_only, int(min_history))

    if universe is not None:
        daily = daily[daily["ticker"].isin(universe)]
        weekly = weekly[weekly["ticker"].isin(universe)]

    if daily.empty:
        st.warning("No price data for the selected stocks yet — download it first.")
        return

    latest_day = daily["date"].max()
    latest_week = weekly["week"].max()

    last_bar = daily.groupby("ticker")["date"].max()
    stale = last_bar[last_bar < latest_day - pd.Timedelta(days=STALE_AFTER_DAYS)]

    # Base rates can come from a larger DB than the one being screened.
    rates_mtime = rates_db_path.stat().st_mtime
    rates_weekly = prepared_weekly(str(rates_db_path), rates_mtime, completed_only, int(min_history))
    events = historical_events(
        rates_weekly, (str(rates_db_path), rates_mtime, completed_only, int(min_history))
    )
    rates = base_rate_table(events)
    reference = median_paths(events)

    screen, paths = screen_current(weekly, weeks_back, latest_week, set(stale.index))

    st.caption(
        f"📅 Prices up to **{latest_day:%d %b %Y}** · screen uses the week ending "
        f"**{latest_week:%d %b %Y}** · {daily['ticker'].nunique():,} stocks checked"
        + (f" · ⚠️ {len(stale)} with old data skipped" if len(stale) else "")
    )

    if len(stale):
        with st.expander(f"⚠️ {len(stale)} stocks skipped because their data is out of date"):
            st.caption(
                f"No prices after "
                f"{(latest_day - pd.Timedelta(days=STALE_AFTER_DAYS)):%d %b %Y}. "
                "Update the price data to include them."
            )
            st.dataframe(
                stale.rename("Last bar").dt.date.reset_index()
                .sort_values("Last bar").reset_index(drop=True),
                width="stretch", height=260,
            )

    if screen.empty:
        st.warning("No stocks broke their all-time high in the selected weeks.")
        return

    screen = attach_base_rates(screen, rates)
    screen["Status"] = screen.apply(status_label, axis=1)
    screen = screen.merge(names, left_on="Ticker", right_on="ticker", how="left").drop(columns="ticker")
    screen["Company"] = screen["company_name"].fillna("")
    screen = screen.drop(columns="company_name")
    screen["Screener"] = (
        "https://www.screener.in/company/"
        + screen["Ticker"].str.replace(r"\.(NS|BO)$", "", regex=True) + "/"
    )

    screen = screen[screen["Status"].isin(status_filter)]
    if hide_new_ath:
        screen = screen[~screen["New ATH Since"]]

    if screen.empty:
        st.warning("No stocks match the current filters.")
        return

    # ---------- Summary ----------
    counts = screen["Status"].value_counts()
    m = st.columns(len(STATUS_ICONS) + 1)
    m[0].metric("Stocks found", len(screen), border=True)
    for col, (status, icon) in zip(m[1:], STATUS_ICONS.items()):
        col.metric(f"{icon} {status}", int(counts.get(status, 0)), border=True)

    tab_table, tab_overview, tab_charts, tab_about = st.tabs(
        ["📋 Results", "📊 Overview", "🕯️ Stock charts", "ℹ️ How it works"]
    )

    # ---------- Results table ----------
    with tab_table:
        c1, c2 = st.columns([3, 1], vertical_alignment="bottom")
        with c1:
            sort_label = st.selectbox("Sort by", list(SORT_OPTIONS), index=0)

        sort_col, ascending = SORT_OPTIONS[sort_label]
        screen = screen.sort_values(sort_col, ascending=ascending, na_position="last").reset_index(drop=True)

        table_cols = [
            "Ticker", "Company", "Status", "Weeks Since Break", "Gain Since Break %",
            "Hist Strong Hold %", "W4 Check", "W8 Check (≥2%)", "Breakout Close",
            "Weekly Close", "Max Gain Since Break %", "Max DD Since Break %",
            "Weeks Above Breakout", "Break Week", "Last ATH (wks ago)", "Prev ATH",
            "Hist Sample", "Screener",
        ]
        with c2:
            st.download_button(
                "⬇️ Download CSV",
                screen[table_cols].to_csv(index=False).encode("utf-8"),
                file_name=f"ath_week4_screen_{latest_week:%Y%m%d}.csv",
                mime="text/csv",
                width="stretch",
            )

        st.dataframe(
            screen[table_cols].assign(
                Ticker=screen["Ticker"].str.replace(".NS", "", regex=False),
                Status=screen["Status"].map(lambda s: f"{STATUS_ICONS[s]} {s}"),
            ),
            width="stretch",
            hide_index=True,
            column_config={
                "Status": st.column_config.TextColumn(help=STATUS_HELP),
                "Weeks Since Break": st.column_config.NumberColumn("Weeks Since Break"),
                "Gain Since Break %": st.column_config.NumberColumn(
                    format="%.2f%%", help="Latest weekly close vs the breakout close.",
                ),
                "Max Gain Since Break %": st.column_config.NumberColumn(format="%.2f%%"),
                "Max DD Since Break %": st.column_config.NumberColumn(
                    format="%.2f%%", help="Lowest weekly close since the break vs the breakout close.",
                ),
                "Hist Strong Hold %": st.column_config.ProgressColumn(
                    min_value=0, max_value=100, format="%.1f%%",
                    help="Of past breakouts in the same spot (same weeks since break and gain "
                         f"range), the share that closed above the breakout in ≥ "
                         f"{STRONG_HOLD_MIN_WEEKS} of the next {LOOKAHEAD_WEEKS} weeks.",
                ),
                "W4 Check": st.column_config.TextColumn(
                    help="PASS if the week-4 close was at or above the breakout close.",
                ),
                "W8 Check (≥2%)": st.column_config.TextColumn(
                    help=f"PASS if the week-8 close was ≥ {WEEK8_MIN_GAIN:g}% above the "
                         "breakout close.",
                ),
                "Weeks Above Breakout": st.column_config.TextColumn(
                    help="Weekly closes above the breakout close / weeks since the break.",
                ),
                "Hist Sample": st.column_config.NumberColumn(
                    help="Number of past breakouts behind the Hist Strong Hold %.",
                ),
                "Screener": st.column_config.LinkColumn(display_text="Open ↗"),
            },
        )

    # ---------- Overview charts ----------
    with tab_overview:
        left, right = st.columns(2)
        with left:
            st.plotly_chart(gain_bar_chart(screen), width="stretch")
            st.caption("Green = above the breakout close today, red = below it.")
        with right:
            st.plotly_chart(
                normalized_paths_chart(paths, reference, screen["Ticker"].tolist()),
                width="stretch",
            )
            st.caption(
                "Each line is a stock's price since its breakout (100 = breakout close). "
                "Dashed lines show how past winners (green) and the rest (red) moved."
            )

    # ---------- Individual charts ----------
    with tab_charts:
        c1, c2, c3, c4 = st.columns(4, vertical_alignment="bottom")
        with c1:
            interval = st.segmented_control(
                "Candles", ["Weekly", "Daily"], default="Weekly",
            ) or "Weekly"
        with c2:
            lookback_label = st.selectbox("Show the last", list(CHART_LOOKBACK), index=1)
        with c3:
            charts_per_page = st.selectbox("Charts per page", [6, 10, 20, 40], index=1)

        pages_total = max(1, int(np.ceil(len(screen) / charts_per_page)))
        with c4:
            page = st.number_input(
                f"Page (of {pages_total})", min_value=1, max_value=pages_total, value=1, step=1,
            )
        st.caption(
            f"Sorted by **{sort_label.lower()}** (change it on the Results tab). "
            "★ marks the breakout week; the dashed line is the breakout close."
        )
        subset = screen.iloc[(page - 1) * charts_per_page: page * charts_per_page]

        lookback_weeks = CHART_LOOKBACK[lookback_label]
        chart_start = latest_week - pd.Timedelta(weeks=lookback_weeks)

        source = weekly if interval == "Weekly" else daily
        x_col = "week" if interval == "Weekly" else "date"

        grid = st.columns(2)
        for i, (_, row) in enumerate(subset.iterrows()):
            bars = source[(source["ticker"] == row["Ticker"]) & (source[x_col] >= chart_start)]
            bars = bars.rename(columns={x_col: "x"})
            title = (
                f"{STATUS_ICONS[row['Status']]} {row['Ticker'].replace('.NS', '')} · "
                f"{row['Gain Since Break %']:+.1f}% in {row['Weeks Since Break']} wk · "
                f"Hist SH {row['Hist Strong Hold %']}%"
            )
            with grid[i % 2]:
                st.plotly_chart(
                    stock_chart(bars, row, title, interval),
                    width="stretch",
                    key=f"chart_{row['Ticker']}",
                )

    # ---------- Method ----------
    with tab_about:
        st.markdown(
            "#### The strategy\n"
            "1. A stock's **weekly close breaks its all-time high** (the breakout close).\n"
            f"2. **Week 4:** still at or above the breakout close → hold; below → likely a "
            "failed breakout, exit.\n"
            f"3. **Week 8:** a close ≥ {WEEK8_MIN_GAIN:g}% above the breakout strengthens "
            "the case.\n"
            f"4. A **Strong Hold** is a breakout that closed above the breakout price in "
            f"≥ {STRONG_HOLD_MIN_WEEKS} of the next {LOOKAHEAD_WEEKS} weeks.\n\n"
            "#### Status\n"
            f"{STATUS_HELP}\n\n"
            "#### The historical numbers\n"
            f"- **Events:** every weekly close above all prior weekly closes (after "
            f"≥ {int(min_history)} weeks of history) with a full {LOOKAHEAD_WEEKS}-week "
            f"look-ahead, taken from `{rates_db_path.name}` — **{len(events):,} events**, "
            f"Strong Hold rate **{events['strong_hold'].mean() * 100:.1f}%** overall.\n"
            "- **Hist Strong Hold %:** for each screened stock, the share of past events with "
            "the same weeks since the break and the same gain range that became Strong Holds.\n"
            "- Consecutive ATH weeks each count as an event, prices are not adjusted for every "
            "corporate action, and the universe is today's tickers (survivorship bias), so "
            "treat these as rough base rates, not expected returns."
        )
