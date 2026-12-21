"""Streamlit dashboard for the Corporate Treasury Cockpit.

Run from the repository root:

    streamlit run app/streamlit_app.py

The app only wires inputs to the analytics in ``treasury_cockpit``; all calculations
live in the package and are covered by the test suite. All figures are synthetic.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from io import BytesIO
from pathlib import Path

import pandas as pd
import streamlit as st

from treasury_cockpit.business_calendar import add_months
from treasury_cockpit.charts import (
    TYPE_LABELS,
    maturity_profile_chart,
    monthly_interest_chart,
    scenario_chart,
    yield_curve_chart,
)
from treasury_cockpit.hedging import InterestRateSwap, par_swap_rate, sample_payer_swap
from treasury_cockpit.interest import analyse_interest
from treasury_cockpit.maturity import maturity_profile, refinancing_risk
from treasury_cockpit.portfolio import load_portfolio, portfolio_to_frame
from treasury_cockpit.reporting import monthly_frame, write_interest_report
from treasury_cockpit.schedule import build_portfolio_schedule
from treasury_cockpit.yield_curve import (
    CurveData,
    YieldCurve,
    euribor_forward_provider,
    load_curve_csv,
    load_euribor_csv,
)

DATA = Path(__file__).resolve().parents[1] / "data"

# Modules that are not built yet, shown as placeholder tabs so the roadmap is visible.
PLANNED_MODULES: dict[str, str] = {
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


@dataclass(frozen=True)
class Settings:
    """Sidebar inputs."""

    as_of: date
    cash: float
    fixings: dict[str, float]
    swap_notional: float
    swap_rate: float | None  # None = struck at today's par rate


@st.cache_data
def load_market_data() -> tuple[CurveData, YieldCurve, str, dict[str, float]]:
    """ECB curve snapshot, our NSS fit and the latest Euribor monthly averages."""
    curve_data = load_curve_csv(DATA / "ecb_yield_curve.csv")
    month, euribor = load_euribor_csv(DATA / "euribor_monthly.csv")
    return curve_data, curve_data.fit(), month, euribor


@st.cache_data
def load_schedule(fixings: tuple[tuple[str, float], ...]) -> tuple[list, pd.DataFrame]:
    """Load the sample portfolio and project all schedules on the curve."""
    _, curve, _, _ = load_market_data()
    instruments = load_portfolio(DATA / "instruments.csv")
    provider = euribor_forward_provider(curve, dict(fixings))
    return instruments, build_portfolio_schedule(instruments, provider)


def eur_m(value: float, decimals: int = 0) -> str:
    """Format an amount in EUR as 'EUR 1,234m'."""
    return f"EUR {value / 1e6:,.{decimals}f}m"


def sidebar() -> Settings:
    curve_data, _, month, euribor = load_market_data()
    st.sidebar.header("Assumptions")
    as_of = st.sidebar.date_input("Reporting date", value=date(2026, 12, 31))
    cash = st.sidebar.number_input(
        "Free cash (EUR m)", min_value=0.0, value=300.0, step=25.0, key="cash"
    )
    st.sidebar.subheader("Market data")
    st.sidebar.caption(
        f"ECB yield curve of {curve_data.curve_date:%d %b %Y}. Euribor: ECB monthly average "
        f"{month}, used as current fixing."
    )
    rate_3m = st.sidebar.number_input(
        "3M Euribor (%)", value=round(euribor["EURIBOR_3M"] * 100, 3), step=0.05, format="%.3f"
    )
    rate_6m = st.sidebar.number_input(
        "6M Euribor (%)", value=round(euribor["EURIBOR_6M"] * 100, 3), step=0.05, format="%.3f"
    )
    st.sidebar.subheader("Hedge")
    notional = st.sidebar.slider(
        "Payer swap on Term Loan A (EUR m)", 0, 400, 200, step=50, key="swap_notional"
    )
    at_par = st.sidebar.checkbox("Fixed rate = today's par rate", value=True, key="swap_at_par")
    swap_rate = None
    if not at_par:
        swap_rate = st.sidebar.number_input("Fixed rate (%)", value=3.0, step=0.05) / 100
    st.sidebar.divider()
    st.sidebar.caption(
        "Musterkonzern AG is fictitious. All instruments, banks and figures are synthetic. "
        "Market data: European Central Bank."
    )
    return Settings(
        as_of=as_of,
        cash=cash * 1e6,
        fixings={"EURIBOR_3M": rate_3m / 100, "EURIBOR_6M": rate_6m / 100},
        swap_notional=notional * 1e6,
        swap_rate=swap_rate,
    )


def financing_tab(settings: Settings) -> None:
    as_of, cash = settings.as_of, settings.cash
    instruments, schedule = load_schedule(tuple(settings.fixings.items()))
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
    row1[2].metric("Interest paid next 12M (cash)", eur_m(interest_12m))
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


def build_swaps(settings: Settings, curve: YieldCurve) -> list[InterestRateSwap]:
    if settings.swap_notional <= 0:
        return []
    provider = euribor_forward_provider(curve, settings.fixings)
    swap = sample_payer_swap(provider, curve, notional=settings.swap_notional)
    return [swap if settings.swap_rate is None else swap.with_fixed_rate(settings.swap_rate)]


def interest_tab(settings: Settings) -> None:
    curve_data, curve, _, _ = load_market_data()
    instruments, _ = load_schedule(tuple(settings.fixings.items()))
    swaps = build_swaps(settings, curve)
    analysis = analyse_interest(instruments, curve, settings.fixings, settings.as_of, swaps)
    scenarios = analysis.scenarios

    row1 = st.columns(3)
    row1[0].metric(
        "Interest expense next 12M",
        eur_m(analysis.expense_hedged, 1),
        help=f"Accrual basis, incl. swap. Without swap: {eur_m(analysis.expense_unhedged, 1)}",
    )
    row1[1].metric("Average cost of debt", f"{analysis.cost_of_debt:.2%}")
    row1[2].metric(
        "Floating share of debt",
        f"{analysis.floating_share_hedged:.0%}",
        help=f"Before swaps: {analysis.floating_share_unhedged:.0%}",
    )
    row2 = st.columns(3)
    row2[0].metric(
        "+100 bp: extra interest",
        eur_m(scenarios.loc[100, "delta_hedged"], 1),
        help=f"Without swap: {eur_m(scenarios.loc[100, 'delta_unhedged'], 1)}",
    )
    if swaps:
        swap = swaps[0]
        par = par_swap_rate(swap, euribor_forward_provider(curve, settings.fixings), curve)
        row2[1].metric(
            "Swap fixed rate",
            f"{swap.fixed_rate:.3%}",
            help=f"Par rate today: {par:.3%}. Term {swap.start_date} to {swap.maturity_date}.",
        )
        row2[2].metric("Swap market value", eur_m(analysis.swap_pv, 1))
    else:
        row2[1].metric("Swap fixed rate", "no swap")
        row2[2].metric("Swap market value", "n/a")

    left, right = st.columns(2)
    with left:
        st.plotly_chart(
            yield_curve_chart(curve_data.maturities, curve_data.spot_rates, curve),
            use_container_width=True,
        )
    with right:
        st.plotly_chart(scenario_chart(scenarios), use_container_width=True)
    st.plotly_chart(
        monthly_interest_chart(analysis.monthly, analysis.swap_monthly if swaps else None),
        use_container_width=True,
    )

    st.subheader("Rate scenarios")
    table = scenarios.reset_index()
    table[[c for c in table.columns if c != "shift_bps"]] /= 1e6
    st.dataframe(
        table,
        hide_index=True,
        use_container_width=True,
        column_config={
            "shift_bps": st.column_config.NumberColumn("Shift (bp)", format="%+d"),
            "expense_unhedged": st.column_config.NumberColumn(
                "Without swap (EUR m)", format="%.1f"
            ),
            "expense_hedged": st.column_config.NumberColumn("With swap (EUR m)", format="%.1f"),
            "swap_pv": st.column_config.NumberColumn("Swap value (EUR m)", format="%+.1f"),
            "delta_unhedged": st.column_config.NumberColumn("Δ without (EUR m)", format="%+.1f"),
            "delta_hedged": st.column_config.NumberColumn("Δ with (EUR m)", format="%+.1f"),
        },
    )
    with st.expander("Monthly forecast and model notes"):
        monthly = monthly_frame(analysis).set_index("Month") / 1e6
        st.dataframe(monthly.round(2), use_container_width=True)
        st.markdown(
            "* Own Nelson-Siegel-Svensson fit to the ECB spot rates "
            f"(max. fit error {_fit_error_bp(curve_data, curve):.2f} bp).\n"
            "* Euribor forwards = government forward + basis calibrated to the current fixing.\n"
            "* Scenarios shift the curve in parallel; fixed rates and past fixings do not move."
        )

    buffer = BytesIO()
    write_interest_report(analysis, curve_data, buffer)
    st.download_button(
        "Download monthly interest report (Excel)",
        data=buffer.getvalue(),
        file_name=f"interest_report_{settings.as_of}.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


def _fit_error_bp(curve_data: CurveData, curve: YieldCurve) -> float:
    fitted = curve.model.zero_rate(curve_data.maturities)
    return float(abs(fitted - curve_data.spot_rates).max() * 10_000)


def main() -> None:
    st.set_page_config(page_title="Treasury Cockpit", layout="wide")
    st.title("Corporate Treasury Cockpit")
    st.caption("Musterkonzern AG (fictitious) · synthetic data · not investment advice")

    settings = sidebar()
    tabs = st.tabs(["1 · Financing portfolio", "2 · Interest rates", *PLANNED_MODULES])
    with tabs[0]:
        financing_tab(settings)
    with tabs[1]:
        interest_tab(settings)
    for tab, (name, description) in zip(tabs[2:], PLANNED_MODULES.items(), strict=True):
        with tab:
            st.info(f"**Module {name}** is planned.\n\n{description}")


main()
