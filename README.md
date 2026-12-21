# Corporate Treasury Cockpit – Musterkonzern AG

[![CI](https://github.com/ju1i79/treasury-cockpit/actions/workflows/ci.yml/badge.svg)](https://github.com/ju1i79/treasury-cockpit/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.12-blue)
![License](https://img.shields.io/badge/license-MIT-green)

> **Disclaimer:** *Musterkonzern AG* is a **fictitious** industrial and defence group.
> All instruments, banks, figures and scenarios are **synthetic**. Orders of magnitude are
> loosely inspired by publicly available annual reports of listed European defence companies.
> No internal data of any real company or bank is used. Not investment advice.
> Market data (EUR yield curve, Euribor averages) is public data from the European Central Bank.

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
| 2 | EUR yield curve (Nelson-Siegel-Svensson), interest expense forecast, swap hedge, ±100/±200 bp scenarios, monthly interest report | ✅ done |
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
  all-in rate = `max(Euribor, floor) + margin`. Future fixings are projected from the
  Module 2 yield curve.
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

### Module 2 – Yield curve, interest expense and hedging

* **Market data:** daily EUR government yield curve (AAA issuers) from the
  [ECB data portal](https://data.ecb.europa.eu/), dataset `YC`, plus monthly Euribor
  averages (dataset `FM`). A snapshot of 18 Dec 2026 ships in `data/`;
  `scripts/update_market_data.py` refreshes it.
* **Curve fit:** own Nelson-Siegel-Svensson fit (OLS over a tau grid, then bounded
  non-linear least squares). Validation: the fit reproduces the ECB spot rates and the
  ECB's published NSS parameters to below 0.001 bp.
* **Euribor forwards:** simple ACT/360 forward of the government curve plus a basis
  calibrated so that today's forward equals the current Euribor fixing.
* **Interest expense:** accrual basis per calendar month (P&L view), so a bond coupon is
  spread over the year instead of hitting a single month.
* **Hedge:** EUR 200m payer swap on Term Loan A (pay fixed annual 30/360, receive 6M
  Euribor), struck at today's par rate; valuation by discounting on the fitted curve.
* **Scenarios:** parallel shifts of −200/−100/+100/+200 bp. Only fixings after the curve
  date move; fixed coupons and rates already fixed do not.

Example output (as of 31 Dec 2026, ECB curve of 18 Dec 2026):

| Metric | Value |
|---|---:|
| Interest expense next 12M (with swap) | EUR 63.6m |
| Average cost of debt | 4.62 % |
| Floating share before / after swap | 40 % / 25 % |
| Payer swap fixed rate (par) | 3.185 % |
| +100 bp: extra interest without / with swap | EUR 4.6m / EUR 3.1m |

**Treasury reading:** the swap fixes a third of the floating exposure; a +100 bp move
still costs EUR 3.1m over 12 months. A larger or earlier-starting hedge would reduce this
further, at the cost of locking in today's forward rates of around 3.2 %.

![Interest rate tab](docs/img/interest_tab.png)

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

Tab 1 shows the financing portfolio (KPI tiles, maturity profile, instruments, payment
schedules). Tab 2 shows the yield curve, the interest expense forecast, the swap hedge and
rate scenarios, and offers the monthly interest report as Excel download. Reporting date,
cash, Euribor fixings and the swap notional can be changed in the sidebar. Tabs 3–6 are
placeholders and fill up as the modules are built.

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

python scripts/interest_report.py --as-of 2026-12-31
# writes reports/interest_report_2026-12-31.xlsx (summary, monthly forecast, scenarios, curve, swap)

python scripts/update_market_data.py
# downloads the latest ECB yield curve and Euribor averages into data/ (takes about a minute)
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
