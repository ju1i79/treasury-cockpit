# Corporate Treasury Cockpit – Musterkonzern AG

[![CI](https://github.com/ju1i79/treasury-cockpit/actions/workflows/ci.yml/badge.svg)](https://github.com/ju1i79/treasury-cockpit/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.12-blue)
![License](https://img.shields.io/badge/license-MIT-green)

> **Disclaimer:** *Musterkonzern AG* is a **fictitious** industrial and defence group.
> All instruments, banks, figures and scenarios are **synthetic**. Orders of magnitude are
> loosely inspired by publicly available annual reports of listed European defence companies.
> No internal data of any real company or bank is used. Not investment advice.

## Problem statement

A corporate treasury team of a mid-cap industrial group has to answer the same questions
every month: *How much debt matures when? What will interest cost if rates move? How close
are we to our covenants? Do we have enough liquidity if a large government customer pays
late? Which banks still have guarantee and deposit capacity?*

This project builds a cockpit that answers these questions from one consistent data model.

## Modules

| # | Module | Status |
|---|--------|--------|
| 0 | Data model for financing instruments, day count conventions | ✅ done |
| 1 | Financing portfolio: payment schedules, maturity profile, refinancing risk | ✅ done |
| 2 | EUR yield curve (Nelson-Siegel-Svensson), interest expense forecast, swap hedge, ±100/±200 bp scenarios, monthly interest report | ⏳ planned |
| 3 | Covenant monitoring: Net Debt/EBITDA, Interest Cover, Monte Carlo breach probability | ⏳ planned |
| 4 | 12-month liquidity forecast and sector-specific stress tests | ⏳ planned |
| 5 | Guarantee (Aval) line management per bank | ⏳ planned |
| 6 | Cash investment and rating-based counterparty limits | ⏳ planned |

## Methodology

Market conventions are documented in [`docs/CONVENTIONS.md`](docs/CONVENTIONS.md)
(ACT/360 for Euribor-based loans, ACT/ACT ICMA for fixed-rate bonds and Schuldschein
tranches, 30E/360 for the export loan).

### Module 1 – Financing portfolio and refinancing risk

* **Schedules:** period dates rolled backwards from maturity (front stub, end-of-month
  rule), payment dates adjusted *Modified Following* on the TARGET2 calendar. Floating
  instruments accrue on adjusted dates, fixed instruments on unadjusted dates.
* **Floating rates:** Euribor fixed two TARGET2 business days before period start,
  all-in rate = `max(Euribor, floor) + margin`. Until Module 2 delivers a fitted curve,
  projections use flat Euribor assumptions.
* **RCF:** interest on the drawn amount, commitment fee (35 % of margin) on the undrawn amount.
* **Refinancing risk:** gross debt, weighted average maturity (WAM), maturities within
  12/24 months, maturity wall, and liquidity coverage
  `(cash + undrawn RCF running > 12M) / maturities within 12M`.

Example output (as of 31 Dec 2026, EUR 300m cash, synthetic data):

| Metric | Value |
|---|---:|
| Gross debt | EUR 1,378m |
| WAM | 2.5 years |
| Maturing within 12M / 24M | 6.3 % / 43.5 % |
| Maturity wall | 2028: EUR 512m (37 %) |
| Liquidity coverage 12M | 8.6x |

**Treasury reading:** the 12-month position is comfortable, but 43 % of gross debt falls
due within 24 months, driven by the 2028 bond. The refinancing (new bond or Schuldschein)
should be prepared in 2027, ideally 12–18 months ahead of maturity.

## Sample portfolio (synthetic)

| Instrument | Type | Nominal (EUR m) | Coupon | Maturity |
|---|---|---:|---|---|
| Term Loan A | Term loan | 400 | 6M Euribor + 175 bp | 2030 |
| RCF | Revolving credit facility | 500 (50 drawn) | 3M Euribor + 125 bp | 2030 |
| Schuldschein 2024 | 4 tranches (3y/5y/7y fixed, 5y floating) | 350 | 3.95 %–4.30 % / 6M E + 130 bp | 2027–2031 |
| Senior notes | Bond | 500 | 4.75 % | 2028 |
| ECA loan | Export finance (CIRR, amortising) | 120 | 3.80 % | 2033 |

## Dashboard

![Treasury Cockpit dashboard](docs/img/dashboard.png)

```bash
streamlit run app/streamlit_app.py
```

The dashboard shows Module 1 today: KPI tiles, the maturity profile, the instrument list and
the payment schedule per instrument. Reporting date, free cash and the Euribor assumptions can
be changed in the sidebar. Tabs for Modules 2–6 are placeholders and fill up as the modules
are built.

## Quick start

```bash
git clone https://github.com/ju1i79/treasury-cockpit.git
cd treasury-cockpit
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -e ".[dev]"
pytest
```

```python
from datetime import date
from treasury_cockpit import load_portfolio, portfolio_to_frame

portfolio = load_portfolio("data/instruments.csv")
print(portfolio_to_frame(portfolio, as_of=date(2026, 12, 31)))
```

```bash
python scripts/maturity_report.py --as-of 2026-12-31 --cash 300
# prints refinancing risk metrics and writes reports/maturity_profile.html
```

## Project structure

```
src/treasury_cockpit/   core logic (data model, analytics)
app/                    Streamlit dashboard
data/                   synthetic / public input data
notebooks/              demonstration only
reports/                generated Excel / PowerPoint / HTML output (git-ignored)
scripts/                command line reports
tests/                  pytest suite
docs/                   conventions and methodology
```

## License

MIT, see [LICENSE](LICENSE).
