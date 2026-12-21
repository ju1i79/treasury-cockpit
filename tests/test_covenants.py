from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from treasury_cockpit.covenants import (
    Covenant,
    CovenantInputs,
    Direction,
    SimulationSettings,
    _ltm,
    base_case,
    build_inputs,
    load_business_plan,
    load_covenants,
    quarterly_interest,
    refinancing_interest,
    simulate,
)
from treasury_cockpit.portfolio import load_portfolio
from treasury_cockpit.yield_curve import NelsonSiegelSvensson, YieldCurve

DATA = Path(__file__).resolve().parents[1] / "data"
CURVE = YieldCurve(date(2026, 12, 18), NelsonSiegelSvensson(0.016, 0.010, 0.019, 0.064, 0.92, 15.7))
FIXINGS = {"EURIBOR_3M": 0.0279, "EURIBOR_6M": 0.0303}
LEV = Covenant("LEV", "Leverage", "NET_DEBT_TO_EBITDA", 3.0, Direction.MAX)
ICR = Covenant("ICR", "Interest cover", "EBITDA_TO_NET_INTEREST", 4.0, Direction.MIN)


def flat_inputs(ebitda=100.0, interest=10.0, ocf=0.0, net_debt=1_000.0, q=4):
    """Four flat quarters: LTM EBITDA 400, LTM interest 40."""
    return CovenantInputs(
        quarters=[f"Q{i}" for i in range(q)],
        period_ends=[date(2027, 3, 31)] * q,
        ebitda_budget=np.full(q, ebitda),
        ocf_budget=np.full(q, ocf),
        dividends=np.zeros(q),
        interest=np.full(q, interest),
        sensitivity_per_bp=np.full(q, 0.1),
        ebitda_history=np.full(3, ebitda),
        interest_history=np.full(3, interest),
        net_debt_start=net_debt,
    )


def test_covenant_directions():
    assert LEV.is_breached(3.01) and not LEV.is_breached(3.0)
    assert ICR.is_breached(3.99) and not ICR.is_breached(4.0)


def test_covenant_rejects_unknown_metric():
    with pytest.raises(ValueError):
        Covenant("X", "X", "DEBT_TO_EQUITY", 1.0, Direction.MAX)


def test_ltm_uses_three_history_quarters():
    assert _ltm(np.array([1.0, 2.0, 3.0]), np.array([4.0, 5.0])).tolist() == [10.0, 14.0]


def test_ltm_broadcasts_over_paths():
    out = _ltm(np.array([1.0, 1.0, 1.0]), np.ones((5, 2)))
    assert out.shape == (5, 2)
    assert (out == 4.0).all()


def test_base_case_ratios_and_headroom():
    # Net debt grows by interest (10) every quarter: 1,010 ... 1,040.
    table = base_case(flat_inputs(), [LEV, ICR])
    assert table["net_debt"].tolist() == [1010, 1020, 1030, 1040]
    assert table["LEV"].iloc[0] == pytest.approx(1010 / 400)
    assert table["ICR"].iloc[0] == pytest.approx(10.0)
    # EBITDA may fall to 1010 / 3 before leverage breaks.
    assert table["LEV_headroom"].iloc[0] == pytest.approx(1 - 1010 / 3 / 400)
    assert table["ICR_headroom"].iloc[0] == pytest.approx(1 - 40 * 4 / 400)


def test_simulation_without_risk_equals_base_case():
    inputs = flat_inputs()
    sim = simulate(
        inputs,
        [LEV],
        SimulationSettings(n_paths=200, ebitda_vol=0, rate_vol_bps=0, delay_probability=0),
    )
    base = base_case(inputs, [LEV])["LEV"].to_numpy()
    assert np.allclose(sim.ratios["NET_DEBT_TO_EBITDA"], base)
    assert sim.cumulative_breach_probability() == 0


def test_simulation_is_reproducible():
    inputs = flat_inputs(net_debt=1_150.0)
    a = simulate(inputs, [LEV], SimulationSettings(n_paths=1_000, seed=7))
    b = simulate(inputs, [LEV], SimulationSettings(n_paths=1_000, seed=7))
    assert a.cumulative_breach_probability() == b.cumulative_breach_probability()


def test_more_volatility_means_more_breaches():
    inputs = flat_inputs(net_debt=1_100.0)
    low = simulate(inputs, [LEV], SimulationSettings(n_paths=5_000, ebitda_vol=0.05))
    high = simulate(inputs, [LEV], SimulationSettings(n_paths=5_000, ebitda_vol=0.20))
    assert high.cumulative_breach_probability() > low.cumulative_breach_probability()


def test_late_payment_reverses_after_one_quarter():
    settings = SimulationSettings(
        n_paths=100,
        ebitda_vol=0,
        rate_vol_bps=0,
        delay_probability=1.0,
        delay_min=50.0,
        delay_max=50.0,
    )
    sim = simulate(flat_inputs(), [LEV], settings)
    # A delay every quarter: +50 in Q0, then each new delay offsets the reversal.
    assert np.allclose(sim.ratios["net_debt"][0], [1060, 1070, 1080, 1090])


def test_settings_validation():
    with pytest.raises(ValueError):
        SimulationSettings(n_paths=10)
    with pytest.raises(ValueError):
        SimulationSettings(ebitda_persistence=1.0)


def test_refinancing_interest_starts_at_repayment():
    loans = pd.DataFrame({"payment_date": [date(2027, 2, 15)], "principal": [360e6]})
    monthly = refinancing_interest(loans, CURVE, date(2027, 1, 1), 3, spread_bps=0)
    assert monthly.iloc[0] == 0
    rate = CURVE.forward_rate(date(2027, 2, 15), date(2032, 2, 15))
    assert monthly.iloc[1] == pytest.approx(360e6 * rate * 14 / 360)
    assert monthly.iloc[2] == pytest.approx(360e6 * rate * 31 / 360)


def test_sample_data_end_to_end():
    instruments = load_portfolio(DATA / "instruments.csv")
    plan = load_business_plan(DATA / "business_plan.csv")
    covenants = load_covenants(DATA / "covenants.csv")
    interest = quarterly_interest(instruments, CURVE, FIXINGS, date(2026, 12, 31), 8)
    assert len(interest) == 8
    # Refinancing keeps interest roughly stable when the 2028 bond matures.
    assert interest["interest"].iloc[-1] > 0.8 * interest["interest"].iloc[0]
    assert (interest["sensitivity_per_bp"] > 0).all()
    inputs = build_inputs(plan, interest, net_debt_start=1_078e6)
    budget = base_case(inputs, covenants)
    assert (budget["LEV"] < 3.0).all() and (budget["ICR"] > 4.0).all()
    sim = simulate(inputs, covenants, SimulationSettings(n_paths=2_000))
    assert 0 < sim.cumulative_breach_probability() < 0.2
    assert list(sim.breach_probability().columns) == ["LEV", "ICR", "ANY"]


def test_business_plan_needs_four_actuals(tmp_path):
    plan = pd.read_csv(DATA / "business_plan.csv")
    plan.loc[0, "status"] = "budget"
    path = tmp_path / "plan.csv"
    plan.to_csv(path, index=False)
    with pytest.raises(ValueError):
        load_business_plan(path)
