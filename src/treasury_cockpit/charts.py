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


def liquidity_chart(forecast: pd.DataFrame, minimum_cash: float) -> go.Figure:
    """Monthly receipts and payments (bars), cash and liquidity headroom (lines), EUR m."""
    months = [str(m) for m in forecast.index]
    fig = go.Figure()
    fig.add_bar(x=months, y=forecast["receipts"] / 1e6, name="Receipts", marker_color="#38761d")
    outflows = {
        "operating_payments": ("Operating payments", "#b45f06"),
        "capex": ("Capex", "#e69138"),
        "dividends": ("Dividend", "#741b47"),
        "interest": ("Interest", "#6fa8dc"),
        "principal": ("Repayments", "#1f4e79"),
    }
    for column, (label, color) in outflows.items():
        fig.add_bar(x=months, y=-forecast[column] / 1e6, name=label, marker_color=color)
    fig.add_scatter(
        x=months,
        y=forecast["cash_end"] / 1e6,
        name="Cash",
        mode="lines+markers",
        line={"color": "#000000"},
    )
    fig.add_scatter(
        x=months,
        y=forecast["headroom"] / 1e6,
        name="Headroom (cash + RCF)",
        mode="lines",
        line={"color": "#38761d", "dash": "dot"},
    )
    fig.add_hline(
        y=minimum_cash / 1e6,
        line_dash="dash",
        line_color="#c00000",
        annotation_text=f"Minimum cash EUR {minimum_cash / 1e6:,.0f}m",
        annotation_position="bottom left",
    )
    fig.update_layout(
        barmode="relative",
        title="12-month liquidity forecast",
        yaxis_title="EUR m",
        template="plotly_white",
        legend={"orientation": "h", "y": -0.15},
    )
    return fig


def stress_headroom_chart(forecasts: dict[str, pd.DataFrame], names: dict[str, str]) -> go.Figure:
    """Liquidity headroom per month for every stress scenario (EUR m)."""
    palette = ["#000000", "#c00000", "#b45f06", "#e69138", "#6fa8dc", "#38761d", "#741b47"]
    fig = go.Figure()
    for (scenario_id, fc), color in zip(forecasts.items(), palette * 2, strict=False):
        fig.add_scatter(
            x=[str(m) for m in fc.index],
            y=fc["headroom"] / 1e6,
            mode="lines",
            name=names.get(scenario_id, scenario_id),
            line={"color": color, "width": 3 if scenario_id in ("BASE", "COMBINED") else 1.5},
            hovertemplate="%{x}: EUR %{y:,.0f}m<extra>"
            + names.get(scenario_id, scenario_id)
            + "</extra>",
        )
    fig.add_hline(y=0, line_color="#c00000", line_dash="dash")
    fig.update_layout(
        title="Liquidity headroom under stress",
        yaxis_title="EUR m",
        template="plotly_white",
        legend={"orientation": "h", "y": -0.15},
    )
    return fig


GUARANTEE_COLORS = {
    "ADVANCE_PAYMENT": "#1f4e79",
    "PERFORMANCE": "#6fa8dc",
    "WARRANTY": "#38761d",
    "BID": "#e69138",
    "OTHER": "#999999",
}


def guarantee_utilisation_chart(table: pd.DataFrame, labels: dict[str, str]) -> go.Figure:
    """Used guarantee amount per bank by type, with the line limit as marker (EUR m)."""
    banks = list(table["bank"])
    fig = go.Figure()
    for gtype, color in GUARANTEE_COLORS.items():
        if gtype in table.columns:
            fig.add_bar(
                y=banks,
                x=table[gtype] / 1e6,
                name=labels[gtype],
                orientation="h",
                marker_color=color,
                hovertemplate="%{y}: EUR %{x:,.0f}m<extra>" + labels[gtype] + "</extra>",
            )
    fig.add_scatter(
        y=banks,
        x=table["limit"] / 1e6,
        mode="markers",
        name="Line limit",
        marker={"symbol": "line-ns", "size": 28, "line": {"width": 3, "color": "#c00000"}},
        hovertemplate="%{y}: limit EUR %{x:,.0f}m<extra></extra>",
    )
    fig.update_layout(
        barmode="stack",
        title="Guarantee line utilisation per bank",
        xaxis_title="EUR m",
        template="plotly_white",
        yaxis={"autorange": "reversed"},
        legend={"orientation": "h", "y": -0.2},
    )
    return fig


def guarantee_capacity_chart(projection: pd.DataFrame) -> go.Figure:
    """Existing guarantees plus pipeline versus available line limits (EUR m)."""
    months = [str(m) for m in projection.index]
    fig = go.Figure()
    fig.add_bar(
        x=months, y=projection["existing"] / 1e6, name="Existing guarantees", marker_color="#1f4e79"
    )
    fig.add_bar(
        x=months,
        y=projection["pipeline_expected"] / 1e6,
        name="Pipeline (probability-weighted)",
        marker_color="#6fa8dc",
    )
    fig.add_bar(
        x=months,
        y=(projection["pipeline_full"] - projection["pipeline_expected"]) / 1e6,
        name="Pipeline (if all orders won)",
        marker_color="#cfe2f3",
    )
    fig.add_scatter(
        x=months,
        y=projection["limit"] / 1e6,
        mode="lines",
        name="Line limits",
        line={"color": "#c00000", "shape": "hv", "width": 3},
    )
    fig.update_layout(
        barmode="stack",
        title="Guarantee capacity, next 24 months",
        yaxis_title="EUR m",
        template="plotly_white",
        legend={"orientation": "h", "y": -0.2},
    )
    return fig


def guarantee_expiry_chart(profile: pd.DataFrame, labels: dict[str, str]) -> go.Figure:
    """Live guarantees by expiry quarter and type (EUR m); the last bar includes later."""
    quarters = [str(q) for q in profile.index]
    quarters[-1] += "+"
    fig = go.Figure()
    for gtype, color in GUARANTEE_COLORS.items():
        if gtype in profile.columns:
            fig.add_bar(x=quarters, y=profile[gtype] / 1e6, name=labels[gtype], marker_color=color)
    fig.update_layout(
        barmode="stack",
        title="Expiry profile of live guarantees",
        yaxis_title="EUR m",
        template="plotly_white",
        legend={"orientation": "h", "y": -0.2},
    )
    return fig


def counterparty_exposure_chart(table: pd.DataFrame) -> go.Figure:
    """Exposure per counterparty (investments + derivatives) against its limit (EUR m)."""
    names = [f"{n} ({r})" for n, r in zip(table["name"], table["stressed_rating"], strict=True)]
    breach = (table["limit_excess"] > 0) | (table["tenor_breach"] > 0)
    fig = go.Figure()
    fig.add_bar(
        y=names,
        x=table["investments"] / 1e6,
        orientation="h",
        name="Cash investments",
        marker_color=["#c00000" if b else "#1f4e79" for b in breach],
        hovertemplate="%{y}: EUR %{x:,.1f}m<extra>investments</extra>",
    )
    fig.add_bar(
        y=names,
        x=table["derivatives"] / 1e6,
        orientation="h",
        name="Derivatives (positive MtM)",
        marker_color="#6fa8dc",
        hovertemplate="%{y}: EUR %{x:,.1f}m<extra>derivatives</extra>",
    )
    fig.add_scatter(
        y=names,
        x=table["limit"] / 1e6,
        mode="markers",
        name="Limit",
        marker={"symbol": "line-ns", "size": 28, "line": {"width": 3, "color": "#000000"}},
        hovertemplate="%{y}: limit EUR %{x:,.0f}m<extra></extra>",
    )
    fig.update_layout(
        barmode="stack",
        title="Counterparty exposure vs. rating-based limit (red = breach)",
        xaxis_title="EUR m",
        template="plotly_white",
        yaxis={"autorange": "reversed"},
        legend={"orientation": "h", "y": -0.2},
    )
    return fig


def maturity_ladder_chart(ladder: pd.Series) -> go.Figure:
    """Cash investments by remaining tenor bucket (EUR m)."""
    fig = go.Figure()
    fig.add_bar(
        x=list(ladder.index),
        y=ladder / 1e6,
        marker_color="#38761d",
        hovertemplate="%{x}: EUR %{y:,.0f}m<extra></extra>",
    )
    fig.update_layout(
        title="Maturity ladder of cash investments", yaxis_title="EUR m", template="plotly_white"
    )
    return fig
