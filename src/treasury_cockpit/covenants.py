"""Financial covenants: base case test and Monte Carlo breach probability.

Covenants (``data/covenants.csv``) are tested quarterly on a last-twelve-months (LTM)
basis, as in the Term Loan A and RCF documentation of the fictitious group:

* **Leverage** = net debt / LTM EBITDA, must not exceed the limit;
* **Interest cover** = LTM EBITDA / LTM net interest, must not fall below the limit.

Net debt is rolled forward quarter by quarter from the reporting date::

    net debt_q = net debt_(q-1) - operating cash flow_q + net interest_q + dividends_q

Operating cash flow is after tax, capex and working capital but before interest, so
refinancing a maturing bond with new debt leaves net debt unchanged.

Monte Carlo model (all shocks per quarter, ``n_paths`` paths)
------------------------------------------------------------
1. **EBITDA:** ``EBITDA_q = budget_q * (1 + e_q)`` with an AR(1) deviation
   ``e_q = phi * e_(q-1) + sigma * sqrt(1 - phi^2) * z_q``. Persistence matters: a
   programme delay rarely affects only one quarter. A share ``cash_conversion`` of the
   EBITDA deviation flows into operating cash flow.
2. **Interest rates:** parallel curve shift as a random walk in basis points with
   quarterly volatility ``rate_vol_bps``. Net interest moves with the hedged
   sensitivity from Module 2 (EUR per bp, per quarter).
3. **Late government payments** (defence sector): in each quarter, with probability
   ``delay_probability``, a customer payment between ``delay_min`` and ``delay_max``
   slips into the next quarter. Net debt rises at the test date and falls back
   one quarter later; EBITDA is not affected.

Equity cures and covenant resets are not modelled: a breach is a breach.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from enum import StrEnum
from pathlib import Path

import numpy as np
import pandas as pd

from treasury_cockpit.business_calendar import add_months
from treasury_cockpit.hedging import InterestRateSwap
from treasury_cockpit.instruments import Instrument
from treasury_cockpit.interest import accrued_by_month, portfolio_flows
from treasury_cockpit.yield_curve import YieldCurve


class Direction(StrEnum):
    MAX = "MAX"  # ratio must stay at or below the limit
    MIN = "MIN"  # ratio must stay at or above the limit


@dataclass(frozen=True, slots=True)
class Covenant:
    covenant_id: str
    name: str
    metric: str
    limit: float
    direction: Direction
    facilities: str = ""

    def __post_init__(self) -> None:
        if self.metric not in ("NET_DEBT_TO_EBITDA", "EBITDA_TO_NET_INTEREST"):
            raise ValueError(f"{self.covenant_id}: unknown metric {self.metric!r}")
        if self.limit <= 0:
            raise ValueError(f"{self.covenant_id}: limit must be positive")

    def is_breached(self, ratio: np.ndarray | float) -> np.ndarray | bool:
        if self.direction is Direction.MAX:
            return np.asarray(ratio) > self.limit
        return np.asarray(ratio) < self.limit


def load_covenants(path: str | Path) -> list[Covenant]:
    frame = pd.read_csv(path)
    return [
        Covenant(
            covenant_id=r.covenant_id,
            name=r.name,
            metric=r.metric,
            limit=float(r.limit),
            direction=Direction(r.direction),
            facilities=r.facilities,
        )
        for r in frame.itertuples()
    ]


def load_business_plan(path: str | Path) -> pd.DataFrame:
    """Quarterly actuals and budget. Amounts in EUR, ``net_interest`` only for actuals."""
    plan = pd.read_csv(path, parse_dates=["period_end"])
    plan["period_end"] = plan["period_end"].dt.date
    if not plan["period_end"].is_monotonic_increasing:
        raise ValueError("business plan must be sorted by quarter")
    if (plan["status"] == "actual").sum() < 4:
        raise ValueError("need four actual quarters for the first LTM test")
    return plan


def refinancing_interest(
    loans: pd.DataFrame,
    curve: YieldCurve,
    start: date,
    months: int,
    spread_bps: float = 150.0,
    tenor_years: int = 5,
) -> pd.Series:
    """Interest on new debt that replaces repayments after ``start`` (EUR per month).

    Every repayment is assumed to be refinanced on its payment date with a fixed-rate
    instrument of ``tenor_years`` at the curve's forward rate plus a credit spread.
    Without this, interest expense would fall when the 2028 bond matures although the
    group still needs the funding.
    """
    end = add_months(start, months)
    month_index = pd.period_range(start, end - timedelta(days=1), freq="M")
    result = pd.Series(0.0, index=month_index)
    repaid = loans[(loans["payment_date"] >= start) & (loans["principal"] > 0)]
    for pay, amount in zip(repaid["payment_date"], repaid["principal"], strict=True):
        if pay >= end:
            continue
        new_rate = curve.forward_rate(pay, add_months(pay, 12 * tenor_years))
        rate = new_rate + spread_bps / 10_000
        for month in month_index:
            m_start, m_end = month.start_time.date(), (month + 1).start_time.date()
            days = (m_end - max(m_start, pay)).days
            if days > 0:
                result[month] += amount * rate * days / 360
    return result


def quarterly_interest(
    instruments: Sequence[Instrument],
    curve: YieldCurve,
    fixings: dict[str, float],
    as_of: date,
    quarters: int,
    swaps: Sequence[InterestRateSwap] = (),
    refinancing_spread_bps: float = 150.0,
) -> pd.DataFrame:
    """Hedged interest expense per quarter and its sensitivity per bp parallel shift.

    Includes interest on refinancing of repayments (see :func:`refinancing_interest`).

    Returns:
        DataFrame indexed by quarter (``pandas.Period``) with ``interest`` (EUR) and
        ``sensitivity_per_bp`` (EUR per +1 bp).
    """
    start = as_of + timedelta(days=1)
    months = 3 * quarters

    def hedged(shift: float) -> pd.Series:
        loans, swap_flows = portfolio_flows(instruments, curve, fixings, swaps, shift)
        total = accrued_by_month(loans, start, months)["total"]
        if len(swap_flows):
            total = total + accrued_by_month(swap_flows, start, months)["total"]
        total = total + refinancing_interest(
            loans, curve.shifted(shift), start, months, refinancing_spread_bps
        )
        return total.groupby(total.index.asfreq("Q")).sum()

    base, up = hedged(0.0), hedged(100.0)
    return pd.DataFrame({"interest": base, "sensitivity_per_bp": (up - base) / 100})


@dataclass(frozen=True, slots=True)
class CovenantInputs:
    """Deterministic inputs per test quarter, aligned on the budget quarters."""

    quarters: list[str]
    period_ends: list[date]
    ebitda_budget: np.ndarray  # budget quarters
    ocf_budget: np.ndarray
    dividends: np.ndarray
    interest: np.ndarray
    sensitivity_per_bp: np.ndarray
    ebitda_history: np.ndarray  # last three actual quarters (for the first LTM)
    interest_history: np.ndarray
    net_debt_start: float


def build_inputs(
    plan: pd.DataFrame, interest: pd.DataFrame, net_debt_start: float
) -> CovenantInputs:
    """Combine the business plan with the interest forecast of Module 2."""
    actual = plan[plan["status"] == "actual"]
    budget = plan[plan["status"] == "budget"].reset_index(drop=True)
    periods = pd.PeriodIndex(budget["quarter"], freq="Q")
    missing = periods.difference(interest.index)
    if len(missing):
        raise ValueError(f"no interest forecast for {list(missing.astype(str))}")
    aligned = interest.loc[periods]
    return CovenantInputs(
        quarters=list(budget["quarter"]),
        period_ends=list(budget["period_end"]),
        ebitda_budget=budget["ebitda"].to_numpy(float),
        ocf_budget=budget["operating_cash_flow"].to_numpy(float),
        dividends=budget["dividends"].to_numpy(float),
        interest=aligned["interest"].to_numpy(float),
        sensitivity_per_bp=aligned["sensitivity_per_bp"].to_numpy(float),
        ebitda_history=actual["ebitda"].to_numpy(float)[-3:],
        interest_history=actual["net_interest"].to_numpy(float)[-3:],
        net_debt_start=net_debt_start,
    )


def _ltm(history: np.ndarray, values: np.ndarray) -> np.ndarray:
    """Rolling four-quarter sums along the last axis, using three history quarters."""
    shape = (*values.shape[:-1], 3)
    full = np.concatenate([np.broadcast_to(history, shape), values], axis=-1)
    window = np.lib.stride_tricks.sliding_window_view(full, 4, axis=-1)
    return window.sum(axis=-1)


def _ratios(
    inputs: CovenantInputs,
    ebitda: np.ndarray,
    interest: np.ndarray,
    net_debt: np.ndarray,
) -> dict[str, np.ndarray]:
    ltm_ebitda = _ltm(inputs.ebitda_history, ebitda)
    ltm_interest = _ltm(inputs.interest_history, interest)
    return {
        "ltm_ebitda": ltm_ebitda,
        "ltm_net_interest": ltm_interest,
        "net_debt": net_debt,
        "NET_DEBT_TO_EBITDA": net_debt / ltm_ebitda,
        "EBITDA_TO_NET_INTEREST": ltm_ebitda / ltm_interest,
    }


def base_case(inputs: CovenantInputs, covenants: Sequence[Covenant]) -> pd.DataFrame:
    """Budget case: ratios, limits and EBITDA headroom per test date."""
    cash_out = inputs.interest + inputs.dividends - inputs.ocf_budget
    net_debt = inputs.net_debt_start + np.cumsum(cash_out)
    r = _ratios(inputs, inputs.ebitda_budget, inputs.interest, net_debt)
    table = pd.DataFrame(
        {
            "quarter": inputs.quarters,
            "test_date": inputs.period_ends,
            "ltm_ebitda": r["ltm_ebitda"],
            "ltm_net_interest": r["ltm_net_interest"],
            "net_debt": net_debt,
        }
    )
    for cov in covenants:
        ratio = r[cov.metric]
        table[cov.covenant_id] = ratio
        # EBITDA headroom: how far LTM EBITDA can fall before the covenant breaks.
        if cov.metric == "NET_DEBT_TO_EBITDA":
            floor = net_debt / cov.limit
        else:
            floor = r["ltm_net_interest"] * cov.limit
        table[f"{cov.covenant_id}_headroom"] = 1 - floor / r["ltm_ebitda"]
    return table


@dataclass(frozen=True, slots=True)
class SimulationSettings:
    n_paths: int = 10_000
    ebitda_vol: float = 0.10
    ebitda_persistence: float = 0.6
    cash_conversion: float = 0.7
    rate_vol_bps: float = 50.0
    delay_probability: float = 0.15
    delay_min: float = 50e6
    delay_max: float = 150e6
    seed: int = 42

    def __post_init__(self) -> None:
        if self.n_paths < 100:
            raise ValueError("use at least 100 paths")
        if not 0 <= self.ebitda_persistence < 1:
            raise ValueError("persistence must be in [0, 1)")
        if not 0 <= self.delay_probability <= 1:
            raise ValueError("delay probability must be in [0, 1]")


@dataclass(frozen=True)
class SimulationResult:
    quarters: list[str]
    covenants: tuple[Covenant, ...]
    ratios: dict[str, np.ndarray]  # metric -> (n_paths, n_quarters)
    breach: dict[str, np.ndarray]  # covenant_id -> bool (n_paths, n_quarters)

    @property
    def any_breach(self) -> np.ndarray:
        return np.logical_or.reduce(list(self.breach.values()))

    def breach_probability(self) -> pd.DataFrame:
        """Probability of a breach at each test date, per covenant and for any covenant."""
        data = {cid: b.mean(axis=0) for cid, b in self.breach.items()}
        data["ANY"] = self.any_breach.mean(axis=0)
        return pd.DataFrame(data, index=pd.Index(self.quarters, name="quarter"))

    def cumulative_breach_probability(self) -> float:
        """Probability of at least one breach over the whole horizon."""
        return float(self.any_breach.any(axis=1).mean())

    def percentiles(self, metric: str, levels: Sequence[float] = (5, 25, 50, 75, 95)):
        values = np.percentile(self.ratios[metric], levels, axis=0)
        return pd.DataFrame(values.T, index=self.quarters, columns=[f"p{p:g}" for p in levels])


def simulate(
    inputs: CovenantInputs,
    covenants: Sequence[Covenant],
    settings: SimulationSettings | None = None,
) -> SimulationResult:
    """Monte Carlo simulation of covenant ratios, see the module docstring."""
    settings = settings or SimulationSettings()
    rng = np.random.default_rng(settings.seed)
    n, q = settings.n_paths, len(inputs.quarters)

    # 1. EBITDA deviation, AR(1) with stationary volatility ebitda_vol.
    phi, vol = settings.ebitda_persistence, settings.ebitda_vol
    z = rng.standard_normal((n, q))
    dev = np.empty((n, q))
    dev[:, 0] = vol * z[:, 0]
    for k in range(1, q):
        dev[:, k] = phi * dev[:, k - 1] + vol * np.sqrt(1 - phi**2) * z[:, k]
    ebitda = inputs.ebitda_budget * (1 + dev)

    # 2. Rates: random walk of a parallel shift in bp.
    shift = np.cumsum(settings.rate_vol_bps * rng.standard_normal((n, q)), axis=1)
    interest = inputs.interest + inputs.sensitivity_per_bp * shift

    # 3. Late customer payments: cash arrives one quarter later.
    delayed = rng.random((n, q)) < settings.delay_probability
    size = rng.uniform(settings.delay_min, settings.delay_max, (n, q))
    delay = np.where(delayed, size, 0.0)
    delay_effect = delay - np.concatenate([np.zeros((n, 1)), delay[:, :-1]], axis=1)

    ocf = inputs.ocf_budget + settings.cash_conversion * (ebitda - inputs.ebitda_budget)
    cash_out = interest + inputs.dividends - ocf + delay_effect
    net_debt = inputs.net_debt_start + np.cumsum(cash_out, axis=1)

    ratios = _ratios(inputs, ebitda, interest, net_debt)
    breach = {cov.covenant_id: cov.is_breached(ratios[cov.metric]) for cov in covenants}
    return SimulationResult(inputs.quarters, tuple(covenants), ratios, breach)
