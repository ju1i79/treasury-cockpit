"""Tests for the TARGET2 calendar and business day conventions."""

from datetime import date

import pytest

from treasury_cockpit.business_calendar import (
    BusinessDayConvention,
    add_business_days,
    add_months,
    adjust,
    easter_sunday,
    is_business_day,
    is_month_end,
    target2_holidays,
)

MF = BusinessDayConvention.MODIFIED_FOLLOWING


@pytest.mark.parametrize(
    ("year", "expected"),
    [
        (2024, date(2024, 3, 31)),
        (2025, date(2025, 4, 20)),
        (2026, date(2026, 4, 5)),
        (2030, date(2030, 4, 21)),
    ],
)
def test_easter_sunday(year: int, expected: date) -> None:
    assert easter_sunday(year) == expected


def test_target2_holidays_2025() -> None:
    assert target2_holidays(2025) == {
        date(2025, 1, 1),
        date(2025, 4, 18),
        date(2025, 4, 21),
        date(2025, 5, 1),
        date(2025, 12, 25),
        date(2025, 12, 26),
    }


def test_business_days() -> None:
    assert is_business_day(date(2025, 4, 17))  # Maundy Thursday is open
    assert not is_business_day(date(2025, 4, 18))  # Good Friday
    assert not is_business_day(date(2025, 3, 29))  # Saturday
    assert is_business_day(date(2025, 10, 3))  # German holiday, TARGET2 open


def test_following_vs_modified_following_at_month_end() -> None:
    sat = date(2025, 5, 31)
    assert adjust(sat, BusinessDayConvention.FOLLOWING) == date(2025, 6, 2)
    assert adjust(sat, MF) == date(2025, 5, 30)


def test_modified_following_mid_month() -> None:
    assert adjust(date(2025, 3, 15), MF) == date(2025, 3, 17)


def test_holiday_is_rolled() -> None:
    assert adjust(date(2026, 1, 1), MF) == date(2026, 1, 2)


def test_preceding_and_unadjusted() -> None:
    sun = date(2030, 3, 31)
    assert adjust(sun, BusinessDayConvention.PRECEDING) == date(2030, 3, 29)
    assert adjust(sun, BusinessDayConvention.UNADJUSTED) == sun


def test_add_business_days_over_easter() -> None:
    # Tue after Easter Monday 2025 minus 2 business days -> Wed 16 Apr.
    assert add_business_days(date(2025, 4, 22), -2) == date(2025, 4, 16)
    assert add_business_days(date(2025, 4, 16), 2) == date(2025, 4, 22)
    assert add_business_days(date(2025, 4, 16), 0) == date(2025, 4, 16)


def test_add_months_clips_and_eom() -> None:
    assert add_months(date(2025, 1, 31), 1) == date(2025, 2, 28)
    assert add_months(date(2025, 9, 30), 6, end_of_month=True) == date(2026, 3, 31)
    assert add_months(date(2025, 3, 31), -15) == date(2023, 12, 31)


def test_is_month_end() -> None:
    assert is_month_end(date(2024, 2, 29))
    assert not is_month_end(date(2025, 2, 27))
