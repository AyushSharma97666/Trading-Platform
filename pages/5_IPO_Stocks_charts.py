import json
import sys
from datetime import datetime
from pathlib import Path

import mplfinance as mpf
import numpy as np
import pandas as pd
import streamlit as st
import yfinance as yf

PROJECT_ROOT = Path(__file__).resolve().parent.parent

if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import config
import pages.utils.stock_utils as stock_utils
from pages.utils.ipo_selection import (
    MONTH_NAMES, describe_selection, filter_by_issue_end, issue_end_years,
)
from pages.utils.price_charts import PLOTLY_CONFIG, candlestick_chart
from pages.utils.page_ui import (
    DONE_BADGE, READY_BADGE, TODO_BADGE, WAITING_BADGE, flash, show_flash, step_card,
)


st.set_page_config(page_title="IPO Stock Charts", page_icon="🚀", layout="wide")


CHART_DIR = config.IPO_CHARTS_DIR
IPO_EXCEL = config.IPO_SYMBOLS_EXCEL

# Distance from the period high per symbol (0.05 = 5% below), used for ordering.
RANKS_FILE = CHART_DIR / "ranks.json"
# Period, run time, failed symbols and last/high close of the last chart run.
META_FILE = CHART_DIR / "meta.json"
# Daily OHLCV of the last chart run, drawn as interactive charts on the page.
PRICES_FILE = CHART_DIR / "prices.csv"
PRICE_COLUMNS = ["Open", "High", "Low", "Close", "Volume"]

PERIOD_LABELS = {"3mo": "3 months", "6mo": "6 months", "1y": "1 year", "2y": "2 years"}

# Charts older than this are flagged for a refresh.
CHARTS_MAX_AGE_DAYS = 2

NEAR_HIGH_PCT = 10

SORT_OPTIONS = {
    "Closest to their high": ("Below High %", True),
    "Newest listing": ("Listed", False),
    "Best vs issue price": ("vs Issue %", False),
    "Company name": ("Company", True),
}


# =========================================================
# Data
# =========================================================

@st.cache_data(show_spinner=False)
def load_ipo_list(path: str, mtime: float) -> pd.DataFrame:
    """IPO symbols with company, issue price, issue end and listing date. mtime busts the cache."""
    raw = pd.read_excel(path)
    ipos = pd.DataFrame({
        "Symbol": raw["Symbol Yahoo"].astype(str).str.strip(),
        "Company": raw["COMPANY NAME"].fillna("").astype(str),
        "Issue Price": pd.to_numeric(raw["ISSUE PRICE"], errors="coerce"),
        "Issue End": pd.to_datetime(raw["ISSUE END DATE"], errors="coerce", format="mixed"),
        # Dates, plus '-' for IPOs not listed yet.
        "Listed": pd.to_datetime(raw["DATE OF LISTING"], errors="coerce", format="mixed"),
    })
    ipos = ipos[ipos["Symbol"].ne("") & ipos["Symbol"].ne("nan")]
    return ipos.drop_duplicates("Symbol").reset_index(drop=True)


@st.cache_data(show_spinner=False)
def load_prices(path: str, mtime: float) -> dict[str, pd.DataFrame]:
    """symbol -> daily OHLCV from the last chart run. mtime busts the cache."""
    prices = pd.read_csv(path, parse_dates=["Date"])
    return {
        symbol: grp.drop(columns="Symbol").set_index("Date")
        for symbol, grp in prices.groupby("Symbol")
    }


def read_json(path: Path, default: dict) -> dict:
    try:
        with path.open(encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def write_json(path: Path, data: dict) -> None:
    with path.open("w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=1)


def regenerate_charts(symbols: list[str], period: str, progress) -> dict:
    """Download each symbol, save its candlestick chart and record ranks/meta.

    The new set replaces the charts of the previous run.
    """
    CHART_DIR.mkdir(parents=True, exist_ok=True)
    for old in CHART_DIR.glob("*.png"):
        try:
            old.unlink()
        except OSError:
            pass

    ranks, stocks, failed, frames = {}, {}, [], []
    total = len(symbols)

    for idx, symbol in enumerate(symbols):
        progress(idx / total, f"[{idx + 1}/{total}] Downloading {symbol}...")
        try:
            df = yf.Ticker(symbol).history(period=period)
            if df.empty:
                failed.append(symbol)
                continue

            mpf.plot(
                df, type="candle", volume=False, title=symbol,
                figsize=(16, 7), savefig=str(CHART_DIR / f"{symbol}.png"),
            )

            high_close = float(df["Close"].max())
            latest_close = float(df["Close"].iloc[-1])
            ranks[symbol] = round((high_close - latest_close) / high_close, 2)
            stocks[symbol] = {"close": round(latest_close, 2), "high": round(high_close, 2)}

            frame = df[PRICE_COLUMNS].copy()
            frame.index = frame.index.tz_localize(None).normalize()
            frame.insert(0, "Symbol", symbol)
            frames.append(frame)
        except Exception as e:  # noqa: BLE001 - one bad symbol must not stop the run
            print(f"Failed to generate chart for {symbol}: {e}")
            failed.append(symbol)

    meta = {
        "period": period,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "failed": failed,
        "stocks": stocks,
    }
    write_json(RANKS_FILE, ranks)
    write_json(META_FILE, meta)
    if frames:
        pd.concat(frames).round(2).to_csv(PRICES_FILE, index_label="Date")
    else:
        PRICES_FILE.unlink(missing_ok=True)
    return meta


def build_gallery(ipos: pd.DataFrame, ranks: dict, meta: dict, charted: set[str]) -> pd.DataFrame:
    stocks = meta.get("stocks", {})
    gallery = ipos.copy()
    gallery["Below High %"] = gallery["Symbol"].map(ranks).astype(float) * 100
    gallery["Last Close"] = gallery["Symbol"].map(lambda s: stocks.get(s, {}).get("close"))
    gallery["Last Close"] = pd.to_numeric(gallery["Last Close"], errors="coerce")
    gallery["vs Issue %"] = (gallery["Last Close"] / gallery["Issue Price"] - 1) * 100
    gallery["Has Chart"] = gallery["Symbol"].isin(charted)
    return gallery


# =========================================================
# Card
# =========================================================

def ipo_card(row: pd.Series, history: pd.DataFrame | None) -> None:
    symbol = row["Symbol"]
    with st.container(border=True):
        h1, h2 = st.columns([3, 1], vertical_alignment="center")
        with h1:
            st.markdown(f"#### {symbol}")
            st.caption(row["Company"] or "—")
        with h2:
            st.link_button("Screener ↗", stock_utils.screener_company_url(symbol), width="stretch")

        badges = []
        below = row["Below High %"]
        if pd.notna(below):
            color = "green" if below <= 5 else "blue" if below <= NEAR_HIGH_PCT else "orange" if below <= 25 else "red"
            badges.append(f":{color}-badge[{'At its high' if below == 0 else f'{below:.0f}% below high'}]")
        vs_issue = row["vs Issue %"]
        if pd.notna(vs_issue):
            badges.append(f":{'green' if vs_issue >= 0 else 'red'}-badge[{vs_issue:+.0f}% vs issue price]")
        if pd.notna(row["Issue End"]):
            badges.append(f":gray-badge[Issue ended {row['Issue End']:%d %b %Y}]")
        if pd.notna(row["Listed"]):
            badges.append(f":gray-badge[Listed {row['Listed']:%d %b %Y}]")
        if badges:
            st.markdown(" ".join(badges))

        details = []
        if pd.notna(row["Last Close"]):
            details.append(f"Last close ₹{row['Last Close']:,.2f}")
        if pd.notna(row["Issue Price"]):
            details.append(f"Issue price ₹{row['Issue Price']:,.0f}")
        details.append(f"[Yahoo Finance ↗](https://finance.yahoo.com/quote/{symbol}/)")
        st.caption(" · ".join(details))

        chart_path = CHART_DIR / f"{symbol}.png"
        if history is not None and not history.empty:
            st.plotly_chart(
                candlestick_chart(history, ref_lines={"Issue price": row["Issue Price"]}),
                width="stretch",
                config=PLOTLY_CONFIG,
                key=f"ipo_chart_{symbol}",
            )
        elif chart_path.exists():
            # Charts made before prices.csv existed: show the saved image.
            st.image(str(chart_path), width="stretch")


# =========================================================
# Header
# =========================================================

st.title("🚀 Latest IPO Stock Charts")
st.caption(
    "Candlestick charts for recently listed IPOs — see how far each one trades from its "
    "high and from its issue price, with links to Screener for the fundamentals."
)

show_flash()

# Filled in below, once the selection is known.
progress_cards = st.container()


# =========================================================
# Step 1: select by issue end date
# =========================================================

all_ipos = load_ipo_list(str(IPO_EXCEL), IPO_EXCEL.stat().st_mtime)

st.subheader("① Select IPOs by issue end date")
with st.container(border=True):
    y1, y2 = st.columns(2)
    with y1:
        selected_years = st.multiselect(
            "Year", issue_end_years(all_ipos), placeholder="Any year", key="ipo_years",
        )
    with y2:
        selected_months = st.multiselect(
            "Month", list(MONTH_NAMES), format_func=MONTH_NAMES.get,
            placeholder="Any month", key="ipo_months",
        )
    st.caption(
        "Pick one or more years, months, or both. Only a year means all its months; "
        "only a month means that month in every year."
    )

has_selection = bool(selected_years or selected_months)
selection_label = describe_selection(selected_years, selected_months)
ipos = (
    filter_by_issue_end(all_ipos, selected_years, selected_months)
    if has_selection else all_ipos.iloc[0:0]
)


# =========================================================
# Current state of the selected IPOs
# =========================================================

symbols = ipos["Symbol"].tolist()

ranks = read_json(RANKS_FILE, {})
meta = read_json(META_FILE, {})
prices = load_prices(str(PRICES_FILE), PRICES_FILE.stat().st_mtime) if PRICES_FILE.exists() else {}
charted = {p.stem for p in CHART_DIR.glob("*.png")} if CHART_DIR.exists() else set()

n_charts = len(set(symbols) & charted)
known_failed = set(meta.get("failed", []))
# Symbols that have no chart and did not simply fail on the last run (new IPOs).
missing = [s for s in symbols if s not in charted and s not in known_failed]

if meta.get("generated_at"):
    generated_at = pd.Timestamp(meta["generated_at"])
elif charted:
    generated_at = pd.Timestamp(
        datetime.fromtimestamp(max(p.stat().st_mtime for p in CHART_DIR.glob("*.png")))
    )
else:
    generated_at = None

charts_age_days = (pd.Timestamp.now() - generated_at).days if generated_at is not None else None
charts_ok = n_charts > 0 and not missing and charts_age_days <= CHARTS_MAX_AGE_DAYS


# =========================================================
# Progress
# =========================================================

s1, s2, s3 = progress_cards.columns(3)
step_card(
    s1, "①", "Select", DONE_BADGE if symbols else TODO_BADGE,
    f"{len(symbols)} of {len(all_ipos)} IPOs · {selection_label}" if has_selection
    else f"Pick a year or month ({len(all_ipos)} IPOs in {IPO_EXCEL.name})",
)
step_card(
    s2, "②", "Charts", DONE_BADGE if charts_ok else TODO_BADGE if symbols else WAITING_BADGE,
    (f"{n_charts} charts · made {generated_at:%d %b %Y, %H:%M}" if charts_ok
     else "Select IPOs in step ① first" if not symbols
     else "No charts for this selection yet — generate them" if n_charts == 0
     else f"{len(missing)} selected IPOs without a chart" if missing
     else f"Made {charts_age_days} days ago — regenerate for fresh prices"),
)
step_card(
    s3, "③", "Browse", READY_BADGE if n_charts else WAITING_BADGE,
    "Filter and sort the gallery below" if n_charts else "Generate the charts in step ② first",
)


if not has_selection:
    st.info("👆 Select at least one year or month to continue.")
    st.stop()
if not symbols:
    st.warning(f"No IPO issue ended in {selection_label}. Try another year or month.")
    st.stop()


# =========================================================
# Step 2: charts
# =========================================================

charts_title = (
    f"② Charts — {n_charts} of {len(symbols)} ready, made {generated_at:%d %b %Y %H:%M}"
    if n_charts else f"② Charts — none generated yet for {selection_label}"
)

with st.expander(charts_title, expanded=not charts_ok):
    c1, c2 = st.columns([1, 2], vertical_alignment="bottom")
    with c1:
        last_period = meta.get("period", "1y")
        chart_period = st.segmented_control(
            "Chart period",
            list(PERIOD_LABELS),
            default=last_period if last_period in PERIOD_LABELS else "1y",
            format_func=PERIOD_LABELS.get,
            help="How much price history each chart shows. 'Below high' is measured over "
                 "this period.",
        ) or "1y"
    with c2:
        regenerate = st.button(
            f"🔄 Generate charts for {len(symbols)} selected IPOs",
            type="secondary" if charts_ok else "primary",
            width="stretch",
        )

    st.caption(
        f"Downloads prices from Yahoo Finance for the selected IPOs only and **replaces the "
        f"previously generated charts**. "
        f"Charts are saved in `{CHART_DIR.relative_to(config.PROJECT_ROOT)}`."
    )
    failed_selected = known_failed.intersection(symbols)
    if failed_selected:
        st.caption(
            f"⚠️ No Yahoo data on the last run for {len(failed_selected)}: "
            + ", ".join(sorted(failed_selected))
        )

    if regenerate:
        bar = st.progress(0.0, text="Starting chart generation...")
        new_meta = regenerate_charts(symbols, chart_period, lambda f, text: bar.progress(f, text=text))
        bar.empty()
        flash(
            "success",
            f"✅ Made {len(new_meta['stocks'])} of {len(symbols)} charts for {selection_label} "
            f"({PERIOD_LABELS[chart_period]} of prices).",
        )
        if new_meta["failed"]:
            flash("warning", f"No Yahoo data for {len(new_meta['failed'])} IPOs (usually listed today or not yet on Yahoo).")
        st.rerun()

if not n_charts:
    st.info(f"👆 Generate the charts for {selection_label} in step ② to see them here.")
    st.stop()


# =========================================================
# Step 3: browse
# =========================================================

st.subheader("③ Browse IPOs")

gallery = build_gallery(ipos, ranks, meta, charted)

with st.container(border=True):
    f1, f2, f3 = st.columns([2, 1, 1])
    with f1:
        search = st.text_input("Search", placeholder="Symbol or company name")
    with f2:
        sort_label = st.selectbox("Sort by", list(SORT_OPTIONS))
    with f3:
        per_page = st.selectbox("Charts per page", [10, 20, 50], index=0)

    t1, t2 = st.columns(2)
    with t1:
        near_high_only = st.toggle(
            f"Only within {NEAR_HIGH_PCT}% of their high", value=False,
        )
    with t2:
        above_issue_only = st.toggle("Only above issue price", value=False)

view = gallery
if search:
    needle = search.strip().lower()
    view = view[
        view["Symbol"].str.lower().str.contains(needle, regex=False)
        | view["Company"].str.lower().str.contains(needle, regex=False)
    ]
if near_high_only:
    view = view[view["Below High %"] <= NEAR_HIGH_PCT]
if above_issue_only:
    view = view[view["vs Issue %"] >= 0]

sort_col, ascending = SORT_OPTIONS[sort_label]
view = view.sort_values(sort_col, ascending=ascending, na_position="last").reset_index(drop=True)

# ---------- Summary ----------
period_label = PERIOD_LABELS.get(meta.get("period"), "chart period")
m = st.columns(4)
m[0].metric("IPOs shown", f"{len(view)} / {len(gallery)}", border=True)
m[1].metric("Charts ready", f"{n_charts} / {len(gallery)}", border=True)
m[2].metric(
    f"Within {NEAR_HIGH_PCT}% of high", int((gallery["Below High %"] <= NEAR_HIGH_PCT).sum()),
    help=f"Latest close within {NEAR_HIGH_PCT}% of the highest close in the last {period_label}.",
    border=True,
)
priced = gallery["vs Issue %"].notna()
m[3].metric(
    "Above issue price",
    f"{int((gallery['vs Issue %'] >= 0).sum())} / {int(priced.sum())}" if priced.any() else "—",
    help="Needs the charts made at least once with this page version.",
    border=True,
)

if view.empty:
    st.warning("No IPOs match the filters.")
    st.stop()

tab_charts, tab_table = st.tabs(["🖼️ Charts", "📋 Table"])

with tab_charts:
    # IPOs without price data get no card; the table marks them instead.
    charted_view = view[view["Has Chart"] | view["Symbol"].isin(prices)].reset_index(drop=True)
    no_data = len(view) - len(charted_view)

    pages_total = max(1, int(np.ceil(len(charted_view) / per_page)))
    p1, p2 = st.columns([1, 3], vertical_alignment="bottom")
    with p1:
        page = st.number_input(
            f"Page (of {pages_total})", min_value=1, max_value=pages_total, value=1, step=1,
        )
    with p2:
        st.caption(
            f"Showing {(page - 1) * per_page + 1}–{min(page * per_page, len(charted_view))} of "
            f"{len(charted_view)} · sorted by **{sort_label.lower()}** · charts cover the last "
            f"{period_label}. Dashed line = issue price. Hover for prices, drag to zoom, "
            "double-click to reset."
            + (f" {no_data} IPO(s) without price data are listed only in the Table tab."
               if no_data else "")
        )
    if not prices:
        st.info(
            "These are the old static chart images. Click **🔄 Generate charts** in step ② once "
            "to switch to interactive charts."
        )

    subset = charted_view.iloc[(page - 1) * per_page: page * per_page]
    # One st.columns row per pair keeps the two cards of a row aligned.
    for start in range(0, len(subset), 2):
        for col, (_, row) in zip(st.columns(2), subset.iloc[start:start + 2].iterrows()):
            with col:
                ipo_card(row, prices.get(row["Symbol"]))

with tab_table:
    table = view.assign(
        Listed=view["Listed"].dt.date,
        **{"Issue End": view["Issue End"].dt.date},
        Chart=(view["Has Chart"] | view["Symbol"].isin(prices)).map(
            {True: "✅ Available", False: "❌ Not available"}
        ),
        Screener=view["Symbol"].map(stock_utils.screener_company_url),
    )[[
        "Symbol", "Company", "Issue End", "Listed", "Issue Price", "Last Close", "vs Issue %",
        "Below High %", "Chart", "Screener",
    ]]
    st.dataframe(
        table,
        width="stretch",
        hide_index=True,
        column_config={
            "Issue Price": st.column_config.NumberColumn(format="₹%.0f"),
            "Last Close": st.column_config.NumberColumn(format="₹%.2f"),
            "vs Issue %": st.column_config.NumberColumn(
                format="%+.1f%%", help="Last close vs the IPO issue price.",
            ),
            "Below High %": st.column_config.NumberColumn(
                format="%.0f%%", help=f"How far the last close is below the highest close in the last {period_label}.",
            ),
            "Screener": st.column_config.LinkColumn(display_text="Open ↗"),
        },
    )
    st.download_button(
        "⬇️ Download CSV",
        table.to_csv(index=False).encode("utf-8"),
        file_name=f"ipo_stocks_{datetime.now():%Y%m%d}.csv",
        mime="text/csv",
    )
