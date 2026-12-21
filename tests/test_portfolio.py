"""Tests for portfolio loading using the shipped synthetic data set."""

from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from treasury_cockpit.instruments import InstrumentType, RevolvingCreditFacility
from treasury_cockpit.portfolio import REQUIRED_COLUMNS, load_portfolio, portfolio_to_frame

DATA_FILE = Path(__file__).resolve().parents[1] / "data" / "instruments.csv"
AS_OF = date(2026, 12, 31)


@pytest.fixture(scope="module")
def portfolio():  # type: ignore[no-untyped-def]
    return load_portfolio(DATA_FILE)


def test_loads_all_instruments(portfolio) -> None:  # type: ignore[no-untyped-def]
    assert len(portfolio) == 8
    types = {inst.instrument_type for inst in portfolio}
    assert types == set(InstrumentType)


def test_rcf_is_parsed_as_rcf(portfolio) -> None:  # type: ignore[no-untyped-def]
    rcfs = [inst for inst in portfolio if isinstance(inst, RevolvingCreditFacility)]
    assert len(rcfs) == 1
    assert rcfs[0].undrawn_amount == 450_000_000.0


def test_gross_debt(portfolio) -> None:  # type: ignore[no-untyped-def]
    frame = portfolio_to_frame(portfolio, AS_OF)
    # 400 TL + 50 RCF drawn + 350 SSD + 500 bond + 120 ECA (before amortisation)
    assert frame["outstanding"].sum() == pytest.approx(1_420_000_000.0)


def test_frame_sorted_by_maturity(portfolio) -> None:  # type: ignore[no-untyped-def]
    frame = portfolio_to_frame(portfolio, AS_OF)
    assert frame["maturity_date"].is_monotonic_increasing
    assert frame.iloc[0]["instrument_id"] == "SSD-2024-3Y-FIX"


def test_missing_column_raises(tmp_path: Path) -> None:
    frame = pd.read_csv(DATA_FILE).drop(columns=["day_count"])
    path = tmp_path / "broken.csv"
    frame.to_csv(path, index=False)
    with pytest.raises(ValueError, match="missing columns"):
        load_portfolio(path)


def test_duplicate_id_raises(tmp_path: Path) -> None:
    frame = pd.read_csv(DATA_FILE)
    frame = pd.concat([frame, frame.iloc[[0]]])
    path = tmp_path / "dup.csv"
    frame.to_csv(path, index=False)
    with pytest.raises(ValueError, match="duplicate"):
        load_portfolio(path)


def test_required_columns_match_file() -> None:
    assert tuple(pd.read_csv(DATA_FILE, nrows=0).columns) == REQUIRED_COLUMNS
