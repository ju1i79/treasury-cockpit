from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from treasury_cockpit.investments import (
    downgrade,
    exposures,
    limit_for,
    load_counterparties,
    load_investments,
    load_limit_policy,
    maturity_ladder,
    portfolio_summary,
    rating_rank,
    rebalance,
)

DATA = Path(__file__).resolve().parents[1] / "data"
ON = date(2026, 12, 31)


@pytest.fixture(scope="module")
def data():
    cps = load_counterparties(DATA / "counterparties.csv")
    return (
        cps,
        load_limit_policy(DATA / "limit_policy.csv"),
        load_investments(DATA / "investments.csv", cps),
    )


def test_rating_scale():
    assert rating_rank("AAA") == 0
    assert rating_rank("AAAm") == 0
    assert rating_rank("A-") < rating_rank("BBB+")
    with pytest.raises(ValueError):
        rating_rank("A++")


def test_downgrade():
    assert downgrade("A+", 1) == "A"
    assert downgrade("A-", 2) == "BBB"
    assert downgrade("CCC", 5) == "D"
    with pytest.raises(ValueError):
        downgrade("A", -1)


def test_limit_policy_buckets(data):
    _, policy, _ = data
    assert limit_for("AAAm", policy) == (150e6, 12)
    assert limit_for("AA-", policy) == (150e6, 12)
    assert limit_for("A+", policy) == (100e6, 6)
    assert limit_for("A-", policy) == (75e6, 3)
    assert limit_for("BBB+", policy) == (40e6, 1)
    assert limit_for("BBB", policy) == (0.0, 0)


def test_sample_exposures(data):
    cps, policy, inv = data
    table = exposures(cps, inv, policy, ON)
    assert table["investments"].sum() == 300e6
    # Delta (BBB+): EUR 45m vs EUR 40m limit, 3-month deposit vs 1-month maximum.
    assert table.loc["DELTA", "limit_excess"] == 5e6
    assert table.loc["DELTA", "tenor_breach"] == 45e6
    summary = portfolio_summary(table)
    assert summary["breaches"] == 1
    assert summary["average_yield"] == pytest.approx(0.024975)
    assert summary["average_rating"] == "A+"


def test_positive_swap_value_adds_exposure(data):
    cps, policy, inv = data
    plus = exposures(cps, inv, policy, ON, {"ALPHA": 5e6})
    minus = exposures(cps, inv, policy, ON, {"ALPHA": -5e6})
    assert plus.loc["ALPHA", "exposure"] == 70e6
    assert minus.loc["ALPHA", "exposure"] == 65e6


def test_downgrade_stress(data):
    cps, policy, inv = data
    table = exposures(cps, inv, policy, ON, notches={"GAMMA": 1, "DELTA": 1})
    assert table.loc["GAMMA", "stressed_rating"] == "BBB+"
    assert table.loc["GAMMA", "limit_excess"] == 10e6
    assert table.loc["DELTA", "limit"] == 0
    assert table.loc["ALPHA", "stressed_rating"] == "A+"


def test_matured_deposits_drop_out(data):
    cps, policy, inv = data
    table = exposures(cps, inv, policy, date(2027, 2, 1))
    assert table.loc["ALPHA", "investments"] == 25e6  # term deposit matured 29 Jan


def test_maturity_ladder(data):
    _, _, inv = data
    ladder = maturity_ladder(inv, ON)
    assert ladder.sum() == 300e6
    assert ladder["Overnight"] == 85e6
    assert ladder["3-6M"] == 20e6


def test_rebalance_moves_excess_to_best_rated_headroom(data):
    cps, policy, inv = data
    moves = rebalance(exposures(cps, inv, policy, ON))
    assert moves.to_dict("records") == [{"from": "DELTA", "to": "THETA", "amount": 5e6}]


def test_rebalance_reports_unplaceable_excess():
    table = pd.DataFrame(
        {
            "stressed_rating": ["A", "A"],
            "investments": [50.0, 10.0],
            "headroom": [-20.0, 5.0],
            "limit_excess": [20.0, 0.0],
        },
        index=["X", "Y"],
    )
    moves = rebalance(table)
    assert moves.iloc[0].to_dict() == {"from": "X", "to": "Y", "amount": 5.0}
    assert pd.isna(moves.iloc[1]["to"])
    assert moves.iloc[1]["amount"] == 15.0
