"""Tests for the instrument data model."""

from dataclasses import FrozenInstanceError
from datetime import date

import pytest

from treasury_cockpit.daycount import DayCount
from treasury_cockpit.instruments import (
    FixedRate,
    FloatingRate,
    Frequency,
    Instrument,
    InstrumentType,
    RateType,
    RevolvingCreditFacility,
)


def make_term_loan(**overrides: object) -> Instrument:
    params: dict[str, object] = {
        "instrument_id": "TL-TEST",
        "name": "Test Term Loan",
        "instrument_type": InstrumentType.TERM_LOAN,
        "lender": "Test Bank",
        "notional": 100_000_000.0,
        "start_date": date(2025, 1, 1),
        "maturity_date": date(2030, 1, 1),
        "coupon": FloatingRate(index="EURIBOR_6M", spread_bps=150),
        "day_count": DayCount.ACT_360,
        "frequency": Frequency.SEMI_ANNUAL,
    }
    params.update(overrides)
    return Instrument(**params)  # type: ignore[arg-type]


def make_rcf(**overrides: object) -> RevolvingCreditFacility:
    params: dict[str, object] = {
        "instrument_id": "RCF-TEST",
        "name": "Test RCF",
        "instrument_type": InstrumentType.RCF,
        "lender": "Test Syndicate",
        "notional": 500_000_000.0,
        "start_date": date(2025, 1, 1),
        "maturity_date": date(2030, 1, 1),
        "coupon": FloatingRate(index="EURIBOR_3M", spread_bps=120),
        "day_count": DayCount.ACT_360,
        "frequency": Frequency.QUARTERLY,
        "drawn_amount": 100_000_000.0,
    }
    params.update(overrides)
    return RevolvingCreditFacility(**params)  # type: ignore[arg-type]


class TestCoupons:
    def test_fixed_rate_plausibility(self) -> None:
        with pytest.raises(ValueError, match="plausible"):
            FixedRate(rate=4.0)  # 400 % - typical percent/decimal mix-up

    def test_floating_rate_tenor(self) -> None:
        assert FloatingRate(index="EURIBOR_3M", spread_bps=100).tenor_months == 3
        assert FloatingRate(index="ESTR", spread_bps=100).tenor_months is None

    def test_floating_rate_default_zero_floor(self) -> None:
        assert FloatingRate(index="EURIBOR_6M", spread_bps=100).floor == 0.0

    def test_unknown_index_rejected(self) -> None:
        with pytest.raises(ValueError, match="reference rate"):
            FloatingRate(index="LIBOR_3M", spread_bps=100)

    def test_negative_spread_rejected(self) -> None:
        with pytest.raises(ValueError, match="spread"):
            FloatingRate(index="EURIBOR_3M", spread_bps=-10)


class TestInstrument:
    def test_rate_type(self) -> None:
        assert make_term_loan().rate_type is RateType.FLOATING
        assert make_term_loan(coupon=FixedRate(0.04)).rate_type is RateType.FIXED

    def test_tenor_and_remaining_years(self) -> None:
        loan = make_term_loan()
        assert loan.tenor_years == pytest.approx(1826 / 365)
        assert loan.remaining_years(date(2031, 1, 1)) == 0.0

    def test_is_active(self) -> None:
        loan = make_term_loan()
        assert loan.is_active(date(2025, 1, 1))
        assert not loan.is_active(date(2030, 1, 1))
        assert not loan.is_active(date(2024, 12, 31))

    def test_immutable(self) -> None:
        loan = make_term_loan()
        with pytest.raises(FrozenInstanceError):
            loan.notional = 1.0  # type: ignore[misc]

    @pytest.mark.parametrize(
        ("overrides", "message"),
        [
            ({"notional": 0.0}, "notional"),
            ({"maturity_date": date(2024, 1, 1)}, "maturity"),
            ({"currency": "USD"}, "EUR"),
            ({"instrument_id": "  "}, "instrument_id"),
        ],
    )
    def test_validation(self, overrides: dict[str, object], message: str) -> None:
        with pytest.raises(ValueError, match=message):
            make_term_loan(**overrides)

    def test_index_tenor_must_match_frequency(self) -> None:
        with pytest.raises(ValueError, match="does not match"):
            make_term_loan(frequency=Frequency.QUARTERLY)  # 6M Euribor, quarterly periods

    def test_estr_allows_any_frequency(self) -> None:
        loan = make_term_loan(
            coupon=FloatingRate(index="ESTR", spread_bps=100), frequency=Frequency.QUARTERLY
        )
        assert loan.frequency is Frequency.QUARTERLY


class TestRevolvingCreditFacility:
    def test_headroom_and_utilisation(self) -> None:
        rcf = make_rcf()
        assert rcf.undrawn_amount == 400_000_000.0
        assert rcf.utilisation == pytest.approx(0.2)

    def test_commitment_fee(self) -> None:
        # 35 % of a 120 bp margin = 42 bp on the undrawn amount.
        assert make_rcf().commitment_fee_bps == pytest.approx(42.0)

    def test_overdrawn_rejected(self) -> None:
        with pytest.raises(ValueError, match="within commitment"):
            make_rcf(drawn_amount=600_000_000.0)

    def test_fixed_rate_rejected(self) -> None:
        with pytest.raises(ValueError, match="floating"):
            make_rcf(coupon=FixedRate(0.03), frequency=Frequency.QUARTERLY)

    def test_wrong_type_rejected(self) -> None:
        with pytest.raises(ValueError, match="instrument_type RCF"):
            make_rcf(instrument_type=InstrumentType.TERM_LOAN)

    def test_base_validation_still_runs(self) -> None:
        with pytest.raises(ValueError, match="maturity"):
            make_rcf(maturity_date=date(2024, 1, 1))
