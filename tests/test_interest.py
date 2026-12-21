from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from treasury_cockpit.hedging import sample_payer_swap
from treasury_cockpit.interest import accrued_by_month, analyse_interest, rate_scenarios
from treasury_cockpit.portfolio import load_portfolio
from treasury_cockpit.yield_curve import NelsonSiegelSvensson, YieldCurve, euribor_forward_provider

DATA = Path(__file__).resolve().parents[1] / "data"
CURVE = YieldCurve(date(2026, 12, 18), NelsonSiegelSvensson(0.016, 0.010, 0.019, 0.064, 0.92, 15.7))
FIXINGS = {"EURIBOR_3M": 0.0279, "EURIBOR_6M": 0.0303}
AS_OF = date(2026, 12, 31)


@pytest.fixture(scope="module")
def instruments():
    return load_portfolio(DATA / "instruments.csv")


@pytest.fixture(scope="module")
def swap():
    return sample_payer_swap(euribor_forward_provider(CURVE, FIXINGS), CURVE)


def test_accrual_spreads_period_by_days():
    flows = pd.DataFrame(
        {
            "instrument_type": ["BOND"],
            "period_start": [date(2027, 1, 1)],
            "period_end": [date(2027, 3, 1)],
            "interest": [59.0],
        }
    )
    monthly = accrued_by_month(flows, date(2027, 1, 1), 3)
    assert monthly["BOND"].tolist() == pytest.approx([31.0, 28.0, 0.0])


def test_accrual_cuts_at_horizon_start():
    flows = pd.DataFrame(
        {
            "instrument_type": ["BOND"],
            "period_start": [date(2026, 12, 1)],
            "period_end": [date(2027, 1, 31)],
            "interest": [61.0],
        }
    )
    assert accrued_by_month(flows, date(2027, 1, 1), 1)["total"].sum() == pytest.approx(30.0)


def test_bond_accrues_evenly_not_in_coupon_month(instruments):
    analysis = analyse_interest(instruments, CURVE, FIXINGS, AS_OF)
    bond = analysis.monthly["BOND"]
    # EUR 500m x 4.75 % = 23.75m per year, about 2m per month.
    assert bond.sum() == pytest.approx(23.75e6, rel=0.01)
    assert bond.max() < 2.1e6


def test_scenarios_are_symmetric_without_floors(instruments):
    scen = rate_scenarios(instruments, CURVE, FIXINGS, AS_OF)
    assert scen.loc[0, "delta_unhedged"] == 0
    assert scen.loc[100, "delta_unhedged"] > 0 > scen.loc[-100, "delta_unhedged"]
    assert scen.loc[200, "delta_unhedged"] == pytest.approx(
        2 * scen.loc[100, "delta_unhedged"], 0.05
    )


def test_swap_reduces_rate_sensitivity(instruments, swap):
    scen = rate_scenarios(instruments, CURVE, FIXINGS, AS_OF, [swap])
    assert abs(scen.loc[100, "delta_hedged"]) < abs(scen.loc[100, "delta_unhedged"])
    assert scen.loc[100, "swap_pv"] > 0 > scen.loc[-100, "swap_pv"]
    assert scen.loc[0, "swap_pv"] == pytest.approx(0, abs=0.2e6)


def test_floating_share_falls_by_swap_notional(instruments, swap):
    analysis = analyse_interest(instruments, CURVE, FIXINGS, AS_OF, [swap])
    # Floating: TLA 400 + RCF 50 + Schuldschein 100 = 550 of 1,378.
    assert analysis.floating_share_unhedged == pytest.approx(550 / 1378)
    assert analysis.floating_share_hedged == pytest.approx(350 / 1378)
    assert 0.03 < analysis.cost_of_debt < 0.06
