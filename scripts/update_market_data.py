"""Download the latest ECB yield curve and Euribor averages into ``data/``.

Usage (from the repository root, needs internet access):

    python scripts/update_market_data.py            # latest AAA curve
    python scripts/update_market_data.py --curve G_N_C --date 2026-12-18

The ECB data portal is slow for these queries; a download can take about a minute.
"""

from __future__ import annotations

import argparse
import csv
from datetime import date
from pathlib import Path

from treasury_cockpit.yield_curve import (
    fetch_ecb_rows,
    fetch_euribor_monthly,
    load_curve_csv,
    save_curve_csv,
)

DATA = Path(__file__).resolve().parents[1] / "data"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--curve", default="G_N_A", choices=["G_N_A", "G_N_C"])
    parser.add_argument("--date", type=date.fromisoformat, default=None)
    args = parser.parse_args()

    curve_file = DATA / "ecb_yield_curve.csv"
    save_curve_csv(fetch_ecb_rows(args.curve, args.date), curve_file)
    data = load_curve_csv(curve_file)
    print(f"Yield curve {data.curve_id} as of {data.curve_date}: {len(data.maturities)} tenors")

    euribor_file = DATA / "euribor_monthly.csv"
    rows = fetch_euribor_monthly(months=12)
    with euribor_file.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=["month", "index", "rate_pct"])
        writer.writeheader()
        writer.writerows(sorted(rows, key=lambda r: (r["month"], r["index"])))
    print(f"Euribor monthly averages: {len(rows)} rows -> {euribor_file.name}")


if __name__ == "__main__":
    main()
