"""Start, watch and stop the swing project's data pipeline from this app.

The pipeline runs as a separate background process (swing_pipeline_runner.py)
with the swing project's venv, so it keeps going while you use other pages
and its dependencies never mix with this app's. Progress is shared through
config.SWING_PIPELINE_STATUS_JSON.
"""

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pandas as pd
import psutil

import config
from pages.utils.swing_pipeline_runner import initial_status, write_status


SWING_DIR = config.SWING_PROJECT_DIR
STATUS_FILE = config.SWING_PIPELINE_STATUS_JSON
RUNNER = Path(__file__).with_name("swing_pipeline_runner.py")
RUN_LOG = config.LOGS_DIR / "swing_pipeline_run.log"

# The DB the pipeline writes (stock_market_25_Years.db).
DB_PATH = config.DB_25Y_PATH


def python_executable() -> Path:
    """The swing venv's Python, or this one when the venv is missing."""
    return config.SWING_PYTHON if config.SWING_PYTHON.exists() else Path(sys.executable)


def read_status() -> dict | None:
    try:
        return json.loads(STATUS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def is_running(status: dict | None) -> bool:
    """True while the runner process of this status is alive."""
    if not status or status.get("state") not in ("starting", "running"):
        return False
    try:
        proc = psutil.Process(status["pid"])
        return proc.is_running() and proc.status() != psutil.STATUS_ZOMBIE
    except (psutil.Error, KeyError, TypeError):
        return False


def start(tickers_excel: Path) -> None:
    """Launch the runner detached, so it survives Streamlit reruns."""
    config.LOGS_DIR.mkdir(parents=True, exist_ok=True)
    flags = 0
    if sys.platform == "win32":
        flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    with RUN_LOG.open("w", encoding="utf-8") as log:
        process = subprocess.Popen(
            [str(python_executable()), "-u", str(RUNNER), str(SWING_DIR), str(tickers_excel), str(STATUS_FILE)],
            cwd=SWING_DIR,
            # Plain loguru output in the run log (no colour codes).
            env={**os.environ, "NO_COLOR": "1"},
            stdout=log,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            creationflags=flags,
        )
    # Shown at once; the runner replaces it with its own status when it is up.
    write_status(STATUS_FILE, initial_status(process.pid, tickers_excel))


def stop(status: dict) -> None:
    """Kill the runner (and anything it started) and mark the run as stopped."""
    try:
        proc = psutil.Process(status["pid"])
        for child in proc.children(recursive=True):
            child.kill()
        proc.kill()
    except (psutil.Error, KeyError, TypeError):
        pass
    status = read_status() or status
    status.update(state="stopped", current=None, finished_at=pd.Timestamp.now().isoformat(timespec="seconds"))
    write_status(STATUS_FILE, status)


def ticker_files() -> dict[str, Path]:
    """Ticker Excels with a 'Ticker' column (Yahoo symbols): the swing list first."""
    files = {}
    candidates = [config.SWING_TICKERS_EXCEL, *sorted(config.TICKERS_DIR.glob("*.xlsx"))]
    for path in candidates:
        if not path.exists() or path.name.startswith("~$"):
            continue
        try:
            if "Ticker" in pd.read_excel(path, nrows=0).columns:
                files[path] = len(pd.read_excel(path, usecols=["Ticker"]).dropna())
        except (OSError, ValueError):
            continue
    return files


def db_summary() -> dict:
    """Tickers in the 25-year DB and the latest date most of them have."""
    if not DB_PATH.exists():
        return {"tickers": 0, "latest": None, "size_mb": 0}
    conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=5)
    try:
        tickers = conn.execute("SELECT COUNT(*) FROM stocks").fetchone()[0]
        # The most common last date: one ticker updated alone must not hide that the rest are old.
        row = conn.execute(
            "SELECT latest FROM (SELECT (SELECT MAX(datetime) FROM historical_prices h "
            "WHERE h.ticker = s.ticker) AS latest FROM stocks s) "
            "WHERE latest IS NOT NULL GROUP BY latest ORDER BY COUNT(*) DESC, latest DESC LIMIT 1"
        ).fetchone()
        latest = row[0] if row else None
    except sqlite3.Error:
        tickers, latest = 0, None
    finally:
        conn.close()
    return {
        "tickers": tickers,
        "latest": pd.Timestamp(latest[:10]) if latest else None,
        "size_mb": DB_PATH.stat().st_size / 1e6,
    }
