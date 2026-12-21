"""Monthly interest report: forecast, swap effect and rate scenarios as Excel.

Usage (from the repository root):

    python scripts/interest_report.py --as-of 2026-12-31
    python scripts/interest_report.py --as-of 2026-12-31 --swap-notional 0   # no hedge

Uses the market data snapshot in ``data/`` (refresh with ``update_market_data.py``) and
writes ``reports/interest_report_<as-of>.xlsx``. All portfolio figures are synthetic.
"""

from __future__ import annotations

import argparse
from datetime import date
from pathlib import Path

from treasury_cockpit.hedging import sample_payer_swap
from treasury_cockpit.interest import analyse_interest
from treasury_cockpit.portfolio import load_portfolio
from treasury_cockpit.reporting import write_interest_report
from treasury_cockpit.yield_curve import (
    euribor_forward_provider,
    load_curve_csv,
    load_euribor_csv,
)

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--as-of", type=date.fromisoformat, default=date(2026, 12, 31))
    parser.add_argument("--swap-notional", type=float, default=200.0, help="EUR m, 0 = none")
    args = parser.parse_args()

    instruments = load_portfolio(ROOT / "data" / "instruments.csv")
    curve_data = load_curve_csv(ROOT / "data" / "ecb_yield_curve.csv")
    curve = curve_data.fit()
    month, euribor = load_euribor_csv(ROOT / "data" / "euribor_monthly.csv")
    fixings = {k: euribor[k] for k in ("EURIBOR_3M", "EURIBOR_6M")}

    swaps = []
    if args.swap_notional > 0:
        provider = euribor_forward_provider(curve, fixings)
        swaps.append(sample_payer_swap(provider, curve, notional=args.swap_notional * 1e6))

    analysis = analyse_interest(instruments, curve, fixings, args.as_of, swaps)

    print(f"Interest report as of {args.as_of} (curve {curve.curve_date}, Euribor {month})")
    print(f"  Interest expense next 12M, no swap   EUR {analysis.expense_unhedged / 1e6:8.1f}m")
    print(f"  Interest expense next 12M, with swap EUR {analysis.expense_hedged / 1e6:8.1f}m")
    print(f"  Average cost of debt                     {analysis.cost_of_debt:8.2%}")
    print(
        f"  Floating share before / after swap       "
        f"{analysis.floating_share_unhedged:.0%} / {analysis.floating_share_hedged:.0%}"
    )
    for swap in swaps:
        print(f"  {swap.swap_id}: EUR {swap.notional / 1e6:.0f}m, pays {swap.fixed_rate:.3%}")
    print()
    print((analysis.scenarios / 1e6).round(2).to_string())

    out = ROOT / "reports" / f"interest_report_{args.as_of}.xlsx"
    out.parent.mkdir(exist_ok=True)
    write_interest_report(analysis, curve_data, out)
    print(f"\nReport written to {out}")


if __name__ == "__main__":
    main()
