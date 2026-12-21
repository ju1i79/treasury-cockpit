"""Interest and repayment schedules for financing instruments.

Schedule construction (market standard for EUR loans, Schuldschein and bonds):

1. Period end dates are rolled **backwards from maturity** in steps of
   ``12 / frequency`` months. An irregular period, if any, is a short first
   period (front stub). If maturity is a month-end date the end-of-month rule
   applies (31 Mar -> 30 Sep -> 31 Mar).
2. Payment dates are adjusted with **Modified Following** on the TARGET2 calendar.
3. Accrual periods:
   * floating instruments accrue on **adjusted** dates (loan market practice);
   * fixed instruments accrue on **unadjusted** dates (bond / Schuldschein
     practice), so every regular coupon is identical.
4. Euribor is fixed **two TARGET2 business days** before the start of each
   interest period. The all-in rate is ``max(index, floor) + spread``.
5. Linear amortisation repays equal principal amounts at every period end.

Projected floating rates come from a ``RateProvider``. Module 1 uses flat
assumptions; Module 2 replaces them with forwards from a fitted yield curve.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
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
from treasury_cockpit.instruments import (
    Amortization,
    FixedRate,
    FloatingRate,
    Instrument,
    RevolvingCreditFacility,
)

RateProvider = Callable[[str, date], float]
"""Function ``(index, fixing_date) -> index rate as decimal``."""

FIXING_LAG_BUSINESS_DAYS = 2

SCHEDULE_COLUMNS: tuple[str, ...] = (
    "instrument_id",
    "instrument_type",
    "period_start",
    "period_end",
    "payment_date",
    "fixing_date",
    "year_fraction",
    "outstanding",
    "index_rate",
    "all_in_rate",
    "interest",
    "commitment_fee",
    "principal",
    "total_cashflow",
)


def flat_rate_provider(rates: Mapping[str, float]) -> RateProvider:
    """Return a provider that projects a constant rate per index.

    Args:
        rates: Mapping index -> rate as decimal, e.g. ``{"EURIBOR_3M": 0.021}``.
    """

    def provider(index: str, fixing_date: date) -> float:  # fixing_date unused: flat curve
        try:
            return rates[index]
        except KeyError as exc:
            raise KeyError(f"no rate assumption for index {index!r}") from exc

    return provider


def unadjusted_period_ends(instrument: Instrument) -> list[date]:
    """Unadjusted period end dates, rolled backwards from maturity."""
    step = 12 // int(instrument.frequency)
    eom = is_month_end(instrument.maturity_date)
    ends: list[date] = []
    k = 0
    while True:
        # Always roll from maturity (not from the previous date) to avoid day drift.
        candidate = add_months(instrument.maturity_date, -k * step, end_of_month=eom)
        if candidate <= instrument.start_date:
            break
        ends.append(candidate)
        k += 1
    return sorted(ends)


def _accrual(instrument: Instrument, start: date, end: date, regular_start: date) -> float:
    """Year fraction for one period; ICMA needs the regular reference period."""
    if instrument.day_count is DayCount.ACT_ACT_ICMA:
        return year_fraction(
            start,
            end,
            instrument.day_count,
            ref_start=regular_start,
            ref_end=end,
            frequency=int(instrument.frequency),
        )
    return year_fraction(start, end, instrument.day_count)


def build_schedule(
    instrument: Instrument,
    rate_provider: RateProvider | None = None,
    convention: BusinessDayConvention = BusinessDayConvention.MODIFIED_FOLLOWING,
) -> pd.DataFrame:
    """Full-life cash flow schedule of one instrument.

    For an RCF the currently drawn amount is assumed constant until maturity
    and repaid at maturity; the commitment fee accrues on the undrawn amount.

    Args:
        instrument: The instrument.
        rate_provider: Required for floating instruments.
        convention: Business day convention for payment dates.

    Returns:
        DataFrame with :data:`SCHEDULE_COLUMNS`, one row per interest period.
        Amounts are positive numbers (outflows from the borrower's perspective).
    """
    floating = isinstance(instrument.coupon, FloatingRate)
    if floating and rate_provider is None:
        raise ValueError(f"{instrument.instrument_id}: rate_provider required for floating rate")

    is_rcf = isinstance(instrument, RevolvingCreditFacility)
    ends = unadjusted_period_ends(instrument)
    step = 12 // int(instrument.frequency)
    eom = is_month_end(instrument.maturity_date)

    outstanding = instrument.drawn_amount if is_rcf else instrument.notional
    undrawn = instrument.undrawn_amount if is_rcf else 0.0
    linear_principal = (
        outstanding / len(ends) if instrument.amortization is Amortization.LINEAR else 0.0
    )

    rows: list[dict[str, object]] = []
    previous_end = instrument.start_date
    for i, unadj_end in enumerate(ends):
        unadj_start = previous_end
        regular_start = add_months(unadj_end, -step, end_of_month=eom)
        payment_date = adjust(unadj_end, convention)

        if floating:
            accrual_start = instrument.start_date if i == 0 else adjust(unadj_start, convention)
            accrual_end = payment_date
        else:
            accrual_start, accrual_end = unadj_start, unadj_end
        yf = _accrual(instrument, accrual_start, accrual_end, regular_start)

        coupon = instrument.coupon
        if isinstance(coupon, FixedRate):
            fixing_date = None
            index_rate = None
            all_in = coupon.rate
        else:
            assert rate_provider is not None
            fixing_date = add_business_days(accrual_start, -FIXING_LAG_BUSINESS_DAYS)
            index_rate = rate_provider(coupon.index, fixing_date)
            floored = index_rate if coupon.floor is None else max(index_rate, coupon.floor)
            all_in = floored + coupon.spread_bps / 10_000

        interest = outstanding * all_in * yf
        fee = 0.0
        if is_rcf:
            assert isinstance(instrument, RevolvingCreditFacility)
            fee = undrawn * instrument.commitment_fee_bps / 10_000 * yf

        is_last = i == len(ends) - 1
        principal = outstanding if is_last else linear_principal

        rows.append(
            {
                "instrument_id": instrument.instrument_id,
                "instrument_type": instrument.instrument_type.value,
                "period_start": accrual_start,
                "period_end": accrual_end,
                "payment_date": payment_date,
                "fixing_date": fixing_date,
                "year_fraction": yf,
                "outstanding": outstanding,
                "index_rate": index_rate,
                "all_in_rate": all_in,
                "interest": interest,
                "commitment_fee": fee,
                "principal": principal,
                "total_cashflow": interest + fee + principal,
            }
        )
        outstanding -= principal
        previous_end = unadj_end

    return pd.DataFrame(rows, columns=list(SCHEDULE_COLUMNS))


def build_portfolio_schedule(
    instruments: Sequence[Instrument],
    rate_provider: RateProvider | None = None,
    convention: BusinessDayConvention = BusinessDayConvention.MODIFIED_FOLLOWING,
) -> pd.DataFrame:
    """Concatenate the schedules of all instruments, sorted by payment date."""
    frames = [build_schedule(inst, rate_provider, convention) for inst in instruments]
    return pd.concat(frames, ignore_index=True).sort_values(
        ["payment_date", "instrument_id"], ignore_index=True
    )
