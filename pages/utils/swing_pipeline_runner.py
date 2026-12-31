"""Background runner for the swing project's data pipeline.

Started by pages/utils/swing_pipeline.py with the swing project's own Python
(its venv) and the swing project folder as the working directory, so it must
not import anything from Trading_platform.

Same work as the 'Run Pipeline' page of swing_trading_stragey_no11/streamlit_app.py:
create_tables() then update_ticker_data() for every ticker. Progress is written
to a JSON status file after each ticker so the Streamlit page can show it.

Usage: python swing_pipeline_runner.py <swing_project_dir> <tickers.xlsx> <status.json>
"""

import json
import os
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path


REPLACE_ATTEMPTS = 10
REPLACE_WAIT_SECONDS = 0.1


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def write_status(path: Path, status: dict) -> None:
    status["updated_at"] = now()
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(status, indent=1), encoding="utf-8")
    for attempt in range(1, REPLACE_ATTEMPTS + 1):
        try:
            os.replace(tmp, path)  # atomic, so the page never reads half a file
            return
        except PermissionError:  # Windows refuses while the page is reading the file
            if attempt == REPLACE_ATTEMPTS:
                raise
            time.sleep(REPLACE_WAIT_SECONDS)


def initial_status(pid: int, tickers_excel: Path) -> dict:
    return {
        "state": "starting", "pid": pid, "started_at": now(), "finished_at": None,
        "tickers_excel": str(tickers_excel), "total": 0, "done": 0, "current": None,
        "ok": 0, "failed": [], "error": None,
    }


def main() -> None:
    swing_dir, tickers_excel, status_path = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])

    os.chdir(swing_dir)
    sys.path.insert(0, str(swing_dir))

    status = initial_status(os.getpid(), tickers_excel)
    write_status(status_path, status)

    try:
        import numba_shim  # noqa: F401 - must come before the app imports
        import pandas as pd
        from app.database.schema import create_tables
        from app.ingestion.updater import update_ticker_data

        create_tables()
        tickers = [str(t).strip() for t in pd.read_excel(tickers_excel)["Ticker"].dropna()]

        status.update(state="running", total=len(tickers))
        write_status(status_path, status)

        for i, ticker in enumerate(tickers):
            status["current"] = ticker
            write_status(status_path, status)
            try:
                update_ticker_data(ticker)
                status["ok"] += 1
            except Exception as exc:  # noqa: BLE001 - one ticker must not stop the run
                status["failed"].append({"ticker": ticker, "error": str(exc)[:300]})
            status["done"] = i + 1

        status.update(state="finished", current=None, finished_at=now())
    except Exception as exc:  # noqa: BLE001 - report the crash to the page
        status.update(
            state="failed", finished_at=now(),
            error=f"{exc}\n{traceback.format_exc()[-1500:]}",
        )
    write_status(status_path, status)


if __name__ == "__main__":
    main()
