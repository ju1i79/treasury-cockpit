"""Print refinancing risk metrics and write the maturity profile chart.

Usage (from the repository root):

    python scripts/maturity_report.py --as-of 2026-12-31 --cash 300

Writes ``reports/maturity_profile.html``. All figures are synthetic.
"""

from __future__ import annotations

import argparse
from datetime import date
from pathlib import Path

from treasury_cockpit.charts import maturity_profile_chart
from treasury_cockpit.maturity import maturity_profile, refinancing_risk
from treasury_cockpit.portfolio import load_portfolio
from treasury_cockpit.schedule import build_portfolio_schedule
from treasury_cockpit.yield_curve import (
    euribor_forward_provider,
    load_curve_csv,
    load_euribor_csv,
)

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--as-of", type=date.fromisoformat, default=date(2026, 12, 31))
    parser.add_argument("--cash", type=float, default=300.0, help="free cash in EUR m")
    args = parser.parse_args()

    instruments = load_portfolio(ROOT / "data" / "instruments.csv")
    curve = load_curve_csv(ROOT / "data" / "ecb_yield_curve.csv").fit()
    _, euribor = load_euribor_csv(ROOT / "data" / "euribor_monthly.csv")
    fixings = {k: euribor[k] for k in ("EURIBOR_3M", "EURIBOR_6M")}
    schedule = build_portfolio_schedule(instruments, euribor_forward_provider(curve, fixings))
    risk = refinancing_risk(schedule, instruments, args.as_of, cash=args.cash * 1e6)
    profile = maturity_profile(schedule, args.as_of)

    print(f"Refinancing risk as of {risk.as_of}")
    print(f"  Gross debt               EUR {risk.gross_debt / 1e6:>8,.1f}m")
    print(f"  WAM                          {risk.wam_years:>8.2f} years")
    print(
        f"  Maturing within 12M      EUR {risk.maturing_12m / 1e6:>8,.1f}m ({risk.share_12m:.1%})"
    )
    print(
        f"  Maturing within 24M      EUR {risk.maturing_24m / 1e6:>8,.1f}m ({risk.share_24m:.1%})"
    )
    print(
        f"  Maturity wall            {risk.maturity_wall_year}: "
        f"EUR {risk.maturity_wall_amount / 1e6:,.1f}m ({risk.maturity_wall_share:.1%})"
    )
    print(f"  Liquidity coverage 12M       {risk.liquidity_coverage_12m:>8.2f}x")
    print()
    print((profile / 1e6).round(1).to_string())

    out = ROOT / "reports" / "maturity_profile.html"
    out.parent.mkdir(exist_ok=True)
    fig = maturity_profile_chart(
        profile,
        liquidity=risk.cash + risk.available_rcf,
        title=f"Musterkonzern AG (fictitious) - debt maturity profile as of {args.as_of}",
    )
    fig.write_html(out, include_plotlyjs="cdn")
    print(f"\nChart written to {out}")


if __name__ == "__main__":
    main()
