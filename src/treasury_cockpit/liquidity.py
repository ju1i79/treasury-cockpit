"""12-month liquidity forecast and sector-specific stress tests.

The forecast is a direct cash flow plan per month (``data/cash_plan.csv``): receipts by
customer group, operating payments, capex and dividends. Its quarterly operating cash
flow matches the budget in ``data/business_plan.csv`` used for the covenant tests.
Debt service (interest, fees, swap net payments and repayments) comes from the
payment schedules of Modules 1 and 2 on a **cash basis**, i.e. on payment dates.

Liquidity logic per month::

    cash before RCF = cash at start + net cash flow
    if cash before RCF < minimum cash: draw the RCF (up to the undrawn commitment)
    if cash before RCF > minimum cash and the RCF is drawn: repay it
    headroom = cash at end - minimum cash + undrawn RCF

Maturities are **not** refinanced in this plan (conservative treasury view: the plan
shows the funding need). Interest on additional RCF drawings is ignored (small).

Stress tests reflect the risks of a defence and industrial group: public customers
paying late at year end, a delayed programme milestone, pre-financing of scarce
materials, an export licence freeze and a rate shock, plus a combined severe case.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from treasury_cockpit.business_calendar import add_months

RECEIPTS = ("government_receipts", "export_receipts", "civil_receipts")
PAYMENTS = ("supplier_payments", "personnel", "taxes", "capex", "dividends")

CashPlanTransform = Callable[[pd.DataFrame], pd.DataFrame]


def load_cash_plan(path: str | Path) -> pd.DataFrame:
    """Monthly cash plan indexed by ``pandas.Period`` (EUR, all amounts positive)."""
    plan = pd.read_csv(path, dtype={"month": str})
    plan.index = pd.PeriodIndex(plan.pop("month"), freq="M")
    missing = set(RECEIPTS + PAYMENTS) - set(plan.columns)
    if missing:
        raise ValueError(f"cash plan is missing columns {sorted(missing)}")
    if (plan < 0).any().any():
        raise ValueError("cash plan amounts must be positive (direction is given by column)")
    return plan.astype(float)


def debt_service_by_month(
    loans: pd.DataFrame, swap_flows: pd.DataFrame, start: date, months: int
) -> pd.DataFrame:
    """Interest (incl. fees and swap net) and principal per payment month."""
    end = add_months(start, months)
    index = pd.period_range(start, end - timedelta(days=1), freq="M")

    def by_month(frame: pd.DataFrame, values: pd.Series) -> pd.Series:
        mask = (frame["payment_date"] >= start) & (frame["payment_date"] < end)
        months_ = [pd.Period(d, "M") for d in frame.loc[mask, "payment_date"]]
        return values[mask].groupby(months_).sum().reindex(index, fill_value=0.0)

    interest = by_month(loans, loans["interest"] + loans["commitment_fee"])
    if len(swap_flows):
        interest = interest + by_month(swap_flows, swap_flows["interest"])
    principal = by_month(loans, loans["principal"])
    return pd.DataFrame({"interest": interest, "principal": principal})


@dataclass(frozen=True, slots=True)
class LiquidityPolicy:
    opening_cash: float
    rcf_undrawn: float
    minimum_cash: float = 100e6

    def __post_init__(self) -> None:
        if self.opening_cash < 0 or self.rcf_undrawn < 0 or self.minimum_cash < 0:
            raise ValueError("cash, RCF and minimum cash must not be negative")


def liquidity_forecast(
    plan: pd.DataFrame, debt_service: pd.DataFrame, policy: LiquidityPolicy
) -> pd.DataFrame:
    """Month-by-month cash, RCF utilisation and liquidity headroom (EUR)."""
    if not plan.index.equals(debt_service.index):
        raise ValueError("cash plan and debt service must cover the same months")
    table = pd.DataFrame(index=plan.index)
    table["receipts"] = plan[list(RECEIPTS)].sum(axis=1)
    table["operating_payments"] = plan[["supplier_payments", "personnel", "taxes"]].sum(axis=1)
    table["capex"] = plan["capex"]
    table["dividends"] = plan["dividends"]
    table["interest"] = debt_service["interest"]
    table["principal"] = debt_service["principal"]
    table["net_cash_flow"] = table["receipts"] - table[
        ["operating_payments", "capex", "dividends", "interest", "principal"]
    ].sum(axis=1)

    cash, drawn = policy.opening_cash, 0.0
    rows = []
    for net in table["net_cash_flow"]:
        before = cash + net
        if before < policy.minimum_cash:
            move = min(policy.minimum_cash - before, policy.rcf_undrawn - drawn)
        else:
            move = -min(before - policy.minimum_cash, drawn)
        drawn += move
        cash = before + move
        rows.append((before, move, drawn, cash))
    table[["cash_before_rcf", "rcf_draw", "rcf_drawn", "cash_end"]] = rows
    table["headroom"] = (
        table["cash_end"] - policy.minimum_cash + (policy.rcf_undrawn - table["rcf_drawn"])
    )
    table.index.name = "month"
    return table


@dataclass(frozen=True)
class StressScenario:
    """A stress test: a change to the cash plan and optionally a rate shift."""

    scenario_id: str
    name: str
    description: str
    transform: CashPlanTransform = field(default=lambda plan: plan)
    rate_shift_bps: float = 0.0


def government_delay(
    share: float = 0.3, months: int = 3, from_month: int = 10
) -> CashPlanTransform:
    """A share of government receipts from ``from_month`` on arrives ``months`` later.

    Receipts pushed beyond the horizon are lost for the forecast (year-end budget
    freeze of a public customer).
    """

    def transform(plan: pd.DataFrame) -> pd.DataFrame:
        out = plan.copy()
        affected = out.index.month >= from_month
        moved = out["government_receipts"].where(affected, 0.0) * share
        out["government_receipts"] -= moved
        out["government_receipts"] += moved.shift(months, fill_value=0.0)
        return out

    return transform


def milestone_delay(amount: float = 200e6, month: int = 12, months: int = 6) -> CashPlanTransform:
    """A programme milestone payment of ``amount`` slips ``months`` months."""

    def transform(plan: pd.DataFrame) -> pd.DataFrame:
        out = plan.copy()
        source = out.index[out.index.month == month]
        if len(source):
            p = source[0]
            moved = min(amount, out.loc[p, "government_receipts"])
            out.loc[p, "government_receipts"] -= moved
            target = p + months
            if target in out.index:
                out.loc[target, "government_receipts"] += moved
        return out

    return transform


def supplier_prepayment(
    uplift: float = 0.15, months: Sequence[int] = range(1, 7)
) -> CashPlanTransform:
    """Supplier payments rise by ``uplift`` in the given months (stockpiling materials)."""

    def transform(plan: pd.DataFrame) -> pd.DataFrame:
        out = plan.copy()
        mask = out.index.month.isin(list(months))
        out.loc[mask, "supplier_payments"] *= 1 + uplift
        return out

    return transform


def export_freeze(cut: float = 0.5, months: Sequence[int] = range(4, 10)) -> CashPlanTransform:
    """Export receipts fall by ``cut`` while export licences are suspended."""

    def transform(plan: pd.DataFrame) -> pd.DataFrame:
        out = plan.copy()
        mask = out.index.month.isin(list(months))
        out.loc[mask, "export_receipts"] *= 1 - cut
        return out

    return transform


def combine(*transforms: CashPlanTransform) -> CashPlanTransform:
    def transform(plan: pd.DataFrame) -> pd.DataFrame:
        for t in transforms:
            plan = t(plan)
        return plan

    return transform


def default_scenarios() -> list[StressScenario]:
    return [
        StressScenario("BASE", "Base case", "Budget cash plan."),
        StressScenario(
            "GOV_DELAY",
            "Government pays late",
            "30 % of government receipts from October arrive three months later "
            "(year-end budget freeze).",
            government_delay(),
        ),
        StressScenario(
            "MILESTONE",
            "Milestone delayed",
            "EUR 200m December programme milestone slips six months (acceptance test failed).",
            milestone_delay(),
        ),
        StressScenario(
            "SUPPLY",
            "Supply chain pre-financing",
            "Supplier payments +15 % in H1 to secure scarce materials (energetics, chips).",
            supplier_prepayment(),
        ),
        StressScenario(
            "EXPORT",
            "Export licence freeze",
            "Export receipts -50 % from April to September.",
            export_freeze(),
        ),
        StressScenario(
            "RATES", "Rates +200 bp", "Parallel curve shift of +200 bp.", rate_shift_bps=200
        ),
        StressScenario(
            "COMBINED",
            "Combined severe",
            "Government delay, supply chain pre-financing and export freeze together, "
            "rates +100 bp.",
            combine(government_delay(), supplier_prepayment(), export_freeze()),
            rate_shift_bps=100,
        ),
    ]


def run_stress_tests(
    plan: pd.DataFrame,
    debt_service: Callable[[float], pd.DataFrame],
    policy: LiquidityPolicy,
    scenarios: Sequence[StressScenario] | None = None,
) -> tuple[pd.DataFrame, dict[str, pd.DataFrame]]:
    """Run every scenario.

    Args:
        plan: Budget cash plan.
        debt_service: Function ``shift_bps -> debt service per month``.
        policy: Opening cash, RCF and minimum cash.
        scenarios: Defaults to :func:`default_scenarios`.

    Returns:
        Summary per scenario and the monthly forecast per scenario id.
    """
    scenarios = list(scenarios or default_scenarios())
    cache: dict[float, pd.DataFrame] = {}
    forecasts: dict[str, pd.DataFrame] = {}
    rows = []
    for sc in scenarios:
        if sc.rate_shift_bps not in cache:
            cache[sc.rate_shift_bps] = debt_service(sc.rate_shift_bps)
        fc = liquidity_forecast(sc.transform(plan), cache[sc.rate_shift_bps], policy)
        forecasts[sc.scenario_id] = fc
        trough = fc["headroom"].idxmin()
        rows.append(
            {
                "scenario_id": sc.scenario_id,
                "scenario": sc.name,
                "description": sc.description,
                "min_headroom": float(fc["headroom"].min()),
                "trough_month": str(trough),
                "max_rcf_drawn": float(fc["rcf_drawn"].max()),
                "cash_end": float(fc["cash_end"].iloc[-1]),
                "headroom_end": float(fc["headroom"].iloc[-1]),
                "shortfall": bool((fc["headroom"] < 0).any()),
            }
        )
    summary = pd.DataFrame(rows).set_index("scenario_id")
    if "BASE" in summary.index:
        summary["impact_min"] = summary["min_headroom"] - summary.loc["BASE", "min_headroom"]
        summary["impact_end"] = summary["headroom_end"] - summary.loc["BASE", "headroom_end"]
    return summary, forecasts
