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
    breach_probability_chart,
    counterparty_exposure_chart,
    covenant_fan_chart,
    guarantee_capacity_chart,
    guarantee_expiry_chart,
    guarantee_utilisation_chart,
    liquidity_chart,
    maturity_ladder_chart,
    maturity_profile_chart,
    monthly_interest_chart,
    ratio_histogram,
    scenario_chart,
    stress_headroom_chart,
    yield_curve_chart,
)
from treasury_cockpit.covenants import (
    SimulationSettings,
    base_case,
    build_inputs,
    load_business_plan,
    load_covenants,
    quarterly_interest,
    simulate,
)
from treasury_cockpit.guarantees import TYPE_LABELS as GUARANTEE_LABELS
from treasury_cockpit.guarantees import (
    allocate_pipeline,
    capacity_projection,
    expiry_profile,
    first_shortfall,
    load_guarantees,
    load_lines,
    utilisation,
)
from treasury_cockpit.hedging import (
    InterestRateSwap,
    par_swap_rate,
    sample_payer_swap,
    swap_pv,
)
from treasury_cockpit.interest import analyse_interest, portfolio_flows
from treasury_cockpit.investments import (
    exposures,
    load_counterparties,
    load_investments,
    load_limit_policy,
    maturity_ladder,
    portfolio_summary,
    rebalance,
)
from treasury_cockpit.liquidity import (
    LiquidityPolicy,
    debt_service_by_month,
    load_cash_plan,
    run_stress_tests,
)
from treasury_cockpit.maturity import (
    available_rcf_headroom,
    maturity_profile,
    outstanding_by_instrument,
    refinancing_risk,
)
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


def covenant_tab(settings: Settings) -> None:
    _, curve, _, _ = load_market_data()
    plan = load_business_plan(DATA / "business_plan.csv")
    covenants = load_covenants(DATA / "covenants.csv")
    actual = plan[plan["status"] == "actual"]
    test_start = actual["period_end"].iloc[-1]
    quarters = int((plan["status"] == "budget").sum())

    instruments, schedule = load_schedule(tuple(settings.fixings.items()))
    gross_debt = float(outstanding_by_instrument(schedule, test_start).sum())
    net_debt = gross_debt - settings.cash
    swaps = build_swaps(settings, curve)
    interest = quarterly_interest(instruments, curve, settings.fixings, test_start, quarters, swaps)
    inputs = build_inputs(plan, interest, net_debt)
    budget = base_case(inputs, covenants)

    st.caption(
        f"Last actual quarter {actual['quarter'].iloc[-1]} (net debt = gross debt "
        f"{eur_m(gross_debt)} - cash {eur_m(settings.cash)}), budget "
        f"{budget['quarter'].iloc[0]} to {budget['quarter'].iloc[-1]}. Covenants: "
        + "; ".join(
            f"{c.name} {'≤' if c.direction == 'MAX' else '≥'} {c.limit:.2f}x" for c in covenants
        )
    )
    with st.expander("Simulation settings", expanded=False):
        cols = st.columns(4)
        vol = cols[0].slider("EBITDA volatility (%)", 0, 30, 10, key="ebitda_vol")
        rate_vol = cols[1].slider("Rate volatility (bp per quarter)", 0, 150, 50, step=10)
        delay = cols[2].slider("Late government payment (% per quarter)", 0, 50, 15, step=5)
        paths = cols[3].select_slider("Paths", [1_000, 5_000, 10_000, 50_000], value=10_000)
    sim = simulate(
        inputs,
        covenants,
        SimulationSettings(
            n_paths=paths,
            ebitda_vol=vol / 100,
            rate_vol_bps=rate_vol,
            delay_probability=delay / 100,
        ),
    )
    prob = sim.breach_probability()

    ltm_ebitda = float(actual["ebitda"].tail(4).sum())
    ltm_interest = float(actual["net_interest"].tail(4).sum())
    lev = next(c for c in covenants if c.metric == "NET_DEBT_TO_EBITDA")
    icr = next(c for c in covenants if c.metric == "EBITDA_TO_NET_INTEREST")
    row = st.columns(4)
    row[0].metric(
        f"Leverage {actual['quarter'].iloc[-1]}",
        f"{net_debt / ltm_ebitda:.2f}x",
        help=f"Net debt / LTM EBITDA {eur_m(ltm_ebitda)}. Limit {lev.limit:.2f}x.",
    )
    row[1].metric(
        f"Interest cover {actual['quarter'].iloc[-1]}",
        f"{ltm_ebitda / ltm_interest:.1f}x",
        help=f"LTM EBITDA / LTM net interest. Limit {icr.limit:.2f}x.",
    )
    tightest = budget.loc[budget[f"{lev.covenant_id}_headroom"].idxmin()]
    row[2].metric(
        "Tightest budget headroom",
        f"{tightest[f'{lev.covenant_id}_headroom']:.0%}",
        help=f"{tightest['quarter']}: EBITDA may fall by this share before leverage breaks.",
    )
    row[3].metric(
        "Breach probability (any test)",
        f"{sim.cumulative_breach_probability():.1%}",
        help=f"Share of {paths:,} paths with at least one covenant breach.",
    )

    left, right = st.columns(2)
    with left:
        st.plotly_chart(
            covenant_fan_chart(
                sim.percentiles(lev.metric),
                budget[lev.covenant_id],
                lev.limit,
                "Leverage (net debt / LTM EBITDA)",
            ),
            use_container_width=True,
        )
    with right:
        names = {c.covenant_id: c.name for c in covenants} | {"ANY": "Any covenant"}
        st.plotly_chart(breach_probability_chart(prob, names), use_container_width=True)

    worst = prob["ANY"].idxmax()
    k = sim.quarters.index(worst)
    left, right = st.columns(2)
    with left:
        st.plotly_chart(
            ratio_histogram(
                sim.ratios[lev.metric][:, k], lev.limit, f"Leverage distribution {worst}"
            ),
            use_container_width=True,
        )
    with right:
        st.markdown("**Budget case per test date**")
        table = budget.copy()
        table[["ltm_ebitda", "ltm_net_interest", "net_debt"]] /= 1e6
        table["p_breach"] = prob["ANY"].to_numpy() * 100
        st.dataframe(
            table.drop(columns=["test_date"]),
            hide_index=True,
            use_container_width=True,
            column_config={
                "quarter": "Quarter",
                "ltm_ebitda": st.column_config.NumberColumn("LTM EBITDA (m)", format="%.0f"),
                "ltm_net_interest": st.column_config.NumberColumn(
                    "LTM interest (m)", format="%.1f"
                ),
                "net_debt": st.column_config.NumberColumn("Net debt (m)", format="%.0f"),
                "LEV": st.column_config.NumberColumn("Leverage", format="%.2fx"),
                "LEV_headroom": st.column_config.NumberColumn("Headroom", format="percent"),
                "ICR": st.column_config.NumberColumn("Int. cover", format="%.1fx"),
                "ICR_headroom": st.column_config.NumberColumn("Headroom ", format="percent"),
                "p_breach": st.column_config.NumberColumn("P(breach) %", format="%.2f"),
            },
        )
    st.caption(
        "Seasonality: net debt peaks in Q2/Q3 (dividend, government customers pay in Q4). "
        "Model: AR(1) EBITDA shocks, random-walk rate shifts on the hedged portfolio, "
        "late government payments that reverse after one quarter. No equity cure."
    )


def liquidity_tab(settings: Settings) -> None:
    _, curve, _, _ = load_market_data()
    plan = load_cash_plan(DATA / "cash_plan.csv")
    instruments, _ = load_schedule(tuple(settings.fixings.items()))
    swaps = build_swaps(settings, curve)
    start = plan.index[0].start_time.date()

    def debt_service(shift: float) -> pd.DataFrame:
        loans, swap_flows = portfolio_flows(instruments, curve, settings.fixings, swaps, shift)
        return debt_service_by_month(loans, swap_flows, start, len(plan))

    minimum = st.columns(4)[0].number_input(
        "Minimum operating cash (EUR m)", min_value=0.0, value=100.0, step=25.0, key="min_cash"
    )
    rcf = available_rcf_headroom(instruments, settings.as_of)
    policy = LiquidityPolicy(settings.cash, rcf, minimum * 1e6)
    summary, forecasts = run_stress_tests(plan, debt_service, policy)
    base = forecasts["BASE"]

    worst = summary["min_headroom"].idxmin()
    row = st.columns(4)
    row[0].metric(
        "Liquidity reserve today",
        eur_m(settings.cash + rcf),
        help=f"Cash {eur_m(settings.cash)} + undrawn RCF {eur_m(rcf)}",
    )
    row[1].metric(
        "Lowest headroom (budget)",
        eur_m(summary.loc["BASE", "min_headroom"]),
        help=f"In {summary.loc['BASE', 'trough_month']}, after minimum cash.",
    )
    row[2].metric("Peak extra RCF drawing (budget)", eur_m(summary.loc["BASE", "max_rcf_drawn"]))
    row[3].metric(
        "Worst stress: lowest headroom",
        eur_m(summary.loc[worst, "min_headroom"]),
        help=f"{summary.loc[worst, 'scenario']} in {summary.loc[worst, 'trough_month']}",
    )
    if summary["shortfall"].any():
        failing = ", ".join(summary.loc[summary["shortfall"], "scenario"])
        st.error(f"Liquidity shortfall in: {failing}. Additional funding needed.")
    else:
        st.success("Liquidity is sufficient in all stress scenarios (cash + RCF).")

    left, right = st.columns(2)
    with left:
        st.plotly_chart(liquidity_chart(base, policy.minimum_cash), use_container_width=True)
    with right:
        names = summary["scenario"].to_dict()
        st.plotly_chart(stress_headroom_chart(forecasts, names), use_container_width=True)

    st.subheader("Stress tests")
    table = summary.reset_index(drop=True).copy()
    money = ["min_headroom", "headroom_end", "max_rcf_drawn", "cash_end", "impact_min"]
    table[money] /= 1e6
    st.dataframe(
        table[
            [
                "scenario",
                "description",
                "min_headroom",
                "trough_month",
                "impact_min",
                "headroom_end",
                "max_rcf_drawn",
            ]
        ],
        hide_index=True,
        use_container_width=True,
        column_config={
            "scenario": "Scenario",
            "description": st.column_config.TextColumn("What happens", width="large"),
            "min_headroom": st.column_config.NumberColumn("Lowest headroom (m)", format="%.0f"),
            "trough_month": "Month",
            "impact_min": st.column_config.NumberColumn("vs. budget (m)", format="%+.0f"),
            "headroom_end": st.column_config.NumberColumn("Headroom Dec (m)", format="%.0f"),
            "max_rcf_drawn": st.column_config.NumberColumn("Max. extra RCF (m)", format="%.0f"),
        },
    )
    with st.expander("Monthly cash flow (budget)"):
        monthly = base.copy()
        monthly.index = monthly.index.astype(str)
        st.dataframe((monthly / 1e6).round(1).T, use_container_width=True)
    st.caption(
        "Cash basis. Maturities are not refinanced (shows the funding need, e.g. the "
        "Schuldschein tranche in June). The RCF is drawn whenever cash would fall below the "
        "minimum and repaid when cash comes in."
    )


def guarantee_tab(settings: Settings) -> None:
    lines = load_lines(DATA / "guarantee_lines.csv")
    guarantees = load_guarantees(DATA / "guarantees.csv", lines)
    pipeline = load_guarantees(DATA / "guarantee_pipeline.csv")
    on = settings.as_of
    table = utilisation(lines, guarantees, on)
    renew = st.checkbox("Assume all lines are renewed at maturity", value=False, key="renew")
    projection = capacity_projection(lines, guarantees, pipeline, on, renew_lines=renew)
    allocation = allocate_pipeline(lines, guarantees, pipeline)

    total_limit, used = float(table["limit"].sum()), float(table["used"].sum())
    row = st.columns(4)
    row[0].metric("Guarantee lines", eur_m(total_limit), help=f"{len(lines)} banks and insurers")
    row[1].metric(
        "Used",
        eur_m(used),
        help=f"{used / total_limit:.0%} of all lines; {len(guarantees)} guarantees",
    )
    row[2].metric("Guarantee fees p.a.", eur_m(float(table["annual_fee"].sum()), 1))
    row[3].metric(
        "Pipeline not placeable",
        eur_m(float(allocation["unallocated"].sum())),
        help="Pipeline guarantees that run longer than any line with free capacity.",
    )

    expiring = lines[lines["line_maturity"] <= add_months(on, 12)]
    for _, line in expiring.iterrows():
        st.warning(
            f"{line['bank']}: line of {eur_m(line['limit'])} matures on "
            f"{line['line_maturity']:%d %b %Y}. Start the renewal now."
        )
    shortfall = first_shortfall(projection, "headroom_full")
    if shortfall:
        st.error(f"If all pipeline orders are won, guarantee lines run out in {shortfall}.")

    left, right = st.columns(2)
    with left:
        st.plotly_chart(
            guarantee_utilisation_chart(table, GUARANTEE_LABELS), use_container_width=True
        )
    with right:
        st.plotly_chart(guarantee_capacity_chart(projection), use_container_width=True)

    left, right = st.columns(2)
    with left:
        st.plotly_chart(
            guarantee_expiry_chart(expiry_profile(guarantees, on), GUARANTEE_LABELS),
            use_container_width=True,
        )
    with right:
        st.markdown("**Pipeline: new guarantees for expected orders**")
        pipe = allocation.copy()
        pipe["type"] = pipe["guarantee_type"].map(GUARANTEE_LABELS)
        pipe[["amount", "unallocated"]] /= 1e6
        st.dataframe(
            pipe[
                [
                    "programme",
                    "type",
                    "amount",
                    "probability",
                    "expiry_date",
                    "banks",
                    "unallocated",
                ]
            ],
            hide_index=True,
            use_container_width=True,
            column_config={
                "programme": "Programme",
                "type": "Type",
                "amount": st.column_config.NumberColumn("EUR m", format="%.0f"),
                "probability": st.column_config.NumberColumn("P(win)", format="percent"),
                "expiry_date": "Runs until",
                "banks": "Placed with",
                "unallocated": st.column_config.NumberColumn("Not placeable (m)", format="%.0f"),
            },
        )

    st.subheader("Lines per bank")
    view = table.reset_index()
    view[["limit", "used", "headroom", "annual_fee"]] /= 1e6
    st.dataframe(
        view[
            [
                "bank",
                "limit",
                "used",
                "headroom",
                "utilisation",
                "fee_bps",
                "annual_fee",
                "line_maturity",
            ]
        ],
        hide_index=True,
        use_container_width=True,
        column_config={
            "bank": "Bank / insurer",
            "limit": st.column_config.NumberColumn("Limit (m)", format="%.0f"),
            "used": st.column_config.NumberColumn("Used (m)", format="%.0f"),
            "headroom": st.column_config.NumberColumn("Free (m)", format="%.0f"),
            "utilisation": st.column_config.ProgressColumn(
                "Utilisation", format="percent", min_value=0, max_value=1
            ),
            "fee_bps": st.column_config.NumberColumn("Fee (bp p.a.)", format="%d"),
            "annual_fee": st.column_config.NumberColumn("Fees p.a. (m)", format="%.2f"),
            "line_maturity": "Line matures",
        },
    )
    with st.expander(f"All {len(guarantees)} guarantees"):
        st.dataframe(guarantees, hide_index=True, use_container_width=True)


def investment_tab(settings: Settings) -> None:
    _, curve, _, _ = load_market_data()
    counterparties = load_counterparties(DATA / "counterparties.csv")
    policy = load_limit_policy(DATA / "limit_policy.csv")
    investments = load_investments(DATA / "investments.csv", counterparties)
    on = settings.as_of

    cols = st.columns(3)
    notches = cols[0].slider("Downgrade banks by (notches)", 0, 3, 0, key="notches")
    banks = counterparties.index[counterparties["counterparty_type"] == "BANK"]
    scope = cols[1].selectbox(
        "Downgrade applies to", ["All banks", *counterparties.loc[banks, "name"]], key="scope"
    )
    rate_move = cols[2].slider("Rate move for swap valuation (bp)", -200, 200, 0, step=50)

    swaps = build_swaps(settings, curve)
    shifted = curve.shifted(rate_move)
    provider = euribor_forward_provider(curve, settings.fixings, rate_move)
    mtm = sum(swap_pv(s, provider, shifted, on) for s in swaps)
    swap_bank = "ALPHA"  # the Term Loan A agent is the hedge counterparty

    if scope == "All banks":
        shift = dict.fromkeys(banks, notches)
    else:
        target = counterparties.index[counterparties["name"] == scope][0]
        shift = {target: notches}
    table = exposures(counterparties, investments, policy, on, {swap_bank: mtm}, shift)
    summary = portfolio_summary(table)

    row = st.columns(4)
    row[0].metric(
        "Cash investments",
        eur_m(summary["investments"]),
        help=f"Exposure incl. derivatives: {eur_m(summary['exposure'], 1)}",
    )
    row[1].metric(
        "Average yield",
        f"{summary['average_yield']:.2%}",
        help=f"3M Euribor: {settings.fixings['EURIBOR_3M']:.2%}",
    )
    row[2].metric(
        "Average rating",
        summary["average_rating"],
        help=f"Largest counterparty share {summary['largest_share']:.0%}",
    )
    row[3].metric(
        "Policy breaches",
        str(summary["breaches"]),
        help=(
            f"Limit excess {eur_m(summary['limit_excess'])}, deposits longer than allowed "
            f"{eur_m(summary['tenor_breach'])}"
        ),
    )
    if summary["breaches"]:
        st.error(
            f"Policy breached by {summary['breaches']} counterparty(ies): limit excess "
            f"{eur_m(summary['limit_excess'])}, tenor breaches {eur_m(summary['tenor_breach'])}."
        )
    else:
        st.success("All counterparties are within limit and tenor.")

    left, right = st.columns([3, 2])
    with left:
        st.plotly_chart(counterparty_exposure_chart(table), use_container_width=True)
    with right:
        st.plotly_chart(
            maturity_ladder_chart(maturity_ladder(investments, on)), use_container_width=True
        )

    st.subheader("Counterparties")
    view = table.reset_index(drop=True)
    money = [
        "limit",
        "investments",
        "derivatives",
        "exposure",
        "headroom",
        "limit_excess",
        "tenor_breach",
    ]
    view[money] /= 1e6
    st.dataframe(
        view[
            [
                "name",
                "rating",
                "stressed_rating",
                "limit",
                "max_tenor_months",
                "investments",
                "derivatives",
                "utilisation",
                "limit_excess",
                "tenor_breach",
            ]
        ],
        hide_index=True,
        use_container_width=True,
        column_config={
            "name": "Counterparty",
            "rating": "Rating",
            "stressed_rating": "After downgrade",
            "limit": st.column_config.NumberColumn("Limit (m)", format="%.0f"),
            "max_tenor_months": st.column_config.NumberColumn("Max. tenor (M)", format="%d"),
            "investments": st.column_config.NumberColumn("Investments (m)", format="%.1f"),
            "derivatives": st.column_config.NumberColumn("Derivatives (m)", format="%.1f"),
            "utilisation": st.column_config.ProgressColumn(
                "Utilisation", format="percent", min_value=0, max_value=1
            ),
            "limit_excess": st.column_config.NumberColumn("Excess (m)", format="%.1f"),
            "tenor_breach": st.column_config.NumberColumn("Tenor breach (m)", format="%.1f"),
        },
    )
    moves = rebalance(table)
    if len(moves):
        st.markdown("**Proposed reallocation of limit excesses**")
        names = counterparties["name"].to_dict()
        moves["from"] = moves["from"].map(names)
        moves["to"] = moves["to"].map(names).fillna("no headroom left")
        moves["amount"] /= 1e6
        st.dataframe(
            moves,
            hide_index=True,
            column_config={
                "from": "Move from",
                "to": "Move to",
                "amount": st.column_config.NumberColumn("EUR m", format="%.1f"),
            },
        )
    with st.expander("Limit policy"):
        st.dataframe(
            policy.drop(columns="rank").assign(limit=policy["limit"] / 1e6),
            hide_index=True,
            column_config={
                "min_rating": "Minimum rating",
                "limit": st.column_config.NumberColumn("Limit (EUR m)", format="%.0f"),
                "max_tenor_months": "Max. tenor (months)",
            },
        )
    st.caption(
        "Investments as of the reporting date (EUR 300m, matching free cash). Swap market "
        "value counts as exposure to the hedge bank only when positive for the company."
    )


def main() -> None:
    st.set_page_config(page_title="Treasury Cockpit", layout="wide")
    st.title("Corporate Treasury Cockpit")
    st.caption("Musterkonzern AG (fictitious) · synthetic data · not investment advice")

    settings = sidebar()
    tabs = st.tabs(
        [
            "1 · Financing portfolio",
            "2 · Interest rates",
            "3 · Covenants",
            "4 · Liquidity",
            "5 · Guarantees",
            "6 · Investments",
        ]
    )
    with tabs[0]:
        financing_tab(settings)
    with tabs[1]:
        interest_tab(settings)
    with tabs[2]:
        covenant_tab(settings)
    with tabs[3]:
        liquidity_tab(settings)
    with tabs[4]:
        guarantee_tab(settings)
    with tabs[5]:
        investment_tab(settings)


main()
