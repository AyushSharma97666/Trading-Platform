import re
import sqlite3
import sys
from pathlib import Path

import pandas as pd
import streamlit as st

PROJECT_ROOT = Path(__file__).resolve().parent.parent

if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import config
import pages.utils.result_prediction_charts as charts
import pages.utils.result_predictions as predictions
from pages.utils import forecast_runner
from pages.utils.page_ui import flash, show_flash

st.set_page_config(page_title="Result Predictions", page_icon=":material/query_stats:", layout="wide")

REFRESH_SECONDS = 3
SECONDS_PER_STOCK = 2.6  # measured: two Screener pages per stock, one second apart
MAX_CHART_ROWS = 30
ALL_DATES = "All dates"
TYPED_LIST = "Type the symbols"
METRIC_CHOICES = {"Sales and net profit": None, "Sales": "sales", "Net profit": "net_profit"}

# Tints that keep the table text readable in both themes; the text itself names the range.
RANGE_TINTS = {
    "Within 1 SD": "background-color: rgba(10, 172, 35, 0.20)",
    "Within 2 SD": "background-color: rgba(251, 179, 21, 0.20)",
    "Within 3 SD": "background-color: rgba(241, 138, 89, 0.28)",
    "Outside 3 SD": "background-color: rgba(220, 60, 61, 0.35)",
}

QUARTER_COLUMN = st.column_config.DateColumn("Quarter", format="MMM YYYY")
CRORE = st.column_config.NumberColumn(format="localized")


@st.cache_data(show_spinner=False)
def load_data(path: str, modified: float) -> predictions.PredictionData:
    """'modified' is part of the cache key, so a finished run shows up at once."""
    return predictions.load(Path(path))


@st.cache_data(show_spinner=False)
def symbol_files(folder: str) -> list[Path]:
    """Excel lists in Tickers that have a symbol column."""
    found = []
    for path in sorted(Path(folder).glob("*.xlsx")):
        if path.name.startswith("~$"):
            continue
        try:
            headers = pd.read_excel(path, nrows=0).columns
        except (OSError, ValueError):
            continue
        if "SYMBOL" in {str(header).strip().upper() for header in headers}:
            found.append(path)
    return found


@st.cache_data(show_spinner=False)
def count_symbols(path: str, modified: float) -> int:
    rows = pd.read_excel(path)
    column = next(name for name in rows.columns if str(name).strip().upper() == "SYMBOL")
    return int(rows[column].dropna().nunique())


def chart_colors() -> charts.ChartColors:
    return charts.DARK_COLORS if st.context.theme.type == "dark" else charts.LIGHT_COLORS


# =========================================================
# Actions
# =========================================================

def start_run(command: forecast_runner.Command, message: str, symbols_file: Path | None = None) -> None:
    try:
        forecast_runner.start(command, symbols_file)
    except OSError as error:
        st.error(f"Could not start the forecasting project: {error}")
        return
    flash("info", message)
    st.rerun()


def add_stocks_form(running: bool) -> None:
    files = {path.name: path for path in symbol_files(str(config.TICKERS_DIR))}
    choice = st.selectbox("Stock list", [TYPED_LIST, *files], help="Excel files in the Tickers folder.")
    if choice == TYPED_LIST:
        typed = st.text_area("NSE symbols", placeholder="RELIANCE, TCS, HDFCBANK")
        symbols = [part for part in re.split(r"[\s,;]+", typed.upper()) if part]
        count, path = len(symbols), config.FORECAST_TYPED_SYMBOLS_CSV
    else:
        symbols, path = [], files[choice]
        count = count_symbols(str(path), path.stat().st_mtime)
    minutes = max(1, round(count * SECONDS_PER_STOCK / 60))
    st.caption(
        f"{count} stocks, up to about {minutes} min. Stocks that already have a prediction are skipped."
        if count else "Enter at least one symbol."
    )
    if st.button("Predict next quarter", type="primary", disabled=running or not count):
        if choice == TYPED_LIST:
            path.parent.mkdir(parents=True, exist_ok=True)
            pd.DataFrame({"SYMBOL": symbols}).to_csv(path, index=False)
        start_run("predict", f"Started predicting {count} stocks.", path)


def download_button(column, label: str, folder: Path) -> None:
    path = predictions.latest_file(folder)
    column.download_button(
        label,
        data=path.read_bytes() if path else b"",
        file_name=path.name if path else "none.xlsx",
        icon=":material/download:",
        disabled=path is None,
        width="stretch",
        key=label,
    )


def action_bar(running: bool) -> None:
    check, add, results_file, predictions_file = st.columns(4)
    if check.button(
        "Check for new results", type="primary", icon=":material/sync:", disabled=running, width="stretch",
        help="Looks up only the stocks whose predicted quarter has ended and is not reported yet.",
    ):
        start_run("check", "Started checking for new results.")
    with add.popover("Add stocks", icon=":material/add:", disabled=running, width="stretch"):
        add_stocks_form(running)
    download_button(results_file, "Results Excel", config.FORECAST_RESULTS_DIR)
    download_button(predictions_file, "Predictions Excel", config.FORECAST_PREDICTIONS_DIR)


@st.fragment(run_every=REFRESH_SECONDS)
def follow_run() -> None:
    state = forecast_runner.read_state()
    if state is None or state.outcome != "running":
        st.rerun()  # the run just ended: load its data
    else:
        st.progress(state.progress, text=state.message or "Starting...")


def last_run_notice(state: forecast_runner.RunState) -> None:
    if state.outcome == "finished":
        return
    if state.outcome == "failed":
        st.error(f"The last run stopped with a problem: {state.message}")
    else:
        st.warning("The last run was cut short. Start it again; everything finished so far is saved.")
    with st.expander("Run log"):
        st.code(forecast_runner.log_tail(), language=None)


# =========================================================
# Tables
# =========================================================

def results_table(rows: pd.DataFrame) -> None:
    table = pd.DataFrame(
        {
            "Symbol": rows["symbol"],
            "Number": rows["number"],
            "Quarter": rows["period_end"],
            "Prediction": rows["forecast"].round(),
            "Actual": rows["actual"].round(),
            "Result": rows["side_label"],
            "Difference": rows["difference"].round(),
            "Difference %": rows["difference_pct"],
            "Distance": rows["sd_distance"],
            "Range": rows["range"],
            **predictions.range_limits(rows),
            "Unusual quarter": rows["unusual_reason"].fillna(""),
            "Seen on": rows["detected_on"],
        }
    )
    st.dataframe(
        table.style.map(lambda label: RANGE_TINTS.get(label, ""), subset=["Range"]),
        width="stretch",
        hide_index=True,
        column_config={
            "Symbol": st.column_config.TextColumn(pinned=True),
            "Quarter": QUARTER_COLUMN,
            "Prediction": CRORE,
            "Actual": CRORE,
            "Difference": st.column_config.NumberColumn(format="localized", help="Actual minus prediction"),
            "Difference %": st.column_config.NumberColumn(format="%+.1f%%", help="As % of the prediction"),
            "Distance": st.column_config.NumberColumn(
                format="%+.1f SD", help="Difference divided by 1 SD, the usual size of M1's miss for this stock"
            ),
            "Unusual quarter": st.column_config.TextColumn(
                help="One-off income, odd tax and so on: the difference may not reflect normal business"
            ),
            "Seen on": st.column_config.DateColumn(
                format="DD MMM YYYY", help="Day our check first found it, not the announcement date"
            ),
        },
    )


def waiting_table(rows: pd.DataFrame) -> None:
    table = pd.DataFrame(
        {
            "Symbol": rows["symbol"],
            "Number": rows["number"],
            "Quarter": rows["period_end"],
            "Prediction": rows["forecast"].round(),
            **predictions.range_limits(rows),
            "1 SD": rows["sd"].round(),
            "1 SD % of sales": rows["sd_pct"],
            "Predicted on": pd.to_datetime(rows["made_at"], utc=True).dt.tz_convert("Asia/Kolkata"),
        }
    )
    st.dataframe(
        table,
        width="stretch",
        hide_index=True,
        column_config={
            "Symbol": st.column_config.TextColumn(pinned=True),
            "Quarter": QUARTER_COLUMN,
            "Prediction": CRORE,
            "1 SD": CRORE,
            "1 SD % of sales": st.column_config.NumberColumn(format="%.1f%%", help="Smaller means steadier"),
            "Predicted on": st.column_config.DatetimeColumn(format="DD MMM YYYY"),
        },
    )


# =========================================================
# Tabs
# =========================================================

def headline_numbers(data: predictions.PredictionData, results: pd.DataFrame, waiting: pd.DataFrame) -> None:
    ranged = results.dropna(subset=["band"])
    stocks = pd.concat([data.waiting["symbol"], data.results["symbol"]]).nunique()
    tiles = st.columns(5)
    tiles[0].metric("Stocks predicted", stocks, border=True)
    tiles[1].metric("Waiting for a result", len(waiting), border=True, help="Sales and net profit count separately")
    tiles[2].metric("Results compared", len(results), border=True)
    above, below = (results["side"] == "above").sum(), (results["side"] == "below").sum()
    tiles[3].metric("Above / below prediction", f"{above} / {below}" if len(results) else "–", border=True)
    tiles[4].metric(
        "Within 1 SD", f"{(ranged['band'] == 1).mean():.0%}" if len(ranged) else "–", border=True,
        help="Share of results that landed within the usual size of M1's miss",
    )


def empty_results_message(waiting: pd.DataFrame) -> None:
    if waiting.empty:
        st.info("No predictions yet. Use **Add stocks** to predict the next quarter.")
        return
    quarter = waiting["period_end"].min()
    st.info(
        f"No results to compare yet. The first predicted quarter ends on {quarter:%d %b %Y}. After that, "
        "run **Check for new results** once a day and each new result appears here."
    )


def results_tab(results: pd.DataFrame, waiting: pd.DataFrame) -> None:
    if results.empty:
        empty_results_message(waiting)
        return
    dates = [day.date() for day in results["detected_on"].drop_duplicates().sort_values(ascending=False)]
    choice = st.selectbox(
        "Results seen on", [*dates, ALL_DATES], width=260,
        format_func=lambda day: day if day == ALL_DATES else f"{day:%d %b %Y}",
    )
    if choice == ALL_DATES:
        st.markdown("##### Day by day")
        st.dataframe(
            predictions.summary_by_date(results), hide_index=True, width="stretch",
            column_config={"Seen on": st.column_config.DateColumn(format="DD MMM YYYY")},
        )
        rows = results
    else:
        rows = results[results["detected_on"] == pd.Timestamp(choice)]
    ranged = rows.dropna(subset=["sd_distance"])
    if not ranged.empty:
        shown = ranged.loc[ranged["sd_distance"].abs().sort_values(ascending=False).index[:MAX_CHART_ROWS]]
        st.markdown("##### How far each result landed from its prediction")
        st.caption(
            "Shaded: 1, 2 and 3 SD on each side."
            + (f" The {MAX_CHART_ROWS} furthest of {len(ranged)} are shown." if len(ranged) > MAX_CHART_ROWS else "")
        )
        st.plotly_chart(charts.distance_chart(shown, chart_colors()), config=charts.PLOTLY_CONFIG)
    st.markdown("##### Every comparison")
    st.caption("Figures in Rs crore.")
    results_table(rows)


def stock_tab(data: predictions.PredictionData) -> None:
    everything = pd.concat([data.results, data.waiting], ignore_index=True)
    if everything.empty:
        st.info("No predictions yet.")
        return
    pick, number = st.columns([1, 2], vertical_alignment="bottom")
    symbol = pick.selectbox("Stock", sorted(everything["symbol"].unique()))
    metric = number.segmented_control(
        "Number", list(predictions.METRIC_LABELS), format_func=predictions.METRIC_LABELS.get,
        default="sales", required=True, key="stock_metric",
    )
    mine = everything[(everything["symbol"] == symbol) & (everything["metric"] == metric)]
    if mine.empty:
        st.info(f"{symbol} has no {predictions.METRIC_LABELS[metric].lower()} prediction. See **Not predicted**.")
    history = data.history[data.history["symbol"] == symbol]
    st.plotly_chart(charts.stock_chart(history, mine, metric, chart_colors()), config=charts.PLOTLY_CONFIG)
    done = data.results[data.results["symbol"] == symbol]
    if not done.empty:
        results_table(done)
    waiting_table(data.waiting[data.waiting["symbol"] == symbol])


def gaps_tab(gaps: pd.DataFrame) -> None:
    if gaps.empty:
        st.success("Every stock has both predictions.")
        return
    st.dataframe(
        gaps[["symbol", "number", "period_end", "reason"]].rename(
            columns={"symbol": "Symbol", "number": "Number", "period_end": "Quarter", "reason": "Why"}
        ),
        hide_index=True, width="stretch", column_config={"Quarter": QUARTER_COLUMN},
    )


def how_to_read() -> None:
    with st.expander("How to read this page"):
        st.markdown(
            "- **M1 prediction** = the same quarter last year × (1 + the latest quarter's yearly growth). It is "
            "locked before the result is out and never changes.\n"
            "- **1 SD** = the usual size of M1's past misses for that stock and number.\n"
            "- **Within 1 SD** is as expected. **Outside 3 SD** is unusual for that stock.\n"
            "- **No range** means too few past misses to measure an SD.\n"
            "- Research use only, not investment advice."
        )


# =========================================================
# Page
# =========================================================

st.title("Result Predictions")
st.caption("M1 predictions of the next quarter's sales and net profit, compared with each result once it is out.")
show_flash()

run_state = forecast_runner.read_state()
is_running = run_state is not None and run_state.outcome == "running"
action_bar(is_running)
if is_running:
    follow_run()
elif run_state is not None:
    last_run_notice(run_state)

if not config.FORECAST_DB_PATH.exists():
    st.info("No predictions yet. Use **Add stocks** to predict the next quarter.")
    st.stop()
try:
    page_data = load_data(str(config.FORECAST_DB_PATH), config.FORECAST_DB_PATH.stat().st_mtime)
except (sqlite3.Error, pd.errors.DatabaseError) as error:
    st.error(f"The predictions database could not be read. Try again in a moment. ({error})")
    st.stop()

if page_data.last_check:
    checked = pd.Timestamp(page_data.last_check["finished_at"]).tz_convert("Asia/Kolkata")
    st.caption(f"Last check for results: {checked:%d %b %Y, %H:%M}")

filter_metric, filter_symbols = st.columns([1, 2], vertical_alignment="bottom")
metric_choice = filter_metric.segmented_control(
    "Show", list(METRIC_CHOICES), default="Sales and net profit", required=True
)
symbol_choice = filter_symbols.multiselect(
    "Stocks", sorted({*page_data.results["symbol"], *page_data.waiting["symbol"]}), placeholder="All stocks"
)
shown_results = predictions.filter_rows(page_data.results, METRIC_CHOICES[metric_choice], symbol_choice)
shown_waiting = predictions.filter_rows(page_data.waiting, METRIC_CHOICES[metric_choice], symbol_choice)

headline_numbers(page_data, shown_results, shown_waiting)
tab_results, tab_waiting, tab_stock, tab_gaps = st.tabs(
    ["Results by date", f"Waiting ({len(shown_waiting)})", "One stock", f"Not predicted ({len(page_data.gaps)})"]
)
with tab_results:
    results_tab(shown_results, shown_waiting)
with tab_waiting:
    st.caption("Locked predictions whose result is not out yet. Figures in Rs crore.")
    waiting_table(shown_waiting)
with tab_stock:
    stock_tab(page_data)
with tab_gaps:
    gaps_tab(page_data.gaps)
how_to_read()
