"""Guarantee (Aval) line management per bank.

Defence and project businesses need large bank guarantees: governments pay big advance
payments only against an **advance payment guarantee**, and every contract needs a
**performance** and later a **warranty** guarantee. Guarantee lines are therefore a
scarce resource next to cash and the RCF.

Data (all synthetic, beneficiaries anonymised):

* ``data/guarantee_lines.csv``: one line per bank or surety insurer with limit,
  annual fee (basis points on the amount outstanding) and line maturity;
* ``data/guarantees.csv``: guarantees issued under these lines;
* ``data/guarantee_pipeline.csv``: guarantees needed for expected new orders, each with
  a probability of the order being won.

The capacity projection compares the expected guarantee need month by month with the
line limits. A line that matures is assumed to be **not** renewed unless
``renew_lines=True``: this shows the renewal risk the treasurer has to manage.
"""

from __future__ import annotations

from datetime import date
from enum import StrEnum
from pathlib import Path

import pandas as pd

from treasury_cockpit.business_calendar import add_months


class GuaranteeType(StrEnum):
    ADVANCE_PAYMENT = "ADVANCE_PAYMENT"
    PERFORMANCE = "PERFORMANCE"
    WARRANTY = "WARRANTY"
    BID = "BID"
    OTHER = "OTHER"


TYPE_LABELS = {
    "ADVANCE_PAYMENT": "Advance payment",
    "PERFORMANCE": "Performance",
    "WARRANTY": "Warranty",
    "BID": "Bid",
    "OTHER": "Other (customs etc.)",
}


def _read(path: str | Path, date_columns: list[str]) -> pd.DataFrame:
    frame = pd.read_csv(path)
    for column in date_columns:
        frame[column] = pd.to_datetime(frame[column]).dt.date
    return frame


def load_lines(path: str | Path) -> pd.DataFrame:
    lines = _read(path, ["line_maturity"]).set_index("line_id")
    lines["limit"] = lines["limit"].astype(float)
    if (lines["limit"] <= 0).any():
        raise ValueError("guarantee line limits must be positive")
    return lines


def load_guarantees(path: str | Path, lines: pd.DataFrame | None = None) -> pd.DataFrame:
    guarantees = _read(path, ["issue_date", "expiry_date"])
    guarantees["amount"] = guarantees["amount"].astype(float)
    unknown = set(guarantees["guarantee_type"]) - set(GuaranteeType)
    if unknown:
        raise ValueError(f"unknown guarantee types {sorted(unknown)}")
    if (guarantees["expiry_date"] <= guarantees["issue_date"]).any():
        raise ValueError("expiry must be after issue date")
    if lines is not None and "line_id" in guarantees:
        missing = set(guarantees["line_id"]) - set(lines.index)
        if missing:
            raise ValueError(f"guarantees reference unknown lines {sorted(missing)}")
    return guarantees


def outstanding(guarantees: pd.DataFrame, on: date) -> pd.DataFrame:
    """Guarantees that are live on ``on`` (issued, not yet expired)."""
    mask = (guarantees["issue_date"] <= on) & (guarantees["expiry_date"] > on)
    return guarantees.loc[mask]


def utilisation(lines: pd.DataFrame, guarantees: pd.DataFrame, on: date) -> pd.DataFrame:
    """Per line: limit, used amount by type, headroom, utilisation and annual fees."""
    live = outstanding(guarantees, on)
    by_type = live.pivot_table(
        index="line_id", columns="guarantee_type", values="amount", aggfunc="sum", fill_value=0.0
    ).reindex(lines.index, fill_value=0.0)
    by_type.columns.name = None
    table = lines[["bank", "limit", "fee_bps", "line_maturity"]].copy()
    table = table.join(by_type)
    table["used"] = by_type.sum(axis=1)
    table["headroom"] = table["limit"] - table["used"]
    table["utilisation"] = table["used"] / table["limit"]
    table["annual_fee"] = table["used"] * table["fee_bps"] / 10_000
    table["share_of_used"] = table["used"] / table["used"].sum()
    return table


def expiry_profile(guarantees: pd.DataFrame, on: date, quarters: int = 12) -> pd.DataFrame:
    """Amounts of live guarantees expiring per quarter, split by guarantee type."""
    live = outstanding(guarantees, on).copy()
    live["quarter"] = [pd.Period(d, "Q") for d in live["expiry_date"]]
    index = pd.period_range(pd.Period(on, "Q") + 1, periods=quarters, freq="Q")
    later = live["quarter"] > index[-1]
    live.loc[later, "quarter"] = index[-1]
    profile = live.pivot_table(
        index="quarter", columns="guarantee_type", values="amount", aggfunc="sum", fill_value=0.0
    ).reindex(index, fill_value=0.0)
    profile.columns.name = None
    profile.index.name = "quarter"
    return profile


def capacity_projection(
    lines: pd.DataFrame,
    guarantees: pd.DataFrame,
    pipeline: pd.DataFrame,
    on: date,
    months: int = 24,
    renew_lines: bool = False,
) -> pd.DataFrame:
    """Month-end view of guarantee need versus available line limits.

    The pipeline enters probability-weighted (``expected``) and in full (``full``),
    so the table shows both the expected and the "all orders won" need.
    """
    rows = []
    for k in range(1, months + 1):
        day = add_months(on, k, end_of_month=True)
        active = lines if renew_lines else lines[lines["line_maturity"] > day]
        live = outstanding(guarantees, day)
        # Guarantees under a matured line stay outstanding but no longer use a live limit.
        existing = float(live.loc[live["line_id"].isin(active.index), "amount"].sum())
        live_pipe = outstanding(pipeline, day)
        full = float(live_pipe["amount"].sum())
        expected = float((live_pipe["amount"] * live_pipe["probability"]).sum())
        rows.append(
            {
                "month": pd.Period(day, "M"),
                "existing": existing,
                "pipeline_expected": expected,
                "pipeline_full": full,
                "limit": float(active["limit"].sum()),
            }
        )
    table = pd.DataFrame(rows).set_index("month")
    table["headroom_expected"] = table["limit"] - table["existing"] - table["pipeline_expected"]
    table["headroom_full"] = table["limit"] - table["existing"] - table["pipeline_full"]
    return table


def allocate_pipeline(
    lines: pd.DataFrame, guarantees: pd.DataFrame, pipeline: pd.DataFrame
) -> pd.DataFrame:
    """Place each pipeline guarantee on the lines with the most free capacity.

    Guarantees are placed in order of issue date. A line is eligible only if it runs at
    least until the guarantee expires (banks do not issue beyond their line). A large
    guarantee may be split across several banks (co-issuance), largest headroom first.

    Returns:
        The pipeline with ``allocated``, ``unallocated`` and ``banks`` (text).
    """
    placed = guarantees[["line_id", "amount", "issue_date", "expiry_date"]].copy()
    result = []
    for _, item in pipeline.sort_values("issue_date").iterrows():
        used = outstanding(placed, item["issue_date"]).groupby("line_id")["amount"].sum()
        headroom = lines["limit"] - used.reindex(lines.index, fill_value=0.0)
        eligible = headroom[lines["line_maturity"] >= item["expiry_date"]]
        remaining, parts = float(item["amount"]), []
        for line_id, free in eligible.sort_values(ascending=False).items():
            if remaining <= 0 or free <= 0:
                break
            take = min(free, remaining)
            parts.append((line_id, take))
            remaining -= take
        for line_id, take in parts:
            new = {
                "line_id": line_id,
                "amount": take,
                "issue_date": item["issue_date"],
                "expiry_date": item["expiry_date"],
            }
            placed = pd.concat([placed, pd.DataFrame([new])], ignore_index=True)
        result.append(
            {
                **item.to_dict(),
                "allocated": float(item["amount"]) - remaining,
                "unallocated": remaining,
                "banks": ", ".join(
                    f"{lines.loc[line_id, 'bank']} {take / 1e6:,.0f}m" for line_id, take in parts
                ),
            }
        )
    return pd.DataFrame(result)


def first_shortfall(projection: pd.DataFrame, column: str = "headroom_expected") -> str | None:
    """First month in which the given headroom turns negative, if any."""
    negative = projection.index[projection[column] < 0]
    return str(negative[0]) if len(negative) else None
