"""NSE 52-week-high universe and its price database.

The universe comes from two NSE sources:

* the daily archive ``CM_52_wk_High_low_DDMMYYYY.csv`` - every security with
  the date of its 52-week high, so stocks that hit a high on any day in the
  last few weeks are found, not just today's;
* the live ``live-analysis-data-52weekhighstock`` API - stocks making a new
  52-week high today (adds company names and today's names before the
  archive for today is published).

Daily prices for the universe are downloaded from Yahoo Finance into a
separate SQLite DB that uses the same ``stocks`` / ``historical_prices``
tables as ``stock_market_25_Years.db``, so the ATH breakout screen can read
either DB.
"""

import io
import sqlite3
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd
import requests
import yfinance as yf

import config


DB_52W_PATH = config.DB_52W_PATH

NSE_BASE_URL = "https://www.nseindia.com"
NSE_52W_HIGH_PAGE = f"{NSE_BASE_URL}/market-data/52-week-high-equity-market"
NSE_52W_HIGH_API = f"{NSE_BASE_URL}/api/live-analysis-data-52weekhighstock"
NSE_52W_ARCHIVE_URL = (
    "https://nsearchives.nseindia.com/content/CM_52_wk_High_low_{stamp}.csv"
)

NSE_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
    "Accept": "application/json, text/plain, */*",
    "Referer": NSE_52W_HIGH_PAGE,
}

# NSE equity master: company shares only (no ETFs / funds), with names.
NSE_EQUITY_MASTER_URL = "https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv"

NSE_TIMEOUT = 30

# How many calendar days to walk back looking for the latest archive file
# (weekends and holidays have none).
ARCHIVE_LOOKBACK_DAYS = 10

EXCHANGE_SUFFIX = ".NS"

DOWNLOAD_CHUNK_SIZE = 40

# Re-download a few days before the last stored bar so the partial last
# day and any late corrections are replaced.
INCREMENTAL_OVERLAP_DAYS = 7

SCHEMA = """
CREATE TABLE IF NOT EXISTS stocks (
    ticker TEXT PRIMARY KEY,
    company_name TEXT,
    exchange_name TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS historical_prices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ticker TEXT NOT NULL,
    datetime TEXT NOT NULL,
    open REAL,
    high REAL,
    low REAL,
    close REAL,
    volume INTEGER,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(ticker, datetime)
);

CREATE INDEX IF NOT EXISTS idx_ticker_datetime
    ON historical_prices(ticker, datetime);

CREATE TABLE IF NOT EXISTS nse_52w_high_list (
    fetch_id TEXT NOT NULL,
    symbol TEXT NOT NULL,
    ticker TEXT NOT NULL,
    series TEXT,
    company_name TEXT,
    high_52w REAL,
    high_date TEXT,
    source TEXT,
    archive_date TEXT,
    PRIMARY KEY (fetch_id, symbol)
);
"""


# =========================================================
# Database
# =========================================================

def connect(db_path: Path = DB_52W_PATH) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.executescript(SCHEMA)
    return conn


def save_list(universe: pd.DataFrame, db_path: Path = DB_52W_PATH) -> str:
    """Store one fetched universe under a new fetch id and return the id."""
    fetch_id = datetime.now().astimezone().isoformat(timespec="seconds")
    rows = [
        (
            fetch_id, r.symbol, r.ticker, r.series, r.company_name,
            None if pd.isna(r.high_52w) else float(r.high_52w),
            None if pd.isna(r.high_date) else r.high_date.date().isoformat(),
            r.source, r.archive_date,
        )
        for r in universe.itertuples(index=False)
    ]
    with connect(db_path) as conn:
        conn.executemany(
            "INSERT OR REPLACE INTO nse_52w_high_list VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            rows,
        )
        # Company names from the live list help the screen table.
        conn.executemany(
            "INSERT INTO stocks (ticker, company_name, exchange_name) VALUES (?, ?, 'NSE') "
            "ON CONFLICT(ticker) DO UPDATE SET company_name = "
            "COALESCE(NULLIF(excluded.company_name, ''), stocks.company_name)",
            [(r.ticker, r.company_name or "") for r in universe.itertuples(index=False)],
        )
    return fetch_id


def load_latest_list(db_path: Path = DB_52W_PATH) -> tuple[pd.DataFrame, str | None]:
    """Return the most recently saved universe and its fetch id."""
    if not db_path.exists():
        return pd.DataFrame(), None
    with connect(db_path) as conn:
        fetch_id = conn.execute("SELECT MAX(fetch_id) FROM nse_52w_high_list").fetchone()[0]
        if fetch_id is None:
            return pd.DataFrame(), None
        df = pd.read_sql_query(
            "SELECT * FROM nse_52w_high_list WHERE fetch_id = ?", conn, params=(fetch_id,),
        )
    df["high_date"] = pd.to_datetime(df["high_date"])
    return df, fetch_id


def price_status(tickers: list[str], db_path: Path = DB_52W_PATH) -> pd.DataFrame:
    """Rows and last stored date per ticker (missing tickers have no rows)."""
    status = pd.DataFrame({"ticker": tickers})
    if not db_path.exists():
        return status.assign(rows=0, last_date=pd.NaT)
    with connect(db_path) as conn:
        stored = pd.read_sql_query(
            "SELECT ticker, COUNT(*) AS rows, MAX(substr(datetime, 1, 10)) AS last_date "
            "FROM historical_prices GROUP BY ticker",
            conn,
        )
    status = status.merge(stored, on="ticker", how="left")
    status["rows"] = status["rows"].fillna(0).astype(int)
    status["last_date"] = pd.to_datetime(status["last_date"])
    return status


# =========================================================
# NSE lists
# =========================================================

def nse_session() -> requests.Session:
    """A session primed with the cookies NSE needs before the API answers."""
    session = requests.Session()
    session.headers.update(NSE_HEADERS)
    session.get(NSE_52W_HIGH_PAGE, timeout=NSE_TIMEOUT)
    time.sleep(1)
    return session


def fetch_archive_list(
    as_of: date | None = None, session: requests.Session | None = None,
) -> tuple[pd.DataFrame, date | None]:
    """Latest published 52-week high/low file on or before ``as_of``."""
    session = session or nse_session()
    day = as_of or date.today()

    for _ in range(ARCHIVE_LOOKBACK_DAYS):
        url = NSE_52W_ARCHIVE_URL.format(stamp=day.strftime("%d%m%Y"))
        try:
            response = session.get(url, timeout=NSE_TIMEOUT)
        except requests.RequestException:
            response = None

        if response is not None and response.ok and "SYMBOL" in response.text[:1000]:
            # Two disclaimer lines precede the header row.
            df = pd.read_csv(io.StringIO(response.text), skiprows=2)
            df.columns = [str(c).strip() for c in df.columns]
            df = df.rename(columns={
                "SYMBOL": "symbol",
                "SERIES": "series",
                "Adjusted_52_Week_High": "high_52w",
                "52_Week_High_Date": "high_date",
            })
            df["symbol"] = df["symbol"].astype(str).str.strip()
            df["series"] = df["series"].astype(str).str.strip()
            df["high_52w"] = pd.to_numeric(df["high_52w"], errors="coerce")
            df["high_date"] = pd.to_datetime(
                df["high_date"].astype(str).str.strip(), format="%d-%b-%Y", errors="coerce",
            )
            return df[["symbol", "series", "high_52w", "high_date"]], day

        day -= timedelta(days=1)

    return pd.DataFrame(columns=["symbol", "series", "high_52w", "high_date"]), None


def fetch_equity_master(session: requests.Session | None = None) -> pd.Series:
    """Company name per symbol for NSE-listed shares (ETFs and funds excluded)."""
    session = session or nse_session()
    response = session.get(NSE_EQUITY_MASTER_URL, timeout=NSE_TIMEOUT)
    response.raise_for_status()
    df = pd.read_csv(io.StringIO(response.text))
    df.columns = [str(c).strip() for c in df.columns]
    return df.set_index(df["SYMBOL"].astype(str).str.strip())["NAME OF COMPANY"].astype(str).str.strip()


def fetch_live_list(session: requests.Session | None = None) -> pd.DataFrame:
    """Stocks making a new 52-week high today (NSE live analysis API)."""
    session = session or nse_session()
    response = session.get(NSE_52W_HIGH_API, timeout=NSE_TIMEOUT)
    response.raise_for_status()

    df = pd.DataFrame(response.json().get("data", []))
    if df.empty:
        return pd.DataFrame(columns=["symbol", "series", "company_name", "high_52w", "high_date"])

    return pd.DataFrame({
        "symbol": df["symbol"].astype(str).str.strip(),
        "series": df["series"].astype(str).str.strip(),
        # NSE spells the field 'comapnyName'.
        "company_name": df.get("comapnyName", pd.Series("", index=df.index)).astype(str).str.strip(),
        "high_52w": pd.to_numeric(df.get("new52WHL"), errors="coerce"),
        "high_date": pd.Timestamp(date.today()),
    })


def build_universe(
    within_weeks: int,
    series: list[str],
    include_live: bool,
    equities_only: bool = True,
) -> tuple[pd.DataFrame, date | None, list[str]]:
    """Stocks whose 52-week high is within the last ``within_weeks`` weeks.

    ``equities_only`` drops ETFs and funds (symbols missing from the NSE
    equity master), e.g. liquid ETFs that make a new high every week.
    Returns the universe, the archive date used and any warnings.
    """
    warnings = []
    session = nse_session()

    try:
        master = fetch_equity_master(session=session)
    except Exception as exc:  # noqa: BLE001 - names and the ETF filter are optional
        master = None
        warnings.append(f"NSE equity master list failed, ETFs not filtered: {exc}")

    archive, archive_date = fetch_archive_list(session=session)
    if archive_date is None:
        warnings.append("Could not download the NSE 52-week high/low archive file.")
    cutoff = pd.Timestamp(date.today() - timedelta(weeks=within_weeks))
    archive = archive[archive["series"].isin(series) & (archive["high_date"] >= cutoff)]
    archive = archive.assign(company_name="", source="archive")

    live = pd.DataFrame()
    if include_live:
        try:
            live = fetch_live_list(session=session)
            live = live[live["series"].isin(series)].assign(source="live")
        except Exception as exc:  # noqa: BLE001 - the archive alone is still usable
            warnings.append(f"Live 52-week high list failed: {exc}")

    universe = pd.concat([live, archive], ignore_index=True)
    if universe.empty:
        return universe, archive_date, warnings

    # Keep live rows first (they carry company names), then fill the name in
    # for archive rows of the same symbol.
    names = live.set_index("symbol")["company_name"] if not live.empty else pd.Series(dtype=str)
    universe = universe.drop_duplicates("symbol", keep="first").reset_index(drop=True)
    universe["company_name"] = universe["symbol"].map(names).fillna(universe["company_name"])

    if master is not None:
        if equities_only:
            universe = universe[universe["symbol"].isin(master.index)].reset_index(drop=True)
        universe["company_name"] = universe["symbol"].map(master).fillna(universe["company_name"])
    universe["ticker"] = universe["symbol"] + EXCHANGE_SUFFIX
    universe["archive_date"] = archive_date.isoformat() if archive_date else None
    universe = universe.sort_values("high_date", ascending=False).reset_index(drop=True)

    return (
        universe[["symbol", "ticker", "series", "company_name", "high_52w",
                  "high_date", "source", "archive_date"]],
        archive_date,
        warnings,
    )


# =========================================================
# Price download
# =========================================================

def _frames_by_ticker(data: pd.DataFrame, tickers: list[str]) -> dict[str, pd.DataFrame]:
    """Split a yf.download result into one OHLCV frame per ticker."""
    if data is None or data.empty:
        return {}
    if not isinstance(data.columns, pd.MultiIndex):
        return {tickers[0]: data}
    level = 0 if set(tickers) & set(data.columns.get_level_values(0)) else 1
    return {
        ticker: data.xs(ticker, axis=1, level=level)
        for ticker in tickers
        if ticker in data.columns.get_level_values(level)
    }


def _rows(ticker: str, frame: pd.DataFrame) -> list[tuple]:
    frame = frame.dropna(subset=["Close"])
    return [
        (
            ticker,
            # Same text layout as the 25-year DB.
            f"{ts:%Y-%m-%d} 00:00:00+05:30",
            float(row.Open), float(row.High), float(row.Low), float(row.Close),
            int(row.Volume) if pd.notna(row.Volume) else 0,
        )
        for ts, row in frame.iterrows()
    ]


def download_prices(
    tickers: list[str],
    full_refresh: bool = False,
    db_path: Path = DB_52W_PATH,
    progress=None,
) -> dict:
    """Download daily history into the DB.

    Tickers without stored rows (or all, on ``full_refresh``) get their full
    history; the rest are topped up from a few days before their last bar.
    ``progress(done, total, message)`` is called after every chunk.
    """
    status = price_status(tickers, db_path)
    if full_refresh:
        status["last_date"] = pd.NaT

    new = status.loc[status["last_date"].isna(), "ticker"].tolist()
    existing = status.dropna(subset=["last_date"]).sort_values("last_date")

    jobs = [(chunk, {"period": "max"}) for chunk in _chunks(new)]
    for chunk in _chunks(existing["ticker"].tolist()):
        start = existing.loc[existing["ticker"].isin(chunk), "last_date"].min()
        jobs.append((chunk, {"start": (start - timedelta(days=INCREMENTAL_OVERLAP_DAYS)).date().isoformat()}))

    summary = {"tickers": len(tickers), "rows": 0, "updated": 0, "failed": []}
    total = sum(len(chunk) for chunk, _ in jobs)
    done = 0

    for chunk, window in jobs:
        try:
            data = yf.download(
                chunk, interval="1d", auto_adjust=True, group_by="ticker",
                threads=True, progress=False, **window,
            )
            frames = _frames_by_ticker(data, chunk)
        except Exception:  # noqa: BLE001 - one bad chunk must not stop the rest
            frames = {}

        rows = []
        for ticker in chunk:
            frame = frames.get(ticker)
            ticker_rows = _rows(ticker, frame) if frame is not None else []
            if ticker_rows:
                rows.extend(ticker_rows)
                summary["updated"] += 1
            else:
                summary["failed"].append(ticker)

        if rows:
            with connect(db_path) as conn:
                conn.executemany(
                    "INSERT OR REPLACE INTO historical_prices "
                    "(ticker, datetime, open, high, low, close, volume) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    rows,
                )
            summary["rows"] += len(rows)

        done += len(chunk)
        if progress:
            progress(done, total, f"{done}/{total} tickers downloaded")

    return summary


def _chunks(items: list[str]) -> list[list[str]]:
    return [items[i: i + DOWNLOAD_CHUNK_SIZE] for i in range(0, len(items), DOWNLOAD_CHUNK_SIZE)]
