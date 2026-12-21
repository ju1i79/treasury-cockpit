"""TARGET2 business day calendar and business day conventions.

TARGET2 (the Eurosystem's RTGS system) is closed on weekends and on
New Year's Day, Good Friday, Easter Monday, 1 May, 25 and 26 December.
It is the standard calendar for EUR loans, Euribor fixings and Schuldschein
payments.
"""

from __future__ import annotations

import calendar as _cal
from datetime import date, timedelta
from enum import StrEnum
from functools import cache


class BusinessDayConvention(StrEnum):
    """How a payment date falling on a non-business day is moved."""

    UNADJUSTED = "UNADJUSTED"
    FOLLOWING = "FOLLOWING"
    MODIFIED_FOLLOWING = "MODIFIED_FOLLOWING"
    PRECEDING = "PRECEDING"


def easter_sunday(year: int) -> date:
    """Gregorian Easter Sunday (anonymous Gregorian algorithm, Meeus/Jones/Butcher)."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    ell = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * ell) // 451
    month, day = divmod(h + ell - 7 * m + 114, 31)
    return date(year, month, day + 1)


@cache
def target2_holidays(year: int) -> frozenset[date]:
    """TARGET2 closing days (excluding weekends) for one year."""
    easter = easter_sunday(year)
    return frozenset(
        {
            date(year, 1, 1),
            easter - timedelta(days=2),  # Good Friday
            easter + timedelta(days=1),  # Easter Monday
            date(year, 5, 1),
            date(year, 12, 25),
            date(year, 12, 26),
        }
    )


def is_business_day(day: date) -> bool:
    """``True`` if TARGET2 is open on ``day``."""
    return day.weekday() < 5 and day not in target2_holidays(day.year)


def adjust(day: date, convention: BusinessDayConvention) -> date:
    """Move ``day`` to a business day according to ``convention``.

    Modified Following: next business day, unless that falls into the next
    calendar month, in which case the preceding business day is used. This is
    the default for EUR loans and bonds.
    """
    if convention is BusinessDayConvention.UNADJUSTED or is_business_day(day):
        return day
    step = -1 if convention is BusinessDayConvention.PRECEDING else 1
    adjusted = day
    while not is_business_day(adjusted):
        adjusted += timedelta(days=step)
    if convention is BusinessDayConvention.MODIFIED_FOLLOWING and adjusted.month != day.month:
        return adjust(day, BusinessDayConvention.PRECEDING)
    return adjusted


def add_business_days(day: date, n: int) -> date:
    """Shift ``day`` by ``n`` TARGET2 business days (negative = backwards)."""
    step = 1 if n >= 0 else -1
    result = day
    remaining = abs(n)
    while remaining:
        result += timedelta(days=step)
        if is_business_day(result):
            remaining -= 1
    return result


def is_month_end(day: date) -> bool:
    """``True`` if ``day`` is the last calendar day of its month."""
    return day.day == _cal.monthrange(day.year, day.month)[1]


def add_months(day: date, months: int, *, end_of_month: bool = False) -> date:
    """Add calendar months, clipping to the month's last day.

    With ``end_of_month=True`` the result is always the last day of the target
    month (end-of-month rule for schedules anchored on a month-end date).
    """
    total = day.year * 12 + (day.month - 1) + months
    year, month = divmod(total, 12)
    month += 1
    last = _cal.monthrange(year, month)[1]
    return date(year, month, last if end_of_month else min(day.day, last))
