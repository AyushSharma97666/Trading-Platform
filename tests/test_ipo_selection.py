"""Page 5: selecting IPOs by issue end year and month, and generating charts for that selection."""

import json
import sys
from pathlib import Path

import pandas as pd
import pytest
import yfinance as yf
from streamlit.testing.v1 import AppTest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import config
from pages.utils.ipo_selection import describe_selection, filter_by_issue_end, issue_end_years

PAGE = str(PROJECT_ROOT / "pages" / "5_IPO_Stocks_charts.py")
ISSUE_ENDS = {
    "DEC26": "2026-12-24", "NOV26": "2026-11-10", "DEC25": "2025-12-05", "JAN25": "2025-01-15",
}
PAGE_TIMEOUT_SECONDS = 60


@pytest.fixture
def ipos() -> pd.DataFrame:
    return pd.DataFrame({
        "Symbol": [*ISSUE_ENDS, "NODATE"],
        "Issue End": pd.to_datetime([*ISSUE_ENDS.values(), None]),
    })


@pytest.mark.parametrize(("years", "months", "expected"), [
    ([2026], [], ["DEC26", "NOV26"]),
    ([2025, 2026], [], ["DEC26", "NOV26", "DEC25", "JAN25"]),
    ([], [12], ["DEC26", "DEC25"]),
    ([], [1, 11], ["NOV26", "JAN25"]),
    ([2026], [12], ["DEC26"]),
    ([2025, 2026], [11, 12], ["DEC26", "NOV26", "DEC25"]),
    ([2026], [1], []),
])
def test_filter_by_issue_end(ipos: pd.DataFrame, years: list[int], months: list[int], expected: list[str]) -> None:
    assert filter_by_issue_end(ipos, years, months)["Symbol"].tolist() == expected


def test_years_are_newest_first(ipos: pd.DataFrame) -> None:
    assert issue_end_years(ipos) == [2026, 2025]


@pytest.mark.parametrize(("years", "months", "expected"), [
    ([2026], [12, 11], "Nov, Dec 2026"),
    ([2026, 2025], [], "2025, 2026"),
    ([], [12], "Dec (all years)"),
    ([], [], "all dates"),
])
def test_describe_selection(years: list[int], months: list[int], expected: str) -> None:
    assert describe_selection(years, months) == expected


@pytest.fixture
def downloads(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Point the page at temporary files and a fake Yahoo; returns the symbols it downloads."""
    excel = tmp_path / "ipos.xlsx"
    pd.DataFrame({
        "COMPANY NAME": [f"{name} Limited" for name in ISSUE_ENDS],
        "ISSUE PRICE": 100,
        "ISSUE END DATE": pd.to_datetime(list(ISSUE_ENDS.values())),
        "DATE OF LISTING": "-",
        "Symbol Yahoo": [f"{name}.NS" for name in ISSUE_ENDS],
    }).to_excel(excel, index=False)
    monkeypatch.setattr(config, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(config, "IPO_SYMBOLS_EXCEL", excel)
    monkeypatch.setattr(config, "IPO_CHARTS_DIR", tmp_path / "charts")
    requested: list[str] = []

    class FakeTicker:
        def __init__(self, symbol: str) -> None:
            self.symbol = symbol

        def history(self, period: str) -> pd.DataFrame:
            requested.append(self.symbol)
            if self.symbol == "JAN25.NS":
                return pd.DataFrame()
            dates = pd.date_range("2026-12-01", periods=5, tz="Asia/Kolkata")
            return pd.DataFrame(
                {"Open": 100.0, "High": 112.0, "Low": 98.0, "Close": 110.0, "Volume": 1000}, index=dates,
            )

    monkeypatch.setattr(yf, "Ticker", FakeTicker)
    return requested


def open_page() -> AppTest:
    page = AppTest.from_file(PAGE, default_timeout=PAGE_TIMEOUT_SECONDS).run()
    assert not page.exception
    return page


def generate(page: AppTest) -> AppTest:
    button = next(b for b in page.button if "Generate charts" in b.label)
    button.click().run()
    assert not page.exception
    return page


def shown_symbols(page: AppTest) -> set[str]:
    return set(page.dataframe[0].value["Symbol"])


def test_page_asks_for_a_selection_first(downloads: list[str]) -> None:
    page = open_page()
    assert "Select at least one year or month" in page.info[0].value
    assert not page.button
    assert downloads == []


def test_generates_and_shows_only_the_selected_ipos(downloads: list[str]) -> None:
    page = open_page()
    page.multiselect(key="ipo_years").set_value([2025, 2026])
    page.multiselect(key="ipo_months").set_value([12]).run()
    assert downloads == []

    generate(page)
    assert downloads == ["DEC26.NS", "DEC25.NS"]
    assert shown_symbols(page) == {"DEC26.NS", "DEC25.NS"}

    page.multiselect(key="ipo_years").set_value([2026]).run()
    assert shown_symbols(page) == {"DEC26.NS"}


def test_selection_without_ipos_shows_a_warning(downloads: list[str]) -> None:
    page = open_page()
    page.multiselect(key="ipo_years").set_value([2026])
    page.multiselect(key="ipo_months").set_value([3]).run()
    assert "No IPO issue ended in Mar 2026" in page.warning[0].value


def test_run_without_any_prices_leaves_no_old_prices(downloads: list[str]) -> None:
    page = open_page()
    page.multiselect(key="ipo_years").set_value([2026]).run()
    generate(page)
    assert (config.IPO_CHARTS_DIR / "prices.csv").exists()

    page.multiselect(key="ipo_years").set_value([2025])
    page.multiselect(key="ipo_months").set_value([1]).run()
    generate(page)
    assert not (config.IPO_CHARTS_DIR / "prices.csv").exists()
    assert json.loads((config.IPO_CHARTS_DIR / "meta.json").read_text(encoding="utf-8"))["failed"] == ["JAN25.NS"]
