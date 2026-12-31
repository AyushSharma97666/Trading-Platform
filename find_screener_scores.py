"""Look up Screener symbols for company names in an Excel file and add their scores.

Each name in the 'Stock' column is searched on Screener.in to find its symbol
(an NSE symbol, or the BSE code for BSE-only companies). The symbol is then
scored with the same 7-point fundamentals scorecard as pages/7_Stock_Analysics.py
(stock_utils.build_scorecard, stored through screener_db), and the results are
written back to the same Excel file next to the original names.

Run from the Trading_platform folder:

    python find_screener_scores.py
    python find_screener_scores.py path/to/other.xlsx --max-age-days 1
"""

import argparse
import logging
import re
import time
from dataclasses import dataclass
from pathlib import Path

import pandas as pd
import requests

import pages.utils.screener_db as screener_db
import pages.utils.stock_utils as stock_utils

logger = logging.getLogger(__name__)

DEFAULT_EXCEL_PATH = Path(__file__).parent / "stocks_finding_screener_score.xlsx"
NAME_COLUMN = "Stock"

SCREENER_SEARCH_URL = "https://www.screener.in/api/company/search/"
SEARCH_DELAY_SECONDS = 0.5

# Words that differ between sources without changing which company is meant.
IGNORED_NAME_WORDS = {"ltd", "limited", "the"}


@dataclass(frozen=True)
class SymbolMatch:
    symbol: str
    screener_name: str


def normalize_company_name(name: str) -> str:
    """Lowercase, drop punctuation and suffixes like 'Ltd.' so names compare fairly."""
    without_apostrophes = re.sub(r"['’]", "", name.lower())
    words = re.sub(r"[^a-z0-9& ]", " ", without_apostrophes).split()
    words = ["&" if word == "and" else word for word in words]
    return " ".join(word for word in words if word not in IGNORED_NAME_WORDS)


def search_query(name: str) -> str:
    """The company name without the 'Ltd.' suffix, which only adds search noise."""
    return re.sub(r"\s+(ltd\.?|limited)$", "", name.strip(), flags=re.IGNORECASE)


def cleaned_query(name: str) -> str:
    """Search text in the form Screener's index uses: 'Dr. Reddy's' -> 'Dr Reddys'."""
    query = re.sub(r"['’.]", "", search_query(name))
    query = re.sub(r"^the\s+", "", query, flags=re.IGNORECASE)
    query = re.sub(r"\band\b", "&", query, flags=re.IGNORECASE)
    query = re.sub(r"(?<=[a-zA-Z])(?=\d)|(?<=\d)(?=[a-zA-Z])", " ", query)
    return " ".join(query.replace("-", " ").split())


def candidate_queries(name: str) -> list[str]:
    """Queries to try in order, from the exact name to a short prefix."""
    cleaned = cleaned_query(name)
    short_prefix = " ".join(cleaned.split()[:2])
    return list(dict.fromkeys([search_query(name), cleaned, short_prefix]))


class ScreenerSymbolSearch:
    """Thin wrapper over Screener's company search API."""

    def __init__(self, *, session: requests.Session) -> None:
        self.session = session

    def find(self, company_name: str) -> SymbolMatch | None:
        """Top company result for the first query that finds one, else None."""
        for query in candidate_queries(company_name):
            match = self._search(query)
            if match:
                return match
        return None

    def _search(self, query: str) -> SymbolMatch | None:
        response = self.session.get(
            SCREENER_SEARCH_URL,
            params={"q": query, "v": 3, "fts": 1},
            timeout=stock_utils.SCREENER_TIMEOUT,
        )
        response.raise_for_status()
        for result in response.json():
            # The trailing "Search everywhere" entry has no id and no company URL.
            symbol = stock_utils.symbol_from_company_url(result.get("url"))
            if result.get("id") is not None and symbol:
                return SymbolMatch(symbol=symbol, screener_name=result["name"])
        return None


def find_symbols(names: list[str], searcher: ScreenerSymbolSearch) -> pd.DataFrame:
    """One row per name: Symbol, Screener name and whether the names agree."""
    rows = []
    for i, name in enumerate(names, start=1):
        logger.info("[%s/%s] Searching %s", i, len(names), name)
        try:
            match = searcher.find(name)
        except (requests.RequestException, ValueError) as exc:
            logger.warning("Search failed for %s: %s", name, exc)
            match = None
        rows.append({
            NAME_COLUMN: name,
            "Symbol": match.symbol if match else None,
            "Screener name": match.screener_name if match else None,
            "Name match": (
                "Not found" if match is None
                else "Exact" if normalize_company_name(match.screener_name) == normalize_company_name(name)
                else "Check"
            ),
        })
        time.sleep(SEARCH_DELAY_SECONDS)
    return pd.DataFrame(rows)


def add_scores(symbols_df: pd.DataFrame, max_age_days: float) -> pd.DataFrame:
    """Refresh missing or stale symbols from Screener, then attach stored scores."""
    symbols = symbols_df["Symbol"].dropna().tolist()
    counts = screener_db.refresh_symbols(
        symbols,
        max_age_days,
        progress=lambda done, total, message: logger.info(message),
    )
    logger.info("Screener refresh: %s", counts)

    scores = screener_db.load_scores(symbols).drop(columns=["status", "computed_at"])
    scores = scores.rename(columns={"symbol": "Symbol", "fetched_at": "Fetched at"})
    merged = symbols_df.merge(scores, on="Symbol", how="left")
    merged["Score"] = merged["Score"].fillna("N/A")
    return merged


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("excel_path", nargs="?", type=Path, default=DEFAULT_EXCEL_PATH)
    parser.add_argument(
        "--max-age-days", type=float, default=screener_db.DEFAULT_MAX_AGE_DAYS,
        help="Reuse stored scores newer than this; older ones are fetched again.",
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    names = pd.read_excel(args.excel_path)[NAME_COLUMN].dropna().astype(str).str.strip().tolist()
    searcher = ScreenerSymbolSearch(session=stock_utils.get_session())
    result = add_scores(find_symbols(names, searcher), args.max_age_days)

    result.to_excel(args.excel_path, index=False)
    logger.info("Saved %s rows to %s", len(result), args.excel_path)


if __name__ == "__main__":
    main()
