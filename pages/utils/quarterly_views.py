"""Quarterly results analysis, tables, charts and Excel export.

Used by the Quarterly Results Hub page (single day or date range).
"""

import io
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import config
import pages.utils.quarterly_results as quarterly_results


# Every run's workbook is kept here.
EXCEL_DIR = config.QUARTERLY_EXPORTS_DIR

# Longest window requested from the NSE event calendar in one go.
MAX_RANGE_DAYS = 365

NUMERIC_COLUMNS = [
    "Revenue",
    "QoQ Rev %",
    "Net Profit",
    "QoQ Profit %",
    "NPM %",
    "OPM %",
    "5Q Rev Avg",
    "Rev vs Avg %",
    "5Q Profit Avg",
    "Profit vs Avg %",
    "Avg NPM",
    "NPM Δ pp",
    "Avg OPM",
    "OPM Δ pp",
    "Avg Rev Growth",
    "Growth Δ pp",
]

VERDICT_ORDER = ["Strong Beat", "Beat", "Inline", "Miss", "Weak", "No baseline", "No data"]

# Where the comparison baseline comes from.
BASELINE_HISTORY = "Quarter history JSON"
BASELINE_SUMMARY = "Financial summary JSON (fallback: history)"
BASELINE_OPTIONS = [BASELINE_HISTORY, BASELINE_SUMMARY]


# ==========================================================
# ANALYSIS
# ==========================================================

def analyse_companies(
    companies: list[dict],
    history_data: dict,
    summary_data: dict,
    baseline_mode: str,
    fetch_financials,
) -> list[dict]:
    """Compare every reporting company's latest quarter with its baseline.

    A failure on one company is recorded on its row and the loop moves on.
    """
    results = []
    progress = st.progress(0.0, text=f"Analysing {len(companies)} companies...")

    for position, company in enumerate(companies, start=1):
        symbol = company["symbol"]

        progress.progress(
            (position - 1) / len(companies),
            text=f"[{position}/{len(companies)}] {symbol}",
        )

        try:
            hist_entry = quarterly_results.history_entry_for(symbol, history_data)

            if baseline_mode == BASELINE_SUMMARY:
                baseline = quarterly_results.baseline_for(
                    symbol, summary_data, history=history_data
                )
            else:
                baseline = quarterly_results.baseline_from_history(hist_entry)

            analysis = quarterly_results.analyze_symbol(
                symbol,
                baseline_summary=baseline,
                company_name=company.get("company", ""),
                fetch_financials=fetch_financials,
                history_entry=hist_entry,
            )

            analysis["baseline_source"] = (
                baseline.get("source") or ("quarter history" if baseline else "none")
            )

            if not analysis.get("quarter"):
                qtable = quarterly_results.table_from_history(hist_entry)
                if qtable is not None and not qtable.empty and "Period" in qtable.columns:
                    analysis["quarter"] = str(qtable.iloc[-1].get("Period", "")).strip()

            results.append(analysis)
        except Exception as error:  # noqa: BLE001 - keep the run going
            results.append({
                "symbol": symbol,
                "company": company.get("company", ""),
                "error": f"Analysis failed: {error}",
                "data_source": "Not available",
                "baseline_source": "none",
                "quarters": [],
                "all_quarters": [],
                "new_summary": None,
                "verdict": "No data",
                "quarter": None,
            })

    progress.progress(1.0, text="Done.")
    progress.empty()

    return results


# ==========================================================
# TABLES
# ==========================================================

def fmt(value, suffix: str = "") -> str:
    """Format a number for the drill-down tables (N/A when missing)."""
    if value is None:
        return "N/A"

    try:
        number = float(value)
    except (TypeError, ValueError):
        return "N/A"

    if pd.isna(number):
        return "N/A"

    return f"{number:,.2f}{suffix}"


def display_table(results: list[dict]) -> pd.DataFrame:
    """Build the flat display table from the analysis results."""
    table = quarterly_results.results_to_dataframe(results)

    for column in NUMERIC_COLUMNS:
        if column in table.columns:
            table[column] = pd.to_numeric(table[column], errors="coerce")

    return table


def numeric_column_config(table: pd.DataFrame) -> dict:
    return {
        column: st.column_config.NumberColumn(format="%.2f")
        for column in NUMERIC_COLUMNS
        if column in table.columns
    }


def comparison_table(analysis: dict) -> pd.DataFrame:
    """Latest quarter vs the stored baseline for one company."""
    rows = [
        {
            "Metric": "Revenue",
            "Latest": fmt(analysis.get("revenue")),
            "Baseline": fmt(analysis.get("base_revenue_avg")),
            "Delta": fmt(analysis.get("revenue_vs_base_pct"), " %"),
        },
        {
            "Metric": "Net Profit",
            "Latest": fmt(analysis.get("net_profit")),
            "Baseline": fmt(analysis.get("base_profit_avg")),
            "Delta": fmt(analysis.get("profit_vs_base_pct"), " %"),
        },
        {
            "Metric": "Operating Margin %",
            "Latest": fmt(analysis.get("opm_pct")),
            "Baseline": fmt(analysis.get("base_opm")),
            "Delta": fmt(analysis.get("opm_delta_pp"), " pp"),
        },
        {
            "Metric": "Net Profit Margin %",
            "Latest": fmt(analysis.get("npm_pct")),
            "Baseline": fmt(analysis.get("base_npm")),
            "Delta": fmt(analysis.get("npm_delta_pp"), " pp"),
        },
        {
            "Metric": "Revenue Growth %",
            "Latest": fmt(analysis.get("revenue_growth_pct")),
            "Baseline": fmt(analysis.get("base_revenue_growth_pct")),
            "Delta": fmt(analysis.get("revenue_growth_delta_pp"), " pp"),
        },
        {
            "Metric": "Stored Trend (Revenue)",
            "Latest": "-",
            "Baseline": str(analysis.get("base_revenue_trend") or "N/A"),
            "Delta": "-",
        },
        {
            "Metric": "Stored Trend (Net Profit)",
            "Latest": "-",
            "Baseline": str(analysis.get("base_profit_trend") or "N/A"),
            "Delta": "-",
        },
    ]

    return pd.DataFrame(rows)


# ==========================================================
# CHARTS
# ==========================================================

def quarter_chart(symbol: str, quarters: list[dict]) -> go.Figure | None:
    """Revenue bars with a net-profit line for the recent quarters."""
    if not quarters:
        return None

    periods = [str(row.get("Period", "")) for row in quarters]
    revenues = [row.get("Revenue") for row in quarters]
    profits = [row.get("Net Profit") for row in quarters]

    if not any(value is not None for value in revenues):
        return None

    figure = go.Figure()

    figure.add_trace(
        go.Bar(
            x=periods,
            y=revenues,
            name="Revenue",
            marker_color="steelblue",
        )
    )

    figure.add_trace(
        go.Scatter(
            x=periods,
            y=profits,
            name="Net Profit",
            mode="lines+markers",
            line=dict(color="orange", width=3),
            yaxis="y2",
        )
    )

    figure.update_layout(
        title=f"{symbol} — recent quarterly trend",
        height=420,
        xaxis=dict(title="Quarter"),
        yaxis=dict(title="Revenue"),
        yaxis2=dict(
            title="Net Profit",
            overlaying="y",
            side="right",
        ),
        legend=dict(orientation="h", yanchor="bottom", y=1.02),
        bargap=0.25,
    )

    return figure


# ==========================================================
# EXCEL
# ==========================================================

def build_excel_bytes(results: list[dict], history: dict) -> bytes:
    """Comparison table plus the full quarter history of every symbol."""
    comparison = display_table(results)

    history_rows = []
    for analysis in results:
        symbol = analysis.get("symbol", "")
        entry = quarterly_results.history_entry_for(symbol, history)
        for record in entry.get("quarters", []):
            history_rows.append({"Symbol": symbol, **record})

    history_table = pd.DataFrame(history_rows)

    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        comparison.to_excel(writer, sheet_name="Comparison", index=False)
        if not history_table.empty:
            history_table.to_excel(writer, sheet_name="Quarter History", index=False)

    return output.getvalue()


def save_excel(excel_bytes: bytes, start_iso: str, end_iso: str) -> Path:
    """Save the workbook to the quarterly exports folder."""
    EXCEL_DIR.mkdir(parents=True, exist_ok=True)
    path = EXCEL_DIR / f"quarterly_comparison_{start_iso}_{end_iso}.xlsx"
    path.write_bytes(excel_bytes)
    return path
