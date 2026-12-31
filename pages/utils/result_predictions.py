"""Read the forecasting project's locked predictions and compared results (page 18).

Everything here is read-only: the forecasting project owns the database, and its own commands
(started by forecast_runner.py) are the only thing that writes to it.
"""

import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

METRIC_LABELS = {"sales": "Sales", "net_profit": "Net profit"}
SIDE_LABELS = {"above": "▲ Above", "below": "▼ Below", "equal": "= Equal"}
RANGE_WIDTHS = (1, 2, 3)
OUTSIDE_BAND = 4
RANGE_LABELS = {1: "Within 1 SD", 2: "Within 2 SD", 3: "Within 3 SD", OUTSIDE_BAND: "Outside 3 SD"}
NO_RANGE_LABEL = "No range"
RANGE_ORDER = [*RANGE_LABELS.values(), NO_RANGE_LABEL]

_KEY = "symbol, period_end, metric, model"
_RESULTS_SQL = (
    f"SELECT {_KEY}, p.forecast, p.sd, p.sd_pct, p.made_at, r.actual, r.side, r.difference, "
    "r.difference_pct, r.sd_distance, r.band, r.unusual_reason, r.detected_on, r.basis "
    f"FROM prediction_results r JOIN predictions p USING ({_KEY}) "
    "ORDER BY r.detected_on DESC, symbol, metric DESC"
)
_WAITING_SQL = (
    f"SELECT {_KEY}, forecast, sd, sd_pct, made_at, data_through FROM predictions "
    f"WHERE ({_KEY}) NOT IN (SELECT {_KEY} FROM prediction_results) ORDER BY symbol, metric DESC"
)
_GAPS_SQL = "SELECT symbol, metric, period_end, reason FROM prediction_gaps ORDER BY symbol, metric DESC"
_HISTORY_SQL = "SELECT symbol, period_end, sales, net_profit FROM clean_quarterly ORDER BY symbol, period_end"
_LAST_CHECK_SQL = "SELECT * FROM result_checks WHERE finished_at IS NOT NULL ORDER BY id DESC LIMIT 1"


@dataclass(frozen=True)
class PredictionData:
    results: pd.DataFrame
    waiting: pd.DataFrame
    gaps: pd.DataFrame
    history: pd.DataFrame
    last_check: dict[str, object] | None


def load(database_path: Path) -> PredictionData:
    """Raises sqlite3.Error or pandas DatabaseError when the file is missing or has no such tables."""
    with closing(sqlite3.connect(f"{database_path.as_uri()}?mode=ro", uri=True, timeout=5)) as connection:
        connection.row_factory = sqlite3.Row
        last_check = connection.execute(_LAST_CHECK_SQL).fetchone()
        return PredictionData(
            results=_with_labels(_read(connection, _RESULTS_SQL, ["period_end", "detected_on"])),
            waiting=_with_labels(_read(connection, _WAITING_SQL, ["period_end", "data_through"])),
            gaps=_with_labels(_read(connection, _GAPS_SQL, ["period_end"])),
            history=_read(connection, _HISTORY_SQL, ["period_end"]),
            last_check=dict(last_check) if last_check else None,
        )


def filter_rows(rows: pd.DataFrame, metric: str | None, symbols: list[str]) -> pd.DataFrame:
    if metric is not None:
        rows = rows[rows["metric"] == metric]
    return rows[rows["symbol"].isin(symbols)] if symbols else rows


def summary_by_date(results: pd.DataFrame) -> pd.DataFrame:
    """One row per day on which results were seen, latest first."""
    groups = results.groupby("detected_on", sort=False)
    summary = pd.DataFrame(
        {
            "Stocks": groups["symbol"].nunique(),
            "Results": groups.size(),
            "Above": groups["side"].agg(lambda side: (side == "above").sum()),
            "Below": groups["side"].agg(lambda side: (side == "below").sum()),
        }
    )
    counts = pd.crosstab(results["detected_on"], results["range"]).reindex(columns=RANGE_ORDER, fill_value=0)
    summary = summary.join(counts).sort_index(ascending=False)
    return summary.rename_axis("Seen on").reset_index()


def range_limits(rows: pd.DataFrame) -> pd.DataFrame:
    """'low – high' text per range width; blank for predictions without a range."""
    columns = {
        f"{width} SD range": [
            "" if pd.isna(sd) else f"{forecast - width * sd:,.0f} – {forecast + width * sd:,.0f}"
            for forecast, sd in zip(rows["forecast"], rows["sd"], strict=True)
        ]
        for width in RANGE_WIDTHS
    }
    return pd.DataFrame(columns, index=rows.index)


def latest_file(folder: Path) -> Path | None:
    """The newest Excel export; Excel's own '~$' lock files are ignored."""
    files = [path for path in folder.glob("*.xlsx") if not path.name.startswith("~$")]
    return max(files, key=lambda path: path.stat().st_mtime, default=None)


def _read(connection: sqlite3.Connection, sql: str, date_columns: list[str]) -> pd.DataFrame:
    return pd.read_sql_query(sql, connection, parse_dates=dict.fromkeys(date_columns, "%Y-%m-%d"))


def _with_labels(rows: pd.DataFrame) -> pd.DataFrame:
    rows["number"] = rows["metric"].map(METRIC_LABELS)
    if "band" in rows:
        rows["range"] = rows["band"].map(RANGE_LABELS).fillna(NO_RANGE_LABEL)
        rows["side_label"] = rows["side"].map(SIDE_LABELS)
    return rows
