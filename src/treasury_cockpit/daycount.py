"""Day count conventions used in EUR corporate financing.

Typical usage in the EUR market:

* ``ACT_360``      Euribor / ESTR based floating loans, RCF, floating Schuldschein tranches.
* ``ACT_ACT_ICMA`` Fixed-rate Eurobonds and (most) fixed Schuldschein tranches.
* ``THIRTY_E_360`` Eurobond basis, still found in older fixed-rate loan documentation.
* ``THIRTY_360``   30/360 ISDA ("bond basis"), mainly USD, kept for completeness.
* ``ACT_365F``     GBP money market, sometimes used for internal accruals.

All functions return the accrual year fraction between ``start`` (inclusive) and
``end`` (exclusive), i.e. the factor that is multiplied with notional x rate.
"""

from __future__ import annotations

from datetime import date
from enum import StrEnum


class DayCount(StrEnum):
    """Supported day count conventions."""

    ACT_360 = "ACT/360"
    ACT_365F = "ACT/365F"
    THIRTY_360 = "30/360"
    THIRTY_E_360 = "30E/360"
    ACT_ACT_ICMA = "ACT/ACT ICMA"


def _thirty_360(start: date, end: date, *, european: bool) -> float:
    """Shared 30/360 logic.

    30E/360 (Eurobond basis): both day-of-month values are capped at 30.
    30/360 ISDA (bond basis): d2 is only capped at 30 if d1 is 30 or 31.
    """
    d1 = min(start.day, 30)
    d2 = end.day
    if european or d1 == 30:
        d2 = min(d2, 30)
    days = 360 * (end.year - start.year) + 30 * (end.month - start.month) + (d2 - d1)
    return days / 360.0


def year_fraction(
    start: date,
    end: date,
    convention: DayCount,
    *,
    ref_start: date | None = None,
    ref_end: date | None = None,
    frequency: int | None = None,
) -> float:
    """Return the accrual year fraction between two dates.

    Args:
        start: First day of the accrual period (inclusive).
        end: Last day of the accrual period (exclusive).
        convention: Day count convention.
        ref_start: Start of the regular coupon period (only ACT/ACT ICMA).
        ref_end: End of the regular coupon period (only ACT/ACT ICMA).
        frequency: Coupons per year (only ACT/ACT ICMA).

    Returns:
        Year fraction as float. Zero if ``start == end``.

    Raises:
        ValueError: If ``end`` lies before ``start`` or ICMA inputs are missing.

    Notes:
        ACT/ACT ICMA: ``days(start, end) / (frequency * days(ref_start, ref_end))``.
        For a full regular period this is exactly ``1 / frequency``. Stub periods
        (short/long first coupon) are handled by passing the notional regular
        reference period.
    """
    if end < start:
        raise ValueError(f"end ({end}) must not be before start ({start})")
    if end == start:
        return 0.0

    actual_days = (end - start).days

    match convention:
        case DayCount.ACT_360:
            return actual_days / 360.0
        case DayCount.ACT_365F:
            return actual_days / 365.0
        case DayCount.THIRTY_360:
            return _thirty_360(start, end, european=False)
        case DayCount.THIRTY_E_360:
            return _thirty_360(start, end, european=True)
        case DayCount.ACT_ACT_ICMA:
            if ref_start is None or ref_end is None or frequency is None:
                raise ValueError("ACT/ACT ICMA requires ref_start, ref_end and frequency")
            if ref_end <= ref_start or frequency <= 0:
                raise ValueError("invalid ICMA reference period or frequency")
            return actual_days / (frequency * (ref_end - ref_start).days)
    raise ValueError(f"unsupported day count convention: {convention}")  # pragma: no cover
