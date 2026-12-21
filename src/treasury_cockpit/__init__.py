"""Corporate Treasury Cockpit for the fictitious Musterkonzern AG.

All data in this package is synthetic. Nothing here reflects internal data of any
real company or bank.
"""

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
from treasury_cockpit.portfolio import load_portfolio, portfolio_to_frame

__all__ = [
    "Amortization",
    "DayCount",
    "FixedRate",
    "FloatingRate",
    "Frequency",
    "Instrument",
    "InstrumentType",
    "RateType",
    "RevolvingCreditFacility",
    "load_portfolio",
    "portfolio_to_frame",
    "year_fraction",
]

__version__ = "0.1.0"
