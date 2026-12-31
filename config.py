"""File and folder locations for the whole Trading platform.

Every path is built from PROJECT_ROOT (the folder holding this file), so the
app works from any working directory and on any machine. To move a folder,
change it here only.

Usage:
    import config
    config.IPO_CHARTS_DIR
"""

from pathlib import Path

# =========================================================
# Roots
# =========================================================

# ...\Agent_on_finance_1\Trading_platform
PROJECT_ROOT = Path(__file__).resolve().parent

# ...\Agent_on_finance_1 (holds the sibling swing-trading project)
WORKSPACE_ROOT = PROJECT_ROOT.parent


# =========================================================
# Top-level folders
# =========================================================

CHARTS_DIR = PROJECT_ROOT / "charts"
DATA_DIR = PROJECT_ROOT / "Data"
DATABASE_DIR = PROJECT_ROOT / "Database"
TICKERS_DIR = PROJECT_ROOT / "Tickers"
LOGS_DIR = PROJECT_ROOT / "logs"


# =========================================================
# Charts (every generated image lives under CHARTS_DIR)
# =========================================================

TOP5_CHARTS_DIR = CHARTS_DIR / "Top5Stocks"  # page 4
IPO_CHARTS_DIR = CHARTS_DIR / "latest_ipo_stocks_charts"  # page 5
SECTOR_INDICES_CHARTS_DIR = CHARTS_DIR / "6_Sector_Indices"  # page 6
TOP_MOVERS_CHARTS_DIR = CHARTS_DIR / "Top_movers"  # page 9
STOCK_GALLERY_CHARTS_DIR = CHARTS_DIR / "12_Nifty_500_Stocks_charts"  # page 15
LAST_WEEK_CHARTS_DIR = CHARTS_DIR / "Last_week_stocks"  # last_week_data.py
FUND_FLOW_CHARTS_DIR = CHARTS_DIR / "Fund_Flow"  # page 3


# =========================================================
# Tickers (input symbol lists)
# =========================================================

NIFTY_500_TICKERS_EXCEL = TICKERS_DIR / "Tickers_nifty_500.xlsx"
IPO_SYMBOLS_EXCEL = TICKERS_DIR / "ipo_symbols_till_28_Dec_2026.xlsx"


# =========================================================
# Database (Excel ledgers)
# =========================================================

ORDER_TRANSACTION_EXCEL = DATABASE_DIR / "Order_traction.xlsx"
DASHBOARD_EXCEL = DATABASE_DIR / "Dashboard.xlsx"
FINANCIAL_STATEMENT_EXCEL = DATABASE_DIR / "Financial_statment.xlsx"

# Screener.in financials + precomputed fundamentals scores (pages 4, 7, 16)
SCREENER_DB_PATH = DATABASE_DIR / "screener_fundamentals.db"

FUND_STATEMENT_CHART = FUND_FLOW_CHARTS_DIR / "Fund_Statement_Chart.png"


# =========================================================
# Data (fundamentals and results)
# =========================================================

FINANCIAL_SUMMARY_JSON = DATA_DIR / "stocks_financial_summary.json"
QUARTERLY_HISTORY_JSON = DATA_DIR / "stocks_quarterly_history.json"
QUARTERLY_EXPORTS_DIR = DATA_DIR / "quarterly_range_exports"


# =========================================================
# Movers output
# =========================================================

LAST_WEEK_HIST_DIR = PROJECT_ROOT / "LAst_week_stocks_hist"  # last_week_data.py
TOP_MOVERS_OUTPUT_DIR = PROJECT_ROOT / "Top_movers_output"  # page 9


# =========================================================
# Swing-trading price databases (sibling project)
# =========================================================

SWING_PROJECT_DIR = WORKSPACE_ROOT / "swing_trading_stragey_no11"
SWING_DATA_DIR = SWING_PROJECT_DIR / "data"

# Swing data pipeline (page 17): run with the swing project's own venv
SWING_PYTHON = SWING_PROJECT_DIR / "venv_v1" / "Scripts" / "python.exe"
SWING_TICKERS_EXCEL = SWING_DATA_DIR / "tickers.xlsx"
SWING_PIPELINE_STATUS_JSON = LOGS_DIR / "swing_pipeline_status.json"

DB_25Y_PATH = SWING_DATA_DIR / "stock_market_25_Years.db"  # page 13
DB_52W_PATH = SWING_DATA_DIR / "stock_market_52w_high.db"  # page 14


# =========================================================
# Result predictions (sibling "forecasting" project, page 18)
# =========================================================

FORECASTING_DIR = WORKSPACE_ROOT / "forecasting"
FORECASTING_PYTHON = WORKSPACE_ROOT / "venv_for_agent" / "Scripts" / "python.exe"
FORECAST_DB_PATH = FORECASTING_DIR / "database" / "all_stocks.db"
FORECAST_PREDICTIONS_DIR = FORECASTING_DIR / "reports" / "all_stocks" / "predictions"
FORECAST_RESULTS_DIR = FORECASTING_DIR / "reports" / "all_stocks" / "results"


FORECAST_STATUS_JSON = LOGS_DIR / "forecast_run_status.json"
FORECAST_RUN_LOG = LOGS_DIR / "forecast_run.log"
FORECAST_TYPED_SYMBOLS_CSV = LOGS_DIR / "forecast_typed_symbols.csv"
