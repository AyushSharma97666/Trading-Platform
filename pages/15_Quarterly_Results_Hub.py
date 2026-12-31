"""Quarterly Results Hub.

1. Pick a day or a date range; every company that declared results on the
   NSE event calendar is collected.
2. Missing quarter histories are scraped from Screener, each latest quarter
   is compared with its baseline and given a verdict.
3. The comparison is saved as an Excel workbook in
   ``Data/quarterly_range_exports`` and can be drilled into per company.
4. Candlestick charts with the latest prices are generated for the
   reporting companies and shown in a gallery.
"""

import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd
import streamlit as st

PROJECT_ROOT = Path(__file__).resolve().parent.parent

if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import pages.utils.stock_utils as stock_utils
import pages.utils.quarterly_results as quarterly_results
import pages.utils.quarterly_views as views
import pages.utils.stock_chart_gallery as gallery


st.set_page_config(
    page_title="Quarterly Results Hub",
    page_icon="🗂️",
    layout="wide",
)


MODE_DAY = "Single day"
MODE_RANGE = "Date range"


# ==========================================================
# CACHED NETWORK CALLS
# ==========================================================

@st.cache_data(ttl=3600, show_spinner=False)
def cached_reporting_range(start_iso: str, end_iso: str) -> list[dict]:
    """Companies that declared results in the range (NSE event calendar)."""
    return quarterly_results.fetch_reporting_companies(start_iso, end_iso)


@st.cache_data(ttl=6 * 3600, show_spinner=False)
def cached_financials(symbol: str):
    """Yearly and quarterly Screener tables for one symbol."""
    return stock_utils.get_financials(symbol)


# ==========================================================
# STEP 1 + 2: FETCH, COMPARE, EXPORT
# ==========================================================

def run_pipeline(start_date: date, end_date: date, baseline_mode: str) -> None:
    """Fetch the reporting companies, compare them and save the workbook."""
    for key in [k for k in st.session_state if k.startswith("hubres_")]:
        st.session_state.pop(key)

    companies = cached_reporting_range(start_date.isoformat(), end_date.isoformat())

    if not companies:
        st.warning(
            "No financial result events found between "
            f"{start_date.isoformat()} and {end_date.isoformat()} on the NSE calendar."
        )
        return

    summary_data = quarterly_results.load_financial_summary()
    history_data = quarterly_results.load_quarterly_history()
    symbols = [company["symbol"] for company in companies]

    with st.spinner(f"Checking stored history for {len(symbols)} symbols..."):
        history_data, downloaded, _kept, no_history = (
            quarterly_results.ensure_quarterly_history(
                symbols,
                fetch_financials=cached_financials,
                history=history_data,
                refresh=False,
            )
        )

    if no_history:
        st.warning(
            f"No quarterly history could be scraped for {len(no_history)} symbol(s) — "
            "they are skipped and the rest continues: " + ", ".join(no_history)
        )

    results = views.analyse_companies(
        companies, history_data, summary_data, baseline_mode, cached_financials,
    )

    # Every row needs a verdict so the verdict filters never hide it.
    for row in results:
        if row.get("verdict") not in views.VERDICT_ORDER:
            row["verdict"] = "No data"

    # A failed JSON write must not lose the Excel export.
    try:
        history_data, merged = quarterly_results.merge_history(history_data, results)
    except Exception as error:  # noqa: BLE001 - export must still run
        merged = 0
        st.warning(f"Could not save compared quarters to the JSON: {error}")

    excel_bytes = views.build_excel_bytes(results, history_data)
    excel_path = views.save_excel(excel_bytes, start_date.isoformat(), end_date.isoformat())

    st.session_state.update({
        "hubres_results": results,
        "hubres_start": start_date.isoformat(),
        "hubres_end": end_date.isoformat(),
        "hubres_scraped": downloaded,
        "hubres_excel": excel_bytes,
        "hubres_excel_path": str(excel_path),
        "hubres_fetched_at": datetime.now().astimezone(),
    })

    st.success(
        f"Compared {len(results)} companies ({len(downloaded)} histories scraped, "
        f"{merged} saved to `{quarterly_results.QUARTERLY_HISTORY_JSON_FILE.name}`). "
        f"Excel saved to `{excel_path.name}`."
    )


# ==========================================================
# TAB: RESULTS
# ==========================================================

def results_tab(results: list[dict], table: pd.DataFrame) -> None:
    analysed = [row for row in results if not row.get("error")]
    failed = [row for row in results if row.get("error")]

    def _count(verdicts):
        return sum(1 for row in analysed if row.get("verdict") in verdicts)

    kpi1, kpi2, kpi3, kpi4, kpi5 = st.columns(5)
    kpi1.metric("Reporting", len(results))
    kpi2.metric("Analysed", len(analysed))
    kpi3.metric("Beat / Strong Beat", _count({"Beat", "Strong Beat"}))
    kpi4.metric("Miss / Weak", _count({"Miss", "Weak"}))
    kpi5.metric("Failed", len(failed))

    scraped_now = sum(1 for row in results if row.get("data_source") == "Scraped")
    from_json = sum(1 for row in results if row.get("data_source") == "JSON")
    no_baseline = sum(1 for row in results if row.get("baseline_source") == "none")

    st.caption(
        f"📡 Data source: **{scraped_now} scraped live** · **{from_json} from "
        f"`{quarterly_results.QUARTERLY_HISTORY_JSON_FILE.name}`** (fallback when the scrape "
        f"failed) · **{len(st.session_state.get('hubres_scraped', []))} were missing from the JSON** "
        f"before this run · **{no_baseline} with no baseline**"
    )

    verdict_filter = st.multiselect(
        "Filter by verdict",
        options=[v for v in views.VERDICT_ORDER if v in set(table["Verdict"])],
        default=[],
        key="hub_table_verdicts",
    )
    filtered = table[table["Verdict"].isin(verdict_filter)] if verdict_filter else table

    st.dataframe(
        filtered,
        hide_index=True,
        width="stretch",
        column_config=views.numeric_column_config(table),
    )

    label = f"{st.session_state['hubres_start']}_{st.session_state['hubres_end']}"
    d1, d2, d3 = st.columns([1, 1, 2])
    with d1:
        st.download_button(
            "📊 Download Excel",
            data=st.session_state["hubres_excel"],
            file_name=Path(st.session_state["hubres_excel_path"]).name,
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            width="stretch",
        )
    with d2:
        st.download_button(
            "📄 Download CSV",
            data=table.to_csv(index=False).encode("utf-8"),
            file_name=f"quarterly_results_{label}.csv",
            mime="text/csv",
            width="stretch",
        )
    with d3:
        st.caption(
            f"Saved copy: `{st.session_state['hubres_excel_path']}` — sheets **Comparison** and "
            "**Quarter History**."
        )

    st.markdown("---")
    updatable = [row for row in analysed if isinstance(row.get("new_summary"), dict)]
    u1, u2 = st.columns([1, 3])
    with u1:
        if st.button(f"💾 Update baseline JSON ({len(updatable)})", width="stretch"):
            summary_data = quarterly_results.load_financial_summary()
            updated_data, updated_count = quarterly_results.apply_updates(summary_data, analysed)
            quarterly_results.save_financial_summary(updated_data)
            st.success(
                f"Updated {updated_count} symbols in {quarterly_results.FINANCIAL_JSON_FILE.name}."
            )
    with u2:
        st.caption(
            "Optional: recompute each company's summary in "
            f"`{quarterly_results.FINANCIAL_JSON_FILE.name}` from its full history."
        )


# ==========================================================
# TAB: DRILL-DOWN
# ==========================================================

def drilldown_tab(results: list[dict]) -> None:
    verdicts = [v for v in views.VERDICT_ORDER if any(r.get("verdict") == v for r in results)]
    chosen = st.multiselect("Verdicts", verdicts, default=verdicts, key="hub_drill_verdicts")
    rows = [r for r in results if r.get("verdict") in chosen]

    if not rows:
        st.info("No companies match the selected verdicts.")
        return

    index = st.selectbox(
        "Company",
        range(len(rows)),
        format_func=lambda i: (
            f"{rows[i].get('symbol', '')} — {rows[i].get('company') or rows[i].get('symbol', '')} "
            f"[{rows[i].get('verdict', '')}]"
        ),
        key="hub_drill_company",
    )
    analysis = rows[index]

    symbol = analysis.get("symbol", "")
    if analysis.get("error"):
        st.warning(analysis["error"])

    source = analysis.get("data_source") or "Not available"
    if source == "Scraped":
        source_note = "webscraped from Screener for this run"
        if symbol in set(st.session_state.get("hubres_scraped", [])):
            source_note += " — was missing from the JSON, saved now"
    elif source == "JSON":
        source_note = (
            f"read from `{quarterly_results.QUARTERLY_HISTORY_JSON_FILE.name}` "
            "(live scrape unavailable)"
        )
    else:
        source_note = "no quarterly rows found anywhere"

    st.caption(f"📡 Data source: **{source}** — {source_note}")
    st.markdown(
        f"[Screener]({stock_utils.screener_company_url(symbol)}) · "
        f"[NSE](https://www.nseindia.com/get-quotes/equity?symbol={symbol})"
    )

    left, right = st.columns(2)
    with left:
        st.markdown("#### Latest vs baseline")
        st.dataframe(views.comparison_table(analysis), hide_index=True, width="stretch")
    with right:
        st.markdown("#### Recent quarters")
        figure = views.quarter_chart(symbol, analysis.get("quarters", []))
        if figure is not None:
            st.plotly_chart(figure, width="stretch")
        else:
            st.info("No quarterly chart available.")

    history_table = pd.DataFrame(analysis.get("all_quarters") or [])
    if not history_table.empty:
        st.markdown(f"#### Historical quarters used ({len(history_table)} quarters)")
        st.dataframe(history_table, hide_index=True, width="stretch")


# ==========================================================
# TAB: PRICE CHARTS
# ==========================================================

def charts_tab(results: list[dict]) -> None:
    st.markdown(gallery.CARD_CSS, unsafe_allow_html=True)

    verdicts = [v for v in views.VERDICT_ORDER if any(r.get("verdict") == v for r in results)]

    c1, c2, c3, c4 = st.columns([2, 1, 1, 1])
    with c1:
        chosen = st.multiselect(
            "Chart companies with verdict", verdicts, default=verdicts, key="hub_chart_verdicts",
        )
    with c2:
        period = st.selectbox(
            "Chart period", gallery.PERIOD_OPTIONS,
            index=gallery.PERIOD_OPTIONS.index(gallery.DEFAULT_PERIOD), key="hub_chart_period",
        )
    with c3:
        sort_label = st.selectbox("Sort by", list(gallery.SORT_OPTIONS), key="hub_chart_sort")
    with c4:
        page_size = st.selectbox("Charts per page", gallery.PAGE_SIZE_OPTIONS, index=1, key="hub_chart_size")

    by_symbol = {r.get("symbol"): r for r in results if r.get("verdict") in chosen and r.get("symbol")}
    stock_list = pd.DataFrame(
        [{"Symbol": s, "Ticker": s + gallery.EXCHANGE_SUFFIX} for s in by_symbol],
        columns=["Symbol", "Ticker"],
    )

    if stock_list.empty:
        st.info("No companies match the selected verdicts.")
        return

    ranks = gallery.load_ranks()
    charts = gallery.existing_charts()
    fetched_at = st.session_state.get("hubres_fetched_at")

    def is_fresh(ticker):
        built = gallery.chart_built_at(ranks, ticker)
        return ticker in charts and built is not None and (fetched_at is None or built >= fetched_at)

    stale = stock_list[~stock_list["Ticker"].map(is_fresh)]

    g1, g2 = st.columns([1, 3])
    with g1:
        scope = st.radio(
            "Generate for", ["Charts not up to date", "All selected"],
            horizontal=True, key="hub_chart_scope",
        )
    with g2:
        targets = stale if scope == "Charts not up to date" else stock_list
        if st.button(
            f"🔄 Generate charts with latest prices ({len(targets)})",
            type="primary", width="stretch", disabled=targets.empty,
        ):
            created = gallery.generate_charts(targets, period, ranks)
            gallery.save_ranks(ranks, period)
            st.success(f"✅ Generated {created} charts.")
            st.rerun()

    st.markdown(
        f"""
        <div style="display:flex;gap:1rem;margin:0.5rem 0 1rem;flex-wrap:wrap;">
            <span class="stat-chip">📈 {len(stock_list)} companies</span>
            <span class="stat-chip">🕐 Period: {period}</span>
            <span class="stat-chip">✨ Up to date: {len(stock_list) - len(stale)}/{len(stock_list)}</span>
        </div>
        """,
        unsafe_allow_html=True,
    )

    sort_key, ascending = gallery.SORT_OPTIONS[sort_label]
    stock_list = gallery.sort_stock_list(stock_list, ranks, sort_key, ascending)

    total_pages = max(1, (len(stock_list) + page_size - 1) // page_size)
    page_number = st.number_input(
        "Page", min_value=1, max_value=total_pages, value=1, step=1, key="hub_chart_page",
    )
    page_rows = stock_list.iloc[(page_number - 1) * page_size: page_number * page_size]

    cols = st.columns(2)
    for i, row in enumerate(page_rows.itertuples(index=False)):
        analysis = by_symbol[row.Symbol]
        with cols[i % 2]:
            gallery.render_card(
                row.Symbol, row.Ticker, ranks, period,
                fresh_after=fetched_at,
                note=f"Results: {analysis.get('quarter') or '—'} · {analysis.get('verdict', '')}",
            )


# ==========================================================
# PAGE
# ==========================================================

st.title("🗂️ Quarterly Results Hub")
st.caption(
    "Find the companies that declared results, compare each new quarter with its "
    "baseline, export to Excel, drill into any company and see its price chart with "
    "the latest data."
)

history_info = quarterly_results.load_quarterly_history()
st.caption(
    f"Quarter history: `{quarterly_results.QUARTERLY_HISTORY_JSON_FILE.name}` — "
    f"{len(history_info.get('data', {}))} symbols stored"
)

with st.container(border=True):
    today = date.today()
    m1, m2, m3, m4 = st.columns([1, 2, 2, 1])

    with m1:
        mode = st.radio("Results for", [MODE_DAY, MODE_RANGE], key="hub_mode_input")

    with m2:
        if mode == MODE_DAY:
            start_date = st.date_input(
                "Result date", value=quarterly_results.default_target_date(), max_value=today,
            )
            end_date = start_date
        else:
            d_from, d_to = st.columns(2)
            with d_from:
                start_date = st.date_input("From", value=today - timedelta(days=7), max_value=today)
            with d_to:
                end_date = st.date_input("To", value=today - timedelta(days=1), max_value=today)

    with m3:
        baseline_mode = st.radio(
            "Baseline",
            views.BASELINE_OPTIONS,
            help=(
                "Quarter history: averages recomputed from the stored quarters. "
                "Financial summary: stored summary first, history as fallback."
            ),
            key="hub_baseline_input",
        )

    with m4:
        st.write("")
        fetch_clicked = st.button("🔍 Fetch & Analyse", type="primary", width="stretch")

if fetch_clicked:
    if start_date > end_date:
        st.error("'From' date must be on or before 'To' date.")
    elif (end_date - start_date).days > views.MAX_RANGE_DAYS:
        st.error(f"The range is longer than {views.MAX_RANGE_DAYS} days. Pick a shorter window.")
    else:
        run_pipeline(start_date, end_date, baseline_mode)

results = st.session_state.get("hubres_results")

if not results:
    st.info(
        "Pick a day or a date range and click **Fetch & Analyse**. By default this checks "
        "yesterday's result declarations."
    )
    st.stop()

start_label = st.session_state["hubres_start"]
end_label = st.session_state["hubres_end"]
st.subheader(
    f"Results — {start_label}" + (f" → {end_label}" if end_label != start_label else "")
)

table = views.display_table(results)

tab_results, tab_drill, tab_charts = st.tabs(
    ["📋 Results & export", "🔍 Company drill-down", "📈 Price charts"]
)

with tab_results:
    results_tab(results, table)

with tab_drill:
    drilldown_tab(results)

with tab_charts:
    charts_tab(results)
