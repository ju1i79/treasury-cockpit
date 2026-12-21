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
| 3 | Covenant monitoring: Net Debt/EBITDA, Interest Cover, Monte Carlo breach probability | ✅ done |
| 4 | 12-month liquidity forecast and sector-specific stress tests | ✅ done |
| 5 | Guarantee (Aval) line management per bank | ✅ done |
| 6 | Cash investment and rating-based counterparty limits | ✅ done |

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

### Module 3 – Covenants and Monte Carlo breach probability

* **Covenants** (`data/covenants.csv`, Term Loan A and RCF): leverage
  `net debt / LTM EBITDA ≤ 3.00x` and interest cover `LTM EBITDA / LTM net interest ≥ 4.00x`,
  tested quarterly.
* **Budget case** (`data/business_plan.csv`, synthetic): four actual quarters of 2026 and
  an eight-quarter budget. Net debt rolls forward with operating cash flow, interest and
  dividends. Typical for a defence supplier, cash comes in Q4 when government customers
  pay, so net debt peaks in Q2/Q3. Interest comes from Module 2 (hedged), including
  interest on refinancing maturing debt at forward rates plus 150 bp.
* **Monte Carlo** (10,000 paths, vectorised NumPy): AR(1) EBITDA shocks (10 % volatility,
  persistence 0.6), random-walk rate shifts (50 bp per quarter) applied to the hedged
  interest sensitivity, and late government payments (15 % per quarter, EUR 50–150m,
  reversing after one quarter). Output: breach probability per test date, fan chart and
  distribution of leverage.

Example output (base settings):

| Metric | Value |
|---|---:|
| Leverage / interest cover Q4 2026 | 2.37x / 7.2x |
| Tightest budget headroom (Q2 2027) | 16 % EBITDA |
| Probability of at least one breach, 2027–2028 | about 3.5 % |

**Treasury reading:** the budget passes every test, but the Q2/Q3 peaks (dividend before
the Q4 cash inflow) leave only about 16 % EBITDA headroom. A late government payment in
those quarters is the main breach driver, not interest rates. Options: shift the dividend
to Q4, add a receivables financing line, or negotiate a seasonal covenant step-up.

![Covenant tab](docs/img/covenant_tab.png)

### Module 4 – 12-month liquidity forecast and stress tests

* **Cash plan** (`data/cash_plan.csv`, synthetic): monthly receipts from government,
  export and civil customers, operating payments, capex and dividend for 2027. The
  quarterly operating cash flow ties to the covenant budget of Module 3.
* **Debt service** on a cash basis from the Module 1/2 schedules (interest, fees, swap
  net payments, repayments). Maturities are not refinanced, so the plan shows the
  funding need.
* **RCF logic:** the RCF is drawn whenever cash would fall below the minimum operating
  cash (EUR 100m) and repaid when cash comes in. Headroom = cash − minimum cash + undrawn RCF.
* **Stress tests** for a defence supplier: government pays late at year end, EUR 200m
  programme milestone slips six months, supplier pre-financing (+15 % in H1), export
  licence freeze (−50 % export receipts for six months), rates +200 bp, and a combined
  severe case.

Example output (cash EUR 300m, undrawn RCF EUR 450m):

| Scenario | Lowest headroom | Month |
|---|---:|---|
| Budget | EUR 392m | Nov 2027 |
| Export licence freeze | EUR 254m | Nov 2027 |
| Combined severe | EUR 120m | Nov 2027 |

**Treasury reading:** liquidity holds in every scenario, but only thanks to the RCF:
the combined case draws EUR 330m of it. November is the pinch point because the
dividend, the Schuldschein repayment and the bond coupon all fall before the
year-end government receipts. The RCF (maturing 2030) should be extended early, and
the June Schuldschein maturity refinanced rather than repaid from cash.

![Liquidity tab](docs/img/liquidity_tab.png)

### Module 5 – Guarantee (Aval) lines

* **Data** (synthetic, beneficiaries anonymised): six guarantee lines with banks and a
  surety insurer (EUR 1.5bn), 23 live guarantees (advance payment, performance, warranty,
  bid, customs) and a pipeline of guarantees for expected new orders with win
  probabilities.
* **Utilisation** per line and guarantee type, fees p.a., expiry profile per quarter.
* **Capacity projection** for 24 months: existing guarantees plus probability-weighted
  and full pipeline against the line limits; matured lines drop out unless renewal is
  assumed.
* **Pipeline placement:** each new guarantee is placed on lines that run at least until
  the guarantee expires, split across banks if needed (co-issuance).

Example output (31 Dec 2026):

| Metric | Value |
|---|---:|
| Lines / used | EUR 1,500m / EUR 779m (52 %) |
| Guarantee fees p.a. | EUR 6.1m |
| Pipeline that cannot be placed | EUR 172m |

**Treasury reading:** total capacity looks ample, but it is the wrong shape. The Gamma
line (EUR 250m) matures in September 2027, and no line runs beyond mid-2030, so the
long performance guarantees for new export contracts (to 2031) cannot be issued.
Priorities: renew and extend the Gamma line, and negotiate longer tenors or a surety
programme for performance guarantees.

![Guarantee tab](docs/img/guarantee_tab.png)

### Module 6 – Cash investments and counterparty limits

* **Data** (synthetic): EUR 300m of cash spread over current accounts, term deposits and
  a money market fund at seven counterparties with S&P-style ratings.
* **Limit policy** (`data/limit_policy.csv`): rating determines the maximum exposure and
  the maximum deposit tenor (AA- and better: EUR 150m / 12 months … BBB+: EUR 40m /
  1 month, below: no new business).
* **Exposure** = investments + positive market value of derivatives (the Term Loan A
  payer swap is a claim on the hedge bank when rates rise).
* **Stress:** downgrade all banks or a single bank by one to three notches; a
  reallocation proposal moves excess amounts to the best-rated counterparties with headroom.

Example output (31 Dec 2026):

| Metric | Value |
|---|---:|
| Average yield / 3M Euribor | 2.50 % / 2.79 % |
| Average rating | A+ |
| Policy breaches | Delta Bank (BBB+): EUR 5m over limit, 3-month deposit vs 1-month maximum |
| One-notch downgrade of all banks | breaches rise to EUR 55m over limit, EUR 95m tenor |

**Treasury reading:** the yield chase at Delta Bank breaks the policy today; the deposit
should not be rolled in March. A one-notch downgrade wave would push Gamma and Delta out
of policy, so the money market fund and the AA-rated export bank are the natural buffers.
The portfolio yields about 30 bp below 3M Euribor because EUR 85m sits overnight.

![Investment tab](docs/img/investment_tab.png)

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
cash, Euribor fixings and the swap notional can be changed in the sidebar. Tab 3 shows the
covenant tests and the Monte Carlo simulation, with sliders for the risk parameters.
Tab 4 shows the
12-month liquidity forecast and the stress tests. Tab 5 shows guarantee
line utilisation, capacity and pipeline placement. Tab 6 shows cash
investments against rating-based counterparty limits, with a downgrade stress.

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
