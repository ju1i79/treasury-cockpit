from datetime import date
from io import BytesIO
from pathlib import Path

from openpyxl import load_workbook

from treasury_cockpit.hedging import sample_payer_swap
from treasury_cockpit.interest import analyse_interest
from treasury_cockpit.portfolio import load_portfolio
from treasury_cockpit.reporting import write_interest_report
from treasury_cockpit.yield_curve import euribor_forward_provider, load_curve_csv

DATA = Path(__file__).resolve().parents[1] / "data"


def test_interest_report_has_all_sheets():
    curve_data = load_curve_csv(DATA / "ecb_yield_curve.csv")
    curve = curve_data.fit()
    fixings = {"EURIBOR_3M": 0.0279, "EURIBOR_6M": 0.0303}
    swap = sample_payer_swap(euribor_forward_provider(curve, fixings), curve)
    analysis = analyse_interest(
        load_portfolio(DATA / "instruments.csv"), curve, fixings, date(2026, 12, 31), [swap]
    )
    buffer = BytesIO()
    write_interest_report(analysis, curve_data, buffer)
    wb = load_workbook(BytesIO(buffer.getvalue()))
    assert wb.sheetnames == [
        "Summary",
        "Monthly forecast",
        "Scenarios",
        "Yield curve",
        "Swap cash flows",
    ]
    assert wb["Monthly forecast"].max_row == 13  # header + 12 months
    assert wb["Scenarios"].max_row == 6  # header + 5 shifts
    items = [row[1].value for row in wb["Summary"].iter_rows(min_row=2)]
    assert "Interest expense with swaps" in items
