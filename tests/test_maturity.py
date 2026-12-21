"""Tests for maturity profile and refinancing risk on the synthetic portfolio."""

import math
from datetime import date
from pathlib import Path

import pytest

from treasury_cockpit.charts import maturity_profile_chart
from treasury_cockpit.maturity import (
    available_rcf_headroom,
    maturity_profile,
    outstanding_by_instrument,
    refinancing_risk,
)
from treasury_cockpit.portfolio import load_portfolio
from treasury_cockpit.schedule import build_portfolio_schedule, flat_rate_provider

DATA_FILE = Path(__file__).resolve().parents[1] / "data" / "instruments.csv"
AS_OF = date(2026, 12, 31)
RATES = flat_rate_provider({"EURIBOR_3M": 0.0205, "EURIBOR_6M": 0.0215})


@pytest.fixture(scope="module")
def instruments():  # type: ignore[no-untyped-def]
    return load_portfolio(DATA_FILE)


@pytest.fixture(scope="module")
def schedule(instruments):  # type: ignore[no-untyped-def]
    return build_portfolio_schedule(instruments, RATES)


def test_outstanding_reflects_amortisation(schedule) -> None:  # type: ignore[no-untyped-def]
    outstanding = outstanding_by_instrument(schedule, AS_OF)
    # ECA: 7 semi-annual repayments of EUR 6m paid by end of 2026.
    assert outstanding["ECA-2033"] == pytest.approx(78e6)
    assert outstanding["RCF-2025"] == pytest.approx(50e6)


def test_maturity_profile(schedule) -> None:  # type: ignore[no-untyped-def]
    profile = maturity_profile(schedule, AS_OF)
    assert list(profile.index) == list(range(2027, 2034))
    assert profile.loc[2028, "total"] == pytest.approx(512e6)
    assert profile.loc[2030, "TERM_LOAN"] == pytest.approx(400e6)
    assert profile["total"].sum() == pytest.approx(1_378e6)


def test_refinancing_risk(schedule, instruments) -> None:  # type: ignore[no-untyped-def]
    risk = refinancing_risk(schedule, instruments, AS_OF, cash=300e6)
    assert risk.gross_debt == pytest.approx(1_378e6)
    assert risk.maturing_12m == pytest.approx(87e6)  # SSD 3y 75m + ECA 12m
    assert risk.maturing_24m == pytest.approx(599e6)  # + bond 500m + ECA 12m
    assert risk.maturity_wall_year == 2028
    assert risk.available_rcf == pytest.approx(450e6)
    assert risk.liquidity_coverage_12m == pytest.approx(750e6 / 87e6)
    assert 2.0 < risk.wam_years < 3.0


def test_rcf_headroom_ignored_when_facility_expires_within_12m(instruments) -> None:  # type: ignore[no-untyped-def]
    assert available_rcf_headroom(instruments, date(2029, 6, 30)) == 0.0


def test_no_maturities_gives_infinite_coverage(schedule, instruments) -> None:  # type: ignore[no-untyped-def]
    only_bond = schedule[schedule["instrument_id"] == "BOND-2028"]
    risk = refinancing_risk(only_bond, instruments, date(2026, 1, 1), cash=0.0)
    assert math.isinf(risk.liquidity_coverage_12m)


def test_invalid_inputs(schedule, instruments) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(ValueError, match="cash"):
        refinancing_risk(schedule, instruments, AS_OF, cash=-1.0)
    with pytest.raises(ValueError, match="no outstanding debt"):
        refinancing_risk(schedule, instruments, date(2040, 1, 1))


def test_chart(schedule) -> None:  # type: ignore[no-untyped-def]
    fig = maturity_profile_chart(maturity_profile(schedule, AS_OF), liquidity=750e6)
    assert len(fig.data) == 5
    assert fig.layout.barmode == "stack"
