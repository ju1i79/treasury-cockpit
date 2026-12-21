"""Maturity profile and refinancing risk metrics.

Treasury view: the refinancing risk of a debt portfolio is driven by *how much*
matures *when*, compared with the liquidity available to repay it.

Metrics:

* **Gross debt**: outstanding principal at the reporting date (RCF: drawn amount).
* **Weighted average maturity (WAM)**: ``sum(principal_i * t_i) / sum(principal_i)``
  over all future repayments, ``t`` in years (ACT/365F). Amortisation is captured
  because each repayment is weighted with its own date.
* **Maturities within 12 / 24 months** and their share of gross debt.
* **Maturity wall**: the calendar year with the highest repayments.
* **Liquidity coverage of 12M maturities**: ``(cash + undrawn committed RCF) /
  maturities within 12 months``. RCF headroom only counts if the facility itself
  runs longer than 12 months, otherwise it cannot be relied upon for refinancing.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

import pandas as pd

from treasury_cockpit.business_calendar import add_months
from treasury_cockpit.instruments import Instrument, RevolvingCreditFacility


def _future_repayments(schedule: pd.DataFrame, as_of: date) -> pd.DataFrame:
    """Rows with a principal payment strictly after ``as_of``."""
    mask = (schedule["payment_date"] > as_of) & (schedule["principal"] > 0)
    return schedule.loc[mask]


def outstanding_by_instrument(schedule: pd.DataFrame, as_of: date) -> pd.Series:
    """Outstanding principal per instrument at ``as_of`` (sum of future repayments)."""
    future = _future_repayments(schedule, as_of)
    return future.groupby("instrument_id")["principal"].sum()


def maturity_profile(schedule: pd.DataFrame, as_of: date) -> pd.DataFrame:
    """Future principal repayments per calendar year and instrument type.

    Returns:
        DataFrame indexed by year, one column per instrument type plus ``total``.
    """
    future = _future_repayments(schedule, as_of).copy()
    future["year"] = [d.year for d in future["payment_date"]]
    profile = future.pivot_table(
        index="year",
        columns="instrument_type",
        values="principal",
        aggfunc="sum",
        fill_value=0.0,
    )
    profile.columns.name = None
    profile["total"] = profile.sum(axis=1)
    return profile


@dataclass(frozen=True, slots=True)
class RefinancingRisk:
    """Refinancing risk key figures at a reporting date (amounts in EUR)."""

    as_of: date
    gross_debt: float
    wam_years: float
    maturing_12m: float
    maturing_24m: float
    share_12m: float
    share_24m: float
    maturity_wall_year: int
    maturity_wall_amount: float
    maturity_wall_share: float
    cash: float
    available_rcf: float
    liquidity_coverage_12m: float


def available_rcf_headroom(instruments: Sequence[Instrument], as_of: date) -> float:
    """Undrawn RCF commitments that are still available 12 months after ``as_of``."""
    horizon = add_months(as_of, 12)
    return sum(
        inst.undrawn_amount
        for inst in instruments
        if isinstance(inst, RevolvingCreditFacility)
        and inst.is_active(as_of)
        and inst.maturity_date > horizon
    )


def refinancing_risk(
    schedule: pd.DataFrame,
    instruments: Sequence[Instrument],
    as_of: date,
    cash: float = 0.0,
) -> RefinancingRisk:
    """Compute refinancing risk metrics.

    Args:
        schedule: Output of :func:`build_portfolio_schedule`.
        instruments: The instruments behind ``schedule`` (for RCF headroom).
        as_of: Reporting date.
        cash: Freely available cash and cash equivalents.
    """
    if cash < 0:
        raise ValueError("cash must not be negative")
    future = _future_repayments(schedule, as_of)
    gross_debt = float(future["principal"].sum())
    if gross_debt == 0:
        raise ValueError("no outstanding debt at reporting date")

    t_years = [(d - as_of).days / 365.0 for d in future["payment_date"]]
    wam = float((future["principal"] * t_years).sum() / gross_debt)

    h12, h24 = add_months(as_of, 12), add_months(as_of, 24)
    maturing_12m = float(future.loc[future["payment_date"] <= h12, "principal"].sum())
    maturing_24m = float(future.loc[future["payment_date"] <= h24, "principal"].sum())

    totals = maturity_profile(schedule, as_of)["total"]
    wall_year = int(totals.idxmax())
    wall_amount = float(totals.max())

    rcf = available_rcf_headroom(instruments, as_of)
    coverage = math.inf if maturing_12m == 0 else (cash + rcf) / maturing_12m

    return RefinancingRisk(
        as_of=as_of,
        gross_debt=gross_debt,
        wam_years=wam,
        maturing_12m=maturing_12m,
        maturing_24m=maturing_24m,
        share_12m=maturing_12m / gross_debt,
        share_24m=maturing_24m / gross_debt,
        maturity_wall_year=wall_year,
        maturity_wall_amount=wall_amount,
        maturity_wall_share=wall_amount / gross_debt,
        cash=cash,
        available_rcf=rcf,
        liquidity_coverage_12m=coverage,
    )
