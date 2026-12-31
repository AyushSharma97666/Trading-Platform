"""Local SQLite store of Screener.in financials and precomputed fundamentals scores.

Fetching a Screener page and building the scorecard takes a second or two
per company, so pages read the stored score instead and only go to Screener
for symbols that are missing or older than ``max_age_days``.

Tables
------
companies         one row per symbol: last fetch status and times
financial_tables  column headers of the yearly / quarterly tables (exact rebuild)
financial_values  every cell of those tables, with a numeric copy for SQL queries
scores            score / total per symbol (the 7-point scorecard)
score_checks      the individual Yes / No / N/A checks behind each score
price_stats       distance from the lifetime and 1-year high (Yahoo Finance prices)
price_history     the last PRICE_HISTORY_YEARS of daily OHLCV, for the page charts

Bulk fill from the command line (run from the Trading_platform folder):

    python -m pages.utils.screener_db Tickers/Tickers_nifty_500.xlsx --max-age-days 7
    python -m pages.utils.screener_db Tickers/Tickers_nifty_500.xlsx --prices
"""

import json
import sqlite3
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd
import yfinance as yf

import config
import pages.utils.stock_utils as stock_utils


DB_PATH = config.SCREENER_DB_PATH

# Scores older than this are refreshed when a page asks for them.
DEFAULT_MAX_AGE_DAYS = 7

# A failed fetch is retried after this long, so one network blip does not
# leave a stock without a score for a whole week.
ERROR_RETRY_HOURS = 1

# Pause between Screener requests in bulk refreshes.
BULK_DELAY_SECONDS = 0.5

STATEMENTS = ("yearly", "quarterly")

# Short names for the scorecard checks, in stock_utils.build_scorecard order.
CHECK_SHORT_NAMES = [
    "FY revenue at high",
    "FY profit at high",
    "Qtr revenue at high",
    "Qtr profit at high",
    "Revenue growth > avg",
    "Operating margin > avg",
    "Net margin > avg",
]

SCHEMA = """
CREATE TABLE IF NOT EXISTS companies (
    symbol       TEXT PRIMARY KEY,
    status       TEXT NOT NULL,          -- ok | no_data | error
    error        TEXT,
    fetched_at   TEXT,                   -- last successful fetch
    attempted_at TEXT NOT NULL           -- last fetch attempt
);

CREATE TABLE IF NOT EXISTS financial_tables (
    symbol       TEXT NOT NULL,
    statement    TEXT NOT NULL,          -- yearly | quarterly
    columns_json TEXT NOT NULL,          -- header row, first entry is the label column
    PRIMARY KEY (symbol, statement)
);

CREATE TABLE IF NOT EXISTS financial_values (
    symbol     TEXT NOT NULL,
    statement  TEXT NOT NULL,
    row_no     INTEGER NOT NULL,
    col_no     INTEGER NOT NULL,
    metric     TEXT,                     -- e.g. Sales, Net Profit
    period     TEXT,                     -- e.g. Mar 2025, Jun 2025
    value_text TEXT,                     -- cell exactly as shown on Screener
    value      REAL,                     -- parsed number (NULL if not numeric)
    PRIMARY KEY (symbol, statement, row_no, col_no)
);
CREATE INDEX IF NOT EXISTS idx_values_metric ON financial_values (metric, period);

CREATE TABLE IF NOT EXISTS scores (
    symbol      TEXT PRIMARY KEY,
    score       INTEGER,                 -- NULL when Screener had no financials
    total       INTEGER,
    computed_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS price_stats (
    symbol                  TEXT PRIMARY KEY,
    yahoo_symbol            TEXT NOT NULL,
    last_date               TEXT,
    last_close              REAL,
    lifetime_high           REAL,         -- highest daily high in the full history
    lifetime_high_date      TEXT,
    high_1y                 REAL,         -- highest daily high of the last year, today excluded
    high_1y_date            TEXT,
    pct_from_lifetime_high  REAL,         -- last close vs lifetime high, %
    pct_from_1y_high        REAL,         -- last close vs 1Y high, % (> 0 = above it)
    updated_at              TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS price_history (
    symbol TEXT NOT NULL,
    date   TEXT NOT NULL,
    open   REAL, high REAL, low REAL, close REAL, volume REAL,
    PRIMARY KEY (symbol, date)
);

CREATE TABLE IF NOT EXISTS score_checks (
    symbol    TEXT NOT NULL,
    check_no  INTEGER NOT NULL,
    parameter TEXT NOT NULL,
    latest    TEXT,
    benchmark TEXT,
    result    TEXT NOT NULL,             -- Yes | No | N/A
    PRIMARY KEY (symbol, check_no)
);
"""


# =========================================================
# Connection
# =========================================================

def connect(db_path: Path = DB_PATH) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    # Pages can write at the same time, so wait for a lock instead of failing.
    conn = sqlite3.connect(db_path, timeout=30)
    conn.executescript(SCHEMA)
    return conn


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


# =========================================================
# Save
# =========================================================

def _table_rows(symbol: str, statement: str, df: pd.DataFrame) -> list[tuple]:
    rows = []
    periods = list(df.columns[1:])
    for row_no, record in enumerate(df.itertuples(index=False)):
        metric = record[0]
        for col_no, period in enumerate(periods, start=1):
            text = record[col_no]
            value = stock_utils.to_number(text)
            rows.append((
                symbol, statement, row_no, col_no, metric, period, text,
                None if pd.isna(value) else float(value),
            ))
    return rows


def save_financials(
    symbol: str, df_year: pd.DataFrame, df_quarter: pd.DataFrame, db_path: Path = DB_PATH,
) -> None:
    """Replace the stored yearly and quarterly tables of one symbol."""
    with connect(db_path) as conn:
        for statement, df in zip(STATEMENTS, (df_year, df_quarter)):
            conn.execute(
                "DELETE FROM financial_values WHERE symbol = ? AND statement = ?",
                (symbol, statement),
            )
            conn.execute(
                "INSERT OR REPLACE INTO financial_tables VALUES (?, ?, ?)",
                (symbol, statement, json.dumps([str(c) for c in df.columns])),
            )
            conn.executemany(
                "INSERT INTO financial_values VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                _table_rows(symbol, statement, df),
            )


def save_score(symbol: str, scorecard: pd.DataFrame | None, db_path: Path = DB_PATH) -> None:
    """Store the scorecard; None means Screener had no financials (score N/A)."""
    with connect(db_path) as conn:
        conn.execute("DELETE FROM score_checks WHERE symbol = ?", (symbol,))
        if scorecard is None:
            conn.execute(
                "INSERT OR REPLACE INTO scores VALUES (?, NULL, NULL, ?)", (symbol, _now()),
            )
            return
        conn.execute(
            "INSERT OR REPLACE INTO scores VALUES (?, ?, ?, ?)",
            (symbol, int(scorecard["Score"].sum()), len(scorecard), _now()),
        )
        conn.executemany(
            "INSERT INTO score_checks VALUES (?, ?, ?, ?, ?, ?)",
            [
                (symbol, i, r["Parameter"], r["Latest"], r["Benchmark"], r["Result"])
                for i, r in enumerate(scorecard.to_dict("records"))
            ],
        )


def _mark(symbol: str, status: str, error: str | None, conn: sqlite3.Connection) -> None:
    now = _now()
    conn.execute(
        "INSERT INTO companies (symbol, status, error, fetched_at, attempted_at) "
        "VALUES (?, ?, ?, ?, ?) "
        "ON CONFLICT(symbol) DO UPDATE SET status = excluded.status, error = excluded.error, "
        "fetched_at = COALESCE(excluded.fetched_at, companies.fetched_at), "
        "attempted_at = excluded.attempted_at",
        (symbol, status, error, None if status == "error" else now, now),
    )


# =========================================================
# Fetch from Screener
# =========================================================

def refresh_symbol(symbol: str, db_path: Path = DB_PATH) -> str:
    """Fetch one company from Screener, store its tables and score.

    Returns the status: 'ok', 'no_data' or 'error'. On error the previously
    stored data is kept.
    """
    symbol = stock_utils.clean_symbol(symbol)
    try:
        df_year, df_quarter = stock_utils.get_financials(symbol)
    except Exception as exc:  # noqa: BLE001 - one failed company must not stop a bulk run
        stock_utils.logger.exception("Screener fetch failed for %s", symbol)
        with connect(db_path) as conn:
            _mark(symbol, "error", str(exc)[:500], conn)
        return "error"

    store_financials(symbol, df_year, df_quarter, db_path)
    return "no_data" if df_year.empty and df_quarter.empty else "ok"


def store_financials(
    symbol: str, df_year: pd.DataFrame, df_quarter: pd.DataFrame, db_path: Path = DB_PATH,
) -> None:
    """Save already fetched tables, then compute and save the score."""
    symbol = stock_utils.clean_symbol(symbol)
    no_data = df_year.empty and df_quarter.empty

    save_financials(symbol, df_year, df_quarter, db_path)
    if no_data:
        save_score(symbol, None, db_path)
    else:
        save_score(
            symbol,
            stock_utils.build_scorecard(
                df_year, df_quarter, stock_utils.calculate_growth_and_margins(df_year)
            ),
            db_path,
        )
    with connect(db_path) as conn:
        _mark(symbol, "no_data" if no_data else "ok", None, conn)


def refresh_symbols(
    symbols: list[str],
    max_age_days: float | None = DEFAULT_MAX_AGE_DAYS,
    progress=None,
    db_path: Path = DB_PATH,
) -> dict[str, int]:
    """Refresh the symbols that are missing or stale (all of them if max_age_days is None).

    progress(done, total, message) is called before each fetch.
    """
    symbols = list(dict.fromkeys(stock_utils.clean_symbol(s) for s in symbols))
    todo = symbols if max_age_days is None else stale_symbols(symbols, max_age_days, db_path)

    counts = {"ok": 0, "no_data": 0, "error": 0, "skipped": len(symbols) - len(todo)}
    for i, symbol in enumerate(todo):
        if progress:
            progress(i, len(todo), f"[{i + 1}/{len(todo)}] Fetching {symbol} from Screener...")
        counts[refresh_symbol(symbol, db_path)] += 1
        if i < len(todo) - 1:
            time.sleep(BULK_DELAY_SECONDS)
    if progress:
        progress(len(todo), len(todo), "Done")
    return counts


# =========================================================
# Read
# =========================================================

def company_status(symbols: list[str] | None = None, db_path: Path = DB_PATH) -> pd.DataFrame:
    """companies rows (all, or only the given symbols)."""
    if not db_path.exists():
        return pd.DataFrame(columns=["symbol", "status", "error", "fetched_at", "attempted_at"])
    with connect(db_path) as conn:
        status = pd.read_sql_query("SELECT * FROM companies", conn)
    if symbols is not None:
        wanted = {stock_utils.clean_symbol(s) for s in symbols}
        status = status[status["symbol"].isin(wanted)]
    for col in ("fetched_at", "attempted_at"):
        status[col] = pd.to_datetime(status[col])
    return status.reset_index(drop=True)


def stale_symbols(
    symbols: list[str], max_age_days: float = DEFAULT_MAX_AGE_DAYS, db_path: Path = DB_PATH,
) -> list[str]:
    """Symbols with no stored data, data older than max_age_days, or a failed fetch due a retry."""
    symbols = list(dict.fromkeys(stock_utils.clean_symbol(s) for s in symbols))
    status = company_status(symbols, db_path).set_index("symbol")
    now = pd.Timestamp.now()
    fresh_after = now - timedelta(days=max_age_days)
    retry_after = now - timedelta(hours=ERROR_RETRY_HOURS)

    def is_stale(symbol: str) -> bool:
        if symbol not in status.index:
            return True
        row = status.loc[symbol]
        if row["status"] == "error":
            return row["attempted_at"] < retry_after
        return row["fetched_at"] < fresh_after

    return [s for s in symbols if is_stale(s)]


def load_financials(symbol: str, db_path: Path = DB_PATH) -> tuple[pd.DataFrame, pd.DataFrame] | None:
    """Rebuild (df_year, df_quarter) exactly as stock_utils.get_financials returned them."""
    symbol = stock_utils.clean_symbol(symbol)
    if not db_path.exists():
        return None
    with connect(db_path) as conn:
        headers = dict(conn.execute(
            "SELECT statement, columns_json FROM financial_tables WHERE symbol = ?", (symbol,),
        ).fetchall())
        if set(headers) != set(STATEMENTS):
            return None
        cells = pd.read_sql_query(
            "SELECT statement, row_no, col_no, metric, value_text FROM financial_values "
            "WHERE symbol = ?",
            conn, params=(symbol,),
        )

    tables = []
    for statement in STATEMENTS:
        columns = json.loads(headers[statement])
        part = cells[cells["statement"] == statement]
        if part.empty:
            tables.append(pd.DataFrame(columns=columns))
            continue
        wide = part.pivot(index="row_no", columns="col_no", values="value_text").sort_index()
        metrics = part.drop_duplicates("row_no").set_index("row_no")["metric"].sort_index()
        wide = wide.reindex(columns=range(1, len(columns)))
        wide.insert(0, 0, metrics)
        wide.columns = columns
        tables.append(wide.reset_index(drop=True))
    return tables[0], tables[1]


def get_financials(
    symbol: str, max_age_days: float = 1, db_path: Path = DB_PATH,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Stored tables when fresh enough, otherwise fetch from Screener and store."""
    symbol = stock_utils.clean_symbol(symbol)
    if not stale_symbols([symbol], max_age_days, db_path):
        stored = load_financials(symbol, db_path)
        if stored is not None:
            return stored

    df_year, df_quarter = stock_utils.get_financials(symbol)
    store_financials(symbol, df_year, df_quarter, db_path)
    return df_year, df_quarter


def load_scores(symbols: list[str] | None = None, db_path: Path = DB_PATH) -> pd.DataFrame:
    """One row per symbol: score, total, 'Score' text, check results and fetch info."""
    columns = ["symbol", "score", "total", "Score", "computed_at", "status", "fetched_at"]
    if not db_path.exists():
        return pd.DataFrame(columns=columns + CHECK_SHORT_NAMES)
    with connect(db_path) as conn:
        scores = pd.read_sql_query(
            "SELECT s.symbol, s.score, s.total, s.computed_at, c.status, c.fetched_at "
            "FROM scores s LEFT JOIN companies c USING (symbol)",
            conn,
        )
        checks = pd.read_sql_query("SELECT symbol, check_no, result FROM score_checks", conn)

    if symbols is not None:
        wanted = {stock_utils.clean_symbol(s) for s in symbols}
        scores = scores[scores["symbol"].isin(wanted)]

    scores["Score"] = [
        "N/A" if pd.isna(s) else f"{int(s)} / {int(t)}"
        for s, t in zip(scores["score"], scores["total"])
    ]
    if not checks.empty:
        wide = checks.pivot(index="symbol", columns="check_no", values="result")
        wide.columns = [
            CHECK_SHORT_NAMES[c] if c < len(CHECK_SHORT_NAMES) else f"Check {c + 1}"
            for c in wide.columns
        ]
        scores = scores.merge(wide, left_on="symbol", right_index=True, how="left")
    for name in CHECK_SHORT_NAMES:
        if name not in scores:
            scores[name] = None
    for col in ("computed_at", "fetched_at"):
        scores[col] = pd.to_datetime(scores[col])
    return scores[columns + CHECK_SHORT_NAMES].reset_index(drop=True)


def get_scores(
    symbols: list[str],
    max_age_days: float = DEFAULT_MAX_AGE_DAYS,
    fetch_missing: bool = True,
    db_path: Path = DB_PATH,
) -> dict[str, str]:
    """symbol (as given) -> 'score / total' or 'N/A'.

    Reads the DB; with fetch_missing, symbols that are missing or stale are
    fetched from Screener first (so only those cost a network call).
    """
    if fetch_missing:
        refresh_symbols(symbols, max_age_days, db_path=db_path)
    stored = load_scores(symbols, db_path).set_index("symbol")["Score"]
    return {s: stored.get(stock_utils.clean_symbol(s), "N/A") for s in symbols}


def symbols_from_excel(path: Path) -> list[str]:
    """Clean Screener symbols from a ticker Excel's 'Symbol' column."""
    df = pd.read_excel(path)
    return list(dict.fromkeys(
        stock_utils.clean_symbol(s) for s in df["Symbol"].dropna().astype(str) if s.strip()
    ))


# =========================================================
# Prices (Yahoo Finance)
# =========================================================

# Daily bars kept per symbol for the charts (the stats use the full history).
PRICE_HISTORY_YEARS = 2

# Symbols per yf.download call.
PRICE_CHUNK_SIZE = 50

PRICE_FIELDS = ["Open", "High", "Low", "Close", "Volume"]


def _download(yahoo_symbols: list[str], period: str) -> dict[str, pd.DataFrame]:
    """yahoo symbol -> daily OHLCV (only symbols that returned data)."""
    data = yf.download(
        yahoo_symbols, period=period, interval="1d", group_by="ticker",
        auto_adjust=False, progress=False, threads=True,
    )
    if data.empty:
        return {}
    out = {}
    for ticker in yahoo_symbols:
        if ticker not in data.columns.get_level_values(0):
            continue
        frame = data[ticker][PRICE_FIELDS].dropna(subset=["Close"])
        if not frame.empty:
            frame.index = pd.to_datetime(frame.index).tz_localize(None).normalize()
            out[ticker] = frame
    return out


def _price_stats(symbol: str, yahoo: str, hist: pd.DataFrame, today: date) -> tuple:
    """One price_stats row. The 1Y high leaves out today's (still forming) bar."""
    last_close = float(hist["Close"].iloc[-1])

    lifetime_high = float(hist["High"].max())
    lifetime_high_date = hist["High"].idxmax()

    before_today = hist[hist.index.date < today]
    year = before_today[before_today.index >= pd.Timestamp(today) - pd.DateOffset(years=1)]
    high_1y = float(year["High"].max()) if not year.empty else None
    high_1y_date = year["High"].idxmax() if not year.empty else None

    def pct(high):
        return round((last_close / high - 1) * 100, 2) if high else None

    return (
        symbol, yahoo, f"{hist.index[-1]:%Y-%m-%d}", round(last_close, 2),
        round(lifetime_high, 2), f"{lifetime_high_date:%Y-%m-%d}",
        None if high_1y is None else round(high_1y, 2),
        None if high_1y_date is None else f"{high_1y_date:%Y-%m-%d}",
        pct(lifetime_high), pct(high_1y), _now(),
    )


def _save_prices(rows: list[tuple], histories: dict[str, pd.DataFrame], db_path: Path) -> None:
    keep_from = pd.Timestamp.now().normalize() - pd.DateOffset(years=PRICE_HISTORY_YEARS)
    with connect(db_path) as conn:
        conn.executemany(
            "INSERT OR REPLACE INTO price_stats VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows,
        )
        for symbol, hist in histories.items():
            recent = hist[hist.index >= keep_from]
            conn.execute("DELETE FROM price_history WHERE symbol = ?", (symbol,))
            conn.executemany(
                "INSERT INTO price_history VALUES (?, ?, ?, ?, ?, ?, ?)",
                [
                    (symbol, f"{d:%Y-%m-%d}", *(None if pd.isna(v) else float(v) for v in r))
                    for d, r in zip(recent.index, recent[PRICE_FIELDS].itertuples(index=False))
                ],
            )


def refresh_prices(symbols: list[str], progress=None, db_path: Path = DB_PATH) -> dict[str, int]:
    """Download full daily history from Yahoo (NSE, then BSE) and store stats + recent bars."""
    symbols = list(dict.fromkeys(stock_utils.clean_symbol(s) for s in symbols))
    today = date.today()
    found: dict[str, tuple[str, pd.DataFrame]] = {}

    chunks = [symbols[i:i + PRICE_CHUNK_SIZE] for i in range(0, len(symbols), PRICE_CHUNK_SIZE)]
    for n, chunk in enumerate(chunks):
        if progress:
            progress(n, len(chunks) + 1, f"Downloading prices {n * PRICE_CHUNK_SIZE + 1}–"
                                         f"{n * PRICE_CHUNK_SIZE + len(chunk)} of {len(symbols)}...")
        got = _download([f"{s}.NS" for s in chunk], "max")
        found.update({s: (f"{s}.NS", got[f"{s}.NS"]) for s in chunk if f"{s}.NS" in got})

    # New listings reject period='max'; then try BSE for whatever is still missing.
    missing = [s for s in symbols if s not in found]
    if missing and progress:
        progress(len(chunks), len(chunks) + 1, f"Retrying {len(missing)} new or BSE-only stocks...")
    for suffix, period in ((".NS", "5d"), (".BO", "max"), (".BO", "5d")):
        missing = [s for s in symbols if s not in found]
        if not missing:
            break
        got = _download([f"{s}{suffix}" for s in missing], period)
        found.update({s: (f"{s}{suffix}", got[f"{s}{suffix}"]) for s in missing if f"{s}{suffix}" in got})

    rows = [_price_stats(s, yahoo, hist, today) for s, (yahoo, hist) in found.items()]
    # Record symbols Yahoo does not have (empty stats) so they count as checked today.
    rows += [
        (s, "", *([None] * 8), _now()) for s in symbols if s not in found
    ]
    _save_prices(rows, {s: hist for s, (_, hist) in found.items()}, db_path)
    if progress:
        progress(1, 1, "Done")
    return {"updated": len(found), "no_data": len(symbols) - len(found)}


def stale_price_symbols(symbols: list[str], db_path: Path = DB_PATH) -> list[str]:
    """Symbols whose prices were not updated today."""
    symbols = list(dict.fromkeys(stock_utils.clean_symbol(s) for s in symbols))
    stats = load_price_stats(symbols, db_path)
    fresh = set(stats.loc[stats["updated_at"].dt.date == date.today(), "symbol"])
    return [s for s in symbols if s not in fresh]


def load_price_stats(symbols: list[str] | None = None, db_path: Path = DB_PATH) -> pd.DataFrame:
    if not db_path.exists():
        return pd.DataFrame(columns=["symbol", "updated_at"])
    with connect(db_path) as conn:
        stats = pd.read_sql_query("SELECT * FROM price_stats", conn)
    if symbols is not None:
        wanted = {stock_utils.clean_symbol(s) for s in symbols}
        stats = stats[stats["symbol"].isin(wanted)]
    stats["updated_at"] = pd.to_datetime(stats["updated_at"])
    return stats.reset_index(drop=True)


def load_price_history(symbol: str, db_path: Path = DB_PATH) -> pd.DataFrame:
    """Stored daily bars as a yfinance-style frame (Open/High/Low/Close/Volume by date)."""
    with connect(db_path) as conn:
        hist = pd.read_sql_query(
            "SELECT date, open, high, low, close, volume FROM price_history "
            "WHERE symbol = ? ORDER BY date",
            conn, params=(stock_utils.clean_symbol(symbol),), parse_dates=["date"],
        )
    hist.columns = ["Date", *PRICE_FIELDS]
    return hist.set_index("Date")


# =========================================================
# Command line
# =========================================================

if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Fill the Screener fundamentals DB.")
    parser.add_argument("excel", nargs="+", type=Path, help="Ticker Excel file(s) with a 'Symbol' column")
    parser.add_argument(
        "--max-age-days", type=float, default=DEFAULT_MAX_AGE_DAYS,
        help="Skip symbols fetched more recently than this (use 0 to refetch everything).",
    )
    parser.add_argument(
        "--prices", action="store_true",
        help="Update Yahoo prices (lifetime / 1Y high and chart bars) instead of Screener data.",
    )
    args = parser.parse_args()

    wanted = list(dict.fromkeys(s for path in args.excel for s in symbols_from_excel(path)))
    print(f"{len(wanted)} symbols -> {DB_PATH}")
    if args.prices:
        print(refresh_prices(wanted, progress=lambda done, total, message: print(message, flush=True)))
        raise SystemExit
    result = refresh_symbols(
        wanted, args.max_age_days,
        progress=lambda done, total, message: print(message, flush=True),
    )
    print(result)
