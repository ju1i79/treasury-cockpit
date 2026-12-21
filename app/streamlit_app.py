"""Streamlit dashboard for the Corporate Treasury Cockpit.

Run from the repository root:

    streamlit run app/streamlit_app.py

The app only wires inputs to the analytics in ``treasury_cockpit``; all calculations
live in the package and are covered by the test suite. All figures are synthetic.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pandas as pd
import streamlit as st

from treasury_cockpit.business_calendar import add_months
from treasury_cockpit.charts import TYPE_LABELS, maturity_profile_chart
from treasury_cockpit.maturity import maturity_profile, refinancing_risk
from treasury_cockpit.portfolio import load_portfolio, portfolio_to_frame
from treasury_cockpit.schedule import build_portfolio_schedule, flat_rate_provider

DATA_FILE = Path(__file__).resolve().parents[1] / "data" / "instruments.csv"

# Modules that are not built yet, shown as placeholder tabs so the roadmap is visible.
PLANNED_MODULES: dict[str, str] = {
    "2 · Interest rates": (
        "EUR yield curve from the ECB data portal, Nelson-Siegel-Svensson fit, forward-based "
        "interest expense forecast, payer swap hedge and ±100/±200 bp scenarios."
    ),
    "3 · Covenants": (
        "Net Debt/EBITDA and interest cover against covenant thresholds, plus a Monte Carlo "
        "simulation of the probability of a covenant breach."
    ),
    "4 · Liquidity": (
        "12-month liquidity forecast and sector-specific stress tests, e.g. delayed "
        "payments by government customers."
    ),
    "5 · Guarantees": "Guarantee (Aval) lines per bank: utilisation, headroom and expiries.",
    "6 · Investments": (
        "Cash investments and rating-based counterparty limits with limit utilisation per bank."
    ),
}


@st.cache_data
def load_data(rate_3m: float, rate_6m: float) -> tuple[list, pd.DataFrame]:
    """Load the sample portfolio and build all payment schedules."""
    instruments = load_portfolio(DATA_FILE)
    rates = flat_rate_provider({"EURIBOR_3M": rate_3m, "EURIBOR_6M": rate_6m})
    return instruments, build_portfolio_schedule(instruments, rates)


def eur_m(value: float) -> str:
    """Format an amount in EUR as 'EUR 1,234m'."""
    return f"EUR {value / 1e6:,.0f}m"


def sidebar() -> tuple[date, float, float, float]:
    st.sidebar.header("Assumptions")
    as_of = st.sidebar.date_input("Reporting date", value=date(2026, 12, 31))
    cash = st.sidebar.number_input(
        "Free cash (EUR m)", min_value=0.0, value=300.0, step=25.0, key="cash"
    )
    st.sidebar.caption("Flat Euribor until the yield curve module is available.")
    rate_3m = st.sidebar.number_input("3M Euribor (%)", value=2.05, step=0.05, format="%.2f")
    rate_6m = st.sidebar.number_input("6M Euribor (%)", value=2.15, step=0.05, format="%.2f")
    st.sidebar.divider()
    st.sidebar.caption(
        "Musterkonzern AG is fictitious. All instruments, banks and figures are synthetic."
    )
    return as_of, cash * 1e6, rate_3m / 100, rate_6m / 100


def financing_tab(as_of: date, cash: float, rate_3m: float, rate_6m: float) -> None:
    instruments, schedule = load_data(rate_3m, rate_6m)
    try:
        risk = refinancing_risk(schedule, instruments, as_of, cash=cash)
    except ValueError as exc:
        st.warning(f"No metrics for this reporting date: {exc}")
        return
    profile = maturity_profile(schedule, as_of)

    horizon = add_months(as_of, 12)
    next_12m = schedule[(schedule["payment_date"] > as_of) & (schedule["payment_date"] <= horizon)]
    interest_12m = float((next_12m["interest"] + next_12m["commitment_fee"]).sum())

    row1 = st.columns(3)
    row1[0].metric("Gross debt", eur_m(risk.gross_debt))
    row1[1].metric("Weighted average maturity", f"{risk.wam_years:.1f} years")
    row1[2].metric("Interest and fees next 12M", eur_m(interest_12m))
    row2 = st.columns(3)
    row2[0].metric(
        "Maturing within 12M",
        eur_m(risk.maturing_12m),
        help=f"{risk.share_12m:.1%} of gross debt",
    )
    row2[1].metric(
        f"Maturity wall {risk.maturity_wall_year}",
        eur_m(risk.maturity_wall_amount),
        help=f"Year with the highest repayments: {risk.maturity_wall_share:.1%} of gross debt",
    )
    row2[2].metric("Liquidity coverage 12M", f"{risk.liquidity_coverage_12m:.1f}x")

    st.plotly_chart(
        maturity_profile_chart(
            profile,
            liquidity=risk.cash + risk.available_rcf,
            title=f"Debt maturity profile as of {as_of:%d %b %Y}",
        ),
        use_container_width=True,
    )

    st.subheader("Instruments")
    overview = portfolio_to_frame(instruments, as_of=as_of)
    overview["type"] = overview["instrument_type"].map(TYPE_LABELS)
    overview[["notional", "outstanding", "undrawn"]] /= 1e6
    st.dataframe(
        overview[
            [
                "instrument_id",
                "name",
                "type",
                "lender",
                "outstanding",
                "undrawn",
                "maturity_date",
                "remaining_years",
            ]
        ],
        hide_index=True,
        use_container_width=True,
        column_config={
            "instrument_id": "ID",
            "name": "Name",
            "type": "Type",
            "lender": "Lender",
            "maturity_date": "Maturity",
            "outstanding": st.column_config.NumberColumn("Outstanding (EUR m)", format="%.0f"),
            "undrawn": st.column_config.NumberColumn("Undrawn (EUR m)", format="%.0f"),
            "remaining_years": st.column_config.NumberColumn("Remaining (y)", format="%.2f"),
        },
    )

    st.subheader("Payment schedule")
    ids = [inst.instrument_id for inst in instruments]
    selected = st.selectbox("Instrument", ids, index=ids.index("TLA-2025"), key="instrument")
    show_past = st.checkbox("Show past payments", value=False)
    table = schedule[schedule["instrument_id"] == selected].copy()
    if not show_past:
        table = table[table["payment_date"] > as_of]
    table["all_in_rate"] *= 100
    for column in ["outstanding", "interest", "commitment_fee", "principal", "total_cashflow"]:
        table[column] /= 1e6
    st.dataframe(
        table[
            [
                "period_start",
                "period_end",
                "payment_date",
                "fixing_date",
                "year_fraction",
                "outstanding",
                "all_in_rate",
                "interest",
                "commitment_fee",
                "principal",
                "total_cashflow",
            ]
        ],
        hide_index=True,
        use_container_width=True,
        column_config={
            "period_start": "Period start",
            "period_end": "Period end",
            "payment_date": "Payment date",
            "fixing_date": "Fixing date",
            "year_fraction": st.column_config.NumberColumn("Year fraction", format="%.4f"),
            "outstanding": st.column_config.NumberColumn("Outstanding (EUR m)", format="%.1f"),
            "all_in_rate": st.column_config.NumberColumn("All-in rate (%)", format="%.3f"),
            "interest": st.column_config.NumberColumn("Interest (EUR m)", format="%.3f"),
            "commitment_fee": st.column_config.NumberColumn("Fee (EUR m)", format="%.3f"),
            "principal": st.column_config.NumberColumn("Principal (EUR m)", format="%.1f"),
            "total_cashflow": st.column_config.NumberColumn("Total (EUR m)", format="%.3f"),
        },
    )


def main() -> None:
    st.set_page_config(page_title="Treasury Cockpit", layout="wide")
    st.title("Corporate Treasury Cockpit")
    st.caption("Musterkonzern AG (fictitious) · synthetic data · not investment advice")

    as_of, cash, rate_3m, rate_6m = sidebar()
    tabs = st.tabs(["1 · Financing portfolio", *PLANNED_MODULES])
    with tabs[0]:
        financing_tab(as_of, cash, rate_3m, rate_6m)
    for tab, (name, description) in zip(tabs[1:], PLANNED_MODULES.items(), strict=True):
        with tab:
            st.info(f"**Module {name}** is planned.\n\n{description}")


main()
