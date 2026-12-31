"""Backend for the quarterly results comparison page.

The list of companies that declared results on a given day is read from the
public NSE event calendar, so no Screener login is required. The quarterly
numbers themselves come from the public Screener company pages through the
helpers already present in :mod:`pages.utils.stock_utils`.

Each newly reported quarter is compared against:

* the previous quarters of the company (quarter-over-quarter growth), and
* the baseline already stored in ``Data/stocks_financial_summary.json``
  (five-quarter averages, average growth and average margins).
"""

from __future__ import annotations

import json
import logging
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd
import requests

import config
import pages.utils.stock_utils as stock_utils


logger = logging.getLogger(__name__)


# ==========================================================
# CONFIGURATION
# ==========================================================

FINANCIAL_JSON_FILE = config.FINANCIAL_SUMMARY_JSON

# Full quarter-by-quarter history per symbol. Pages check this file first
# and only download what is missing, so a symbol's past quarters are read
# locally instead of hitting Screener every run.
QUARTERLY_HISTORY_JSON_FILE = config.QUARTERLY_HISTORY_JSON

NSE_HOME_URL = "https://www.nseindia.com/"
NSE_EVENT_CALENDAR_URL = "https://www.nseindia.com/api/event-calendar"

NSE_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": NSE_HOME_URL,
}

NSE_TIMEOUT = 30
NSE_MAX_RETRIES = 3
NSE_RETRY_BACKOFF = 1.5

# Threshold (percent / percentage points) used to score a metric as a
# beat or a miss when ranking the latest quarter against the baseline.
VERDICT_THRESHOLD = 1.0

# How many trailing quarters are kept for the drill-down chart.
QUARTERS_TO_DISPLAY = 8

# A quarter row is only meaningful once revenue or profit is present.
QUARTER_COLUMNS = [
    "Period",
    "Revenue",
    "Net Profit",
    "Operating Profit Margin %",
    "Revenue Growth %",
    "Net Profit Margin %",
]


_session = None


# ==========================================================
# NSE EVENT CALENDAR
# ==========================================================

def get_nse_session(force_new: bool = False) -> requests.Session:
    """Return a requests session warmed up with the NSE homepage cookies.

    The event-calendar API rejects requests that arrive without the cookies
    NSE sets on the homepage, so the homepage is fetched once per session.
    """
    global _session

    if _session is not None and not force_new:
        return _session

    if _session is not None:
        try:
            _session.close()
        except Exception:
            pass

    session = requests.Session()
    session.headers.update(NSE_HEADERS)

    try:
        session.get(NSE_HOME_URL, timeout=NSE_TIMEOUT)
    except requests.RequestException as error:
        logger.warning("Could not warm up the NSE session: %s", error)

    _session = session

    return session


def _coerce_date(value) -> date:
    """Accept a ``date`` or an ISO string and return a ``date``."""
    if isinstance(value, datetime):
        return value.date()

    if isinstance(value, date):
        return value

    return date.fromisoformat(str(value))


def fetch_reporting_companies(target_date, end_date=None) -> list[dict]:
    """Return the companies that declared results on ``target_date``.

    When ``end_date`` is given, the whole inclusive range is requested from
    the NSE event calendar instead of a single day. The event calendar is
    used as the source, so no login is needed. Only events whose purpose
    mentions financial results are kept. The result is de-duplicated by
    symbol. An empty list is returned when the API cannot be reached.
    """
    target_date = _coerce_date(target_date)
    end_date = _coerce_date(end_date) if end_date is not None else target_date

    if end_date < target_date:
        target_date, end_date = end_date, target_date

    from_string = target_date.strftime("%d-%m-%Y")
    to_string = end_date.strftime("%d-%m-%Y")
    date_string = (
        from_string if from_string == to_string
        else f"{from_string} to {to_string}"
    )

    params = {
        "index": "equities",
        "from_date": from_string,
        "to_date": to_string,
    }

    events = None

    for attempt in range(1, NSE_MAX_RETRIES + 1):
        session = get_nse_session(force_new=attempt > 1)

        try:
            response = session.get(
                NSE_EVENT_CALENDAR_URL,
                params=params,
                timeout=NSE_TIMEOUT,
            )
        except requests.RequestException as error:
            logger.warning(
                "NSE event calendar attempt %s/%s failed: %s",
                attempt,
                NSE_MAX_RETRIES,
                error,
            )
            time.sleep(NSE_RETRY_BACKOFF * attempt)
            continue

        if response.status_code != 200:
            logger.warning(
                "NSE event calendar attempt %s/%s returned %s",
                attempt,
                NSE_MAX_RETRIES,
                response.status_code,
            )
            time.sleep(NSE_RETRY_BACKOFF * attempt)
            continue

        try:
            events = response.json()
        except ValueError:
            logger.warning("NSE event calendar returned a non-JSON body")
            time.sleep(NSE_RETRY_BACKOFF * attempt)
            continue

        break

    if not events:
        logger.warning("No events returned for %s", date_string)
        return []

    companies = []
    seen = set()

    for event in events:
        purpose = str(event.get("purpose", "")).strip()

        if "financial result" not in purpose.lower():
            continue

        symbol = str(event.get("symbol", "")).strip().upper()

        if not symbol or symbol in seen:
            continue

        seen.add(symbol)

        companies.append({
            "symbol": symbol,
            "company": str(event.get("company", "")).strip(),
            "purpose": purpose,
            "bm_desc": str(event.get("bm_desc", "")).strip(),
            "date": str(event.get("date", "")).strip(),
        })

    logger.info(
        "Found %s companies reporting on %s", len(companies), date_string
    )

    return companies


# ==========================================================
# FINANCIAL SUMMARY JSON
# ==========================================================

def load_financial_summary(path=FINANCIAL_JSON_FILE) -> dict:
    """Load ``stocks_financial_summary.json`` (empty structure on error)."""
    path = Path(path)

    if not path.exists():
        logger.warning("Financial summary file not found: %s", path)
        return {"created_at": None, "data": {}}

    try:
        with path.open("r", encoding="utf-8") as file:
            data = json.load(file)
    except (json.JSONDecodeError, OSError) as error:
        logger.warning("Could not read financial summary: %s", error)
        return {"created_at": None, "data": {}}

    if not isinstance(data, dict):
        return {"created_at": None, "data": {}}

    data.setdefault("created_at", None)
    data.setdefault("data", {})

    return data


def save_financial_summary(data: dict, path=FINANCIAL_JSON_FILE) -> None:
    """Write the financial summary back to disk as pretty JSON."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    with path.open("w", encoding="utf-8") as file:
        json.dump(data, file, indent=4, ensure_ascii=False, default=str)


def baseline_for(symbol: str, summary_data: dict, history: dict | None = None) -> dict:
    """Return the baseline entry for a symbol (or an empty dict).

    Symbols that were never written to ``stocks_financial_summary.json``
    (new listings, symbols only ever seen on a later page run) have no
    entry there. In that case the same averages are recomputed from the
    stored quarter history so the comparison still produces a verdict.
    """
    entry = (summary_data or {}).get("data", {}).get(symbol.upper())

    if isinstance(entry, dict) and entry:
        return entry

    return baseline_from_history(history_entry_for(symbol, history))


def baseline_from_history(history_entry: dict | None) -> dict:
    """Build a baseline from a symbol's stored quarter history.

    Mirrors the fields :func:`compare_latest_to_baseline` reads from
    ``stocks_financial_summary.json``: five-quarter revenue and profit
    averages, average operating / net profit margin, average revenue
    growth and the revenue / profit trends. Best effort — a metric with
    no usable value is reported as None.
    """
    frame = table_from_history(history_entry)

    if frame.empty:
        return {}

    def _numeric(column: str) -> pd.Series:
        if column not in frame.columns:
            return pd.Series(dtype="float64")

        return pd.to_numeric(frame[column], errors="coerce")

    def _mean(series: pd.Series):
        series = series.dropna()

        if series.empty:
            return None

        return round(float(series.mean()), 2)

    revenue = _numeric("Revenue").tail(QUARTERS_TO_DISPLAY)
    profit = _numeric("Net Profit").tail(QUARTERS_TO_DISPLAY)
    opm = _numeric("Operating Profit Margin %").tail(QUARTERS_TO_DISPLAY)
    npm = _numeric("Net Profit Margin %").tail(QUARTERS_TO_DISPLAY)
    growth = _numeric("Revenue Growth %").tail(QUARTERS_TO_DISPLAY)

    return {
        "source": "quarter history",
        "Last_5_Quarter_Revenue_Avg": _mean(revenue.tail(5)),
        "Last_5_Quarter_Net_Profit_Avg": _mean(profit.tail(5)),
        "Avg_Operating_Margin": _mean(opm),
        "Avg_Net_Profit_Margin": _mean(npm),
        "Avg_Revenue_Growth_Per": _mean(growth),
        "Revenue_Trend": stock_utils.classify_trend(revenue.dropna().tolist()),
        "Net_Profit_Trend": stock_utils.classify_trend(profit.dropna().tolist()),
    }


# ==========================================================
# QUARTERLY HISTORY JSON
# ==========================================================

def load_quarterly_history(path=QUARTERLY_HISTORY_JSON_FILE) -> dict:
    """Load ``stocks_quarterly_history.json`` (empty structure on error)."""
    path = Path(path)

    if not path.exists():
        return {"created_at": None, "data": {}}

    try:
        with path.open("r", encoding="utf-8") as file:
            data = json.load(file)
    except (json.JSONDecodeError, OSError) as error:
        logger.warning("Could not read quarterly history: %s", error)
        return {"created_at": None, "data": {}}

    if not isinstance(data, dict):
        return {"created_at": None, "data": {}}

    data.setdefault("created_at", None)
    data.setdefault("data", {})

    return data


def save_quarterly_history(data: dict, path=QUARTERLY_HISTORY_JSON_FILE) -> None:
    """Write the quarterly history back to disk as pretty JSON."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    with path.open("w", encoding="utf-8") as file:
        json.dump(data, file, indent=4, ensure_ascii=False, default=str)


def history_entry_for(symbol: str, history: dict | None) -> dict:
    """Return the stored history entry for a symbol (or an empty dict)."""
    entry = (history or {}).get("data", {}).get(symbol.upper())
    return entry if isinstance(entry, dict) else {}


def _quarter_records(quarter_table: pd.DataFrame) -> list[dict]:
    """Quarter rows as JSON-safe dicts (NaN becomes null)."""
    if quarter_table is None or quarter_table.empty:
        return []

    return json.loads(quarter_table.to_json(orient="records"))


def table_from_history(history_entry: dict | None) -> pd.DataFrame:
    """Rebuild the quarter table from a stored history entry."""
    if not isinstance(history_entry, dict):
        return pd.DataFrame()

    records = history_entry.get("quarters") or []

    if not records:
        return pd.DataFrame()

    frame = pd.DataFrame(records)
    columns = [column for column in QUARTER_COLUMNS if column in frame.columns]

    if not columns:
        return pd.DataFrame()

    return frame[columns].reset_index(drop=True)


def ensure_quarterly_history(
    symbols,
    fetch_financials=None,
    history: dict | None = None,
    refresh: bool = True,
) -> tuple[dict, list[str], list[str], list[str]]:
    """Download (or refresh) the quarterly history of every symbol.

    ``fetch_financials`` defaults to :func:`stock_utils.get_financials` —
    the same call the Stock Analysis page uses to download a company's
    yearly and quarterly tables — and can be swapped for a cached wrapper
    by the caller.

    With ``refresh=True`` (the default) every symbol is re-downloaded from
    Screener and its stored entry overwritten, so the JSON mirrors the
    website even for symbols that are already present. With
    ``refresh=False`` only the symbols missing from the JSON are scraped.
    When the scrape fails but a stored entry exists, that entry is kept
    instead of being wiped. A symbol with neither a scrape nor stored data
    lands in the failed list. Problems are handled per symbol: one bad
    symbol is logged and the next one is processed.

    Returns ``(history, refreshed, kept, failed)``. The JSON is written
    after every successful download.
    """
    if fetch_financials is None:
        fetch_financials = stock_utils.get_financials

    history = history if isinstance(history, dict) else load_quarterly_history()
    history.setdefault("data", {})

    refreshed: list[str] = []
    kept: list[str] = []
    failed: list[str] = []

    for symbol in symbols:
        key = str(symbol).strip().upper()
        entry = history["data"].get(key)
        stored = entry.get("quarters") if isinstance(entry, dict) else None

        if stored and not refresh:
            continue

        try:
            _df_year, df_quarter = fetch_financials(key)
            quarter_table = build_quarter_table(df_quarter)
        except Exception as error:  # noqa: BLE001 - reported per symbol
            logger.warning("Could not download history for %s: %s", key, error)
            (kept if stored else failed).append(key)
            continue

        if quarter_table.empty:
            logger.warning("No quarterly history available for %s", key)
            (kept if stored else failed).append(key)
            continue

        history["data"][key] = {
            "downloaded_at": datetime.now().isoformat(timespec="seconds"),
            "quarters": _quarter_records(quarter_table),
        }
        refreshed.append(key)

        # Persist after every download so a failure on a later symbol
        # never loses the histories already scraped.
        history["created_at"] = datetime.now().isoformat(timespec="seconds")

        try:
            save_quarterly_history(history)
        except OSError as error:
            logger.warning("Could not save quarterly history: %s", error)

    return history, refreshed, kept, failed


def merge_history(
    history: dict,
    results: list[dict],
) -> tuple[dict, int]:
    """Store the freshly compared quarter tables back into ``history``.

    ``analyze_symbol`` keeps every quarter it saw in ``all_quarters``, so
    merging after the comparison keeps the JSON in step with what was
    actually compared and writes the file. Returns the updated structure
    and the number of symbols merged.
    """
    history = (
        history if isinstance(history, dict)
        else {"created_at": None, "data": {}}
    )
    history.setdefault("data", {})

    updated = 0

    for analysis in results:
        symbol = analysis.get("symbol")
        records = analysis.get("all_quarters")

        if not symbol or not records:
            continue

        if analysis.get("data_source") != "Scraped":
            # The rows came from the JSON itself (the scrape failed), so
            # re-writing them would only fake a fresh download timestamp.
            continue

        history["data"][symbol.upper()] = {
            "downloaded_at": datetime.now().isoformat(timespec="seconds"),
            "quarters": records,
        }
        updated += 1

    if updated:
        history["created_at"] = datetime.now().isoformat(timespec="seconds")
        save_quarterly_history(history)

    return history, updated


# ==========================================================
# NUMBER HELPERS
# ==========================================================

def _to_float(value):
    """Convert a value to a finite float, or return None."""
    if value is None:
        return None

    try:
        number = float(value)
    except (TypeError, ValueError):
        return None

    if pd.isna(number) or number != number:
        return None

    return number


def _pct_change(current, base, digits: int = 2):
    """Percent change of ``current`` relative to ``base`` (None when unsafe)."""
    current = _to_float(current)
    base = _to_float(base)

    if current is None or base is None or base == 0:
        return None

    return round((current - base) / abs(base) * 100, digits)


def _diff(current, base, digits: int = 2):
    """Percentage-point difference ``current - base`` (None when unsafe)."""
    current = _to_float(current)
    base = _to_float(base)

    if current is None or base is None:
        return None

    return round(current - base, digits)


def classify_verdict(scored_values) -> str:
    """Turn the beat/miss scores of a quarter into a single verdict.

    Values are percent or percentage-point differences against the baseline.
    +1 is added for a beat (>= threshold), -1 for a miss (<= -threshold) and
    0 when the metric is within the neutral band or missing.
    """
    score = 0
    evaluated = 0

    for value in scored_values:
        value = _to_float(value)

        if value is None:
            continue

        evaluated += 1

        if value >= VERDICT_THRESHOLD:
            score += 1
        elif value <= -VERDICT_THRESHOLD:
            score -= 1

    if evaluated == 0:
        return "No baseline"

    if score >= 2:
        return "Strong Beat"

    if score == 1:
        return "Beat"

    if score == 0:
        return "Inline"

    if score == -1:
        return "Miss"

    return "Weak"


# ==========================================================
# QUARTER TABLE
# ==========================================================

def build_quarter_table(df_quarter) -> pd.DataFrame:
    """Return the quarterly performance table (oldest quarter first).

    Reuses :func:`stock_utils.calculate_growth_and_margins`, which already
    understands the Screener 'Particulars' table and returns revenue, net
    profit, QoQ revenue growth and margins.
    """
    if df_quarter is None or df_quarter.empty:
        return pd.DataFrame()

    growth = stock_utils.calculate_growth_and_margins(df_quarter)

    if growth is None or growth.empty:
        return pd.DataFrame()

    columns = [column for column in QUARTER_COLUMNS if column in growth.columns]

    return growth[columns].reset_index(drop=True)


# ==========================================================
# COMPARISON
# ==========================================================

def compare_latest_to_baseline(
    quarter_table: pd.DataFrame,
    baseline_summary: dict | None = None,
) -> dict:
    """Compare the newest quarter with the prior quarter and the baseline.

    ``baseline_summary`` is a single symbol entry from
    ``stocks_financial_summary.json``. Missing values are reported as None so
    the payload stays renderable.
    """
    baseline_summary = baseline_summary or {}

    result = {
        "quarter": None,
        "revenue": None,
        "revenue_qoq_pct": None,
        "net_profit": None,
        "profit_qoq_pct": None,
        "opm_pct": None,
        "npm_pct": None,
        "revenue_growth_pct": None,
        "base_revenue_avg": None,
        "revenue_vs_base_pct": None,
        "base_profit_avg": None,
        "profit_vs_base_pct": None,
        "base_opm": None,
        "opm_delta_pp": None,
        "base_npm": None,
        "npm_delta_pp": None,
        "base_revenue_growth_pct": None,
        "revenue_growth_delta_pp": None,
        "base_revenue_trend": None,
        "base_profit_trend": None,
        "verdict": "No data",
    }

    if quarter_table is None or quarter_table.empty:
        return result

    latest = quarter_table.iloc[-1]
    previous = quarter_table.iloc[-2] if len(quarter_table) >= 2 else None

    revenue = _to_float(latest.get("Revenue"))
    net_profit = _to_float(latest.get("Net Profit"))
    opm = _to_float(latest.get("Operating Profit Margin %"))
    npm = _to_float(latest.get("Net Profit Margin %"))
    revenue_growth = _to_float(latest.get("Revenue Growth %"))

    previous_profit = (
        _to_float(previous.get("Net Profit")) if previous is not None else None
    )

    base_revenue = _to_float(baseline_summary.get("Last_5_Quarter_Revenue_Avg"))
    base_profit = _to_float(baseline_summary.get("Last_5_Quarter_Net_Profit_Avg"))
    base_opm = _to_float(baseline_summary.get("Avg_Operating_Margin"))
    base_npm = _to_float(baseline_summary.get("Avg_Net_Profit_Margin"))
    base_growth = _to_float(baseline_summary.get("Avg_Revenue_Growth_Per"))

    revenue_vs_base = _pct_change(revenue, base_revenue)
    profit_vs_base = _pct_change(net_profit, base_profit)
    opm_delta = _diff(opm, base_opm)
    npm_delta = _diff(npm, base_npm)
    growth_delta = _diff(revenue_growth, base_growth)

    result.update({
        "quarter": str(latest.get("Period", "")).strip(),
        "revenue": revenue,
        "revenue_qoq_pct": _to_float(latest.get("Revenue Growth %")),
        "net_profit": net_profit,
        "profit_qoq_pct": _pct_change(net_profit, previous_profit),
        "opm_pct": opm,
        "npm_pct": npm,
        "revenue_growth_pct": revenue_growth,
        "base_revenue_avg": base_revenue,
        "revenue_vs_base_pct": revenue_vs_base,
        "base_profit_avg": base_profit,
        "profit_vs_base_pct": profit_vs_base,
        "base_opm": base_opm,
        "opm_delta_pp": opm_delta,
        "base_npm": base_npm,
        "npm_delta_pp": npm_delta,
        "base_revenue_growth_pct": base_growth,
        "revenue_growth_delta_pp": growth_delta,
        "base_revenue_trend": baseline_summary.get("Revenue_Trend"),
        "base_profit_trend": baseline_summary.get("Net_Profit_Trend"),
    })

    result["verdict"] = classify_verdict([
        revenue_vs_base,
        profit_vs_base,
        opm_delta,
        npm_delta,
    ])

    return result


def analyze_symbol(
    symbol: str,
    baseline_summary: dict | None = None,
    company_name: str = "",
    fetch_financials=None,
    history_entry: dict | None = None,
) -> dict:
    """Fetch one company's quarterlies and compare them to the baseline.

    ``fetch_financials`` defaults to :func:`stock_utils.get_financials` and
    can be swapped for a cached wrapper by the caller.

    ``history_entry`` is the stored quarter history for the symbol (see
    :func:`history_entry_for`). When the live fetch fails or returns no
    quarterly table, the stored history is used instead so the comparison
    can still run from the JSON.

    ``data_source`` records where the quarter rows actually came from so
    the UI can show it: ``Scraped`` (webscraped from Screener this run),
    ``JSON`` (read from the history file) or ``Not available``.
    """
    if fetch_financials is None:
        fetch_financials = stock_utils.get_financials

    analysis = {
        "symbol": symbol,
        "company": company_name,
        "error": None,
        "data_source": None,
        "quarters": [],
        "all_quarters": [],
        "new_summary": None,
    }

    df_year = None
    df_quarter = None
    fetch_error = None

    try:
        df_year, df_quarter = fetch_financials(symbol)
    except Exception as error:  # noqa: BLE001 - surfaced to the UI
        logger.warning("Could not fetch financials for %s: %s", symbol, error)
        fetch_error = f"Fetch failed: {error}"

    quarter_table = build_quarter_table(df_quarter)

    if not quarter_table.empty:
        analysis["data_source"] = "Scraped"
    else:
        # Fall back to the history JSON so previous quarters still exist.
        quarter_table = table_from_history(history_entry)

        if quarter_table.empty:
            analysis["data_source"] = "Not available"
            analysis["error"] = fetch_error or "No quarterly data on Screener"
            return analysis

        analysis["data_source"] = "JSON"

    analysis["all_quarters"] = _quarter_records(quarter_table)

    recent = quarter_table.tail(QUARTERS_TO_DISPLAY)

    analysis["quarters"] = recent.to_dict("records")
    analysis.update(compare_latest_to_baseline(quarter_table, baseline_summary))

    if df_year is not None and df_quarter is not None:
        try:
            analysis["new_summary"] = stock_utils.build_financial_summary(
                df_year, df_quarter
            )
        except Exception as error:  # noqa: BLE001 - summary is best effort
            logger.warning("Could not rebuild summary for %s: %s", symbol, error)

    return analysis


# ==========================================================
# TABLE PRESENTATION
# ==========================================================

# Friendly column order and names for the results table shown in the UI.
TABLE_COLUMNS = [
    ("symbol", "Symbol"),
    ("company", "Company"),
    ("data_source", "Source"),
    ("quarter", "Quarter"),
    ("revenue", "Revenue"),
    ("revenue_qoq_pct", "QoQ Rev %"),
    ("net_profit", "Net Profit"),
    ("profit_qoq_pct", "QoQ Profit %"),
    ("npm_pct", "NPM %"),
    ("opm_pct", "OPM %"),
    ("base_revenue_avg", "5Q Rev Avg"),
    ("revenue_vs_base_pct", "Rev vs Avg %"),
    ("base_profit_avg", "5Q Profit Avg"),
    ("profit_vs_base_pct", "Profit vs Avg %"),
    ("base_npm", "Avg NPM"),
    ("npm_delta_pp", "NPM Δ pp"),
    ("base_opm", "Avg OPM"),
    ("opm_delta_pp", "OPM Δ pp"),
    ("base_revenue_growth_pct", "Avg Rev Growth"),
    ("revenue_growth_delta_pp", "Growth Δ pp"),
    ("verdict", "Verdict"),
    ("error", "Error"),
]


def results_to_dataframe(results: list[dict]) -> pd.DataFrame:
    """Flatten the analysis results into a single display DataFrame."""
    rows = []

    for analysis in results:
        row = {}
        for key, label in TABLE_COLUMNS:
            row[label] = analysis.get(key)
        rows.append(row)

    return pd.DataFrame(rows, columns=[label for _, label in TABLE_COLUMNS])


def apply_updates(
    summary_data: dict,
    results: list[dict],
) -> tuple[dict, int]:
    """Merge the rebuilt summaries into ``summary_data``.

    Returns the updated structure and the number of symbols that changed.
    """
    summary_data = summary_data or {"created_at": None, "data": {}}
    summary_data.setdefault("data", {})

    updated = 0

    for analysis in results:
        symbol = analysis.get("symbol")
        new_summary = analysis.get("new_summary")

        if not symbol or not isinstance(new_summary, dict):
            continue

        summary_data["data"][symbol] = new_summary
        updated += 1

    return summary_data, updated


def default_target_date() -> date:
    """Return yesterday, the day whose results are checked by default."""
    return date.today() - timedelta(days=1)
