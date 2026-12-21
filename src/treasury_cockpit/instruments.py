"""Data model for the financing instruments of Musterkonzern AG.

Design decisions:

* Instruments are immutable (``frozen=True``). A drawdown or repayment creates a
  new object instead of mutating state, which keeps reporting reproducible.
* Rates are stored as decimals (``0.0385`` = 3.85 %), spreads in basis points.
* The coupon is modelled by composition: an instrument either carries a
  :class:`FixedRate` or a :class:`FloatingRate`.
* Business day adjustment (Modified Following, TARGET2 calendar) and payment
  schedules are added in Phase 1; this module only defines the static terms.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from enum import IntEnum, StrEnum

from treasury_cockpit.daycount import DayCount


class InstrumentType(StrEnum):
    """Instrument categories of a typical corporate financing mix."""

    TERM_LOAN = "TERM_LOAN"
    RCF = "RCF"
    SCHULDSCHEIN = "SCHULDSCHEIN"
    BOND = "BOND"
    EXPORT_FINANCE = "EXPORT_FINANCE"


class RateType(StrEnum):
    """Fixed or floating interest."""

    FIXED = "FIXED"
    FLOATING = "FLOATING"


class Amortization(StrEnum):
    """Repayment profile."""

    BULLET = "BULLET"
    LINEAR = "LINEAR"


class Frequency(IntEnum):
    """Interest payments per year."""

    ANNUAL = 1
    SEMI_ANNUAL = 2
    QUARTERLY = 4
    MONTHLY = 12


_EURIBOR_PATTERN = re.compile(r"^EURIBOR_(1|3|6|12)M$")
_OVERNIGHT_INDICES = frozenset({"ESTR"})


@dataclass(frozen=True, slots=True)
class FixedRate:
    """Fixed coupon.

    Attributes:
        rate: Annual coupon as decimal, e.g. ``0.04`` for 4.00 %.
    """

    rate: float

    def __post_init__(self) -> None:
        if not -0.05 <= self.rate <= 0.25:
            raise ValueError(f"fixed rate {self.rate} outside plausible range [-5 %, 25 %]")


@dataclass(frozen=True, slots=True)
class FloatingRate:
    """Floating coupon: reference rate plus credit margin.

    Attributes:
        index: Reference rate, e.g. ``EURIBOR_3M``, ``EURIBOR_6M`` or ``ESTR``.
        spread_bps: Credit margin in basis points.
        floor: Floor on the reference rate as decimal. Loan documentation in the
            EUR market usually contains a 0 % floor on Euribor; ``None`` = no floor.
    """

    index: str
    spread_bps: float
    floor: float | None = 0.0

    def __post_init__(self) -> None:
        if not (_EURIBOR_PATTERN.match(self.index) or self.index in _OVERNIGHT_INDICES):
            raise ValueError(f"unsupported reference rate: {self.index!r}")
        if not 0 <= self.spread_bps <= 1_000:
            raise ValueError(f"spread {self.spread_bps} bp outside plausible range [0, 1000]")

    @property
    def tenor_months(self) -> int | None:
        """Tenor of a term index in months, ``None`` for overnight indices."""
        match = _EURIBOR_PATTERN.match(self.index)
        return int(match.group(1)) if match else None


@dataclass(frozen=True, slots=True)
class Instrument:
    """Static terms of a financing instrument.

    Attributes:
        instrument_id: Unique identifier, e.g. ``SSD-2024-5Y-FIX``.
        name: Human-readable description.
        instrument_type: Category, see :class:`InstrumentType`.
        lender: Lender, arranger or agent (fictitious names only).
        notional: Original nominal in ``currency``. For an RCF: total commitment.
        start_date: Value date / signing date.
        maturity_date: Final maturity.
        coupon: :class:`FixedRate` or :class:`FloatingRate`.
        day_count: Day count convention for interest accrual.
        frequency: Interest payments per year.
        amortization: Repayment profile.
        currency: ISO currency code, the cockpit currently supports EUR only.
    """

    instrument_id: str
    name: str
    instrument_type: InstrumentType
    lender: str
    notional: float
    start_date: date
    maturity_date: date
    coupon: FixedRate | FloatingRate
    day_count: DayCount
    frequency: Frequency
    amortization: Amortization = Amortization.BULLET
    currency: str = "EUR"

    def __post_init__(self) -> None:
        if not self.instrument_id.strip():
            raise ValueError("instrument_id must not be empty")
        if self.notional <= 0:
            raise ValueError(f"{self.instrument_id}: notional must be positive")
        if self.maturity_date <= self.start_date:
            raise ValueError(f"{self.instrument_id}: maturity must be after start date")
        if self.currency != "EUR":
            raise ValueError(f"{self.instrument_id}: only EUR is supported")
        if isinstance(self.coupon, FloatingRate):
            tenor = self.coupon.tenor_months
            # Interest periods must match the Euribor tenor (3M Euribor -> quarterly).
            if tenor is not None and tenor * int(self.frequency) != 12:
                raise ValueError(
                    f"{self.instrument_id}: {self.coupon.index} does not match "
                    f"{self.frequency.name} interest periods"
                )

    @property
    def rate_type(self) -> RateType:
        """``FIXED`` or ``FLOATING``."""
        return RateType.FIXED if isinstance(self.coupon, FixedRate) else RateType.FLOATING

    @property
    def tenor_years(self) -> float:
        """Original tenor in years (ACT/365F, for reporting only)."""
        return (self.maturity_date - self.start_date).days / 365.0

    def remaining_years(self, as_of: date) -> float:
        """Remaining time to maturity in years, floored at zero."""
        return max((self.maturity_date - as_of).days, 0) / 365.0

    def is_active(self, as_of: date) -> bool:
        """``True`` if the instrument has started and not yet matured."""
        return self.start_date <= as_of < self.maturity_date


@dataclass(frozen=True, slots=True)
class RevolvingCreditFacility(Instrument):
    """Revolving credit facility (RCF).

    ``notional`` is the total commitment. Interest accrues on the drawn amount
    (reference rate + margin); a commitment fee accrues on the undrawn amount.
    The commitment fee is quoted as a share of the margin, 35 % being market
    standard for investment-grade and crossover borrowers.

    Attributes:
        drawn_amount: Currently drawn amount.
        commitment_fee_ratio: Commitment fee as share of the margin.
    """

    drawn_amount: float = 0.0
    commitment_fee_ratio: float = 0.35

    def __post_init__(self) -> None:
        Instrument.__post_init__(self)
        if self.instrument_type is not InstrumentType.RCF:
            raise ValueError(f"{self.instrument_id}: RCF must have instrument_type RCF")
        if not isinstance(self.coupon, FloatingRate):
            raise ValueError(f"{self.instrument_id}: RCF must carry a floating rate")
        if not 0 <= self.drawn_amount <= self.notional:
            raise ValueError(f"{self.instrument_id}: drawn amount must be within commitment")
        if not 0 <= self.commitment_fee_ratio <= 1:
            raise ValueError(f"{self.instrument_id}: commitment_fee_ratio must be in [0, 1]")

    @property
    def undrawn_amount(self) -> float:
        """Free headroom under the facility."""
        return self.notional - self.drawn_amount

    @property
    def utilisation(self) -> float:
        """Drawn amount as share of the commitment."""
        return self.drawn_amount / self.notional

    @property
    def commitment_fee_bps(self) -> float:
        """Commitment fee on the undrawn amount in basis points."""
        assert isinstance(self.coupon, FloatingRate)
        return self.coupon.spread_bps * self.commitment_fee_ratio
