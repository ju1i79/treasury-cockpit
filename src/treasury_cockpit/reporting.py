"""Monthly interest report as an Excel workbook.

Sheets:

1. ``Summary``: key figures, market data and the swap hedge.
2. ``Monthly forecast``: accrued interest per month and instrument type, swap net, total.
3. ``Scenarios``: ±100/±200 bp parallel shifts, with and without the swap.
4. ``Yield curve``: ECB spot rates, own NSS fit and fit error.
5. ``Swap cash flows``: both legs with fixings and rates.
"""

from __future__ import annotations

from io import BytesIO
from pathlib import Path

import pandas as pd
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from treasury_cockpit.charts import TYPE_LABELS
from treasury_cockpit.hedging import par_swap_rate
from treasury_cockpit.interest import InterestAnalysis
from treasury_cockpit.yield_curve import CurveData, euribor_forward_provider

HEADER_FILL = PatternFill("solid", fgColor="1F4E79")
HEADER_FONT = Font(bold=True, color="FFFFFF")
EUR_M = '#,##0.00,,"m";-#,##0.00,,"m"'
PCT = "0.000%"


def _style(ws: Worksheet, formats: dict[str, str] | None = None, width: int = 16) -> None:
    for cell in ws[1]:
        cell.fill, cell.font = HEADER_FILL, HEADER_FONT
        cell.alignment = Alignment(horizontal="center", wrap_text=True)
    for i, column in enumerate(ws.iter_cols(min_row=1, max_row=1), start=1):
        header = str(column[0].value or "")
        ws.column_dimensions[get_column_letter(i)].width = max(width, len(header) + 2)
        fmt = (formats or {}).get(header)
        if fmt:
            for (cell,) in ws.iter_rows(min_row=2, min_col=i, max_col=i):
                cell.number_format = fmt
    ws.freeze_panes = "A2"


def summary_frame(analysis: InterestAnalysis, curve_data: CurveData) -> pd.DataFrame:
    """Key figures as (section, item, value, unit) rows."""
    rows: list[tuple[str, str, object, str]] = [
        ("Report", "Reporting date", analysis.as_of.isoformat(), ""),
        ("Report", "Horizon", analysis.horizon_months, "months"),
        ("Report", "Company", "Musterkonzern AG (fictitious, synthetic data)", ""),
        ("Market data", "Yield curve", analysis.curve.name, ""),
        ("Market data", "Curve date", curve_data.curve_date.isoformat(), ""),
    ]
    rows += [
        ("Market data", f"{index.replace('_', ' ').title()} (current)", rate, "rate")
        for index, rate in analysis.fixings.items()
    ]
    rows += [
        ("Portfolio", "Gross debt", analysis.gross_debt, "EUR"),
        ("Portfolio", "Floating share before swaps", analysis.floating_share_unhedged, "rate"),
        ("Portfolio", "Floating share after swaps", analysis.floating_share_hedged, "rate"),
        ("Interest", "Interest expense without swaps", analysis.expense_unhedged, "EUR"),
        ("Interest", "Swap result (net)", float(analysis.swap_monthly.sum()), "EUR"),
        ("Interest", "Interest expense with swaps", analysis.expense_hedged, "EUR"),
        ("Interest", "Average cost of debt (annualised)", analysis.cost_of_debt, "rate"),
    ]
    base = analysis.scenarios
    for shift in (100, -100):
        if shift in base.index:
            rows.append(
                (
                    "Sensitivity",
                    f"{shift:+d} bp: change with swaps",
                    float(base.loc[shift, "delta_hedged"]),
                    "EUR",
                )
            )
    provider = euribor_forward_provider(analysis.curve, analysis.fixings)
    for swap in analysis.swaps:
        rows += [
            ("Hedge", f"{swap.swap_id}: notional", swap.notional, "EUR"),
            ("Hedge", f"{swap.swap_id}: term", f"{swap.start_date} to {swap.maturity_date}", ""),
            ("Hedge", f"{swap.swap_id}: fixed rate paid", swap.fixed_rate, "rate"),
            (
                "Hedge",
                f"{swap.swap_id}: par rate today",
                par_swap_rate(swap, provider, analysis.curve),
                "rate",
            ),
        ]
    if analysis.swaps:
        rows.append(("Hedge", "Swap market value (company view)", analysis.swap_pv, "EUR"))
    return pd.DataFrame(rows, columns=["Section", "Item", "Value", "Unit"])


def monthly_frame(analysis: InterestAnalysis) -> pd.DataFrame:
    frame = analysis.monthly.drop(columns="total").rename(columns=TYPE_LABELS)
    frame["Swap (net)"] = analysis.swap_monthly
    frame["Total"] = analysis.monthly["total"] + analysis.swap_monthly
    frame.index = frame.index.astype(str)
    return frame.rename_axis("Month").reset_index()


def scenario_frame(analysis: InterestAnalysis) -> pd.DataFrame:
    frame = analysis.scenarios.reset_index()
    return frame.rename(
        columns={
            "shift_bps": "Shift (bp)",
            "expense_unhedged": "Expense without swap",
            "expense_hedged": "Expense with swap",
            "delta_unhedged": "Change without swap",
            "delta_hedged": "Change with swap",
            "swap_pv": "Swap market value",
        }
    )


def curve_frame(analysis: InterestAnalysis, curve_data: CurveData) -> pd.DataFrame:
    fitted = [float(analysis.curve.model.zero_rate(t)) for t in curve_data.maturities]
    return pd.DataFrame(
        {
            "Maturity (years)": curve_data.maturities,
            "ECB spot rate": curve_data.spot_rates,
            "NSS fit": fitted,
            "Fit error (bp)": (pd.Series(fitted) - curve_data.spot_rates) * 10_000,
        }
    )


def write_interest_report(
    analysis: InterestAnalysis, curve_data: CurveData, target: str | Path | BytesIO
) -> None:
    """Write the monthly interest report to a path or an in-memory buffer."""
    eur_cols = [*TYPE_LABELS.values(), "Swap (net)", "Total"]
    with pd.ExcelWriter(target, engine="openpyxl") as writer:
        summary = summary_frame(analysis, curve_data)
        summary.to_excel(writer, sheet_name="Summary", index=False)
        ws = writer.sheets["Summary"]
        _style(ws, width=14)
        ws.column_dimensions["B"].width = 38
        ws.column_dimensions["C"].width = 44
        for row in ws.iter_rows(min_row=2):
            unit = row[3].value
            row[2].number_format = {"EUR": EUR_M, "rate": PCT}.get(unit, "General")
            if unit in ("EUR", "rate"):
                row[3].value = "EUR m" if unit == "EUR" else "%"
            row[2].alignment = Alignment(horizontal="right")

        monthly_frame(analysis).to_excel(writer, sheet_name="Monthly forecast", index=False)
        _style(writer.sheets["Monthly forecast"], dict.fromkeys(eur_cols, EUR_M))

        scenario_frame(analysis).to_excel(writer, sheet_name="Scenarios", index=False)
        _style(
            writer.sheets["Scenarios"],
            {c: EUR_M for c in scenario_frame(analysis).columns if c != "Shift (bp)"},
        )

        curve_frame(analysis, curve_data).to_excel(writer, sheet_name="Yield curve", index=False)
        _style(
            writer.sheets["Yield curve"],
            {"ECB spot rate": PCT, "NSS fit": PCT, "Fit error (bp)": "0.0000"},
        )

        if len(analysis.swap_flows):
            flows = analysis.swap_flows.drop(columns="instrument_type")
            flows.to_excel(writer, sheet_name="Swap cash flows", index=False)
            _style(
                writer.sheets["Swap cash flows"],
                {"rate": PCT, "interest": EUR_M, "year_fraction": "0.0000"},
            )
