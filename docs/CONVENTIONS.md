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

* **Euribor** (1M/3M/6M/12M): fixed by EMMI at 11:00 CET, applied with a 2 TARGET
  business day lag before the start of each interest period (to be implemented in Phase 1).
* The interest period must match the Euribor tenor (3M Euribor → quarterly periods).
  The data model rejects mismatches.
* **0 % floor** on Euribor is the default for loans and floating Schuldschein tranches,
  in line with LMA-style documentation in the EUR market.
* **ESTR** is accepted as overnight index (compounded in arrears) for future use.

## RCF

* Interest = reference rate (floored) + margin on the **drawn** amount.
* Commitment fee = 35 % of the margin on the **undrawn** amount (market standard).
* Utilisation fees are not modelled yet.

## Not yet modelled (planned)

* Business day adjustment (Modified Following, TARGET2 calendar) – Phase 1
* Payment schedules and amortisation – Phase 1
* Margin ratchets linked to Net Debt/EBITDA – Phase 2/3
