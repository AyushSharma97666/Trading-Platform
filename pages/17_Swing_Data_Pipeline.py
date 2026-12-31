import sys
from pathlib import Path

import pandas as pd
import streamlit as st

PROJECT_ROOT = Path(__file__).resolve().parent.parent

if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import config
import pages.utils.swing_pipeline as swing_pipeline
from pages.utils.page_ui import (
    DONE_BADGE, READY_BADGE, TODO_BADGE, flash, show_flash, step_card,
)


st.set_page_config(page_title="Swing Data Pipeline", page_icon="⚙️", layout="wide")

RUNNING_BADGE = ":blue-badge[⏳ Running]"
REFRESH_SECONDS = 3

# The DB is flagged as behind when its newest bar is older than this.
DB_MAX_AGE_DAYS = 3


@st.cache_data(ttl=60, show_spinner=False)
def cached_db_summary(mtime: float) -> dict:
    return swing_pipeline.db_summary()


def elapsed_text(status: dict) -> str:
    start = pd.Timestamp(status["started_at"])
    if status.get("finished_at"):
        end = pd.Timestamp(status["finished_at"])
    elif swing_pipeline.is_running(status):
        end = pd.Timestamp.now()
    else:  # interrupted: count up to its last progress update
        end = pd.Timestamp(status.get("updated_at") or status["started_at"])
    minutes = (end - start).total_seconds() / 60
    return f"{minutes:.0f} min" if minutes >= 1 else "under a minute"


# =========================================================
# Header
# =========================================================

st.title("⚙️ Swing Data Pipeline")
st.caption(
    "Runs the **swing_trading_stragey_no11** pipeline from here: downloads daily prices from "
    "Yahoo Finance and recalculates the technical indicators for every ticker in "
    f"`{swing_pipeline.DB_PATH.name}` — the database behind the ATH breakout screen. "
    "It runs in the background, so you can use other pages meanwhile."
)

show_flash()

status = swing_pipeline.read_status()
running = swing_pipeline.is_running(status)

# A run whose process died without finishing (e.g. the PC restarted).
if status and status.get("state") in ("starting", "running") and not running:
    status["state"] = "interrupted"

db_mtime = swing_pipeline.DB_PATH.stat().st_mtime if swing_pipeline.DB_PATH.exists() else 0.0
db = cached_db_summary(db_mtime)
db_age_days = (pd.Timestamp.now().normalize() - db["latest"]).days if db["latest"] is not None else None
db_ok = db_age_days is not None and db_age_days <= DB_MAX_AGE_DAYS

files = swing_pipeline.ticker_files()


# =========================================================
# Progress cards
# =========================================================

last_state = status.get("state") if status else None
s1, s2, s3 = st.columns(3)
step_card(
    s1, "①", "Ticker list", DONE_BADGE if files else TODO_BADGE,
    f"{len(files)} list(s) with a 'Ticker' column" if files else "No ticker Excel found",
)
step_card(
    s2, "②", "Pipeline",
    RUNNING_BADGE if running
    else DONE_BADGE if last_state == "finished"
    else TODO_BADGE if last_state in ("failed", "interrupted", "stopped")
    else READY_BADGE,
    f"{status['done']}/{status['total']} tickers · {elapsed_text(status)}" if running
    else f"Last run finished {pd.Timestamp(status['finished_at']):%d %b %Y, %H:%M}"
    if last_state == "finished"
    else f"Last run {last_state}" if last_state
    else "Never run from this app",
)
step_card(
    s3, "③", "Database", DONE_BADGE if db_ok else TODO_BADGE,
    f"{db['tickers']} tickers · data up to {db['latest']:%d %b %Y} · {db['size_mb']:,.0f} MB"
    if db["latest"] is not None else "No data yet",
)


# =========================================================
# Start / stop
# =========================================================

with st.container(border=True):
    st.markdown("#### ▶️ Run the pipeline")
    c1, c2 = st.columns([3, 1], vertical_alignment="bottom")
    with c1:
        tickers_path = st.selectbox(
            "Tickers to update",
            list(files),
            format_func=lambda p: f"{p.name} ({files[p]} tickers)"
            + (" — swing project list" if p == config.SWING_TICKERS_EXCEL else ""),
            disabled=running,
            help="Excel files with a 'Ticker' column of Yahoo symbols (e.g. RELIANCE.NS): the "
                 "swing project's own list, plus the ones in the Tickers folder.",
        ) if files else None
    with c2:
        if running:
            if st.button("⏹️ Stop pipeline", width="stretch"):
                swing_pipeline.stop(status)
                flash("warning", "Pipeline stopped. Tickers already updated keep their new data.")
                st.rerun()
        else:
            if st.button(
                "▶️ Start pipeline", type="primary", width="stretch", disabled=tickers_path is None,
            ):
                swing_pipeline.start(tickers_path)
                flash("info", f"Pipeline started for {tickers_path.name}.")
                st.rerun()

    st.caption(
        "Each ticker only adds the days missing since its last update, but the pipeline still "
        "asks Yahoo for the full history, so a 500-ticker run takes roughly 30–45 minutes. "
        "Run it after the market closes (15:30): a price saved during the day is not corrected later. "
        f"Runs with the swing project's Python: `{swing_pipeline.python_executable()}`."
    )


# =========================================================
# Live progress (re-runs itself every few seconds while running)
# =========================================================

@st.fragment(run_every=REFRESH_SECONDS if running else None)
def progress_panel() -> None:
    current = swing_pipeline.read_status()
    if current is None:
        st.info("No pipeline run yet — choose a ticker list and click **▶️ Start pipeline**.")
        return

    alive = swing_pipeline.is_running(current)
    if running and not alive:
        st.rerun()  # the run just ended: refresh the whole page (cards, buttons)

    state = current["state"]
    if state in ("starting", "running") and not alive:
        state = "interrupted"

    st.subheader("Current run" if alive else "Last run")
    total, done = current.get("total") or 0, current.get("done") or 0

    if alive:
        st.progress(
            done / total if total else 0.0,
            text=f"{done}/{total} · updating **{current.get('current') or '...'}**" if total
            else "Starting...",
        )

    m = st.columns(4)
    m[0].metric("Tickers done", f"{done} / {total}", border=True)
    m[1].metric(
        "Processed", current.get("ok", 0), border=True,
        help="Tickers that ran without an error. A ticker Yahoo has no data for is only "
             "logged as a warning by the pipeline (see Process output).",
    )
    m[2].metric("Failed", len(current.get("failed", [])), border=True)
    m[3].metric("Time", elapsed_text(current), border=True)

    st.caption(
        f"Started {pd.Timestamp(current['started_at']):%d %b %Y, %H:%M} · "
        f"list `{Path(current['tickers_excel']).name}`"
        + (f" · last update {pd.Timestamp(current['updated_at']):%H:%M:%S}" if alive else "")
    )

    if state == "finished":
        st.success(f"✅ Finished — {current['ok']} of {total} tickers processed without errors.")
    elif state == "failed":
        st.error("The pipeline crashed before finishing.")
        st.code(current.get("error") or "", language=None)
    elif state == "stopped":
        st.warning(f"Stopped after {done} of {total} tickers.")
    elif state == "interrupted":
        st.warning(
            f"The run ended unexpectedly after {done} of {total} tickers (app or PC restarted?). "
            "Start it again — finished tickers are quick the second time."
        )

    if current.get("failed"):
        with st.expander(f"❌ {len(current['failed'])} tickers failed"):
            st.dataframe(
                pd.DataFrame(current["failed"]).rename(columns={"ticker": "Ticker", "error": "Error"}),
                width="stretch", hide_index=True,
            )

    if not alive and swing_pipeline.RUN_LOG.exists():
        with st.expander("Process output"):
            st.code(swing_pipeline.RUN_LOG.read_text(encoding="utf-8", errors="replace")[-5000:] or "(empty)",
                    language=None)


progress_panel()
