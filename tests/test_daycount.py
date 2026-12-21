"""Tests for day count conventions (reference values computed by hand)."""

from datetime import date

import pytest

from treasury_cockpit.daycount import DayCount, year_fraction


def test_act_360_quarter() -> None:
    # 31 Mar -> 30 Jun 2025 = 91 actual days
    assert year_fraction(date(2025, 3, 31), date(2025, 6, 30), DayCount.ACT_360) == pytest.approx(
        91 / 360
    )


def test_act_360_full_year_exceeds_one() -> None:
    # Money market effect: a full year under ACT/360 accrues 365/360.
    yf = year_fraction(date(2025, 1, 1), date(2026, 1, 1), DayCount.ACT_360)
    assert yf == pytest.approx(365 / 360)
    assert yf > 1.0


def test_act_365f_leap_year() -> None:
    yf = year_fraction(date(2024, 1, 1), date(2025, 1, 1), DayCount.ACT_365F)
    assert yf == pytest.approx(366 / 365)


def test_30e_360_month_end() -> None:
    # 30E/360: 31st is treated as 30th on both sides -> exactly 6 months.
    yf = year_fraction(date(2025, 1, 31), date(2025, 7, 31), DayCount.THIRTY_E_360)
    assert yf == pytest.approx(0.5)


def test_30_360_isda_differs_from_30e() -> None:
    # Start on the 30th rolls end 31st -> 30th under ISDA, start on 29th does not.
    isda = year_fraction(date(2025, 1, 29), date(2025, 3, 31), DayCount.THIRTY_360)
    euro = year_fraction(date(2025, 1, 29), date(2025, 3, 31), DayCount.THIRTY_E_360)
    assert isda == pytest.approx(62 / 360)
    assert euro == pytest.approx(61 / 360)


def test_30e_360_february() -> None:
    # February end is NOT adjusted under 30E/360: 28 Feb -> 31 Mar = 32 days.
    yf = year_fraction(date(2025, 2, 28), date(2025, 3, 31), DayCount.THIRTY_E_360)
    assert yf == pytest.approx(32 / 360)


def test_act_act_icma_regular_period_is_one_over_frequency() -> None:
    start, end = date(2024, 10, 10), date(2025, 10, 10)
    yf = year_fraction(start, end, DayCount.ACT_ACT_ICMA, ref_start=start, ref_end=end, frequency=1)
    assert yf == pytest.approx(1.0)


def test_act_act_icma_short_stub() -> None:
    # Accrued interest halfway into an annual period of 365 days.
    ref_start, ref_end = date(2024, 10, 10), date(2025, 10, 10)
    yf = year_fraction(
        ref_start,
        date(2025, 4, 10),
        DayCount.ACT_ACT_ICMA,
        ref_start=ref_start,
        ref_end=ref_end,
        frequency=1,
    )
    assert yf == pytest.approx(182 / 365)


def test_act_act_icma_requires_reference_period() -> None:
    with pytest.raises(ValueError, match="ICMA"):
        year_fraction(date(2025, 1, 1), date(2025, 7, 1), DayCount.ACT_ACT_ICMA)


def test_zero_length_period() -> None:
    assert year_fraction(date(2025, 1, 1), date(2025, 1, 1), DayCount.ACT_360) == 0.0


def test_end_before_start_raises() -> None:
    with pytest.raises(ValueError, match="before"):
        year_fraction(date(2025, 2, 1), date(2025, 1, 1), DayCount.ACT_360)
