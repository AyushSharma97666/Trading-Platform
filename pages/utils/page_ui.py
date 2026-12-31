"""Small UI building blocks shared by the step-by-step pages.

Used by 4_Top_5_Stocks, 5_IPO_Stocks_charts and 14_52W_High_ATH_Breakout so
the pages look and behave the same way.
"""

import streamlit as st


DONE_BADGE = ":green-badge[✓ Done]"
TODO_BADGE = ":orange-badge[Needs action]"
READY_BADGE = ":blue-badge[Ready]"
WAITING_BADGE = ":gray-badge[Waiting]"

# Messages set before st.rerun(), shown once on the next run.
_FLASH_KEY = "page_ui_flash"


def flash(kind: str, message: str) -> None:
    """Queue an st.<kind> message ('success', 'warning', ...) for the next run."""
    st.session_state.setdefault(_FLASH_KEY, []).append((kind, message))


def show_flash() -> None:
    for kind, message in st.session_state.pop(_FLASH_KEY, []):
        getattr(st, kind)(message)


def step_card(column, number: str, title: str, badge: str, detail: str) -> None:
    """A bordered progress card: '① Title  [badge]' over a one-line detail."""
    with column.container(border=True):
        st.markdown(f"**{number} {title}** &nbsp; {badge}")
        st.caption(detail)
