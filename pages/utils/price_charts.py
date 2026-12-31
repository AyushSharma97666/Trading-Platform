"""Interactive candlestick charts for the stock gallery pages (4 and 5).

Takes yfinance-style history (Open/High/Low/Close/Volume indexed by date)
and returns a Plotly figure that follows the Streamlit light/dark theme.
"""

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots


COLOR_UP = "#2e9e5b"
COLOR_DOWN = "#d64545"
COLOR_EMA = "#1f6fd1"
COLOR_REF = "#8a8a8a"

# Hide Plotly's toolbar; zoom/pan still work with the mouse and double-click resets.
PLOTLY_CONFIG = {"displayModeBar": False}


def candlestick_chart(
    history: pd.DataFrame,
    bars: int | None = None,
    ema_span: int | None = None,
    ref_lines: dict[str, float] | None = None,
    height: int = 420,
) -> go.Figure:
    """Candles + volume, with an optional EMA and labelled horizontal lines.

    bars: show only the last N bars (the EMA is computed on the full history).
    ref_lines: label -> price, drawn as dashed lines (e.g. 52W high, issue price).
    """
    df = history.copy()
    if ema_span:
        df["EMA"] = df["Close"].ewm(span=ema_span, adjust=False).mean()
    if bars:
        df = df.tail(bars)

    x = df.index.tz_localize(None) if getattr(df.index, "tz", None) is not None else df.index

    fig = make_subplots(
        rows=2, cols=1, shared_xaxes=True,
        row_heights=[0.78, 0.22], vertical_spacing=0.03,
    )

    fig.add_trace(go.Candlestick(
        x=x, open=df["Open"], high=df["High"], low=df["Low"], close=df["Close"],
        name="Price", increasing_line_color=COLOR_UP, decreasing_line_color=COLOR_DOWN,
        showlegend=False,
    ), row=1, col=1)

    if ema_span:
        fig.add_trace(go.Scatter(
            x=x, y=df["EMA"], mode="lines", name=f"{ema_span}-day EMA",
            line=dict(color=COLOR_EMA, width=1.5),
        ), row=1, col=1)

    vol_colors = np.where(df["Close"] >= df["Open"], COLOR_UP, COLOR_DOWN)
    fig.add_trace(go.Bar(
        x=x, y=df["Volume"], marker_color=vol_colors, opacity=0.5,
        name="Volume", showlegend=False,
    ), row=2, col=1)

    for label, price in (ref_lines or {}).items():
        if price is None or pd.isna(price):
            continue
        fig.add_hline(
            y=float(price), line_dash="dash", line_color=COLOR_REF, line_width=1,
            annotation_text=f"{label} {float(price):,.2f}",
            annotation_position="top left", row=1, col=1,
        )

    fig.update_layout(
        height=height,
        margin=dict(l=10, r=10, t=30, b=10),
        xaxis_rangeslider_visible=False,
        hovermode="x unified",
        legend=dict(orientation="h", yanchor="bottom", y=1.0, xanchor="left", x=0),
    )
    fig.update_yaxes(side="right")
    fig.update_yaxes(showticklabels=False, row=2, col=1)
    fig.update_xaxes(rangebreaks=[dict(bounds=["sat", "mon"])])
    return fig
