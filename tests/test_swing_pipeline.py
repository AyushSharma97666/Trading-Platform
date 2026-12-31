"""Page 17: starting the pipeline, its status file and the database summary."""

import sqlite3
import sys
from pathlib import Path

import pandas as pd
import psutil
import pytest
from streamlit.testing.v1 import AppTest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import config
from pages.utils import swing_pipeline, swing_pipeline_runner

PAGE = str(PROJECT_ROOT / "pages" / "17_Swing_Data_Pipeline.py")


@pytest.fixture
def pipeline_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Keep the real status file, log and database out of the tests."""
    monkeypatch.setattr(config, "LOGS_DIR", tmp_path)
    monkeypatch.setattr(swing_pipeline, "STATUS_FILE", tmp_path / "status.json")
    monkeypatch.setattr(swing_pipeline, "RUN_LOG", tmp_path / "run.log")
    monkeypatch.setattr(swing_pipeline, "DB_PATH", tmp_path / "prices.db")
    return tmp_path


def test_started_run_is_visible_at_once(pipeline_files: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sleeper = pipeline_files / "sleeper.py"
    sleeper.write_text("import time; time.sleep(60)", encoding="utf-8")
    monkeypatch.setattr(swing_pipeline, "RUNNER", sleeper)
    monkeypatch.setattr(swing_pipeline, "SWING_DIR", pipeline_files)
    monkeypatch.setattr(config, "SWING_PYTHON", Path(sys.executable))

    swing_pipeline.start(pipeline_files / "tickers.xlsx")
    status = swing_pipeline.read_status()
    try:
        assert swing_pipeline.is_running(status)
        page = AppTest.from_file(PAGE, default_timeout=60).run()
        assert not page.exception
        assert [button.label for button in page.button] == ["⏹️ Stop pipeline"]
    finally:
        process = psutil.Process(status["pid"])
        swing_pipeline.stop(status)
        process.wait(timeout=10)
    assert swing_pipeline.read_status()["state"] == "stopped"


def test_database_date_is_the_one_most_tickers_have(pipeline_files: Path) -> None:
    connection = sqlite3.connect(swing_pipeline.DB_PATH)
    connection.execute("CREATE TABLE stocks (ticker TEXT)")
    connection.execute("CREATE TABLE historical_prices (ticker TEXT, datetime TEXT)")
    latest = {"A.NS": "2026-10-30", "B.NS": "2026-10-30", "ALONE.NS": "2026-11-04"}
    connection.executemany("INSERT INTO stocks VALUES (?)", [(t,) for t in [*latest, "EMPTY.NS"]])
    connection.executemany("INSERT INTO historical_prices VALUES (?, ?)", latest.items())
    connection.commit()
    connection.close()

    summary = swing_pipeline.db_summary()
    assert summary["tickers"] == 4
    assert summary["latest"] == pd.Timestamp("2026-10-30")


def test_status_write_retries_while_the_file_is_being_read(
    pipeline_files: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    real_replace = swing_pipeline_runner.os.replace
    attempts: list[int] = []

    def busy_twice(source: Path, target: Path) -> None:
        attempts.append(1)
        if len(attempts) < 3:
            raise PermissionError("file in use")
        real_replace(source, target)

    monkeypatch.setattr(swing_pipeline_runner.os, "replace", busy_twice)
    monkeypatch.setattr(swing_pipeline_runner, "REPLACE_WAIT_SECONDS", 0)
    swing_pipeline_runner.write_status(swing_pipeline.STATUS_FILE, {"state": "running"})
    assert len(attempts) == 3
    assert swing_pipeline.read_status()["state"] == "running"
