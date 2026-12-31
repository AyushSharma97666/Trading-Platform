"""Page 18: reading the forecasting database, following a background run, and the page itself."""

import json
import sqlite3
import sys
import time
from datetime import date
from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import config
from pages.utils import forecast_runner, result_prediction_charts, result_predictions

PAGE = str(PROJECT_ROOT / "pages" / "18_Result_Predictions.py")
# The forecasting project's own schema, so these tests notice when it changes.
MIGRATIONS = config.FORECASTING_DIR / "forecasting" / "storage" / "migrations_all_stocks"
QUARTER = "2026-12-31"
START_TIMEOUT_SECONDS = 20


def add_prediction(connection: sqlite3.Connection, symbol: str, metric: str, forecast: float, sd: float | None) -> None:
    connection.execute("INSERT OR IGNORE INTO companies VALUES (?, 'unclassified', 'x', 'x')", (symbol,))
    connection.execute(
        "INSERT INTO predictions VALUES (?, ?, ?, 'M1', '2026-12-27T07:00:00+00:00', '2026-09-30', "
        "1, 1, 1, 1000, ?, '[]', ?, ?)",
        (symbol, QUARTER, metric, forecast, None if sd is None else sd / 10, sd),
    )


def add_result(
    connection: sqlite3.Connection, symbol: str, actual: float, side: str, sds: float | None, band: int | None, day: str
) -> None:
    connection.execute(
        "INSERT INTO prediction_results VALUES (?, ?, 'sales', 'M1', 1, ?, 'consolidated', ?, ?, ?, ?, ?, ?, NULL)",
        (symbol, QUARTER, day, actual, side, actual - 100, actual - 100, sds, band),
    )


@pytest.fixture
def database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> sqlite3.Connection:
    """An empty all-stocks database; every path the page writes to or reads from is under tmp_path."""
    path = tmp_path / "all_stocks.db"
    connection = sqlite3.connect(path)
    for script in sorted(MIGRATIONS.glob("*.sql")):
        connection.executescript(script.read_text(encoding="utf-8"))
    monkeypatch.setattr(config, "FORECAST_DB_PATH", path)
    monkeypatch.setattr(config, "FORECAST_RESULTS_DIR", tmp_path)
    monkeypatch.setattr(config, "FORECAST_PREDICTIONS_DIR", tmp_path)
    monkeypatch.setattr(config, "FORECASTING_DIR", tmp_path)
    monkeypatch.setattr(config, "FORECASTING_PYTHON", Path(sys.executable))
    monkeypatch.setattr(config, "LOGS_DIR", tmp_path)
    monkeypatch.setattr(config, "FORECAST_STATUS_JSON", tmp_path / "status.json")
    monkeypatch.setattr(config, "FORECAST_RUN_LOG", tmp_path / "run.log")
    monkeypatch.setattr(config, "FORECAST_TYPED_SYMBOLS_CSV", tmp_path / "typed.csv")
    yield connection
    connection.close()


@pytest.fixture
def with_results(database: sqlite3.Connection) -> sqlite3.Connection:
    with database:
        for symbol, sd in (("AAA", 10.0), ("BBB", 10.0), ("CCC", None)):
            add_prediction(database, symbol, "sales", 100.0, sd)
        add_prediction(database, "AAA", "net_profit", 20.0, 2.0)
        database.execute(
            "INSERT INTO result_checks VALUES (1, '2027-01-15', 'x', '2027-01-15T04:00:00+00:00', 3, 3, 3, 0)"
        )
        add_result(database, "AAA", 105.0, "above", 0.5, 1, "2027-01-14")
        add_result(database, "BBB", 60.0, "below", -4.0, 4, "2027-01-15")
        add_result(database, "CCC", 90.0, "below", None, None, "2027-01-15")
        database.execute("INSERT INTO prediction_gaps VALUES ('BBB', 'net_profit', NULL, 'loss last year', 'x')")
    return database


def test_load_separates_results_from_waiting_predictions(with_results: sqlite3.Connection) -> None:
    data = result_predictions.load(config.FORECAST_DB_PATH)
    assert data.results["symbol"].tolist() == ["BBB", "CCC", "AAA"]  # latest day first
    assert data.results["range"].tolist() == ["Outside 3 SD", "No range", "Within 1 SD"]
    assert data.waiting[["symbol", "metric"]].values.tolist() == [["AAA", "net_profit"]]
    assert data.gaps["reason"].tolist() == ["loss last year"]


def test_load_cannot_write_and_a_missing_file_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(sqlite3.Error):
        result_predictions.load(tmp_path / "none.db")
    assert not (tmp_path / "none.db").exists()


def test_summary_by_date_counts_sides_and_ranges(with_results: sqlite3.Connection) -> None:
    summary = result_predictions.summary_by_date(result_predictions.load(config.FORECAST_DB_PATH).results)
    latest = summary.iloc[0]
    assert latest["Seen on"] == pd.Timestamp("2027-01-15")
    assert latest[["Stocks", "Above", "Below", "Outside 3 SD", "No range", "Within 1 SD"]].tolist() == [2, 0, 2, 1, 1, 0]


def test_filters_and_range_text(with_results: sqlite3.Connection) -> None:
    results = result_predictions.load(config.FORECAST_DB_PATH).results
    assert result_predictions.filter_rows(results, "net_profit", []).empty
    assert result_predictions.filter_rows(results, None, ["AAA"])["symbol"].tolist() == ["AAA"]
    limits = result_predictions.range_limits(results)
    assert limits["2 SD range"].tolist() == ["80 – 120", "", "80 – 120"]


def test_distance_chart_gives_each_side_its_own_marker(with_results: sqlite3.Connection) -> None:
    ranged = result_predictions.load(config.FORECAST_DB_PATH).results.dropna(subset=["sd_distance"])
    figure = result_prediction_charts.distance_chart(ranged, result_prediction_charts.LIGHT_COLORS)
    assert [(trace.name, trace.marker.symbol) for trace in figure.data] == [
        ("Above prediction", "triangle-up"),
        ("Below prediction", "triangle-down"),
    ]
    assert figure.layout.xaxis.range[1] > 4.0


def open_page() -> AppTest:
    page = AppTest.from_file(PAGE, default_timeout=60).run()
    assert not page.exception
    return page


def test_page_opens_on_the_latest_day_and_can_show_all_dates(with_results: sqlite3.Connection) -> None:
    page = open_page()
    tiles = {tile.label: tile.value for tile in page.metric}
    assert tiles["Results compared"] == "3"
    assert tiles["Above / below prediction"] == "1 / 2"
    assert tiles["Within 1 SD"] == "50%"
    picker = next(box for box in page.selectbox if box.label == "Results seen on")
    assert picker.value == date(2027, 1, 15)
    picker.set_value("All dates").run()
    assert not page.exception
    assert any("Day by day" in text.value for text in page.markdown)


def test_page_explains_when_there_is_nothing_to_compare(database: sqlite3.Connection) -> None:
    assert any("No predictions yet" in box.value for box in open_page().info)
    with database:
        add_prediction(database, "AAA", "sales", 100.0, 10.0)
    assert any("ends on 31 Dec 2026" in box.value for box in open_page().info)


def fake_project(folder: Path, body: str) -> None:
    package = folder / "forecasting" / "cli"
    package.mkdir(parents=True)
    for init in (folder / "forecasting" / "__init__.py", package / "__init__.py"):
        init.write_text("", encoding="utf-8")
    (package / "all_stocks.py").write_text(body, encoding="utf-8")


def wait_until_done() -> forecast_runner.RunState:
    deadline = time.monotonic() + START_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        state = forecast_runner.read_state()
        if state is not None and state.outcome != "running":
            return state
        time.sleep(0.1)
    raise AssertionError("the run did not end")


@pytest.mark.parametrize(
    ("last_line", "outcome"),
    [
        ("2026-12-27 10:00:00,000 INFO forecasting.cli: Excel: a.xlsx", "finished"),
        ("2026-12-27 10:00:00,000 ERROR forecasting.cli: Screener is down", "failed"),
        ("2026-12-27 10:00:00,000 INFO forecasting.services.fetcher: [3/8] TCS standalone", "stopped"),
    ],
)
def test_runner_reports_how_a_run_ended(
    database: sqlite3.Connection, tmp_path: Path, last_line: str, outcome: str
) -> None:
    fake_project(tmp_path, f"import sys\nprint(sys.argv[1:])\nprint({last_line!r})\n")
    forecast_runner.start("predict", tmp_path / "list.csv")
    state = wait_until_done()
    assert state.outcome == outcome
    assert state.message == last_line.split(": ", 1)[1]
    assert str(["predict", "--symbols", str(tmp_path / "list.csv")]) in forecast_runner.log_tail()


def test_progress_is_read_from_the_log() -> None:
    assert forecast_runner._progress("predict", ["x: Stocks 21-40 of 100", "y: [3/40] TCS"]) == 0.2
    assert forecast_runner._progress("check", ["y: [5/8] TCS"]) == 0.5
    assert forecast_runner._progress("check", []) == 0.0


def test_a_reused_pid_is_not_mistaken_for_our_run(database: sqlite3.Connection) -> None:
    run = {"command": "check", "pid": 4, "process_started": 1.0, "started_at": "2026-12-27T10:00:00"}
    config.FORECAST_STATUS_JSON.write_text(json.dumps(run), encoding="utf-8")
    config.FORECAST_RUN_LOG.write_text("", encoding="utf-8")
    state = forecast_runner.read_state()
    assert state is not None and state.outcome == "stopped"
