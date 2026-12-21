"""Interest expense forecast and rate scenarios.

Interest expense is reported on an **accrual basis** (as in the P&L): each period's
interest and commitment fee is spread over calendar months in proportion to the days
of the period that fall into each month. Cash payment dates would instead put a full
year of bond coupon into a single month.

Swaps enter with their net payment (fixed paid minus floating received), so the
hedged expense equals ``loan interest + swap net``.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta

import pandas as pd

from treasury_cockpit.business_calendar import add_months
from treasury_cockpit.hedging import InterestRateSwap, swap_pv, swap_schedule
from treasury_cockpit.instruments import FloatingRate, Instrument
from treasury_cockpit.maturity import outstanding_by_instrument
from treasury_cockpit.schedule import build_portfolio_schedule
from treasury_cockpit.yield_curve import YieldCurve, euribor_forward_provider

DEFAULT_SHIFTS_BPS: tuple[int, ...] = (-200, -100, 0, 100, 200)


def _expense(frame: pd.DataFrame) -> pd.Series:
    fee = frame.get("commitment_fee", 0.0)
    return frame["interest"] + fee


def accrued_by_month(
    flows: pd.DataFrame, start: date, months: int, by: str = "instrument_type"
) -> pd.DataFrame:
    """Spread period interest over calendar months, from ``start`` for ``months`` months.

    Args:
        flows: Schedule rows with ``period_start``, ``period_end``, ``interest`` and
            optionally ``commitment_fee`` (loan schedules and swap schedules both work).
        start: First day of the horizon; partial first months are pro rata.
        months: Number of calendar months.
        by: Column to split the result by.

    Returns:
        DataFrame indexed by month (``pandas.Period``) with one column per ``by`` value
        and a ``total`` column, amounts in EUR.
    """
    end = add_months(start, months)
    month_index = pd.period_range(start, end - timedelta(days=1), freq="M")
    rows: list[tuple[pd.Period, str, float]] = []
    expense = _expense(flows)
    for (_, row), amount in zip(flows.iterrows(), expense, strict=True):
        p_start, p_end = row["period_start"], row["period_end"]
        days = (p_end - p_start).days
        lo, hi = max(p_start, start), min(p_end, end)
        if days <= 0 or lo >= hi:
            continue
        daily = amount / days
        cursor = lo
        while cursor < hi:
            next_month = (pd.Timestamp(cursor) + pd.offsets.MonthBegin(1)).date()
            chunk_end = min(next_month, hi)
            rows.append((pd.Period(cursor, "M"), row[by], daily * (chunk_end - cursor).days))
            cursor = chunk_end
    table = pd.DataFrame(rows, columns=["month", by, "amount"])
    result = table.pivot_table(
        index="month", columns=by, values="amount", aggfunc="sum", fill_value=0.0
    ).reindex(month_index, fill_value=0.0)
    result.index.name = "month"
    result.columns.name = None
    result["total"] = result.sum(axis=1)
    return result


@dataclass(frozen=True, slots=True)
class InterestScenario:
    """Interest expense over the horizon for one parallel shift."""

    shift_bps: float
    expense_unhedged: float
    expense_hedged: float
    swap_pv: float


def portfolio_flows(
    instruments: Sequence[Instrument],
    curve: YieldCurve,
    fixings: dict[str, float],
    swaps: Iterable[InterestRateSwap] = (),
    shift_bps: float = 0.0,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Loan schedule and swap schedule projected on the (shifted) curve."""
    provider = euribor_forward_provider(curve, fixings, shift_bps)
    loans = build_portfolio_schedule(instruments, provider)
    swap_frames = [swap_schedule(s, provider) for s in swaps]
    swaps_df = pd.concat(swap_frames, ignore_index=True) if swap_frames else pd.DataFrame()
    return loans, swaps_df


def rate_scenarios(
    instruments: Sequence[Instrument],
    curve: YieldCurve,
    fixings: dict[str, float],
    as_of: date,
    swaps: Sequence[InterestRateSwap] = (),
    shifts_bps: Sequence[float] = DEFAULT_SHIFTS_BPS,
    horizon_months: int = 12,
) -> pd.DataFrame:
    """Interest expense over the horizon per parallel shift, with and without swaps.

    Only fixings after the curve date move with the shift; rates already fixed and
    fixed-rate instruments do not change. That is exactly the exposure a treasurer
    reports: the repricing risk of the floating book.
    """
    results = []
    start = as_of + timedelta(days=1)
    for shift in shifts_bps:
        loans, swap_flows = portfolio_flows(instruments, curve, fixings, swaps, shift)
        unhedged = float(accrued_by_month(loans, start, horizon_months)["total"].sum())
        swap_net = (
            float(accrued_by_month(swap_flows, start, horizon_months)["total"].sum())
            if len(swap_flows)
            else 0.0
        )
        provider = euribor_forward_provider(curve, fixings, shift)
        pv = sum(swap_pv(s, provider, curve.shifted(shift), as_of) for s in swaps)
        results.append(InterestScenario(shift, unhedged, unhedged + swap_net, pv))
    frame = pd.DataFrame(results).set_index("shift_bps")
    base = frame.loc[0] if 0 in frame.index else frame.iloc[0]
    frame["delta_unhedged"] = frame["expense_unhedged"] - base["expense_unhedged"]
    frame["delta_hedged"] = frame["expense_hedged"] - base["expense_hedged"]
    return frame


def floating_share(
    instruments: Sequence[Instrument],
    loans: pd.DataFrame,
    as_of: date,
    swaps: Iterable[InterestRateSwap] = (),
) -> tuple[float, float]:
    """Share of gross debt that reprices with Euribor, before and after payer swaps.

    Returns:
        ``(floating_share_unhedged, floating_share_hedged)`` as decimals.
    """
    outstanding = outstanding_by_instrument(loans, as_of)
    gross = float(outstanding.sum())
    if gross == 0:
        raise ValueError("no outstanding debt at reporting date")
    floating_ids = {i.instrument_id for i in instruments if isinstance(i.coupon, FloatingRate)}
    floating = float(outstanding[outstanding.index.isin(floating_ids)].sum())
    hedged = sum((s.notional if s.payer else -s.notional) for s in swaps if s.maturity_date > as_of)
    return floating / gross, max(floating - hedged, 0.0) / gross


@dataclass(frozen=True)
class InterestAnalysis:
    """Everything the interest rate tab and the monthly interest report need."""

    as_of: date
    horizon_months: int
    curve: YieldCurve
    fixings: dict[str, float]
    swaps: tuple[InterestRateSwap, ...]
    loans: pd.DataFrame
    swap_flows: pd.DataFrame
    monthly: pd.DataFrame
    swap_monthly: pd.Series
    scenarios: pd.DataFrame
    gross_debt: float
    floating_share_unhedged: float
    floating_share_hedged: float

    @property
    def expense_unhedged(self) -> float:
        return float(self.monthly["total"].sum())

    @property
    def expense_hedged(self) -> float:
        return self.expense_unhedged + float(self.swap_monthly.sum())

    @property
    def cost_of_debt(self) -> float:
        """Hedged interest expense over the horizon, annualised, over gross debt."""
        return self.expense_hedged * 12 / self.horizon_months / self.gross_debt

    @property
    def swap_pv(self) -> float:
        return float(self.scenarios.loc[0, "swap_pv"]) if 0 in self.scenarios.index else 0.0


def analyse_interest(
    instruments: Sequence[Instrument],
    curve: YieldCurve,
    fixings: dict[str, float],
    as_of: date,
    swaps: Sequence[InterestRateSwap] = (),
    horizon_months: int = 12,
    shifts_bps: Sequence[float] = DEFAULT_SHIFTS_BPS,
) -> InterestAnalysis:
    """Base case forecast, swap effect and rate scenarios in one call."""
    loans, swap_flows = portfolio_flows(instruments, curve, fixings, swaps)
    start = as_of + timedelta(days=1)
    monthly = accrued_by_month(loans, start, horizon_months)
    if len(swap_flows):
        swap_monthly = accrued_by_month(swap_flows, start, horizon_months)["total"]
    else:
        swap_monthly = pd.Series(0.0, index=monthly.index)
    unhedged, hedged = floating_share(instruments, loans, as_of, swaps)
    return InterestAnalysis(
        as_of=as_of,
        horizon_months=horizon_months,
        curve=curve,
        fixings=dict(fixings),
        swaps=tuple(swaps),
        loans=loans,
        swap_flows=swap_flows,
        monthly=monthly,
        swap_monthly=swap_monthly,
        scenarios=rate_scenarios(
            instruments, curve, fixings, as_of, swaps, shifts_bps, horizon_months
        ),
        gross_debt=float(outstanding_by_instrument(loans, as_of).sum()),
        floating_share_unhedged=unhedged,
        floating_share_hedged=hedged,
    )
