from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from treasury_cockpit.guarantees import (
    allocate_pipeline,
    capacity_projection,
    expiry_profile,
    first_shortfall,
    load_guarantees,
    load_lines,
    outstanding,
    utilisation,
)

DATA = Path(__file__).resolve().parents[1] / "data"
ON = date(2026, 12, 31)


@pytest.fixture(scope="module")
def lines():
    return load_lines(DATA / "guarantee_lines.csv")


@pytest.fixture(scope="module")
def guarantees(lines):
    return load_guarantees(DATA / "guarantees.csv", lines)


@pytest.fixture(scope="module")
def pipeline():
    return load_guarantees(DATA / "guarantee_pipeline.csv")


def small_lines():
    return pd.DataFrame(
        {
            "bank": ["A", "B"],
            "limit": [100.0, 50.0],
            "fee_bps": [100, 50],
            "line_maturity": [date(2030, 1, 1), date(2027, 6, 30)],
        },
        index=pd.Index(["LA", "LB"], name="line_id"),
    )


def small_guarantees():
    return pd.DataFrame(
        {
            "line_id": ["LA", "LB"],
            "guarantee_type": ["PERFORMANCE", "BID"],
            "amount": [60.0, 20.0],
            "issue_date": [date(2026, 1, 1), date(2026, 6, 1)],
            "expiry_date": [date(2028, 1, 1), date(2027, 3, 1)],
        }
    )


def test_outstanding_excludes_expired_and_future():
    g = small_guarantees()
    assert outstanding(g, date(2025, 12, 31)).empty
    assert len(outstanding(g, date(2026, 7, 1))) == 2
    assert outstanding(g, date(2027, 3, 1))["line_id"].tolist() == ["LA"]


def test_utilisation_and_fees():
    table = utilisation(small_lines(), small_guarantees(), date(2026, 12, 31))
    assert table.loc["LA", "headroom"] == 40.0
    assert table.loc["LA", "utilisation"] == pytest.approx(0.6)
    assert table.loc["LA", "annual_fee"] == pytest.approx(0.6)
    assert table.loc["LB", "BID"] == 20.0
    assert table["share_of_used"].sum() == pytest.approx(1.0)


def test_capacity_drops_when_line_matures():
    proj = capacity_projection(
        small_lines(),
        small_guarantees(),
        small_guarantees().iloc[0:0].assign(probability=[]),
        date(2026, 12, 31),
        months=8,
    )
    assert proj.loc["2027-05", "limit"] == 150.0
    assert proj.loc["2027-06", "limit"] == 100.0  # line matures 30 Jun
    renewed = capacity_projection(
        small_lines(),
        small_guarantees(),
        small_guarantees().iloc[0:0].assign(probability=[]),
        date(2026, 12, 31),
        months=8,
        renew_lines=True,
    )
    assert (renewed["limit"] == 150.0).all()


def test_allocation_splits_and_respects_line_tenor():
    pipe = pd.DataFrame(
        {
            "pipeline_id": ["P1", "P2"],
            "guarantee_type": ["ADVANCE_PAYMENT", "PERFORMANCE"],
            "amount": [70.0, 10.0],
            "issue_date": [date(2027, 1, 15), date(2027, 2, 1)],
            "expiry_date": [date(2027, 6, 1), date(2028, 6, 1)],
            "probability": [1.0, 1.0],
        }
    )
    out = allocate_pipeline(small_lines(), small_guarantees(), pipe).set_index("pipeline_id")
    # P1: 40 free at A + 30 free at B (B runs until June 2027).
    assert out.loc["P1", "allocated"] == 70.0
    assert out.loc["P1", "banks"].startswith("A ") and ", B " in out.loc["P1", "banks"]
    # P2 runs beyond line B; A is full after P1.
    assert out.loc["P2", "unallocated"] == 10.0


def test_first_shortfall():
    proj = pd.DataFrame(
        {"headroom_full": [5.0, -1.0]}, index=pd.period_range("2027-01", periods=2, freq="M")
    )
    assert first_shortfall(proj, "headroom_full") == "2027-02"
    assert first_shortfall(proj.clip(lower=0), "headroom_full") is None


def test_sample_portfolio(lines, guarantees, pipeline):
    table = utilisation(lines, guarantees, ON)
    assert table["limit"].sum() == 1_500e6
    assert table["used"].sum() == 779e6
    assert table["annual_fee"].sum() == pytest.approx(6.109e6)
    profile = expiry_profile(guarantees, ON)
    assert profile.sum().sum() == pytest.approx(779e6)
    proj = capacity_projection(lines, guarantees, pipeline, ON)
    assert proj.loc["2027-09", "limit"] == 1_250e6  # Gamma line matured
    alloc = allocate_pipeline(lines, guarantees, pipeline)
    # Long performance guarantees (to 2031) do not fit any line.
    assert alloc.set_index("pipeline_id").loc["PL-002", "unallocated"] == 60e6


def test_rejects_bad_data(tmp_path, lines):
    bad = pd.read_csv(DATA / "guarantees.csv")
    bad.loc[0, "line_id"] = "GL-UNKNOWN"
    path = tmp_path / "g.csv"
    bad.to_csv(path, index=False)
    with pytest.raises(ValueError):
        load_guarantees(path, lines)
