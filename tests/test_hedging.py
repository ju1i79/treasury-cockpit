from datetime import date

import pytest

from treasury_cockpit.hedging import (
    InterestRateSwap,
    par_swap_rate,
    sample_payer_swap,
    swap_pv,
    swap_schedule,
)
from treasury_cockpit.schedule import flat_rate_provider
from treasury_cockpit.yield_curve import NelsonSiegelSvensson, YieldCurve, euribor_forward_provider

CURVE = YieldCurve(date(2026, 12, 18), NelsonSiegelSvensson(0.016, 0.010, 0.019, 0.064, 0.92, 15.7))
PROVIDER = euribor_forward_provider(CURVE, {"EURIBOR_6M": 0.0303})
SWAP = InterestRateSwap("IRS", 100e6, date(2027, 3, 31), date(2030, 3, 31), 0.03)


def test_swap_rejects_mismatched_index():
    with pytest.raises(ValueError):
        InterestRateSwap("X", 1e6, date(2027, 1, 1), date(2028, 1, 1), 0.03, index="EURIBOR_3M")


def test_schedule_has_annual_fixed_and_semi_annual_float_legs():
    flows = swap_schedule(SWAP, PROVIDER)
    assert (flows["leg"] == "FIXED").sum() == 3
    assert (flows["leg"] == "FLOAT").sum() == 6
    # 31 Mar 2030 is a Sunday: Modified Following moves back to Friday 29 Mar.
    assert flows["payment_date"].max() == date(2030, 3, 29)


def test_payer_pays_fixed_and_receives_float():
    flows = swap_schedule(SWAP, flat_rate_provider({"EURIBOR_6M": 0.02}))
    assert (flows.loc[flows["leg"] == "FIXED", "interest"] > 0).all()
    assert (flows.loc[flows["leg"] == "FLOAT", "interest"] < 0).all()


def test_fixed_coupon_is_notional_times_rate_on_30_360():
    flows = swap_schedule(SWAP, PROVIDER)
    first = flows[flows["leg"] == "FIXED"].iloc[0]
    assert first["interest"] == pytest.approx(100e6 * 0.03 * first["year_fraction"])


def test_receiver_swap_mirrors_payer():
    receiver = InterestRateSwap("R", 100e6, date(2027, 3, 31), date(2030, 3, 31), 0.03, payer=False)
    payer, recv = swap_schedule(SWAP, PROVIDER), swap_schedule(receiver, PROVIDER)
    assert recv["interest"].sum() == pytest.approx(-payer["interest"].sum())


def test_swap_at_par_has_zero_value():
    par = par_swap_rate(SWAP, PROVIDER, CURVE)
    assert 0.02 < par < 0.05
    assert swap_pv(SWAP.with_fixed_rate(par), PROVIDER, CURVE, CURVE.curve_date) == pytest.approx(
        0.0, abs=1.0
    )


def test_payer_swap_gains_when_rates_rise():
    par = par_swap_rate(SWAP, PROVIDER, CURVE)
    swap = SWAP.with_fixed_rate(par)
    up = euribor_forward_provider(CURVE, {"EURIBOR_6M": 0.0303}, shift_bps=100)
    pv = swap_pv(swap, up, CURVE.shifted(100), CURVE.curve_date)
    # Roughly notional x 1 % x remaining annuity (~3 years).
    assert 2.0e6 < pv < 3.5e6


def test_sample_swap_is_struck_at_par():
    swap = sample_payer_swap(PROVIDER, CURVE)
    assert swap.notional == 200e6
    assert swap.fixed_rate == pytest.approx(par_swap_rate(swap, PROVIDER, CURVE), abs=1e-5)
