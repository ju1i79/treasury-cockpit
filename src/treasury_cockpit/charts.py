"""Plotly charts for the cockpit."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import timedelta

import numpy as np
import pandas as pd
import plotly.graph_objects as go

from treasury_cockpit.business_calendar import add_months
from treasury_cockpit.yield_curve import YieldCurve

# Fixed colour per instrument type so charts stay consistent across modules.
TYPE_COLORS: dict[str, str] = {
    "TERM_LOAN": "#1f4e79",
    "RCF": "#6fa8dc",
    "SCHULDSCHEIN": "#38761d",
    "BOND": "#b45f06",
    "EXPORT_FINANCE": "#741b47",
}

TYPE_LABELS: dict[str, str] = {
    "TERM_LOAN": "Term loan",
    "RCF": "RCF (drawn)",
    "SCHULDSCHEIN": "Schuldschein",
    "BOND": "Bond",
    "EXPORT_FINANCE": "Export finance (ECA)",
}


def maturity_profile_chart(
    profile: pd.DataFrame, liquidity: float | None = None, title: str | None = None
) -> go.Figure:
    """Stacked bar chart of yearly repayments in EUR m.

    Args:
        profile: Output of :func:`treasury_cockpit.maturity.maturity_profile`.
        liquidity: Optional cash + available RCF, drawn as a horizontal reference line.
        title: Chart title.
    """
    fig = go.Figure()
    years = [str(y) for y in profile.index]
    for column in [c for c in TYPE_COLORS if c in profile.columns]:
        fig.add_bar(
            x=years,
            y=profile[column] / 1e6,
            name=TYPE_LABELS[column],
            marker_color=TYPE_COLORS[column],
            hovertemplate="%{x}: EUR %{y:,.0f}m<extra>" + TYPE_LABELS[column] + "</extra>",
        )
    if liquidity is not None:
        fig.add_hline(
            y=liquidity / 1e6,
            line_dash="dash",
            line_color="#444444",
            annotation_text=f"Cash + available RCF: EUR {liquidity / 1e6:,.0f}m",
            annotation_position="top left",
        )
    fig.update_layout(
        barmode="stack",
        title=title or "Debt maturity profile",
        xaxis_title="Year",
        yaxis_title="Repayment (EUR m)",
        template="plotly_white",
        legend={"orientation": "h", "y": -0.2},
    )
    return fig


def yield_curve_chart(
    maturities: Sequence[float],
    market_rates: Sequence[float],
    curve: YieldCurve,
    forward_tenor_months: int = 6,
) -> go.Figure:
    """ECB spot rates, fitted NSS zero curve and the implied 6M forward curve (in %)."""
    t_max = float(max(maturities))
    grid = np.linspace(0.1, t_max, 300)
    days = [curve.curve_date + timedelta(days=round(t * 365)) for t in grid]
    zero = [curve.zero_rate(d) * 100 for d in days]
    forwards = [curve.forward_rate(d, add_months(d, forward_tenor_months)) * 100 for d in days]
    fig = go.Figure()
    fig.add_scatter(
        x=list(maturities),
        y=[r * 100 for r in market_rates],
        mode="markers",
        name="ECB spot rates",
        marker={"size": 8, "color": "#1f4e79"},
        hovertemplate="%{x:.2f}y: %{y:.3f} %<extra>ECB</extra>",
    )
    fig.add_scatter(
        x=grid,
        y=zero,
        mode="lines",
        name="NSS fit (zero, cont.)",
        line={"color": "#1f4e79"},
        hovertemplate="%{x:.2f}y: %{y:.3f} %<extra>NSS</extra>",
    )
    fig.add_scatter(
        x=grid,
        y=forwards,
        mode="lines",
        name=f"{forward_tenor_months}M forward (ACT/360)",
        line={"color": "#b45f06", "dash": "dot"},
        hovertemplate="%{x:.2f}y: %{y:.3f} %<extra>forward</extra>",
    )
    fig.update_layout(
        title=f"{curve.name}, {curve.curve_date:%d %b %Y}",
        xaxis_title="Maturity (years)",
        yaxis_title="Rate (%)",
        template="plotly_white",
        legend={"orientation": "h", "y": -0.2},
    )
    return fig


def scenario_chart(scenarios: pd.DataFrame, horizon_months: int = 12) -> go.Figure:
    """Change in interest expense per parallel shift, without and with hedge (EUR m)."""
    labels = [f"{s:+.0f} bp" for s in scenarios.index]
    fig = go.Figure()
    fig.add_bar(
        x=labels,
        y=scenarios["delta_unhedged"] / 1e6,
        name="Without swap",
        marker_color="#6fa8dc",
        hovertemplate="%{x}: EUR %{y:+,.1f}m<extra>unhedged</extra>",
    )
    fig.add_bar(
        x=labels,
        y=scenarios["delta_hedged"] / 1e6,
        name="With swap",
        marker_color="#1f4e79",
        hovertemplate="%{x}: EUR %{y:+,.1f}m<extra>hedged</extra>",
    )
    fig.update_layout(
        barmode="group",
        title=f"Change in interest expense, next {horizon_months} months",
        xaxis_title="Parallel shift of the curve",
        yaxis_title="Δ interest expense (EUR m)",
        template="plotly_white",
        legend={"orientation": "h", "y": -0.2},
    )
    return fig


def monthly_interest_chart(monthly: pd.DataFrame, swap_net: pd.Series | None = None) -> go.Figure:
    """Stacked monthly interest expense per instrument type, plus net swap result (EUR m)."""
    fig = go.Figure()
    months = [str(m) for m in monthly.index]
    for column in [c for c in TYPE_COLORS if c in monthly.columns]:
        fig.add_bar(
            x=months,
            y=monthly[column] / 1e6,
            name=TYPE_LABELS[column].replace(" (drawn)", ""),
            marker_color=TYPE_COLORS[column],
            hovertemplate="%{x}: EUR %{y:,.2f}m<extra>" + TYPE_LABELS[column] + "</extra>",
        )
    if swap_net is not None:
        fig.add_bar(
            x=months,
            y=swap_net / 1e6,
            name="Swap (net)",
            marker_color="#999999",
            hovertemplate="%{x}: EUR %{y:+,.2f}m<extra>swap</extra>",
        )
    fig.update_layout(
        barmode="relative",
        title="Interest expense per month (accrual basis)",
        yaxis_title="EUR m",
        template="plotly_white",
        legend={"orientation": "h", "y": -0.2},
    )
    return fig


def covenant_fan_chart(
    percentiles: pd.DataFrame, base: Sequence[float], limit: float, title: str
) -> go.Figure:
    """Simulated ratio per test date: 5-95 % and 25-75 % bands, median, budget, limit."""
    x = list(percentiles.index)
    fig = go.Figure()
    for lo, hi, name, alpha in (("p5", "p95", "5-95 %", 0.15), ("p25", "p75", "25-75 %", 0.3)):
        fig.add_scatter(
            x=x,
            y=percentiles[hi],
            mode="lines",
            line={"width": 0},
            showlegend=False,
            hoverinfo="skip",
        )
        fig.add_scatter(
            x=x,
            y=percentiles[lo],
            mode="lines",
            line={"width": 0},
            fill="tonexty",
            fillcolor=f"rgba(31, 78, 121, {alpha})",
            name=f"Simulated {name}",
            hoverinfo="skip",
        )
    fig.add_scatter(
        x=x,
        y=percentiles["p50"],
        mode="lines",
        name="Simulated median",
        line={"color": "#1f4e79"},
        hovertemplate="%{x}: %{y:.2f}x<extra>median</extra>",
    )
    fig.add_scatter(
        x=x,
        y=list(base),
        mode="lines+markers",
        name="Budget",
        line={"color": "#b45f06", "dash": "dot"},
        hovertemplate="%{x}: %{y:.2f}x<extra>budget</extra>",
    )
    fig.add_hline(
        y=limit,
        line_color="#c00000",
        line_dash="dash",
        annotation_text=f"Covenant {limit:.2f}x",
        annotation_position="top left",
    )
    fig.update_layout(
        title=title,
        yaxis_title="Ratio (x)",
        template="plotly_white",
        legend={"orientation": "h", "y": -0.15},
    )
    return fig


def breach_probability_chart(probabilities: pd.DataFrame, names: dict[str, str]) -> go.Figure:
    """Breach probability per test date and covenant (in %)."""
    fig = go.Figure()
    colors = {"ANY": "#c00000"}
    palette = iter(["#6fa8dc", "#b45f06", "#38761d"])
    for column in probabilities.columns:
        fig.add_bar(
            x=list(probabilities.index),
            y=probabilities[column] * 100,
            name=names.get(column, column),
            marker_color=colors.get(column) or next(palette),
            hovertemplate="%{x}: %{y:.2f} %<extra>" + names.get(column, column) + "</extra>",
        )
    fig.update_layout(
        barmode="group",
        title="Probability of a covenant breach per test date",
        yaxis_title="Probability (%)",
        template="plotly_white",
        legend={"orientation": "h", "y": -0.15},
    )
    return fig


def ratio_histogram(values: np.ndarray, limit: float, title: str) -> go.Figure:
    """Distribution of a simulated ratio at one test date, breaches in red."""
    breached = values > limit
    fig = go.Figure()
    bins = {"start": float(values.min()), "end": float(values.max()), "size": 0.05}
    fig.add_histogram(x=values[~breached], xbins=bins, name="Compliant", marker_color="#6fa8dc")
    fig.add_histogram(x=values[breached], xbins=bins, name="Breach", marker_color="#c00000")
    fig.add_vline(x=limit, line_color="#c00000", line_dash="dash")
    fig.update_layout(
        barmode="overlay",
        title=title,
        xaxis_title="Net debt / EBITDA (x)",
        yaxis_title="Paths",
        template="plotly_white",
        legend={"orientation": "h", "y": -0.2},
    )
    return fig
