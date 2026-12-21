"""Interest rate swaps for hedging floating-rate debt.

A **payer swap** pays a fixed rate and receives Euribor. Combined with a Euribor loan
of the same notional, the floating payments cancel and the borrower is left with
``fixed swap rate + loan margin``: the loan is synthetically converted to fixed.

EUR market standard (vanilla IRS against 6M Euribor):

* fixed leg: annual, 30/360;
* floating leg: semi-annual, ACT/360, 6M Euribor fixed two TARGET2 days before
  period start, **no floor** (the hedged loan usually has a 0 % floor, which leaves
  a small mismatch if Euribor turns negative);
* both legs roll backwards from maturity, Modified Following on TARGET2, accrual on
  adjusted dates.

Valuation discounts on the fitted government curve. Strictly, collateralised swaps
are discounted on ESTR; the difference is small for this purpose and documented in
``docs/CONVENTIONS.md``.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date

import pandas as pd

from treasury_cockpit.business_calendar import (
    BusinessDayConvention,
    add_business_days,
    add_months,
    adjust,
    is_month_end,
)
from treasury_cockpit.daycount import DayCount, year_fraction
from treasury_cockpit.schedule import FIXING_LAG_BUSINESS_DAYS, RateProvider
from treasury_cockpit.yield_curve import YieldCurve

SWAP_COLUMNS: tuple[str, ...] = (
    "instrument_id",
    "instrument_type",
    "leg",
    "period_start",
    "period_end",
    "payment_date",
    "fixing_date",
    "year_fraction",
    "rate",
    "interest",
)
"""``interest`` is the payment from the company's view: positive = paid, negative = received."""


@dataclass(frozen=True, slots=True)
class InterestRateSwap:
    """Vanilla EUR interest rate swap.

    Args:
        swap_id: Identifier.
        notional: Notional in EUR.
        start_date: Effective date.
        maturity_date: Final maturity.
        fixed_rate: Fixed rate as decimal.
        payer: ``True`` = company pays fixed and receives floating (hedges floating debt).
        index: Floating reference rate.
        fixed_frequency: Fixed leg payments per year.
        float_frequency: Floating leg payments per year (must match the index tenor).
    """

    swap_id: str
    notional: float
    start_date: date
    maturity_date: date
    fixed_rate: float
    payer: bool = True
    index: str = "EURIBOR_6M"
    fixed_frequency: int = 1
    float_frequency: int = 2

    def __post_init__(self) -> None:
        if self.notional <= 0:
            raise ValueError(f"{self.swap_id}: notional must be positive")
        if self.maturity_date <= self.start_date:
            raise ValueError(f"{self.swap_id}: maturity must be after start date")
        tenor = {"EURIBOR_3M": 3, "EURIBOR_6M": 6, "EURIBOR_12M": 12}.get(self.index)
        if tenor is None or tenor * self.float_frequency != 12:
            raise ValueError(f"{self.swap_id}: {self.index} does not match float frequency")

    def with_fixed_rate(self, rate: float) -> InterestRateSwap:
        return replace(self, fixed_rate=rate)


def _periods(start: date, maturity: date, frequency: int) -> list[tuple[date, date]]:
    """Adjusted (start, end) accrual periods, rolled backwards from maturity."""
    step = 12 // frequency
    eom = is_month_end(maturity)
    ends: list[date] = []
    k = 0
    while (candidate := add_months(maturity, -k * step, end_of_month=eom)) > start:
        ends.append(candidate)
        k += 1
    ends.sort()
    mf = BusinessDayConvention.MODIFIED_FOLLOWING
    starts = [start, *ends[:-1]]
    return [(adjust(s, mf), adjust(e, mf)) for s, e in zip(starts, ends, strict=True)]


def swap_schedule(swap: InterestRateSwap, rate_provider: RateProvider) -> pd.DataFrame:
    """Cash flows of both legs from the company's perspective (see :data:`SWAP_COLUMNS`)."""
    sign_fixed = 1.0 if swap.payer else -1.0
    rows: list[dict[str, object]] = []
    for start, end in _periods(swap.start_date, swap.maturity_date, swap.fixed_frequency):
        yf = year_fraction(start, end, DayCount.THIRTY_360)
        rows.append(
            {
                "leg": "FIXED",
                "period_start": start,
                "period_end": end,
                "payment_date": end,
                "fixing_date": None,
                "year_fraction": yf,
                "rate": swap.fixed_rate,
                "interest": sign_fixed * swap.notional * swap.fixed_rate * yf,
            }
        )
    for start, end in _periods(swap.start_date, swap.maturity_date, swap.float_frequency):
        yf = year_fraction(start, end, DayCount.ACT_360)
        fixing_date = add_business_days(start, -FIXING_LAG_BUSINESS_DAYS)
        rate = rate_provider(swap.index, fixing_date)
        rows.append(
            {
                "leg": "FLOAT",
                "period_start": start,
                "period_end": end,
                "payment_date": end,
                "fixing_date": fixing_date,
                "year_fraction": yf,
                "rate": rate,
                "interest": -sign_fixed * swap.notional * rate * yf,
            }
        )
    frame = pd.DataFrame(rows)
    frame.insert(0, "instrument_type", "SWAP")
    frame.insert(0, "instrument_id", swap.swap_id)
    return frame[list(SWAP_COLUMNS)].sort_values(["payment_date", "leg"], ignore_index=True)


def swap_pv(
    swap: InterestRateSwap, rate_provider: RateProvider, curve: YieldCurve, as_of: date
) -> float:
    """Present value for the company (positive = asset) of payments after ``as_of``."""
    flows = swap_schedule(swap, rate_provider)
    future = flows[flows["payment_date"] > as_of]
    dfs = future["payment_date"].map(curve.discount_factor) / curve.discount_factor(as_of)
    # ``interest`` is positive when paid, so the value to the company is its negative.
    return float(-(future["interest"] * dfs).sum())


def par_swap_rate(swap: InterestRateSwap, rate_provider: RateProvider, curve: YieldCurve) -> float:
    """Fixed rate that gives the swap a value of zero at the curve date."""
    as_of = curve.curve_date
    flows = swap_schedule(swap.with_fixed_rate(0.0), rate_provider)
    flows = flows[flows["payment_date"] > as_of]
    dfs = flows["payment_date"].map(curve.discount_factor)
    floating = flows["leg"] == "FLOAT"
    pv_float = float(
        (flows.loc[floating, "rate"] * flows.loc[floating, "year_fraction"] * dfs[floating]).sum()
    )
    annuity = float((flows.loc[~floating, "year_fraction"] * dfs[~floating]).sum())
    if annuity == 0:
        raise ValueError("swap has no fixed payments after the curve date")
    return pv_float / annuity


def sample_payer_swap(
    rate_provider: RateProvider,
    curve: YieldCurve,
    notional: float = 200_000_000,
    start_date: date = date(2027, 3, 31),
    maturity_date: date = date(2030, 3, 31),
) -> InterestRateSwap:
    """Payer swap hedging part of Term Loan A, struck at today's par rate (rounded to 0.1 bp).

    It starts with the Term Loan A interest period beginning 31 Mar 2027 and ends with the
    loan, so swap and loan fix on the same dates.
    """
    swap = InterestRateSwap("IRS-TLA-2027", notional, start_date, maturity_date, 0.0)
    return swap.with_fixed_rate(round(par_swap_rate(swap, rate_provider, curve), 5))
