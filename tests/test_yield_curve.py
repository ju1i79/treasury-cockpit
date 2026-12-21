from datetime import date
from pathlib import Path

import numpy as np
import pytest

from treasury_cockpit.business_calendar import add_business_days, add_months
from treasury_cockpit.yield_curve import (
    NelsonSiegelSvensson,
    YieldCurve,
    _parse_spot_series,
    calibrate_basis,
    euribor_forward_provider,
    fit_nss,
    load_curve_csv,
    load_euribor_csv,
)

DATA = Path(__file__).resolve().parents[1] / "data"
TRUE = NelsonSiegelSvensson(0.016, 0.010, 0.019, 0.064, 0.92, 15.7)
TENORS = np.array([0.25, 0.5, 0.75, *range(1, 11), 12, 15, 20, 25, 30], dtype=float)
CURVE = YieldCurve(date(2026, 12, 18), TRUE)


def test_nss_short_end_equals_beta0_plus_beta1():
    assert TRUE.zero_rate(1e-9) == pytest.approx(TRUE.beta0 + TRUE.beta1, abs=1e-8)


def test_nss_long_end_converges_to_beta0():
    flat = NelsonSiegelSvensson(0.03, -0.01, 0.0, 0.0, 1.0, 5.0)
    assert flat.zero_rate(1_000.0) == pytest.approx(0.03, abs=1e-4)


def test_nss_rejects_non_positive_tau():
    with pytest.raises(ValueError):
        NelsonSiegelSvensson(0.03, 0, 0, 0, 0.0, 5.0)


def test_fit_recovers_known_parameters():
    fitted = fit_nss(TENORS, TRUE.zero_rate(TENORS))
    assert np.abs(fitted.zero_rate(TENORS) - TRUE.zero_rate(TENORS)).max() < 1e-8


def test_fit_is_robust_to_noise():
    rng = np.random.default_rng(42)
    noisy = TRUE.zero_rate(TENORS) + rng.normal(0, 0.0002, TENORS.size)  # 2 bp noise
    fitted = fit_nss(TENORS, noisy)
    assert np.abs(fitted.zero_rate(TENORS) - TRUE.zero_rate(TENORS)).max() < 0.0004


def test_fit_needs_six_points():
    with pytest.raises(ValueError):
        fit_nss([1, 2, 3], [0.02, 0.021, 0.022])


@pytest.mark.parametrize(
    ("series", "years"),
    [("SR_3M", 0.25), ("SR_1Y", 1.0), ("SR_10Y", 10.0), ("SR_1Y6M", 1.5), ("BETA0", None)],
)
def test_parse_spot_series(series, years):
    assert _parse_spot_series(series) == years


def test_discount_factor_and_zero_rate_are_consistent():
    day = date(2031, 12, 18)
    t = (day - CURVE.curve_date).days / 365
    assert CURVE.discount_factor(day) == pytest.approx(np.exp(-CURVE.zero_rate(day) * t))
    assert CURVE.discount_factor(CURVE.curve_date) == 1.0


def test_forward_rate_reprices_discount_factors():
    start, end = date(2028, 3, 20), date(2028, 9, 20)
    fwd = CURVE.forward_rate(start, end)
    tau = (end - start).days / 360
    assert CURVE.discount_factor(start) / (1 + fwd * tau) == pytest.approx(
        CURVE.discount_factor(end)
    )


def test_parallel_shift_moves_forwards_roughly_one_to_one():
    start, end = date(2028, 3, 20), date(2028, 9, 20)
    diff = CURVE.shifted(100).forward_rate(start, end) - CURVE.forward_rate(start, end)
    assert diff == pytest.approx(0.01, abs=0.0005)


def test_basis_calibration_reprices_current_fixing():
    fixings = {"EURIBOR_6M": 0.0303}
    basis = calibrate_basis(CURVE, fixings)
    spot = add_business_days(CURVE.curve_date, 2)
    fwd = CURVE.forward_rate(spot, add_months(spot, 6))
    assert fwd + basis["EURIBOR_6M"] == pytest.approx(0.0303)


def test_provider_uses_current_fixing_for_past_dates():
    provider = euribor_forward_provider(CURVE, {"EURIBOR_6M": 0.0303})
    assert provider("EURIBOR_6M", date(2026, 9, 28)) == 0.0303


def test_provider_shift_only_moves_future_fixings():
    base = euribor_forward_provider(CURVE, {"EURIBOR_6M": 0.0303})
    up = euribor_forward_provider(CURVE, {"EURIBOR_6M": 0.0303}, shift_bps=100)
    assert up("EURIBOR_6M", date(2026, 9, 28)) == base("EURIBOR_6M", date(2026, 9, 28))
    future = date(2028, 3, 29)
    assert up("EURIBOR_6M", future) - base("EURIBOR_6M", future) == pytest.approx(0.01, abs=5e-4)


def test_provider_rejects_unknown_index():
    with pytest.raises(KeyError):
        euribor_forward_provider(CURVE, {"EURIBOR_6M": 0.03})("EURIBOR_3M", date(2028, 1, 3))


def test_snapshot_loads_and_matches_ecb_parameters():
    data = load_curve_csv(DATA / "ecb_yield_curve.csv")
    assert data.curve_id == "G_N_A"
    assert len(data.maturities) >= 15
    ecb = NelsonSiegelSvensson.from_ecb(data.ecb_parameters)
    # The ECB curve is itself an NSS curve, so our fit must reproduce the published rates.
    fitted = data.fit()
    assert np.abs(fitted.model.zero_rate(data.maturities) - data.spot_rates).max() < 1e-6
    assert np.abs(ecb.zero_rate(data.maturities) - data.spot_rates).max() < 1e-6


def test_euribor_snapshot_loads():
    month, rates = load_euribor_csv(DATA / "euribor_monthly.csv")
    assert len(month) == 7
    assert {"EURIBOR_3M", "EURIBOR_6M"} <= rates.keys()
    assert all(-0.01 < r < 0.1 for r in rates.values())
