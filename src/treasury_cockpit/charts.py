"""Plotly charts for the cockpit."""

from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go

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
