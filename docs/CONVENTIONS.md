# Market conventions and modelling assumptions

## Units

| Quantity | Unit | Example |
|---|---|---|
| Rates | decimal | `0.0405` = 4.05 % |
| Spreads / margins | basis points | `175` = 1.75 % |
| Amounts | EUR (not thousands) | `400000000` |

## Day count conventions

| Convention | Formula | Used for in this project |
|---|---|---|
| ACT/360 | actual days / 360 | Euribor-based term loan, RCF, floating Schuldschein tranche |
| ACT/ACT ICMA | actual days / (frequency × days in regular coupon period) | Fixed-rate bond, fixed Schuldschein tranches |
| 30E/360 | (360·ΔY + 30·ΔM + ΔD) / 360, both days capped at 30 | ECA/CIRR export loan |
| 30/360 ISDA | as above, end day capped only if start day is 30/31 | not used, kept for completeness |
| ACT/365F | actual days / 365 | reporting metrics (tenor, remaining life) |

Note: ACT/360 accrues more than one year's interest over a calendar year (365/360),
which matters when comparing floating and fixed funding costs.

## Reference rates

* **Euribor** (1M/3M/6M/12M): fixed by EMMI at 11:00 CET, two TARGET2 business days
  before the start of each interest period (implemented in `schedule.py`).
* The interest period must match the Euribor tenor (3M Euribor → quarterly periods).
  The data model rejects mismatches.
* **0 % floor** on Euribor is the default for loans and floating Schuldschein tranches,
  in line with LMA-style documentation in the EUR market.
* **ESTR** is accepted as overnight index (compounded in arrears) for future use.

## RCF

* Interest = reference rate (floored) + margin on the **drawn** amount.
* Commitment fee = 35 % of the margin on the **undrawn** amount (market standard).
* Utilisation fees are not modelled yet.

## Calendar and schedules

* **Calendar:** TARGET2 (weekends, 1 Jan, Good Friday, Easter Monday, 1 May, 25/26 Dec).
  National holidays such as 3 Oct are TARGET2 business days.
* **Business day convention:** Modified Following for all payment dates.
* **Roll direction:** backwards from maturity; an irregular period is a short first period.
  End-of-month rule applies if maturity is a month-end date.
* **Accrual dates:** adjusted for floating instruments (loan market), unadjusted for
  fixed instruments (bond / Schuldschein market).
* **Amortisation:** linear = equal principal at every period end; bullet = all at maturity.
* **RCF in schedules:** current drawing assumed constant until maturity.

## Refinancing risk metrics

* Time measured in ACT/365F years from the reporting date.
* Repayments due *on* the reporting date count as already paid.
* RCF headroom counts as liquidity only if the facility matures more than 12 months
  after the reporting date.

## Yield curve and interest rate risk (Module 2)

* **Curve:** ECB euro area government curve, AAA issuers (`G_N_A`). Spot rates are
  continuously compounded; time in ACT/365F years from the curve date.
* **Forward rates:** simple money market forwards, ACT/360:
  `F = (DF(t1) / DF(t2) − 1) / (days / 360)`.
* **Euribor projection:** `Euribor_fwd = F_gov(fixing value date, + tenor) + basis`, basis
  calibrated per tenor to the current fixing (latest ECB monthly average, because daily
  fixings are licensed by EMMI). Fixings on or before the curve date use the current fixing.
* **Discounting:** on the government curve. Market practice for collateralised swaps is
  ESTR discounting; the difference is small for hedge sizing and is accepted here.
* **Swap:** fixed leg annual 30/360, floating leg 6M Euribor semi-annual ACT/360, no floor,
  Modified Following, accrual on adjusted dates.
* **Interest expense:** accrual basis, period interest spread over calendar months by days.
* **Scenarios:** parallel shift of the zero curve; the Euribor basis stays constant.

## Covenants (Module 3)

* **Test dates:** quarter ends, LTM basis (sum of the last four quarters).
* **Net debt** = gross financial debt - cash. Swaps, leases and pensions are excluded
  (simplified definition; real facility agreements define this in detail).
* **Net interest** = interest and fees on financial debt including swap net payments;
  interest income on cash is ignored (conservative).
* **Refinancing:** repayments are assumed refinanced on the payment date at the 5-year
  forward rate plus 150 bp, so gross debt stays constant and net debt is driven by cash flow.
* **Headroom:** share by which LTM EBITDA can fall before the covenant breaks.
* **No equity cure, no covenant reset:** a simulated breach is counted as a breach.

## Liquidity (Module 4)

* **Cash basis:** amounts on payment dates; interest on additional RCF drawings ignored.
* **Minimum operating cash:** EUR 100m (configurable); headroom is measured above it.
* **RCF:** only the undrawn part of a facility running more than 12 months counts.
* **No refinancing** of maturities within the forecast horizon.
* **Stress tests** change the cash plan deterministically; receipts pushed beyond the
  horizon are lost for the forecast.

## Guarantees (Module 5)

* A guarantee uses its line from issue date until (excluding) expiry date.
* Fees: basis points p.a. on the amount outstanding (no upfront or issuance fees).
* A line can issue a guarantee only if the line runs at least until the guarantee expires.
* Guarantees under a matured line stay outstanding but no longer use a live limit.
* Advance payment guarantees are not reduced with deliveries (conservative).

## Counterparty limits (Module 6)

* **Rating scale:** S&P-style; money market fund ratings (AAAm) are treated as AAA.
  The lowest of several agency ratings should be used in practice (one rating here).
* **Exposure:** cash investments plus positive derivative market value; negative values
  do not reduce exposure (no netting assumed, conservative).
* **Tenor:** remaining months to maturity vs the policy maximum; current accounts and
  MMFs are overnight.
* **Downgrade stress:** notches applied to banks only; MMF ratings unchanged.

## Not yet modelled (planned)

* Margin ratchets linked to Net Debt/EBITDA – Phase 2/3
* Floor on the hedged loan vs. no floor on the swap: mismatch only matters below 0 %
  Euribor and is ignored in the scenarios.
* Non-parallel scenarios (steepening, flattening) and historical VaR.
