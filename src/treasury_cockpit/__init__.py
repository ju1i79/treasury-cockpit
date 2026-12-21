"""Corporate Treasury Cockpit for the fictitious Musterkonzern AG.

All data in this package is synthetic. Nothing here reflects internal data of any
real company or bank.
"""

from treasury_cockpit.business_calendar import BusinessDayConvention, adjust, is_business_day
from treasury_cockpit.covenants import (
    Covenant,
    SimulationSettings,
    base_case,
    load_covenants,
    simulate,
)
from treasury_cockpit.daycount import DayCount, year_fraction
from treasury_cockpit.guarantees import (
    allocate_pipeline,
    capacity_projection,
    load_guarantees,
    load_lines,
    utilisation,
)
from treasury_cockpit.hedging import InterestRateSwap, par_swap_rate, swap_pv, swap_schedule
from treasury_cockpit.instruments import (
    Amortization,
    FixedRate,
    FloatingRate,
    Frequency,
    Instrument,
    InstrumentType,
    RateType,
    RevolvingCreditFacility,
)
from treasury_cockpit.interest import accrued_by_month, analyse_interest, rate_scenarios
from treasury_cockpit.investments import (
    exposures,
    load_counterparties,
    load_investments,
    load_limit_policy,
    portfolio_summary,
    rebalance,
)
from treasury_cockpit.liquidity import (
    LiquidityPolicy,
    StressScenario,
    liquidity_forecast,
    run_stress_tests,
)
from treasury_cockpit.maturity import RefinancingRisk, maturity_profile, refinancing_risk
from treasury_cockpit.portfolio import load_portfolio, portfolio_to_frame
from treasury_cockpit.reporting import write_interest_report
from treasury_cockpit.schedule import (
    build_portfolio_schedule,
    build_schedule,
    flat_rate_provider,
)
from treasury_cockpit.yield_curve import (
    NelsonSiegelSvensson,
    YieldCurve,
    euribor_forward_provider,
    fit_nss,
    load_curve_csv,
)

__all__ = [
    "Amortization",
    "BusinessDayConvention",
    "Covenant",
    "DayCount",
    "FixedRate",
    "FloatingRate",
    "Frequency",
    "Instrument",
    "InstrumentType",
    "InterestRateSwap",
    "LiquidityPolicy",
    "NelsonSiegelSvensson",
    "RateType",
    "RefinancingRisk",
    "RevolvingCreditFacility",
    "SimulationSettings",
    "StressScenario",
    "YieldCurve",
    "accrued_by_month",
    "adjust",
    "allocate_pipeline",
    "analyse_interest",
    "base_case",
    "build_portfolio_schedule",
    "build_schedule",
    "capacity_projection",
    "euribor_forward_provider",
    "exposures",
    "fit_nss",
    "flat_rate_provider",
    "is_business_day",
    "liquidity_forecast",
    "load_counterparties",
    "load_covenants",
    "load_curve_csv",
    "load_guarantees",
    "load_investments",
    "load_limit_policy",
    "load_lines",
    "load_portfolio",
    "maturity_profile",
    "par_swap_rate",
    "portfolio_summary",
    "portfolio_to_frame",
    "rate_scenarios",
    "rebalance",
    "refinancing_risk",
    "run_stress_tests",
    "simulate",
    "swap_pv",
    "swap_schedule",
    "utilisation",
    "write_interest_report",
    "year_fraction",
]

__version__ = "1.0.0"
