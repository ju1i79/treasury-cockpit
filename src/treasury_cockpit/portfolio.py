"""Load the financing portfolio from CSV and convert it to a DataFrame."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from pathlib import Path

import pandas as pd

from treasury_cockpit.daycount import DayCount
from treasury_cockpit.instruments import (
    Amortization,
    FixedRate,
    FloatingRate,
    Frequency,
    Instrument,
    InstrumentType,
    RateType,
    RevolvingCreditFacility,
)

REQUIRED_COLUMNS: tuple[str, ...] = (
    "instrument_id",
    "name",
    "instrument_type",
    "lender",
    "notional",
    "currency",
    "start_date",
    "maturity_date",
    "rate_type",
    "fixed_rate",
    "index",
    "spread_bps",
    "floor",
    "day_count",
    "frequency",
    "amortization",
    "drawn_amount",
)

_FREQUENCY_BY_NAME = {f.name: f for f in Frequency}


def _optional_float(value: object) -> float | None:
    """Convert a CSV cell to float, empty cells become ``None``."""
    if value is None or (isinstance(value, float) and pd.isna(value)) or value == "":
        return None
    return float(value)  # type: ignore[arg-type]


def _parse_row(row: pd.Series) -> Instrument:
    """Build one instrument from a CSV row."""
    rate_type = RateType(row["rate_type"])
    coupon: FixedRate | FloatingRate
    if rate_type is RateType.FIXED:
        fixed = _optional_float(row["fixed_rate"])
        if fixed is None:
            raise ValueError(f"{row['instrument_id']}: fixed_rate missing")
        coupon = FixedRate(rate=fixed)
    else:
        spread = _optional_float(row["spread_bps"])
        if spread is None or not isinstance(row["index"], str):
            raise ValueError(f"{row['instrument_id']}: index or spread_bps missing")
        coupon = FloatingRate(
            index=row["index"], spread_bps=spread, floor=_optional_float(row["floor"])
        )

    common = {
        "instrument_id": str(row["instrument_id"]),
        "name": str(row["name"]),
        "instrument_type": InstrumentType(row["instrument_type"]),
        "lender": str(row["lender"]),
        "notional": float(row["notional"]),
        "start_date": date.fromisoformat(str(row["start_date"])),
        "maturity_date": date.fromisoformat(str(row["maturity_date"])),
        "coupon": coupon,
        "day_count": DayCount(row["day_count"]),
        "frequency": _FREQUENCY_BY_NAME[str(row["frequency"])],
        "amortization": Amortization(row["amortization"]),
        "currency": str(row["currency"]),
    }
    if common["instrument_type"] is InstrumentType.RCF:
        return RevolvingCreditFacility(
            **common, drawn_amount=_optional_float(row["drawn_amount"]) or 0.0
        )
    return Instrument(**common)


def load_portfolio(path: str | Path) -> list[Instrument]:
    """Read instruments from a CSV file.

    Args:
        path: Path to a CSV file with the columns in :data:`REQUIRED_COLUMNS`.

    Returns:
        List of validated instruments.

    Raises:
        ValueError: If columns are missing, IDs are duplicated or a row is invalid.
    """
    frame = pd.read_csv(path, dtype={"instrument_id": str}, keep_default_na=True)
    missing = set(REQUIRED_COLUMNS) - set(frame.columns)
    if missing:
        raise ValueError(f"missing columns: {sorted(missing)}")
    duplicated = frame["instrument_id"][frame["instrument_id"].duplicated()].tolist()
    if duplicated:
        raise ValueError(f"duplicate instrument_id: {duplicated}")
    return [_parse_row(row) for _, row in frame.iterrows()]


def portfolio_to_frame(instruments: Sequence[Instrument], as_of: date) -> pd.DataFrame:
    """Flatten instruments into one reporting table.

    ``outstanding`` is the drawn amount for an RCF and the notional otherwise
    (amortisation is applied once payment schedules exist in Phase 1).
    """
    records = []
    for inst in instruments:
        is_rcf = isinstance(inst, RevolvingCreditFacility)
        records.append(
            {
                "instrument_id": inst.instrument_id,
                "name": inst.name,
                "instrument_type": inst.instrument_type.value,
                "lender": inst.lender,
                "rate_type": inst.rate_type.value,
                "notional": inst.notional,
                "outstanding": inst.drawn_amount if is_rcf else inst.notional,
                "undrawn": inst.undrawn_amount if is_rcf else 0.0,
                "fixed_rate": inst.coupon.rate if isinstance(inst.coupon, FixedRate) else None,
                "index": inst.coupon.index if isinstance(inst.coupon, FloatingRate) else None,
                "spread_bps": (
                    inst.coupon.spread_bps if isinstance(inst.coupon, FloatingRate) else None
                ),
                "day_count": inst.day_count.value,
                "start_date": inst.start_date,
                "maturity_date": inst.maturity_date,
                "remaining_years": round(inst.remaining_years(as_of), 2),
            }
        )
    return pd.DataFrame.from_records(records).sort_values("maturity_date", ignore_index=True)
