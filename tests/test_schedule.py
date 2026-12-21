"""Tests for schedule generation (reference values computed by hand)."""

from datetime import date

import pytest

from treasury_cockpit.daycount import DayCount
from treasury_cockpit.instruments import (
    Amortization,
    FixedRate,
    FloatingRate,
    Frequency,
    Instrument,
    InstrumentType,
    RevolvingCreditFacility,
)
from treasury_cockpit.schedule import (
    SCHEDULE_COLUMNS,
    build_portfolio_schedule,
    build_schedule,
    flat_rate_provider,
    unadjusted_period_ends,
)

RATES = flat_rate_provider({"EURIBOR_3M": 0.020, "EURIBOR_6M": 0.022})


def bond() -> Instrument:
    return Instrument(
        instrument_id="BOND",
        name="Bond",
        instrument_type=InstrumentType.BOND,
        lender="Market",
        notional=500e6,
        start_date=date(2023, 10, 10),
        maturity_date=date(2028, 10, 10),
        coupon=FixedRate(0.0475),
        day_count=DayCount.ACT_ACT_ICMA,
        frequency=Frequency.ANNUAL,
    )


def term_loan(floor: float | None = 0.0) -> Instrument:
    return Instrument(
        instrument_id="TLA",
        name="Term Loan",
        instrument_type=InstrumentType.TERM_LOAN,
        lender="Bank",
        notional=400e6,
        start_date=date(2025, 3, 31),
        maturity_date=date(2030, 3, 31),
        coupon=FloatingRate(index="EURIBOR_6M", spread_bps=175, floor=floor),
        day_count=DayCount.ACT_360,
        frequency=Frequency.SEMI_ANNUAL,
    )


def eca() -> Instrument:
    return Instrument(
        instrument_id="ECA",
        name="ECA",
        instrument_type=InstrumentType.EXPORT_FINANCE,
        lender="Exportbank",
        notional=120e6,
        start_date=date(2023, 6, 30),
        maturity_date=date(2033, 6, 30),
        coupon=FixedRate(0.038),
        day_count=DayCount.THIRTY_E_360,
        frequency=Frequency.SEMI_ANNUAL,
        amortization=Amortization.LINEAR,
    )


def test_columns() -> None:
    assert tuple(build_schedule(bond()).columns) == SCHEDULE_COLUMNS


def test_bond_regular_coupons_identical() -> None:
    sched = build_schedule(bond())
    assert len(sched) == 5
    # ACT/ACT ICMA on unadjusted dates: every coupon = 500m * 4.75 %.
    assert sched["interest"].tolist() == pytest.approx([23.75e6] * 5)
    assert sched["principal"].iloc[-1] == 500e6
    assert sched["principal"].iloc[:-1].sum() == 0


def test_bond_payment_date_adjusted_accrual_not() -> None:
    sched = build_schedule(bond())
    # 10 Oct 2026 is a Saturday -> paid Mon 12 Oct, accrual still ends 10 Oct.
    row = sched.iloc[2]
    assert row["period_end"] == date(2026, 10, 10)
    assert row["payment_date"] == date(2026, 10, 12)


def test_eom_rule_for_month_end_maturity() -> None:
    ends = unadjusted_period_ends(term_loan())
    assert ends[0] == date(2025, 9, 30)
    assert ends[1] == date(2026, 3, 31)
    assert len(ends) == 10


def test_floating_first_period() -> None:
    row = build_schedule(term_loan(), RATES).iloc[0]
    # Fixing two TARGET2 days before Mon 31 Mar 2025 -> Thu 27 Mar.
    assert row["fixing_date"] == date(2025, 3, 27)
    assert row["all_in_rate"] == pytest.approx(0.022 + 0.0175)
    # Accrual on adjusted dates: 31 Mar -> 30 Sep 2025 = 183 days, ACT/360.
    assert row["year_fraction"] == pytest.approx(183 / 360)
    assert row["interest"] == pytest.approx(400e6 * 0.0395 * 183 / 360)


def test_floating_accrual_follows_adjusted_payment_date() -> None:
    sched = build_schedule(term_loan(), RATES)
    last = sched.iloc[-1]
    # 31 Mar 2030 is a Sunday; Modified Following would roll into April -> Fri 29 Mar.
    assert last["payment_date"] == date(2030, 3, 29)
    assert last["period_end"] == date(2030, 3, 29)
    # Periods chain without gaps.
    assert (
        sched["period_start"].iloc[1:].to_numpy() == sched["period_end"].iloc[:-1].to_numpy()
    ).all()


def test_zero_floor_applies() -> None:
    negative = flat_rate_provider({"EURIBOR_6M": -0.005})
    assert build_schedule(term_loan(), negative)["all_in_rate"].iloc[0] == pytest.approx(0.0175)
    no_floor = build_schedule(term_loan(floor=None), negative)
    assert no_floor["all_in_rate"].iloc[0] == pytest.approx(0.0125)


def test_floating_requires_rate_provider() -> None:
    with pytest.raises(ValueError, match="rate_provider"):
        build_schedule(term_loan())


def test_missing_index_assumption() -> None:
    with pytest.raises(KeyError, match="EURIBOR_6M"):
        build_schedule(term_loan(), flat_rate_provider({"EURIBOR_3M": 0.02}))


def test_linear_amortisation() -> None:
    sched = build_schedule(eca())
    assert len(sched) == 20
    assert sched["principal"].tolist() == pytest.approx([6e6] * 20)
    assert sched["outstanding"].iloc[0] == 120e6
    assert sched["outstanding"].iloc[-1] == pytest.approx(6e6)
    # 30E/360, 30 Jun -> 30 Dec = 180/360.
    assert sched["interest"].iloc[0] == pytest.approx(120e6 * 0.038 * 0.5)


def test_front_stub() -> None:
    loan = Instrument(
        instrument_id="STUB",
        name="Stub",
        instrument_type=InstrumentType.SCHULDSCHEIN,
        lender="Bank",
        notional=10e6,
        start_date=date(2025, 2, 15),
        maturity_date=date(2027, 6, 30),
        coupon=FixedRate(0.04),
        day_count=DayCount.ACT_ACT_ICMA,
        frequency=Frequency.ANNUAL,
    )
    sched = build_schedule(loan)
    first = sched.iloc[0]
    assert first["period_start"] == date(2025, 2, 15)
    assert first["period_end"] == date(2025, 6, 30)
    # ICMA short stub: 135 days / 365 days of the notional regular period.
    assert first["year_fraction"] == pytest.approx(135 / 365)
    assert sched["year_fraction"].iloc[1:].tolist() == pytest.approx([1.0, 1.0])


def test_rcf_interest_and_commitment_fee() -> None:
    rcf = RevolvingCreditFacility(
        instrument_id="RCF",
        name="RCF",
        instrument_type=InstrumentType.RCF,
        lender="Syndicate",
        notional=500e6,
        start_date=date(2025, 3, 31),
        maturity_date=date(2030, 3, 31),
        coupon=FloatingRate(index="EURIBOR_3M", spread_bps=125),
        day_count=DayCount.ACT_360,
        frequency=Frequency.QUARTERLY,
        drawn_amount=50e6,
    )
    sched = build_schedule(rcf, RATES)
    first = sched.iloc[0]
    yf = 91 / 360  # 31 Mar -> 30 Jun 2025
    assert first["year_fraction"] == pytest.approx(yf)
    assert first["interest"] == pytest.approx(50e6 * (0.02 + 0.0125) * yf)
    # 35 % x 125 bp = 43.75 bp on EUR 450m undrawn.
    assert first["commitment_fee"] == pytest.approx(450e6 * 0.004375 * yf)
    assert sched["principal"].sum() == pytest.approx(50e6)


def test_portfolio_schedule_sorted() -> None:
    sched = build_portfolio_schedule([bond(), eca(), term_loan()], RATES)
    assert sched["payment_date"].is_monotonic_increasing
    assert sched["principal"].sum() == pytest.approx(1_020e6)
