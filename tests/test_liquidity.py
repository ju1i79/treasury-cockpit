from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from treasury_cockpit.interest import portfolio_flows
from treasury_cockpit.liquidity import (
    PAYMENTS,
    RECEIPTS,
    LiquidityPolicy,
    StressScenario,
    debt_service_by_month,
    export_freeze,
    government_delay,
    liquidity_forecast,
    load_cash_plan,
    milestone_delay,
    run_stress_tests,
    supplier_prepayment,
)
from treasury_cockpit.portfolio import load_portfolio
from treasury_cockpit.yield_curve import NelsonSiegelSvensson, YieldCurve

DATA = Path(__file__).resolve().parents[1] / "data"
CURVE = YieldCurve(date(2026, 12, 18), NelsonSiegelSvensson(0.016, 0.010, 0.019, 0.064, 0.92, 15.7))
FIXINGS = {"EURIBOR_3M": 0.0279, "EURIBOR_6M": 0.0303}
MONTHS = pd.period_range("2027-01", periods=3, freq="M")


def tiny_plan(receipts=(100.0, 100.0, 100.0), payments=(100.0, 100.0, 100.0)):
    plan = pd.DataFrame(0.0, index=MONTHS, columns=[*RECEIPTS, *PAYMENTS])
    plan["government_receipts"] = receipts
    plan["supplier_payments"] = payments
    return plan


def no_debt():
    return pd.DataFrame({"interest": 0.0, "principal": 0.0}, index=MONTHS)


def test_cash_plan_matches_budget_operating_cash_flow():
    plan = load_cash_plan(DATA / "cash_plan.csv")
    business = pd.read_csv(DATA / "business_plan.csv")
    ocf = plan[list(RECEIPTS)].sum(axis=1) - plan[
        ["supplier_payments", "personnel", "taxes", "capex"]
    ].sum(axis=1)
    quarterly = ocf.groupby(ocf.index.asfreq("Q")).sum()
    budget = business.set_index("quarter")["operating_cash_flow"]
    for quarter, value in quarterly.items():
        assert value == pytest.approx(budget[str(quarter)])


def test_rcf_is_drawn_below_minimum_and_repaid_later():
    plan = tiny_plan(receipts=(0.0, 0.0, 300.0), payments=(80.0, 80.0, 0.0))
    fc = liquidity_forecast(plan, no_debt(), LiquidityPolicy(100.0, 500.0, minimum_cash=50.0))
    assert fc["rcf_draw"].tolist() == [30.0, 80.0, -110.0]
    assert fc["cash_end"].tolist() == [50.0, 50.0, 240.0]
    assert fc["headroom"].tolist() == [470.0, 390.0, 690.0]


def test_headroom_turns_negative_when_rcf_is_exhausted():
    plan = tiny_plan(receipts=(0.0, 0.0, 0.0), payments=(200.0, 0.0, 0.0))
    fc = liquidity_forecast(plan, no_debt(), LiquidityPolicy(100.0, 50.0, minimum_cash=0.0))
    assert fc["rcf_drawn"].iloc[0] == 50.0
    assert fc["headroom"].iloc[0] == -50.0


def test_policy_validation():
    with pytest.raises(ValueError):
        LiquidityPolicy(-1.0, 0.0)


def test_government_delay_moves_receipts_three_months():
    plan = load_cash_plan(DATA / "cash_plan.csv")
    out = government_delay(share=0.5, months=3, from_month=1)(plan)
    assert out.loc["2027-01", "government_receipts"] == pytest.approx(30e6)
    assert out.loc["2027-04", "government_receipts"] == pytest.approx(40e6 + 30e6)
    assert out["government_receipts"].sum() < plan["government_receipts"].sum()


def test_milestone_delay_beyond_horizon_is_lost():
    plan = load_cash_plan(DATA / "cash_plan.csv")
    out = milestone_delay(200e6, month=12, months=6)(plan)
    assert out.loc["2027-12", "government_receipts"] == pytest.approx(220e6)
    assert plan["government_receipts"].sum() - out["government_receipts"].sum() == 200e6


def test_supplier_and_export_shocks():
    plan = load_cash_plan(DATA / "cash_plan.csv")
    up = supplier_prepayment(0.1, months=[1])(plan)
    assert up.loc["2027-01", "supplier_payments"] == pytest.approx(55e6)
    cut = export_freeze(0.5, months=[4])(plan)
    assert cut.loc["2027-04", "export_receipts"] == pytest.approx(22.5e6)


def test_debt_service_includes_schuldschein_repayment():
    instruments = load_portfolio(DATA / "instruments.csv")
    loans, swaps = portfolio_flows(instruments, CURVE, FIXINGS)
    ds = debt_service_by_month(loans, swaps, date(2027, 1, 1), 12)
    # 75m Schuldschein (28 Jun 2027) + 6m ECA amortisation (30 Jun 2027).
    assert ds.loc["2027-06", "principal"] == pytest.approx(81e6)
    assert ds["interest"].sum() > 50e6


def test_stress_tests_on_sample_data():
    instruments = load_portfolio(DATA / "instruments.csv")
    plan = load_cash_plan(DATA / "cash_plan.csv")

    def debt_service(shift):
        loans, swaps = portfolio_flows(instruments, CURVE, FIXINGS, shift_bps=shift)
        return debt_service_by_month(loans, swaps, date(2027, 1, 1), 12)

    summary, forecasts = run_stress_tests(plan, debt_service, LiquidityPolicy(300e6, 450e6))
    assert summary.loc["BASE", "impact_min"] == 0
    assert (summary["min_headroom"] <= summary.loc["BASE", "min_headroom"] + 1).all()
    assert summary.loc["COMBINED", "min_headroom"] == summary["min_headroom"].min()
    assert summary.loc["MILESTONE", "impact_end"] < -150e6
    assert summary.loc["RATES", "min_headroom"] < summary.loc["BASE", "min_headroom"]
    assert set(forecasts) == set(summary.index)


def test_custom_scenario():
    scenario = StressScenario("X", "No receipts", "test", lambda p: p * 0)
    summary, _ = run_stress_tests(
        tiny_plan(), lambda _: no_debt(), LiquidityPolicy(10.0, 0.0, 0.0), [scenario]
    )
    assert summary.loc["X", "min_headroom"] == 10.0
