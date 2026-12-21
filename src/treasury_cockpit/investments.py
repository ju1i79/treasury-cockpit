"""Cash investments and rating-based counterparty limits.

Every euro of cash is a credit exposure to a bank or fund. The limit policy
(``data/limit_policy.csv``) maps the counterparty's rating to

* a maximum exposure (deposits, money market funds, positive derivative value), and
* a maximum remaining tenor for term deposits.

Exposure = cash investments + positive market value of derivatives with that bank
(a swap that is in the money for the company is a claim on the bank).

The downgrade stress lowers ratings by a number of notches and shows which positions
would then breach the policy. :func:`rebalance` proposes moving excess amounts to
counterparties that still have headroom.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import date
from pathlib import Path

import pandas as pd

# S&P-style long-term scale, best first. Money market fund ratings (AAAm) map to AAA.
RATING_SCALE: tuple[str, ...] = (
    "AAA", "AA+", "AA", "AA-", "A+", "A", "A-", "BBB+", "BBB", "BBB-",
    "BB+", "BB", "BB-", "B+", "B", "B-", "CCC", "D",
)  # fmt: skip


def rating_rank(rating: str) -> int:
    """Position on :data:`RATING_SCALE` (0 = AAA). Fund ratings like ``AAAm`` are accepted."""
    base = rating.removesuffix("m").strip()
    if base not in RATING_SCALE:
        raise ValueError(f"unknown rating {rating!r}")
    return RATING_SCALE.index(base)


def downgrade(rating: str, notches: int) -> str:
    """Rating after ``notches`` downgrades (never worse than D)."""
    if notches < 0:
        raise ValueError("notches must not be negative")
    return RATING_SCALE[min(rating_rank(rating) + notches, len(RATING_SCALE) - 1)]


def load_counterparties(path: str | Path) -> pd.DataFrame:
    frame = pd.read_csv(path).set_index("counterparty_id")
    frame["rating"].map(rating_rank)  # validates every rating
    return frame


def load_limit_policy(path: str | Path) -> pd.DataFrame:
    policy = pd.read_csv(path)
    policy["rank"] = policy["min_rating"].map(rating_rank)
    policy["limit"] = policy["limit"].astype(float)
    return policy.sort_values("rank").reset_index(drop=True)


def load_investments(path: str | Path, counterparties: pd.DataFrame | None = None) -> pd.DataFrame:
    frame = pd.read_csv(path, parse_dates=["start_date", "maturity_date"])
    frame["start_date"] = frame["start_date"].dt.date
    frame["maturity_date"] = [None if pd.isna(d) else d.date() for d in frame["maturity_date"]]
    frame["amount"] = frame["amount"].astype(float)
    if (frame["amount"] <= 0).any():
        raise ValueError("investment amounts must be positive")
    if counterparties is not None:
        missing = set(frame["counterparty_id"]) - set(counterparties.index)
        if missing:
            raise ValueError(f"investments reference unknown counterparties {sorted(missing)}")
    return frame


def limit_for(rating: str, policy: pd.DataFrame) -> tuple[float, int]:
    """Limit and maximum tenor (months) for a rating; ``(0, 0)`` below the policy floor."""
    rank = rating_rank(rating)
    eligible = policy[policy["rank"] >= rank]
    if eligible.empty:
        return 0.0, 0
    row = eligible.iloc[0]
    return float(row["limit"]), int(row["max_tenor_months"])


def _months_between(start: date, end: date) -> float:
    return (end - start).days / 30.4375


def exposures(
    counterparties: pd.DataFrame,
    investments: pd.DataFrame,
    policy: pd.DataFrame,
    on: date,
    derivative_mtm: Mapping[str, float] | None = None,
    notches: int | Mapping[str, int] = 0,
) -> pd.DataFrame:
    """Exposure, limit and breaches per counterparty.

    Args:
        counterparties: Master data with ratings.
        investments: Cash investments.
        policy: Rating-based limit policy.
        on: Reporting date (for remaining tenor).
        derivative_mtm: Market value of derivatives per counterparty (company view);
            only positive values add to the exposure.
        notches: Downgrade applied to all counterparties, or per counterparty id.
    """
    live = investments[investments["maturity_date"].map(lambda d: d is None or d > on)].copy()
    live["remaining_months"] = live["maturity_date"].map(
        lambda d: 0.0 if d is None else _months_between(on, d)
    )
    table = counterparties[["name", "counterparty_type", "rating"]].copy()
    if isinstance(notches, int):
        shifts = dict.fromkeys(table.index, notches)
    else:
        shifts = {cid: notches.get(cid, 0) for cid in table.index}
    table["stressed_rating"] = [
        downgrade(r, shifts[cid]) if shifts[cid] else r for cid, r in table["rating"].items()
    ]
    limits = table["stressed_rating"].map(lambda r: limit_for(r, policy))
    table["limit"] = [lim for lim, _ in limits]
    table["max_tenor_months"] = [ten for _, ten in limits]
    table["investments"] = (
        live.groupby("counterparty_id")["amount"].sum().reindex(table.index, fill_value=0.0)
    )
    mtm = pd.Series(derivative_mtm or {}, dtype=float).reindex(table.index, fill_value=0.0)
    table["derivatives"] = mtm.clip(lower=0.0)
    table["exposure"] = table["investments"] + table["derivatives"]
    table["headroom"] = table["limit"] - table["exposure"]
    table["utilisation"] = (table["exposure"] / table["limit"]).where(table["limit"] > 0)
    table["limit_excess"] = (-table["headroom"]).clip(lower=0.0)

    live["max_tenor"] = live["counterparty_id"].map(table["max_tenor_months"])
    long = live[live["remaining_months"] > live["max_tenor"] + 1e-9]
    table["tenor_breach"] = (
        long.groupby("counterparty_id")["amount"].sum().reindex(table.index, fill_value=0.0)
    )
    table["income_pa"] = (live["amount"] * live["rate"]).groupby(live["counterparty_id"]).sum()
    table["income_pa"] = table["income_pa"].reindex(table.index, fill_value=0.0)
    table["share"] = table["exposure"] / table["exposure"].sum()
    return table


def portfolio_summary(table: pd.DataFrame) -> dict[str, float]:
    """Key figures: totals, average yield and rating, concentration, breaches."""
    total = float(table["investments"].sum())
    ranks = table["stressed_rating"].map(rating_rank)
    avg_rank = float((ranks * table["exposure"]).sum() / table["exposure"].sum())
    return {
        "investments": total,
        "exposure": float(table["exposure"].sum()),
        "average_yield": float(table["income_pa"].sum() / total) if total else 0.0,
        "average_rating": RATING_SCALE[round(avg_rank)],
        "largest_share": float(table["share"].max()),
        "hhi": float((table["share"] ** 2).sum()),
        "limit_excess": float(table["limit_excess"].sum()),
        "tenor_breach": float(table["tenor_breach"].sum()),
        "breaches": int(((table["limit_excess"] > 0) | (table["tenor_breach"] > 0)).sum()),
    }


def maturity_ladder(investments: pd.DataFrame, on: date) -> pd.Series:
    """Investments by remaining tenor bucket (overnight = current accounts and MMFs)."""
    buckets = ["Overnight", "≤ 1M", "1-3M", "3-6M", "6-12M", "> 12M"]

    def bucket(d: date | None) -> str:
        if d is None:
            return buckets[0]
        months = _months_between(on, d)
        for limit, name in ((1, buckets[1]), (3, buckets[2]), (6, buckets[3]), (12, buckets[4])):
            if months <= limit + 1e-9:
                return name
        return buckets[5]

    live = investments[investments["maturity_date"].map(lambda d: d is None or d > on)]
    return (
        live.groupby(live["maturity_date"].map(bucket))["amount"]
        .sum()
        .reindex(buckets, fill_value=0.0)
    )


def rebalance(table: pd.DataFrame, exclude: Iterable[str] = ()) -> pd.DataFrame:
    """Propose moves of limit excesses to counterparties with headroom.

    Excess is moved to the best-rated counterparty with free headroom first (ties: most
    headroom). Derivative exposure cannot be moved, so only investments are shifted.

    Returns:
        One row per move: ``from``, ``to``, ``amount``. Unplaceable excess has ``to=None``.
    """
    headroom = table["headroom"].clip(lower=0.0).drop(list(exclude), errors="ignore")
    order = sorted(
        headroom.index,
        key=lambda cid: (rating_rank(table.loc[cid, "stressed_rating"]), -headroom[cid]),
    )
    moves = []
    for source, excess in table["limit_excess"].items():
        remaining = min(float(excess), float(table.loc[source, "investments"]))
        for target in order:
            if remaining <= 0:
                break
            if target == source or headroom[target] <= 0:
                continue
            amount = min(remaining, float(headroom[target]))
            moves.append({"from": source, "to": target, "amount": amount})
            headroom[target] -= amount
            remaining -= amount
        if remaining > 0:
            moves.append({"from": source, "to": None, "amount": remaining})
    return pd.DataFrame(moves, columns=["from", "to", "amount"])
