"""Corporate Treasury Cockpit for the fictitious Musterkonzern AG.

All data in this package is synthetic. Nothing here reflects internal data of any
real company or bank.
"""

from treasury_cockpit.business_calendar import BusinessDayConvention, adjust, is_business_day
from treasury_cockpit.daycount import DayCount, year_fraction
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
from treasury_cockpit.maturity import RefinancingRisk, maturity_profile, refinancing_risk
from treasury_cockpit.portfolio import load_portfolio, portfolio_to_frame
from treasury_cockpit.schedule import (
    build_portfolio_schedule,
    build_schedule,
    flat_rate_provider,
)

__all__ = [
    "Amortization",
    "BusinessDayConvention",
    "DayCount",
    "FixedRate",
    "FloatingRate",
    "Frequency",
    "Instrument",
    "InstrumentType",
    "RateType",
    "RefinancingRisk",
    "RevolvingCreditFacility",
    "adjust",
    "build_portfolio_schedule",
    "build_schedule",
    "flat_rate_provider",
    "is_business_day",
    "load_portfolio",
    "maturity_profile",
    "portfolio_to_frame",
    "refinancing_risk",
    "year_fraction",
]

__version__ = "0.2.0"
