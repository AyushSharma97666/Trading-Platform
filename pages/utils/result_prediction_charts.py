"""Plotly charts for the result predictions page (page 18)."""

from dataclasses import dataclass

import pandas as pd
import plotly.graph_objects as go

from pages.utils.result_predictions import RANGE_WIDTHS

PLOTLY_CONFIG = {"displayModeBar": False}
ROW_HEIGHT = 28
CHART_MARGIN = 110
STOCK_CHART_HEIGHT = 420
# The axis always reaches past 3 SD, so results close to the prediction look close.
MIN_AXIS_SDS = 3.6
MARKER_SIZE = 12
QUARTER_LABEL_STEP = 2
HALF_BAR = pd.Timedelta(days=26)


@dataclass(frozen=True)
class ChartColors:
    above: str
    below: str
    actual: str
    prediction: str
    zone: str  # "r, g, b" of the shaded ranges
    surface: str


# Checked for colour-blind separation and contrast on each background.
LIGHT_COLORS = ChartColors("#257de0", "#ec4647", "#257de0", "#f47230", "90, 90, 90", "#ffffff")
DARK_COLORS = ChartColors("#338ced", "#eb6263", "#338ced", "#e76624", "190, 190, 190", "#191919")


def distance_chart(results: pd.DataFrame, colors: ChartColors) -> go.Figure:
    """How many SDs each result landed from its prediction; rows need an SD distance."""
    rows = results.assign(label=results["symbol"] + " · " + results["number"])
    figure = go.Figure()
    for width in reversed(RANGE_WIDTHS):
        figure.add_vrect(
            x0=-width, x1=width, fillcolor=f"rgba({colors.zone}, 0.10)", line_width=0, layer="below"
        )
    figure.add_vline(x=0, line_width=2, line_color=f"rgba({colors.zone}, 0.9)")
    sides = (("above", "Above prediction", "triangle-up"), ("below", "Below prediction", "triangle-down"))
    for side, name, symbol in sides:
        part = rows[rows["side"] == side]
        if part.empty:
            continue
        color = colors.above if side == "above" else colors.below
        figure.add_scatter(
            x=part["sd_distance"],
            y=part["label"],
            mode="markers",
            name=name,
            marker={"color": color, "size": MARKER_SIZE, "symbol": symbol},
            customdata=part[["forecast", "actual", "difference_pct", "range"]],
            hovertemplate=(
                "<b>%{y}</b><br>Prediction %{customdata[0]:,.0f}<br>Actual %{customdata[1]:,.0f} "
                "(%{customdata[2]:+.1f}%)<br>%{x:+.1f} SD · %{customdata[3]}<extra></extra>"
            ),
        )
    furthest = max(rows["sd_distance"].abs().max() * 1.1, MIN_AXIS_SDS)
    order = rows.sort_values("sd_distance")["label"].tolist()
    figure.update_yaxes(categoryorder="array", categoryarray=order, title=None, showgrid=False)
    figure.update_xaxes(
        range=[-furthest, furthest], title="Distance from the prediction, in SDs", zeroline=False,
        # Plus sign, minus sign, and a plain 0 in the middle.
        tickformat="+d", labelalias={"+0": "0"}, dtick=1 if furthest <= 10 else None,
    )
    return _finish(figure, CHART_MARGIN + ROW_HEIGHT * len(rows))


def stock_chart(
    history: pd.DataFrame, predictions: pd.DataFrame, metric: str, colors: ChartColors
) -> go.Figure:
    """One stock's reported quarters, with every prediction and its ranges on top."""
    figure = go.Figure()
    ranged = predictions.dropna(subset=["sd"])
    for width in reversed(RANGE_WIDTHS):
        for row in ranged.itertuples():
            figure.add_shape(
                type="rect",
                x0=row.period_end - HALF_BAR,
                x1=row.period_end + HALF_BAR,
                y0=row.forecast - width * row.sd,
                y1=row.forecast + width * row.sd,
                fillcolor=f"rgba({colors.zone}, 0.16)",
                line_width=0,
                layer="below",
            )
    figure.add_scatter(
        x=history["period_end"],
        y=history[metric],
        mode="lines+markers",
        name="Actual",
        line={"color": colors.actual, "width": 2},
        marker={"size": 8},
        hovertemplate="%{x|%b %Y}<br>Actual %{y:,.0f}<extra></extra>",
    )
    figure.add_scatter(
        x=predictions["period_end"],
        y=predictions["forecast"],
        mode="markers",
        name="M1 prediction (shaded: 1, 2 and 3 SD)",
        marker={
            "color": colors.prediction, "size": 13, "symbol": "diamond",
            "line": {"color": colors.surface, "width": 2},
        },
        hovertemplate="%{x|%b %Y}<br>Prediction %{y:,.0f}<extra></extra>",
    )
    figure.update_yaxes(title="Rs crore", tickformat=",.0f")
    # Quarter ends as labels: automatic ones fall on the 1st, so Dec would read as Jan.
    quarters = sorted({*history["period_end"], *predictions["period_end"]}, reverse=True)[::QUARTER_LABEL_STEP]
    figure.update_xaxes(title=None, tickvals=quarters, tickformat="%b %Y")
    return _finish(figure, STOCK_CHART_HEIGHT)


def _finish(figure: go.Figure, height: int) -> go.Figure:
    figure.update_layout(
        height=height,
        margin={"l": 10, "r": 10, "t": 40, "b": 10},
        legend={"orientation": "h", "yanchor": "bottom", "y": 1.0, "x": 0},
        showlegend=True,
        separators=".,",
    )
    return figure
